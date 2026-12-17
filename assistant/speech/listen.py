"""听：麦克风（pw-record + 能量 VAD）、唤醒词、语音确认、转文字（Groq / 本地 Whisper）。
从 voice.py 拆出来，voice.py 只管朗读。

测试要换掉这里的东西（Mic、transcribe、pick_mic……）时改 listen 上的，改 voice 上的不起作用。
"""
import io
import json
import os
import re
import subprocess
import time
import urllib.request
import wave

import numpy as np

from config import BT_MIC_VOLUME, END_MAX, END_SILENCE, FRAME, GROQ_MODEL, MIC_SOURCE, MIC_VOLUME, RATE, RUNTIME, WHISPER_MODEL
from speech import voice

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
        end_frames, max_frames = END_SILENCE / (FRAME / RATE), END_MAX / (FRAME / RATE)
        verdict = getattr(self, "end_verdict", None)  # 这次停顿判出来的"说完了没有"（speech/turn.py）：True / False / None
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
                said = verdict() if verdict and silent >= pause_frames else None
                if said is True or silent > (max_frames if said is False else end_frames):  # 判出说完了；或者停了这么久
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
        voice.GROQ_URL, data=body,
        headers={"Authorization": f"Bearer {key}", "User-Agent": "monika-assistant/0.1",
                 "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        status, data = voice.keep_post(req)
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
