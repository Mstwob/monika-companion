"""Monika 后台服务：大脑 + （可选）语音，通过 WebSocket 把事件推给客户端。

用法：
  python server.py            # 只开服务，用 cli.py 打字聊天
  python server.py --voice    # 同时开麦克风（唤醒词 Monika / 莫妮卡）；有回声消除时可以插话打断

连接：ws://127.0.0.1:8765/ws，请求头 X-Monika-Token 填 .runtime/token 里的内容。
带 Origin 头的连接（浏览器网页发起的）一律拒绝，防止网页借本机端口指挥 Monika。

服务器 → 客户端（JSON，每条一个 type）：
  hello    {voice, barge_in, busy, recent, tts, model, feeling}  连上时发一次（barge_in：能不能插话打断；tts、model 见下面）
  speak_typed {on}                      打字的那轮念不念出来；换了就发（hello 里也带）
  model    {key, options, labels}        当前用的模型（default / haiku / sonnet / opus / fable）；换了就发
  tts      {engine, options, labels}     当前朗读引擎（auto / doubao / minimax / edge）和能选的；换了就发
  state    {state}                       idle / listening / thinking / working / speaking
  user     {text, origin}                这轮用户说了什么（origin: voice / client / task / proactive；task 是定时任务触发的，
                                         proactive 是她自己想开口：这轮不发 delta，只在她真的开口时发一条带 origin 的 reply；
                                         self 是对方不在时她自己去做一件想做的事：不出声、不发 delta / reply，只有 tool 这类事件）
  delta    {text}                        回答的流式片段（边生成边发）
  message_end {}                         一次生成结束（后面可能接工具调用和下一段）
  朗读的轮次里 delta 按整句推，开始念哪句才推哪句；reply 等念完才发
  reply    {text}                        这轮最终回答（完整文字）
  ack      {text, seconds, env}          对方说完她还没开口时先应的一声（"嗯……"，speech/ack.py）：只对嘴型，不出字
  tool     {name, detail}                调用了工具（命令内容 / 输入的文字 / 搜索词）
  memory   {action, name, description?}  读 / 写 / 忘记记忆
  confirm  {id, description}             风险操作等确认，客户端回 confirm
  confirm_done {id, ok, by}              确认结束（by: client / voice / timeout / no-client / away / unheard / interrupt）
  interrupted {said}                     这轮被打断了（said：打断前已经生成的话）
  stopped  {by}                          收到打断（by: client / voice）
  error    {text}
  usage    {input, output, today, today_task, today_tts, limit}  累计 token；今天花了多少美元（总的 / 定时任务 / 云端朗读）和上限
  budget   {text}                        超预算了，这轮没调 Claude（或定时任务被跳过）
  avatar   {form, text, seconds}         她用 avatar 工具变个样子（形象窗口用）
  feeling  {tone, level, text, valence}  她的心情（她自己写的〔心情 …〕标记时马上发；慢慢淡下去时每分钟看一次，变了才发；
                                         level 0–1，0 = 没什么特别的心情；valence 好坏 +1/0/-1）。形象窗口按它调颜色、亮度、抖动、小动作多少
  presence {active, idle, back_after, app, hour}  对方在不在电脑前（形象窗口用；变了才发，最多一分钟一次）：
                                         idle 多少秒没动静，back_after 刚回来时离开了多少秒（否则 0），app 当前窗口 class（不含标题）
客户端 → 服务器：
  say      {text}                        说一句话（排队，一次处理一轮）
  confirm  {id, ok}                      回答风险确认
  stop     {}                            打断：停止生成和朗读，取消等待中的确认，清空排队
  speak_typed {on}                      打字的那轮念不念出来（关着就是纯文字聊天，确认也只弹按钮；记在 .runtime/speak_typed）
  model    {key}                         换模型（default = 照 .env 分工；别的 = 这一个包办整轮；记在 .runtime/model）
  tts      {engine}                      换朗读引擎（下一句生效，记在 .runtime/tts_engine，重启后还用它）


手机（Telegram，见 tg.py）：.env 里有 TELEGRAM_BOT_TOKEN 就开。手机发来的那轮 origin=phone：不朗读；确认发到 Telegram 上点
（不念出来问）；她截的图发到 Telegram；对方不在电脑前时，定时提醒的回答也发过去。
"""
import argparse
import os
import asyncio
import hmac
import json
import queue
import secrets
import subprocess
import threading
import time
import uuid
from concurrent.futures import Future

from aiohttp import WSCloseCode, WSMsgType, web

from core import budget
from mind import consolidate
from perception import presence
from perception import screen
from mind import proactive
from perception import senses
from mind import state
from skills import tasks
from mind import memory
from speech import listen, voice
from speech.session import VoiceSession
from core import brain
from core import executor
from core.brain import Brain
from core.executor import audit
from config import CONFIRM_TIMEOUT, HOST, PORT, RUNTIME, SPEAK_TYPED, TOKEN_FILE


def notify(text: str) -> None:
    """桌面通知（定时任务的回答）。发不出去就算了。"""
    try:
        subprocess.Popen(["notify-send", "-a", "Monika", "Monika", text[:300]],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def load_token(path=None) -> str:
    """读 token，没有就生成一个（权限 600，只有自己能读）。"""
    path = path or TOKEN_FILE
    path.parent.mkdir(mode=0o700, exist_ok=True)
    if path.exists():
        tok = path.read_text().strip()
        if tok:
            return tok
    tok = secrets.token_urlsafe(32)
    path.touch(mode=0o600)
    path.write_text(tok + "\n")
    path.chmod(0o600)
    return tok



class Said(str):
    """排进队列的一句话，可以带图片（.images）、标明是手机语音（.voice）、是陪看时瞄的一眼（.together）、
    是手机上设的定时任务（.phone：到点只回手机，电脑上不出声）。"""
    images: list | None = None
    voice: bool = False
    together: bool = False
    phone: bool = False
    merge: bool = False  # 前半句已经交给她又被打断了：这句是合起来的整句，先把那半轮收回（brain.withdraw_last）


# 手机那轮不往电脑窗口推的事件：只有确认（确认发到手机上点，不在电脑上弹）。
# 在想、在做事、说的话、动作这些照常显示在电脑上（只是电脑这边不出声，界面该动还是动）；
# 朗读本来就只对 voice/task/client 那几轮，手机那轮不念。
PHONE_ONLY = {"confirm", "confirm_done"}
TOGETHER_VOICE = os.environ.get("MONIKA_TOGETHER_VOICE", "0") == "1"  # 陪看时说的话念不念出来（默认只写字）


class Monika(VoiceSession):
    """服务本体：排队跑对话的工作线程、调度线程、事件推送、风险确认、WebSocket。语音线程在 VoiceSession（speech/session.py）。"""

    def __init__(self, use_voice: bool = False, brain: Brain | None = None, speaker=None):
        self.use_voice = use_voice
        voice.MOOD_HINT = state.voice_hint  # 朗读的语气跟着她现在的心情（这句话本身没带出语气时）
        self.barge_in = False               # 有回声消除才开插话打断
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[web.WebSocketResponse] = set()
        self.remote = None                  # Telegram（tg.Telegram）；没配就是 None
        self.hotkey = threading.Event()     # 按了快捷键（只用快捷键时，待机的语音线程等它）
        screen.ON_SHOT = self._on_shot
        self.turns: "queue.Queue[tuple[str, str, Future]]" = queue.Queue()
        self.stopped = threading.Event()   # 服务关了：调度线程跟着停（不然测试里每起一次服务就留下一个一直在跑的调度）
        self.pending: dict[str, dict] = {}  # 确认 id -> {event, ok, by}
        self.origin = ""                    # 当前这轮来自 voice 还是 client
        self.task_turn = False              # 这轮是定时任务（字攒着，等她决定开口再发）
        self.busy = False
        self.mic: listen.Mic | None = None
        self.ui_state = ""                  # 最近发出去的 state（形象窗口上显示的）
        self.speak_typed = self._load_speak_typed()  # 打字的那轮要不要念出来（关着就是纯文字聊天）
        self.work_state = ""                # 这轮她手上在做的（thinking / working）；念完一句后状态回到它，这轮说完了就清空
        self.mic_lock = threading.Lock()    # 语音线程（插话检测）和确认提问都要用麦克风
        self.echo: voice.EchoCancel | None = None
        self.follow_until = 0.0             # 这个时间之前不用喊唤醒词（语音线程读，工作线程在她说完话后也会往后推）
        self.wake_times: list[float] = []   # 待机时上传去认唤醒词、结果没叫到她的时间点
        self.wake_paused = False
        self.speaker = speaker or (voice.Speaker(on_start=self._on_speak_start, on_end=self._on_speak_end,
                                                    on_more=lambda env, secs, done: self.emit("speak_more", env=env, seconds=secs, done=done)) if use_voice else None)
        self.splitter = voice.Splitter()
        # 朗读时文字跟着声音走：句子先记在这里，开始放哪句才推哪句的文字
        self.captions: list[list] = []      # [句子, 这段话到此结束]
        self.caption_open = False           # 推过文字、还没补 message_end
        self.caption_lock = threading.RLock()
        self.on_first_sound = None          # 主动开口：声音出来时才发那条 reply
        self.t_heard = 0.0                  # 语音轮：对方那句话录完的时刻（日志里记"听完到出声"用了多久）
        self.t_ask = 0.0                    # 这轮交给 Claude 的时刻；marks 记这轮已经打过哪几个分项计时
        self.marks: set[str] = set()
        self.brain = brain or Brain()
        if brain is None:
            self.brain.resume = True  # 重启后接着刚才的对话聊
        self.brain.emit, self.brain.confirm = self._brain_event, self.confirm

    # ------------------------------------------------------------ 事件
    SPEAK_TYPED_FILE = RUNTIME / "speak_typed"

    @classmethod
    def _load_speak_typed(cls) -> bool:
        try:
            return cls.SPEAK_TYPED_FILE.read_text().strip() == "1"
        except OSError:
            return SPEAK_TYPED

    def set_speak_typed(self, on: bool) -> None:
        self.speak_typed = bool(on)
        try:
            RUNTIME.mkdir(parents=True, exist_ok=True)
            self.SPEAK_TYPED_FILE.write_text("1" if on else "0")
        except OSError:
            pass
        self.emit("speak_typed", on=self.speak_typed)

    @staticmethod
    def model_info() -> dict:
        return {"key": brain.MODEL_KEY, "options": list(brain.MODEL_CHOICES), "labels": brain.MODEL_LABELS}

    @staticmethod
    def tts_info() -> dict:
        return {"engine": voice.ENGINE, "options": voice.engines(), "labels": voice.ENGINE_LABELS}

    def emit(self, type: str, **data) -> None:
        """任何线程都可以调用。"""
        msg = {"type": type, **data}
        if type == "state":
            self.ui_state = data.get("state", "")
            if self.ui_state in ("thinking", "working"):
                self.work_state = self.ui_state
        if type not in ("usage", "delta", "message_end", "presence"):
            print("·", json.dumps(msg, ensure_ascii=False)[:200])
        # 手机发起的那轮和电脑这边分开：对话、状态、动作、确认都不推给电脑上的窗口（她在窗口里不跟着动，也不在那里弹确认）
        quiet = self.busy and self.origin == "phone" and type in PHONE_ONLY
        if self.loop and not quiet:
            self.loop.call_soon_threadsafe(self._broadcast, msg)
        if self.remote is not None:
            self.remote.on_event(msg, self.origin)

    def _on_shot(self, img: bytes, label: str) -> None:
        """她截了图：手机发起的这轮把图发到手机（对方不在电脑前，只能靠这个看她做到哪了）。"""
        if self.origin == "phone" and self.remote is not None:
            self.remote.shot(img, label)

    @staticmethod
    def at_computer() -> bool:
        snap = presence.snapshot()
        return bool(snap.get("active")) if snap else True

    def remote_confirm(self) -> bool:
        """确认要不要发到手机上：手机发来的那轮；或者定时任务/主动开口那轮、对方不在电脑前、手机绑定好了。"""
        bound = self.remote is not None and self.remote.bound
        return bound and (self.origin == "phone" or (self.origin in ("task", "proactive") and not self.at_computer()))

    def _broadcast(self, msg: dict) -> None:
        async def send(ws):
            try:
                await ws.send_json(msg)
            except (ConnectionError, RuntimeError):  # 客户端刚好断开（比如 cli --stop 发完就走）
                self.clients.discard(ws)

        for ws in list(self.clients):
            if not ws.closed:
                asyncio.ensure_future(send(ws))

    def _speaking_turn(self) -> bool:
        # 被打断后就别再往朗读队列里塞了（打断和最后一个流式片段之间有个小空档）
        origins = ("voice", "task", "client") if self.speak_typed else ("voice", "task")  # 打字的那轮念不念：形象窗口上的开关
        return self.speaker is not None and self.origin in origins and not self.brain.cancel.is_set()

    def _mark(self, name: str) -> None:
        """分项计时，一轮里每项只记第一次：从交给 Claude 算起过了多久（看慢在哪一段用）。"""
        if self.t_ask and name not in self.marks:
            self.marks.add(name)
            print(f"[耗时] {name} {time.time() - self.t_ask:.1f} 秒（从交给 Claude 算起）")

    def _brain_event(self, type: str, **data) -> None:
        """大脑的事件：转发给客户端；语音这轮还要把流式文字按句送去朗读。"""
        if type == "delta" and data.get("text", "").strip():
            self._mark("Claude 首字")
        if self.origin == "proactive" and type in ("delta", "message_end", "state", "interrupted"):
            return  # 她可能决定不打扰：等整句出来再决定发不发
        if self.task_turn and type in ("delta", "message_end", "interrupted"):
            return  # 定时任务那轮也可能没新情况、不出声：一样等整句出来
        if self.origin == "self" and type in ("delta", "message_end", "interrupted"):
            return  # 她自己在做事时的自言自语：没人听，不发
        if self._speaking_turn():
            if type == "delta":  # 不马上推：开始念这句时 _on_speak_start 再推
                for sentence in self.splitter.feed(data.get("text", "")):
                    self._say_captioned(sentence)
                return
            if type == "message_end":
                for sentence in self.splitter.flush():
                    self._say_captioned(sentence)
                with self.caption_lock:
                    if self.captions:  # 等最后一句开口时再结束
                        self.captions[-1][1] = True
                    else:
                        self._end_caption()
                return
        if type == "interrupted":
            self.splitter.flush()
        self.emit(type, **data)

    def _say_captioned(self, sentence: str) -> None:
        self._mark("首句切出")
        with self.caption_lock:
            self.captions.append([sentence.strip(), False])
        self.speaker.say(sentence)

    def _show_captions(self, count: int, sound: tuple | None = None) -> None:
        """把前 count 句的文字推出去。sound = 最后那句（正要播的）的 (时长, 音量曲线)：
        先发一条 speak 事件，形象窗口照着它对嘴型、按声音的速度出字；别的客户端只看后面的 delta。"""
        with self.caption_lock:
            for k, (text, end) in enumerate(self.captions[:count]):
                self.caption_open = True
                if sound and sound[0] and k == count - 1:
                    self.emit("speak", text=text, seconds=round(sound[0], 2), env=sound[1])
                self.emit("delta", text=text)
                if end:
                    self._end_caption()
            del self.captions[:count]

    def _end_caption(self) -> None:
        with self.caption_lock:
            if self.caption_open:
                self.caption_open = False
                self.emit("message_end")

    def _finish_captions(self) -> None:
        """念完了：合成失败、没开过口的句子补显示；被打断的不补。"""
        with self.caption_lock:
            if self.brain.cancel.is_set():
                self.captions.clear()
            self._show_captions(len(self.captions))
            self._end_caption()

    def _on_speak_end(self) -> None:
        """一句念完、后面没有排着的话：她还在想/做事的话把状态改回去。
        不改的话"在说话"会一直挂到下一个状态事件，做事那几秒窗口里的嘴一直在动。"""
        if self.work_state and self.ui_state == "speaking" and not self.speaker.busy:
            self.emit("state", state=self.work_state)

    def _on_speak_start(self, text: str) -> None:
        self.emit("state", state="speaking")
        if getattr(text, "clip", False):  # 先应的那一声（speech/ack.py）：只动嘴，不出字、不算首句出声
            sound = getattr(self.speaker, "last", None) or (0.0, [])
            self.emit("ack", text=str(text), seconds=round(sound[0], 2), env=sound[1])
            return
        first, self.on_first_sound = self.on_first_sound, None
        if first:
            first()
        with self.caption_lock:
            for i, (sentence, _) in enumerate(self.captions):
                if sentence == text:  # 前面合成失败的句子一起带出来
                    self._show_captions(i + 1, getattr(self.speaker, "last", None))
                    break
        self._mark("首句出声")
        if self.t_heard:
            print(f"[耗时] 听完到她出声 {time.time() - self.t_heard:.1f} 秒")
            self.t_heard = 0.0

    # ------------------------------------------------------------ 一轮对话（工作线程里串行跑）
    def submit(self, text: str, origin: str, images: list | None = None, voice: bool = False, together: bool = False,
               phone: bool = False, merge: bool = False) -> Future:
        """images：对方发来的图片（jpeg 字节），挂在这句话上一起交给她（队列里还是一个字符串，别处不用改）。
        voice：对方在手机上发的是语音消息，回答也念成语音发回去（reply 事件带 voice=True）。"""
        fut: Future = Future()
        if origin not in ("task", "proactive", "self") and self.busy and self.origin == "self":
            self.brain.interrupt()  # 对方回来说话了：她自己在做的事先放下（想做的事还记着，下次接着做）
        if images or voice or together or phone or merge:
            text = Said(text)
            text.images = list(images) if images else None
            text.voice, text.together, text.phone, text.merge = voice, together, phone, merge
        self.turns.put((text, origin, fut))
        return fut

    def set_model(self, key: str) -> dict:
        """形象窗口的 🧠 按钮和 Telegram 的 /model 都走这里：换了通知所有客户端。"""
        brain.set_model(key)
        info = self.model_info()
        self.emit("model", **info)
        return info

    def worker(self) -> None:
        while True:
            text, origin, fut = self.turns.get()
            to_phone = origin == "task" and getattr(text, "phone", False)  # 手机上设的任务：这一轮当手机那边的（不念、不弹通知，回答发到手机）
            self.busy, self.origin = True, "phone" if to_phone else origin
            self.task_turn = origin == "task"
            voice_reply = origin == "phone" and getattr(text, "voice", False)  # 手机上发的语音消息：回答念成语音发回去
            self.splitter = voice.Splitter()
            self.t_ask, self.marks = time.time(), set()
            try:
                if origin == "proactive":
                    reply = self.brain.ask(text, kind="proactive", images=getattr(text, "images", None))
                    watching = getattr(text, "together", False)  # 陪看那一眼：来源在排队时就标好，不看文字开头
                    if reply and not self.brain.last_error:  # 空串 = 她决定不打扰；调用出错时返回的是报错的话，不能当成她说的
                        proactive.asked(text)
                        def show(reply=reply):
                            self.emit("reply", text=reply, origin="proactive")
                            if not watching:
                                notify(reply)  # 陪看时的一句不弹系统通知（对方就在看着屏幕）
                        if self.speaker is None or (watching and not TOGETHER_VOICE):  # 陪看时默认只写字，不念出来盖住视频的声音
                            show()
                        else:
                            self.on_first_sound = show
                            self.speaker.say(reply)
                            self.speaker.wait()
                            if self.on_first_sound:  # 没放出声音：文字照样发
                                self.on_first_sound = None
                                show()
                            self.open_follow()  # 她问了一句，对方直接回答就行，不用先喊名字
                    fut.set_result(reply)
                    continue
                if origin == "self":
                    reply = self.brain.ask(text, kind="self")
                    audit("self", said=(reply or "")[:200])
                    fut.set_result(reply)
                    continue
                said = (f"（图片×{len(text.images)}）" if getattr(text, "images", None) else "") + text
                if getattr(text, "merge", False) and self.brain.withdraw_last():
                    print(f"[接着说] 前半句那轮收回了，整句重新交给她：{text}")
                if origin != "task":  # 定时任务那轮等她决定开口了才显示
                    self.emit("user", text=said, origin=origin)
                heard = origin == "voice" or getattr(text, "voice", False)  # 说出来的话（电脑上的语音、手机上的语音消息）：识别可能有错
                reply = self.brain.ask(text, kind="task" if origin == "task" else "user", images=getattr(text, "images", None),
                                       channel="phone" if self.origin == "phone" else "", voice_reply=voice_reply,
                                       **({"via": "voice"} if heard else {}))
                self.work_state = ""  # 想完、做完了：后面只剩把话念完
                failed = bool(getattr(self.brain, "last_error", ""))
                if origin == "task" and not reply and not failed:
                    fut.set_result("")  # 去看了，没有新情况：不念、不写字、不弹通知
                    continue
                if origin == "task":
                    self.emit("user", text=said, origin=origin)
                speaking = self._speaking_turn()
                if not speaking:
                    self.emit("reply", text=reply, **({"voice": True} if voice_reply and not failed else {}))
                if origin == "task" and failed:
                    # 调 Claude 出错了：提醒本身不能丢（once 任务已经从 tasks.json 里拿掉了），把原话发成通知
                    notify("提醒：" + text.split("】", 1)[-1].split("\n")[0])
                elif origin == "task" and reply and not to_phone:
                    notify(reply)  # 对方可能没看着终端
                if speaking:
                    if failed:
                        self.speaker.say("我这边刚才没连上，你等一下再说一次好不好。")  # 语音轮出错不能一声不吭
                    for sentence in (self.splitter.feed(reply) if origin == "task" else []) + self.splitter.flush():  # 定时任务那轮的字是攒着的
                        self._say_captioned(sentence)
                    self.speaker.wait()  # 打断时 stop() 会让它立刻返回
                    self._finish_captions()
                    self.emit("reply", text=reply)  # 整段的 reply 等念完再发，不然文字又抢在声音前面
                    if origin != "voice":
                        self.open_follow()  # 语音那轮由语音线程自己开（它还要先处理插话）
                fut.set_result(reply)
            except Exception as e:  # 一轮出错不能把整个服务带崩
                self.emit("error", text=f"{type(e).__name__}: {e}"[:300])
                fut.set_result("")
            finally:
                with self.caption_lock:
                    self.captions.clear()
                    self._end_caption()
                self.on_first_sound = None
                self.busy = False
                self.emit("state", state="idle")

    # ------------------------------------------------------------ 定时任务（调度线程）
    def check_tasks(self, now=None) -> int:
        """到点的任务放进对话队列（排在正在进行的那轮后面）。返回放了几个。"""
        n = 0
        for t, late in tasks.pop_due(now):
            audit("task", id=t["id"], what=t["what"], late=late)
            if reason := budget.blocked("task"):
                self.emit("budget", text=f"定时任务 #{t['id']}（{t['what'][:40]}）跳过：{reason}")
                notify(f"定时任务跳过：{t['what'][:60]}（今天额度用完了）")
                tasks.done(t["id"])  # 已经用通知告诉对方了
                continue
            # 这轮结束（说出口了，或者出错时把原话发成了通知）才把一次性任务从文件里删掉
            self.submit(tasks.prompt(t, late), "task", phone=t.get("from") == "phone").add_done_callback(lambda _f, i=t["id"]: tasks.done(i))
            n += 1
        return n

    def reach_out(self, now=None) -> bool:
        """她自己想不想开口（规则在 proactive.py）。顺便采样一次"对方在不在电脑前"。返回有没有排进队列。"""
        presence.sample()
        self._presence_tick()
        if presence.snapshot().get("active") and (self.clients or self.use_voice):
            self.brain.warm()  # 对方在电脑前：到 Claude 的连接别让它凉掉，不然下一句话要多等一秒建连接
        if self.busy or not self.turns.empty() or budget.blocked("task"):
            return False
        import datetime
        now = now or datetime.datetime.now()
        if gone := state.prune_wants(now):  # 过时的、提了几次都没说成的想做的事：放下
            audit("wants_pruned", wants=[g[:60] for g in gone])
        st, snap = state.load(), presence.snapshot()
        if t := proactive.together_reason(now, st, snap):  # 陪对方一起看：隔几分钟瞄一眼当前窗口
            state.mark_together(now)
            img, _label = screen.capture_window(snap.get("app", "")) if snap.get("app") else (None, "")
            media = senses.snapshot().get("media", "")
            audit("together", n=t.get("n", 0) + 1, shot=bool(img))
            self.submit(proactive.together_prompt(t, media, shot=bool(img)), "proactive", images=[img] if img else None, together=True)
            return True
        hit = proactive.reason(now, st, snap, senses.snapshot().get("media", ""))
        if not hit:
            if want := proactive.self_reason(now, st, snap):  # 对方不在：她自己去做一件想做的事，或者自己去网上逛逛
                proactive.mark_self(now, want.get("kind", "do"))
                audit("self_start", want=want["text"][:120])
                self.submit(proactive.self_prompt(want, phone=bool(self.remote is not None and self.remote.bound)), "self")
                return True
            return False
        kind, why = hit
        proactive.mark(kind, why, now)  # 先记下再说：就算这次没说成，也别 15 秒后又来
        audit("proactive", rule=kind, why=why)
        self.submit(proactive.prompt(why), "proactive")
        return True

    def _presence_tick(self) -> None:
        """把"在不在电脑前"推给形象窗口：状态变了马上发，没变也每分钟发一次。"""
        snap = presence.snapshot()
        if not snap:
            return
        import datetime
        back = snap["back_after"] if snap["back_ago"] < 30 else 0
        key = (snap["active"], snap["app"], bool(back))
        now = time.time()
        if key == getattr(self, "_pres_key", None) and now - getattr(self, "_pres_at", 0) < 60:
            return
        self._pres_key, self._pres_at = key, now
        f = state.feeling()  # 心情慢慢淡下去：每分钟看一次，变化明显了告诉形象窗口
        last = getattr(self, "_feel_sent", None)
        if not last or f["tone"] != last["tone"] or abs(f["level"] - last["level"]) >= .05:
            self._feel_sent = f
            self.emit("feeling", **f)
        self.emit("presence", active=snap["active"], idle=int(snap["idle"]), back_after=int(back),
                  app=snap["app"], hour=datetime.datetime.now().hour)

    def tidy_memory(self, now=None) -> list[dict]:
        """停聊一阵后整理记忆（写日记、补记、合并重复）。"""
        if self.busy:
            return []
        import datetime
        if added := proactive.plan_occasions(now or datetime.datetime.now(), memory._entries()):  # 快到的纪念日、生日：记下要准备的小惊喜
            audit("occasions", added=added)
        results = consolidate.maybe_run(self.brain.client, now)
        for r in results:
            audit("consolidate", **r)
            self.emit("memory", action="consolidate", name=r["day"],
                      description=f"日记：{r['summary'] or '（无）'}；记下 {r['saved'] or '无'}；合并掉 {r['forgot'] or '无'}")
        return results

    def scheduler(self) -> None:
        while not self.stopped.is_set():
            for job, label in ((self.check_tasks, "定时任务"), (self.tidy_memory, "整理记忆"), (self.reach_out, "主动开口")):
                try:
                    job()
                except Exception as e:  # 出错也不能把服务带崩，下一轮再试
                    self.emit("error", text=f"{label}出错：{type(e).__name__}: {e}"[:300])
            self.stopped.wait(15)

    # ------------------------------------------------------------ 打断（任何线程都可以调）
    def interrupt(self, by: str) -> None:
        audit("stop", by=by)
        self.brain.interrupt()
        if self.speaker:
            self.speaker.stop()
        for slot in list(self.pending.values()):  # 等着的确认一律当作拒绝
            if not slot["event"].is_set():
                slot.update(ok=False, by="interrupt")
                slot["event"].set()
        keep = []
        while True:  # 排队还没开始的也不做了
            try:
                item = self.turns.get_nowait()
            except queue.Empty:
                break
            if item[1] == "task":
                keep.append(item)  # 定时提醒留着：对方打断的是正在说的话，不是还没到的提醒
            else:
                item[2].set_result("")
        for item in keep:
            self.turns.put(item)
        self.emit("stopped", by=by)

    # ------------------------------------------------------------ 风险确认（工作线程里调用）
    def confirm(self, description: str) -> bool:
        cid = uuid.uuid4().hex[:8]
        slot = {"event": threading.Event(), "ok": False, "by": "timeout"}
        self.pending[cid] = slot
        self.emit("confirm", id=cid, description=description)
        try:
            if self.origin == "self":
                slot["by"] = "self"  # 她自己找事做的那轮：要确认的事一律不做（规则里也写了别做）
            elif self.remote_confirm():
                # 对方在手机上：确认发到 Telegram 上点（不念出来问——人不在电脑前）；电脑上的窗口点了也算
                slot["event"].wait(CONFIRM_TIMEOUT)
            elif self.origin == "phone":
                slot["by"] = "no-client"   # 手机那轮但手机没绑定（不会发生）：别在电脑上念出来问
            elif self.origin in ("task", "proactive") and (snap := presence.snapshot()) and not snap["active"]:
                # 定时任务 / 她自己开口的那轮，对方不在电脑前：不等了。形象窗口一直连着，
                # 不这样的话每次都要干等 CONFIRM_TIMEOUT，后面的对话和提醒全排着队
                slot["by"] = "away"
            elif self.mic is not None and (self.origin != "client" or self.speak_typed):
                self._confirm_by_voice(slot, description)  # 开着语音：念出来问、听回答（speech/session.py）
            elif self.clients:
                slot["event"].wait(CONFIRM_TIMEOUT)
            else:
                slot["by"] = "no-client"  # 没人能问，就不执行
            ok = slot["ok"] if slot["event"].is_set() else False
            self.emit("confirm_done", id=cid, ok=ok, by=slot["by"])
            audit("confirm", description=description, ok=ok, by=slot["by"])
            return ok
        finally:
            self.pending.pop(cid, None)

    def answer(self, cid: str, ok: bool) -> None:
        slot = self.pending.get(cid)
        if slot and not slot["event"].is_set():
            slot.update(ok=bool(ok), by="client")
            slot["event"].set()

    # ------------------------------------------------------------ WebSocket
    def app(self, token: str) -> web.Application:
        async def ws_handler(request: web.Request):
            if request.headers.get("Origin"):
                return web.Response(status=403, text="browser origins are not allowed\n")
            got = request.headers.get("X-Monika-Token", "")
            if not hmac.compare_digest(got.encode(), token.encode()):
                return web.Response(status=401, text="bad token\n")
            ws = web.WebSocketResponse(heartbeat=30)
            await ws.prepare(request)
            self.clients.add(ws)
            await ws.send_json({"type": "hello", "voice": self.use_voice, "barge_in": self.barge_in, "busy": self.busy, "feeling": state.feeling(),
                                "recent": memory.recent_turns(6 * 3600, 20), "tts": self.tts_info(), "model": self.model_info(), "speak_typed": self.speak_typed})  # 最近的对话：形象窗口的聊天记录
            self._pres_key = None   # 新连上的客户端（形象窗口）下一次采样就能拿到 presence
            try:
                async for m in ws:
                    if m.type != WSMsgType.TEXT:
                        continue
                    try:
                        data = json.loads(m.data)
                    except ValueError:
                        await ws.send_json({"type": "error", "text": "不是 JSON"})
                        continue
                    kind = data.get("type")
                    if kind == "listen":
                        self.listen_now()
                    elif kind == "say" and str(data.get("text", "")).strip():
                        voice.warm_tts()
                        self.brain.warm()
                        self.submit(str(data["text"]).strip(), "client")
                    elif kind == "confirm":
                        self.answer(str(data.get("id", "")), bool(data.get("ok")))
                    elif kind == "stop":
                        self.interrupt("client")
                    elif kind == "speak_typed":
                        self.set_speak_typed(bool(data.get("on")))
                    elif kind == "model":
                        self.set_model(str(data.get("key", "")))
                    elif kind == "tts":
                        voice.set_engine(str(data.get("engine", "")))
                        self.emit("tts", **self.tts_info())
                    else:
                        await ws.send_json({"type": "error", "text": f"不认识的消息：{kind}"})
            finally:
                self.clients.discard(ws)
            return ws

        async def on_startup(_app):
            self.loop = asyncio.get_running_loop()
            threading.Thread(target=self.worker, daemon=True, name="brain").start()
            threading.Thread(target=self.scheduler, daemon=True, name="tasks").start()
            if self.use_voice:
                threading.Thread(target=self.voice_loop, daemon=True, name="voice").start()

        async def on_shutdown(_app):
            self.stopped.set()
            # 不主动关的话，aiohttp 要等连接自己断（几十秒），Ctrl+C 停服务会卡住
            for ws in list(self.clients):
                await ws.close(code=WSCloseCode.GOING_AWAY, message=b"server shutdown")
            if self.speaker:
                self.speaker.stop()
            if self.echo:
                self.echo.stop()
            if self.mic:
                self.mic.stop()

        app = web.Application()
        app.router.add_get("/ws", ws_handler)
        app.on_startup.append(on_startup)
        app.on_shutdown.append(on_shutdown)
        return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", action="store_true", help="开麦克风")
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    import socket
    with socket.socket() as sk:  # 先看端口：已经有一个服务在跑就别再起（也别开麦克风/回声消除）
        if sk.connect_ex((HOST, a.port)) == 0:
            raise SystemExit(f"Monika 服务已经在运行了（{HOST}:{a.port} 被占用）。直接运行 .venv/bin/python cli.py 聊天就行；"
                             "想重启服务，先在原来那个终端按 Ctrl+C。")
    token = load_token()
    try:  # 打开无障碍开关：之后启动的程序会把界面结构报出来，她才能用 ui 工具按编号操作（只在本次登录有效）
        from hands import ui
        ui.enable()
    except Exception as e:
        print(f"(无障碍开关没打开: {e})")
    m = Monika(use_voice=a.voice)
    if tok := os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        from channels import tg
        m.remote = tg.Telegram(m, tok)
        m.remote.start()
        # 她找到好东西发到手机（send_to_phone）：经 Telegram 的发送线程发；没绑定就发不了
        executor.PHONE = lambda text, r=m.remote: bool(r.bound) and (r.out.put((r.send, ("🔎 " + text,))) or True)
    print(f"Monika 服务：ws://{HOST}:{a.port}/ws（token 在 {TOKEN_FILE}）")
    web.run_app(m.app(token), host=HOST, port=a.port, print=None)


if __name__ == "__main__":
    main()
