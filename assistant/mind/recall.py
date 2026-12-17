"""回想：在记忆、旧版本、对话片段、日记、对话原话里找和一句话有关的东西。

两个用法：
- auto(text)：每轮开始时自动跑（不调 Claude，几毫秒），把相关的东西放进 system 的「想起来的」，她不用自己想着去搜；
- search(query, since, until)：search_memory 工具，可以按日期范围找。

怎么找（混合检索）：
- 关键词：BM25，中文按相邻两个字、英文按单词。片段和记忆在整理时写了"别的说法、关键词"（keys），所以换个说法问也能对上；
- 语义：本地向量模型（bge-small-zh 的 ONNX，没下载就不用，只靠关键词）。向量存在 .runtime/recall.db，后台慢慢算；
- 两路结果按排名合并（RRF），再乘上"要紧程度"（重要度、常不常用、新不新，见 memory.weight）。

文档来源：现有记忆、记忆的旧版本（_history）、过期的近况（_expired）、片段（episodes）、日记和周/月摘要、对话原话（一问一答为一条）。
被忘掉的（_forgotten）不搜。
"""
import datetime as dt
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path

from mind import memory

DB = memory.RUNTIME / "recall.db"   # 向量缓存（按文字的哈希存），删了会重算
EMBED_REPO = "Xenova/bge-small-zh-v1.5"
EMBED_DIR = os.environ.get("MONIKA_EMBED_DIR", "")
EMBED = os.environ.get("MONIKA_EMBED", "1") != "0"
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："   # bge 中文模型给"问题"那一边加的前缀
AUTO = os.environ.get("MONIKA_RECALL", "1") != "0"
AUTO_MIN = 0.30      # 自动回想：关键词那一路至少对上这么多（按词的稀有程度加权的比例）
AUTO_COS = 0.55      # 自动回想：或者语义相似度到这个数
AUTO_LIMITS = {"mem": 5, "old": 2, "ep": 4, "diary": 2, "talk": 4}
K1, B = 1.2, 0.75
# 问句里这些常见的词不拿去对（只在"问"的那一边去掉）：不然"今天""那个"也能勾出一堆不相干的东西
STOP = set("今天 明天 昨天 这个 那个 什么 怎么 可以 没有 我们 你们 现在 知道 觉得 一下 一个 不是 是不 时候 上次 后来 还是 就是 但是 然后 因为 所以 "
           "已经 真的 好的 一起 自己 这样 那样 怎样 记得 还记 说的 的话 是什 么时 怎么样 为什 之前 以前 刚才 那次 这次 有没 没有 想要 能不 不能 "
           "帮我 给我 告诉 一点 有点 时间 东西 事情 的事 的那 了吗 了么 是吗 好吗 对吧 你还 我还 的时".split())
_lock = threading.RLock()
_files: dict = {}    # 路径 → {"sig": (mtime, size), "docs": [...]}
_embedder = None
_embed_tried = False
_bg = None


# ---------------------------------------------------------------- 分词
def grams(text: str) -> list[str]:
    """中文按相邻两个字（单个字的词也留着）、英文数字按词。"""
    text = text.lower()
    out = re.findall(r"[a-z0-9]{2,}", text)
    for seg in re.sub(r"[^一-鿿]", " ", text).split():
        out += [seg[i:i + 2] for i in range(len(seg) - 1)] or [seg]
    return out


# ---------------------------------------------------------------- 文档
STAMP_RE = re.compile(r"(\d{4})-(\d\d)-(\d\d)(?:[ T](\d\d:\d\d))?")


def blur(show: str, date: str, today: dt.date | None = None) -> str:
    """自动想起来的东西，时间记得像人一样粗：一周内到几点几分，两个月内只到哪天，再早只到哪个月。
    只用在 auto（每轮自动想起的）；search_memory 照旧给精确时间（拿不准时她去查原话）。"""
    try:
        n = ((today or memory._today()) - dt.date.fromisoformat(str(date)[:10])).days
    except ValueError:
        return show
    if n <= 7:
        return show
    return STAMP_RE.sub(lambda m: f"{m.group(2)}-{m.group(3)}" if n <= 60 else f"{m.group(1)}-{m.group(2)}", show, count=1)


def ago(date: str, today: dt.date | None = None) -> str:
    """「〔3 天前〕」这样的远近标记（她不用自己拿日期算；越远的越说成大概）。日期不对返回空串。"""
    try:
        d = dt.date.fromisoformat(str(date)[:10])
    except ValueError:
        return ""
    n = ((today or memory._today()) - d).days
    if n < 0:
        return ""
    word = ("今天" if n == 0 else "昨天" if n == 1 else f"{n} 天前" if n < 14 else f"{n // 7} 周前" if n < 60
            else f"大约 {round(n / 30)} 个月前" if n < 365 else f"大约 {round(n / 365)} 年前")
    return f"〔{word}〕"


def _doc(kind: str, key: str, text: str, show: str, date: str = "", weight: float = 1.0, name: str = "", t: str = "", lex: str = "") -> dict:
    """lex：这条的标题、关键词——整理时模型写的、确实是"词"的那部分。所有文档的 lex 合起来当词典用（见 rank）。"""
    tf = Counter(grams(text))
    return {"kind": kind, "key": key, "text": text, "show": show, "date": date, "w": weight, "name": name, "t": t,
            "lex": set(grams(lex)), "tf": tf, "len": sum(tf.values()) or 1, "h": hashlib.sha1(text.encode()).hexdigest()}


def _mem_docs(path: Path) -> list[dict]:
    meta, body = memory._parse(path)
    name = path.stem
    kind = "old" if path.parent.name == "_expired" else "mem"
    tag = "（已过期的近况）" if kind == "old" else ""
    date = meta.get("event") or meta.get("updated") or meta.get("created") or ""
    text = f"{name.replace('-', ' ')} {meta.get('description', '')} {body} {meta.get('keys', '')}"
    show = f"[{meta.get('type')}] {name}{tag} — {meta.get('description', '')}"
    return [_doc(kind, f"{kind}:{name}", text, show, date, 1.0, name,
                 lex=f"{name.replace('-', ' ')} {meta.get('description', '')} {meta.get('keys', '')}")]


def _history_docs(path: Path) -> list[dict]:
    out = []
    for i, (head, body) in enumerate(memory.history(path.stem)):
        m = re.search(r"到 (\d{4}-\d{2}-\d{2})", head)
        out.append(_doc("old", f"old:{path.stem}:{i}", body, f"{path.stem} 以前的版本（{head}）：{' '.join(body.split())[:240]}",
                        m.group(1) if m else "", 0.8, path.stem))
    return out


def _episode_docs(path: Path) -> list[dict]:
    out = []
    for e in memory._jsonl(path):
        t0 = e.get("t0", "")
        facts = "；".join(e.get("facts") or [])
        text = f"{e.get('title', '')} {e.get('summary', '')} {facts} {' '.join(e.get('keys') or [])}"
        show = f"{t0[:10]} {t0[11:16]}「{e.get('title', '')}」{e.get('summary', '')}" + (f" 要点：{facts}" if facts else "")
        d = _doc("ep", f"ep:{t0}", text, show, t0[:10], 1.1, t=t0, lex=f"{e.get('title', '')} {' '.join(e.get('keys') or [])}")
        d["ep"] = e
        out.append(d)
    return out


def _diary_docs(path: Path) -> list[dict]:
    out = []
    for l in path.read_text(encoding="utf-8").splitlines():
        if not l.startswith("- "):
            continue
        if path.parent.name == "rollup":
            k = l[2:].split(" ", 1)[0]
            date = memory.week_span(k)[0].isoformat() if "-W" in k else k + "-01"
            out.append(_doc("diary", f"roll:{k}", l[2:], ("那一周 " if "-W" in k else "那个月 ") + l[2:], date, 0.9))
        else:
            out.append(_doc("diary", f"diary:{l[2:12]}:{len(out)}", l[2:], l[2:], l[2:12], 1.0))
    return out


def _talk_docs(path: Path) -> list[dict]:
    """一问一答为一条：对方的一句话 + 她接着回的。不是对方本人说的（定时任务的提示）不要。"""
    out, cur = [], None
    for e in memory._jsonl(path):
        role, text, t = e.get("role"), e.get("text", ""), e.get("t", "")
        if role == "user":
            if cur:
                out.append(cur)
            cur = {"t": t, "u": text, "a": [], "voice": e.get("via") == "voice"} if memory.from_person(e) else None
        elif role == "assistant" and cur:
            cur["a"].append(text)
    if cur:
        out.append(cur)
    docs = []
    for c in out:
        a = " ".join(c["a"])
        who = "对方（语音识别的，可能听错）" if c.get("voice") else "对方"
        show = f"{c['t'][:16].replace('T', ' ')} {who}：{c['u'][:300]}" + (f"\n  我：{a[:400]}" if a else "")
        docs.append(_doc("talk", f"talk:{c['t']}", f"{c['u']} {a}", show, c["t"][:10], 0.9, t=c["t"]))
    return docs


def _sources() -> list[tuple[Path, callable]]:
    M, out = memory.MEM, []
    if M.exists():
        out += [(p, _mem_docs) for p in sorted(M.glob("*.md")) if p.name != "MEMORY.md"]
        out += [(p, _mem_docs) for p in sorted((M / "_expired").glob("*.md"))]
        out += [(p, _history_docs) for p in sorted((M / "_history").glob("*.md"))]
        out += [(p, _episode_docs) for p in sorted((M / "episodes").glob("*.jsonl"))]
        out += [(p, _diary_docs) for p in sorted((M / "diary").glob("*.md"))]
        out += [(p, _diary_docs) for p in sorted((M / "diary" / "rollup").glob("*.md"))]
    if memory.SESS.exists():
        out += [(p, _talk_docs) for p in sorted(memory.SESS.glob("*.jsonl"))]
    return out


def docs() -> list[dict]:
    """所有文档。每个文件按（修改时间, 大小）缓存，只有变了的文件重新分词（平时只有当天的对话日志在变）。"""
    with _lock:
        seen = set()
        for p, fn in _sources():
            try:
                st = p.stat()
            except OSError:
                continue
            key, sig = str(p), (st.st_mtime_ns, st.st_size)
            seen.add(key)
            if _files.get(key, {}).get("sig") != sig:
                try:
                    _files[key] = {"sig": sig, "docs": fn(p)}
                except (OSError, ValueError, KeyError):
                    _files[key] = {"sig": sig, "docs": []}
        for k in [k for k in _files if k not in seen]:
            del _files[k]
        return [d for k in sorted(_files) for d in _files[k]["docs"]]


# ---------------------------------------------------------------- 向量（可选）
def _model_dir() -> Path | None:
    if EMBED_DIR:
        return Path(EMBED_DIR)
    root = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / ("models--" + EMBED_REPO.replace("/", "--")) / "snapshots"
    for d in sorted(root.glob("*"), reverse=True):
        if (d / "tokenizer.json").exists() and (d / "onnx" / "model.onnx").exists():
            return d
    return None


class Embedder:
    def __init__(self, d: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.np = np
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        self.tok.enable_padding()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = 2   # 别抢语音识别的 CPU
        self.sess = ort.InferenceSession(str(d / "onnx" / "model.onnx"), opt, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def encode(self, texts: list[str]):
        np = self.np
        enc = self.tok.encode_batch(texts)
        feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in enc], dtype=np.int64)}
        out = self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
        v = out[:, 0] if out.ndim == 3 else out      # bge：取 [CLS]
        return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)


def embedder():
    """有本地向量模型就加载（只试一次），没有返回 None。"""
    global _embedder, _embed_tried
    if _embed_tried or not EMBED:
        return _embedder
    with _lock:
        if not _embed_tried:
            _embed_tried = True
            try:
                if d := _model_dir():
                    _embedder = Embedder(d)
            except Exception as e:
                print(f"(向量模型加载失败，只用关键词检索: {e})")
    return _embedder


def _db():
    DB.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = sqlite3.connect(DB, timeout=5)
    c.execute("create table if not exists emb (h text primary key, v blob)")
    return c


def _vectors(hashes: list[str]) -> dict:
    import numpy as np
    out = {}
    try:
        with _db() as c:
            for i in range(0, len(hashes), 500):
                part = hashes[i:i + 500]
                for h, v in c.execute(f"select h, v from emb where h in ({','.join('?' * len(part))})", part):
                    out[h] = np.frombuffer(v, dtype=np.float32)
    except sqlite3.Error:
        pass
    return out


def index_vectors(limit: int = 0) -> int:
    """把还没有向量的文档算出来存好。返回这次算了几条。平时由 warm() 在后台调。"""
    emb = embedder()
    if not emb:
        return 0
    all_ = docs()
    have = _vectors([d["h"] for d in all_])
    todo = [d for d in all_ if d["h"] not in have]
    if limit:
        todo = todo[:limit]
    for i in range(0, len(todo), 16):
        part = todo[i:i + 16]
        vecs = emb.encode([d["text"][:800] for d in part])
        with _db() as c:
            c.executemany("insert or replace into emb values (?, ?)", [(d["h"], v.tobytes()) for d, v in zip(part, vecs)])
    return len(todo)


def warm() -> None:
    """后台把新文档的向量补上（整理完记忆后、服务启动后调）。没有向量模型时什么都不做。"""
    global _bg
    if not EMBED or (_bg and _bg.is_alive()):
        return

    def go():
        try:
            index_vectors()
        except Exception as e:
            print(f"(算向量出错: {e})")
    _bg = threading.Thread(target=go, daemon=True, name="recall-embed")
    _bg.start()


# ---------------------------------------------------------------- 检索
def rank(query: str, since: str | None = None, until: str | None = None, kinds=None) -> list[dict]:
    """返回 [{doc, score, cover, cos, strong}]，相关的在前。cover：关键词那一路对上了多少（0–1，稀有的词算得多）；cos：语义相似度（没有向量是 None）。"""
    all_ = [d for d in docs() if (not kinds or d["kind"] in kinds)
            and (not since or not d["date"] or d["date"] >= since) and (not until or not d["date"] or d["date"] <= until)]
    if (since or until):
        all_ = [d for d in all_ if d["date"]]  # 限了日期就只要有日期的
    q = Counter(g for g in grams(query) if g not in STOP)
    if not all_ or not q:
        return []
    n = len(all_)
    avg = sum(d["len"] for d in all_) / n
    df = Counter(g for d in all_ for g in q if g in d["tf"])
    idf = {g: math.log(1 + (n - df[g] + 0.5) / (df[g] + 0.5)) for g in q}
    # cover：这句话里"要紧的词"对上了多少。中文按相邻两个字切，会切出一堆不是词的东西（"驼的""头怎"），所以要分清哪些是真的词：
    # - 词典 = 所有记忆、片段的标题和关键词（整理时模型写的）。在词典里的算要紧的词，权重 ×3；
    # - 只看整理过的文字（记忆、片段、日记）里出现过没有：对话原话里什么字都挨着出现过，不能说明它是个词；一次都没出现的只算一点点。
    cur = [d for d in docs() if d["kind"] != "talk"] or all_
    lexicon = set().union(*(d["lex"] for d in cur)) if cur else set()
    dfc = Counter(g for d in cur for g in q if g in d["tf"])
    cw = {g: (math.log(1 + len(cur) / dfc[g]) if dfc[g] else 0.15) * (3 if g in lexicon else 1) for g in q}
    total = sum(cw.values()) or 1.0
    usage = memory._usage()
    rows = []
    for d in all_:
        s = c = 0.0
        hits, keyhit = 0, False
        for g in q:
            if tf := d["tf"].get(g):
                s += idf[g] * tf * (K1 + 1) / (tf + K1 * (1 - B + B * d["len"] / avg))
                c += cw[g]
                hits += 1
                keyhit = keyhit or g in lexicon
        # strong：对上了词典里的词，或者对上了两个以上（只碰巧对上一个"打开""看看"这样的词不算数）
        rows.append({"doc": d, "bm": s, "cover": c / total, "cos": None, "strong": keyhit or hits >= 2, "q": set(q)})
    emb = embedder()
    if emb:
        vecs = _vectors([r["doc"]["h"] for r in rows])
        if vecs:
            qv = emb.encode([QUERY_PREFIX + query[:500]])[0]
            for r in rows:
                if (v := vecs.get(r["doc"]["h"])) is not None:
                    r["cos"] = float(qv @ v)
    by_bm = {id(r): i for i, r in enumerate(sorted((r for r in rows if r["bm"] > 0), key=lambda r: -r["bm"]))}
    by_cos = {id(r): i for i, r in enumerate(sorted((r for r in rows if r["cos"] is not None), key=lambda r: -r["cos"]))}
    out = []
    for r in rows:
        if r["bm"] <= 0 and (r["cos"] is None or r["cos"] < 0.35):
            continue
        rrf = (1 / (60 + by_bm[id(r)]) if id(r) in by_bm else 0) + (1 / (60 + by_cos[id(r)]) if id(r) in by_cos and r["cos"] >= 0.35 else 0)
        d = r["doc"]
        w = d["w"]
        if d["kind"] == "mem":
            w *= memory.weight(d["name"], memory._parse(memory.MEM / f"{d['name']}.md")[0] if (memory.MEM / f"{d['name']}.md").exists() else {}, usage)
        elif d["date"]:
            try:
                age = (memory._today() - dt.date.fromisoformat(d["date"][:10])).days
                w *= 0.7 + 0.3 * 0.5 ** (max(age, 0) / 180)   # 半年前的事稍微靠后一点，但不会沉底
            except ValueError:
                pass
        r["score"] = rrf * w * (0.5 + r["cover"])
        out.append(r)
    return sorted(out, key=lambda r: -r["score"])


_TITLES = {"mem": "相关记忆（要看全文用 read_memory）", "old": "以前的说法 / 已经过期的近况（现在不一定还对）", "ep": "以前聊过的片段",
           "diary": "日记里提到的", "talk": "以前的对话原话"}


def _mem_full(name: str) -> str:
    p = memory.MEM / f"{name}.md"
    if not p.exists():
        return ""
    meta, body = memory._parse(p)
    return f"{ago(meta.get('updated') or meta.get('created', ''))}{memory._line(name, meta)[2:]}\n  正文：{' '.join(body.split())}"


def _ep_show(d: dict, q: set, most: int = 6) -> str:
    """片段在「想起的」里怎么显示：摘要 + 和这句话最对得上的几条要点（全部要点 search_memory 能看到）。"""
    e = d.get("ep") or {}
    facts = sorted(e.get("facts") or [], key=lambda f: -len(q & set(grams(f))))
    facts = [f for f in facts if q & set(grams(f))][:most] or facts[:3]
    t0 = e.get("t0", "")
    return f"{ago(t0)}{t0[:10]} {t0[11:16]}「{e.get('title', '')}」{e.get('summary', '')}" + (f" 要点：{'；'.join(facts)}" if facts else "")


def search(query: str, limit: int = 8, since: str | None = None, until: str | None = None) -> str:
    for v in (since, until):
        if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            return "since / until 要写成 YYYY-MM-DD。"
    if not grams(query):
        return "要给出搜索的词。"
    rows = [r for r in rank(query, since, until) if r["cover"] >= 0.2 or (r["cos"] or 0) >= 0.5]
    parts, used = [], []
    for kind in ("mem", "old", "ep", "diary", "talk"):
        hit = [r for r in rows if r["doc"]["kind"] == kind and (kind != "talk" or r["cover"] >= 0.5 or (r["cos"] or 0) >= 0.55)][:limit]
        if hit:
            parts.append(_TITLES[kind] + "：\n" + "\n".join("- " + r["doc"]["show"] for r in hit))
            used += [r["doc"]["name"] for r in hit if kind == "mem"]
    memory.touch(used)
    span = f"（{since or '最早'} 到 {until or '现在'}）" if since or until else ""
    return "\n\n".join(parts) or f"没找到和「{query}」有关的记忆或聊天{span}。"


CUE_MIN, CUE_COS, CUE_LIMIT = 0.45, 0.62, 2   # 情境勾起的（刚才聊的、对方眼前的窗口）：要对得更准才算，最多两条
SOON_DAYS = 3   # 日子：这么多天以内要发生的事


def _pick(rows, before: str, skip_mem: bool, limits: dict, taken: set) -> dict:
    """从排好序的结果里挑：经验、最近几天的日记本来就在 system 里，当前对话里的原话不要，每类不超过 limits。"""
    picked: dict[str, list] = {}
    for r in rows:
        d = r["doc"]
        if d["key"] in taken:
            continue
        if d["kind"] == "mem" and (skip_mem or memory._parse(memory.MEM / f"{d['name']}.md")[0].get("type") == "lesson"):
            continue  # 经验本来就整段在 system 里
        if d["kind"] == "old" and d["name"].startswith("lesson-"):
            continue  # 经验的旧写法没有用
        if before and d["kind"] in ("talk", "ep") and d["t"] >= before:
            continue
        if d["kind"] == "diary" and d["key"].startswith("diary:") and d["date"] >= (memory._today() - dt.timedelta(days=memory.DIARY_DAYS)).isoformat():
            continue  # 最近几天的日记本来就在 system 里
        if d["kind"] == "talk" and r["cover"] < 0.5 and (r["cos"] or 0) < 0.6:
            continue
        got = picked.setdefault(d["kind"], [])
        if len(got) < limits.get(d["kind"], 0):
            got.append(r)
            taken.add(d["key"])
    return picked


def _show(picked: dict) -> list[str]:
    parts = []
    if mems := picked.get("mem"):
        names = [r["doc"]["name"] for r in mems]
        memory.touch(names)
        linked = []
        for n in names:  # 顺着"相关的记忆"多想一步
            meta = memory._parse(memory.MEM / f"{n}.md")[0]
            linked += [x.strip() for x in (meta.get("links") or "").split(",") if x.strip() and x.strip() not in names + linked]
        lines = [_mem_full(n) for n in names] + [_mem_full(n) for n in linked[:3] if (memory.MEM / f"{n}.md").exists()]
        parts.append("记忆：\n" + "\n".join(l for l in lines if l))
    if eps := picked.get("ep"):
        parts.append("以前聊过的片段：\n" + "\n".join("- " + blur(_ep_show(r["doc"], r["q"]), r["doc"]["date"]) for r in eps))
    for kind, title in (("old", "以前的说法 / 已经过期的近况（现在不一定还对，只当背景）"), ("diary", "更早的日记"), ("talk", "当时的原话")):
        if got := picked.get(kind):
            parts.append(title + "：\n" + "\n".join("- " + ago(r["doc"]["date"]) + blur(r["doc"]["show"], r["doc"]["date"]) for r in got))
    return parts


def dates(today: dt.date | None = None) -> str:
    """日子勾起的：几天以内要发生的事（记的时候就知道是以后的事），往年的今天发生过的事。没有就空串。"""
    today = today or memory._today()
    soon, past = [], []
    for name, meta in memory._entries():
        ev = str(meta.get("event") or "")[:10]
        try:
            d = dt.date.fromisoformat(ev)
        except ValueError:
            continue
        known = str(meta.get("created") or "")[:10]
        desc = meta.get("description", "")
        if today <= d <= today + dt.timedelta(days=SOON_DAYS) and known and known < ev:
            when = {0: "今天", 1: "明天", 2: "后天"}.get((d - today).days, f"{(d - today).days} 天后")
            soon.append(f"- {when}（{ev}）：{desc}（{name}）")
        elif d.year < today.year and (d.month, d.day) == (today.month, today.day):
            past.append(f"- {today.year - d.year} 年前的今天：{desc}（{name}）")
    out = []
    if soon:
        out.append("快到的日子（以前就知道的安排，现在情况可能变了）：\n" + "\n".join(soon))
    if past:
        out.append("往年的今天：\n" + "\n".join(past))
    return "\n".join(out)


def auto(text: str, before: str = "", skip_mem: bool = False, context: str = "", on_dates: bool = False) -> str:
    """每轮开始时自动想起来的东西（跟在对方这句话前面给她看）。像人一样，不只是被这句话勾起来：
    - 这句话本身（主要的一路）；
    - context：刚才在聊的上一句、对方眼前的窗口标题——要对得更准才算（CUE_MIN / CUE_COS），最多 CUE_LIMIT 条，和上一路不重复；
    - on_dates：隔了一阵重新聊起时，想起快到的日子和往年的今天（dates）。
    before：这个时刻（ISO）之后的对话原话和片段不要（它们就在当前对话里）。skip_mem：索引里已经带着全部记忆的正文时，不重复带记忆。
    没什么相关的返回空串。"""
    if not AUTO:
        return ""
    taken: set = set()
    parts = []
    if len(set(grams(text))) >= 2:
        rows = [r for r in rank(text) if (r["cover"] >= AUTO_MIN and r["strong"]) or (r["cos"] or 0) >= AUTO_COS]
        parts += _show(_pick(rows, before, skip_mem, AUTO_LIMITS, taken))
    if context and len(set(grams(context))) >= 2:
        rows = [r for r in rank(context) if (r["cover"] >= CUE_MIN and r["strong"]) or (r["cos"] or 0) >= CUE_COS]
        picked = _pick(rows, before, skip_mem, {k: CUE_LIMIT for k in AUTO_LIMITS}, taken)
        n = 0
        for k in list(picked):  # 两类加起来也最多 CUE_LIMIT 条
            picked[k] = picked[k][:max(0, CUE_LIMIT - n)]
            n += len(picked[k])
        if extra := _show({k: v for k, v in picked.items() if v}):
            parts.append("（下面是顺着刚才聊的、或者对方眼前的东西想起的）\n" + "\n".join(extra))
    if on_dates and (d := dates()):
        parts.append(d)
    return "\n".join(parts)
