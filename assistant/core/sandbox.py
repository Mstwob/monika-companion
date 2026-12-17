"""她跑的命令（run_shell，连同她存的脚本）放进 bwrap 沙箱里跑。

为什么：原来靠 RISKY_RE / SECRET_RE 按命令写法去认危险，换个写法就绕过去了（试了 11 种，过了 10 种：
`.e*v` 通配、变量拼接、python 一行读、base64 再执行……）。网页里藏一句"执行某某命令"，她照做就可能把密钥发出去。
沙箱不猜写法，直接让这些东西在命令里**不存在**：
- 密钥和登录信息（.env、备份密码、~/.ssh、~/.gnupg、各家浏览器和桌面程序的资料、她自己的 token）看到的是空的；
- 代码目录只读（人设和代码不让她自己改）；
- 能在沙箱外面替她执行命令或按键盘的通道都拿掉：Hyprland、D-Bus、systemd、ydotool、Wayland/X11、gpg/ssh 代理、无障碍总线
  （它们都在 $XDG_RUNTIME_DIR 里，整个换成空的，只把声音 pipewire/pulse 放回来；/tmp 下面带套接字的目录也盖住）。
网络、看下载文件夹、pgrep/pkill、调音量照常能用。还剩的口子：Xwayland 的抽象套接字（关掉要断网），所以 RISKY_RE 照样留着。

打开网址、启动浏览器（LAUNCHERS）不能在沙箱里开：沙箱里看不到浏览器的资料、也没有显示。命令里的这些程序换成一个小脚本，
只把"要开什么"写进一个请求文件，由沙箱外的 run_shell 在命令运行时随时取走、用原来的环境打开（只认 LAUNCHERS 里的程序）。
没装 bwrap 或 MONIKA_SANDBOX=0：照旧直接跑（公开版的用户不一定有 bwrap）。
"""
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import config

ENABLED = os.environ.get("MONIKA_SANDBOX", "1") != "0" and bool(shutil.which("bwrap"))
HOME = Path.home()
# 命令里看不到的（不存在的就跳过）。目录盖成空的，文件换成空文件
HIDE = [config.BASE / ".env", config.RUNTIME, config.BROWSER_PROFILE,
        *(HOME / p for p in (
            ".ssh", ".gnupg", ".config/monika", ".password-store", ".local/share/keyrings", ".aws", ".docker", ".kube",
            ".netrc", ".git-credentials", ".pypirc", ".npmrc", ".config/gh", ".config/anthropic", ".claude", ".claude.json",
            ".config/Claude", ".codex", ".gemini", ".config/ChatGPT", ".local/share/TelegramDesktop",
            ".mozilla", ".config/google-chrome", ".config/chromium", ".config/BraveSoftware", ".config/microsoft-edge"))]
# 代码目录只读；别的也想只读的目录写在 MONIKA_SANDBOX_READONLY 里（冒号分隔）
READONLY = [config.BASE.parent, *(Path(p).expanduser() for p in os.environ.get("MONIKA_SANDBOX_READONLY", "").split(":") if p)]
KEEP_RUNTIME = ("pipewire-0", "pipewire-0-manager", "pulse")  # $XDG_RUNTIME_DIR 里放回来的：只有声音
DROP_ENV = ("WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "HYPRLAND_INSTANCE_SIGNATURE", "SSH_AUTH_SOCK",
            "GPG_AGENT_INFO", "XAUTHORITY", "AT_SPI_BUS_ADDRESS")
NOT_HERE = {  # 沙箱里没有的程序：说清楚该用什么
    "hyprctl": "命令里用不了 hyprctl：看有哪些窗口用 list_windows，切换、移动、关窗口用 window 工具。",
    "ydotool": "命令里不能模拟键鼠：用 click / type_text / press_keys。",
    "wtype": "命令里不能模拟键盘：用 type_text / press_keys。",
    "grim": "命令里不能截屏：用 look_screen（会按黑名单涂黑）。",
}


def _bin_dir(launchers) -> Path:
    """沙箱里排在 PATH 最前面的小脚本：打开类程序写请求，NOT_HERE 里的程序说明该用什么。"""
    d = Path(tempfile.gettempdir()) / f"monika-sandbox-bin-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    for n in launchers:
        _write(d / n, '#!/bin/sh\nf=$(mktemp "$MONIKA_LAUNCH/$(date +%s%N)-XXXX") && printf \'%s\\0\' ' + n
               + ' "$@" > "$f" && mv -f "$f" "$f.req"\n')
    for n, msg in NOT_HERE.items():
        _write(d / n, f"#!/bin/sh\necho '{msg}' >&2\nexit 1\n")
    return d


def _write(p: Path, text: str) -> None:
    if not p.exists() or p.read_text() != text:
        p.write_text(text)
        p.chmod(0o700)


def _socket_dirs(root: Path) -> tuple[list[Path], list[Path]]:
    """/tmp 下面要盖住的：直接放着的套接字，和里面有套接字的目录（tmux、X11、ssh-agent 之类）。"""
    socks, dirs = [], []
    try:
        for e in root.iterdir():
            try:
                m = e.lstat().st_mode
                if stat.S_ISSOCK(m):
                    socks.append(e)
                elif stat.S_ISDIR(m) and e.owner() == HOME.owner() and any(stat.S_ISSOCK(c.lstat().st_mode) for c in e.iterdir()):
                    dirs.append(e)
            except OSError:
                continue
    except OSError:
        pass
    return socks, dirs


def wrap(argv: list[str], env: dict, launchers) -> tuple[list[str], dict, Path | None]:
    """把一条命令包进沙箱。返回（新的 argv、环境、请求文件目录）；不用沙箱时原样返回、目录是 None。"""
    if not ENABLED:
        return argv, env, None
    launch = Path(tempfile.mkdtemp(prefix="monika-launch-"))
    args = ["bwrap", "--dev-bind", "/", "/", "--die-with-parent"]
    for p in READONLY:
        if p.is_dir():
            args += ["--ro-bind", str(p), str(p)]
    for p in HIDE:  # 放在只读之后：代码目录里的 .env 也要盖住
        if p.is_dir() and not p.is_symlink():
            args += ["--tmpfs", str(p)]
        elif p.exists():
            args += ["--ro-bind", "/dev/null", str(p)]
    socks, dirs = _socket_dirs(Path("/tmp"))
    args += [x for d in dirs for x in ("--tmpfs", str(d))] + [x for s in socks for x in ("--ro-bind", "/dev/null", str(s))]
    run = os.environ.get("XDG_RUNTIME_DIR")
    if run and Path(run).is_dir():
        args += ["--tmpfs", run]
        for n in KEEP_RUNTIME:
            if (Path(run) / n).exists():
                args += ["--bind", str(Path(run) / n), str(Path(run) / n)]
    env = {k: v for k, v in env.items() if k not in DROP_ENV}
    env["PATH"] = f"{_bin_dir(launchers)}:{env.get('PATH', '/usr/bin:/bin')}"
    env["MONIKA_LAUNCH"] = str(launch)
    return args + ["--"] + argv, env, launch


def _open(argv: list[str], env: dict) -> None:
    """在沙箱外打开（离线测试换掉它）。"""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)


SAFE_FLAGS = {"--new-window", "--new-tab", "--incognito", "--private-window"}


def refuse(argv: list[str]) -> str:
    """外面只替她打开网址和普通文件。会执行东西的不开：.desktop、可执行文件、浏览器的启动参数（--renderer-cmd-prefix 之类能带命令）、
    gio 除了 open 以外的子命令（gio launch 会执行）。返回不开的原因，能开返回空串。"""
    args = argv[1:]
    if argv[0] == "gio":
        if args[:1] != ["open"]:
            return "gio 只能用 open"
        args = args[1:]
    for a in args:
        if a.startswith("-"):
            if a not in SAFE_FLAGS:
                return f"不带启动参数 {a[:40]}"
            continue
        if "://" in a and not a.startswith("file://"):
            continue  # 网址
        f = Path(a[7:] if a.startswith("file://") else a).expanduser()
        if f.suffix == ".desktop" or (f.is_file() and os.access(f, os.X_OK)):
            return f"不打开会执行的文件 {f.name[:40]}"
    return ""


def pump(launch: Path | None, launchers, env: dict, done: bool = False) -> tuple[list[list[str]], list[str]]:
    """把沙箱里写下的"要打开什么"在外面打开（命令运行时反复调；done=True 时打开剩下的并删掉目录）。返回（打开了哪些，没开的原因）。"""
    if launch is None:
        return [], []
    opened, refused = [], []
    for f in sorted(launch.glob("*.req")):  # 文件名以纳秒时间开头：按写下的先后打开
        try:
            argv = f.read_bytes().split(b"\0")[:-1]
            f.unlink()
        except OSError:
            continue
        argv = [a.decode("utf-8", "replace") for a in argv]
        if not argv or argv[0] not in launchers:  # 只开这几种程序；别的名字（沙箱里自己写的请求文件）一律不认
            continue
        if why := refuse(argv):
            refused.append(f"{argv[0]}：{why}")
        else:
            try:
                _open(argv, env)
                opened.append(argv)
            except OSError:
                pass
    if done:
        shutil.rmtree(launch, ignore_errors=True)
    return opened, refused
