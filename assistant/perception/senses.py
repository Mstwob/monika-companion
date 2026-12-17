"""感知的补充：presence.py 看光标和当前窗口，这里看别的——键盘有没有在打字、在放什么、窗口是不是全屏、
声音从哪出来、电量，以及今天是什么日子（周末、节日、快到的节日）。

全部只在内存里，不落盘；拿不到的（没装 playerctl、台式机没电池）就当没有。`.env` 里 MONIKA_AWARE=0 时 presence 不采样，这里也不用。
- 键盘：读 /proc/interrupts 里笔记本键盘（i8042）的中断计数，只看数字变没变，不知道按了什么键。外接 USB 键盘看不到（只用外接键盘时还是可能被当成离开）。
- 在放什么：playerctl（MPRIS），黑名单里的窗口（screen_blocklist.txt）对应的播放器不报标题。
- 放进每轮背景的那几行由 summary() 给；节日 / 星期几由 when() 给。
"""
import datetime as dt
import re
import subprocess
import time
from pathlib import Path

from perception import screen

MEDIA_EVERY = 60   # 放什么、耳机、电量这些一分钟看一次
_cache: dict = {"t": 0.0, "v": {}}

WEEKDAYS = "一二三四五六日"

# 公历节日（每年同一天）
SOLAR = {(1, 1): "元旦", (2, 14): "情人节", (3, 8): "妇女节", (4, 1): "愚人节", (5, 1): "劳动节", (5, 20): "520",
         (6, 1): "儿童节", (10, 1): "国庆节", (10, 31): "万圣节", (12, 24): "平安夜", (12, 25): "圣诞节", (12, 31): "跨年夜"}
# 农历节日换算成公历：没有农历库，手写几年的（过了 2028 年要补）
LUNAR = {
    "2027-02-05": "除夕", "2027-02-06": "春节", "2027-02-20": "元宵节", "2027-06-09": "端午节", "2027-08-08": "七夕", "2027-09-15": "中秋节",
    "2028-01-25": "除夕", "2028-01-26": "春节", "2028-02-09": "元宵节", "2028-05-28": "端午节", "2028-08-26": "七夕", "2028-10-03": "中秋节",
}


def festival(day: dt.date) -> str:
    return LUNAR.get(day.isoformat()) or SOLAR.get((day.month, day.day), "")


def part_of_day(h: int) -> str:
    return ("凌晨" if h < 5 else "清早" if h < 8 else "上午" if h < 11 else "中午" if h < 13 else "下午" if h < 18
            else "傍晚" if h < 19 else "晚上" if h < 23 else "深夜")


def when(now: dt.datetime | None = None) -> str:
    """'2026-12-13 22:54 星期日（周末，晚上）；12 天后是圣诞节'"""
    now = now or dt.datetime.now()
    wd = now.weekday()
    tags = ["周末" if wd >= 5 else "工作日", part_of_day(now.hour)]
    if f := festival(now.date()):
        tags.insert(0, f"今天是{f}")
    line = f"{now:%Y-%m-%d %H:%M} 星期{WEEKDAYS[wd]}（{'，'.join(tags)}）"
    soon = []
    for k in range(1, 8):
        if f := festival(now.date() + dt.timedelta(days=k)):
            day = {1: "明天", 2: "后天"}.get(k, f"{k} 天后")
            soon.append(f"{day}是{f}")
    return line + ("；" + "，".join(soon) if soon else "")


# ------------------------------------------------------------ 键盘
IRQ_FILE = Path("/proc/interrupts")


def input_count() -> int | None:
    """笔记本内置键盘/触摸板（i8042）的中断总数；读不到返回 None。"""
    try:
        total = 0
        for line in IRQ_FILE.read_text().splitlines():
            if "i8042" in line:
                total += sum(int(x) for x in line.split(":", 1)[1].split() if x.isdigit())
        return total or None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------ 放什么、声音、电量
def _run(cmd: list[str], timeout: float = 2) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _left(length: str, position: str) -> str:
    """还剩多久（playerctl 给的是微秒）；直播、读不到时长的返回空。"""
    try:
        sec = (int(float(length)) - int(float(position))) / 1e6
    except ValueError:
        return ""
    return f"（还剩约 {max(1, round(sec / 60))} 分钟）" if int(float(length)) > 0 and sec >= 0 else ""


def _media() -> str:
    out = _run(["playerctl", "-a", "metadata", "--format",
                "{{status}}\t{{playerName}}\t{{artist}}\t{{title}}\t{{mpris:length}}\t{{position}}"])
    playing = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) != 6 or parts[0] != "Playing":
            continue
        _st, player, artist, title, length, position = parts
        if screen.blocked({"class": player, "title": title}):
            playing.append(f"{player} 在放东西")
            continue
        what = " - ".join(x for x in (artist.strip(), title.strip()) if x)[:60]
        playing.append(f"{player} 在放：{what}{_left(length, position)}" if what else f"{player} 在放东西")
    return "；".join(playing[:2])


def _audio() -> str:
    out = _run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"])
    desc = re.search(r'node\.description = "([^"]*)"', out)
    bus = re.search(r'device\.bus = "([^"]*)"', out)
    name = (desc.group(1) if desc else "").lower()
    if (bus and bus.group(1) == "bluetooth") or "bluez" in out:
        where = "蓝牙耳机/音箱"
    elif "headphone" in name or "headset" in name or "耳机" in name:
        where = "耳机"
    elif bus and bus.group(1) == "usb":
        where = "USB 音频设备"
    else:
        where = "电脑扬声器" if out else ""
    muted = "MUTED" in _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    return (where + ("（静音）" if muted else "")) if where else ""


def _battery() -> str:
    for bat in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            pct = int((bat / "capacity").read_text().strip())
            status = (bat / "status").read_text().strip()
        except (OSError, ValueError):
            continue
        if status == "Discharging" and pct <= 25:
            return f"笔记本电量只剩 {pct}%，没插电"
        return ""
    return ""


def snapshot(force: bool = False) -> dict:
    """{media, audio, battery}，一分钟取一次。"""
    now = time.time()
    if force or now - _cache["t"] >= MEDIA_EVERY:
        _cache.update(t=now, v={"media": _media(), "audio": _audio(), "battery": _battery()})
    return _cache["v"]


def summary(window: dict | None = None) -> str:
    """放进"对方现在"后面的一两行。window：当前窗口（hyprctl activewindow），用来看是不是全屏。"""
    v = snapshot()
    bits = []
    if window and window.get("fullscreen") and not screen.blocked(window):
        bits.append("当前窗口是全屏的")
    if v.get("media"):
        bits.append(v["media"] + (f"，声音从{v['audio']}出来" if v.get("audio") else ""))
    elif v.get("audio") and "耳机" in v["audio"]:
        bits.append(f"戴着{v['audio']}")
    if v.get("battery"):
        bits.append(v["battery"])
    return "；".join(bits) + ("。" if bits else "")
