"""自主行为日报：她自己做了什么、成没成（对方不在场时发生的事，事后能一眼看清）。

数据全来自操作日志（logs/日期.jsonl）：服务在每次自主轮次前记一条起因（proactive / together / self_start / task），
Brain.ask 在每轮结束时记一条 turn（什么轮、回答、用了哪些工具、哪些没成、出错、被打断、花费）。这里按顺序把两者配起来。
只读日志，不调 Claude、不改任何东西。

用法（在 assistant/ 下）：
  .venv/bin/python -m mind.report            # 今天
  .venv/bin/python -m mind.report 2026-12-14 # 某一天
  .venv/bin/python -m mind.report --days 14  # 最近 14 天的汇总（新功能有没有人用、可不可靠：CLAUDE.md「控制技术债」）
"""
import collections
import datetime as dt
import json
import sys
from pathlib import Path

# 起因记录 → 它引出的那一轮的 kind
CAUSE = {"proactive": "proactive", "together": "proactive", "self_start": "self", "task": "task"}
WATCH_TOOLS = ("table", "script", "job", "my_wants", "send_to_phone", "together", "ledger", "ui", "browser")  # 要看有没有人用的工具


def _log_dir() -> Path:
    from core import executor
    return executor.LOG_DIR


def load(day: str, log_dir: Path | None = None) -> list[dict]:
    f = (log_dir or _log_dir()) / f"{day}.jsonl"
    out = []
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    return out


def pair(recs: list[dict]) -> list[dict]:
    """把每轮（turn 记录，轮次种类在 turn 字段）和引出它的起因按先后配起来；这一轮里的说到做到核对（saydo）、反复失败（check）也挂上。"""
    waiting: dict[str, collections.deque] = collections.defaultdict(collections.deque)
    extra: list[dict] = []
    out = []
    for r in recs:
        k = r.get("kind")
        if k in CAUSE:
            waiting[CAUSE[k]].append(r)
        elif k in ("saydo", "check"):
            extra.append(r)
        elif k == "turn":
            tk = r.get("turn", "user")
            cause = waiting[tk].popleft() if waiting[tk] else None
            out.append({**r, "ts": (cause or r).get("ts", ""), "cause": cause, "extra": extra})  # 时间写开始的时候
            extra = []
    # 有起因、没有结果的（2026-12-14 以前还不记每轮结果；或者服务在那一轮中途停了）也列出来
    out += [{"turn": tk, "ts": c.get("ts", ""), "cause": c, "missing": True, "tools": []} for tk, q in waiting.items() for c in q]
    return sorted(out, key=lambda t: t.get("ts", ""))


def _hm(r: dict | None) -> str:
    return (r or {}).get("ts", "")[11:16]


def _tools(t: dict) -> str:
    """用了哪些工具：browser×3、web_search（没成 1）"""
    c, bad = collections.Counter(n for n, _f in t.get("tools", [])), collections.Counter(n for n, f in t.get("tools", []) if f)
    return "、".join(f"{n}{'×' + str(k) if k > 1 else ''}{f'（没成 {bad[n]}）' if bad[n] else ''}" for n, k in c.items()) or "没用工具"


def _outcome(t: dict) -> str:
    """这一轮的结果，一眼看出成没成。"""
    if t.get("missing"):
        return "（没有结果记录）"
    if t.get("error"):
        return f"❌ 调用出错：{t['error'][:60]}"
    if t.get("interrupted"):
        return "⏸ 被打断"
    reply = (t.get("reply") or "").replace("\n", " ")
    if t.get("turn") == "proactive" and not reply:
        return "🤐 决定不打扰"
    bad = sum(1 for _n, f in t.get("tools", []) if f)
    return f"{'⚠️ ' if bad else ''}「{reply[:90]}{'…' if len(reply) > 90 else ''}」"


def _line(t: dict, what: str) -> str:
    extra = []
    for e in t.get("extra", []):
        if e.get("kind") == "saydo":
            extra.append(f"说了没做、补了一次机会（{'、'.join(e.get('found', []))}）")
        elif e.get("kind") == "check":
            extra.append(f"{e.get('name')} 原样做了 {e.get('times')} 次、没成 {e.get('failed')} 次")
    tail = f"；{'；'.join(extra)}" if extra else ""
    if t.get("missing"):
        return f"- {_hm(t)} {what} {_outcome(t)}"
    return f"- {_hm(t)} {what}\n  {_tools(t)} → {_outcome(t)}{tail}（{t.get('sec', 0):g} 秒，${t.get('usd', 0):.4f}）"


def _task_lines(task: list[dict]) -> list[str]:
    """定时任务按编号合并：每 5 分钟一次的巡看一天上百次，一个编号一行（几次、什么时候、没成几次、最后一次的结果）。"""
    by = collections.defaultdict(list)
    for t in task:
        by[(t.get("cause") or {}).get("id", "?")].append(t)
    out = []
    for tid, ts in by.items():
        c = ts[0].get("cause") or {}
        what = f"#{tid} {c.get('what', ts[0].get('text', ''))[:70]}"
        if len(ts) == 1:
            out.append(_line(ts[0], what))
            continue
        bad = sum(1 for t in ts if t.get("error") or any(f for _n, f in t.get("tools", [])))
        last = next((t for t in reversed(ts) if not t.get("missing")), None)
        out.append(f"- {_hm(ts[0])}–{_hm(ts[-1])} {what}\n  共 {len(ts)} 次" + (f"，出错或有一步没成 {bad} 次" if bad else "")
                   + (f"；最后一次 → {_outcome(last)}" if last else "（没有结果记录）"))
    return out


def day(day: str, log_dir: Path | None = None) -> str:
    recs = load(day, log_dir)
    turns = pair(recs)
    groups = collections.defaultdict(list)
    for t in turns:
        c = t.get("cause") or {}
        groups["together" if c.get("kind") == "together" else t["turn"]].append(t)
    pro, watch, self_, task = groups["proactive"], groups["together"], groups["self"], groups["task"]
    shared = [t for t in turns for n, f in t.get("tools", []) if n == "send_to_phone" and not f]
    usd = sum(t.get("usd", 0) for t in turns if t["turn"] != "user")
    cnt = collections.Counter(r.get("kind") for r in recs)
    head = (f"# 自主行为日报 {day}\n\n"
            f"和对方聊了 {len(groups['user'])} 轮。她自己：主动开口 {cnt['proactive']} 次（说了 {sum(1 for t in pro if t.get('reply'))}）、"
            f"自己去做事 {cnt['self_start']} 次、陪看瞄了 {cnt['together']} 次（说话 {sum(1 for t in watch if t.get('reply'))}）、"
            f"定时任务 {cnt['task']} 次、发到手机 {len(shared)} 条；自主轮次花费 ${usd:.3f}。")
    if any(t.get("missing") for t in turns) and not any(r.get("kind") == "turn" for r in recs):
        head += "\n（这一天还没有每轮结果的记录——2026-12-14 才开始记，只看得到起因。）"
    parts = [head]
    sections = [("主动开口", pro, lambda t: f"[{(t.get('cause') or {}).get('rule', '?')}] {(t.get('cause') or {}).get('why', '')[:80]}"),
                ("自己去做的事", self_, lambda t: f"想做：{(t.get('cause') or {}).get('want', '（没记下起因）')[:80]}"),
                ("陪看", watch, lambda t: f"第 {(t.get('cause') or {}).get('n', '?')} 次瞄一眼"),
                ("定时任务", task, lambda t: f"#{(t.get('cause') or {}).get('id', '?')} {(t.get('cause') or {}).get('what', t.get('text', ''))[:80]}")]
    for title, items, what in sections:
        if items:
            lines = _task_lines(items) if title == "定时任务" else [_line(t, what(t)) for t in items]
            parts.append(f"## {title}\n" + "\n".join(lines))
    other = [f"- {_hm(r)} 记下要准备的纪念日：{'、'.join(map(str, r.get('added', [])))}" for r in recs if r.get("kind") == "occasions"]
    if cons := [r for r in recs if r.get("kind") == "consolidate"]:
        other.append(f"- 整理记忆 {len(cons)} 次（{_hm(cons[0])}–{_hm(cons[-1])}），记下 {sum(len(r.get('saved') or []) for r in cons)} 条、"
                     f"合并掉 {sum(len(r.get('forgot') or []) for r in cons)} 条")
    if other:
        parts.append("## 别的\n" + "\n".join(other))
    stuck = [t for t in turns if t["turn"] != "user" and (t.get("error") or any(f for _n, f in t.get("tools", [])))]
    if stuck:
        parts.append(f"## 要留意\n自主轮次里有 {len(stuck)} 次出错或有一步没成，见上面带 ❌ / ⚠️ 的。")
    return "\n\n".join(parts) + "\n"


def summary(days: int = 14, log_dir: Path | None = None, today: dt.date | None = None) -> str:
    """最近几天的汇总：每天各种自主行为几次，和要看有没有人用的工具被调用了几次（不分是谁让的）。"""
    today = today or dt.date.today()
    rows, tool_use = [], collections.Counter()
    for i in range(days - 1, -1, -1):
        d = (today - dt.timedelta(days=i)).isoformat()
        recs = load(d, log_dir)
        if not recs:
            continue
        k = collections.Counter(r.get("kind") for r in recs)
        turns = pair(recs)
        bad = sum(1 for t in turns if t["turn"] != "user" and (t.get("error") or any(f for _n, f in t.get("tools", []))))
        tool_use.update(r.get("name") for r in recs if r.get("kind") == "tool")
        rows.append(f"| {d} | {k['proactive']} | {k['self_start']} | {k['together']} | {k['task']} | {k['saydo']} | {bad} |")
    head = (f"# 最近 {days} 天的自主行为\n\n| 日期 | 主动开口 | 自己做事 | 陪看 | 定时任务 | 说到做到补救 | 出错/没成 |\n"
            "|---|---|---|---|---|---|---|\n")
    tools = "、".join(f"{n} {tool_use[n]}" for n in WATCH_TOOLS)
    return head + ("\n".join(rows) or "（这几天没有日志）") + f"\n\n要看有没有人用的工具，调用次数：{tools}\n"


def main(argv: list[str]) -> int:
    if argv[:1] == ["--days"]:
        print(summary(int(argv[1]) if len(argv) > 1 else 14))
    else:
        print(day(argv[0] if argv else dt.date.today().isoformat()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
