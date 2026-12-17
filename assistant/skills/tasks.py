"""定时任务：提醒和主动要做的事。存在 tasks.json（不进 git）。

一个任务：{id, what, kind, time, days, minutes, at, next_run, created, last_run}
kind：
  once      at="YYYY-MM-DD HH:MM"         只跑一次，做完（done）才删掉
  daily     time="HH:MM"                  每天
  weekdays  time="HH:MM"                  周一到周五
  weekly    time="HH:MM" days=["mon",..]  每周这几天
  interval  minutes=N（至少 1）            每隔 N 分钟
服务没开着的时候错过的任务，下次启动后补跑一次（重复任务只补一次）。
"""
import json
import threading
import time
import uuid
from datetime import datetime, timedelta

from config import DATA

FILE = DATA / "tasks.json"
KINDS = ("once", "daily", "weekdays", "weekly", "interval")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MIN_INTERVAL = 1  # 调度线程 15 秒查一次，1 分钟是最细的；原来是 30（用户 2026-12-13 要求取消）
MAX_TASKS = 50
_lock = threading.Lock()
FMT = "%Y-%m-%d %H:%M"


_inflight: set[str] = set()  # 已经取出、还没做完的一次性任务（只在内存里：服务中途停了，重启后它们还在文件里，会补跑）


def _load() -> list[dict]:
    try:
        raw = FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    try:
        data = json.loads(raw)
        if not isinstance(data, list):
            raise ValueError("不是列表")
        return data
    except ValueError as e:
        # 文件坏了：留一份备份再当成空的，不然下次保存就把原来的任务全盖掉了
        bad = FILE.with_name(f"{FILE.name}.bad-{time.strftime('%Y%m%d-%H%M%S')}")
        try:
            bad.write_text(raw, encoding="utf-8")
            print(f"(tasks.json 读不出来：{e}。原文件另存为 {bad.name}，任务列表先当成空的)")
        except OSError:
            pass
        return []


def _save(tasks: list[dict]) -> None:
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def _hm(s: str) -> tuple[int, int]:
    h, m = s.strip().split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError
    return h, m


def next_run(t: dict, after: datetime) -> datetime | None:
    """after 之后（不含）下一次该跑的时间；once 已过就 None。"""
    k = t["kind"]
    if k == "once":
        at = datetime.strptime(t["at"], FMT)
        return at if at > after else None
    if k == "interval":
        return after + timedelta(minutes=t["minutes"])
    h, m = _hm(t["time"])
    allowed = {"daily": range(7), "weekdays": range(5)}.get(k) or [DAYS.index(d) for d in t["days"]]
    for i in range(0, 8):
        c = (after + timedelta(days=i)).replace(hour=h, minute=m, second=0, microsecond=0)
        if c > after and c.weekday() in allowed:
            return c
    return None


def describe(t: dict) -> str:
    k = t["kind"]
    when = {"once": lambda: t["at"], "daily": lambda: f"每天 {t['time']}", "weekdays": lambda: f"工作日 {t['time']}",
            "weekly": lambda: f"每周{'、'.join(t['days'])} {t['time']}", "interval": lambda: f"每 {t['minutes']} 分钟"}[k]()
    return f"#{t['id']} {when}：{t['what']}（下次 {t.get('next_run') or '无'}）"


def add(what: str, kind: str, at: str = "", time_: str = "", days=None, minutes: int = 0, now: datetime | None = None,
        in_minutes: float = 0, channel: str = "") -> str:
    """in_minutes：kind=once 时"多少分钟后"，由这里按现在的时间算（模型自己算时刻会算错，实测把 03:47 的"一分钟后"算成 03:46）。
    channel="phone"：对方在手机上让设的，到点只回手机（记在任务的 from 上）。"""
    now = now or datetime.now()
    what = (what or "").strip()
    if not what:
        return "任务内容不能是空的。"
    if kind not in KINDS:
        return f"kind 只能是 {'/'.join(KINDS)}。"
    t = {"id": uuid.uuid4().hex[:6], "what": what[:500], "kind": kind, "created": now.strftime(FMT)}
    if channel == "phone":
        t["from"] = "phone"
    try:
        if kind == "once" and in_minutes and float(in_minutes) > 0:
            when = (now + timedelta(minutes=float(in_minutes), seconds=30)).replace(second=0, microsecond=0)  # 四舍五入到分钟
            if when <= now:
                when += timedelta(minutes=1)
            t["at"] = when.strftime(FMT)
        elif kind == "once":
            t["at"] = datetime.strptime(at.strip().replace("T", " ")[:16], FMT).strftime(FMT)
        elif kind == "interval":
            t["minutes"] = int(minutes)
            if t["minutes"] < MIN_INTERVAL:
                return f"间隔至少 {MIN_INTERVAL} 分钟。"
        else:
            _hm(time_)
            t["time"] = time_.strip()
            if kind == "weekly":
                t["days"] = [d.lower()[:3] for d in (days or [])]
                if not t["days"] or any(d not in DAYS for d in t["days"]):
                    return f"weekly 要给 days，取值 {'/'.join(DAYS)}。"
    except (ValueError, TypeError):
        return "时间格式不对：once 用 YYYY-MM-DD HH:MM，其他用 HH:MM。"
    nr = next_run(t, now)
    if nr is None:
        return f"{t['at']} 已经过去了，换个时间吧。"
    t["next_run"] = nr.strftime(FMT)
    with _lock:
        tasks = _load()
        if len(tasks) >= MAX_TASKS:
            return f"已经有 {MAX_TASKS} 个任务了，先删掉一些。"
        tasks.append(t)
        _save(tasks)
    return "已设好：" + describe(t)


def listing() -> str:
    with _lock:
        tasks = _load()
    return "\n".join(describe(t) for t in sorted(tasks, key=lambda t: t["next_run"])) or "现在没有定时任务。"


def cancel(task_id: str) -> str:
    task_id = task_id.strip().lstrip("#")
    with _lock:
        tasks = _load()
        keep = [t for t in tasks if t["id"] != task_id]
        if len(keep) == len(tasks):
            return f"没有 #{task_id} 这个任务。"
        _save(keep)
    return f"已取消 #{task_id}。"


def pop_due(now: datetime | None = None) -> list[tuple[dict, int]]:
    """取出到点的任务并排好下一次。返回 [(任务, 晚了几分钟)]。"""
    now = now or datetime.now()
    due = []
    with _lock:
        tasks = _load()
        keep = []
        for t in tasks:
            nr = datetime.strptime(t["next_run"], FMT)
            if nr > now:
                keep.append(t)
                continue
            if t["kind"] == "once":
                # 先留在文件里，做完（done）才删：取出来到真正提醒之间服务停了，重启后还能补上
                keep.append(t)
                if t["id"] not in _inflight:
                    _inflight.add(t["id"])
                    due.append((dict(t), int((now - nr).total_seconds() // 60)))
                continue
            due.append((dict(t), int((now - nr).total_seconds() // 60)))
            t["last_run"] = now.strftime(FMT)
            nxt = next_run(t, now)
            if nxt is not None:
                t["next_run"] = nxt.strftime(FMT)
                keep.append(t)
        if due:
            _save(keep)
    return due


def done(task_id: str) -> None:
    """一次性任务做完了（提醒已经说出口，或者已经用通知告诉对方）：这时才从文件里删。重复任务不用管。"""
    with _lock:
        _inflight.discard(task_id)
        tasks = _load()
        keep = [t for t in tasks if not (t["id"] == task_id and t["kind"] == "once")]
        if len(keep) != len(tasks):
            _save(keep)


def prompt(t: dict, late: int) -> str:
    """到点时交给大脑的话。说清楚这是她自己之前设的任务，不是用户刚说的。"""
    late_note = f"（服务没开着，晚了 {late} 分钟）" if late >= 5 else ""
    return (f"【定时任务 #{t['id']}，是你之前替对方设的，不是对方刚说的话{late_note}】{t['what']}\n"
            "现在去做；做完用一两句话告诉对方。只是提醒的话，就像女朋友那样自然地提醒一句。\n"
            "要是这次是去看看、盯着什么，看到的和你上次告诉对方的一样、没有新情况，就只回复「（不打扰）」：对方不会收到，也就不会被同一句话吵好几遍。"
            "提醒对方做事的任务不能这样，到点就要说。")
