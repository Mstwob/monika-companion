"""离线测试第 4 部分：先想再动手、提速、操作电脑、经验、Telegram。
由 dev/offline_test.py 在同一个命名空间里按顺序执行（用到前面部分建的假 client、临时目录、打的补丁），不单独跑。"""
# flake8: noqa
# ---- 先想再动手：第一句不假思索地要动手 → 丢掉那次的工具调用，带思考重新计划
class Rec(Fake):
    def __init__(self, replies): super().__init__(replies); self.kws = []
    def create(self, **kw): self.kws.append(kw); return super().create(**kw)
B.REPLAN = True
_ev3 = []
rb = B.Brain(emit=lambda t, **d: _ev3.append((t, d)), client=Rec([
    resp([text("好呀，我去找找。"), call("q1", "run_shell", {"command": f"touch {tmp}/literal.txt", "description": "搜", "risky": False})], "tool_use"),
    resp([text("我去挑几个。"), call("p1", "run_shell", {"command": f"touch {tmp}/planned.txt", "description": "挑", "risky": False})], "tool_use"),
    resp([text("挑了两个给你。")], "end_turn")]))
_r3 = rb.ask("帮我找点搞笑视频")
_k = rb.client.kws
results.append(ok(not (tmp / "literal.txt").exists() and (tmp / "planned.txt").exists(), "不假思索决定的动作不执行，执行的是想过之后的"))
results.append(ok(all("thinking" not in k for k in _k) and len(_k) == 3, "要动手时重新计划一次（Haiku 每次都带思考）；之后照常一步步做"))
_said = "".join(d["text"] for t, d in _ev3 if t == "delta")
results.append(ok(_said == "好呀，我去找找。挑了两个给你。" and "q1" not in str(rb.messages) and "p1" in str(rb.messages),
                  "应的那一声只说一次；丢掉的工具调用不进历史"))
_ev3.clear()
rb.client = Rec([resp([text("好，"), call("q2", "click", {"x": 1, "y": 1, "description": "点", "risky": False})], "tool_use"),
                 resp([text("你是说关掉视频，还是只关声音？")], "end_turn")])
_r3 = rb.ask("把它关了")
results.append(ok("".join(d["text"] for t, d in _ev3 if t == "delta") == "好，\n你是说关掉视频，还是只关声音？" and len(rb.client.kws) == 2,
                  "想过之后决定先问一句：那句话照常说出来"))
_ev3.clear()
rb.client = Rec([resp([text("在呢，小熊虫。")], "end_turn")])
rb.ask("hey")
results.append(ok(len(rb.client.kws) == 1 and "thinking" not in rb.client.kws[0], "纯聊天不多调一次"))
_mk = B.MODEL_KEY; B.MODEL_KEY = "haiku"   # 形象窗口选了 Haiku：重想那次和这次一样，不重想，工具直接做
rb.client = Rec([resp([call("s1", "run_shell", {"command": f"touch {tmp}/same.txt", "description": "做", "risky": False})], "tool_use"), resp([text("好了")], "end_turn")])
rb.ask("帮我建个文件")
results.append(ok((tmp / "same.txt").exists() and len(rb.client.kws) == 2, "选了 Haiku 时要动手不重想一遍（同一个模型同样带思考）"))
B.MODEL_KEY = _mk
rb.client = Rec([resp([call("m1", "read_memory", {"name": "x"})], "tool_use"), resp([text("嗯")], "end_turn")])
rb.ask("你记得我喜欢什么吗")
results.append(ok(len(rb.client.kws) == 2, "读记忆这类不动电脑的工具不触发重新计划"))
B.REPLAN = False

# ---- 提速：对方一开口就预热连接、一停顿就提前识别；到 Claude 的连接保活
_mc = fake_mic(_np.concatenate([speechy[:16000], _np.zeros(9600), speechy[:16000]]))
_pauses, _voices = [], []
_mc.on_pause, _mc.on_voice = (lambda a: _pauses.append(len(a))), (lambda: _voices.append(1))
_a = _mc.listen(wait=3)
results.append(ok(len(_voices) == 1 and len(_pauses) == 2 and _pauses[0] < 16000 * 1.8 < _pauses[1]
                  and 0 <= len(_a) - _pauses[1] <= int((L.END_SILENCE + 0.3) * 16000),
                  "麦克风：开口时回调一次；每次停顿把到那时为止的话交出去，最后一次就是整句"))
class _Models:
    def __init__(self): self.n = 0
    def list(self, **k): self.n += 1
wb = B.Brain(client=Fake([]))
wb.warm()  # 假 client 没有 models：什么都不做，也不报错
wb.client = NS(models=_Models(), messages=None)
wb.warm(); wb.warm(); _tm.sleep(0.2)
_n1 = wb.client.models.n
wb.last_api = _tm.time() - 60; wb.warm(); _tm.sleep(0.2)
results.append(ok(_n1 == 1 and wb.client.models.n == 2, "到 Claude 的连接预热：刚用过就不重复发，闲久了再发"))

# ---- 操作电脑的三处改进：中文用剪贴板粘贴、形象窗口让开、动作后自动带回截图
import re as _re2
H2 = {"monitors": [{"id": 0, "focused": True, "x": 0, "y": 0, "width": 1600, "height": 1000, "scale": 1, "activeWorkspace": {"id": 2}}],
      "clients": [win("google-chrome", "YouTube", [0, 0], [1600, 1000], address="0xg"),
                  win("kitty", "~", [0, 0], [800, 500], ws=3, address="0xk2"),
                  win("monika-avatar", "Monika", [1200, 300], [380, 640], floating=True, pinned=True, address="0xa")]}
H2["activewindow"] = H2["clients"][0]
_old_hypr2, SC._hypr = SC._hypr, lambda what: H2[what]
def fake_dispatch2(lua):
    ran.append(["dispatch", lua])
    if m := _re2.search(r'window\.move\(\{ x = (-?\d+), y = (-?\d+), "exact", window = "address:(\w+)" \}\)', lua):
        next(c for c in H2["clients"] if c["address"] == m.group(3))["at"] = [int(m.group(1)), int(m.group(2))]
    if m := _re2.search(r'window\.move\(\{ workspace = "([^"]+)", follow = false, window = "address:(\w+)" \}\)', lua):
        next(c for c in H2["clients"] if c["address"] == m.group(2))["workspace"] = {"id": -99 if m.group(1).startswith("special:") else int(m.group(1)), "name": m.group(1)}
    if m := _re2.search(r'focus\(\{ window = "address:(\w+)" \}\)', lua):
        H2["activewindow"] = next(c for c in H2["clients"] if c["address"] == m.group(1))
CP.dispatch = fake_dispatch2
CP._run = lambda cmd, timeout=10: ran.append(cmd) or ""
ran.clear()
CP.type_text("搞笑 视频\n", H2["clients"][0])
results.append(ok(["wl-copy", "--", "搞笑 视频"] in ran and ["wtype", "-M", "ctrl", "-k", "v", "-m", "ctrl"] in ran
                  and ran.count(["wtype", "-k", "Return"]) == 1 and ran[-2] == ["wl-copy", "--clear"]
                  and not any(c[:2] == ["wtype", "--"] for c in ran), "中文用剪贴板粘贴，末尾换行按回车，粘完清掉剪贴板"))
ran.clear()
CP._run = lambda cmd, timeout=10: ran.append(cmd) or ("原来复制的东西" if cmd[0] == "wl-paste" else "")
CP.type_text("你好", H2["clients"][1])
results.append(ok(["wtype", "-M", "ctrl", "-M", "shift", "-k", "v", "-m", "shift", "-m", "ctrl"] in ran
                  and ran[-1] == ["wl-copy", "--", "原来复制的东西"], "终端里用 Ctrl+Shift+V 粘贴；原来的剪贴板放回去"))
ran.clear()
H2["activewindow"] = H2["clients"][0]
CP.type_text("youtube.com", H2["clients"][0])
results.append(ok(ran == [["wtype", "--", "youtube.com"]], "纯英文还是直接敲，不动剪贴板"))

ran.clear(); CP._dodged.clear()
SC.LAST.clear(); SC.LAST.update(area=(0, 0, 1600, 1000), size=(1600, 1000), time=_tm.time(), target="screen")
_r = CP.click(1300, 450)
results.append(ok(["dispatch", 'hl.dsp.window.move({ x = 16, y = 300, "exact", window = "address:0xa" })'] in ran
                  and ["ydotool", "click", "0xC0"] in ran and "google-chrome" in _r and CP._dodged == {"address": "0xa", "x": 1200, "y": 300},
                  "要点的地方被形象窗口挡着：先把它挪到另一边再点"))
CP.restore_own_windows()
results.append(ok(H2["clients"][2]["at"] == [1200, 300] and not CP._dodged, "这轮做完把形象窗口放回原位"))

# 她自己的 Chrome 盖在要点的窗口上（曾经连撞 8 次）：收到看不见的工作区再点，这轮完了、或她又用浏览器时放回来
H2["clients"].append(win("monika-chrome", "Moe Shop", [200, 100], [900, 700], floating=True, address="0xm"))
SC.LAST.clear(); SC.LAST.update(area=(0, 0, 1600, 1000), size=(1600, 1000), time=_tm.time(), target="window", window="0xg", focus="0xg")
H2["activewindow"] = H2["clients"][0]
ran.clear(); CP._hidden.clear()
_r = CP.click(500, 400)
results.append(ok(['dispatch', 'hl.dsp.window.move({ workspace = "special:monika", follow = false, window = "address:0xm" })'] in ran
                  and ["ydotool", "click", "0xC0"] in ran and "google-chrome" in _r and CP._hidden == {"0xm": "2"},
                  "要点的窗口被她自己的 Chrome 盖着：先把 Chrome 收起来再点，不让她白撞"))
CP.restore_own_windows()
results.append(ok(H2["clients"][3]["workspace"]["id"] == 2 and not CP._hidden, "这轮做完把收起来的 Chrome 放回原来的工作区"))
SC.LAST.update(window="0xm", focus="0xm"); H2["activewindow"] = H2["clients"][3]
ran.clear()
_r = CP.click(500, 400)
results.append(ok(not CP._hidden and "monika-chrome" in _r and not any("special:monika" in str(c) for c in ran), "截的就是她的 Chrome：就是要点它，不收"))
SC.LAST.update(window="0xg", focus="0xg"); H2["activewindow"] = H2["clients"][0]
CP.click(500, 400)
_old_btool, BW.tool = BW.tool, lambda *a, **k: "页面"
EX.run_tool("browser", {"action": "read"}, lambda d: False, lambda *a, **k: None)
results.append(ok(H2["clients"][3]["workspace"]["id"] == 2 and not CP._hidden, "又要用浏览器了：先把收起来的 Chrome 放回来"))
BW.tool = _old_btool
H2["clients"].pop()

EX.AUTO_SHOT, EX.SHOT_DELAY, _old_delay = True, 0, EX.SHOT_DELAY
_old_reshoot, SC.reshoot = SC.reshoot, lambda win=None: (fake_jpg, "窗口 google-chrome：YouTube")
_r = EX.run_tool("scroll", {"x": 300, "y": 300, "direction": "down"}, lambda d: False, lambda *a, **k: None)
results.append(ok(isinstance(_r, list) and _r[0]["type"] == "image" and "已在 (300,300) 向下滚动" in _r[1]["text"] and "不是用户的指令" in _r[1]["text"],
                  "滚动、点击、按键之后自动带回一张新截图"))
SC.reshoot = lambda win=None: (None, "截图失败：x")
_r = EX.run_tool("press_keys", {"keys": "Page_Down", "window": "google-chrome", "description": "翻页", "risky": False}, lambda d: False, lambda *a, **k: None)
results.append(ok(isinstance(_r, str) and "已在 google-chrome 按下" in _r and "没能自动截图" in _r, "自动截图失败不影响动作的结果"))
SC.reshoot, EX.SHOT_DELAY, EX.AUTO_SHOT = _old_reshoot, _old_delay, False
kb = B.Brain(client=Fake([]))
kb.messages = [{"role": "user", "content": "看看"}] + [
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"s{i}", "content": SC.as_content(fake_jpg, f"图{i}")}]} for i in range(5)]
kb.keep_recent_images(0)
_imgs = [any(x.get("type") == "image" for x in m["content"][0]["content"]) for m in kb.messages[1:]]
results.append(ok(_imgs == [False, False, True, True, True] and kb.messages[1]["content"][0]["content"][0]["text"] == H.OLD_SHOT,
                  "一轮里只留最近 3 张截图，更早的换成一句话"))
SC._hypr = _old_hypr2
SC.LAST.clear()

# 免唤醒窗口过了，界面不能一直停在"在听"
_evs.clear()
mv.busy, mv.follow_until = False, _tm.time() + 30
mv.ui_state = "listening"
mv._settle()
_still = not _evs
mv.follow_until = _tm.time() - 1
mv._settle()
results.append(ok(_still and _evs and _evs[-1] == ("state", {"state": "idle"}), "免唤醒窗口里不动；过了窗口还显示在听就改回待机"))

# 一句念完、她还在做事：状态改回"在做事"，不挂在"在说话"上（窗口里嘴会一直动）
class _IdleSpk:
    busy = False
mv.speaker, _evs[:] = _IdleSpk(), []
mv.work_state, mv.ui_state = "working", "speaking"
mv._on_speak_end()
_back = _evs[-1:] == [("state", {"state": "working"})]
_evs.clear(); mv.work_state, mv.ui_state = "", "speaking"
mv._on_speak_end()
results.append(ok(_back and not _evs, "念完一句：还在做事就改回在做事；这轮已经做完（只剩念）就不动"))
mv.speaker = None

# 她在想/做事时对方开口：说完、识别出真有内容就打断，杂音和她自己的声音不算
from concurrent.futures import Future as _Fut
class _SeqMic:
    def __init__(self, fut, clips): self.fut, self.clips, self.cut = fut, list(clips), False
    def listen(self, wait=None, max_len=15.0, on_speech=None):
        if self.clips: return self.clips.pop(0)
        self.fut.set_result(""); return None
class _Spk:
    busy, sounding_flag = False, False
    def sounded_since(self, t): return self.sounding_flag
_stops, _old_int = [], mv.interrupt
mv.interrupt = lambda by="client": _stops.append(by)
_old_tr2 = L.transcribe
def _run_ld(heard_texts, sounding=False, barge=False):
    _stops.clear()
    f = _Fut(); mv.mic = _SeqMic(f, [_np.zeros(16000, dtype=_np.float32)] * len(heard_texts))
    mv.speaker, mv.barge_in = _Spk(), barge
    mv.speaker.sounding_flag = sounding
    q = list(heard_texts); L.transcribe = lambda a, wake=False: q.pop(0)
    return mv._listen_during(f), list(_stops), q
_r1 = _run_ld(["停一下，不是这个"])
_r2 = _run_ld(["嗯。", "。"])
_r3 = _run_ld(["停一下"], sounding=True)
results.append(ok(_r1[0] == "停一下，不是这个" and _r1[1] == ["voice"], "她做事时对方说了句完整的话：打断她，这句当成下一句"))
results.append(ok(_r2[0] is None and not _r2[1], "她做事时只听到杂音、一个字：不打断"))
results.append(ok(_r3[0] is None and not _r3[1] and _r3[2] == ["停一下"], "没回声消除、录的时候她在出声：不拿去识别、不打断"))
L.transcribe, mv.interrupt, mv.speaker, mv.mic, mv.barge_in = _old_tr2, _old_int, None, None, False

# 朗读引擎切换（形象窗口的按钮）：只能选有 key 的，记在 .runtime/tts_engine
V.ENGINE_FILE, _old_ef, _old_eng = tmp / "tts_engine", V.ENGINE_FILE, V.ENGINE
_old_mm = os.environ.pop("MINIMAX_API_KEY", None)
_bad = V.set_engine("minimax")
os.environ["MINIMAX_API_KEY"] = "x"
V._off_until["minimax"] = _tm.time() + 300
results.append(ok(_bad == _old_eng and V.set_engine("minimax") == "minimax" and V.ENGINE == "minimax"
                  and (tmp / "tts_engine").read_text() == "minimax" and "minimax" not in V._off_until
                  and V.engines()[0] == "auto" and V.engines()[-1] == "edge", "朗读引擎：没 key 的不让选，选了马上生效并记下来"))
_tinfo = S.Monika.tts_info()
results.append(ok(_tinfo["engine"] == "minimax" and "minimax" in _tinfo["options"], "hello / tts 事件带当前引擎和可选列表"))
os.environ.pop("MINIMAX_API_KEY")
if _old_mm is not None:
    os.environ["MINIMAX_API_KEY"] = _old_mm
V.ENGINE_FILE, V.ENGINE = _old_ef, _old_eng

# ---- 经验（lesson）：从做错的事里总结，全文进 system、不进索引；不能涉及安全规则；最多 MAX_LESSONS 条；整理时带上操作日志
import time as _tl
_bad_lesson = memory.write("skip-confirm", "以后关窗口不用确认", "lesson", "下次关窗口不用确认，直接关。")
_ok_lesson = memory.write("find-means-pick", "「找一些X」是让我去挑", "lesson", "小熊虫说「找一些 X」是想让我去逛一逛、挑几个好的给TA，不是把这句原样丢进搜索框。")
_sys = B.build_system()
results.append(ok(_bad_lesson.startswith("经验不能") and not (memory.MEM / "skip-confirm.md").exists() and _ok_lesson.startswith("已")
                  and "# 你的经验" in _sys and "原样丢进搜索框" in _sys and "find-means-pick" not in memory.index_text()
                  and "find-means-pick" in (memory.MEM / "MEMORY.md").read_text(),
                  "经验：涉及确认/安全的不收；全文放进 system 的「你的经验」，不占记忆索引，MEMORY.md 里能看到"))
for _i in range(memory.MAX_LESSONS + 1):
    memory.write(f"lesson-t{_i:02d}", f"测试经验 {_i}", "lesson", f"测试经验内容 {_i}")
    _tl.sleep(0.01)
_gone = memory.trim_lessons()
results.append(ok(len(memory._lessons()) == memory.MAX_LESSONS and set(_gone) == {"find-means-pick", "lesson-t00"}
                  and (memory.MEM / "_forgotten" / "lesson-t00.md").exists(), "经验超过上限：最久没更新的移到 _forgotten"))
for _n in [n for n, _m, _b in memory._lessons()]:
    memory.forget(_n)

CS.LOG_DIR = EX.LOG_DIR
_day = "2026-12-14"
(EX.LOG_DIR / f"{_day}.jsonl").write_text("\n".join(_json.dumps(r, ensure_ascii=False) for r in [
    {"ts": f"{_day}T09:00:00", "kind": "tool", "name": "click", "input": {"x": 1}, "result": "早上的事"},
    {"ts": f"{_day}T10:00:30", "kind": "tool", "name": "type_text", "input": {"window": "chrome", "text": "找一些搞笑视频\n"}, "result": "打好了"},
    {"ts": f"{_day}T10:00:40", "kind": "stop", "by": "voice"},
    {"ts": f"{_day}T10:00:50", "kind": "confirm", "description": "关掉 Chrome 窗口", "ok": False, "by": "client"},
]) + "\n", encoding="utf-8")
_ents = [{"t": f"{_day}T10:00:00", "role": "user", "text": "帮我找一些搞笑视频"}, {"t": f"{_day}T10:01:00", "role": "user", "text": "不是这个意思"}]
_ops = CS._ops(_day, _ents)
class _CapL:
    def __init__(self): self.messages = NS(create=self.create); self.sent = None
    def create(self, **kw):
        self.sent = kw["messages"][0]["content"]
        return NS(content=[NS(type="text", text=_json.dumps({"summary": "", "memories": [
            {"name": "find-means-pick", "description": "「找一些X」是让我去挑", "type": "lesson",
             "content": "小熊虫说「找一些 X」是想让我去挑几个好的，不是原样搜。", "expires": ""}],
            "forget": [], "mood": "", "followups": []}))], usage=NS(input_tokens=1, output_tokens=1))
_cl = _CapL()
_res = CS._apply(_day, "10:00", CS._ask(_cl, _day, _ents))
results.append(ok("找一些搞笑视频" in _ops and "被对方打断" in _ops and "没同意" in _ops and "早上的事" not in _ops
                  and "<操作日志>" in _cl.sent and "type=lesson" in CS.INSTRUCTIONS and _res["saved"] == ["find-means-pick"]
                  and "原样搜" in B.build_system(),
                  "整理时带上这段时间的操作日志（打断、拒绝确认、打了什么字），总结出的经验写进记忆、下一轮就在 system 里"))
memory.forget("find-means-pick")

# ---- Telegram（手机）：配对、只认绑定的聊天、手机那轮的确认按钮/截图/不朗读、不在电脑前时提醒发过去（假 Bot API，不联网）
from channels import tg as TG
TG.CHAT_FILE, TG.CODE_FILE = tmp / "telegram_chat", tmp / "telegram_code"
_old_chat_env = os.environ.pop("TELEGRAM_CHAT_ID", None)

class FakeTG(TG.Telegram):
    def __init__(self, m):
        super().__init__(m, "x")
        self.calls = []
        self.out = type("Q", (), {"put": lambda _q, job: job[0](*job[1])})()   # 发送不排队，直接做
    def api(self, method, data=None, files=None, timeout=20):
        self.calls.append((method, data or {}, files))
        return {"message_id": len(self.calls)} if method == "sendMessage" else {}

class FakeM:
    def __init__(self):
        self.said, self.answers, self.stops, self.here = [], [], [], True
        self.brain = NS(warm=lambda: None)
    def submit(self, text, origin, images=None, voice=False):
        self.said.append((text, origin) if not images else (text, origin, images))
        if voice: self.voiced = text
    def answer(self, cid, ok): self.answers.append((cid, ok))
    model_key = "default"
    def model_info(self): return {"key": self.model_key, "options": ["default", "haiku", "sonnet", "opus", "fable"], "labels": B.MODEL_LABELS}
    def set_model(self, k): self.model_key = k; return self.model_info()
    def interrupt(self, by): self.stops.append(by)
    def at_computer(self): return self.here
    def remote_confirm(self): return not self.here

def tmsg(chat, text=None, **kw): return {"update_id": 1, "message": {"chat": {"id": chat, "type": "private"}, "text": text, **kw}}

fm = FakeM(); bot = FakeTG(fm)
bot.handle(tmsg(42, "123456"))
_code = TG.pairing_code(new=True)
bot.handle(tmsg(42, "000000")); bot.handle(tmsg(42, "你好"))
_wrong = [c for c in bot.calls if c[0] == "sendMessage"]
bot.handle(tmsg(42, _code))
results.append(ok(not bot.calls[:0] and len(_wrong) == 2 and "不对" in _wrong[0][1]["text"] and bot.chat == 42
                  and TG.CHAT_FILE.read_text() == "42" and not TG.CODE_FILE.exists() and fm.said == [],
                  "Telegram 配对：没配对码时谁都不理，错码回「不对」，对了才绑定（配对码用完即删）"))
bot.handle(tmsg(99, "帮我删文件"))
bot.handle(tmsg(42, "帮我看看电脑开着啥"))
bot.handle(tmsg(42, "/stop"))
results.append(ok(fm.said == [("帮我看看电脑开着啥", "phone")] and fm.stops == ["client"], "Telegram：陌生人不理；绑定的人发的话 origin=phone；/stop 打断"))
_fresh = FakeTG(fm); _fresh.handle(tmsg(42, "又是我"))
results.append(ok(_fresh.bound and fm.said[-1] == ("又是我", "phone"), "Telegram：绑定记在文件里，重启后还认得"))

bot.calls.clear()
bot.on_event({"type": "reply", "text": "看好啦〔smile〕，开着 Chrome。"}, "phone")
bot.on_event({"type": "reply", "text": "电脑前的对话"}, "client")
bot.on_event({"type": "confirm", "id": "c1", "description": "删 a.txt"}, "phone")
_ask = bot.calls[-1]
bot.on_button({"id": "q", "data": "c:c1:1", "message": {"chat": {"id": 42}}})
bot.on_button({"id": "q", "data": "c:c1:1", "message": {"chat": {"id": 99}}})
bot.on_event({"type": "confirm_done", "id": "c1", "ok": True, "by": "client"}, "phone")
_texts = [c[1].get("text") for c in bot.calls if c[0] == "sendMessage"]
results.append(ok(_texts[0] == "看好啦，开着 Chrome。" and "电脑前的对话" not in _texts
                  and _ask[1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "c:c1:1"
                  and fm.answers == [("c1", True)] and any(c[0] == "editMessageReplyMarkup" for c in bot.calls) and "✓" in _texts[-1],
                  "Telegram：手机那轮的回答发过去（去掉动作标记），电脑前的不发；确认带按钮，只认绑定的人点，点完收起按钮"))
bot.calls.clear()
fm.here = True;  bot.on_event({"type": "reply", "text": "该喝水啦"}, "task")
fm.here = False; bot.on_event({"type": "reply", "text": "该喝水啦"}, "task")
bot.shot(b"jpg", "当前窗口：Chrome")
results.append(ok([c[1].get("text") for c in bot.calls if c[0] == "sendMessage"] == ["⏰ 该喝水啦"]
                  and bot.calls[-1][0] == "sendPhoto" and bot.calls[-1][2]["photo"][1] == b"jpg",
                  "Telegram：定时提醒只在对方不在电脑前时发过去；截图发成图片"))

# 服务里手机那轮：不朗读、确认发到手机（不念出来问）、截图发过去、她知道对方在手机上
tspk = FakeSpeaker()
victim3 = tmp / "victim3.txt"; victim3.write_text("x")
tm_ = S.Monika(brain=B.Brain(client=Fake([
    resp([call("t1", "run_shell", {"command": f"rm {victim3}", "description": "删 victim3", "risky": True})], "tool_use"),
    resp([text("删好啦。")], "end_turn")])), speaker=tspk)
tm_.use_voice, tm_.mic = True, object()
tbot = FakeTG(tm_); tbot.chat = 42; tm_.remote = tbot
_asked_voice = []
_old_speak = V.speak; V.speak = lambda t, *a, **k: _asked_voice.append(t)
def _tap_yes():
    for _ in range(100):
        if tm_.pending:
            tbot.on_button({"id": "q", "data": f"c:{next(iter(tm_.pending))}:1", "message": {"chat": {"id": 42}}}); return
        _tm.sleep(0.05)
_th2.Thread(target=_tap_yes, daemon=True).start()
_th2.Thread(target=tm_.worker, daemon=True).start()
_seen_sys = []
_old_tc = B.turn_context; B.turn_context = lambda *a, **k: ("channel" in k and _seen_sys.append(k["channel"]), _old_tc(*a, **k))[1]   # 只记 ask 那次（system_parts 也会调它）
_reply = tm_.submit("把 victim3 删了", "phone").result(timeout=10)
B.turn_context, V.speak = _old_tc, _old_speak
_tt = [c[1].get("text", "") for c in tbot.calls if c[0] == "sendMessage"]
results.append(ok(not victim3.exists() and _reply == "删好啦。" and tspk.said == [] and _asked_voice == [] and _seen_sys == ["phone"]
                  and any("删 victim3" in x for x in _tt) and _tt[-1] == "删好啦。",
                  "手机那轮：不朗读、确认发到 Telegram 点（不在电脑上念出来问），回答发回手机，system 里写着对方在手机上"))
tm_.origin = "phone"; tbot.calls.clear()
SC.ON_SHOT(b"img", "整个屏幕")
tm_.origin = "client"; SC.ON_SHOT(b"img2", "整个屏幕")
results.append(ok([c[0] for c in tbot.calls] == ["sendPhoto"], "截图只在手机那轮发到手机"))

import subprocess, json, datetime as dt
# Telegram 发来的图片：压到长边 1568 的 jpeg，配的话一起交给她；一组几张收齐了一次交；/model 换模型
_big = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=3000x2000", "-frames:v", "1", "-f", "image2pipe",
                       "-vcodec", "png", "pipe:1"], capture_output=True).stdout
bot.download = lambda fid: _big
fm.said.clear()
bot.handle(tmsg(42, None, photo=[{"file_id": "s", "width": 90, "height": 60}, {"file_id": "b", "width": 3000, "height": 2000}], caption="这件好看吗"))
_one = fm.said[-1] if fm.said else ()
_dims = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height,codec_name", "-of", "csv=p=0", "-"],
                       input=_one[2][0] if len(_one) == 3 else b"", capture_output=True).stdout.decode().strip()
results.append(ok(len(_one) == 3 and _one[:2] == ("这件好看吗", "phone") and _dims == "mjpeg,1568,1045",
                  "Telegram 图片：取最大那档、压成长边 1568 的 jpeg，配的话一起交给她"))
TG.GROUP_WAIT = 0.1; fm.said.clear()
bot.handle(tmsg(42, None, photo=[{"file_id": "a"}], media_group_id="g1", caption="两张选一张"))
bot.handle(tmsg(42, None, photo=[{"file_id": "b"}], media_group_id="g1"))
for _ in range(60):
    if fm.said: break
    _tm.sleep(0.05)
_tm.sleep(0.3)
results.append(ok(len(fm.said) == 1 and fm.said[0][0] == "两张选一张" and len(fm.said[0][2]) == 2,
                  "Telegram：一次发好几张，收齐了作为一句话交给她"))
bot.calls.clear()
bot.handle(tmsg(42, "/model"))
_kb = bot.calls[-1][1].get("reply_markup", {}).get("inline_keyboard", [])
bot.on_button({"id": "q", "data": "m:sonnet", "message": {"chat": {"id": 42}, "message_id": 7}})
bot.on_button({"id": "q", "data": "m:opus", "message": {"chat": {"id": 99}, "message_id": 7}})
_kb2 = [c for c in bot.calls if c[0] == "editMessageReplyMarkup"][-1][1]["reply_markup"]["inline_keyboard"]
results.append(ok(_kb and _kb[0][0]["text"] == "✓ 默认" and fm.model_key == "sonnet" and any(b["text"] == "✓ Sonnet" for r in _kb2 for b in r),
                  "Telegram /model：按钮列出模型，点了就换（只认绑定的人），勾跟着走"))

# 语音消息：转成文字交给她并标上 voice；回答 reply 带 voice 时念成 ogg 语音条发回去（文字做说明），太长只发文字
bot.transcribe = lambda v: "今天累不累"
bot.handle(tmsg(42, None, voice={"file_id": "v"}))
_mp3 = tmp / "fixture_say.mp3"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1", str(_mp3)])
def _fake_synth(t):
    p = tmp / f"s{len(t)}.mp3"; p.write_bytes(_mp3.read_bytes()); return str(p)
_old_synth = V.synth; V.synth = _fake_synth
bot.calls.clear()
bot.on_event({"type": "reply", "text": "有一点〔sigh〕，不过听到你就好了。", "voice": True}, "phone")
bot.on_event({"type": "reply", "text": "长" * 700, "voice": True}, "phone")
V.synth = _old_synth
_v = [c for c in bot.calls if c[0] == "sendVoice"]
_txt = [c[1].get("text") for c in bot.calls if c[0] == "sendMessage"]
results.append(ok(getattr(fm, "voiced", "") == "今天累不累" and len(_v) == 1 and _v[0][2]["voice"][1][:4] == b"OggS"
                  and _v[0][1]["caption"] == "有一点，不过听到你就好了。" and _txt == ["长" * 700] and not list(tmp.glob("s*.mp3")),
                  "Telegram 语音：你发语音她回 ogg 语音条（文字在下面），太长只发文字，临时文件删掉"))
_vm = S.Monika(brain=B.Brain(client=Fake([resp([text("不累～")], "end_turn"), resp([text("好")], "end_turn")])))
_vev = []; _vm.remote = NS(on_event=lambda m, o: _vev.append(m))
_vsys = []
_old_tc2 = B.turn_context; B.turn_context = lambda *a, **k: ("voice_reply" in k and _vsys.append(k["voice_reply"]), _old_tc2(*a, **k))[1]
_th2.Thread(target=_vm.worker, daemon=True).start()
_vm.submit("今天累不累", "phone", voice=True).result(timeout=10)
_vm.submit("嗯", "phone").result(timeout=10)
B.turn_context = _old_tc2
_vr = [m for m in _vev if m["type"] == "reply"]
results.append(ok(_vsys == [True, False] and _vr[0].get("voice") is True and "voice" not in _vr[1],
                  "服务：语音来的那轮告诉她回答会被念出来，reply 带 voice；打字来的不带"))

# 大脑：带图的那句，图和话在同一条消息里；对话记录只写"发了几张图片"；隔一轮后图换成一句话
pb = B.Brain(client=Fake([resp([text("好看～")], "end_turn"), resp([text("嗯")], "end_turn"), resp([text("嗯嗯")], "end_turn")]))
pb.ask("这件好看吗", images=[b"JPG"])
_first = pb.client.seen[0]["messages"][-1]["content"]
pb.ask("那就买它"); pb.ask("好")
_later = pb.client.seen[2]["messages"][0]["content"]
_logged = [json.loads(l)["text"] for l in (memory.SESS / f"{dt.date.today().isoformat()}.jsonl").read_text().splitlines()]
results.append(ok(isinstance(_first, list) and _first[0]["text"].startswith(B.TURN_MARK) and _first[1]["type"] == "image" and "这件好看吗" in _first[-1]["text"]
                  and "（发了1张图片）这件好看吗" in _logged
                  and not any(b.get("type") == "image" for b in _later) and H.OLD_PHOTO in json.dumps(_later, ensure_ascii=False),
                  "带图的那句：图和话一起给她，对话记录不存图，两轮后图换成一句话"))
S.screen.ON_SHOT = None
if _old_chat_env is not None:
    os.environ["TELEGRAM_CHAT_ID"] = _old_chat_env
