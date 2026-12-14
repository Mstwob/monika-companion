"""她自己写的小脚本（工具 script）：存下来、以后反复运行（也能配合定时任务每天跑）。放在数据目录的 scripts/（会跟着异地备份走）。

为什么要有：要跑命令、要动电脑的小活（整理下载文件夹、抓网页上的价格），每次现写 run_shell 既慢又不稳；
写好的脚本留下来，下次一句话就能跑。不让她改自己的代码（用户定的），脚本是在她的安全检查之下运行的：
- 保存（新建或改内容）要对方确认一次；确认的话里写清用途和脚本里有哪些要紧的操作。
- 脚本里有删除、移动、往外发、安装、提权、解码执行这类操作的，**每次运行都再确认**（运行时代码只看到"运行脚本 X"，所以要看脚本内容）。
- 读密钥、截屏、模拟键鼠（绕过读屏黑名单和键鼠保护）的脚本不让存。
- 存的时候记下内容的哈希：文件在外面被改过（比如她用 run_shell 改了），运行前要重新确认。
- 删掉的脚本挪到 scripts/_deleted/，不真删。
bash 脚本用 bash 跑，python 脚本用系统的 /usr/bin/python3 -I 跑（不是她自己的 venv）；参数按列表传，不拼 shell。
"""
import datetime as dt
import hashlib
import json
import re
import shlex
import threading

from config import DATA

DIR = DATA / "scripts"
LANGS = {"bash": ".sh", "python": ".py"}
RUNNERS = {"bash": "bash", "python": "/usr/bin/python3 -I"}
ACTIONS = ("save", "list", "read", "run", "delete")
NAME_RE = re.compile(r"^[\w-]{1,30}$")
MAX_CODE = 20000
DEFAULT_TIMEOUT, MAX_TIMEOUT = 60, 300
_lock = threading.Lock()

# 每次运行都要确认的操作（标签 → 正则）。比 run_shell 的 RISKY_RE 多了 python 的写法。
RUN_CONFIRM = [
    ("删除文件", r"\brm\b|\bunlink\b|\brmdir\b|\bshred\b|-delete\b|os\.remove|os\.unlink|os\.rmdir|rmtree|\.unlink\(|\.rmdir\(|gio\s+trash|trash-put|send2trash"),
    ("移动或改名文件", r"\bmv\b|os\.rename|os\.replace|shutil\.move|\.rename\("),
    ("往外发数据", r"\bcurl\b.*\s(-[a-zA-Z]*[dFT]\b|--data|--form|--upload-file|--json|(-X|--request)\s*(POST|PUT|PATCH|DELETE))"
                  r"|requests\.(post|put|patch|delete)|method\s*=\s*['\"](POST|PUT|PATCH|DELETE)|smtplib|\bscp\b|\bsftp\b|\brsync\b|\bnc\b|\bncat\b|git\s+push"),
    ("下载文件", r"\bwget\b|\bcurl\b.*\s-[a-zA-Z]*[oO]\b|urlretrieve"),
    ("安装软件", r"\bpacman\b|\bpip3?\b|\bnpm\b|\byay\b|\bparu\b|cargo\s+install|ensurepip"),
    ("提权或改系统", r"\bsudo\b|\bpkexec\b|\bsystemctl\b|\bshutdown\b|\breboot\b|\bpoweroff\b|\bmkfs|\bdd\b|\bchmod\b|\bchown\b|\btruncate\b|os\.chmod|os\.chown"),
    ("结束进程", r"\bkill\b|\bpkill\b|\bkillall\b|os\.kill"),
    ("解码后执行", r"base64[^\n|]*\|\s*(ba)?sh|\beval\b|\bexec\(|__import__"),
]
# 只在保存时说一声的（运行时不再问）
SAVE_NOTE = [
    ("写文件", r">>?\s*(?!/dev/null\b)[^&\s=]|\btee\b|\bcp\b|sed\s+-i", "bash"),
    ("写文件", r"open\([^)]*['\"][wax]b?\+?['\"]|write_text|write_bytes|shutil\.copy", "python"),
    ("联网", r"\bcurl\b|requests\.|urllib|http\.client|aiohttp|\bwget\b"),
    ("运行别的命令", r"subprocess|os\.system|os\.popen"),
]
# 不让存的
FORBIDDEN = [
    ("读密钥", r"\.env\b|\.runtime\b|\.ssh/|\.gnupg|\.netrc|share/monika/chrome|backup\.key|\.config/monika"),
    ("截屏或模拟键鼠（要用 look_screen / click / type_text）", r"\bgrim\b|\bwtype\b|\bydotool\b|pyautogui|pynput"),
    ("改她自己的代码或数据", r"project/monika\b|share/monika\b|MONIKA_DATA|monika/assistant"),
]


def _ops(code: str, table, lang: str = "") -> list[str]:
    """table 里每条是 (标签, 正则) 或 (标签, 正则, 只对哪种语言)。同一个标签只报一次。"""
    out = []
    for label, pat, *only in table:
        if (not only or only[0] == lang) and label not in out and re.search(pat, code, re.I):
            out.append(label)
    return out


def _index() -> dict:
    try:
        d = json.loads((DIR / "index.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_index(d: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / "index.json.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(DIR / "index.json")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file(name: str, lang: str):
    return DIR / f"{name}{LANGS[lang]}"


def _get(name: str) -> tuple[dict, str]:
    idx = _index()
    if name not in idx:
        have = "、".join(sorted(idx)) or "还没有脚本"
        raise ValueError(f"没有「{name}」这个脚本（现有：{have}）")
    meta = idx[name]
    try:
        code = _file(name, meta["lang"]).read_text(encoding="utf-8")
    except OSError:
        raise ValueError(f"脚本「{name}」的文件不见了") from None
    return meta, code


def overview() -> str:
    """放进 system 会变的那一块：她写过哪些脚本（一个一行）。"""
    lines = []
    for name, m in sorted(_index().items()):
        last = f"；上次 {m['last_run']} 运行，{'成功' if m.get('last_exit') == 0 else '出错了'}" if m.get("last_run") else ""
        usage = f"；参数：{m['usage']}" if m.get("usage") else ""
        lines.append(f"- {name}（{m.get('lang')}）：{m.get('desc', '')}{usage}{last}")
    return "\n".join(lines)


def tool(args: dict, confirm, run, cancel=None, extra: dict | None = None) -> str:
    """run(cmd, cancel, timeout) 是 executor.run_shell（从外面传进来，免得互相 import）。"""
    extra = extra if extra is not None else {}
    act = str(args.get("action") or "")
    if act not in ACTIONS:
        return f"没做成：action 只能是 {' / '.join(ACTIONS)}"
    try:
        return _do(act, args, confirm, run, cancel, extra)
    except ValueError as e:
        return f"没做成：{e}"
    except OSError as e:
        return f"没做成：读写脚本出错（{e}）"


def _ask(desc: str, confirm, extra: dict) -> bool:
    extra["risky"] = True
    extra["confirmed"] = bool(confirm(desc))
    return extra["confirmed"]


def _do(act, args, confirm, run, cancel, extra) -> str:
    if act == "list":
        return overview() or "还没有写过脚本。"
    name = str(args.get("name") or "").strip()
    if not NAME_RE.match(name):
        raise ValueError(f"脚本名「{name}」不行（1–30 个字，只用中文、字母、数字、短横线、下划线）")

    if act == "save":
        lang = str(args.get("lang") or "")
        if lang not in LANGS:
            raise ValueError("lang 只能是 bash / python")
        code = str(args.get("code") or "")
        if not code.strip():
            raise ValueError("code 是空的")
        if len(code) > MAX_CODE:
            raise ValueError(f"脚本太长了（最多 {MAX_CODE} 个字符），拆小一点")
        desc = " ".join(str(args.get("description") or "").split())[:80]
        if not desc:
            raise ValueError("description 要写一句这个脚本是干什么的（确认时给对方看）")
        if bad := _ops(code, FORBIDDEN):
            raise ValueError(f"这种脚本不能存：里面有{'、'.join(bad)}")
        idx = _index()
        old = idx.get(name)
        if old and old.get("sha") == _sha(code) and old.get("lang") == lang:
            return f"脚本「{name}」内容没变，不用再存。"
        risky, notes = _ops(code, RUN_CONFIRM), _ops(code, SAVE_NOTE, lang)
        what = "改脚本" if old else "存一个新脚本"
        tail = []
        if risky:
            tail.append(f"里面有{'、'.join(risky)}，以后每次运行还会再问")
        if notes:
            tail.append(f"会{'、'.join(notes)}")
        q = f"{what}「{name}」：{desc}" + (f"（{'；'.join(tail)}）" if tail else "")
        if not _ask(q, confirm, extra):
            return "对方没同意，脚本没存。"
        with _lock:
            DIR.mkdir(parents=True, exist_ok=True)
            if old and old.get("lang") != lang:
                _file(name, old["lang"]).unlink(missing_ok=True)
            f = _file(name, lang)
            f.write_text(code, encoding="utf-8")
            f.chmod(0o600)
            idx = _index()
            idx[name] = {**(old or {}), "lang": lang, "desc": desc, "usage": " ".join(str(args.get("usage") or "").split())[:80],
                         "sha": _sha(code), "risky": risky, "saved": dt.datetime.now().strftime("%Y-%m-%d %H:%M")}
            _save_index(idx)
        return f"存好了：脚本「{name}」（{f}）。以后用 script run 运行。"

    meta, code = _get(name)
    if act == "read":
        return f"脚本「{name}」（{meta['lang']}）：{meta.get('desc', '')}\n```\n{code}\n```"
    if act == "delete":
        if not _ask(f"删掉脚本「{name}」：{meta.get('desc', '')}", confirm, extra):
            return "对方没同意，没删。"
        with _lock:
            trash = DIR / "_deleted"
            trash.mkdir(parents=True, exist_ok=True)
            _file(name, meta["lang"]).replace(trash / f"{name}-{dt.datetime.now():%Y%m%d-%H%M%S}{LANGS[meta['lang']]}")
            idx = _index()
            idx.pop(name, None)
            _save_index(idx)
        return f"删掉了脚本「{name}」（挪到了 scripts/_deleted/）。"

    # run
    if bad := _ops(code, FORBIDDEN):
        raise ValueError(f"这个脚本现在不能运行：里面有{'、'.join(bad)}")
    params = args.get("args") or []
    if not isinstance(params, list):
        params = [params]
    params = [str(p) for p in params][:20]
    changed = _sha(code) != meta.get("sha")
    risky = _ops(code, RUN_CONFIRM)
    if changed or risky:
        why = "（脚本在外面被改过，按现在的内容跑）" if changed else f"（会{'、'.join(risky)}）"
        if not _ask(f"运行脚本「{name}」：{meta.get('desc', '')}{why}", confirm, extra):
            return "对方没同意，没运行。"
        if changed:
            with _lock:
                idx = _index()
                idx[name] = {**idx.get(name, meta), "sha": _sha(code), "risky": risky}
                _save_index(idx)
    try:
        timeout = min(max(float(args.get("timeout") or DEFAULT_TIMEOUT), 1), MAX_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    cmd = f"cd ~ && {RUNNERS[meta['lang']]} {shlex.quote(str(_file(name, meta['lang'])))} " + " ".join(shlex.quote(p) for p in params)
    out = run(cmd.strip(), cancel, timeout)
    m = re.match(r"\[exit (\d+)\]", out)
    with _lock:
        idx = _index()
        if name in idx:
            idx[name].update(last_run=dt.datetime.now().strftime("%Y-%m-%d %H:%M"), last_exit=int(m.group(1)) if m else -1,
                             runs=idx[name].get("runs", 0) + 1)
            _save_index(idx)
    return out
