"""服务的语音线程：等对方说话（快捷键 / 唤醒词 / 免唤醒窗口）、提前识别、插话打断、念出来问确认。
从 server.py 拆出来：`Monika` 继承 `VoiceSession`，这里的方法照旧用 self.emit / self.submit / self.interrupt 这些。

测试要换掉 WAKE_WORD、AUTO_FOLLOW、time 这些时改 session 上的，改 server 上的不起作用。
"""
import os
import threading
import time
from concurrent.futures import Future

import numpy as np

from speech import ack, listen, turn, voice
from config import AUTO_FOLLOW, BARGE_IN, END_MAX, END_SILENCE, FOLLOWUP_SECONDS, MERGE_WAIT, RUNTIME, WAKE_MAX_LEN, WAKE_UPLOADS, WAKE_WORD


class VoiceSession:
    # ------------------------------------------------------------ 风险确认：念出来问、听回答
    def _confirm_by_voice(self, slot: dict, description: str) -> None:
        """开着语音（不管这轮是说的还是打字的）：朗读问题并听回答，说"确认"就行；期间客户端点了确认也算数。
        没听到、没听清（识别出来是空的）不能当成对方说了"不"：再问一次，两次都没听清才取消。"""
        if self.speaker:
            self.speaker.wait()  # 先把前面还没说完的话说完
        with self.mic_lock:
            for question in (f"要执行：{description}。确认吗？", "我没听清，要执行吗？说确认或者取消。"):
                if slot["event"].is_set():
                    break
                voice.speak(question)
                self.mic.start()
                audio = self.mic.listen(wait=8, max_len=5)
                ans = listen.transcribe(audio) if audio is not None and not slot["event"].is_set() else ""
                if ans.strip("。，！？!?,. \n") and not slot["event"].is_set():
                    self.emit("user", text=ans, origin="voice")
                    slot.update(ok=listen.is_yes(ans), by="voice")
                    slot["event"].set()
            if not slot["event"].is_set():
                slot["by"] = "unheard"
                voice.speak("还是没听清，这一步先不做。")

    # ------------------------------------------------------------ 语音线程
    def _listen_during(self, fut: Future):
        """这轮进行中一直听着，对方开口就是要打断她：
        - 她正在出声、能插话（回声消除/耳机）：一开口立刻打断，返回那段话的音频；
        - 她在想、在做事（没出声）：等这句说完、识别出真有内容（不是杂音、不只一个字）才打断，返回识别好的文字。
          以前这时候听到的一律不算，对方说"停一下""不是这个"她也自顾自做完；
          只看音量会被对方那句话的尾音、咳嗽掐掉，所以等识别结果。
        这轮刚好结束时对方说的话也一样交回去，当成下一句。都没有就等这轮结束返回 None。"""
        heard = {"v": False}

        def on_speech():
            if self.barge_in and self.speaker is not None and self.speaker.busy:
                heard["v"] = True
                self.interrupt("voice")

        while not fut.done():
            with self.mic_lock:
                audio = self.mic.listen(wait=0.3, max_len=15, on_speech=on_speech)
                cut = self.mic.cut
            if audio is None:
                continue
            if heard["v"]:
                return audio
            if cut or self._echo_risk(audio):
                continue  # 一直在响（音乐、视频），或者录的时候她在出声又没有回声消除：多半不是对她说的
            text = listen.transcribe(audio)
            if len(text.strip("。，！？!?,. \n")) < 2:
                continue  # 杂音、只识别出"嗯""好"一个字
            print(f"[插话] 她在{'想' if self.ui_state == 'thinking' else '做事'}时听到：{text}")
            if self._continues(time.time() - len(audio) / 16000):
                self._merge_prev = self.handed["cmd"]  # 是刚才那句的后半段：下一句交出去时合成整句
                print(f"[接着说] 接在「{self._merge_prev}」后面")
            if not fut.done():
                self.interrupt("voice")
            return text
        return None

    def _continues(self, t_start: float) -> bool:
        """刚听到的这句是不是上一句的后半段：Haiku 判了上一句没说完、对方在 MERGE_WAIT 秒内接着开口、
        她还没出声也没动手（动了手的那轮得留着，后半段就当新的一句）。"""
        h = getattr(self, "handed", None)
        if not h or not h.get("box") or h["box"].get("end") is not False or t_start > h["t"] + MERGE_WAIT:
            return False
        if self.speaker is not None and self.speaker.sounded_since(h["t"]):
            return False
        return not getattr(self.brain, "_turn_tools", None)

    def _hold_if_unfinished(self, box: dict | None, fut: Future, t0: float) -> None:
        """Haiku 晚一点才判出这句"没说完"（话已经交给她了）：她先别出声，留 MERGE_WAIT 秒给对方接着说。"""
        if box is None or self.speaker is None:
            return

        def run():
            for _ in range(60):
                if "end" in box or fut.done():
                    break
                time.sleep(0.05)
            if box.get("end") is False and not fut.done():
                self.speaker.hold_until = t0 + MERGE_WAIT
        threading.Thread(target=run, daemon=True, name="turn-hold").start()

    def _ack_later(self, fut: Future, cmd: str, t0: float) -> None:
        """交话 ACK_DELAY 秒后她还没出声、也没在等对方接着说：先应一声（speech/ack.py）。"""
        if not ack.ACK or self.speaker is None or not hasattr(self.speaker, "play_clip"):
            return

        def run():
            time.sleep(ack.ACK_DELAY)
            sp = self.speaker
            if fut.done() or sp.busy or sp.sounded_since(t0) or getattr(sp, "hold_until", 0) > time.time():
                return
            text = ack.choose(cmd)
            path = ack.clip(text)
            if path:
                sp.play_clip(path, text)
        threading.Thread(target=run, daemon=True, name="ack").start()

    def _echo_risk(self, audio) -> bool:
        """没有回声消除时，这段录音录的时候她在出声：录到的可能是她自己。"""
        if self.barge_in or self.speaker is None:
            return False
        return self.speaker.sounded_since(time.time() - len(audio) / 16000 - END_SILENCE - 0.3)

    def _settle(self) -> None:
        """免唤醒窗口过了、这轮也没在跑，界面却还停在"在听"：改回待机。
        以前只有"窗口里那次等待正好落空"才改回去，窗口里录到声音但没识别出东西（杂音、幻觉被丢掉、只喊了名字后没听清）
        就直接进下一圈，界面一直显示在听。"""
        if self.ui_state == "listening" and not self.busy and time.time() >= self.follow_until:
            self.emit("state", state="idle")

    def listen_now(self) -> None:
        """快捷键（cli.py --listen）：不用喊名字，现在就听。她正在说话就先停下。"""
        if not self.use_voice or self.mic is None:
            self.emit("error", text="语音没开（服务要带 --voice 启动），快捷键听不了。")
            return
        if self.busy:
            self.interrupt("hotkey")
        self.follow_until = time.time() + FOLLOWUP_SECONDS
        self.hotkey.set()
        self.emit("state", state="listening")
        voice.warm_tts()
        self.brain.warm()

    def open_follow(self) -> None:
        """她刚说完话（回答、主动开口、提醒）：接下来一会儿对方不用喊名字就能接话。"""
        if self.use_voice and self.mic is not None and AUTO_FOLLOW:
            voice.warm()
            self.follow_until = time.time() + FOLLOWUP_SECONDS

    def _wake_quota(self) -> bool:
        """没有本地唤醒模型时，待机听到的声音要上传 Groq 才知道是不是在叫她。旁边一直有人说话、开着电视时，
        5 分钟内没叫到她的最多传 WAKE_UPLOADS 段，超了就先不传（这段时间喊她听不见，可以打字）。"""
        now = time.time()
        self.wake_times = [t for t in self.wake_times if now - t < 300]
        if WAKE_UPLOADS and len(self.wake_times) >= WAKE_UPLOADS:
            if not self.wake_paused:
                self.wake_paused = True
                self.emit("error", text="周围一直有声音又没人叫我，先不把声音传去识别了，过几分钟自动恢复；这会儿可以打字找我。")
            return False
        self.wake_paused = False
        self.wake_times.append(now)
        return True

    def voice_loop(self) -> None:
        """语音线程。麦克风断了（拔耳机、PipeWire 重启、pw-record 退出）就等几秒重连，不让语音悄悄死掉。"""
        if not os.environ.get("GROQ_API_KEY"):
            self.emit("error", text="没有 GROQ_API_KEY，语音没开。填进 .env 后重启服务。")
            return
        ack.prepare()  # "嗯……"这些短音提前合成好（已有的跳过）
        delay = 3
        while True:
            t0 = time.time()
            try:
                self._voice_session()
            except Exception as e:
                if time.time() - t0 > 60:
                    delay = 3  # 好好跑过一阵了，重新从短的等起
                self.emit("error", text=f"语音断了（{type(e).__name__}: {e}），{delay} 秒后重连"[:300])
                time.sleep(delay)
                delay = min(delay * 2, 60)

    def _voice_session(self) -> None:
        """开麦克风，然后一句一句地：等对方说话 → 识别 → 认出是不是在叫她 → 交给她，这轮进行中接着听插话。"""
        mic = self._open_mic()
        spec = self._early_stt(mic)
        pending = None  # 插话打断时录下的那句（音频，或者已经识别好的文字），直接当成下一句
        while True:
            self._settle()
            heard = self._next_utterance(mic, spec, pending)
            pending = None
            if heard is None:
                continue
            cmd = self._command(mic, *heard)
            if cmd:
                pending = self._hand_over(mic, cmd, heard[-1], heard[2])

    def _open_mic(self):
        """（重新）开麦克风和回声消除，校准底噪。"""
        if self.echo:
            self.echo.stop()
        if self.mic:
            self.mic.stop()
        src = listen.pick_mic()
        listen.set_mic_volume(src)
        self.echo = voice.EchoCancel()
        self.barge_in = self.echo.start() or BARGE_IN == "1" or (BARGE_IN == "auto" and voice.headphones())
        mic = self.mic = listen.Mic(target=voice.EC_SOURCE if self.barge_in else src)
        if src:
            print(f"麦克风：{src}")
        print("校准环境噪音…")
        mic.calibrate()
        tip = "她说话时可以直接开口打断" if self.barge_in else "声音从扬声器出又没有回声消除，不能插话打断（cli 里 /stop 可以）"
        if WAKE_WORD:
            print(f"语音就绪。说 “Monika” 或 “莫妮卡”（底噪 {mic.noise:.0f}）。{tip}。")
        else:
            print(f"语音就绪（只用快捷键）：按 Super+Z 说话，Super+Shift+Z 让她停下（底噪 {mic.noise:.0f}）。")
        return mic

    def _early_stt(self, mic) -> dict:
        """提前识别：对方停顿 SPEC_PAUSE 秒时就把已经说的拿去识别；等 END_SILENCE 到了、确定说完时结果多半已经好了。
        对方接着往下说，下一次停顿会再识别一次，前一次作废。只在"等对方说话"的那次 listen 里做（spec["on"]）。"""
        spec: dict = {"on": False, "cur": None}

        def on_pause(sofar):
            if not spec["on"]:
                return
            wake = not (time.time() < self.follow_until)
            if (self.busy and not self.barge_in) or (wake and (not WAKE_WORD or listen.local_model() is None)):
                spec["cur"] = None  # 录到的多半是她自己的声音；或者待机时没有本地模型（不提前上传）
                return
            box = {"n": len(sofar), "wake": wake}

            def run():
                try:
                    text = listen.transcribe(sofar, wake=wake)
                    said = listen.strip_wake(text) if wake and text else text  # 叫她的那句去掉名字；没叫她就不判
                    if said and spec["cur"] is box:
                        turn.judge_later(box, self.brain.client, said, turn.last_reply(self.brain.messages))
                    if wake and text and listen.strip_wake(text) is not None:
                        box["cloud"] = listen.transcribe(sofar)  # 叫到她了：指令内容接着用 Groq 认，不等
                    box["text"] = text
                except Exception as e:
                    box["err"] = e
            box["th"] = threading.Thread(target=run, daemon=True, name="stt-early")
            spec["cur"] = box  # 先放好再开线程：线程里要认出自己还是不是"这次停顿"的那个
            box["th"].start()

        mic.on_pause = on_pause
        mic.end_verdict = lambda: (spec["cur"] or {}).get("end") if spec["on"] else None
        mic.on_voice = lambda: (voice.warm(), self.brain.warm())  # 对方一开口就把识别、朗读、Claude 的连接备好
        return spec

    def _next_utterance(self, mic, spec: dict, pending):
        """等下一句值得识别的话。返回 (音频, 已识别的文字或 None, 提前识别的结果或 None, 是否免唤醒, 是否录满截断, 录完的时刻)；
        这一圈没有（没按快捷键、没人说话、像是她自己的声音、一直响着的音乐……）返回 None。"""
        if isinstance(pending, str):  # 她做事时插的那句，已经识别好了
            return None, pending, None, True, False, time.time()
        if pending is not None:
            return pending, None, None, True, False, time.time()
        in_follow = time.time() < self.follow_until
        if not WAKE_WORD:
            if not in_follow:
                # 只用快捷键：没按的时候麦克风关着（不录、不传；蓝牙耳机也不会一直被拽到通话模式）
                with self.mic_lock:
                    mic.stop()
                self.hotkey.wait(1.0)
                self.hotkey.clear()
                return None
            if mic.proc is None:
                with self.mic_lock:
                    mic.start()
        spec.update(on=True, cur=None)
        with self.mic_lock:
            audio = mic.listen(wait=FOLLOWUP_SECONDS if in_follow else 1.0, max_len=15.0 if in_follow else WAKE_MAX_LEN)
            cut = mic.cut
        spec["on"], early = False, spec["cur"]
        if audio is None:
            if in_follow and time.time() >= self.follow_until:
                self.emit("state", state="idle")
            return None
        in_follow = in_follow or time.time() < self.follow_until  # 录这句的时候按了快捷键
        voice.warm_tts()
        if self._echo_risk(audio):
            return None  # 没有回声消除，录的时候她在出声（打字那轮、提醒、主动开口）：录到的多半是她自己的声音
        if not in_follow:
            if not WAKE_WORD:
                return None  # 只用快捷键：没按快捷键时听到的一律不管（不识别、不上传）
            if cut:
                return None  # 一直响着没停顿：音乐、视频，不是在叫她，不拿去识别
            if listen.local_model() is None and not self._wake_quota():
                return None
        return audio, None, early, in_follow, cut, time.time()

    def _recognize(self, audio, given, early, in_follow: bool, cut: bool) -> tuple[str, dict | None]:
        """这句话的文字：已经识别好的直接用；提前识别的结果能用就等它；不然现在识别。
        返回 (文字, 能用的提前识别结果或 None)：作废了的提前识别，后面也不能用它的 cloud。"""
        if given is not None:
            return given, None
        # 提前识别的结果能不能用：识别的就是这段话（之后只多了结尾的静音）、唤醒/免唤醒的方式也没变
        if early and not (early["wake"] == (not in_follow) and not cut
                          and 0 <= len(audio) - early["n"] <= int((max(END_SILENCE, END_MAX) + 0.3) * 16000)):
            early = None
        if early:
            early["th"].join(25)
            if "text" in early:
                return early["text"], early
        return listen.transcribe(audio, wake=not in_follow), None

    @staticmethod
    def _wake_debug(audio, in_follow: bool, text: str) -> None:
        """排查"喊她没反应"用（MONIKA_WAKE_DEBUG=1）：把待机时听到的每一段存下来，并在日志里写本地模型听成了什么。只留在本机。"""
        import wave
        d = RUNTIME / "wake_debug"
        d.mkdir(exist_ok=True)
        name = time.strftime("%H%M%S") + ".wav"
        with wave.open(str(d / name), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("int16").tobytes())
        print(f"[唤醒排查] {name} {len(audio) / 16000:.1f}秒 {'免唤醒窗口' if in_follow else '待机'} 听成：{text!r} 算叫她：{listen.strip_wake(text or '') is not None}")

    def _command(self, mic, audio, given, early, in_follow: bool, cut: bool, t_heard: float) -> str | None:
        """把听到的变成要交给她的那句话；不是在跟她说话（没叫她、只有杂音、只有标点）返回 None。"""
        text, early = self._recognize(audio, given, early, in_follow, cut)
        if os.environ.get("MONIKA_WAKE_DEBUG") == "1" and audio is not None:
            self._wake_debug(audio, in_follow, text)
        if not text:
            return None
        cmd = listen.strip_wake(text)
        if cmd is not None and not in_follow and listen.local_model() is not None:
            # 本地小模型只负责听出唤醒词，指令内容用 Groq 重新识别，准确得多
            text = early["cloud"] if early and "cloud" in early else listen.transcribe(audio)
            cmd = listen.strip_wake(text) if text else ""
            if cmd is None:
                cmd = text
        if not WAKE_WORD:
            cmd = text  # 只用快捷键：按了就是在跟她说话，说到她名字也当普通的话
        if cmd is None:
            if not in_follow or len(text) < 2:
                return None
            cmd = text  # 追问窗口内（包括插话）不需要唤醒词
        else:
            self.wake_times.clear()  # 真的叫到她了
            if self.busy:
                self.interrupt("voice")  # 她正在说别的（提醒、打字那轮的回答）：叫她名字就是让她停下来听
        if len(cmd) < 2:  # 只喊了名字
            self.emit("state", state="listening")
            voice.speak("在。")
            with self.mic_lock:
                mic.start()
                audio = mic.listen(wait=8)
            if audio is None:
                self.emit("state", state="idle")
                return None
            cmd = listen.transcribe(audio)
        if not cmd or not cmd.strip("。，！？!?,. \n"):
            return None  # 没听清，或者只识别出标点
        print(f"[耗时] 识别 {time.time() - t_heard:.1f} 秒")
        return cmd

    def _hand_over(self, mic, cmd: str, t_heard: float, box: dict | None = None):
        """交给她这一轮；唤醒词模式下这轮进行中接着听插话。返回插话录下的那句（没有就是 None）。
        box：这句提前识别的结果，里面有 Haiku 判的"说完没有"（speech/turn.py）。
        上一句被判没说完、这句是它的后半段（_continues）：合成整句交出去，那半轮由 brain.withdraw_last 收回。"""
        self.t_heard = t_heard
        if not WAKE_WORD:
            self.follow_until = 0.0  # 按一次快捷键说一句：这句收到了，她答完不接着听（要再说就再按）
        prev, self._merge_prev = getattr(self, "_merge_prev", None), None
        if prev:
            cmd = prev.rstrip("。.！!？? ") + "，" + cmd
        self.handed = {"cmd": cmd, "t": time.time(), "box": None if prev else box}
        fut = self.submit(cmd, "voice", **({"merge": True} if prev else {}))
        self._hold_if_unfinished(self.handed["box"], fut, self.handed["t"])
        self._ack_later(fut, cmd, self.handed["t"])
        if WAKE_WORD:
            pending = self._listen_during(fut)
        else:
            # 只用快捷键：她回答、做事时不听（插话会被视频、旁人说话误触发）；要打断就按快捷键
            with self.mic_lock:
                mic.stop()
            try:
                fut.result()
            except Exception:
                pass
            pending = None
        if pending is None:
            with self.mic_lock:
                mic.start()  # 丢弃朗读时录进来的自己的声音
            if AUTO_FOLLOW:
                self.follow_until = time.time() + FOLLOWUP_SECONDS
            if time.time() < self.follow_until:
                self.emit("state", state="listening")  # 自动接话，或者她回答时又按了快捷键
            else:
                self.emit("state", state="idle")
        return pending
