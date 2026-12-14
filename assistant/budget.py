"""花费统计和每日预算。

每次调 Claude 后按 usage 算钱，记进 .runtime/spend.json（按日期，分 total / task）。
- 当天总花费到 DAILY_BUDGET：不再调 Claude，直接告诉用户额度用完了。
- 定时任务（主动轮次）默认不单独设额度（用户 2026-12-13 要求），只受每日总额管；设了 TASK_BUDGET（>0）时花到它就跳过定时任务。
两个上限都能在 .env 里改：MONIKA_DAILY_BUDGET、MONIKA_TASK_BUDGET（美元）。
"""
import json
import os
import threading
import time

from config import MODEL, RUNTIME

# 美元 / 百万 token（输入, 输出）。没列出的模型按最贵的算，宁可多算。
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),
}
FALLBACK = (8.00, 40.00)
CACHE_WRITE, CACHE_READ = 1.25, 0.10  # 相对输入价的倍数
CACHE_READ_PRICE = {"claude-sonnet-5-5": 0.10, "claude-opus-5-5": 0.20, "claude-fable-5-2": 0.20}  # 缓存读价不是 0.1 倍的模型，单独写（美元 / 百万）
WEB_SEARCH = 0.01                     # 每次联网搜索

# 云端朗读：按各家返回的计费字符数算，人民币换成美元记进同一本账（算在每日总额里）
CNY_PER_USD = float(os.environ.get("MONIKA_CNY_PER_USD", "7.2"))
TTS_CNY_PER_CHAR = {"doubao": 3.0 / 10000, "minimax": 2.0 / 10000}

DAILY_BUDGET = float(os.environ.get("MONIKA_DAILY_BUDGET", "1.0"))
TASK_BUDGET = float(os.environ.get("MONIKA_TASK_BUDGET", "0"))  # 0 = 不单独限（以前默认 0.3）
LEDGER = RUNTIME / "spend.json"
_lock = threading.Lock()


def cost(usage, model: str = MODEL) -> float:
    pin, pout = PRICES.get(model, FALLBACK)
    g = lambda k: getattr(usage, k, 0) or 0
    searches = getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0
    read = CACHE_READ_PRICE.get(model, pin * CACHE_READ)
    return (g("input_tokens") * pin + g("output_tokens") * pout
            + g("cache_creation_input_tokens") * pin * CACHE_WRITE
            + g("cache_read_input_tokens") * read) / 1e6 + searches * WEB_SEARCH


def _load() -> dict:
    try:
        return json.loads(LEDGER.read_text())
    except (OSError, ValueError):
        return {}


def today() -> dict:
    with _lock:
        return _load().get(time.strftime("%Y-%m-%d"), {"total": 0.0, "task": 0.0})


def add(amount: float, kind: str = "user") -> dict:
    with _lock:
        data = _load()
        day = time.strftime("%Y-%m-%d")
        d = data.setdefault(day, {"total": 0.0, "task": 0.0})
        d["total"] += amount
        if kind in ("task", "tts"):
            d[kind] = d.get(kind, 0.0) + amount
        for k in sorted(data)[:-30]:  # 只留最近 30 天
            del data[k]
        LEDGER.parent.mkdir(mode=0o700, exist_ok=True)
        tmp = LEDGER.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(LEDGER)
        return dict(d)


def add_tts(engine: str, chars: int) -> None:
    """云端朗读了 chars 个计费字符。"""
    if chars > 0 and engine in TTS_CNY_PER_CHAR:
        add(chars * TTS_CNY_PER_CHAR[engine] / CNY_PER_USD, "tts")


def blocked(kind: str = "user") -> str | None:
    """超预算就返回原因（给用户看的话），没超返回 None。"""
    d = today()
    if d["total"] >= DAILY_BUDGET:
        return f"今天的额度用完了（已花 ${d['total']:.3f}，上限 ${DAILY_BUDGET:.2f}），明天再聊吧。要提高上限可以改 .env 里的 MONIKA_DAILY_BUDGET。"
    if kind == "task" and TASK_BUDGET > 0 and d["task"] >= TASK_BUDGET:
        return f"今天定时任务的额度用完了（已花 ${d['task']:.3f}，上限 ${TASK_BUDGET:.2f}），这个任务先跳过。"
    return None
