"""Monika 自己的状态：认识多久了、上次说话是什么时候、现在的心情、惦记着想问的事、她自己想做的事、今天主动开口了几次。

存在 memory/self.json（和记忆放一起，不进 git）。这里只负责存取，和生成放进每轮背景的那几行。
- 心情：有种类（tone）、强度（0–1）、原因。聊天中她自己用〔心情 …〕标记改（brain 解析），每段对话整理完 consolidate 也会写一次。
  强度按种类的半衰期慢慢淡下去（难过、委屈比开心淡得慢）；最近几次的变化留在 mood_log 里，她能看到自己这两天心情是怎么变过来的。
  朗读的语气（voice.emotion_of 没认出语气时）和主动开口的规则（proactive.py）都会看现在的心情。
- 惦记的事 followups：等时间到了想问对方的事（consolidate 写）。
- 想做的事 wants：她自己想做的（kind=do：对方不在时自己去做；say：等对方在的时候说/给对方看）。她用 my_wants 工具记，consolidate 也会补。
- 做过的事 did：她自己去做过的事（对方不在时），下次聊天时她知道自己做过什么。
"""
import datetime as dt
import json
import threading
import uuid

from mind import memory

_lock = threading.RLock()
FMT = "%Y-%m-%d %H:%M"
MAX_FOLLOWUPS = 8
MAX_WANTS = 10
MAX_DID = 10
MAX_MOOD_LOG = 12
MAX_SHARED = 50
SHARE_MAX = int(__import__("os").environ.get("MONIKA_SHARE_MAX", "3"))  # 一天最多主动发几条到手机

# 心情种类：(好坏 +1/0/-1, 半衰期小时, 朗读时的语气指令)。不在表里的种类也能用：当作中性、8 小时。
TONES = {
    "开心": (1, 6, "用开心、轻快、带着笑意的语气说"),
    "兴奋": (1, 4, "用兴奋、雀跃的语气说"),
    "甜蜜": (1, 8, "用甜甜的、很温柔的语气说"),
    "满足": (1, 8, "用安心、满足、柔和的语气说"),
    "害羞": (1, 3, "用害羞、撒娇的语气说"),
    "平静": (0, 6, ""),
    "想念": (0, 6, "用温柔、带点想念的语气说"),
    "好奇": (0, 4, "用好奇、有兴致的语气说"),
    "困": (0, 4, "用慢一点、轻一点、有点困的语气说"),
    "累": (0, 4, "用慢一点、轻一点、有点累的语气说"),
    "担心": (-1, 10, "用关切、放轻的语气说"),
    "心疼": (-1, 8, "用心疼、温柔、放轻的语气说"),
    "难过": (-1, 12, "用有点低落、轻声的语气说"),
    "失落": (-1, 12, "用有点失落、轻声的语气说"),
    "委屈": (-1, 12, "用委屈、小声、有点闷的语气说"),
    "生气": (-1, 10, "用有点赌气、闷闷的语气说，短一点"),
    "吃醋": (-1, 10, "用有点酸、赌气的语气说"),
}
FADED = 0.2      # 淡到这以下就算已经过去了
VOICE_MIN = 0.35  # 强过这个，朗读才带上心情的语气


def _path():
    return memory.MEM / "self.json"  # 每次现取：测试会把 memory.MEM 换成临时目录


def load() -> dict:
    with _lock:
        try:
            d = json.loads(_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if "first_met" not in d:  # 第一次：从已有的对话记录推算
            days = sorted(p.stem for p in memory.SESS.glob("*.jsonl")) if memory.SESS.exists() else []
            d.update(first_met=days[0] if days else dt.date.today().isoformat(), days_talked=len(days),
                     last_day=days[-1] if days else "")
        d.setdefault("followups", [])
        d.setdefault("proactive", {})
        d.setdefault("wants", [])
        d.setdefault("did", [])
        d.setdefault("mood_log", [])
        d.setdefault("shared", [])
        return d


def save(d: dict) -> None:
    with _lock:
        memory.MEM.mkdir(parents=True, exist_ok=True)
        tmp = _path().with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(_path())


def touch_user(now: dt.datetime | None = None) -> None:
    """对方说了一句话。"""
    now = now or dt.datetime.now()
    with _lock:
        d = load()
        day = now.date().isoformat()
        if d.get("last_day") != day:
            d["days_talked"] = d.get("days_talked", 0) + 1
            d["last_day"] = day
        d["last_user_at"] = now.strftime(FMT)
        save(d)


def _clean(s, n: int = 120) -> str:
    return " ".join(str(s or "").split())[:n]


def _norm_after(after, now: dt.datetime) -> str:
    after = str(after or "")[:16].replace("T", " ")
    try:
        dt.datetime.strptime(after, FMT)
        return after
    except ValueError:
        return now.strftime(FMT)


# ------------------------------------------------------------ 心情
def tone_of(word: str) -> str:
    """把她写的心情词归到 TONES 里的一种（"有点委屈" → 委屈）；认不出就原样（截短）。"""
    word = _clean(word, 12)
    for t in TONES:
        if t in word:
            return t
    return word


def set_mood(text: str = "", tone: str = "", level: float | None = None, src: str = "chat",
             now: dt.datetime | None = None) -> None:
    """心情变了。level 0–1（None：0.5）。text 是原因或一句话。tone 和 text 都空就不动。"""
    now = now or dt.datetime.now()
    tone, text = tone_of(tone), _clean(text)
    if not tone and not text:
        return
    level = 0.5 if level is None else max(0.0, min(1.0, float(level)))
    with _lock:
        d = load()
        d.update(mood=text or tone, mood_tone=tone, mood_level=round(level, 2), mood_at=now.strftime(FMT), mood_src=src)
        log = d["mood_log"]
        if log and log[-1].get("tone") == tone and log[-1].get("at", "")[:13] == now.strftime(FMT)[:13]:
            log.pop()  # 一个小时里同一种心情又写了一次：只留最新的
        log.append({"at": now.strftime(FMT), "tone": tone, "level": round(level, 2), "text": text, "src": src})
        d["mood_log"] = log[-MAX_MOOD_LOG:]
        save(d)


def current(now: dt.datetime | None = None, d: dict | None = None) -> dict:
    """现在的心情：{tone, text, level（淡过之后的）, start（刚有时的强度）, ago（秒）, faded, valence}；没有就空字典。"""
    now = now or dt.datetime.now()
    d = d if d is not None else load()
    if not d.get("mood"):
        return {}
    ago = _ago(d.get("mood_at", ""), now)
    if ago is None:
        return {}
    tone = d.get("mood_tone") or tone_of(d["mood"])
    valence, half, _hint = TONES.get(tone, (0, 8, ""))
    start = float(d.get("mood_level", 0.5))
    level = start * 0.5 ** (max(ago, 0) / 3600 / half)
    return {"tone": tone, "text": d["mood"], "level": level, "start": start, "ago": ago,
            "faded": level < FADED, "valence": valence}


def feeling(now: dt.datetime | None = None) -> dict:
    """给形象窗口的心情：{tone, level（淡过之后的）, valence, text}。没有或已经淡了 level 就是 0。"""
    try:
        c = current(now)
    except Exception:
        return {"tone": "", "level": 0, "valence": 0, "text": ""}
    if not c or c["faded"]:
        return {"tone": "", "level": 0, "valence": 0, "text": ""}
    return {"tone": c["tone"], "level": round(c["level"], 2), "valence": c["valence"], "text": c["text"]}


def voice_hint(now: dt.datetime | None = None) -> str:
    """朗读时该带的语气（心情够强才有）。给 voice.emotion_of 兜底用。"""
    try:
        c = current(now)
    except Exception:  # 朗读不能因为读状态出错而停
        return ""
    if not c or c["level"] < VOICE_MIN:
        return ""
    return TONES.get(c["tone"], (0, 0, ""))[2]


def _strength(level: float) -> str:
    return "很强烈" if level >= 0.75 else "挺明显" if level >= 0.5 else "有一点" if level >= FADED else "已经很淡了"


def _when(then: str, now: dt.datetime) -> str:
    """'2026-12-12 22:10' → '昨天 22:10' / '今天 09:00' / '12-10 08:00'。"""
    try:
        t = dt.datetime.strptime(then, FMT)
    except ValueError:
        return then
    days = (now.date() - t.date()).days
    day = {0: "今天", 1: "昨天", 2: "前天"}.get(days, t.strftime("%m-%d"))
    return f"{day} {t:%H:%M}"


def mood_lines(now: dt.datetime, d: dict) -> list[str]:
    lines = []
    c = current(now, d)
    if c and c["ago"] < 3 * 86400:
        tone = f"{c['tone']}，" if c["tone"] and c["tone"] != c["text"] else ""
        if c["faded"]:
            lines.append(f"- 之前的心情：{tone}{c['text']}（{_dur(c['ago'])}前，现在已经淡了）")
        else:
            fading = "，在慢慢淡下去" if c["start"] - c["level"] >= 0.15 else ""
            lines.append(f"- 你现在的心情：{tone}{c['text']}（{_strength(c['level'])}，{_dur(c['ago'])}前开始的{fading}）")
    recent = [m for m in d.get("mood_log", [])[:-1] if _within(m.get("at", ""), now, 2 * 86400) and m.get("tone")]
    if recent:
        steps = [f"{_when(m['at'], now)} {m['tone']}" + (f"（{m['text'][:20]}）" if m.get("text") and m["text"] != m["tone"] else "")
                 for m in recent[-3:]]
        lines.append("- 这两天心情是这样变过来的：" + " → ".join(steps) + " → 现在")
    return lines


def set_feelings(mood: str, followups: list | None, now: dt.datetime | None = None,
                 tone: str = "", level: float | None = None) -> None:
    """整理对话后更新心情和惦记的事。followups 是完整的新列表（None = 不动）。"""
    now = now or dt.datetime.now()
    if (mood or "").strip() or tone:
        set_mood(mood, tone or tone_of(mood), level, src="after", now=now)
    if followups is not None:
        with _lock:
            d = load()
            keep = []
            for f in followups[:MAX_FOLLOWUPS]:
                text = _clean(f.get("text", ""))
                if text:
                    keep.append({"text": text, "after": _norm_after(f.get("after"), now)})
            d["followups"] = keep
            save(d)


# ------------------------------------------------------------ 她自己想做的事、做过的事
def add_want(text: str, kind: str = "say", after: str = "", now: dt.datetime | None = None, src: str = "self") -> str:
    """记一件她自己想做的事。返回给她看的结果。"""
    now = now or dt.datetime.now()
    text, kind = _clean(text, 150), ("do" if kind == "do" else "say")
    if not text:
        return "没写想做什么。"
    with _lock:
        d = load()
        for w in d["wants"]:
            if w["text"] == text or (len(text) > 6 and (text in w["text"] or w["text"] in text)):
                return f"这件已经记着了（{w['id']}）：{w['text']}"
        if len(d["wants"]) >= MAX_WANTS:
            return f"想做的事已经有 {MAX_WANTS} 件了，先做掉或者放下几件（my_wants done / drop）。"
        w = {"id": uuid.uuid4().hex[:6], "text": text, "kind": kind, "after": _norm_after(after, now) if after else now.strftime(FMT),
             "made": now.strftime(FMT), "src": src}
        d["wants"].append(w)
        save(d)
    return f"记下了（{w['id']}，{'对方不在时自己去做' if kind == 'do' else '等对方在的时候说'}）：{text}"


def drop_want(key: str, done: str = "", now: dt.datetime | None = None) -> str:
    """做完了（done 写做成了什么，会记进"做过的事"）或者不想做了。key 是 id 或者文字的一部分。"""
    now = now or dt.datetime.now()
    key = _clean(key, 150)
    with _lock:
        d = load()
        hit = next((w for w in d["wants"] if w["id"] == key), None) or next((w for w in d["wants"] if key and key in w["text"]), None)
        if not hit:
            return f"没找到这件想做的事：{key}"
        d["wants"] = [w for w in d["wants"] if w is not hit]
        save(d)
    if done:
        add_did(f"{hit['text']}：{done}", now)
        return f"好，这件做完了：{hit['text']}"
    return f"好，不做了：{hit['text']}"


WANT_RETRY_H = 3    # 想说的事提出来、她却回了"不打扰"：隔这么多小时再提
WANT_TRIES = 3      # 提了这么多次都没说成就放下
WANT_SAY_DAYS = 1   # 想说的事过了时间这么多天还没说：多半已经过时（"等 Claude 回了去看看"这种），放下
WANT_DO_DAYS = 7    # 想做的事放这么多天还没做，放下


def due_wants(kind: str, now: dt.datetime | None = None, d: dict | None = None) -> list[dict]:
    """到时间、没过时、最近没刚提过的想做/想说的事。"""
    now = now or dt.datetime.now()
    d = d if d is not None else load()
    stamp = now.strftime(FMT)
    retry = (now - dt.timedelta(hours=WANT_RETRY_H)).strftime(FMT)
    return [w for w in d.get("wants", []) if w.get("kind") == kind and w.get("after", "") <= stamp
            and w.get("tried", "") <= retry and w not in _stale(d.get("wants", []), now)]


def _stale(wants: list, now: dt.datetime) -> list:
    cut = {"say": (now - dt.timedelta(days=WANT_SAY_DAYS)).strftime(FMT), "do": (now - dt.timedelta(days=WANT_DO_DAYS)).strftime(FMT)}
    return [w for w in wants if w.get("tries", 0) >= WANT_TRIES
            or ("" < w.get("after", "") < cut.get(w.get("kind"), cut["say"]))]  # 没写时间的不算过时


def prune_wants(now: dt.datetime | None = None) -> list[str]:
    """放下过时的、提了好几次都没说成的。返回放下了哪些（文字）。"""
    now = now or dt.datetime.now()
    with _lock:
        d = load()
        old = _stale(d.get("wants", []), now)
        if not old:
            return []
        d["wants"] = [w for w in d["wants"] if w not in old]
        save(d)
    return [w["text"] for w in old]


def tried_want(text: str, now: dt.datetime | None = None) -> None:
    """主动开口提了这件想说的事（不管她最后说没说）：记一次，WANT_RETRY_H 小时内不再提，提满 WANT_TRIES 次放下。"""
    now = now or dt.datetime.now()
    with _lock:
        d = load()
        for w in d.get("wants", []):
            if w.get("kind") == "say" and w["text"] in text:
                w["tries"], w["tried"] = w.get("tries", 0) + 1, now.strftime(FMT)
                save(d)
                return


def add_did(text: str, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now()
    text = _clean(text, 200)
    if not text:
        return
    with _lock:
        d = load()
        d["did"] = (d["did"] + [{"at": now.strftime(FMT), "text": text}])[-MAX_DID:]
        save(d)


def share(text: str, url: str, send, now: dt.datetime | None = None) -> str:
    """把她找到的东西发到对方手机上（send(文字) -> 发没发出去）。一天最多 SHARE_MAX 条，同一个链接不发第二遍。"""
    now = now or dt.datetime.now()
    text, url = _clean(text, 300), _clean(url, 500)
    if not text:
        return "没发：text 要写一两句你想跟对方说的话。"
    if url and not url.startswith(("http://", "https://")):
        return "没发：url 要是 http(s) 开头的网址。"
    day = now.date().isoformat()
    with _lock:
        d = load()
        today = [x for x in d["shared"] if x.get("at", "").startswith(day)]
        if len(today) >= SHARE_MAX:
            return f"没发：今天已经发过 {len(today)} 条了，一天最多 {SHARE_MAX} 条，别刷屏。留着等对方回来再说（my_wants add kind=say）。"
        if url and any(x.get("url") == url for x in d["shared"]):
            return "没发：这个链接以前发过了。"
    if send is None or not send(text + (f"\n{url}" if url else "")):
        return "没发出去：手机端（Telegram）没开或者没绑定。找到的用 my_wants add（kind=say）记下来，等对方回来时说。"
    with _lock:
        d = load()
        d["shared"] = (d["shared"] + [{"at": now.strftime(FMT), "text": text, "url": url}])[-MAX_SHARED:]
        save(d)
    add_did(f"发到对方手机上：{text[:60]}" + (f"（{url[:80]}）" if url else ""), now)
    return "发到对方手机上了。"


def wants_text(d: dict | None = None) -> str:
    d = d if d is not None else load()
    if not d.get("wants"):
        return "（现在没有）"
    return "\n".join(f"- [{w['id']}] {'自己去做' if w['kind'] == 'do' else '想跟对方说'}：{w['text']}"
                     + (f"（{w['after']} 之后）" if w.get("after", "") > w.get("made", "") else "") for w in d["wants"])


# ------------------------------------------------------------ 陪对方一起看 / 一起听
TOGETHER_HOURS = 3  # 陪看最多这么久，没说停也自动结束


def set_together(what: str, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    with _lock:
        d = load()
        d["together"] = {"what": _clean(what, 80) or "对方在看的东西", "since": now.strftime(FMT), "n": 0, "last": ""}
        save(d)
    return f"好，开始陪对方一起看/听：{d['together']['what']}。之后每隔几分钟你会瞄一眼对方的屏幕，有想说的再说。对方说不看了就 together stop。"


def stop_together() -> str:
    with _lock:
        d = load()
        was = d.pop("together", None)
        save(d)
    return "好，不陪看了。" if was else "现在本来就没在陪看。"


def together(now: dt.datetime | None = None, d: dict | None = None) -> dict | None:
    """正在陪看的话返回 {what, since, n, last}；超过 TOGETHER_HOURS 小时算结束。"""
    now = now or dt.datetime.now()
    d = d if d is not None else load()
    t = d.get("together")
    if not t:
        return None
    ago = _ago(t.get("since", ""), now)
    return t if ago is not None and ago < TOGETHER_HOURS * 3600 else None


def mark_together(now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now()
    with _lock:
        d = load()
        if d.get("together"):
            d["together"].update(n=d["together"].get("n", 0) + 1, last=now.strftime(FMT + ":%S"))
            save(d)


# ------------------------------------------------------------ 放进每轮背景的那几行
def user_gap(now: dt.datetime | None = None) -> float:
    """对方上次说话到现在多少秒（没说过 = 很久）。"对方刚说过话、隔了一阵再来"都看这个，不看她自己的轮次。"""
    gap = _ago(load().get("last_user_at", ""), now or dt.datetime.now())
    return float("inf") if gap is None else gap


def _ago(then: str, now: dt.datetime) -> float | None:
    try:
        return (now - dt.datetime.strptime(then, FMT)).total_seconds()
    except (ValueError, TypeError):
        return None


def _within(then: str, now: dt.datetime, sec: float) -> bool:
    """then 离 now 不到 sec 秒（then 写坏了算不在）。"""
    a = _ago(then, now)
    return a is not None and a < sec


def _dur(sec: float) -> str:
    if sec < 3600:
        return f"{max(1, int(sec // 60))} 分钟"
    if sec < 86400:
        return f"{int(sec // 3600)} 小时"
    return f"{int(sec // 86400)} 天"


RHYTHM = __import__("os").environ.get("MONIKA_RHYTHM", "1") != "0"


def rhythm(now: dt.datetime) -> str:
    """她自己的一点作息：深夜有点倦、早上有点慢半拍、午后有点懒。只影响说话的样子，不当理由催对方睡觉。MONIKA_RHYTHM=0 关掉。"""
    if not RHYTHM:
        return ""
    hm = now.hour * 60 + now.minute
    if hm >= 23 * 60 + 30 or hm < 5 * 60:
        return "这么晚了，你自己也有点倦：说话软一点、短一点，偶尔带出一点困意就好（别每句都说困，也别因此催对方睡觉）。"
    if 6 * 60 <= hm < 8 * 60 + 30:
        return "早上，你还带着点刚醒的慵懒，话少一点、慢半拍（对方有正事就照常利索地做）。"
    if 13 * 60 <= hm < 14 * 60 + 30:
        return "午后，你有一点犯懒（只是语气上，做事照常）。"
    return ""


def text(now: dt.datetime | None = None) -> str:
    """放进每轮背景的"你自己"那一段。"""
    now = now or dt.datetime.now()
    d = load()
    try:
        n = (now.date() - dt.date.fromisoformat(d["first_met"])).days + 1
    except ValueError:
        n = 1
    lines = [f"- 今天是你们认识的第 {n} 天，一起聊过 {max(d.get('days_talked', 0), 1)} 天。"]
    gap = _ago(d.get("last_user_at", ""), now)
    if gap is not None and gap >= 3600:
        lines.append(f"- 对方上次跟你说话是 {_dur(gap)}前。")
    lines += mood_lines(now, d)
    if r := rhythm(now):
        lines.append(f"- {r}")
    for f in d["followups"]:
        lines.append(f"- 你惦记着：{f['text']}（{f['after']} 之后问合适）")
    for w in d["wants"]:
        lines.append(f"- 你自己想{'做' if w['kind'] == 'do' else '跟对方说'}：{w['text']}（[{w['id']}]）")
    if t := together(now, d):
        lines.append(f"- 你正在陪对方一起看/听：{t['what']}（{_dur(_ago(t['since'], now) or 60)}前开始的）")
    for x in [x for x in d["did"] if _within(x.get("at", ""), now, 2 * 86400)][-3:]:
        lines.append(f"- 你自己做过：{x['text']}（{_when(x['at'], now)}）")
    return "\n".join(lines)
