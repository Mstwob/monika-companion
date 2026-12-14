"""异地备份：把她的数据加密后推到一个私有 git 仓库（比如 GitHub 上你自己的 monika-backup）。

为什么：代码在 GitHub 上，但记忆、日记、对话只在这台电脑的 ~/.local/share/monika/ 里，
每天的自动备份（memory.backup）也在同一块硬盘上。硬盘坏了 / 重装系统就全没了，而这是唯一找不回来的东西。

怎么做：
- 打包 memory/、sessions/、tasks.json、账本 ledger.csv、记录表 tables/、脚本 scripts/ 和几个小的状态文件（不含操作日志、token、可以重算的向量缓存）。
  打包是确定性的（固定顺序、gzip 不写时间），内容没变时字节一样，就不推。
- gpg 对称加密（AES-256），密码是密钥文件 KEY 里的一串随机字符。密钥文件在数据目录外面，不进备份、不进任何仓库；
  **丢了密钥文件，备份就打不开**，所以它要另外存一份（密码管理器）。gpg 用单独的目录（GNUPG），不碰用户自己的钥匙串。
- 仓库里只有一个文件 monika-data.tar.gz.gpg，每次覆盖；以前的版本在 git 历史里。
- 什么时候：每次整理完记忆后调 maybe_push()：离上次推送超过 HOURS 小时、内容又变了才推。也可以手动：
    .venv/bin/python offsite.py              立刻推一次（内容没变就不推）
    .venv/bin/python offsite.py --restore 目录   把仓库里最新的备份解密、解到这个目录（目录要是空的；不会覆盖正在用的数据）
没设 REMOTE（.env 的 MONIKA_BACKUP_REMOTE）或者没有密钥文件时什么都不做。
"""
import gzip
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

from config import DATA, RUNTIME

REMOTE = os.environ.get("MONIKA_BACKUP_REMOTE", "")          # 比如 git@github.com:你的用户名/monika-backup.git
KEY = Path(os.environ.get("MONIKA_BACKUP_KEY") or Path.home() / ".config/monika/backup.key")
REPO = DATA / "offsite"                                       # 备份仓库的本地副本
GNUPG = RUNTIME / "gnupg"                                     # gpg 自己的目录（不用 ~/.gnupg）
STAMP = RUNTIME / "offsite_last"                              # 上次推送的时间和内容哈希
HOURS = float(os.environ.get("MONIKA_BACKUP_HOURS", "6"))
NAME = "monika-data.tar.gz.gpg"
INCLUDE = ["memory", "sessions", "tasks.json", "ledger.csv", "tables", "scripts"] + [f".runtime/{n}" for n in (
    "earlier.json", "job.json", "consolidated_until", "reflected_on", "spend.json",
    "model", "tts_engine", "speak_typed", "mic_volume.json", "telegram_chat")]
_lock = threading.Lock()


def enabled() -> bool:
    return bool(REMOTE) and KEY.exists()


def pack() -> bytes:
    """确定性的 tar.gz：同样的文件内容和修改时间 → 同样的字节。"""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        def clean(ti: tarfile.TarInfo) -> tarfile.TarInfo:
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            return ti
        for rel in INCLUDE:
            p = DATA / rel
            if not p.exists():
                continue
            paths = [p] + (sorted(q for q in p.rglob("*")) if p.is_dir() else [])
            for q in paths:
                tar.add(q, arcname=str(q.relative_to(DATA)), recursive=False, filter=clean)
    return buf.getvalue()


def _gpg(args: list[str], data: bytes) -> bytes:
    GNUPG.mkdir(parents=True, exist_ok=True, mode=0o700)
    r = subprocess.run(["gpg", "--batch", "--quiet", "--homedir", str(GNUPG), "--pinentry-mode", "loopback",
                        "--passphrase-file", str(KEY), *args], input=data, capture_output=True, timeout=60)
    if r.returncode:
        raise RuntimeError("gpg 失败：" + r.stderr.decode(errors="replace").strip()[-300:])
    return r.stdout


def encrypt(data: bytes) -> bytes:
    return _gpg(["--symmetric", "--cipher-algo", "AES256", "--compress-algo", "none", "--output", "-"], data)


def decrypt(data: bytes) -> bytes:
    return _gpg(["--decrypt", "--output", "-"], data)


def _git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if check and r.returncode:
        raise RuntimeError(f"git {args[0]} 失败：" + (r.stderr or r.stdout).strip()[-300:])
    return r.stdout


def _repo() -> None:
    """备份仓库的本地副本：没有就从远端克隆；远端是空的就新建。"""
    if (REPO / ".git").exists():
        return
    _clone()
    # 备份提交用一个固定的名字（用户的 git 身份只配在 monika 仓库里，也不想把邮箱写进备份仓库）
    _git("config", "user.name", "Monika backup")
    _git("config", "user.email", "monika-backup@localhost")


def _clone() -> None:
    REPO.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["git", "clone", "--quiet", REMOTE, str(REPO)], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if r.returncode:
        raise RuntimeError("克隆备份仓库失败：" + r.stderr.strip()[-300:])
    if not _git("branch", "--show-current").strip():
        _git("checkout", "-q", "-b", "main")


def _stamp() -> tuple[float, str]:
    try:
        t, h = STAMP.read_text().split()
        return float(t), h
    except (OSError, ValueError):
        return 0.0, ""


def push(force: bool = False) -> str:
    """打包、加密、推送。返回一句说明（给日志看）。内容和上次推的一样就不推。"""
    if not enabled():
        return "异地备份没开（没设 MONIKA_BACKUP_REMOTE 或没有密钥文件）"
    with _lock:
        data = pack()
        h = hashlib.sha256(data).hexdigest()
        if not force and _stamp()[1] == h:
            return "异地备份：内容没变，不推"
        _repo()
        blob = encrypt(data)
        if decrypt(blob) != data:   # 推出去之前先确认这份解得开
            raise RuntimeError("加密后解不回原样，没推")
        (REPO / NAME).write_bytes(blob)
        _git("add", NAME)
        if _git("status", "--porcelain").strip():
            _git("commit", "-q", "-m", "backup " + time.strftime("%Y-%m-%d %H:%M"))
        _git("push", "-q", "origin", "HEAD:main")
        RUNTIME.mkdir(parents=True, exist_ok=True)
        STAMP.write_text(f"{time.time()} {h}")
        return f"异地备份：已推送（{len(blob) // 1024 + 1} KB）"


def maybe_push(log=print) -> None:
    """整理完记忆后调：离上次推送超过 HOURS 小时才推。在后台线程里做，出错只记日志，不影响她。"""
    if not enabled() or time.time() - _stamp()[0] < HOURS * 3600:
        return

    def run():
        try:
            log(push())
        except Exception as e:  # noqa: BLE001  网断了、GitHub 不通：下次整理完再试
            log(f"异地备份失败：{e}")
    threading.Thread(target=run, daemon=True).start()


def restore(dest: Path, blob: bytes | None = None) -> int:
    """把备份解到 dest（必须不存在或是空目录）。返回解出的文件数。"""
    dest = Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise RuntimeError(f"{dest} 不是空目录，不往里解")
    if blob is None:
        _repo()
        _git("pull", "-q", "--ff-only", check=False)
        blob = (REPO / NAME).read_bytes()
    data = decrypt(blob)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        tar.extractall(dest, filter="data")
        return sum(1 for m in tar.getmembers() if m.isfile())


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--restore":
        n = restore(Path(sys.argv[2]))
        print(f"解出 {n} 个文件到 {sys.argv[2]}。确认没问题后，停掉服务再把它们放回 {DATA}。")
    else:
        print(push(force="--force" in sys.argv))
