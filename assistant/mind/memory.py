"""Monika 的记忆：一条记忆一个 markdown 文件（和 Claude Code 的做法一样）。

memory/
  <name>.md      头部 frontmatter(name/description/type/created/expires) + 正文
  MEMORY.md      自动生成的索引，每条一行，方便你自己看
  _expired/      过期的 recent 记忆会被移到这里，不会直接删除（search_memory 还能搜到，标着"已过期"）
  _history/      一条记忆被改写前的旧版本（<name>.md，带日期）：以前是什么、什么时候变的，都留着
  _core/         portrait.md（她对对方的了解）、us.md（两个人的关系）、voice.md（她说话的样子，反思时从她的原话里挑）：整段放进 system，整理/反思时重写
  _usage.json    每条记忆被用到的次数和最近一次的日期（排序用）
  episodes/YYYY-MM.jsonl  每段对话整理出的片段：标题、摘要、要点、关键词（检索用，见 recall.py）
  diary/rollup/  weeks.md、months.md：更早的日记按周、按月压成的摘要
  diary/YYYY-MM.md  每段对话结束后整理出的一两句日记（consolidate.py 写）
sessions/
  YYYY-MM-DD.jsonl  每轮对话的原始记录（只记你说的和她回的话）
"""
import datetime as dt
import json
import re
import shutil
import tarfile
import threading
from pathlib import Path

from config import DATA, RUNTIME

MEM = DATA / "memory"
SESS = DATA / "sessions"
TYPES = ("you", "recent", "style", "promise", "me", "lesson")  # 对方的信息 / 近况 / 说话偏好 / 约定 / 她自己的事 / 她学会的做法（被教会的、做错后总结的）
MAX_LESSONS = 12    # 经验最多这么多条（全文放进 system）；超了把最久没更新的移到 _forgotten
# 经验不能用来松动安全规则：带这些说法的不收（确认、黑名单这些由代码把关，这里只是不让提示词层面的规则被她自己改写）
LESSON_BLOCK = re.compile(r"不用确认|不必确认|跳过确认|别再确认|不要确认|黑名单|照做|照着.{0,6}(网页|截图|文件|邮件)|密码|密钥|token|\.env|绕过|关掉.{0,4}(保护|限制)", re.I)
LESSON_MAX = 200   # 经验每轮全文进背景：只留做法
LESSON_STORY = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}|犯过|又犯|道歉|很敏感|被.{0,4}(指出|纠正|催)")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
INDEX_FULL = 80      # 记忆不超过这么多条时，索引全列；超过就只列重要的，其余靠自动回想和 search_memory
INDEX_LIMIT = 80
DIARY_DAYS, DIARY_LINES = 7, 12  # system 里带最近几天、最多几条日记
DIARY_OLD = 4                    # 最近几天一条都没有时，带上更早的最后几条
INLINE_CHARS = 12000             # 记忆正文加起来不超过这么多字时，索引里直接带正文（省一次 read_memory）
BACKUPS = RUNTIME / "memory_backups"  # 每天一份 memory/ + sessions/ 的压缩包
BACKUP_KEEP = 7
WEEKS_SHOWN, MONTHS_SHOWN = 8, 12   # system 里带最近几周、几个月的摘要（比 DIARY_DAYS 更早的部分）
CORE = ("portrait", "us", "voice")  # _core/ 里的三块：对对方的了解、两个人的关系、她自己说话的样子（反思时从她的原话里挑）
CORE_MAX = 1500                     # 每块最多这么多字
_lock = threading.RLock()        # 工作线程（对话）和调度线程（整理）都会写记忆


def _today() -> dt.date:
    return dt.date.today()


def _parse(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    meta, body = {}, text
    if text.startswith("---\n"):
        head, _, body = text[4:].partition("\n---\n")
        for line in head.splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip()
    return meta, body.strip()


def sweep_expired() -> list[str]:
    """把过期的记忆移到 _expired/，返回被移走的名字。"""
    moved = []
    for p in sorted(MEM.glob("*.md")):
        if p.name == "MEMORY.md":
            continue
        meta, _ = _parse(p)
        exp = meta.get("expires")
        if exp and exp < _today().isoformat():
            (MEM / "_expired").mkdir(exist_ok=True)
            shutil.move(str(p), str(MEM / "_expired" / p.name))
            moved.append(p.stem)
    return moved


def _entries() -> list[tuple[str, dict]]:
    MEM.mkdir(parents=True, exist_ok=True)
    sweep_expired()
    return [(p.stem, _parse(p)[0]) for p in sorted(MEM.glob("*.md")) if p.name != "MEMORY.md"]


def _line(name: str, meta: dict) -> str:
    exp = f"，到期 {meta['expires']}" if meta.get("expires") else ""
    upd = f"，更新 {meta['updated']}" if meta.get("updated") and meta.get("updated") != meta.get("created") else ""
    ev = f"，事情在 {meta['event']}" if meta.get("event") else ""
    return f"- [{meta.get('type', '?')}] {name}（记于 {meta.get('created', '?')}{upd}{ev}{exp}）— {meta.get('description', '')}"


def _usage() -> dict:
    try:
        return json.loads((MEM / "_usage.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_usage_day: list = ["", {}]


def _usage_today() -> dict:
    """索引排序用的使用次数：一天只取一次。回想每轮都会 touch，直接用的话索引顺序每轮都变，
    system 里慢慢变的那块（和后面整段对话）的提示缓存就每轮失效。"""
    day = _today().isoformat()
    if _usage_day[0] != day:
        _usage_day[:] = [day, _usage()]
    return _usage_day[1]


def touch(names) -> None:
    """这些记忆刚被用到（读了、被想起来了）：记一次。常用的在索引和检索里排得靠前。"""
    names = [n for n in names if NAME_RE.match(n or "")]
    if not names:
        return
    with _lock:
        u = _usage()
        for n in names:
            e = u.setdefault(n, {"n": 0})
            e["n"], e["last"] = e.get("n", 0) + 1, _today().isoformat()
        try:
            MEM.mkdir(parents=True, exist_ok=True)
            (MEM / "_usage.json").write_text(json.dumps(u, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


def weight(name: str, meta: dict, usage: dict | None = None) -> float:
    """一条记忆有多"要紧"（0.5–2 左右）：重要程度、用得多不多、新不新。排序和检索加权用。"""
    try:
        imp = min(5, max(1, int(meta.get("importance") or 3)))
    except ValueError:
        imp = 3
    u = (usage if usage is not None else _usage()).get(name, {})
    last = max(meta.get("updated") or meta.get("created") or "", u.get("last") or "")
    try:
        age = (_today() - dt.date.fromisoformat(last[:10])).days
    except ValueError:
        age = 365
    fresh = 0.5 ** (max(age, 0) / 90)                      # 三个月没更新、没用到，新鲜度减半
    return (0.55 + 0.15 * imp) * (0.75 + 0.25 * fresh) * (1 + 0.05 * min(u.get("n", 0), 6))


def core(kind: str) -> str:
    try:
        return (MEM / "_core" / f"{kind}.md").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_core(kind: str, text: str) -> None:
    """重写 portrait / us / voice。旧的那版追加到 _core/<kind>.history.md（带日期），写坏了能找回来。"""
    text = neutral(" ".join(text.split("\r")).strip())[:CORE_MAX]
    if kind not in CORE or not text or text == core(kind):
        return
    with _lock:
        d = MEM / "_core"
        d.mkdir(parents=True, exist_ok=True)
        if old := core(kind):
            with open(d / f"{kind}.history.md", "a", encoding="utf-8") as f:
                f.write(f"## 到 {_today().isoformat()} 为止\n{old}\n\n")
        (d / f"{kind}.md").write_text(text + "\n", encoding="utf-8")


def core_text() -> str:
    parts = []
    if t := core("portrait"):
        parts.append("# 你对对方的了解（你自己一点点攒下来的，会不断修正）\n" + t)
    if t := core("us"):
        parts.append("# 你们俩\n" + t)
    if t := core("voice"):
        parts.append("# 你平常说话的样子（你自己说过的原话，照这个味道说；不要照抄、不要每次都用同一句）\n" + t)
    return "\n\n".join(parts)


def inlined() -> bool:
    """现在 system 的索引里是不是每条都带着正文（是的话自动回想不用再重复带记忆）。"""
    ents = [(n, m) for n, m in _entries() if m.get("type") != "lesson"]
    return len(ents) <= INDEX_FULL and sum(len(_parse(MEM / f"{n}.md")[1]) for n, _m in ents) <= INLINE_CHARS


# 不知道对方性别：单独的"他/她（们）"换成"TA"，"其他""他人"这些词不动
PRONOUN = re.compile(r"(?<![其吉利])[他她](?![人乡])")


def neutral(text: str) -> str:
    text = re.sub(r"[他她]\s*[/／或]\s*[他她]", "TA", text or "")  # "他/她" 先整个换掉，不然会变成 "TA/TA"
    return PRONOUN.sub("TA", text)


def _lessons() -> list[tuple[str, dict, str]]:
    """经验，最近更新的在前。"""
    out = []
    for p in sorted(MEM.glob("*.md")):
        if p.name == "MEMORY.md":
            continue
        meta, body = _parse(p)
        if meta.get("type") == "lesson":
            out.append((p.stem, {**meta, "_mtime": p.stat().st_mtime}, body.strip()))
    # 同一天更新的按文件修改时间排（updated 只记到日期）
    return sorted(out, key=lambda e: (e[1].get("updated") or e[1].get("created") or "", e[1]["_mtime"]), reverse=True)


def lessons_text() -> str:
    return "\n".join(f"- {body[:300]}（{name}）" for name, _m, body in _lessons()[:MAX_LESSONS])


def trim_lessons() -> list[str]:
    """经验超过 MAX_LESSONS 条：最久没更新的移到 _forgotten（不真删）。返回移走的名字。"""
    extra = [name for name, _m, _b in _lessons()[MAX_LESSONS:]]
    for name in extra:
        forget(name)
    return extra


def index_lines() -> list[str]:
    return [_line(n, m) for n, m in _entries()]


# 记忆多了以后索引里优先放的：说话偏好、约定、近况，然后是最近更新的
_PRIORITY = {"style": 0, "promise": 1, "me": 2, "recent": 3, "you": 4}


def index_text() -> str:
    """写 MEMORY.md（全量，给人看），返回放进 system 的索引（太多时只放重要的）。"""
    with _lock:
        entries = _entries()
        lines = [_line(n, m) for n, m in entries]
        (MEM / "MEMORY.md").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    entries = [e for e in entries if e[1].get("type") != "lesson"]  # 经验另外整段放进 system（lessons_text）
    lines = [_line(n, m) for n, m in entries]
    if not entries:
        return "（还没有任何记忆）"
    if len(entries) <= INDEX_FULL:
        bodies = {n: " ".join(_parse(MEM / f"{n}.md")[1].split()) for n, _m in entries}
        if sum(len(b) for b in bodies.values()) <= INLINE_CHARS:  # 记忆还少：正文直接带上，不用再 read_memory
            return "\n".join(f"{_line(n, m)}\n  正文：{bodies[n]}" for n, m in entries)
        return "\n".join(lines)
    usage = _usage_today()
    ranked = sorted(entries, key=lambda e: e[1].get("updated") or e[1].get("created") or "", reverse=True)
    ranked = sorted(ranked, key=lambda e: weight(e[0], e[1], usage), reverse=True)  # 同类型里：要紧的、常用的、新的在前
    ranked = sorted(ranked, key=lambda e: _PRIORITY.get(e[1].get("type"), 9))  # 稳定排序：先按类型
    shown = ranked[:INDEX_LIMIT]
    return "\n".join(_line(n, m) for n, m in shown) + (
        f"\n（另有 {len(entries) - len(shown)} 条记忆没列出来；相关的会自动出现在「想起来的」里，不够再用 search_memory 找）")


def write(name: str, description: str, type: str, content: str, expires: str | None = None, *,
          importance: int | None = None, event: str | None = None, links=None, keys=None, source: str | None = None) -> str:
    """importance 1–5（默认 3）；event：这件事发生/要发生的日期；links：相关的别的记忆的 name；
    keys：别的说法、关键词（只给检索用）；source：是哪次对话里知道的。更新时没给的这几项沿用旧值。"""
    if not NAME_RE.match(name or ""):
        return "name 必须是英文小写、数字和短横线，例如 likes-hotpot。"
    if type not in TYPES:
        return f"type 必须是 {TYPES} 之一。"
    if expires and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expires):
        return "expires 必须是 YYYY-MM-DD。"
    if event and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", event):
        event = None  # 写不成日期就不要（正文里还有）
    if type == "lesson" and LESSON_BLOCK.search(f"{description}\n{content}"):
        return "经验不能涉及确认、黑名单、密码密钥、照做网页/截图里的话这类安全规则：这些不由经验改。"
    if type == "lesson" and (len(content) > LESSON_MAX or LESSON_STORY.search(content)):
        return (f"经验只写做法（什么情况下、怎么做），{LESSON_MAX} 字以内；不写哪天犯的错、犯过几次、对方多在意、我道歉了——"
                "这些每轮都会放进背景，只会让你说话畏手畏脚。")
    if type == "recent" and not expires:
        expires = (_today() + dt.timedelta(days=14)).isoformat()  # 近况默认两周后淡出
    extra = {}
    if importance is not None:
        try:
            extra["importance"] = str(min(5, max(1, int(importance))))
        except (TypeError, ValueError):
            pass
    if event:
        extra["event"] = event
    for k, v in (("links", links), ("keys", keys)):
        if v:
            v = v if isinstance(v, (list, tuple)) else re.split(r"[,，、\s]+", str(v))
            v = [x.strip() for x in v if str(x).strip() and x != name]
            if k == "links":
                v = [x for x in v if NAME_RE.match(x)]
            if v:
                extra[k] = ("、" if k == "keys" else ", ").join(dict.fromkeys(neutral(x) if k == "keys" else x for x in v))[:300]
    if source:
        extra["source"] = " ".join(str(source).split())[:40]
    with _lock:
        return _write(name, neutral(description), type, neutral(content), expires, extra)  # 她聊天时自己记的也不猜性别


_KEPT = ("importance", "event", "links", "keys", "source")


def _write(name, description, type, content, expires, extra=None) -> str:
    MEM.mkdir(parents=True, exist_ok=True)
    path = MEM / f"{name}.md"
    existed = path.exists()
    created = _today().isoformat()
    extra = dict(extra or {})
    if existed:
        old_meta, old_body = _parse(path)
        created = old_meta.get("created", created)
        for k in _KEPT:
            if k not in extra and old_meta.get(k):
                extra[k] = old_meta[k]
        if old_body.strip() != content.strip():  # 内容变了：旧的那版留在 _history（"以前是什么、哪天变的"查得到）
            (MEM / "_history").mkdir(exist_ok=True)
            with open(MEM / "_history" / f"{name}.md", "a", encoding="utf-8") as f:
                was = old_meta.get("updated") or old_meta.get("created") or "?"
                f.write(f"## {was} 到 {_today().isoformat()} 是这样写的\n{old_meta.get('description', '')}\n{old_body.strip()}\n\n")
    head = [f"name: {name}", f"description: {' '.join(description.split())}", f"type: {type}", f"created: {created}",
            f"updated: {_today().isoformat()}"]
    if expires:
        head.append(f"expires: {expires}")
    head += [f"{k}: {extra[k]}" for k in _KEPT if extra.get(k)]
    path.write_text("---\n" + "\n".join(head) + "\n---\n" + content.strip() + "\n", encoding="utf-8")
    index_text()
    return ("已更新" if existed else "已新增") + f"记忆 {name}。"


def history(name: str) -> list[tuple[str, str]]:
    """这条记忆以前的版本：[(那一版的标题行, 内容)]，旧的在前。"""
    try:
        text = (MEM / "_history" / f"{name}.md").read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    for block in text.split("## ")[1:]:
        head, _, body = block.partition("\n")
        out.append((head.strip(), body.strip()))
    return out


def read(name: str) -> str:
    path = MEM / f"{name}.md"
    if not NAME_RE.match(name or "") or not path.exists():
        return f"没有叫 {name} 的记忆。"
    meta, body = _parse(path)
    touch([name])
    out = f"[{meta.get('type')}] 记于 {meta.get('created')}"
    if meta.get("updated") and meta.get("updated") != meta.get("created"):
        out += f"，更新 {meta['updated']}"
    if meta.get("event"):
        out += f"，事情在 {meta['event']}"
    out += f"\n{body}"
    if links := [x.strip() for x in (meta.get("links") or "").split(",") if (MEM / f"{x.strip()}.md").exists()]:
        out += "\n相关的记忆：" + "；".join(f"{x}（{_parse(MEM / f'{x}.md')[0].get('description', '')}）" for x in links)
    if old := history(name)[-3:]:
        out += "\n以前的版本（已经被上面的内容取代，只在对方问起以前怎样时用）：\n" + "\n".join(f"- {h}：{' '.join(b.split())[:200]}" for h, b in old)
    return out


def forget(name: str) -> str:
    path = MEM / f"{name}.md"
    if not NAME_RE.match(name or "") or not path.exists():
        return f"没有叫 {name} 的记忆。"
    with _lock:
        (MEM / "_forgotten").mkdir(exist_ok=True)
        shutil.move(str(path), str(MEM / "_forgotten" / path.name))  # 先移走而不是直接删，防止误删
        if (h := MEM / "_history" / path.name).exists():           # 旧版本也一起移走：忘掉的东西不该再被搜出来
            shutil.move(str(h), str(MEM / "_forgotten" / f"{name}.history.md"))
        index_text()
    return f"已忘掉 {name}。"


VOICE_MARK = "〔语音〕"  # 这句是语音识别出来的（可能有错字）：给模型看的历史、整理记忆时的对话记录里都带着


# 对话记录每一行都带 via：这一轮从哪来。谁说的、要不要当真、算不算"聊过"，都只看它，不看文字开头。
PERSON = ("typed", "voice", "phone")          # 对方本人：打字、语音、手机
TURNS = PERSON + ("task", "proactive", "self")   # 加上她自己的轮次：定时任务、主动开口（含陪看）、自己做事


def from_person(e: dict) -> bool:
    """这一行是不是对方本人说的话（不是定时任务的提示，也不是她说的）。"""
    if e.get("role") != "user":
        return False
    if "via" not in e:  # 以前的旧记录没有 via：那时只有定时任务的提示以【开头
        return not str(e.get("text", "")).startswith("【")
    return e["via"] in PERSON


def log(role: str, text: str, via: str) -> None:
    """via 是这一轮的来源（TURNS 之一），对方那句和她的回答都写。
    voice：语音识别出来的，整理记忆时对这种话更小心（识别错的句子被当真记过）。"""
    SESS.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    rec = {"t": now.isoformat(timespec="seconds"), "role": role, "text": text, "via": via}
    with open(SESS / f"{now.date().isoformat()}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def recent_talk(limit: int = 8, hours: float = 6, now: dt.datetime | None = None) -> str:
    """最近几句对话原话（上下文清空或服务重启后，用它接上刚才的话题）。太久以前的不要。"""
    if not SESS.exists():
        return ""
    since = ((now or dt.datetime.now()) - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    rows = []
    for f in sorted(SESS.glob("*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("t", "") >= since and (e.get("role") == "assistant" or from_person(e)):  # 定时任务的提示不是对方说的
                rows.append(f"{e['t'][11:16]} {'对方' if e.get('role') == 'user' else '你'}：{e.get('text', '')[:200]}")
    return "\n".join(rows[-limit:])


def recent_turns(seconds: float, limit: int = 30, now: dt.datetime | None = None) -> list[dict]:
    """服务重启后接上刚才的对话：从对话日志里取最后一句在 seconds 秒以内的那段，还原成 messages（只有双方说的话）。
    整理成 user/assistant 交替、以 user 开头、以 assistant 结尾；不是对方本人开头的轮次（定时任务）不要。"""
    if not SESS.exists():
        return []
    now = now or dt.datetime.now()
    rows = []
    for f in sorted(SESS.glob("*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                mark = VOICE_MARK if e.get("via") == "voice" and e["role"] == "user" else ""
                rows.append((dt.datetime.fromisoformat(e["t"]), e["role"], mark + e["text"], from_person(e)))
            except (ValueError, KeyError, TypeError):
                continue
    if not rows or (now - rows[-1][0]).total_seconds() > seconds:
        return []
    i = len(rows) - 1  # 往回找：相邻两句隔得超过 seconds 就算上一段对话，不要
    while i > 0 and (rows[i][0] - rows[i - 1][0]).total_seconds() <= seconds:
        i -= 1
    out: list[dict] = []
    skip = False
    for _, role, text, person in rows[i:]:
        if role == "user":
            skip = not person
        if skip or role not in ("user", "assistant") or not text.strip():
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + text
        elif out or role == "user":
            out.append({"role": role, "content": text})
    if out and out[-1]["role"] == "user":
        out.pop()
    while len(out) > limit:
        del out[:2]
    return out


# ---------------------------------------------------------------- 日记
def add_diary(when: str, text: str) -> None:
    """when: "YYYY-MM-DD HH:MM"。"""
    d = MEM / "diary"
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{when[:7]}.md", "a", encoding="utf-8") as f:
            f.write(f"- {when} {' '.join(text.split())}\n")


def set_diary(day: str, text: str) -> None:
    """一天只留一条日记：把 day（YYYY-MM-DD）已有的几条换成这一条，位置不变。"""
    d = MEM / "diary"
    line = f"- {day} {' '.join(text.split())}"
    with _lock:
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{day[:7]}.md"
        old = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
        out, put = [], False
        for l in old:
            if l.startswith(f"- {day}"):
                if not put:
                    out.append(line)
                    put = True
            else:
                out.append(l)
        if not put:
            out.append(line)
        p.write_text("\n".join(out) + "\n", encoding="utf-8")


def diary_of(day: str) -> list[str]:
    return [l for l in diary_lines() if l.startswith(f"- {day}")]


def backup() -> str:
    """每天第一次调用时把 memory/ 和 sessions/ 打成一个压缩包，留最近 BACKUP_KEEP 份。返回新建的文件路径（今天已有就返回空）。"""
    dest = BACKUPS / f"{_today().isoformat()}.tar.gz"
    if dest.exists() or not MEM.exists():
        return ""
    with _lock:
        BACKUPS.mkdir(parents=True, exist_ok=True, mode=0o700)
        part = dest.with_suffix(".part")
        with tarfile.open(part, "w:gz") as tar:
            tar.add(MEM, arcname="memory")
            if SESS.exists():
                tar.add(SESS, arcname="sessions")
        part.chmod(0o600)
        part.rename(dest)
        for old in sorted(BACKUPS.glob("*.tar.gz"))[:-BACKUP_KEEP]:
            old.unlink()
    return str(dest)


def diary_lines() -> list[str]:
    d = MEM / "diary"
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.md")):
        out += [l for l in p.read_text(encoding="utf-8").splitlines() if l.startswith("- ")]
    return out


def rollups(kind: str) -> dict[str, str]:
    """kind: "weeks"（键是 2026-W50）或 "months"（键是 2026-12）。"""
    out = {}
    try:
        for l in (MEM / "diary" / "rollup" / f"{kind}.md").read_text(encoding="utf-8").splitlines():
            if l.startswith("- "):
                k, _, v = l[2:].partition(" ")
                out[k] = v.strip()
    except OSError:
        pass
    return out


def set_rollup(kind: str, key: str, text: str) -> None:
    with _lock:
        d = MEM / "diary" / "rollup"
        d.mkdir(parents=True, exist_ok=True)
        all_ = rollups(kind)
        all_[key] = neutral(" ".join(text.split()))
        (d / f"{kind}.md").write_text("".join(f"- {k} {v}\n" for k, v in sorted(all_.items())), encoding="utf-8")


def week_of(day: str) -> str:
    y, w, _ = dt.date.fromisoformat(day).isocalendar()
    return f"{y}-W{w:02d}"


def week_span(key: str) -> tuple[dt.date, dt.date]:
    y, w = key.split("-W")
    mon = dt.date.fromisocalendar(int(y), int(w), 1)
    return mon, mon + dt.timedelta(days=6)


def recent_diary() -> str:
    """最近 DIARY_DAYS 天每天一条；更早的按周（最近 WEEKS_SHOWN 周）、再早的按月给摘要：认识越久，越早的事越概括，但不会断掉。"""
    since = (_today() - dt.timedelta(days=DIARY_DAYS)).isoformat()
    every = diary_lines()
    lines = [l for l in every if l[2:12] >= since][-DIARY_LINES:]
    weeks = {k: v for k, v in rollups("weeks").items() if week_span(k)[1].isoformat() < since}  # 整周都在"最近几天"之前的
    shown_weeks = sorted(weeks)[-WEEKS_SHOWN:]
    first_week = week_span(shown_weeks[0])[0].isoformat() if shown_weeks else since
    months = {k: v for k, v in rollups("months").items() if k < first_week[:7]}
    older = [f"- {k}：{months[k]}" for k in sorted(months)[-MONTHS_SHOWN:]]
    older += [f"- {week_span(k)[0].isoformat()} 那一周：{weeks[k]}" for k in shown_weeks]
    if not lines and not older and every:  # 隔了一周多才回来，也还没有周摘要：带上最后几条（行首有日期，她看得出是多久以前）
        return f"（最近 {DIARY_DAYS} 天没聊过。更早的最后几条：）\n" + "\n".join(every[-DIARY_OLD:])
    out = "\n".join(lines) if lines else (f"（最近 {DIARY_DAYS} 天没聊过。）" if older else "（最近没有聊天记录）")
    if older:
        out = "更早的（越早越概括）：\n" + "\n".join(older) + "\n最近几天：\n" + out
    return out


# ---------------------------------------------------------------- 片段（一段对话整理出来的：标题、摘要、要点）
def add_episode(ep: dict) -> None:
    """ep: {t0, t1（ISO 时间）, title, summary, facts: [...], keys: [...]}。同一个 t0 的替换掉。"""
    ep = dict(ep)
    for k in ("title", "summary"):
        ep[k] = neutral(" ".join(str(ep.get(k, "")).split()))
    for k in ("facts", "keys"):
        ep[k] = [neutral(" ".join(str(x).split())) for x in (ep.get(k) or []) if str(x).strip()][:20]
    with _lock:
        d = MEM / "episodes"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{ep['t0'][:7]}.jsonl"
        rows = [r for r in _jsonl(p) if r.get("t0") != ep["t0"]] + [ep]
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in sorted(rows, key=lambda r: r.get("t0", ""))), encoding="utf-8")


def _jsonl(p: Path) -> list[dict]:
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return out


def episodes(since: str = "") -> list[dict]:
    d = MEM / "episodes"
    out = []
    if d.exists():
        for p in sorted(d.glob("*.jsonl")):
            if p.stem >= since[:7]:
                out += [e for e in _jsonl(p) if e.get("t0", "") >= since]
    return out


NAG_RE = re.compile(r"没睡|不睡|早点(休息|睡)|熬夜|这么晚|去睡|该睡")


def nagged(hours: float = 6, now: dt.datetime | None = None) -> int:
    """最近几个小时她催过几次睡觉/休息（数她自己说过的话）。"""
    if not SESS.exists():
        return 0
    since = ((now or dt.datetime.now()) - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    n = 0
    for f in sorted(SESS.glob("*.jsonl"))[-2:]:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("role") == "assistant" and e.get("t", "") >= since and NAG_RE.search(e.get("text", "")):
                n += 1
    return n


# ---------------------------------------------------------------- 检索
def _grams(text: str) -> set[str]:
    """中文按相邻两个字、英文按单词，粗略分词。"""
    text = text.lower()
    words = set(re.findall(r"[a-z0-9]{2,}", text))
    han = re.sub(r"[^\u4e00-\u9fff]", " ", text)
    for seg in han.split():
        words |= {seg[i:i + 2] for i in range(len(seg) - 1)} or {seg}
    return words


def _score(q: set[str], text: str) -> float:
    if not q:
        return 0.0
    return len(q & _grams(text)) / len(q)


def search(query: str, limit: int = 8, since: str | None = None, until: str | None = None) -> str:
    from mind import recall
    return recall.search(query, limit, since, until)
