"""操作电脑：窗口（hyprctl Lua 分派器）、鼠标（hyprctl 移光标 + ydotool 点击/滚轮）、键盘（wtype）。

安全：
- 点击/滚动的坐标是"最近一张截图"里的像素，没截过图或截图超过 SHOT_MAX_AGE 秒就不让点（不盲点）。
- 当前窗口、或者点的位置上的窗口在读屏黑名单里（聊天、银行、密码），键盘鼠标一律不动。
- Alt+F4、Ctrl+Q 这类按键（RISKY_KEYS，浏览器里关标签除外）、Claude 标了 risky 的点击要用户确认（确认在 brain 里做）。
  用 window 工具关窗口不确认。
"""
import json
import re
import subprocess
import time

from perception import screen

SHOT_MAX_AGE = 120
BUTTONS = {"left": "0xC0", "right": "0xC1", "middle": "0xC2"}
KEY_ALIAS = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab",
    "backspace": "BackSpace", "delete": "Delete", "del": "Delete", "space": "space", "home": "Home", "end": "End",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "pageup": "Page_Up", "pagedown": "Page_Down",
    "insert": "Insert", "menu": "Menu", "print": "Print",
}
MODS = {"ctrl": "ctrl", "control": "ctrl", "shift": "shift", "alt": "alt", "super": "logo", "win": "logo",
        "meta": "logo", "logo": "logo", "altgr": "altgr"}
# 这些按键组合不管 Claude 怎么标都要确认：关窗口/退出程序、彻底删除、注销
# 写成统一后的样子（见 _canon：修饰键换成 wtype 的名字并按字母排序，全小写）
RISKY_KEYS = {"alt+f4", "ctrl+q", "ctrl+w", "ctrl+shift+w", "shift+delete", "logo+shift+e", "logo+q", "logo+c"}


# 终端：Ctrl+C/D/Z/\\ 会中断里面跑的程序（Ctrl+4 在终端里就是 Ctrl+\\，会让程序退出并 core dump）
TERMINAL_RE = re.compile(r"kitty|alacritty|foot|wezterm|konsole|gnome-terminal|xterm|terminator|tilix|ghostty|org\.gnome\.console", re.I)
SIGNAL_KEYS = {"ctrl+" + k for k in ("c", "d", "z", "\\", "backslash", "4", "5", "6", "7", "8")}
# 不能往里打字/按键的窗口：她自己的形象窗口
NO_INPUT_RE = re.compile(r"^monika-avatar$", re.I)
OWN_BROWSER_RE = re.compile(r"^monika-chrome$", re.I)  # 她自己的 Chrome（browser.py 用 --class=monika-chrome 开）
HIDE_WS = "special:monika"  # 她的 Chrome 挡路时收到这个看不见的工作区
# Claude 桌面端（用户的 Claude Code 会话在里面）：可以打字、可以按回车发出去，都不用确认。
# 她自己标了 risky 也不问（日志里她每次往 Claude 发话都标 risky，确认还被拒过几次）
CLAUDE_RE = re.compile(r"anthropic\.claude|^claude$", re.I)
SEND_KEYS = {"return", "enter", "ctrl+return", "ctrl+enter", "shift+return", "kp_enter"}


class Refused(Exception):
    """动作被安全规则拦下，消息直接回给 Claude。"""


def _run(cmd: list[str], timeout=10) -> str:
    if cmd[0] == "wl-copy":  # 它会留一个后台进程守着剪贴板，接着管道的话要等到剪贴板被换掉才返回
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError("wl-copy 失败")
        return ""
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} 失败：{out[:200]}")
    return out


def dispatch(lua: str) -> None:
    """hyprctl dispatch，新版 Hyprland 用 Lua 写法（hl.dsp.xxx(...)）。"""
    out = _run(["hyprctl", "dispatch", lua])
    if out and out.strip() != "ok":
        raise RuntimeError(f"hyprctl dispatch 出错：{out[:200]}")


def _lua(v) -> str:
    """Python 值 -> Lua 字面量（字符串、数字、布尔、扁平 table）。"""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {_lua(x)}" for k, x in v.items()) + " }"
    return json.dumps(str(v), ensure_ascii=False)


# ---------------------------------------------------------------- 安全检查
def _window_at(x: float, y: float) -> dict | None:
    """逻辑坐标上最上面的窗口（浮动的优先）。"""
    hits = [c for c in screen.visible_windows() if c["at"][0] <= x < c["at"][0] + c["size"][0]
            and c["at"][1] <= y < c["at"][1] + c["size"][1]]
    hits.sort(key=lambda c: (not c.get("floating"), not c.get("pinned")))
    return hits[0] if hits else None


def input_target(target: str) -> dict:
    """键盘输入前：找到要输入的窗口并检查能不能往里输入（还不切焦点）。"""
    if not (target or "").strip():
        raise Refused("按键、打字要用 window 参数说明往哪个窗口输入（class 或标题里的字，比如 google-chrome）。")
    w = find_window(target)
    if not w:
        raise Refused(f"没找到和「{target}」匹配的窗口，没有输入。可以先 list_windows。")
    if screen.blocked(w):
        raise Refused("那个窗口在黑名单里（聊天、银行、密码之类），我不能往里面打字或按键。")
    if NO_INPUT_RE.search(w.get("class") or "") or NO_INPUT_RE.search(w.get("initialClass") or ""):
        raise Refused("那是我自己的窗口，不能往里面打字或按键。")
    return w


def is_claude(w: dict) -> bool:
    return bool(CLAUDE_RE.search(w.get("class", "") or "") or CLAUDE_RE.search(w.get("initialClass", "") or ""))


def send_keys_only(keys: str) -> bool:
    """只是按回车发送（往 Claude 桌面端里发话用）。"""
    parts = [c for p in re.split(r"[,\s]+", keys) if (c := _canon(p.strip()))]
    return bool(parts) and all(p in SEND_KEYS or p.replace("enter", "return") in SEND_KEYS for p in parts)


def is_terminal(w: dict) -> bool:
    return bool(TERMINAL_RE.search(f"{w.get('class', '')} {w.get('initialClass', '')}"))


LOCKED_MSG = ("屏幕现在锁着（对方离开电脑一阵子就会自动锁屏），真的鼠标点击、按键、切窗口都做不了（锁屏就是挡这些的）。"
              "锁着时还能用的：ui（read 读界面，click 按按钮，type 填字——按不了回车，填完找「发送」「确定」按钮用 ui click 按）、"
              "你自己的浏览器（browser）、命令和脚本、窗口截图。用这些能做完就照做；做不了的，告诉对方屏幕锁着，等 TA 回到电脑前解锁后再做。"
              "不要试着解锁（密码只能对方自己输）。")
LOCKED_UI = "没做成：这个程序不肯让我直接{what}，锁屏时又用不了真的鼠标键盘。等对方回来解锁后再做，或者换别的办法。"


def screen_locked() -> bool:
    """锁屏时焦点在锁屏界面上，切窗口的命令会回 ok，但 activewindow 是空的，点击和按键都进不了窗口。
    这台机器锁屏用 hyprlock（hypridle 10 分钟没操作就锁），它不报 loginctl 的 LockedHint，所以直接看进程。"""
    try:
        return subprocess.run(["pidof", "hyprlock"], capture_output=True, timeout=2).returncode == 0
    except Exception:
        return False


def _focus_for_input(w: dict) -> None:
    """把焦点切到 w 并确认切过去了；切不过去就不输入（防止按键落到别的窗口）。"""
    if screen_locked():
        raise Refused(LOCKED_MSG)
    cur = (screen._hypr("activewindow") or {}).get("address")
    if cur == w["address"]:
        return
    dispatch(f"hl.dsp.focus({_lua({'window': 'address:' + w['address']})})")
    for _ in range(10):
        time.sleep(0.05)
        if (screen._hypr("activewindow") or {}).get("address") == w["address"]:
            return
    raise Refused(f"没能把焦点切到 {w.get('class')}，为了不打错窗口，没有输入。")


def to_screen(x: float, y: float) -> tuple[int, int]:
    """最近截图里的像素坐标 -> 屏幕逻辑坐标。"""
    last = screen.LAST
    if not last or time.time() - last["time"] > SHOT_MAX_AGE:
        raise Refused("要先用 look_screen 看一眼屏幕（截图超过两分钟也要重看），才能按截图里的位置点。")
    ax, ay, aw, ah = last["area"]
    iw, ih = last["size"]
    if not (0 <= x <= iw and 0 <= y <= ih):
        raise Refused(f"坐标 ({x},{y}) 超出了截图范围（{iw}x{ih}）。")
    return round(ax + x * aw / iw), round(ay + y * ah / ih)


def restore_shot_focus() -> None:
    """截图之后前台窗口变了（比如对方在终端里打字把终端切到了前面），先把截图时的窗口切回来，
    不然按截图里的坐标会点到别的窗口上。"""
    if screen_locked():
        raise Refused(LOCKED_MSG)
    want = screen.LAST.get("focus")
    if not want or (screen._hypr("activewindow") or {}).get("address") == want:
        return
    if not any(c.get("address") == want for c in screen._hypr("clients")):
        raise Refused("截图时的那个窗口已经没了，先重新 look_screen。")
    dispatch(f"hl.dsp.focus({_lua({'window': 'address:' + want})})")
    for _ in range(10):
        time.sleep(0.05)
        if (screen._hypr("activewindow") or {}).get("address") == want:
            time.sleep(0.15)  # 等窗口画到前面
            return
    raise Refused("截图时的窗口切不回前面了，为了不点错，没有点。先重新 look_screen；"
                  "连着几次都这样就别再试了，告诉对方点不进去，请 TA 自己点一下。")


_dodged: dict = {}  # 形象窗口被挪开前的位置 {address, x, y}；这轮结束时 restore_own_windows 挪回去
_hidden: dict = {}  # 收起来的她自己的 Chrome：{address: 原来的工作区}


def _is_avatar(w: dict | None) -> bool:
    return bool(w) and bool(NO_INPUT_RE.search(w.get("class") or "") or NO_INPUT_RE.search(w.get("initialClass") or ""))


def _dodge_avatar(w: dict, sx: int) -> bool:
    """要点的地方被她自己的形象窗口挡着：把形象窗口挪到屏幕另一边（不切焦点），这轮做完再挪回来。"""
    try:
        mons = screen._hypr("monitors")
        m = next((m for m in mons if m.get("focused")), mons[0])
        mx, _my, mw, _mh = screen._mon_rect(m)
        (x, y), (ww, _wh) = w["at"], w["size"]
        nx = mx + 16 if sx > mx + mw / 2 else mx + mw - ww - 16
        if nx <= sx < nx + ww:
            return False  # 屏幕太窄，挪到另一边还是挡着
        dispatch(f"hl.dsp.window.move({{ x = {int(nx)}, y = {int(y)}, \"exact\", window = \"address:{w['address']}\" }})")
        _dodged.setdefault("address", w["address"])
        _dodged.setdefault("x", int(x))
        _dodged.setdefault("y", int(y))
        time.sleep(0.15)
        return True
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyError, StopIteration, IndexError, ValueError):
        return False


def _is_own_browser(w: dict | None) -> bool:
    return bool(w) and bool(OWN_BROWSER_RE.search(w.get("class") or "") or OWN_BROWSER_RE.search(w.get("initialClass") or ""))


def _hide_own_browser(w: dict) -> bool:
    """要点的地方被她自己的 Chrome 盖着：把它收到看不见的工作区（不切焦点），这轮做完、或者她又用浏览器时放回来。
    她用浏览器走 CDP 读页面，不靠窗口露在外面。"""
    try:
        ws = w.get("workspace") or {}
        dispatch(f"hl.dsp.window.move({{ workspace = \"{HIDE_WS}\", follow = false, window = \"address:{w['address']}\" }})")
        _hidden.setdefault(w["address"], str(ws.get("name") or ws.get("id") or "1"))
        time.sleep(0.15)
        return True
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyError):
        return False


def restore_own_browser() -> None:
    """收起来的 Chrome 放回原来的工作区。失败就算了。"""
    for addr, ws in list(_hidden.items()):
        try:
            dispatch(f"hl.dsp.window.move({{ workspace = \"{ws}\", follow = false, window = \"address:{addr}\" }})")
        except (RuntimeError, OSError, subprocess.SubprocessError):
            pass
    _hidden.clear()


def restore_own_windows() -> None:
    """为了点到下面的东西挪开、收起来的她自己的窗口（形象窗口、她的 Chrome）放回原处（brain 在一轮结束时调）。失败就算了。"""
    restore_own_browser()
    if not _dodged:
        return
    try:
        dispatch(f"hl.dsp.window.move({{ x = {_dodged['x']}, y = {_dodged['y']}, \"exact\", window = \"address:{_dodged['address']}\" }})")
    except (RuntimeError, OSError, subprocess.SubprocessError, KeyError):
        pass
    _dodged.clear()


def guard_point(sx: int, sy: int) -> dict | None:
    want = screen.LAST.get("window")
    w = _window_at(sx, sy)
    if _is_avatar(w) and _dodge_avatar(w, sx):
        w = _window_at(sx, sy)
    # 截的是别的窗口、上面却盖着她自己的 Chrome：收起来再看。截的就是 Chrome（或整屏上看到的是它）就是要点它，不收
    if want and _is_own_browser(w) and w.get("address") != want and _hide_own_browser(w):
        w = _window_at(sx, sy)
    if w and screen.blocked(w):
        raise Refused("那个位置是黑名单窗口（聊天、银行、密码之类），我不能点。")
    # 截图是单独截的某个窗口（grim -T，拍到的是整个窗口）：屏幕上那个位置要是被别的窗口盖着
    # （比如置顶的形象窗口、浮动窗口），点下去落在上面那个窗口上，不是截图里看到的东西
    if want and (w or {}).get("address") != want:
        over = f"{w.get('class', '')}：{w.get('title', '')}" if w else "别的东西"
        raise Refused(f"那个位置在屏幕上被「{over}」挡住了，点下去会点到它。先截整屏（look_screen 不带 window）看看实际的样子，或者把挡住的窗口挪开。")
    return w


# ---------------------------------------------------------------- 动作
def click(x: float, y: float, button: str = "left", double: bool = False) -> str:
    sx, sy = to_screen(x, y)
    restore_shot_focus()
    w = guard_point(sx, sy)
    dispatch(f"hl.dsp.cursor.move({_lua({'x': sx, 'y': sy})})")
    time.sleep(0.05)
    code = BUTTONS.get(button, BUTTONS["left"])
    for _ in range(2 if double else 1):
        _run(["ydotool", "click", code])
    where = f"{w.get('class', '')}：{w.get('title', '')}" if w else "桌面"
    return f"已在屏幕 ({sx},{sy}) {'双击' if double else '点击'}（{button}），那里是 {where}。要确认效果请再 look_screen。"


def scroll(x: float, y: float, direction: str = "down", amount: int = 3) -> str:
    sx, sy = to_screen(x, y)
    restore_shot_focus()
    guard_point(sx, sy)
    dispatch(f"hl.dsp.cursor.move({_lua({'x': sx, 'y': sy})})")
    amount = max(1, min(int(amount), 15))
    # ydotool 的滚轮 +1 是往上（evdev REL_WHEEL 正值 = 上），以前写反了：她说往下、页面往上走
    step = -1 if direction == "down" else 1
    for _ in range(amount):
        _run(["ydotool", "mousemove", "-w", "--", "0", str(step)])
    return f"已在 ({sx},{sy}) 向{'下' if direction == 'down' else '上'}滚动 {amount} 格。"


def parse_keys(spec: str) -> list[list[str]]:
    """"ctrl+c, Return" -> [["ctrl","c"], ["Return"]]。逗号或空格分隔多次按键。"""
    combos = []
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        keys = [k for k in part.split("+") if k]
        if not keys:
            continue
        *mods, key = keys
        bad = [m for m in mods if m.lower() not in MODS]
        if bad:
            raise Refused(f"不认识的修饰键：{bad}。可用 ctrl/shift/alt/super。")
        if len(key) > 1 and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,24}", key):
            raise Refused(f"「{key}」不是按键名，一个键都没按。要输入文字（网址、句子）用 type_text。")
        combos.append([MODS[m.lower()] for m in mods] + [KEY_ALIAS.get(key.lower(), key)])
    if not combos:
        raise Refused("没有要按的键。")
    if len(combos) > 20:
        raise Refused("一次最多按 20 组键。")
    return combos


BROWSER_RE = re.compile(r"chrome|chromium|firefox|brave|microsoft-edge|vivaldi|zen|librewolf", re.I)


def _canon(part: str) -> str:
    """一组按键的统一写法：control+W / win+q / shift+del -> ctrl+w / logo+q / shift+delete。
    不统一的话换个别名、换个顺序就绕过确认了。"""
    keys = [k for k in part.split("+") if k]
    if not keys:
        return ""
    *mods, key = keys
    mods = sorted({MODS.get(m.lower(), m.lower()) for m in mods})
    return "+".join(mods + [KEY_ALIAS.get(key.lower(), key).lower()])


# 浏览器里切/关/找回标签页的按键：关掉的标签 ctrl+shift+t 能找回来，她自己标了 risky 也不问（每关一个都要确认太烦）
TAB_KEYS = {"ctrl+w", "ctrl+tab", "ctrl+shift+tab", "ctrl+pagedown", "ctrl+pageup", "ctrl+shift+t"} | {f"ctrl+{i}" for i in range(1, 10)}


def is_browser(w: dict | None) -> bool:
    return bool(w and BROWSER_RE.search(f"{w.get('class', '')} {w.get('initialClass', '')}"))


def tab_keys_only(spec: str, w: dict | None) -> bool:
    """在浏览器里只是切换/关闭/找回标签页。"""
    parts = [c for p in re.split(r"[,\s]+", spec) if (c := _canon(p.strip()))]
    return bool(parts) and is_browser(w) and all(p in TAB_KEYS for p in parts)


def keys_risky(spec: str, w: dict | None = None) -> bool:
    parts = [c for p in re.split(r"[,\s]+", spec) if (c := _canon(p.strip()))]
    browser = is_browser(w)
    # 浏览器里 ctrl+w 只关一个标签页，ctrl+shift+t 能找回来，不用确认
    if any(p in RISKY_KEYS and not (browser and p == "ctrl+w") for p in parts):
        return True
    return bool(w and is_terminal(w) and any(p in SIGNAL_KEYS for p in parts))


def press_keys(spec: str, w: dict) -> str:
    combos = parse_keys(spec)
    _focus_for_input(w)
    for c in combos:
        *mods, key = c
        cmd = ["wtype"]
        for m in mods:
            cmd += ["-M", m]
        cmd += ["-k", key]
        for m in reversed(mods):
            cmd += ["-m", m]
        _run(cmd)
        time.sleep(0.03)
    return f"已在 {w.get('class')} 按下：{spec}"


def _paste(text: str, w: dict) -> None:
    """用剪贴板粘贴一段文字，粘完把原来的剪贴板（文字）放回去。"""
    try:
        old = _run(["wl-paste", "--no-newline", "--type", "text"], timeout=3)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        old = None  # 剪贴板是空的或者是图片：粘完清掉就行
    _run(["wl-copy", "--", text], timeout=5)
    time.sleep(0.08)
    mods = ["ctrl", "shift"] if is_terminal(w) else ["ctrl"]  # 终端里粘贴是 Ctrl+Shift+V
    cmd = ["wtype"]
    for m in mods:
        cmd += ["-M", m]
    cmd += ["-k", "v"]
    for m in reversed(mods):
        cmd += ["-m", m]
    _run(cmd)
    time.sleep(0.25)  # 等程序把剪贴板读走
    try:
        _run(["wl-copy", "--", old] if old else ["wl-copy", "--clear"], timeout=5)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        pass


def type_text(text: str, w: dict) -> str:
    _focus_for_input(w)
    if text.isascii():
        _run(["wtype", "--", text], timeout=30)
        return "已输入。"
    # 中文等非 ASCII 的字用 wtype 一个个敲会丢字（实测"中国"只打出"国"，"好玩的 搜笑 有趣视频"只剩"好玩的 搜"）：改用剪贴板粘贴
    body = text.rstrip("\n")
    try:
        _paste(body, w)
    except OSError:  # 没装 wl-clipboard：退回去一个个敲
        _run(["wtype", "--", text], timeout=30)
        return "已输入（没有 wl-copy，是一个字一个字敲的，中文可能丢字，看一眼截图）。"
    for _ in range(len(text) - len(body)):
        time.sleep(0.05)
        _run(["wtype", "-k", "Return"])
    return "已输入。"


# ---------------------------------------------------------------- 窗口
find_window = screen.find_window


def window_action(action: str, target: str = "") -> str:
    if action == "focus":
        w = find_window(target)
        if not w:
            return f"没找到和「{target}」匹配的窗口。可以先 list_windows 看看。"
        if screen_locked():
            return LOCKED_MSG
        dispatch(f"hl.dsp.focus({_lua({'window': 'address:' + w['address']})})")
        name = "（黑名单窗口）" if screen.blocked(w) else f"{w.get('class')}：{w.get('title')}"
        for _ in range(10):   # 确认真切过去了，不然她会以为切好了接着点
            time.sleep(0.05)
            if (screen._hypr("activewindow") or {}).get("address") == w["address"]:
                return f"已切到 {name}，在工作区 {w['workspace'].get('name', w['workspace'].get('id'))}。"
        return f"切换命令发了，但 {name} 没有到前台（当前窗口不是它）。别接着点它，告诉对方切不过去。"
    if action == "workspace":
        ws = int(target) if str(target).lstrip("-").isdigit() else str(target)
        dispatch(f"hl.dsp.focus({_lua({'workspace': ws})})")
        return f"已切到工作区 {target}。"
    if action == "move_to_workspace":
        ws = int(target) if str(target).lstrip("-").isdigit() else str(target)
        dispatch(f"hl.dsp.window.move({_lua({'workspace': ws, 'follow': False})})")
        return f"已把当前窗口移到工作区 {target}（人还留在这里）。"
    if action == "fullscreen":
        dispatch('hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })')
        return "已切换全屏。"
    if action == "close":
        if (target or "").strip():   # 指明关哪个：按地址关，不用先切过去，也不会关错
            w = find_window(target)
            if not w:
                return f"没找到和「{target}」匹配的窗口，没有关。可以先 list_windows 看看。"
            if NO_INPUT_RE.search(w.get("class") or ""):
                return "那是我自己的窗口，不关。"
            dispatch(f"hl.dsp.window.close({_lua({'window': 'address:' + w['address']})})")
            return f"已关掉 {w.get('class')}：{(w.get('title') or '')[:40]}。"
        dispatch("hl.dsp.window.close()")
        return "已关掉当前窗口。"
    if action == "launch":
        if not target.strip():
            return "launch 要给出命令，比如 firefox。"
        dispatch(f"hl.dsp.exec_cmd({_lua(target)})")
        return f"已启动：{target}。程序要过一会儿才出现，确认请 list_windows 或 look_screen。"
    return f"不认识的窗口动作 {action}。"
