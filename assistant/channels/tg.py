"""手机上用 Telegram 和 Monika 聊：一个只认你自己的 Telegram 机器人。

配置（.env）：TELEGRAM_BOT_TOKEN=…（在 Telegram 里找 @BotFather，/newbot 建一个机器人，它给的 token）。
配对：  .venv/bin/python -m channels.tg        # 打印一个 6 位配对码，在 Telegram 里发给你的机器人就绑定了（之后只认这个聊天）
       .venv/bin/python -m channels.tg --reset  # 解除绑定（换手机、换号时用），再运行一次拿新配对码

在 Telegram 里：
- 发文字 / 语音消息（语音用 Groq 转成文字）= 和她说话，这轮 origin=phone：不朗读，她知道你不在电脑前。
- 发图片（照片、图片文件，一次发好几张也行，配的文字一起给她）= 她能看到。图压到长边 1568 再交给 Claude，不存盘，对话记录里只写"发了几张图片"。
- 你发语音消息，她也回语音消息（用现在的朗读引擎合成，文字放在语音下面）；MONIKA_TG_VOICE=0 关掉。太长（>MAX_VOICE 字）只发文字。
- /model 换她用的模型（和形象窗口的 🧠 按钮是同一个设置）。
- 她要做有风险的事：发一条带「确认 / 不要」按钮的消息。
- 她截的图（已经按读屏黑名单涂黑）发成图片；.env 里 MONIKA_TG_SHOTS=0 就不发（图会经过 Telegram 的服务器）。
- 你不在电脑前时，定时提醒也发到 Telegram。
- /stop 让她停下。
只用标准库（urllib），getUpdates 长轮询，不需要公网地址。
"""
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

from config import RATE, RUNTIME

API = "https://api.telegram.org"
CHAT_FILE = RUNTIME / "telegram_chat"   # 绑定的聊天 id
CODE_FILE = RUNTIME / "telegram_code"   # 还没绑定时的配对码（tg.py 生成）
SHOTS = os.environ.get("MONIKA_TG_SHOTS", "1") != "0"
MAX_FAILS = 5                           # 一小时里配对码错这么多次，就先不认配对了
VOICE_REPLY = os.environ.get("MONIKA_TG_VOICE", "1") != "0"
MAX_VOICE = 600                         # 超过这么多字的回答不念（朗读按字收费，也没人想听三分钟）
MAX_PHOTOS = 5                          # 一次最多看这么多张（一张约 1500 token）
GROUP_WAIT = 1.5                        # 一次发好几张时 Telegram 分成几条消息来：等这么久收齐再交给她
COMMANDS = [{"command": "model", "description": "换她用的模型"}, {"command": "stop", "description": "让她停下"}]
STATUS = {"thinking": "typing", "working": "typing"}


def _write_secret(path, text: str) -> None:
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.touch(mode=0o600)
    path.write_text(text)
    path.chmod(0o600)


def bound_chat() -> int | None:
    env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if env.lstrip("-").isdigit():
        return int(env)
    try:
        t = CHAT_FILE.read_text().strip()
        return int(t) if t.lstrip("-").isdigit() else None
    except OSError:
        return None


def pairing_code(new: bool = False) -> str:
    if not new:
        try:
            if c := CODE_FILE.read_text().strip():
                return c
        except OSError:
            pass
    c = f"{secrets.randbelow(10 ** 6):06d}"
    _write_secret(CODE_FILE, c)
    return c


def clean(text: str) -> str:
    return re.sub(r"〔[^〕]*〕", "", str(text or "")).strip()


class Telegram:
    def __init__(self, monika, token: str):
        self.m, self.token = monika, token
        self.chat = bound_chat()
        self.offset = 0
        self.out: queue.Queue = queue.Queue()
        self.fails: list[float] = []
        self.confirm_msgs: dict[str, int] = {}   # 确认 id → 那条带按钮的消息
        self.last_action = 0.0
        self.ok = False                          # 最近一次连上 Telegram 成功
        self.groups: dict[str, dict] = {}        # 一组图片（media_group_id）→ 收到的图和配的话
        self.lock = threading.Lock()

    @property
    def bound(self) -> bool:
        return self.chat is not None

    # ------------------------------------------------------------ Bot API
    def api(self, method: str, data: dict | None = None, files: dict | None = None, timeout: float = 20) -> dict:
        url = f"{API}/bot{self.token}/{method}"
        if files:
            boundary = "----mk" + uuid.uuid4().hex
            body = b""
            for k, v in (data or {}).items():
                body += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
            for k, (name, blob, ctype) in files.items():
                body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
                         f"Content-Type: {ctype}\r\n\r\n").encode() + blob + b"\r\n"
            body += f"--{boundary}--\r\n".encode()
            req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            req = urllib.request.Request(url, data=json.dumps(data or {}).encode(), headers={"Content-Type": "application/json"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    out = json.loads(r.read())
                break
            except urllib.error.HTTPError as e:
                out = json.loads(e.read() or b"{}") if e.fp else {}
                out.setdefault("ok", False)
                out.setdefault("description", f"HTTP {e.code}")
                if e.code == 429 or e.code >= 500:   # 限流、Telegram 那边出错：等一下再发
                    time.sleep(min(30, (out.get("parameters") or {}).get("retry_after", 2 ** attempt)))
                    continue
                break
            except OSError:
                # 连接被断（实测：代理下偶尔 SSL UNEXPECTED_EOF，那条回答就丢了）：重发，最多 4 次
                if attempt == 3 or method == "getUpdates":
                    raise
                time.sleep(2 ** attempt)
        if not out.get("ok"):
            raise RuntimeError(f"{method}: {out.get('description', '?')}")
        return out.get("result")

    def send(self, text: str, **extra) -> int | None:
        if not self.bound or not (text := clean(text)):
            return None
        mid = None
        for i in range(0, len(text), 4000):  # 一条最多 4096 字
            mid = self.api("sendMessage", {"chat_id": self.chat, "text": text[i:i + 4000], **(extra if i == 0 else {})})["message_id"]
        return mid

    # ------------------------------------------------------------ 线程
    def start(self) -> None:
        def menu():
            try:  # 输入框旁边的「菜单」里列出 /model、/stop
                self.api("setMyCommands", {"commands": COMMANDS})
            except Exception:
                pass
        threading.Thread(target=menu, daemon=True).start()
        threading.Thread(target=self.poll, daemon=True, name="telegram-in").start()
        threading.Thread(target=self.sender, daemon=True, name="telegram-out").start()

    def poll(self) -> None:
        wait = 1
        while True:
            try:
                ups = self.api("getUpdates", {"offset": self.offset, "timeout": 25,
                                              "allowed_updates": ["message", "callback_query"]}, timeout=40)
                if not self.ok:
                    print("Telegram 连上了" + ("。" if self.bound else "，还没绑定：运行 .venv/bin/python -m channels.tg 拿配对码"))
                self.ok, wait = True, 1
                for u in ups:
                    self.offset = u["update_id"] + 1
                    try:
                        self.handle(u)
                    except Exception as e:  # 一条处理出错不能让轮询停掉
                        print(f"(Telegram 消息处理出错: {type(e).__name__}: {e})"[:200])
            except Exception as e:
                if self.ok or wait == 1:
                    print(f"(Telegram 连不上: {str(e)[:120]}；{wait} 秒后重试)")
                self.ok = False
                time.sleep(wait)
                wait = min(wait * 2, 60)

    def sender(self) -> None:
        """发消息放在自己的线程里：emit 是在工作线程里调的，不能让它等网络。"""
        while True:
            fn, args = self.out.get()
            try:
                fn(*args)
            except Exception as e:
                print(f"(Telegram 发送失败: {str(e)[:150]})")

    # ------------------------------------------------------------ 收
    def handle(self, u: dict) -> None:
        if cq := u.get("callback_query"):
            return self.on_button(cq)
        msg = u.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        if chat is None or (msg.get("chat") or {}).get("type") != "private":
            return
        text = (msg.get("text") or "").strip()
        if not self.bound:
            return self.try_pair(chat, text)
        if chat != self.chat:
            print(f"(Telegram：陌生人 {chat} 发来消息，没理)")
            return
        if text in ("/stop", "停", "停下"):
            self.m.interrupt("client")
            return
        if text == "/start":
            self.send("我在呢。直接发文字、语音或者图片给我就好～")
            return
        if text.split("@")[0] == "/model":
            return self.model_menu()
        if pic := self.picture(msg):
            return self.on_picture(msg, pic)
        if voice := msg.get("voice") or msg.get("audio"):
            text = self.transcribe(voice)
            if not text:
                self.send("（这段语音我没听清，再说一次或者打字给我吧）")
                return
            self.m.brain.warm()
            self.m.submit(text[:4000], "phone", voice=VOICE_REPLY)
            return
        elif not text and (msg.get("document") or msg.get("sticker") or msg.get("video") or msg.get("animation")):
            self.send("（这种文件我这边还看不了，图片和文字可以）")
            return
        if text:
            self.m.brain.warm()
            self.m.submit(text[:4000], "phone")

    def try_pair(self, chat: int, text: str) -> None:
        now = time.time()
        self.fails = [t for t in self.fails if now - t < 3600]
        try:
            code = CODE_FILE.read_text().strip()
        except OSError:
            code = ""
        if not code or len(self.fails) >= MAX_FAILS:
            return  # 没在配对（或者错太多次）：谁发来都不理
        if secrets.compare_digest(text.encode(), code.encode()):
            self.chat = chat
            _write_secret(CHAT_FILE, str(chat))
            CODE_FILE.unlink(missing_ok=True)
            print(f"Telegram 绑定好了（聊天 {chat}）")
            self.send("配对好啦。以后在这里跟我说话就行，你不在电脑前的时候我也能帮你看着电脑～")
        else:
            self.fails.append(now)
            self.api("sendMessage", {"chat_id": chat, "text": "配对码不对。"})

    # ------------------------------------------------------------ 图片
    @staticmethod
    def picture(msg: dict) -> dict | None:
        """消息里的图：照片取最大的那一档；以「文件」方式发的图片也算（不收超过 20MB 的）。"""
        if photos := msg.get("photo"):
            return max(photos, key=lambda p: p.get("width", 0) * p.get("height", 0))
        doc = msg.get("document") or {}
        if str(doc.get("mime_type", "")).startswith("image/") and doc.get("file_size", 0) <= 20 * 1024 * 1024:
            return doc
        return None

    def download(self, file_id: str) -> bytes:
        f = self.api("getFile", {"file_id": file_id})
        with urllib.request.urlopen(f"{API}/file/bot{self.token}/{f['file_path']}", timeout=30) as r:
            return r.read(20 * 1024 * 1024)

    @staticmethod
    def shrink(blob: bytes) -> bytes | None:
        """压成长边 ≤1568 的 jpeg（Claude 看图的上限，再大只是多花钱）。认不出来的返回 None。"""
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-frames:v", "1",
                            "-vf", "scale='min(1568,iw)':'min(1568,ih)':force_original_aspect_ratio=decrease",
                            "-q:v", "4", "-f", "mjpeg", "pipe:1"], input=blob, capture_output=True, timeout=30)
        return p.stdout if p.returncode == 0 and p.stdout else None

    def on_picture(self, msg: dict, pic: dict) -> None:
        caption = (msg.get("caption") or "").strip()
        gid = msg.get("media_group_id")
        if gid:  # 一组图：先登记（下载、压缩的时候计时不算），最后一张处理完 GROUP_WAIT 秒没有新的，才一起交给她
            with self.lock:
                g = self.groups.setdefault(gid, {"imgs": [], "text": "", "last": 0.0, "busy": 0})
                g["busy"] += 1
                first = g["last"] == 0.0 and g["busy"] == 1 and not g["imgs"]
                g["last"] = time.time()
            if first:
                threading.Thread(target=self._flush_group, args=(gid,), daemon=True).start()
        try:
            img = self.shrink(self.download(pic["file_id"]))
        finally:
            if gid:
                with self.lock:
                    g = self.groups[gid]
                    g["busy"] -= 1
                    g["last"] = time.time()
        if img is None:
            self.send("（这张图我打不开，换个格式再发一次？）")
            return
        if not gid:
            return self._give([img], caption)
        with self.lock:
            g["imgs"].append(img)
            g["text"] = g["text"] or caption

    def _flush_group(self, gid: str) -> None:
        while True:
            with self.lock:
                g = self.groups[gid]
                left = GROUP_WAIT - (time.time() - g["last"])
                if left <= 0 and not g["busy"]:
                    self.groups.pop(gid)
                    break
            time.sleep(max(left, 0.05))
        if g["imgs"]:
            self._give(g["imgs"], g["text"])

    def _give(self, imgs: list, text: str) -> None:
        if len(imgs) > MAX_PHOTOS:
            self.send(f"（一次最多看 {MAX_PHOTOS} 张，后面的先没看）")
        self.m.brain.warm()
        self.m.submit(text[:4000], "phone", images=imgs[:MAX_PHOTOS])

    # ------------------------------------------------------------ 换模型
    def _model_kb(self) -> dict:
        info = self.m.model_info()
        row = [{"text": ("✓ " if k == info["key"] else "") + info["labels"].get(k, k), "callback_data": f"m:{k}"}
               for k in info["options"]]
        return {"inline_keyboard": [row[:3], row[3:]] if len(row) > 3 else [row]}

    def model_menu(self) -> None:
        self.send("她用哪个模型？（默认 = 平时闲聊用便宜的，要动手时用好一点的；Opus、Fable 贵很多）", reply_markup=self._model_kb())

    def on_model(self, cq: dict, key: str) -> None:
        info = self.m.set_model(key)
        label = info["labels"].get(info["key"], info["key"])
        try:
            self.api("editMessageReplyMarkup", {"chat_id": self.chat, "message_id": cq["message"]["message_id"],
                                                "reply_markup": self._model_kb()})
        except RuntimeError:
            pass
        try:
            self.api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": f"换成 {label} 了，下一句生效"})
        except RuntimeError:
            pass

    def transcribe(self, voice: dict) -> str:
        import numpy as np
        from speech import listen as L
        blob = self.download(voice["file_id"])
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", str(RATE), "pipe:1"],
                           input=blob, capture_output=True, timeout=60)
        if p.returncode != 0 or not p.stdout:
            return ""
        return L.transcribe(np.frombuffer(p.stdout, dtype=np.float32))

    def on_button(self, cq: dict) -> None:
        chat = ((cq.get("message") or {}).get("chat") or {}).get("id")
        data = str(cq.get("data", ""))
        if chat != self.chat:
            return
        if data.startswith("m:"):
            return self.on_model(cq, data[2:])
        if not data.startswith("c:"):
            return
        _, cid, ok = data.split(":", 2)
        self.m.answer(cid, ok == "1")
        try:
            self.api("answerCallbackQuery", {"callback_query_id": cq["id"]})
        except RuntimeError:
            pass

    # ------------------------------------------------------------ 发（服务的事件）
    def on_event(self, msg: dict, origin: str) -> None:
        """服务每发一个事件都调一次（任何线程）。只转发和手机有关的。"""
        if not self.bound:
            return
        t = msg.get("type")
        phone = origin == "phone"
        if t == "reply":
            away = origin == "task" and not self.m.at_computer()
            if phone and msg.get("voice") and msg.get("text"):
                self.out.put((self.send_voice, (msg["text"],)))
            elif (phone or away or msg.get("origin") == "proactive" and not self.m.at_computer()) and msg.get("text"):
                self.out.put((self.send, (("⏰ " if origin == "task" else "") + msg["text"],)))
        elif t == "confirm" and (phone or self.m.remote_confirm()):
            self.out.put((self._ask, (msg["id"], msg.get("description", ""))))
        elif t == "confirm_done" and msg.get("id") in self.confirm_msgs:
            self.out.put((self._asked, (msg["id"], msg.get("ok"), msg.get("by"))))
        elif phone and t in ("state", "tool") and time.time() - self.last_action > 4:
            if t == "tool" or msg.get("state") in STATUS:
                self.last_action = time.time()
                self.out.put((self.api, ("sendChatAction", {"chat_id": self.chat, "action": "typing"})))
        elif phone and t in ("error", "budget"):
            self.out.put((self.send, ("⚠️ " + str(msg.get("text", "")),)))
        elif phone and t == "stopped":
            self.out.put((self.send, ("（停下了）",)))

    @staticmethod
    def to_ogg(mp3: str) -> bytes | None:
        """Telegram 的语音消息要 ogg/opus，才显示成能直接点着听的语音条。"""
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", mp3, "-ac", "1", "-c:a", "libopus", "-b:a", "32k", "-f", "ogg", "pipe:1"],
                           capture_output=True, timeout=60)
        return p.stdout if p.returncode == 0 and p.stdout else None

    def send_voice(self, text: str) -> None:
        """她的回答念成语音消息发过去，文字放在语音下面；合成不了或者太长就只发文字。"""
        from speech import voice as V
        said = re.sub(r"https?://\S+", "", clean(text)).strip()   # 网址不念
        ogg, path = None, None
        if said and len(said) <= MAX_VOICE:
            try:
                self.api("sendChatAction", {"chat_id": self.chat, "action": "record_voice"})
            except Exception:
                pass
            try:
                path = V.synth(said)
                ogg = self.to_ogg(path) if path else None
            finally:
                if path and os.path.exists(path):
                    os.remove(path)
        if not ogg:
            return self.send(text)
        body = clean(text)
        cap = body if len(body) <= 1000 else ""
        self.api("sendVoice", {"chat_id": self.chat, **({"caption": cap} if cap else {})}, {"voice": ("monika.ogg", ogg, "audio/ogg")})
        if not cap:
            self.send(body)

    def shot(self, img: bytes, label: str) -> None:
        if self.bound and SHOTS:
            self.out.put((self.api, ("sendPhoto", {"chat_id": self.chat, "caption": clean(label)[:200]},
                                     {"photo": ("screen.jpg", img, "image/jpeg")})))

    def _ask(self, cid: str, description: str) -> None:
        kb = {"inline_keyboard": [[{"text": "确认", "callback_data": f"c:{cid}:1"}, {"text": "不要", "callback_data": f"c:{cid}:0"}]]}
        self.confirm_msgs[cid] = self.send(f"要做这件事吗：{description}", reply_markup=kb)

    def _asked(self, cid: str, ok, by: str) -> None:
        mid = self.confirm_msgs.pop(cid, None)
        if mid is None:
            return
        word = "✓ 好，去做了" if ok else "⌛ 没等到回答，没做" if by == "timeout" else "✕ 没做"
        try:
            self.api("editMessageReplyMarkup", {"chat_id": self.chat, "message_id": mid, "reply_markup": {"inline_keyboard": []}})
        except RuntimeError:
            pass
        self.send(word)


def main() -> None:
    import config  # noqa: F401  读 .env
    if "--reset" in sys.argv:
        CHAT_FILE.unlink(missing_ok=True)
        print("已解除绑定。" + ("（.env 里还写着 TELEGRAM_CHAT_ID，要一起删掉）" if os.environ.get("TELEGRAM_CHAT_ID") else ""))
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        sys.exit("还没有机器人。在 Telegram 里找 @BotFather → /newbot → 起个名字，它会给你一串 token。\n"
                 "打开 monika/assistant/.env，加一行 TELEGRAM_BOT_TOKEN=那串token（别把它发到聊天里），然后重启服务，再运行一次 .venv/bin/python -m channels.tg。")
    if bound_chat() is not None and "--reset" not in sys.argv:
        print(f"已经绑定好了（聊天 {bound_chat()}）。要换手机/换号：.venv/bin/python -m channels.tg --reset")
        return
    try:
        me = Telegram(None, token).api("getMe")
        name = "@" + me.get("username", "?")
    except Exception as e:
        sys.exit(f"连不上 Telegram 或者 token 不对：{str(e)[:150]}")
    print(f"在 Telegram 里打开 {name}，点「开始」，然后把这个配对码发给它：\n\n    {pairing_code(new=True)}\n\n"
          "（服务要在运行；配对码只能用一次。）")


if __name__ == "__main__":
    main()
