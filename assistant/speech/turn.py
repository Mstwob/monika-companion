"""对方说完了没有：按意思判断，不只靠停顿多久。

以前只看停顿：停 END_SILENCE 秒（1.2）算说完。说到一半停下来想一想，前半句就被当成一整句交给她。
现在：停顿 SPEC_PAUSE（0.4 秒）时本来就会先把已经说的拿去识别（session._early_stt），识别出来的文字接着问 Haiku
「这句话说完了没有」（带上她刚才说的最后一句，"嗯……火锅" 这种回答才判得对），结果写进 box["end"]。
Haiku 一次大约 0.9 秒（实测 10 句全对），加上识别，结果多半在对方停下 1.5 秒左右才到，所以分两种情况：
  - 结果在 END_SILENCE 之前就到了（少见）：说完了马上结束录音；没说完就最多等到 END_MAX 秒（listen.Mic.listen）；
  - 结果来晚了（常见）：话照常在 END_SILENCE 交给她，不变慢。判出"没说完"的话，她先别出声 MERGE_WAIT 秒
    （voice.Speaker.hold_until）；对方在这段时间里接着说、她还没出声也没动手，就把两段合成一句重新交给她，
    被打断的那半轮从上下文里收回（session._continues → server Said.merge → brain.withdraw_last）。
MONIKA_SMART_END=0 关掉，就只看停顿。每次判断大约 $0.0002。
"""
import threading
import time

from config import END_MAX, MODEL, SMART_END
from core import budget

PROMPT = ("你在一段语音对话里帮忙判断：对方这句话说完了没有（对方说话中间停了一下，要决定是马上接话，还是再等等）。"
          "说完了 = 意思完整、在等回应（问题、请求、陈述、回答、简短的「嗯」「好」「对」也算说完）。"
          "没说完 = 明显话说一半（以「然后」「就是」「那个」「我想」「因为」这类词结尾、句子缺后半截、在列举还没列完）。"
          "拿不准就算说完。只回一个字：完 或 没。")


def last_reply(messages: list) -> str:
    """她刚才说的最后一句（判断"嗯……火锅"这种回答说没说完要用）。"""
    for m in reversed(messages or []):
        if m.get("role") != "assistant":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c[-120:]
        text = "".join(getattr(b, "text", None) or (b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else "") for b in c or [])
        if text.strip():
            return text.strip()[-120:]
    return ""


def finished(client, text: str, before: str = "") -> bool | None:
    """问 Haiku 这句说完没有：True 说完了 / False 没说完 / None 判不了（关着、超支、出错）。"""
    if not SMART_END or not text.strip() or budget.blocked("user"):
        return None
    t0 = time.time()
    try:
        ctx = f"她刚才说：{before}\n" if before else ""
        resp = client.messages.create(
            model=MODEL, max_tokens=4, system=PROMPT, thinking={"type": "disabled"}, timeout=3.0,
            messages=[{"role": "user", "content": f"{ctx}对方（语音识别的，可能有错字）：{text.strip()}"}])
        budget.add(budget.cost(resp.usage), "upkeep")
        out = "".join(getattr(b, "text", "") for b in resp.content).strip()
    except Exception as e:
        print(f"[说完判定] 出错，按停顿算：{e}")
        return None
    verdict = None if not out else not out.startswith("没")
    print(f"[说完判定] {'完' if verdict else '没完' if verdict is False else '?'}（{time.time() - t0:.1f} 秒）{text.strip()[:40]!r}")
    return verdict


def judge_later(box: dict, client, text: str, before: str = "") -> None:
    """在另一个线程里判断，结果写进 box["end"]（识别结果不用等它）。"""
    def run():
        box["end"] = finished(client, text, before)
    threading.Thread(target=run, daemon=True, name="turn-end").start()
