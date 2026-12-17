"""对比几家语音识别对你本人中文的准确度：屏幕上出一句话，你照着念，录下来分别交给各家识别，算错字率。

用法（在 assistant/ 目录，自己的终端里跑——要用麦克风）：
  .venv/bin/python dev/stt_try.py            逐句录音并对比（按回车开始录，念完再按回车）
  .venv/bin/python dev/stt_try.py --replay   不重新录，用上次存下来的录音再对比一遍
录音存在 .runtime/stt_samples/（不进 git）。用的是系统默认麦克风，和 Monika 待机时听的是同一个。
对比的引擎：Groq whisper-large-v3-turbo（现在用的）、Groq whisper-large-v3、豆包大模型识别（要在控制台开通）、本地 Whisper base。
"""
import base64
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

import numpy as np

ASSIST = Path(__file__).resolve().parent.parent  # assistant/（开发脚本放在 assistant/dev/ 里）
sys.path.insert(0, str(ASSIST))

from speech import listen

OUT = listen.RUNTIME / "stt_samples"
SENTENCES = [
    "帮我打开谷歌浏览器，搜一下最新的人工智能消息。",
    "今天晚上想吃火锅，你帮我看看附近有什么好吃的店。",
    "把刚才那个文件发到我的邮箱，然后提醒我明天早上九点开会。",
    "这个模型的价格是多少，跟上一代比便宜了多少？",
    "我有点累了，放一首李宗盛的歌吧。",
    "看一下屏幕上这个报错是什么意思，帮我查查怎么解决。",
]
DOUBAO_ASR = "https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash"


def record(path: Path) -> np.ndarray:
    """按回车开始，再按回车结束。存成 16k 单声道 wav，返回 float32。"""
    input("  按回车开始录音…")
    p = subprocess.Popen(["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf = bytearray()

    def pump():  # 一直读，不然管道满了 pw-record 会卡住
        while chunk := p.stdout.read(4096):
            buf.extend(chunk)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    input("  ● 正在录，念完按回车…")
    time.sleep(0.3)
    p.terminate()
    t.join(2)
    pcm = bytes(buf[: len(buf) // 2 * 2])
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return np.frombuffer(pcm, np.int16).astype(np.float32) / 32768


def load(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768


def wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def groq(model: str):
    def run(audio: np.ndarray) -> str:
        old, listen.GROQ_MODEL = listen.GROQ_MODEL, model
        try:
            return listen.transcribe_cloud(audio)
        finally:
            listen.GROQ_MODEL = old
    return run


def doubao(audio: np.ndarray) -> str:
    """豆包大模型录音文件极速版识别（新版控制台 API Key）。没开通会抛 RuntimeError。"""
    body = {"user": {"uid": "monika"}, "audio": {"data": base64.b64encode(wav_bytes(audio)).decode(), "format": "wav"},
            "request": {"model_name": "bigmodel"}}
    req = urllib.request.Request(DOUBAO_ASR, data=json.dumps(body).encode(), headers={
        "X-Api-Key": os.environ["VOLC_TTS_API_KEY"], "X-Api-Resource-Id": "volc.seedasr.auc",
        "X-Api-Request-Id": str(uuid.uuid4()), "X-Api-Sequence": "-1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(e.headers.get("X-Api-Message") or f"HTTP {e.code}") from e
    return (data.get("result") or {}).get("text") or ""


def cer(ref: str, hyp: str) -> float:
    """错字率：去掉标点后的编辑距离 / 原句字数。"""
    a, b = (re.sub(r"[^\w]", "", s).lower() for s in (ref, hyp))
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1] / max(len(a), 1)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if "--replay" not in sys.argv:
        listen.set_mic_volume(listen.pick_mic())  # 和 Monika 语音模式用同一个麦克风音量
    engines = {"Groq turbo（现在用的）": groq("whisper-large-v3-turbo"), "Groq large-v3": groq("whisper-large-v3")}
    if os.environ.get("VOLC_TTS_API_KEY"):
        engines["豆包大模型"] = doubao
    if listen.local_model() is not None:
        engines["本地 Whisper base"] = listen.transcribe_local
    total = {name: [] for name in engines}
    dead = {}
    for i, sent in enumerate(SENTENCES, 1):
        path = OUT / f"{i:02d}.wav"
        print(f"\n[{i}/{len(SENTENCES)}] 请念：{sent}")
        if "--replay" in sys.argv:
            if not path.exists():
                print("  （没有这句的录音，跳过）")
                continue
            audio = load(path)
        else:
            audio = record(path)
        frames = np.sqrt(np.mean(audio[: len(audio) // 1600 * 1600].reshape(-1, 1600) ** 2, axis=1)) * 32768
        quiet, loud = (float(np.percentile(frames, q)) for q in (10, 90)) if len(frames) else (0.0, 0.0)
        print(f"  录了 {len(audio) / 16000:.1f} 秒，安静时音量 {quiet:.0f}，说话时 {loud:.0f}")
        if quiet > 3000:
            print("  ⚠️ 这段几乎全是噪声（麦克风增益太高），识别结果不作数。")
        for name, fn in engines.items():
            if name in dead:
                continue
            t = time.time()
            try:
                text = fn(audio)
            except Exception as e:  # 一家不可用不影响别家
                dead[name] = str(e)[:120]
                print(f"  {name}：不可用（{dead[name]}）")
                continue
            err = cer(sent, text)
            total[name].append(err)
            print(f"  {name}：错字率 {err * 100:3.0f}%  {time.time() - t:.1f}s  → {text}")
    print("\n==== 平均错字率（越低越好）====")
    for name, errs in sorted(total.items(), key=lambda kv: sum(kv[1]) / len(kv[1]) if kv[1] else 9):
        print(f"  {name}：" + (f"{sum(errs) / len(errs) * 100:.0f}%（{len(errs)} 句）" if errs else f"不可用：{dead.get(name, '没有录音')}"))
    print(f"\n录音在 {OUT}，想再比一遍：.venv/bin/python dev/stt_try.py --replay")


if __name__ == "__main__":
    main()
