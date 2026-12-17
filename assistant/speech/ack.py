"""先应一声：对方说完，她要想几秒才开口（中位 4 秒多，四分之一超过 9 秒），真人这时候不会一声不吭。
话交给她 ACK_DELAY 秒后她还没出声，就先放一个提前合成好的短音（"嗯……""好，我看看"），再说正式的回答。

- 短音按这句话的样子挑：让她做事的 → "好，我看看"；问她的 → "嗯……"；随便说说的 → "嗯嗯"。同一类里轮着用，不连着重复。
- 用和她说话一样的引擎、音色提前合成，存在 RUNTIME/ack/ 里（换了音色文件名就变，会重新合成）；
  还没合成好的不临时去合成（那样就不是"马上"了），这次就不应。
- 走 Speaker 播放：回声判断、插话打断、"先别出声"（hold_until）都照常管得到。
MONIKA_ACK=0 关掉。
"""
import hashlib
import os
import random
import re
import shutil
import threading

from config import RUNTIME, TTS_ENGINE, TTS_SPEED, TTS_VOICE

ACK = os.environ.get("MONIKA_ACK", "1") != "0"
ACK_DELAY = float(os.environ.get("MONIKA_ACK_DELAY", "1.0"))
DIR = RUNTIME / "ack"

ACKS = {
    "do": ["好，我看看。", "嗯，等我一下。", "好哦。"],
    "ask": ["嗯……", "唔……", "嗯，我想想。"],
    "chat": ["嗯嗯。", "嗯……", "哦——"],
}
DO_RE = re.compile(r"帮我|给我|替我|打开|关掉|关一下|关了|播放|放一下|放首|搜|查一下|查查|找一下|找找|设个|提醒|发给|发到|截个|看看|看一下|记一下|记下")
ASK_RE = re.compile(r"[?？]|吗|呢$|什么|为什么|怎么|哪|谁|多少|你觉得|你喜欢|你想")
_last: dict = {}


def kind_of(text: str) -> str:
    t = text.strip()
    if DO_RE.search(t):
        return "do"
    if ASK_RE.search(t):
        return "ask"
    return "chat"


def choose(text: str) -> str:
    """这句话该应哪一声（同一类里不和上次一样）。"""
    k = kind_of(text)
    opts = [a for a in ACKS[k] if a != _last.get(k)] or ACKS[k]
    _last[k] = pick = random.choice(opts)
    return pick


def _path(text: str):
    from speech import voice
    key = f"{voice.ENGINE}|{TTS_ENGINE}|{TTS_VOICE}|{voice.DOUBAO_VOICE}|{TTS_SPEED}|{text}"
    return DIR / (hashlib.sha1(key.encode()).hexdigest()[:16] + ".mp3")


def clip(text: str) -> str | None:
    """合成好的短音文件；还没有就 None（不临时合成）。"""
    p = _path(text)
    return str(p) if p.exists() else None


def prepare() -> None:
    """后台把所有短音合成好（已经有的跳过）。服务开语音时调一次。"""
    if not ACK:
        return

    def run():
        from speech import voice
        DIR.mkdir(parents=True, exist_ok=True)
        for text in sorted({a for v in ACKS.values() for a in v}):
            p = _path(text)
            if p.exists():
                continue
            tmp = voice.synth(text)
            if tmp:
                shutil.move(tmp, p)
    threading.Thread(target=run, daemon=True, name="ack-prepare").start()
