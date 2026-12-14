"""声音：朗读（edge-tts + mpv）、麦克风（pw-record + 能量 VAD）、转文字（Groq / 本地 Whisper）。

单独运行（在 assistant/ 下）：.venv/bin/python -m speech.voice 你好   # 只测朗读
"""
import http.client
import urllib.parse
import asyncio
import base64
import io
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

import numpy as np

from core import budget
from config import (DOUBAO_VOICE, ECHO_CANCEL, END_SILENCE, FRAME, GROQ_MODEL, BT_MIC_VOLUME, MIC_SOURCE, MIC_VOLUME, RATE, RUNTIME, TTS_AUTO_EMOTION, TTS_EMOTION, TTS_ENGINE, TTS_MODEL, TTS_SPEED, TTS_VOICE,
                    VOICE, WHISPER_MODEL)

WAKE_RE = re.compile(
    r"(hey|hi|hay|嘿|嗨|海|黑|哎|诶|喂)?[\s,，.。!！]*"
    r"(monika|monica|monique|莫妮卡|莫尼卡|摩妮卡|摩尼卡|魔妮卡|魔尼卡|默妮卡|墨妮卡|莫妮可|莫尼可|莫妮咖|莫妮佳)",
    re.I,
)
CONFIRM_WORDS = ("确认", "确定", "好的", "好", "是", "可以", "执行", "行", "yes", "ok", "对")
# Whisper 听到杂音/静音时会编出这些（训练数据里视频片尾的字）。实测"词曲 李宗盛"一上午出现好几次，她还接着聊起了李宗盛
HALLUCINATIONS = ("ming pao", "字幕", "谢谢观看", "订阅", "请不吝", "感谢观看", "thanks for watching", "amara",
                  "词曲", "作词", "作曲", "编曲", "李宗盛", "李宗监", "优优独播", "独播剧场", "请稍后再", "谢谢大家", "点赞")
PROMPT = "Hey Monika，嘿 莫妮卡。以下是普通话语音指令。"


def strip_wake(text: str):
    """命中唤醒词就返回后面的指令（可能是空串），没命中返回 None。"""
    m = WAKE_RE.search(text)
    if not m:
        return None
    return text[m.end():].strip(" ,，.。!！?？")


def is_yes(answer: str) -> bool:
    """语音确认：必须是一句简短的、以肯定词开头的话。"是什么意思""可以先等等吗""执行什么"都不算。"""
    a = re.sub(r"[\s,，.。!！?？、~…]+", "", answer.lower())
    if not a or len(a) > 10 or any(n in a for n in ("不", "别", "取消", "等", "吗", "么", "呢", "啥", "慢")):
        return False
    return a.startswith(CONFIRM_WORDS + ("嗯",))


# ---------------------------------------------------------------- 朗读
EC_SINK, EC_SOURCE = "monika-ec-sink", "monika-ec-source"  # echo-cancel.conf 里的节点名
_device: str | None = None  # 播放设备（开了回声消除就是 EC_SINK），None = 系统默认


def mpv_cmd(path: str) -> list[str]:
    # --keep-open=no：用户的 mpv.conf 有 keep-open=yes，不覆盖的话放完不退出。
    cmd = ["mpv", "--no-video", "--really-quiet", "--keep-open=no"]
    if _device:
        cmd.append(f"--audio-device=pipewire/{_device}")
    return cmd + [path]


def mpv_pcm_cmd() -> list[str]:
    cmd = ["mpv", "--no-video", "--really-quiet", "--keep-open=no", "--cache=no", "--demuxer=rawaudio",
           "--demuxer-rawaudio-format=s16le", f"--demuxer-rawaudio-rate={PCM_RATE}", "--demuxer-rawaudio-channels=1"]
    if _device:
        cmd.append(f"--audio-device=pipewire/{_device}")
    return cmd + ["-"]


def envelope(path: str, step: float = 0.05) -> tuple[float, list[float]]:
    """一段朗读音频的时长和音量曲线（每 step 秒一个 0–1 的值），给形象窗口对嘴型用。解不出来返回 (0, [])。"""
    try:
        raw = subprocess.run(["ffmpeg", "-v", "quiet", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "8000", "-"],
                             capture_output=True, timeout=5).stdout
        a = np.frombuffer(raw[:len(raw) // 2 * 2], dtype=np.int16).astype(np.float32)
        n = int(8000 * step)
        if len(a) < n:
            return 0.0, []
        rms = np.sqrt((a[:len(a) // n * n].reshape(-1, n) ** 2).mean(1))
        top = float(np.percentile(rms, 95)) or 1.0
        return len(a) / 8000, [round(min(1.0, float(v) / top), 2) for v in rms]
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0.0, []


def headphones() -> bool:
    """声音是不是从耳机出（默认输出不是电脑自带的扬声器/HDMI）：这时麦克风听不到她自己，可以直接插话。"""
    try:
        sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=5).stdout.strip()
        return bool(sink) and not any(k in sink for k in ("Speaker", "HDMI", "hdmi"))
    except (OSError, subprocess.SubprocessError):
        return False


def play_timeout(text: str) -> float:
    return 15 + len(text) / 2  # 声卡卡住时 mpv 也不退出，按文字长度给上限（中文约 4 字/秒，再留余量）


MINIMAX_URL = "https://api.minimaxi.com/v1/t2a_v2"  # 同步语音合成（国内站），返回 hex 编码的 mp3
DOUBAO_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"  # 豆包语音合成 2.0（新版控制台的 API Key）
_off_until: dict[str, float] = {}  # 引擎名 → 停用到什么时候：出错后先停一阵，免得每句都白等一次超时
tts_chars = 0             # 这次运行里云端朗读计费的字符数（按字符收费）


# 按句子内容给朗读带语气：(名字, 命中这些词, 给豆包的语气指令)。从上往下第一条命中的算；都没命中就不带指令，让模型自己读。
# 指令走豆包 2.0 的 additions.context_texts（实测接口接受、不另外计费，同一句话带"难过"指令时读得更慢）。
EMOTIONS = (
    ("soft", re.compile(r"晚安|好梦|睡吧|快去睡|早点睡|嘘"), "用很轻、很温柔、哄人睡觉的语气，慢一点说"),
    ("sad", re.compile(r"心疼|难过|辛苦了|抱抱|别怕|别哭|对不起|委屈|没事的|我在呢"), "用心疼、温柔、放轻的语气说"),
    ("shy", re.compile(r"害羞|脸红|讨厌啦|才没有|哼|人家"), "用害羞、撒娇的语气说"),
    ("happy", re.compile(r"哈哈|嘿嘿|太好了|开心|真棒|好耶|厉害|恭喜|喜欢你|爱你|想你"), "用开心、轻快、带着笑意的语气说"),
)


MOOD_HINT = lambda: ""  # 她现在心情的语气（server 接上 state.voice_hint）：这句话本身没带出语气时用它，心情就能听出来


def emotion_of(text: str) -> tuple[str, str]:
    """这句话该用什么语气读：(名字, 给豆包的指令)；没有特别的语气就是 ("", "")。MONIKA_TTS_AUTO_EMOTION=0 关掉。"""
    if TTS_AUTO_EMOTION:
        for name, pat, hint in EMOTIONS:
            if pat.search(text):
                return name, hint
        try:
            if hint := MOOD_HINT():
                return "mood", hint
        except Exception:
            pass
    return "", ""


_REAL_URLOPEN = urllib.request.urlopen
_conns: dict[str, list] = {}   # 主机 → [长连接, 上次用的时刻]
_conn_lock = threading.Lock()
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


def _connect(host: str, fresh: bool = False) -> http.client.HTTPSConnection:
    """到 host 的长连接（调用方拿着 _conn_lock）。闲了 40 秒以上的当它已经断了，重连。"""
    c = _conns.get(host)
    if c and (fresh or time.time() - c[1] > 40):
        c[0].close()
        c = None
    if not c:
        conn = http.client.HTTPSConnection(host, timeout=20)
        conn.connect()
        c = _conns[host] = [conn, 0.0]
    c[1] = time.time()
    return c[0]


def _keep_post(req: urllib.request.Request) -> tuple[int, bytes]:
    """用长连接发一个 POST，返回 (状态码, 内容)。实测建一次连接要 1 秒，每个请求都新建的话合成、识别各白等 1 秒。"""
    if urllib.request.urlopen is not _REAL_URLOPEN:  # 离线测试换掉了 urlopen：走它，不碰网络
        with urllib.request.urlopen(req, timeout=20) as r:
            return 200, r.read()
    u = urllib.parse.urlparse(req.full_url)
    with _conn_lock:
        for attempt in (0, 1):
            try:
                c = _connect(u.netloc, fresh=attempt == 1)
                c.request("POST", u.path, body=req.data, headers=dict(req.header_items()))
                r = c.getresponse()
                data = r.read()
                _conns[u.netloc][1] = time.time()
                return r.status, data
            except (http.client.HTTPException, OSError):  # 连接被对面关了：重连再试一次
                if u.netloc in _conns:
                    _conns.pop(u.netloc)[0].close()
                if attempt:
                    raise
    return 0, b""


def warm(tts: bool = True, stt: bool = True) -> None:
    """提前把豆包（朗读）和 Groq（识别）的连接建好，另起线程，不等。"""
    hosts = []
    if tts and ENGINE in ("auto", "doubao") and os.environ.get("VOLC_TTS_API_KEY") and time.time() >= _off_until.get("doubao", 0):
        hosts.append(urllib.parse.urlparse(DOUBAO_URL).netloc)
    elif tts and ENGINE in ("auto", "minimax") and os.environ.get("MINIMAX_API_KEY") and time.time() >= _off_until.get("minimax", 0):
        hosts.append(urllib.parse.urlparse(MINIMAX_URL).netloc)
    if stt and os.environ.get("GROQ_API_KEY"):
        hosts.append(urllib.parse.urlparse(GROQ_URL).netloc)

    def go():
        for h in hosts:
            with _conn_lock:
                try:
                    _connect(h)
                except OSError:
                    pass
    if hosts and urllib.request.urlopen is _REAL_URLOPEN:
        threading.Thread(target=go, daemon=True, name="warm").start()


warm_tts = warm


def _doubao_post(req: urllib.request.Request) -> str:
    status, data = _keep_post(req)
    raw = data.decode("utf-8", "replace")
    if status != 200:
        raise RuntimeError(f"豆包 HTTP {status}: {raw[:160]}")
    return raw


def _synth_doubao(text: str, path: str) -> None:
    """用豆包合成一句，写到 path。出错抛异常。返回的是一串连着的 JSON，每个带一段 base64 音频。"""
    global tts_chars
    rate = max(-50, min(100, round((TTS_SPEED - 1) * 100)))  # 0 = 原速，100 = 2 倍，-50 = 0.5 倍
    body = {"user": {"uid": "monika"}, "req_params": {"text": text, "speaker": DOUBAO_VOICE,
            "audio_params": {"format": "mp3", "sample_rate": 24000, "speech_rate": rate}}}
    if hint := emotion_of(text)[1]:
        body["req_params"]["additions"] = json.dumps({"context_texts": [hint]}, ensure_ascii=False)
    req = urllib.request.Request(DOUBAO_URL, data=json.dumps(body).encode(), headers={
        "X-Api-Key": os.environ["VOLC_TTS_API_KEY"], "X-Api-Resource-Id": "seed-tts-2.0",
        "X-Api-Request-Id": str(uuid.uuid4()), "X-Control-Require-Usage-Tokens-Return": "*",
        "Content-Type": "application/json"})
    raw = _doubao_post(req)
    audio, used, dec, i = b"", 0, json.JSONDecoder(), 0
    while i < len(raw):
        if raw[i] in " \r\n\t":
            i += 1
            continue
        obj, i = dec.raw_decode(raw, i)
        if obj.get("code") not in (0, None, 20000000):
            raise RuntimeError(f"豆包 {obj.get('code')}: {obj.get('message')}")
        if obj.get("data"):
            audio += base64.b64decode(obj["data"])
        used = int((obj.get("usage") or {}).get("text_words") or used)
    if not audio:
        raise RuntimeError("豆包没返回音频")
    with open(path, "wb") as f:
        f.write(audio)
    tts_chars += used
    budget.add_tts("doubao", used)


def _synth_minimax(text: str, path: str) -> None:
    """用 MiniMax 合成一句，写到 path。出错抛异常。"""
    global tts_chars
    voice_setting = {"voice_id": TTS_VOICE, "speed": TTS_SPEED}
    if TTS_EMOTION:
        voice_setting["emotion"] = TTS_EMOTION
    body = {"model": TTS_MODEL, "text": text, "stream": False, "output_format": "hex", "language_boost": "Chinese",
            "voice_setting": voice_setting,
            "audio_setting": {"format": "mp3", "sample_rate": 32000, "bitrate": 128000, "channel": 1}}
    req = urllib.request.Request(MINIMAX_URL, data=json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {os.environ['MINIMAX_API_KEY']}", "Content-Type": "application/json"})
    status, raw = _keep_post(req)  # 长连接：以前每句都新建 HTTPS 连接，白等约 1 秒
    if status != 200:
        raise RuntimeError(f"MiniMax HTTP {status}: {raw[:120]!r}")
    data = json.loads(raw)
    base = data.get("base_resp") or {}
    if base.get("status_code") != 0:
        raise RuntimeError(f"MiniMax {base.get('status_code')}: {base.get('status_msg')}")
    audio = bytes.fromhex((data.get("data") or {}).get("audio") or "")
    if not audio:
        raise RuntimeError("MiniMax 没返回音频")
    with open(path, "wb") as f:
        f.write(audio)
    used = int((data.get("extra_info") or {}).get("usage_characters") or 0)
    tts_chars += used
    budget.add_tts("minimax", used)


PCM_RATE = 32000   # 流式朗读用的裸 PCM：16 位单声道 32kHz，一秒 64000 字节


def _stream_minimax(text: str):
    """MiniMax 流式合成：一段一段地产出 PCM 字节（实测 37 字的一句，第一段 0.78 秒就到，整句要 1.4 秒；
    以前非流式要等 1.66 秒才能开始放）。还没产出就出错会抛异常，调用方可以换别家。"""
    global tts_chars
    voice_setting = {"voice_id": TTS_VOICE, "speed": TTS_SPEED}
    if TTS_EMOTION:
        voice_setting["emotion"] = TTS_EMOTION
    body = {"model": TTS_MODEL, "text": text, "stream": True, "output_format": "hex", "language_boost": "Chinese",
            "voice_setting": voice_setting,
            "audio_setting": {"format": "pcm", "sample_rate": PCM_RATE, "channel": 1}}
    headers = {"Authorization": f"Bearer {os.environ['MINIMAX_API_KEY']}", "Content-Type": "application/json"}
    host = urllib.parse.urlparse(MINIMAX_URL).netloc
    with _conn_lock:  # 整个回答读完才放锁（同一条长连接一次只能跑一个请求）
        for attempt in (0, 1):
            try:
                c = _connect(host, fresh=attempt == 1)
                c.request("POST", urllib.parse.urlparse(MINIMAX_URL).path, body=json.dumps(body).encode(), headers=headers)
                r = c.getresponse()
                break
            except (http.client.HTTPException, OSError):
                if host in _conns:
                    _conns.pop(host)[0].close()
                if attempt:
                    raise
        if r.status != 200:
            raw = r.read()
            raise RuntimeError(f"MiniMax HTTP {r.status}: {raw[:120]!r}")
        used = 0
        try:
            while True:
                line = r.readline()
                if not line:
                    break
                line = line.strip()
                if not line.startswith(b"data:"):
                    continue
                d = json.loads(line[5:])
                base = d.get("base_resp") or {}
                if base.get("status_code") not in (None, 0):
                    raise RuntimeError(f"MiniMax {base.get('status_code')}: {base.get('status_msg')}")
                data = d.get("data") or {}
                if data.get("status") == 1 and data.get("audio"):   # status 2 是最后一条，里面是整句音频的重复，不要
                    yield bytes.fromhex(data["audio"])
                used = int((d.get("extra_info") or {}).get("usage_characters") or used)
        except GeneratorExit:   # 被 stop() 打断：这条连接上还有没读完的回答，扔掉
            if host in _conns:
                _conns.pop(host)[0].close()
            raise
        _conns[host][1] = time.time()
    tts_chars += used
    budget.add_tts("minimax", used)


def stream_engine() -> str | None:
    """这句会用哪家合成，如果那家能流式就返回它的名字（现在只有 MiniMax）。"""
    if urllib.request.urlopen is not _REAL_URLOPEN or budget.blocked("user"):  # 离线测试 / 额度用完：不走流式
        return None
    for name, key, _ in CLOUD_TTS:
        if ENGINE in ("auto", name) and os.environ.get(key) and time.time() >= _off_until.get(name, 0):
            return name if name == "minimax" else None
    return None


def to_pcm(path: str) -> bytes:
    """把一个音频文件解成和流式一样的 PCM（流式失败、换别家合成时用）。"""
    try:
        return subprocess.run(["ffmpeg", "-v", "quiet", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(PCM_RATE), "-"],
                              capture_output=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return b""


class Env:
    """边收 PCM 边算音量曲线（每 50ms 一个 0–1）：不知道整句多响，用到目前为止最响的那段当满格。"""
    STEP = PCM_RATE // 20

    def __init__(self):
        self.rest, self.top, self.samples, self.odd = np.zeros(0, dtype=np.float32), 1500.0, 0, b""

    def feed(self, pcm: bytes) -> list[float]:
        pcm = self.odd + pcm   # 一段的字节数可能是单数：多出来的半个样本留到下一段
        self.odd = pcm[len(pcm) // 2 * 2:]
        a = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
        self.samples += len(a)
        a = np.concatenate([self.rest, a])
        n = len(a) // self.STEP * self.STEP
        self.rest = a[n:]
        if not n:
            return []
        rms = np.sqrt((a[:n].reshape(-1, self.STEP) ** 2).mean(1))
        self.top = max(self.top, float(rms.max()) * .85)
        return [round(min(1.0, float(v) / self.top), 2) for v in rms]

    @property
    def seconds(self) -> float:
        return self.samples / PCM_RATE


def _synth_edge(text: str, path: str) -> None:
    import edge_tts

    asyncio.run(asyncio.wait_for(edge_tts.Communicate(text, VOICE).save(path), 20))


CLOUD_TTS = (("doubao", "VOLC_TTS_API_KEY", "豆包"), ("minimax", "MINIMAX_API_KEY", "MiniMax"))  # 按这个顺序试


ENGINE_FILE = RUNTIME / "tts_engine"  # 形象窗口上切换的朗读引擎，重启后还用它（没有这个文件就照 .env 的 MONIKA_TTS）
ENGINE_LABELS = {"auto": "自动", "doubao": "豆包", "minimax": "MiniMax", "edge": "edge（免费）"}


def _load_engine() -> str:
    try:
        name = ENGINE_FILE.read_text().strip()
    except OSError:
        return TTS_ENGINE
    return name if name in ENGINE_LABELS else TTS_ENGINE


ENGINE = _load_engine()


def engines() -> list[str]:
    """能选的朗读引擎：自动、有 key 的云端引擎、edge。"""
    return ["auto"] + [name for name, key, _ in CLOUD_TTS if os.environ.get(key)] + ["edge"]


def set_engine(name: str) -> str:
    """换朗读引擎（下一句就生效）并记下来。返回换成的名字；不认识的名字不换。"""
    global ENGINE
    if name not in engines():
        return ENGINE
    ENGINE = name
    _off_until.pop(name, None)  # 手动选的：之前出错停用的也马上再试
    try:
        RUNTIME.mkdir(parents=True, exist_ok=True)
        ENGINE_FILE.write_text(name)
    except OSError:
        pass
    return ENGINE


def synth(text: str) -> str | None:
    """文字 → 临时 mp3 路径；失败返回 None（调用方负责删文件）。
    有哪家的 key 就用哪家（先豆包，再 MiniMax），出错换下一家并把出错的停用 5 分钟，最后退回 edge-tts。"""
    path = tempfile.mktemp(suffix=".mp3")
    over = bool(budget.blocked("user"))  # 今天的额度用完了：云端朗读也要钱，改用免费的 edge-tts
    for name, key, label in CLOUD_TTS:
        if over:
            break
        if ENGINE not in ("auto", name) or not os.environ.get(key) or time.time() < _off_until.get(name, 0):
            continue
        try:
            (_synth_doubao if name == "doubao" else _synth_minimax)(text, path)
            return path
        except Exception as e:
            _off_until[name] = time.time() + 300
            print(f"({label} 朗读失败，5 分钟内先不用它: {str(e)[:120]})")
    try:
        _synth_edge(text, path)
        return path
    except Exception as e:  # 没网时退化成只打印
        print(f"(朗读失败: {e})")
        if os.path.exists(path):
            os.remove(path)
        return None


def speak(text: str) -> None:
    """整段朗读，播完才返回（用于确认提问、"在。"这类短句）。"""
    text = text.strip()
    if not text:
        return
    print(f"🔊 {text}")
    path = synth(text)
    if not path:
        return
    try:
        subprocess.run(mpv_cmd(path), check=False, timeout=play_timeout(text))
    except subprocess.TimeoutExpired:
        print("(朗读超时：声音没放出来，检查扬声器/PipeWire)")
    finally:
        os.remove(path)


SENT_END = re.compile(r"[。！？!?；;…\n]+[”’）)\"']*")
SOFT_END = re.compile(r"[，,、：:]")


class Splitter:
    """流式文字切成句子：遇到句末标点就切；一句太长就在逗号处先切，早点开口。"""

    def __init__(self, soft_limit: int = 40, first_limit: int = 5):
        # 第一句等不起：超过 first_limit 个字就在逗号处切出去先合成，早一两秒开口（原来是 10，“嗯，我在听，”这种要等到下一个逗号）
        self.buf, self.soft_limit, self.first_limit, self.first = "", soft_limit, first_limit, True

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out = []
        while True:
            m = SENT_END.search(self.buf)
            if m:
                cut = m.end()
            elif (len(self.buf) > (min(self.first_limit, self.soft_limit) if self.first else self.soft_limit)
                  and (soft := list(SOFT_END.finditer(self.buf)))):
                cut = soft[-1].end()
            else:
                break
            piece, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if piece.strip("。！？!?；;…，,、：: \n"):
                out.append(piece)
                self.first = False
        return out

    def flush(self) -> list[str]:
        piece, self.buf = self.buf.strip(), ""
        return [piece] if piece else []


class Speaker:
    """按句排队朗读：合成线程提前合成下一句，播放线程按顺序放。stop() 立刻停下并清空队列。"""

    def __init__(self, on_start=None, on_end=None, on_more=None):
        self.on_start = on_start  # 每句开始播放时回调(text)
        self.on_more = on_more    # 流式的句子：后面的音量曲线陆续到了，回调(新的那段曲线, 到目前为止的总时长, 是否收完)
        self.on_end = on_end      # 每句放完（或被停掉）之后回调()，这时 busy 已经算上了这句放完
        self.last: tuple[float, list[float]] = (0.0, [])  # 正要播的这句的 (时长, 音量曲线)，on_start 里可以读
        self.gen = 0              # 代号：stop() 时加一，旧代号的句子全部丢弃
        self.pending = 0          # 当前代号里还没播完的句子数（stop 时清零，旧句子不再计数）
        self.sounding = False     # 这会儿扬声器/耳机里正在出她的声音
        self.sound_end = 0.0      # 上一句放完的时刻
        self.cond = threading.Condition()
        self.proc: subprocess.Popen | None = None
        self.synth_q: queue.Queue = queue.Queue()
        self.play_q: queue.Queue = queue.Queue()
        threading.Thread(target=self._synth_loop, daemon=True, name="tts").start()
        threading.Thread(target=self._play_loop, daemon=True, name="player").start()

    def say(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        with self.cond:
            self.pending += 1
            self.synth_q.put((self.gen, text))

    def stop(self) -> None:
        with self.cond:
            self.gen += 1
            self.pending = 0
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
            self.cond.notify_all()

    def sounded_since(self, t: float) -> bool:
        """t 之后她出过声（或者正在出声）：这段时间录到的可能是她自己的声音。"""
        return self.sounding or self.sound_end > t

    @property
    def busy(self) -> bool:
        with self.cond:
            return self.pending > 0

    def wait(self, timeout: float | None = None) -> bool:
        """等到队列里的句子都放完（或被丢弃）。"""
        with self.cond:
            return self.cond.wait_for(lambda: self.pending == 0, timeout)

    def _done(self, gen: int) -> None:
        with self.cond:
            if gen == self.gen:
                self.pending -= 1
                self.cond.notify_all()

    def _synth_loop(self) -> None:
        while True:
            gen, text = self.synth_q.get()
            t0 = time.time()
            if gen == self.gen and stream_engine():
                self._synth_stream(gen, text, t0)
                continue
            path = synth(text) if gen == self.gen else None
            if path:
                print(f"[耗时] 合成 {time.time() - t0:.1f} 秒（{len(text)} 字）")
            if path and gen == self.gen:
                self.play_q.put((gen, path, text))
            else:
                if path:
                    os.remove(path)
                self._done(gen)

    def _synth_stream(self, gen: int, text: str, t0: float) -> None:
        """流式合成：先把一个空队列交给播放线程，收到一段 PCM 就往里放一段，None 表示收完。
        一段都没收到就出错的话，换别家整句合成，解成 PCM 放进去（播放那边不用管是哪家）。"""
        chunks: queue.Queue = queue.Queue()
        self.play_q.put((gen, chunks, text))
        got = False
        try:
            for pcm in _stream_minimax(text):
                if not got:
                    print(f"[耗时] 合成首段 {time.time() - t0:.1f} 秒（{len(text)} 字，流式）")
                got = True
                if gen != self.gen:
                    break
                chunks.put(pcm)
        except Exception as e:
            if not got:
                _off_until["minimax"] = time.time() + 300
                print(f"(MiniMax 流式朗读失败，5 分钟内先不用它: {str(e)[:120]})")
                path = synth(text) if gen == self.gen else None
                if path:
                    chunks.put(to_pcm(path))
                    os.remove(path)
            else:
                print(f"(MiniMax 流式朗读中途断了: {str(e)[:120]})")
        finally:
            chunks.put(None)

    def _play_stream(self, gen: int, chunks: queue.Queue, text: str) -> None:
        first = chunks.get(timeout=30)
        if first is None or gen != self.gen:
            while first is not None:   # 已经被 stop 了：把剩下的收掉
                first = chunks.get(timeout=30)
            return
        env = Env()
        with self.cond:
            if gen != self.gen:
                return
            self.proc = subprocess.Popen(mpv_pcm_cmd(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            proc = self.proc
            self.sounding = True
            # 还不知道整句多长：先按字数估（MiniMax 约 0.18 秒一个字），后面收到多少再通过 on_more 更正
            self.last = (max(len(text) * .18, 0.5), env.feed(first))
        if self.on_start:
            self.on_start(text)
        t_end = time.time() + play_timeout(text)
        pcm = first
        try:
            while pcm is not None:
                proc.stdin.write(pcm)
                proc.stdin.flush()
                pcm = chunks.get(timeout=30)
                if gen != self.gen:
                    break
                more = env.feed(pcm) if pcm else []
                if self.on_more and (more or pcm is None):
                    self.on_more(more, round(env.seconds, 2), pcm is None)
            proc.stdin.close()
            proc.wait(timeout=max(1.0, t_end - time.time()))
        except (BrokenPipeError, OSError, ValueError):   # stop() 把 mpv 杀了
            pass
        except (subprocess.TimeoutExpired, queue.Empty):
            proc.kill()
            print("(朗读超时：声音没放出来，检查扬声器/PipeWire)")
        while pcm is not None:   # 中途停了：合成那边还在往里放，收干净
            try:
                pcm = chunks.get(timeout=30)
            except queue.Empty:
                break

    def _play_loop(self) -> None:
        while True:
            gen, path, text = self.play_q.get()
            if isinstance(path, queue.Queue):   # 流式的句子
                try:
                    self._play_stream(gen, path, text)
                except Exception as e:
                    print(f"(流式朗读出错: {e})")
                finally:
                    if self.sounding:
                        self.sounding, self.sound_end = False, time.time()
                    self._done(gen)
                    if self.on_end and gen == self.gen:
                        try:
                            self.on_end()
                        except Exception as e:
                            print(f"(朗读结束回调出错: {e})")
                continue
            try:
                with self.cond:
                    if gen != self.gen:
                        continue
                    self.last = envelope(path)
                    self.proc = subprocess.Popen(mpv_cmd(path), stdin=subprocess.DEVNULL)
                    proc = self.proc
                    self.sounding = True
                if self.on_start:
                    self.on_start(text)
                try:
                    proc.wait(timeout=play_timeout(text))
                except subprocess.TimeoutExpired:
                    proc.kill()
                    print("(朗读超时：声音没放出来，检查扬声器/PipeWire)")
            finally:
                if self.sounding:
                    self.sounding, self.sound_end = False, time.time()
                os.remove(path)
                self._done(gen)
                if self.on_end and gen == self.gen:
                    try:
                        self.on_end()
                    except Exception as e:  # 回调出错不能让播放线程退出
                        print(f"(朗读结束回调出错: {e})")


# ---------------------------------------------------------------- 回声消除
class EchoCancel:
    """用 `pipewire -c echo-cancel.conf` 起一个独立的回声消除进程（不改系统配置）。"""

    def __init__(self):
        self.proc: subprocess.Popen | None = None

    @staticmethod
    def node_exists(name: str) -> bool:
        try:
            out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=5).stdout
            return any(((o.get("info") or {}).get("props") or {}).get("node.name") == name for o in json.loads(out or "[]"))
        except Exception:
            return False

    def start(self) -> bool:
        global _device
        if not ECHO_CANCEL:
            print("回声消除没开（MONIKA_ECHO_CANCEL=1 打开）：直接听原始麦克风，她说话时不能用语音插话打断。")
            return False
        conf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "echo-cancel.conf")
        if not self.node_exists(EC_SOURCE):
            try:
                self.proc = subprocess.Popen(["pipewire", "-c", conf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as e:
                print(f"⚠️ 回声消除起不来（{e}），说话时插话打断不可用。")
                return False
            for _ in range(30):
                if self.node_exists(EC_SOURCE) and self.node_exists(EC_SINK):
                    break
                time.sleep(0.1)
            else:
                print("⚠️ 回声消除节点没出现，说话时插话打断不可用。")
                self.stop()
                return False
        _device = EC_SINK
        print("回声消除已开（monika-ec-source / monika-ec-sink）。")
        return True

    def stop(self) -> None:
        global _device
        _device = None
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None


# ---------------------------------------------------------------- 麦克风
SPEC_PAUSE = 0.4  # 停顿这么久就先把已经说的拿去识别（比"说完"的 END_SILENCE 短；对方接着说的话这次识别作废）
ZCR_MAX = 0.15  # 一帧里过零的比例低于这个才像人声（元音 0.03–0.12；键盘声、咳嗽、摩擦声是宽带噪声，0.2 以上）


def voiced(f: np.ndarray) -> bool:
    """这一帧像不像人在说话（有音高的声音），而不是敲键盘、咳嗽、东西碰撞。"""
    return float(np.count_nonzero((f[1:] >= 0) != (f[:-1] >= 0))) / len(f) < ZCR_MAX


def pick_mic() -> str | None:
    """录音用哪个麦克风：MONIKA_MIC 指定了就用它，否则 None = 系统默认（接了耳机就是耳机的麦克风）。"""
    return MIC_SOURCE or None


def set_mic_volume(source: str | None = None) -> None:
    """把要用的麦克风设到实测好用的音量：电脑自带的 MIC_VOLUME，蓝牙耳机的 BT_MIC_VOLUME（见 config.py；0 = 不管）。
    别的麦克风（USB 等）不动。设不了就算了。"""
    try:
        name = source or subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True, timeout=5).stdout.strip()
        vol = MIC_VOLUME if name.startswith("alsa_input.pci") else BT_MIC_VOLUME if name.startswith("bluez_input") else 0
        try:  # mic_level.py 给这个麦克风量过的音量优先（比如 USB 耳机：实测 35% 以上全顶满，10% 才合适）
            saved = json.loads((RUNTIME / "mic_volume.json").read_text(encoding="utf-8")).get(name)
            if saved:
                vol = float(saved) / 100
        except (OSError, ValueError, AttributeError):
            pass
        if vol > 0:
            subprocess.run(["pactl", "set-source-volume", name, f"{round(vol * 100)}%"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


class Mic:
    def __init__(self, target: str | None = None):
        self.cut = False  # 最近一次 listen 是不是录满 max_len 被截断的（一直在响，没有停顿）
        self.on_voice = None  # 有人开口的那一刻回调()：趁对方还在说，先把各家的连接建好
        self.on_pause = None  # 说话中停了 SPEC_PAUSE 秒时回调(到这时为止的音频)：先拿去识别，等确定说完时结果多半已经好了
        self.proc = None
        self.target = target  # 录音设备（回声消除就是 EC_SOURCE），None = 系统默认
        self.noise = 200.0
        self.start()

    def start(self):
        """（重新）开始录音，顺便丢掉之前积压的音频（比如朗读时录进来的自己的声音）。"""
        self.stop()
        target = ["--target", self.target] if self.target else []
        self.proc = subprocess.Popen(
            ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", *target, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def stop(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()
            self.proc = None

    def frame(self) -> np.ndarray:
        buf = self.proc.stdout.read(FRAME * 2)
        if len(buf) < FRAME * 2:
            raise RuntimeError("麦克风流中断（pw-record 退出）")
        return np.frombuffer(buf, dtype=np.int16)

    def calibrate(self, frames: int = 40) -> None:
        for _ in range(frames):
            f = self.frame()
            self.noise = 0.9 * self.noise + 0.1 * float(np.sqrt(np.mean(f.astype(np.float32) ** 2)))

    def listen(self, wait: float | None = None, max_len: float = 15.0, on_speech=None, speech_frames: int = 8):
        """等一句话说完并返回 float32 音频；wait 秒内没人说话返回 None。
        on_speech：确定有人在说话时立刻回调一次，用来插话打断——不用等这句说完。
        "确定"= 最近 15 帧（0.45 秒）里有 speech_frames 帧又响又像人声。只看音量的话敲键盘、咳嗽、放下杯子都会打断她。
        录满 max_len 还没停顿的，self.cut 置 True，并把底噪抬到这段声音的一半（背景音乐不再每次都触发）。"""
        speech, pre, silent = [], [], 0
        started = False
        self.cut = False
        recent, rms_sum, fired = [], 0.0, on_speech is None
        pause_frames = max(1, round(SPEC_PAUSE / (FRAME / RATE)))
        t0 = time.time()
        while True:
            f = self.frame()
            rms = float(np.sqrt(np.mean(f.astype(np.float32) ** 2)))
            loud = rms > max(self.noise * 3.0, 350.0)
            if not started:
                self.noise = 0.98 * self.noise + 0.02 * rms  # 只在安静时更新底噪
                pre = (pre + [f])[-8:]
                if loud:
                    started, speech, silent = True, list(pre), 0
                    if getattr(self, "on_voice", None):
                        self.on_voice()
                elif wait is not None and time.time() - t0 > wait:
                    return None
            else:
                speech.append(f)
                silent = 0 if loud else silent + 1
                rms_sum += rms
                if silent == pause_frames and getattr(self, "on_pause", None) and len(speech) * FRAME / RATE >= 0.4:
                    self.on_pause(np.concatenate(speech).astype(np.float32) / 32768.0)
                if not fired:
                    recent = (recent + [loud and voiced(f)])[-15:]
                    if sum(recent) >= speech_frames:
                        fired = True
                        on_speech()
                if silent > END_SILENCE / (FRAME / RATE):  # 停了这么久算说完
                    break
                if len(speech) * FRAME / RATE > max_len:
                    self.cut = True
                    self.noise = max(self.noise, rms_sum / len(speech) / 2)
                    break
        if len(speech) * FRAME / RATE < 0.4:
            if fired and on_speech is not None:  # 已经打断了，就把这段短音频交出去
                return np.concatenate(speech).astype(np.float32) / 32768.0
            return self.listen(wait=None if wait is None else max(0.1, wait - (time.time() - t0)), max_len=max_len,
                               on_speech=on_speech, speech_frames=speech_frames)
        return np.concatenate(speech).astype(np.float32) / 32768.0


# ---------------------------------------------------------------- 转文字
_local = "unset"  # 本地唤醒模型：未加载 / None（不可用）/ 模型对象


def local_model():
    """只用已缓存的本地模型（不联网下载）。没有就返回 None。"""
    global _local
    if _local == "unset":
        try:
            from faster_whisper import WhisperModel
        except Exception:
            WhisperModel = None
        _local = None
        for name in dict.fromkeys(n for n in (WHISPER_MODEL, "base", "tiny", "small") if n):  # 去重，保持顺序
            if WhisperModel is None:
                break
            try:
                _local = WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)
                print(f"本地唤醒模型：{name}（唤醒前的声音不会上传）")
                break
            except Exception:
                continue
        if _local is None:
            print("⚠️ 本地唤醒模型没下载好（base / tiny / small 都没有）：待机时听到的声音要上传 Groq 才知道是不是在叫她。"
                  "一直响着没停顿的（音乐、视频）不传，5 分钟内没叫到她的最多传 MONIKA_WAKE_UPLOADS 段。")
    return _local


def clean(text: str) -> str:
    # 听不清时 Whisper 会把提示语原样吐出来（实测"以下是普通话语音指令。"被当成对方说的话）
    text = re.sub(r"以下是普通话(的)?语音指令[。.!！]?", "", text).strip()
    if any(h in text.lower() for h in HALLUCINATIONS):
        return ""
    # 没有一个汉字、却有 ð þ é 这类字母：被听成了别的语言（实测冰岛语 "Og hann er það"），不是对方说的
    if not re.search(r"[\u4e00-\u9fff]", text) and re.search(r"[^\x00-\x7f]", re.sub(r"[，。！？、；：…“”‘’（）\s]", "", text)):
        return ""
    return text


def transcribe_local(audio: np.ndarray) -> str:
    segs, _ = local_model().transcribe(
        audio, language="zh", beam_size=1, vad_filter=True,
        hotwords="莫妮卡 Monika", condition_on_previous_text=False,  # 热词比提示语认得准（实测 7/8 对 6/8），也不会把提示语吐出来
    )
    return clean("".join(s.text for s in segs if s.no_speech_prob < 0.6))


def transcribe_cloud(audio: np.ndarray) -> str:
    key = os.environ.get("GROQ_API_KEY")
    if not key:  # 不能 sys.exit：在语音线程里只会让线程悄悄退出
        print("(没有 GROQ_API_KEY，听不懂说了什么。打开 monika/assistant/.env，把 key 填在 GROQ_API_KEY= 后面。)")
        return ""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    boundary = "----va" + os.urandom(8).hex()
    fields = {"model": GROQ_MODEL, "language": "zh", "prompt": PROMPT, "response_format": "verbose_json"}
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items()
    )
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
             f'Content-Type: audio/wav\r\n\r\n').encode() + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        GROQ_URL, data=body,
        headers={"Authorization": f"Bearer {key}", "User-Agent": "monika-assistant/0.1",
                 "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        status, data = _keep_post(req)
        if status != 200:
            raise RuntimeError(f"HTTP {status}: {data[:120].decode('utf-8', 'replace')}")
        out = json.loads(data)
        segs = out.get("segments") or []
        # 每一段模型自己都没把握：是杂音，别把它编出来的字当成对方说的。
        # 实测 Groq：白噪声被写成"好。"时 avg_logprob 是 -1.05 / -1.40，真说的"好。"是 -0.18，整句话 -0.04；no_speech_prob 两边都是 0，没用
        if segs and all(float(g.get("avg_logprob") or 0) < -0.8 or float(g.get("no_speech_prob") or 0) > 0.6 for g in segs):
            return ""
        return clean(out.get("text", ""))
    except Exception as e:
        print(f"(Groq 识别失败: {str(e)[:100]})")
        return ""


def transcribe(audio: np.ndarray, wake: bool = False) -> str:
    """wake=True：待机检测唤醒词，有本地模型就用本地（不上传）；否则走 Groq。"""
    if wake and local_model() is not None:
        return transcribe_local(audio)
    return transcribe_cloud(audio)


if __name__ == "__main__":
    speak(" ".join(sys.argv[1:]) or "你好呀，我是 Monika。")
