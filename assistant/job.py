"""手上正在做的一件长事（要走很多步的）：目标、步骤、做到哪了，存在 .runtime/job.json。

为什么要有：一轮最多 MAX_STEPS 步，她没有写下来的计划和进度；步数用完、被打断、服务重启，事情就断了，
她自己也说不清做到哪。现在她动手前把目标和步骤记下来（工具 job），做完一步勾一步：
- 步数用完时，只要这一段里勾掉过步骤（有进展），代码自动给她续上一段（最多 JOB_ROUNDS 段）；
- 被打断、出错、服务重启后，system 里带着「手上没做完的事」，对方说一声"继续"她就从没勾的那步接着做。
同一时间只有一件。超过 STALE 秒没动过的不再提（事情多半已经变了）。
"""
import json
import time

from config import RUNTIME

FILE = RUNTIME / "job.json"
STALE = 24 * 3600
MAX_STEPS = 12   # 一件事最多列这么多步
ACTIONS = ("start", "done", "note", "finish", "drop")


def load() -> dict | None:
    try:
        j = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(j, dict) or not j.get("goal") or time.time() - j.get("updated", 0) > STALE:
        return None
    return j


def _save(j: dict | None) -> None:
    try:
        if j is None:
            FILE.unlink(missing_ok=True)
            return
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(j, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(FILE)
    except OSError as e:
        print(f"(进度存不下来: {e})")


def progress() -> int:
    """勾掉了几步（没有在做的事 = -1）。一轮里前后比一下就知道有没有进展。"""
    j = load()
    return -1 if j is None else sum(1 for s in j["steps"] if s.get("done"))


def left() -> int:
    j = load()
    return 0 if j is None else sum(1 for s in j["steps"] if not s.get("done"))


def tool(args: dict) -> str:
    """工具 job：start（目标 + 步骤）/ done（勾掉第几步，可带 note）/ note（只记一句现在的情况）/ finish（做完了）/ drop（不做了）。"""
    act = str(args.get("action") or "")
    if act not in ACTIONS:
        return f"没做成：action 只能是 {' / '.join(ACTIONS)}"
    j = load()
    now = time.time()
    if act == "start":
        goal = str(args.get("goal") or "").strip()
        steps = [str(s).strip() for s in (args.get("steps") or []) if str(s).strip()][:MAX_STEPS]
        if not goal or not steps:
            return "没做成：start 要给 goal（对方要的结果）和 steps（打算怎么做，一步一句）"
        old = f"（原来没做完的「{j['goal']}」被这件事替换了）" if j and left() else ""
        _save({"goal": goal[:200], "steps": [{"text": s[:120], "done": False} for s in steps], "note": "", "started": now, "updated": now})
        return f"记下了：{goal}，共 {len(steps)} 步。做完一步用 job done 勾一步。{old}"
    if j is None:
        return "没找到正在做的事（没记过，或者已经做完了）。"
    if act in ("finish", "drop"):
        _save(None)
        return "好，这件事记成做完了。" if act == "finish" else "好，这件事不做了，进度已经清掉。"
    if note := str(args.get("note") or "").strip():
        j["note"] = note[:300]
    if act == "done":
        marked = []
        for n in args.get("steps") or ([args["step"]] if args.get("step") else []):
            try:
                i = int(n) - 1
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(j["steps"]):
                j["steps"][i]["done"] = True
                marked.append(i + 1)
        if not marked:
            return f"没做成：done 要给 steps（第几步，从 1 数，一共 {len(j['steps'])} 步）"
    j["updated"] = now
    _save(j)
    rest = [i + 1 for i, s in enumerate(j["steps"]) if not s.get("done")]
    return ("都勾完了：核实一下结果，然后 job finish。" if not rest else f"记下了。还剩第 {'、'.join(map(str, rest))} 步。")


def touch(note: str) -> None:
    """代码记一句（被打断了、步数用完了、出错了），让下次接着做时知道是怎么停下的。"""
    j = load()
    if j:
        j["stopped"] = note
        _save(j)


def text() -> str:
    """放进 system 的「手上没做完的事」。没有就空串。"""
    j = load()
    if j is None:
        return ""
    lines = [f"目标：{j['goal']}（{time.strftime('%m-%d %H:%M', time.localtime(j.get('started', 0)))} 开始）"]
    lines += [f"{'✓' if s.get('done') else '□'} {i + 1}. {s['text']}" for i, s in enumerate(j["steps"])]
    if j.get("note"):
        lines.append(f"当时记的情况：{j['note']}")
    if j.get("stopped"):
        lines.append(f"上次停下是因为：{j['stopped']}")
    return "\n".join(lines)
