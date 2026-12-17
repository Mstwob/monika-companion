"""离线测试第 2 部分：后台服务、流式和打断、感知、她的状态、主动开口、模型分工、提醒。
由 dev/offline_test.py 在同一个命名空间里按顺序执行（用到前面部分建的假 client、临时目录、打的补丁），不单独跑。"""
# flake8: noqa
# ---- 7) 后台服务：真的起一个 WebSocket 服务（随机端口），用假 client 的大脑
import aiohttp
from aiohttp import web
import server as S
S.Monika.SPEAK_TYPED_FILE = tmp / "speak_typed"  # 不读形象窗口上真实的开关

async def server_tests():
    victim2 = tmp / "victim2.txt"; victim2.write_text("x")
    fake = Fake([
        resp([call("s1", "run_shell", {"command": f"rm {victim2}", "description": "删 victim2", "risky": True})], "tool_use"),
        resp([text("好，不删了")], "end_turn"),
        resp([call("s2", "run_shell", {"command": f"rm {victim2}", "description": "删 victim2", "risky": True})], "tool_use"),
        resp([text("删好了")], "end_turn"),
    ])
    m = S.Monika(brain=B.Brain(client=fake))
    runner = web.AppRunner(m.app("tok123")); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    url = f"http://127.0.0.1:{port}/ws"
    out = []
    async with aiohttp.ClientSession() as s:
        r1 = await s.get(url, headers={"X-Monika-Token": "tok123", "Origin": "https://evil.example"})
        r2 = await s.get(url, headers={"X-Monika-Token": "wrong"})
        out.append(ok(r1.status == 403, "浏览器 Origin 被拒（403）"))
        out.append(ok(r2.status == 401, "错误 token 被拒（401）"))

        ws = await s.ws_connect(url, headers={"X-Monika-Token": "tok123"})
        hello = await ws.receive_json(timeout=5)
        out.append(ok(hello["type"] == "hello" and hello["voice"] is False and "level" in hello["feeling"], "连上收到 hello（带着她现在的心情）"))

        async def run_turn(say, ok_answer):
            await ws.send_json({"type": "say", "text": say})
            seen = []
            while True:
                ev = await ws.receive_json(timeout=10)
                seen.append(ev)
                if ev["type"] == "confirm":
                    await ws.send_json({"type": "confirm", "id": ev["id"], "ok": ok_answer})
                if ev["type"] == "state" and ev["state"] == "idle":
                    return seen

        seen = await run_turn("删掉 victim2", False)
        kinds = [e["type"] for e in seen]
        out.append(ok(kinds[:2] == ["user", "state"] and "tool" in kinds and "confirm" in kinds and "reply" in kinds, "一轮的事件顺序：user→thinking→tool→confirm→reply→idle"))
        done = next(e for e in seen if e["type"] == "confirm_done")
        out.append(ok(done["ok"] is False and done["by"] == "client" and victim2.exists(), "客户端拒绝 → 不执行，文件还在"))
        seen = await run_turn("还是删吧", True)
        out.append(ok(not victim2.exists() and any(e["type"] == "reply" and e["text"] == "删好了" for e in seen), "客户端同意 → 执行"))
        await ws.close()
    await asyncio.sleep(0.1)
    # 没有任何客户端连着、又不是语音这一轮：没人可问 → 不执行
    m.origin = "client"
    out.append(ok(m.confirm("测试") is False, "没人可问时风险操作默认不执行"))
    await runner.cleanup()

    # cli.py：服务断开时自己退出，不用再按回车
    m2 = S.Monika(brain=B.Brain(client=Fake([])))
    runner = web.AppRunner(m2.app(S.load_token())); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    cli = await asyncio.create_subprocess_exec(sys.executable, "-u", str(ASSIST / "cli.py"), "--port", str(port),
                                               stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    first = await asyncio.wait_for(cli.stdout.readline(), 10)
    # 另开一个 cli，按 Ctrl+C（SIGINT）应该一次就退出
    import signal
    cli2 = await asyncio.create_subprocess_exec(sys.executable, "-u", str(ASSIST / "cli.py"), "--port", str(port),
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    await asyncio.wait_for(cli2.stdout.readline(), 10)
    cli2.send_signal(signal.SIGINT)
    try:
        await asyncio.wait_for(cli2.wait(), 5); ctrl_c = True
    except asyncio.TimeoutError:
        cli2.kill(); ctrl_c = False
    out.append(ok(ctrl_c, "cli 按一次 Ctrl+C 就退出"))
    t0 = asyncio.get_running_loop().time()
    await runner.cleanup()
    out.append(ok(asyncio.get_running_loop().time() - t0 < 3, "有客户端连着时服务也能马上停"))
    try:
        await asyncio.wait_for(cli.wait(), 5)
        exited = True
    except asyncio.TimeoutError:
        cli.kill(); exited = False
    out.append(ok("已连上" in first.decode() and exited, "服务断开后 cli 自己退出"))
    return out

results += asyncio.run(server_tests())

# ---- 8) 流式 + 打断
import threading, time as _t

def ev_text(t): return NS(type="content_block_delta", delta=NS(type="text_delta", text=t))

class StreamFake:
    """有 stream() 的假 client：每次调用按脚本吐出若干文字片段（每片之间可以停一下），最后给完整响应。"""
    def __init__(self, script, gap=0.0): self.script, self.gap, self.calls = list(script), gap, 0
    @property
    def messages(self): return self
    def stream(self, **kw):
        pieces, final = self.script.pop(0)
        outer = self
        class S:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def __iter__(s):
                for t in pieces:
                    _t.sleep(outer.gap); yield ev_text(t)
            def get_final_message(s): return final
        self.calls += 1
        return S()

# 8a) 流式片段按顺序发 delta，回答完整
evs = []
b2 = B.Brain(emit=lambda t, **d: evs.append((t, d)), client=StreamFake([(["你好", "呀。", "我在"], resp([text("你好呀。我在")], "end_turn"))]))
r = b2.ask("在吗")
results.append(ok(r == "你好呀。我在" and [d["text"] for t, d in evs if t == "delta"] == ["你好", "呀。", "我在"]
                  and ("message_end", {}) in evs, "流式：delta 按顺序发出，回答完整"))

# 8b) 生成到一半被打断：留下已说的部分 + （被打断了），下一轮照常
b3 = B.Brain(client=StreamFake([(["第一句。", "第二句。", "第三句。", "第四句。"], resp([text("不该用到")], "end_turn")),
                                (["好的。"], resp([text("好的。")], "end_turn"))], gap=0.15))
threading.Timer(0.35, b3.interrupt).start()
r = b3.ask("讲个长的")
last = b3.messages[-1]
results.append(ok(r.startswith("第一句。") and "第四句" not in r and last["role"] == "assistant"
                  and last["content"].endswith("（被打断了）"), "流式中途打断：保留已说部分并标记被打断"))
r2 = b3.ask("算了")
roles = [m["role"] for m in b3.messages]
results.append(ok(r2 == "好的。" and all(x != y for x, y in zip(roles, roles[1:])), "打断后下一轮正常，历史 user/assistant 交替"))

# 8c) 确认时被打断：这个工具不执行，后面的工具也不执行，每个 tool_use 都有配对结果
victim3 = tmp / "victim3.txt"; victim3.write_text("x")
b4 = None
def confirm_then_interrupt(desc):
    b4.interrupt(); return False
b4 = B.Brain(confirm=confirm_then_interrupt, client=Fake([
    resp([call("i1", "run_shell", {"command": f"rm {victim3}", "description": "删", "risky": True}),
          call("i2", "run_shell", {"command": f"echo hi > {tmp}/should-not-exist.txt", "description": "写", "risky": False})], "tool_use"),
]))
b4.ask("删掉再写")
tool_results = next(m["content"] for m in b4.messages if m["role"] == "user" and isinstance(m["content"], list))
results.append(ok(victim3.exists() and not (tmp / "should-not-exist.txt").exists() and len(tool_results) == 2
                  and "打断" in tool_results[1]["content"] and b4.messages[-1]["role"] == "assistant",
                  "确认时打断：两个工具都没执行，tool_use 都有配对结果"))

# 8d) 服务：语音这轮按句朗读；stop 后不再朗读、排队清空；cli --stop 能打断
class FakeSpeaker:
    def __init__(self): self.said, self.stops, self.ev = [], 0, threading.Event()
    def say(self, t): self.said.append(t)
    def stop(self): self.stops += 1
    def wait(self, timeout=None): return True
    @property
    def busy(self): return False

async def stream_server_tests():
    out = []
    spk = FakeSpeaker()
    sf = StreamFake([(["好呀，", "我想想。", "今天天气", "不错！", "适合出门"], resp([text("x")], "end_turn"))])
    m = S.Monika(brain=B.Brain(client=sf), speaker=spk)
    runner = web.AppRunner(m.app(S.load_token())); await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
    port = site._server.sockets[0].getsockname()[1]
    await asyncio.get_running_loop().run_in_executor(None, lambda: m.submit("天气怎么样", "voice").result(5))
    out.append(ok(spk.said == ["好呀，我想想。", "今天天气不错！", "适合出门"], "语音这轮：流式文字按句送去朗读"))

    # 文字跟着声音走：开口前不推，念哪句推哪句，整段 reply 念完才发
    seen = []
    m.emit = lambda type, **d: seen.append((type, d.get("text")))
    class SlowSpeaker(FakeSpeaker):
        def wait(self, timeout=None):
            out.append(ok(not any(k in ("delta", "reply", "message_end") for k, _ in seen), "朗读轮：还没开口时不显示文字"))
            m._on_speak_start(self.said[0])
            out.append(ok([x for k, x in seen if k == "delta"] == self.said[:1], "开始念哪句才推哪句"))
            return True
    m.speaker = slow = SlowSpeaker()
    m.brain.client = StreamFake([(["第一句话。", "第二句话。"], resp([text("x")], "end_turn"))])
    await asyncio.get_running_loop().run_in_executor(None, lambda: m.submit("同步吗", "voice").result(5))
    kinds = [k for k, _ in seen if k in ("delta", "message_end", "reply")]
    out.append(ok(kinds == ["delta", "delta", "message_end", "reply"], "没放出声音的句子念完后补上，reply 最后发"))
    del m.emit
    m.speaker = spk

    # 慢慢生成的一轮 + 排队的一轮，中途 cli --stop
    spk.said.clear()
    m.brain.client = StreamFake([(["第一句。"] + ["很长很长。"] * 30, resp([text("x")], "end_turn"))], gap=0.1)
    f1 = m.submit("说个长的", "voice"); f2 = m.submit("排队的", "client")
    async with aiohttp.ClientSession() as s:
        ws = await s.ws_connect(f"http://127.0.0.1:{port}/ws", headers={"X-Monika-Token": S.load_token()})
        await ws.receive_json(timeout=5)  # hello
        await asyncio.sleep(0.5)
        proc = await asyncio.create_subprocess_exec(sys.executable, str(ASSIST / "cli.py"), "--port", str(port), "--stop")
        await asyncio.wait_for(proc.wait(), 10)
        kinds = []
        while True:
            ev = await ws.receive_json(timeout=10)
            kinds.append(ev["type"])
            if ev["type"] == "state" and ev["state"] == "idle":
                break
        await ws.close()
    await asyncio.get_running_loop().run_in_executor(None, lambda: f1.result(5))
    n_after = len(spk.said); await asyncio.sleep(0.5)
    out.append(ok("stopped" in kinds and "interrupted" in kinds and spk.stops >= 1, "cli --stop 打断：发出 stopped / interrupted，朗读被停"))
    out.append(ok(len(spk.said) < 30 and len(spk.said) == n_after, "打断后不再往朗读队列里塞句子"))
    out.append(ok(f2.done() and f2.result() == "" and sf.calls == 1, "打断时排队的那轮被取消"))
    await runner.cleanup()
    return out

results += asyncio.run(stream_server_tests())

# 8) 服务里的定时任务：到点放进队列、按 task 轮次跑、发桌面通知；超预算跳过
import threading as _th2
notes = []
S.notify = lambda t: notes.append(t)
TK.FILE.unlink(missing_ok=True); BG.LEDGER.unlink(missing_ok=True)
tb = B.Brain(client=Fake([resp([text("该喝水啦")], "end_turn")]))
m = S.Monika(brain=tb)
evs = []
m.emit = lambda t, **d: evs.append((t, d))
TK.add("提醒喝水", "once", at="2026-12-12 08:30", now=_dt(2026, 12, 12, 8, 0))
results.append(ok(m.check_tasks(_dt(2026, 12, 12, 8, 31)) == 1, "到点任务放进对话队列"))
_th2.Thread(target=m.worker, daemon=True).start()
deadline = _t.time() + 5
while not notes and _t.time() < deadline: _t.sleep(0.05)
results.append(ok(notes == ["该喝水啦"] and ("user", {"text": tb.messages[0]["content"], "origin": "task"}) in evs
                  and BG.today()["task"] > 0, "任务轮次 origin=task、花费记进任务额、回答发桌面通知"))
deadline = _t.time() + 3
while TK._load() and _t.time() < deadline: _t.sleep(0.05)
results.append(ok(TK._load() == [] and not TK._inflight, "一次性提醒说出口之后才从 tasks.json 里删"))
BG.TASK_BUDGET, old_tb = 1e-9, BG.TASK_BUDGET
TK.add("再提醒一次", "once", at="2026-12-12 09:00", now=_dt(2026, 12, 12, 8, 0))
results.append(ok(m.check_tasks(_dt(2026, 12, 12, 9, 1)) == 0 and any(t == "budget" for t, _ in evs) and len(notes) == 2,
                  "任务预算用完：任务跳过并通知"))
BG.TASK_BUDGET = old_tb
# 手机上设的定时任务：记下 from=phone；到点那轮当手机那边的（回答发到手机，电脑上不念、不弹通知）。
# 真实例子：对方在手机上，到点的巡看任务在电脑上念出来了
TK.FILE.unlink(missing_ok=True)
EX.run_tool("schedule_task", {"what": "提醒带伞", "kind": "once", "at": "2030-01-01 10:00"}, lambda d: True, lambda *a, **k: None, channel="phone")
EX.run_tool("schedule_task", {"what": "提醒喝水", "kind": "once", "at": "2030-01-01 10:00"}, lambda d: True, lambda *a, **k: None)
results.append(ok([t.get("from") for t in TK._load()] == ["phone", None], "手机上设的任务记 from=phone，电脑上设的不记"))
tb2 = B.Brain(client=Fake([resp([text("记得带伞")], "end_turn"), resp([text("该喝水啦")], "end_turn")]))
m2 = S.Monika(brain=tb2)
seen, n0 = [], len(notes)
m2.emit = lambda t, **d: seen.append((t, d.get("text"), m2.origin))
results.append(ok(m2.check_tasks(_dt(2030, 1, 1, 10, 1)) == 2, "两个任务都到点"))
_th2.Thread(target=m2.worker, daemon=True).start()
deadline = _t.time() + 5
while len([s for s in seen if s[0] == "reply"]) < 2 and _t.time() < deadline: _t.sleep(0.05)
replies = {x: o for t, x, o in seen if t == "reply"}
results.append(ok(replies.get("记得带伞") == "phone" and replies.get("该喝水啦") == "task" and notes[n0:] == ["该喝水啦"],
                  "到点：手机上设的那轮按手机处理（不弹桌面通知），电脑上设的照旧"))


# ---- 9) 感知：在不在电脑前、在用什么（假 hyprctl）
import datetime as _d2
from perception import presence as PR
from mind import state as ST
from mind import proactive as PA
cur = {"x": 1, "y": 1}
PH = {"cursorpos": cur, "activewindow": {"address": "0xk", "class": "kitty", "title": "vim notes"}}
old_hypr, SC._hypr = SC._hypr, lambda what: PH[what]
PR.reset(); PR.sample(1000.0); cur["x"] = 2; PR.sample(1060.0)
sm = PR.summary(1100.0)
results.append(ok(PR.snapshot(1100.0)["active"] and "kitty" in sm and "vim notes" in sm and "# 对方现在（" in B.build_system(), "感知：在电脑前、在用什么，进了 system"))
PR.sample(1400.0)
results.append(ok(not PR.snapshot(1500.0)["active"] and "不在电脑前" in PR.summary(1500.0), "感知：5 分钟没动静算离开"))
cur["x"] = 3; PR.sample(3000.0)
sn = PR.snapshot(3010.0)
results.append(ok(sn["active"] and sn["present"] == 10 and sn["back_after"] > 1900, "感知：离开很久再回来，连续时间重新算"))
PH["activewindow"] = {"address": "0xw", "class": "wechat", "title": "和小明的聊天"}; PR.sample(3020.0)
results.append(ok("小明" not in PR.summary(3021.0) and "不能看" in PR.summary(3021.0), "感知：黑名单窗口不报标题"))
PR.reset(); SC._hypr = old_hypr
results.append(ok(PR.summary() == "" and "# 对方现在（" not in B.build_system(), "没采到样就不写这一段"))

# ---- 10) 她自己的状态
D = lambda *a: _d2.datetime(2026, *a)
ST.save({"first_met": "2026-12-01", "days_talked": 3, "last_day": "2026-12-10", "followups": [], "proactive": {}})
ST.touch_user(D(12, 12, 9, 0))
ST.set_feelings("对方夸我了，有点开心", [{"text": "问问考试考得怎么样", "after": "2026-12-12T20:00"}, {"text": "", "after": "x"}], D(12, 12, 9, 5))
st_text = ST.text(D(12, 12, 12, 0))
results.append(ok(all(x in st_text for x in ("第 12 天", "聊过 4 天", "3 小时前", "有点开心", "考试", "2026-12-12 20:00")) and len(ST.load()["followups"]) == 1,
                  "状态：认识多久、上次说话、心情、惦记的事"))
results.append(ok("你自己" in B.build_system() and "认识的第" in B.build_system(), "状态进了 system"))

# ---- 11) 主动开口的规则
P = lambda **k: {"active": True, "present": 3600, "back_after": 0, "back_ago": 9e9, **k}
st = ST.load()
R = lambda now, pres=None, s=None: (PA.reason(now, s or st, P() if pres is None else pres) or (None,))[0]
results.append(ok(R(D(12, 12, 9, 20)) is None and R(D(12, 12, 10, 0)) is None, "刚聊过不打扰；没到 3 小时也没别的事不开口"))
results.append(ok(R(D(12, 12, 12, 30)) == "miss" and R(D(12, 12, 12, 30), P(active=False)) is None and R(D(12, 12, 12, 30), {}) is None,
                  "3 小时没说话且对方在电脑前才开口；人不在不开口"))
results.append(ok(R(D(12, 12, 20, 30)) == "followup", "惦记的事到时间了会问"))
results.append(ok(R(D(12, 13, 1, 0)) == "night" and R(D(12, 13, 6, 30)) is None, "半夜还在电脑前会催睡；清晨不出声"))
st_m = {**st, "last_user_at": "2026-12-11 22:00", "followups": []}
results.append(ok(R(D(12, 12, 9, 0), P(back_after=8 * 3600, back_ago=60, present=60), st_m) == "morning", "早上刚回到电脑前打招呼"))
results.append(ok(R(D(12, 12, 12, 30), None, {**st, "proactive": {"day": "2026-12-12", "count": PA.MAX_PER_DAY}}) is None, "一天有次数上限"))
results.append(ok(R(D(12, 16, 20, 30)) == "miss", "惦记的事过了三天还没问成就不追着问了"))
PA.mark("followup", "你一直惦记着这件事，现在可以问了：问问考试考得怎么样", D(12, 12, 20, 30))
kept = len(ST.load()["followups"]) == 1  # 只是触发了，她还没说出口（可能回「不打扰」、可能调用失败）
PA.asked(PA.prompt("你一直惦记着这件事，现在可以问了：问问考试考得怎么样"))
st = ST.load()
results.append(ok(kept and st["followups"] == [] and st["proactive"]["count"] == 1 and R(D(12, 12, 21, 30)) is None,
                  "惦记的事说出口了才拿掉；90 分钟内不再主动"))
PA.mark("night", "x", D(12, 13, 1, 0)); st = ST.load()
results.append(ok(R(D(12, 13, 3, 0)) is None, "催睡一晚只一次"))

# ---- 11b) 想做的事别变成过期待办；对方在放视频/歌好几分钟了，问一句要不要陪着看
_st_saved = ST.load()
ST.save({**_st_saved, "wants": [], "followups": [], "proactive": {}, "last_user_at": "2026-12-12 08:00", "together": None})
ST.add_want("等 Claude 回了去看看剪得怎么样，告诉对方", "say", now=D(12, 12, 9, 0))
ST.add_want("想读读对方提过的那首诗", "do", now=D(12, 12, 9, 0))
_w = lambda: [w["text"][:4] for w in ST.load()["wants"]]
_r1 = R(D(12, 12, 10, 0), None, ST.load())
PA.mark("want", "你一直想跟对方说/给对方看：等 Claude 回了去看看剪得怎么样，告诉对方", D(12, 12, 10, 0))
_r2 = R(D(12, 12, 12, 0), None, {**ST.load(), "proactive": {}})
_r3 = R(D(12, 12, 13, 30), None, {**ST.load(), "proactive": {}})
results.append(ok(_r1 == "want" and _r2 != "want" and _r3 == "want" and ST.load()["wants"][0]["tries"] == 1,
                  "想说的事提了、她回了不打扰：3 小时内不再提，过后再提"))
for _h in (14, 18):
    PA.mark("want", "你一直想跟对方说/给对方看：等 Claude 回了去看看剪得怎么样，告诉对方", D(12, 12, _h, 0))
_gone1 = ST.prune_wants(D(12, 12, 19, 0))
ST.add_want("等 Claude 回了去看看剪得怎么样，告诉对方", "say", now=D(12, 12, 9, 0))
_gone2 = ST.prune_wants(D(12, 13, 10, 0))
_gone3 = ST.prune_wants(D(12, 20, 10, 0))
results.append(ok(len(_gone1) == 1 and "Claude" in _gone1[0] and len(_gone2) == 1 and _w() == [] and _gone3 == ["想读读对方提过的那首诗"],
                  "提了 3 次都没说成就放下；想说的过了一天、想做的放了 7 天还没做的也放下"))
ST.save({**ST.load(), "wants": [], "proactive": {}})
PA._watch.update(what="", since=None)
_mv = "chromium 在放：某个UP主 - 猫咪合集"
_wk = lambda r: (r or ("",))[0]
_w1 = PA.reason(D(12, 12, 10, 0), ST.load(), P(), _mv)
_w2 = PA.reason(D(12, 12, 10, 2), ST.load(), P(), _mv)
_w3 = PA.reason(D(12, 12, 10, 4), ST.load(), P(), _mv)
PA.mark("watch", (_w3 or ("", ""))[1], D(12, 12, 10, 4))
_w4 = PA.reason(D(12, 12, 13, 0), {**ST.load(), "proactive": {**ST.load()["proactive"], "day": "x"}}, P(), _mv)
_w5 = PA.reason(D(12, 12, 10, 4), {**ST.load(), "proactive": {}, "together": {"what": "猫", "since": "2026-12-12 10:00"}}, P(), _mv)
results.append(ok(_wk(_w1) != "watch" and _wk(_w2) != "watch" and _w3 and _w3[0] == "watch" and "猫咪合集" in _w3[1] and "together start" in _w3[1]
                  and (_w4 or ("",))[0] != "watch" and (_w5 or ("",))[0] != "watch",
                  "对方放同一个视频好几分钟了才问要不要一起看；同一个只问一次，已经在陪看就不问"))
ST.save({**ST.load(), "proactive": {}}); PA._watch.update(what="", since=None)
_song = lambda left: f"spotify 在放：周杰伦 - 晴天（还剩约 {left} 分钟）"
_s1 = [PA.reason(D(12, 12, 11, m), ST.load(), P(), _song(4 - m)) for m in (0, 1, 2, 3)]
PA._watch.update(what="", since=None)
_ep = lambda left: f"bilibili 在放：葬送的芙莉莲 第5集（还剩约 {left} 分钟）"
_s2 = [PA.reason(D(12, 12, 11, 10 + m), ST.load(), P(), _ep(24 - m)) for m in (0, 2, 4)]   # 还剩几分钟一直在变，不算换了一个
PA.mark("watch", (_s2[-1] or ("", ""))[1], D(12, 12, 11, 14))
PA._watch.update(what="", since=None)
_s3 = [PA.reason(D(12, 13, 11, m), {**ST.load(), "proactive": {**ST.load()["proactive"], "last_at": ""}}, P(), _ep(20 - m)) for m in (0, 4)]
results.append(ok(all(_wk(r) != "watch" for r in _s1) and _wk(_s2[2]) == "watch" and _wk(_s2[1]) != "watch" and _wk(_s3[1]) == "watch"
                  and SE._left("240000000", "180000000") == "（还剩约 1 分钟）" and SE._left("0", "5") == "" and SE._left("", "5") == "",
                  "剩下不到 10 分钟的（一首歌、快放完的视频）不问要不要一起看；还剩多久在变不算换了一个；第二天同一个视频可以再问"))
ST.save(_st_saved); PA._watch.update(what="", since=None)

# ---- 12) 主动轮次：不打扰就不留痕迹；开口了不把提示记成对方的话，花费算任务额
def log_lines(): return [l for f in memory.SESS.glob("*.jsonl") for l in f.read_text(encoding="utf-8").splitlines()]
pb = B.Brain(client=Fake([resp([text("（不打扰）")], "end_turn")]))
n0, task0 = len(log_lines()), BG.today()["task"]
r = pb.ask(PA.prompt("对方一直在忙"), kind="proactive")
results.append(ok(r == "" and pb.messages == [] and len(log_lines()) == n0, "她决定不打扰：没有回答、历史和对话记录都不留"))
pb.client = Fake([resp([text("这么晚啦，还不睡呀")], "end_turn")])
r = pb.ask(PA.prompt("已经 01:00 了"), kind="proactive")
ll = log_lines()
results.append(ok(r.startswith("这么晚") and len(pb.messages) == 2 and len(ll) == n0 + 1 and '"assistant"' in ll[-1]
                  and not any("这不是对方说的话" in l for l in ll) and BG.today()["task"] > task0, "她开口了：只记她说的话，花费算任务额"))

# ---- 13) 模型分工 + 提示缓存 + 接上次的话
_chat0, B.CHAT_MODEL = B.CHAT_MODEL, "claude-sonnet-5-5"  # 不管 .env 里把闲聊模型设成了什么
mb = B.Brain(client=Fake([resp([call("m1", "list_tasks", {})], "tool_use"), resp([text("好了")], "end_turn"),
                          resp([text("嗯")], "end_turn"), resp([text("到点啦")], "end_turn"),
                          resp([], "refusal"), resp([text("换个说法")], "end_turn")]))
mb.ask("看看任务"); mb.ask("谢谢"); mb.ask("【定时任务】喝水", kind="task"); r = mb.ask("说个怪东西")
sn = mb.client.seen
results.append(ok(B.CHAT_MODEL != B.MODEL and [k["model"] for k in sn] == [B.CHAT_MODEL, B.MODEL, B.CHAT_MODEL, B.MODEL, B.CHAT_MODEL, B.MODEL],
                  "闲聊用 CHAT_MODEL，动过工具后和定时任务用 MODEL，闲聊模型拒答时换 MODEL 重试"))
results.append(ok(sn[0]["output_config"] == {"effort": "low"} and sn[1]["output_config"] == {"effort": B.HAIKU_EFFORT} and r == "换个说法", "Sonnet 闲聊 low effort；Haiku 的步骤用 medium"))
B.CHAT_MODEL = B.MODEL  # 全用 Haiku（MONIKA_CHAT_MODEL=off）：每次都带思考、medium
hk = B.Brain(client=Fake([resp([call("k1", "list_tasks", {})], "tool_use"), resp([text("好了")], "end_turn")]))
hk.ask("看看任务")
results.append(ok(all("thinking" not in k and k["output_config"] == {"effort": B.HAIKU_EFFORT} for k in hk.client.seen)
                  and "thinking" not in sn[0], "Haiku 每次都带思考、用心程度中（第一句也不关）"))
B.CHAT_MODEL = _chat0
# 形象窗口上选了模型：这一个包办整轮（动过工具后也是它）；拒答时换 MODEL；Opus 不能关思考
results.append(ok(B.set_model("opus") == "opus" and (tmp / "model").read_text() == "opus" and B.set_model("gpt") == "opus", "选模型：记下来，不认识的不换"))
ob = B.Brain(client=Fake([resp([call("o1", "list_tasks", {})], "tool_use"), resp([text("好了")], "end_turn"),
                          resp([], "refusal"), resp([text("换个说法")], "end_turn")]))
ob.ask("看看任务"); r = ob.ask("说个怪东西")
results.append(ok([k["model"] for k in ob.client.seen] == ["claude-opus-5-5", "claude-opus-5-5", "claude-opus-5-5", B.MODEL] and r == "换个说法"
                  and all("thinking" not in k for k in ob.client.seen[:3]), "选了 Opus：整轮都用它、不关思考；拒答时换 MODEL 重试一次"))
B.set_model("default")
sysb = sn[0]["system"]
results.append(ok(isinstance(sysb, list) and len(sysb) == 2 and all(b.get("cache_control") for b in sysb)
                  and not any("# 现在的时间" in b["text"] for b in sysb) and "# 现在的时间" in _ctx(sn[0]) and "# 记忆索引" in sysb[1]["text"],
                  "system 分两块（不变的、慢慢变的）都打缓存标记；时间这些每轮变的跟在对方这句话前面"))
# 缓存标记：system 两个 + 历史里"上一轮开头之前那条"一个 + 自动的一个 = 4；历史本身不留标记；一轮里每次调用背景都一样
_cb = B.Brain(client=Fake([resp([text("一")], "end_turn"), resp([text("二")], "end_turn"),
                           resp([call("c1", "list_tasks", {})], "tool_use"), resp([text("三")], "end_turn")]))
_cb.ask("第一句"); _cb.ask("第二句"); _cb.ask("第三句")
_c3 = _cb.client.seen[2]
_marks = [i for i, m in enumerate(_c3["messages"]) if not isinstance(m["content"], str) and any(isinstance(b, dict) and b.get("cache_control") for b in m["content"])]
results.append(ok(_marks == [1] and _c3["messages"][1]["role"] == "assistant" and _nostamp(_c3["messages"][2]["content"]) == "第二句"
                  and _cb.client.seen[0]["messages"] and "cache_control" not in str(_cb.client.seen[0]["messages"])
                  and "cache_control" not in str(_cb.messages) and B.TURN_MARK not in str(_cb.messages)
                  and _ctx(_cb.client.seen[2]) == _ctx(_cb.client.seen[3]) and _cb.client.seen[2]["system"] == _cb.client.seen[3]["system"],
                  "缓存标记打在上一轮开头之前那条（发出去的副本上，历史里不留）；一轮里各次调用的 system 和背景一样"))
results.append(ok("上次聊到的最后几句" in _ctx(sn[0]) and "上次聊到的最后几句" not in _ctx(sn[2]),
                  "上下文是空的那轮带上之前的原话，接着聊的不带"))
results.append(ok(BG.cost(NS(input_tokens=0, output_tokens=0, cache_read_input_tokens=1_000_000), "claude-sonnet-5-5") == 0.10
                  and abs(BG.cost(NS(input_tokens=1_000_000, output_tokens=0), "claude-sonnet-5-5") - 2.0) < 1e-9, "Sonnet 的价钱按 Sonnet 算"))

# ---- 14) 第一句早点切出去；整理时更新心情和惦记的事
sp = V.Splitter()
results.append(ok(sp.feed("好呀宝宝，我这就去帮你看看今天的天气") == ["好呀宝宝，"] and sp.feed("然后呢，再告诉你要不要带伞") == [], "朗读：第一句在逗号处先切，后面的照旧"))
CS._apply("2026-12-12", "20:00", {"summary": "", "memories": [], "forget": [], "mood": "他今天很累，有点心疼",
                                  "followups": [{"text": "问问她面试怎么样", "after": "2026-12-13 19:00"}]})
stc = ST.load()
CS._apply("2026-12-12", "21:00", {"summary": "", "memories": [], "forget": []})
results.append(ok(stc["mood"] == "TA今天很累，有点心疼" and stc["followups"] == [{"text": "问问TA面试怎么样", "after": "2026-12-13 19:00"}]
                  and ST.load()["followups"] == stc["followups"], "整理对话时更新心情和惦记的事（不猜性别）；旧格式的结果不清空"))

# ---- 15) 服务：她主动开口时客户端只收到一条带 origin 的 reply；不打扰时什么都不发
notes.clear()
pbrain = B.Brain(client=Fake([resp([text("（不打扰）")], "end_turn"), resp([text("好久没听你说话啦")], "end_turn")]))
pm = S.Monika(brain=pbrain)
pev = []
pm.emit = lambda t, **d: pev.append((t, d))
_th2.Thread(target=pm.worker, daemon=True).start()
ST.save({**ST.load(), "followups": [{"text": "问问面试怎么样", "after": "2026-12-12 10:00"}]})
pm.submit(PA.prompt("现在可以问了：问问面试怎么样"), "proactive").result(timeout=5)
quiet = not notes and not any(t in ("reply", "delta", "user") for t, _ in pev)
still = len(ST.load()["followups"]) == 1
pm.submit(PA.prompt("现在可以问了：问问面试怎么样"), "proactive").result(timeout=5)
results.append(ok(still and ST.load()["followups"] == [], "服务：她回「不打扰」时惦记的事留着，开口问了才拿掉"))
results.append(ok(quiet and notes == ["好久没听你说话啦"] and ("reply", {"text": "好久没听你说话啦", "origin": "proactive"}) in pev
                  and not any(t in ("delta", "user") for t, _ in pev), "主动开口：只发一条 reply + 桌面通知；不打扰时不出声"))
ST.save({**ST.load(), "last_user_at": "2026-12-12 08:00", "proactive": {}, "followups": []})
PH["activewindow"] = {"address": "0xk", "class": "kitty", "title": "x"}
SC._hypr = lambda what: PH[what]
PR.reset(); PR._s.update(sig=None, last_active=_t.time(), since=_t.time() - 3600, back_at=0, back_after=0, app="kitty", app_since=_t.time())
pm.busy = False
got = pm.reach_out(D(12, 12, 14, 0))
again = pm.reach_out(D(12, 12, 14, 1))
PR.reset(); SC._hypr = old_hypr
results.append(ok(got and not again and ST.load()["proactive"]["count"] == 1, "调度：该开口时排进队列，记一次，不会马上再来"))

pres_ev = []
pk = S.Monika(brain=B.Brain(client=Fake([])))
pk.emit = lambda t, **d: pres_ev.append((t, d))
PR.reset(); PR._s.update(sig=None, last_active=_t.time(), since=_t.time() - 600, back_at=_t.time(), back_after=1200, app="kitty", app_since=_t.time(), title="秘密标题")
pk._presence_tick(); pk._presence_tick()
PR._s["last_active"] = _t.time() - 400   # 离开了
pk._presence_tick()
PR.reset()
results.append(ok((pres_ev := [e for e in pres_ev if e[0] == "presence"]) and len(pres_ev) == 2 and pres_ev[0][1]["active"] and pres_ev[0][1]["back_after"] == 1200 and pres_ev[0][1]["app"] == "kitty"
                  and not pres_ev[1][1]["active"] and not any("秘密" in str(d) for _, d in pres_ev),
                  "形象：presence 事件只在状态变了时发，不带窗口标题"))

# ---- 15b) 提醒：相对时间由代码算；打断不丢排队的提醒；任务轮调 Claude 出错时把提醒原话发成通知
r1 = TK.add("喝水", "once", in_minutes=1, now=_d2.datetime(2026, 12, 12, 3, 47, 22))
r2 = TK.add("看窗外", "once", at="2026-12-12 03:46", in_minutes=120, now=_d2.datetime(2026, 12, 12, 3, 47, 50))
r3 = EX.run_tool("schedule_task", {"what": "站起来", "kind": "once", "in_minutes": 10}, lambda d: False, lambda *a, **k: None)
results.append(ok("2026-12-12 03:48：喝水" in r1 and "2026-12-12 05:48：看窗外" in r2 and r3.startswith("已设好"),
                  "「几分钟后」的提醒由代码算时刻（给了 in_minutes 就不看模型自己算的 at）"))
km = S.Monika(brain=B.Brain(client=Fake([])))
f_c = km.submit("排队的话", "client"); f_t = km.submit(TK.prompt({"id": "ab", "what": "提醒喝水"}, 0), "task")
km.interrupt("client")
left = km.turns.get_nowait()
results.append(ok(f_c.done() and f_c.result() == "" and left[1] == "task" and not f_t.done() and km.turns.empty(), "打断：排队的话取消，排队的定时提醒留着"))
class Boom:
    @property
    def messages(self): return self
    def create(self, **kw): raise ConnectionError("没网")
_t.sleep(0.3)
while pm.busy or not pm.turns.empty(): _t.sleep(0.05)  # 等上面「调度」排进去的那轮跑完
pm.brain.client = Boom(); notes.clear(); pev.clear()
ST.save({**ST.load(), "followups": [{"text": "问问面试怎么样", "after": "2026-12-12 10:00"}]})
pm.submit(PA.prompt("现在可以问了：问问面试怎么样"), "proactive").result(timeout=5)
results.append(ok(not notes and not any(t == "reply" for t, _ in pev) and len(ST.load()["followups"]) == 1,
                  "主动开口那轮调 Claude 出错：不把报错当成她说的话发出来，惦记的事也留着"))
pm.submit(TK.prompt({"id": "ab", "what": "提醒喝水"}, 0), "task").result(timeout=5)
results.append(ok(notes == ["提醒：提醒喝水"] and bool(pm.brain.last_error), "定时提醒那轮调 Claude 出错：提醒原话照样发通知，不会丢"))
pm.brain.client = Fake([resp([text("（不打扰）")], "end_turn"), resp([text("Claude 那边出新样片啦")], "end_turn")]); pm.brain.last_error = ""
notes.clear(); pev.clear(); _main_n, _side_n = len(pm.brain.messages), len(pm.brain.task_messages)
_q = pm.submit(TK.prompt({"id": "cc", "what": "看看 Claude 那边有没有新进展"}, 0), "task").result(timeout=5)
_quiet = (_q == "" and not notes and not any(t in ("reply", "user", "delta") for t, _ in pev)
          and len(pm.brain.messages) == _main_n and len(pm.brain.task_messages) == _side_n + 2)
pm.submit(TK.prompt({"id": "cc", "what": "看看 Claude 那边有没有新进展"}, 0), "task").result(timeout=5)
results.append(ok(_quiet and "不打扰" in TK.prompt({"id": "cc", "what": "x"}, 0) and notes == ["Claude 那边出新样片啦"]
                  and [t for t, _ in pev if t in ("user", "reply")] == ["user", "reply"] and not any("不打扰" in str(m["content"]) for m in pm.brain.messages if m["role"] == "assistant"),
                  "定时去看没有新情况就回不打扰：不出声、不弹通知、不放回和对方的对话（留在任务那段历史里下次好对比）；有新情况照常说"))
results.append(ok(EX.is_risky({"command": "find . -name '*.tmp' -delete"}) and EX.is_risky({"command": "shred a"})
                  and not EX.is_risky({"command": "find . -name '*.py'"}), "find -delete、shred 也要确认，普通 find 不用"))
