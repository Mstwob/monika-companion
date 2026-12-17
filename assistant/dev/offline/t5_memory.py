"""离线测试第 5 部分：上下文压缩、历史、快捷键、记忆 v3。
由 dev/offline_test.py 在同一个命名空间里按顺序执行（用到前面部分建的假 client、临时目录、打的补丁），不单独跑。"""
# flake8: noqa
# ---- 上下文压缩：历史超过 HISTORY_MAX 时裁到 COMPACT_KEEP 以内，裁掉的压成摘要放进 system
H.COMPACT, _oh, _ok = True, H.HISTORY_MAX, H.COMPACT_KEEP
H.HISTORY_MAX, H.COMPACT_KEEP = 6, 2
cb = B.Brain(client=Fake([resp([text(f"回答{i}")], "end_turn") for i in range(3)] + [resp([text("他说想去镰仓，我答应周末查车票。")], "end_turn")]
                         + [resp([text("回答3")], "end_turn")]))
for i in range(3): cb.ask(f"第{i}句，想去镰仓")
results.append(ok(len(cb.messages) == 6 and cb.main._compact_thread is None and cb.earlier == "", "历史没超过上限：不裁、不压缩"))
cb.client.script.insert(0, cb.client.script.pop(3 - 3 + 1))  # 下一次是回答3，再下一次才是摘要
cb.ask("第3句")
cb.main._compact_thread.join(5)
_cs = cb.client.seen[-1]
results.append(ok(len(cb.messages) == 2 and _nostamp(cb.messages[0]["content"]) == "第3句" and cb.earlier == "TA说想去镰仓，我答应周末查车票。"
                  and "第0句，想去镰仓" in _cs["messages"][0]["content"] and "回答2" in _cs["messages"][0]["content"] and "tools" not in _cs,
                  "超过上限：一次裁到 COMPACT_KEEP 以内，裁掉的几轮交给模型压成摘要（不猜性别）"))
cb.client.script.append(resp([text("好")], "end_turn"))
cb.ask("接着说")
results.append(ok("这次对话更早的部分" in cb.client.seen[-1]["system"][1]["text"] and "镰仓" in cb.client.seen[-1]["system"][1]["text"]
                  and "镰仓" not in cb.client.seen[-1]["system"][0]["text"], "摘要放在 system 会变的那一块里（不破坏人设那块的缓存）"))
class _Boom:
    @property
    def messages(self): return self
    def create(self, **kw): raise ConnectionError("没网")
_real = cb.client; cb.client = _Boom(); cb.earlier = ""
cb.main._compact("对方：帮我记着车票 4200 日元\n（Monika 用了 look_screen：{}）\nMonika：记住啦", cb.main._gen)
results.append(ok("4200" in cb.earlier and "look_screen" not in cb.earlier, "压缩调用失败：留下双方原话（截短），不是全忘"))
cb.client = _real; cb.last_used = __import__("time").time() - 5 * 3600; _n_before = len(cb.messages)
cb.client.script.append(resp([text("好久不见")], "end_turn"))
cb.ask("我回来了")
_sent = cb.client.seen[-1]["messages"][-1]["content"][-1]["text"]
results.append(ok(cb.earlier != "" and len(cb.messages) > 2 and _sent.startswith("（隔了 5 小时") and _sent.endswith("我回来了"),
                  "停聊几个小时不清空：上下文和摘要都还在，这句前面写上隔了多久"))
results.append(ok(_stamp_ok and B.stamped("嗯", 7200).startswith("（隔了 2 小时") and _nostamp("（隔了 3 小时，现在是 12-16 09:18）嗯") == "嗯"
                  and _nostamp("（我）嗯") == "（我）嗯", "对方每句话前面都写上说的时间（留在历史里，她分得清哪句是多久以前的）；对方自己打的括号不去掉"))
B.CONTEXT_IDLE_RESET, cb.last_used = 1800, 1.0
cb.client.script.append(resp([text("好久不见")], "end_turn"))
cb.ask("我又回来了")
B.CONTEXT_IDLE_RESET = 0
results.append(ok(cb.earlier == "" and "这次对话更早的部分" not in cb.client.seen[-1]["system"][1]["text"], "设了停聊清空（MONIKA_CONTEXT_MINUTES）时，摘要一起清掉"))
H.COMPACT, H.HISTORY_MAX, H.COMPACT_KEEP = False, _oh, _ok

# ---- 历史：做完的轮压成一行、按 token 算长度、定时任务单独一段、命令误判、Claude 里发话不确认
_cb = B.Brain(client=Fake([resp([call("c1", "look_screen", {"window": "Claude"})], "tool_use"),
                           resp([call("c2", "run_shell", {"command": "ls", "description": "看目录", "risky": False})], "tool_use"),
                           resp([text("看过了，在跑渲染")], "end_turn"),
                           resp([text("嗯嗯")], "end_turn"), resp([text("好")], "end_turn")]))
_cb.ask("看看 Claude 那边做到哪了")
_n1 = len(_cb.messages)
_cb.ask("辛苦啦")
_kept_prev = len(_cb.messages) == _n1 + 2   # 上一轮还整轮留着
_cb.ask("再说一句")
_m = _cb.messages
results.append(ok(_n1 == 6 and _kept_prev and len(_m) == 6 and _nostamp(_m[0]["content"]) == "看看 Claude 那边做到哪了"
                  and isinstance(_m[1]["content"], str) and "look_screen" in _m[1]["content"] and "run_shell" in _m[1]["content"]
                  and "看过了，在跑渲染" in _m[1]["content"] and "risky" not in _m[1]["content"],
                  "做完的轮（上一轮之前的）压成两条：对方的话 + 她说的话和做过的操作一行一个"))
_oh2 = (H.COMPACT, H.HISTORY_TOKENS, H.COMPACT_TOKENS)
H.COMPACT, H.HISTORY_TOKENS, H.COMPACT_TOKENS = True, 300, 120
_tb = B.Brain(client=Fake([resp([text("好" * 100)], "end_turn") for _ in range(3)] + [resp([text("备忘")], "end_turn")]))
for _q in ("第一句" + "啊" * 50, "第二句", "第三句"):
    _tb.ask(_q)
if _tb.main._compact_thread: _tb.main._compact_thread.join(5)
H.COMPACT, H.HISTORY_TOKENS, H.COMPACT_TOKENS = _oh2
results.append(ok(len(_tb.messages) < 6 and _tb.messages[0]["role"] == "user" and _tb.earlier == "备忘",
                  "历史按 token 算：条数不多但内容超了也压缩"))
_sb = B.Brain(client=Fake([resp([text("在呢")], "end_turn"),
                           resp([call("k1", "look_screen", {"window": "Claude"})], "tool_use"), resp([text("Claude 还在跑")], "end_turn"),
                           resp([text("嗯")], "end_turn")]))
_sb.ask("你在吗")
_lu = _sb.last_used
_sb.ask("【定时任务】看看 Claude 窗口", kind="task")
_sb.ask("刚才怎么样")
results.append(ok([_nostamp(m["content"]) if isinstance(m["content"], str) else "".join(getattr(b, "text", "") for b in m["content"]) for m in _sb.messages[:4]]
                  == ["你在吗", "在呢", "【定时任务】看看 Claude 窗口", "Claude 还在跑"]
                  and len(_sb.task_messages) == 4 and "look_screen" not in str(_sb.messages) and _sb.last_used > _lu,
                  "定时任务在单独的历史里做：和对方的对话里只留提醒和她的回答"))
class _PeekFake(Fake):
    """调 Claude 的同时，像语音线程那样从外面读一眼 brain.messages。"""
    def create(self, **kw):
        _peeks.append(list(_pb.messages)); return super().create(**kw)
_peeks = []
_pb = B.Brain(client=_PeekFake([resp([text("在呢")], "end_turn"), resp([text("Claude 还在跑")], "end_turn")]))
_pb.ask("你在吗")
_lt = _pb.last_turn
_pb.ask("【定时任务】看看 Claude 窗口", kind="task")
results.append(ok(len(_peeks) == 2 and "定时任务" not in str(_peeks[1]) and "你在吗" in str(_peeks[1]) and _pb.last_turn == _lt
                  and "定时任务" in str(_pb.side.messages),
                  "定时任务那轮进行中，别的线程读 brain.messages 读到的还是和对方那段；那轮也不动收回半句用的 last_turn"))
_hs = H.History()                       # 不靠 Brain 也能用
_hs.mark_start(); _g1, _cs1 = _hs._gen, _hs.context_since
_hs.messages = [{"role": "user", "content": "嗨"}]; _hs.context_since = ""; _hs.mark_start()
_sb.side.last_ctx = 10 ** 6             # 定时任务那段上次用了很多 token，不影响和对方那段要不要压缩
_n_main = len(_sb.main.messages); _sb.main.trim()
results.append(ok(_g1 == 1 and _cs1 and _hs._gen == 1 and _hs.context_since and _sb.main.last_ctx < 10 ** 6
                  and len(_sb.main.messages) == _n_main and _sb.main._compact_thread is None,
                  "历史是独立的：单独建得起来；两段历史各记各的用量，定时任务那段的不让和对方的对话被压缩"))
results.append(ok(not EX.is_risky({"command": 'ls -d */ | grep -i -E "mv|song"'}) and not EX.is_risky({"command": "which wtype"})
                  and not EX.is_risky({"command": "tail -80 .runtime/server.log"}) and EX.is_risky({"command": 'cat ".env"'})
                  and EX.is_risky({"command": "cat .runtime/token"}) and EX.is_risky({"command": 'bash -c "rm -rf x"'})
                  and EX.is_risky({"command": "rm x"}) and EX.is_risky({"command": 'curl -d "a=1" http://x'}),
                  "命令风险：引号里的搜索词、which 查名字、读服务日志不算；sh -c 里的、读密钥照样算"))
from hands import computer as _C
results.append(ok(_C.is_claude({"class": "com.anthropic.Claude"}) and not _C.is_claude({"class": "kitty", "title": "claude"})
                  and _C.send_keys_only("Return") and _C.send_keys_only("ctrl+Return") and not _C.send_keys_only("ctrl+w"),
                  "往 Claude 桌面端发话：她标了 risky 也不问（只认回车发送）"))
_sys = B.build_system()
results.append(ok("记录是过去，屏幕是现在" in _sys and "不是现在的情况" in _sys, "规则和标注：日记、备忘、想起的都是过去的情况，问现状先看屏幕"))

# ---- 只用快捷键（默认）：没按快捷键时麦克风关着、什么都不识别；按了才听，说完就交给她；她说完不自动接着听
SV.AUTO_FOLLOW, SV.WAKE_WORD = False, False
import numpy as _npk, time as _tk
class _HKMic:
    def __init__(self, target=None): self.proc, self.noise, self.cut, self.listens, self.on_pause, self.on_voice = object(), 7.0, False, 0, None, None
    def start(self): self.proc = object()
    def stop(self): self.proc = None
    def calibrate(self): pass
    def listen(self, wait=None, max_len=15.0, on_speech=None, speech_frames=8):
        assert self.proc is not None, "麦克风关着还在听"
        self.listens += 1
        _tk.sleep(0.05)
        return _npk.zeros(16000, dtype=_npk.float32)   # 一直"有人在说话"（比如开着视频）
_hk_tr = []
_saved = (L.pick_mic, L.set_mic_volume, V.EchoCancel, L.Mic, L.transcribe, V.warm, V.warm_tts, V.headphones)
L.pick_mic, L.set_mic_volume, L.Mic, V.headphones = (lambda: None), (lambda src=None: None), _HKMic, (lambda: False)
V.EchoCancel = lambda: NS(start=lambda: False, stop=lambda: None)
L.transcribe = lambda audio, wake=False: (_hk_tr.append(wake), "帮我看看天气")[1]
V.warm = V.warm_tts = lambda: None
_hks = FakeSpeaker(); _hks.sounded_since = lambda t: False
hk = S.Monika(brain=B.Brain(client=Fake([resp([text("好的。")], "end_turn")])), speaker=_hks)
hk.emit = lambda t, **d: None
hk.use_voice = True
_th2.Thread(target=hk.worker, daemon=True).start()
_th2.Thread(target=hk._voice_session, daemon=True).start()
_tk.sleep(1.5)
_before = (hk.mic.listens, list(_hk_tr), hk.mic.proc is None)
hk.listen_now()
for _ in range(60):
    if hk.brain.messages: break
    _tk.sleep(0.05)
_tk.sleep(0.5)
results.append(ok(_before == (0, [], True) and bool(hk.brain.messages) and _nostamp(hk.brain.messages[0]["content"]) == memory.VOICE_MARK + "帮我看看天气"
                  and _hk_tr == [False] and hk.follow_until < _tk.time() + 1,
                  "只用快捷键：没按时麦克风关着、开着视频也不识别；按了才听，说完交给她（不当唤醒词认）；她答完不自动接着听"))
hk.open_follow()
results.append(ok(hk.follow_until < _tk.time() + 1, "只用快捷键：提醒、打字那轮念完后也不自动接着听"))
(L.pick_mic, L.set_mic_volume, V.EchoCancel, L.Mic, L.transcribe, V.warm, V.warm_tts, V.headphones) = _saved

# 锁屏时（hyprlock 在跑）点击、按键、切窗口都直接说清楚是锁屏，不再报"切不回前面"
from hands import computer as _C
_old_lock = _C.screen_locked
_C.screen_locked = lambda: True
try:
    _C.restore_shot_focus(); _lk1 = False
except _C.Refused as e:
    _lk1 = "锁着" in str(e)
results.append(ok(_lk1 and "锁着" in _C.window_action("focus", "x"), "锁屏：点击和切窗口都说明是锁屏，不让她反复试"))
_C.screen_locked = _old_lock

# 流式朗读的音量曲线：PCM 被切成任意大小的段也能接得上，时长按收到的样本算
import numpy as _np
_e = V.Env()
_pcm = (_np.sin(_np.arange(V.PCM_RATE) / 5) * 8000).astype(_np.int16).tobytes()   # 1 秒
_vals = _e.feed(_pcm[:12345]) + _e.feed(_pcm[12345:]) 
results.append(ok(len(_vals) == 20 and abs(_e.seconds - 1.0) < 1e-6 and max(_vals) <= 1.0 and min(_vals) > .8,
                  "流式朗读：音量曲线 50ms 一格、跨段拼得上，时长对"))
results.append(ok(V.stream_engine() is None, "离线测试里不走流式朗读（urlopen 被换掉了）"))

# ---- 记忆 v3：旧版本、重要度、片段、自动回想、按日期搜、画像、反思、周月摘要、向量
import datetime as _d2, json as _j2
memory.MEM, memory.SESS = tmp / "mem9", tmp / "sess9"
memory.SESS.mkdir(parents=True)
_T = _d2.date.today()
_ago = lambda n: (_T - _d2.timedelta(days=n)).isoformat()
memory.write("lives-in", "住在哪", "you", "对方住在杭州，租的房子", importance=4, keys=["住址", "搬家", "城市"])
memory.write("lives-in", "住在哪", "you", "对方搬到了上海（以前住杭州）", event=_ago(2), links=["job-now", "Bad Link"])
memory.write("job-now", "现在的工作", "you", "在一家游戏公司做策划", importance=5)
_m = memory._parse(memory.MEM / "lives-in.md")[0]
_r = memory.read("lives-in")
results.append(ok(_m["importance"] == "4" and _m["event"] == _ago(2) and _m["links"] == "job-now" and "搬家" in _m["keys"]
                  and len(memory.history("lives-in")) == 1 and "杭州，租的房子" in memory.history("lives-in")[0][1]
                  and "以前的版本" in _r and "租的房子" in _r and "相关的记忆：job-now" in _r and memory._usage()["lives-in"]["n"] == 1,
                  "记忆改写：旧的那版进 _history，重要度/关键词沿用，read 带出相关记忆和以前的版本，并记一次使用"))
_s = memory.search("杭州 租房")
results.append(ok("以前的说法" in _s and "lives-in 以前的版本" in _s, "搜得到已经被改掉的旧说法，并标明是以前的"))
memory.write("old-trip", "去年去了京都", "recent", "对方去京都看了红叶", expires="2000-01-01")
results.append(ok("old-trip（已过期的近况）" in memory.search("京都 红叶") and not (memory.MEM / "old-trip.md").exists(), "过期的近况不在索引里了，但还搜得到"))
memory.forget("lives-in")
results.append(ok("租的房子" not in memory.search("杭州 租房") and (memory.MEM / "_forgotten/lives-in.history.md").exists(), "忘掉的记忆连旧版本一起不再被搜到"))
results.append(ok(memory.weight("a", {"importance": "5", "updated": _ago(0)}, {}) > memory.weight("a", {"importance": "2", "updated": _ago(0)}, {})
                  and memory.weight("a", {"updated": _ago(0)}, {}) > memory.weight("a", {"updated": _ago(400)}, {})
                  and memory.weight("a", {"updated": _ago(400)}, {"a": {"n": 5, "last": _ago(1)}}) > memory.weight("a", {"updated": _ago(400)}, {}),
                  "记忆的分量：重要的、新的、常用到的排前面"))
# 片段 + 对话原话
def _say(day, hm, role, text):
    with open(memory.SESS / f"{day}.jsonl", "a") as f:
        f.write(_j2.dumps({"t": f"{day}T{hm}:00", "role": role, "text": text}, ensure_ascii=False) + "\n")
_say(_ago(40), "20:00", "user", "我想买个二手的富士相机，看中一台 X100V")
_say(_ago(40), "20:01", "assistant", "那台要六千多吧？你预算多少呀")
_say(_ago(40), "20:02", "user", "【定时任务】提醒喝水")
_say(_ago(3), "21:00", "user", "周末想去爬山")
_say(_ago(3), "21:01", "assistant", "好呀，去哪座山")
memory.add_episode({"t0": f"{_ago(40)}T20:00:00", "t1": f"{_ago(40)}T20:05:00", "title": "想买二手相机", "summary": "他在看二手富士 X100V，预算六千。",
                    "facts": ["对方看中一台二手富士 X100V，卖家报价 6200 元"], "keys": ["摄影", "拍照", "照相机", "镜头"]})
_ep = memory.episodes()[0]
results.append(ok(_ep["summary"].startswith("TA在看") and "6200" in memory.search("摄影") and "X100V" in memory.search("相机 多少钱"),
                  "片段卡片：靠整理时写的关键词，换个说法（摄影）也能找到；要点里的数字搜得出来"))
_au = RC.auto("上次说的那个相机后来买了吗")
results.append(ok("想买二手相机" in _au and "6200" in _au and "当时的原话" in _au and "六千多" in _au and "定时任务" not in _au and "爬山" not in _au,
                  "自动回想：一句话带出相关的片段和当时的原话，不相干的不带"))
results.append(ok(RC.auto("嗯") == "" and RC.auto("好的呀") == "" and "相机" not in RC.auto("上次说的那个相机后来买了吗", before=f"{_ago(41)}T00:00:00"),
                  "自动回想：太短的话不想；当前对话里已经有的那段不重复带"))
results.append(ok("job-now" in RC.auto("游戏公司的策划工作忙吗") and "job-now" not in RC.auto("游戏公司的策划工作忙吗", skip_mem=True),
                  "自动回想：带出相关记忆的全文；索引里已经带全文时不重复"))
_s1, _s2 = memory.search("爬山", since=_ago(7)), memory.search("相机", since=_ago(7))
results.append(ok("周末想去爬山" in _s1 and "没找到" in _s2 and "X100V" in memory.search("相机", until=_ago(30)) and "YYYY-MM-DD" in memory.search("相机", since="上周"),
                  "搜索可以限定日期范围"))
# 远近：想起的东西前面标好多久以前（越远越说成大概）；语音听来的原话标出来
_T0 = dt.date(2026, 12, 13)
results.append(ok([RC.ago(x, _T0) for x in ("2026-12-13", "2026-12-12", "2026-12-08", "2026-11-20", "2026-09-10", "2025-12-01", "2027-01-01", "?")]
                  == ["〔今天〕", "〔昨天〕", "〔5 天前〕", "〔3 周前〕", "〔大约 3 个月前〕", "〔大约 1 年前〕", "", ""]
                  and "〔5 周前〕" in _au and "〔5 周前〕" + _ago(40)[5:10] in _au and "〔5 周前〕" + _ago(40) not in _au,  # 40 天前的只记到哪天（recall.blur）
                  "想起的东西标着多久以前（片段、原话都有）"))
memory.log("user", "我下周三去面试那家相机店", via="voice")
_av = RC.auto("相机店面试")
results.append(ok("对方（语音识别的，可能听错）：我下周三去面试那家相机店" in _av and "〔今天〕" in _av, "语音听来的原话在回想里标出来"))
_sf = memory.SESS / f"{dt.date.today().isoformat()}.jsonl"
_sf.write_text("".join(l for l in _sf.read_text(encoding="utf-8").splitlines(keepends=True) if "相机店" not in l), encoding="utf-8")
# 情境也会勾起回忆：上一句在聊的、对方眼前的窗口；要对得更准，最多两条，和这句话勾起的不重复
_cx = RC.auto("后来怎么样了", context="我想买个二手的富士相机，看中一台 X100V")
_cw = RC.auto("帮我看看这个", context="firefox 富士 X100V 二手 摄影 相机")
_cd = RC.auto("上次说的那个相机后来买了吗", context="富士 X100V 二手相机")
results.append(ok(RC.auto("后来怎么样了") == "" and "想买二手相机" in _cx and "顺着刚才聊的" in _cx and "想买二手相机" in _cw
                  and _cd.count("「想买二手相机」") == 1 and "爬山" not in _cx + _cw and RC.auto("后来怎么样了", context="随便 看看 东西") == "",
                  "自动回想：上一句在聊的、对方眼前的窗口也会勾起回忆（对得准才算），和这句话勾起的不重复"))
# 日子：几天内的安排、往年的今天；当天才知道的"今天的事"不算；只在隔了一阵再聊时带
_td = memory._today()
memory.write("dentist-soon", "约了牙医复诊", "recent", "对方约了牙医", event=(_td + dt.timedelta(days=1)).isoformat())
memory.write("told-today", "今天说的事", "recent", "今天说的", event=_td.isoformat())
_ly = _td.replace(year=_td.year - 1) if (_td.month, _td.day) != (2, 29) else _td.replace(year=_td.year - 4)
memory.write("first-trip", "一起看海的那天", "you", "那天去了海边", event=_ly.isoformat())
_dd = RC.dates()
results.append(ok("明天" in _dd and "约了牙医复诊" in _dd and "年前的今天：一起看海的那天" in _dd and "今天说的事" not in _dd
                  and "约了牙医复诊" in RC.auto("嗯", on_dates=True) and "约了牙医复诊" not in RC.auto("嗯"),
                  "日子：快到的安排和往年的今天会想起来（当天才知道的不算），只在隔了一阵再聊时带"))
for _n in ("dentist-soon", "told-today", "first-trip"):
    (memory.MEM / f"{_n}.md").unlink(missing_ok=True)
# 向量：没有共同的词也能对上（假的向量模型）
import numpy as _np
class _FakeEmb:
    def encode(self, texts):
        v = _np.array([[1.0, 0.0] if any(w in t for w in ("相机", "胶卷", "快门")) else [0.0, 1.0] for t in texts], dtype=_np.float32)
        return v
RC._embedder, RC._embed_tried, RC.EMBED = _FakeEmb(), True, True
_n = RC.index_vectors()
_au2 = RC.auto("胶卷和快门的事你还记得吗")
RC._embedder, RC.EMBED = None, False
results.append(ok(_n > 0 and RC.index_vectors() == 0 and "想买二手相机" in _au2 and "想买二手相机" not in RC.auto("胶卷和快门的事你还记得吗"),
                  "有向量模型时按意思也能想起来（没有共同的词）；向量只算一次，存在缓存里"))
# 整理：片段、画像、重要度、日期
CS._write_watermark(f"{_ago(3)}T00:00:00")
_o = {"summary": "小熊虫说周末想去爬山。", "forget": [], "mood": "", "followups": [],
      "memories": [{"name": "hike-plan", "description": "周末爬山的打算", "type": "recent", "content": f"对方打算 {_ago(0)} 去爬山", "expires": "",
                    "importance": 2, "event": _ago(0), "links": ["job-now"], "keys": ["徒步", "户外"]}],
      "episode": {"title": "周末想爬山", "summary": "他说周末想去爬山，还没定去哪。", "facts": ["对方想周末去爬山"], "keys": ["徒步", "户外"]},
      "portrait": "小熊虫在游戏公司做策划，喜欢摄影和爬山。他说话直接。", "us": ""}
_ck = Fake([resp([text(_j2.dumps(_o, ensure_ascii=False))], "end_turn")])
_res = CS.maybe_run(_ck, _d2.datetime.now() + _d2.timedelta(hours=1))
_c0 = _ck.seen[0]
_hm = memory._parse(memory.MEM / "hike-plan.md")[0]
results.append(ok(_c0["model"] == CS.MEMORY_MODEL and "effort" not in _c0["output_config"] and "portrait 现在的内容" in _c0["messages"][0]["content"]
                  and _res[0]["episode"] == "周末想爬山" and any(e["title"] == "周末想爬山" and e["t0"] == f"{_ago(3)}T21:00:00" for e in memory.episodes())
                  and _hm["importance"] == "2" and _hm["event"] == _ago(0) and _hm["links"] == "job-now" and _hm["source"].startswith(_ago(3))
                  and memory.core("portrait").endswith("TA说话直接。") and memory.core("us") == ""
                  and "你对对方的了解" in B.build_system() and "喜欢摄影和爬山" in B.build_system(),
                  "整理：用记忆专用的模型、不压低用心程度；写片段卡片、重要度/日期/关联、重写「对对方的了解」并放进 system"))
memory.set_core("portrait", "小熊虫换工作了，现在做独立游戏。")
results.append(ok("游戏公司做策划" in (memory.MEM / "_core/portrait.history.md").read_text() and "独立游戏" in memory.core("portrait"), "画像重写时旧的那版留底"))
# 反思：一天一次；周、月摘要
memory.write("likes-hiking", "喜欢爬山", "you", "对方喜欢爬山")
_ro = {"summary": "不该写进日记", "mood": "", "followups": [], "forget": ["hike-plan"], "episode": {"title": "", "summary": "", "facts": [], "keys": []},
       "memories": [{"name": "likes-hiking", "description": "喜欢爬山和徒步", "type": "you", "content": "对方喜欢爬山，周末常去", "expires": "",
                     "importance": 4, "event": "", "links": [], "keys": ["徒步"]}], "portrait": "", "us": "我们常聊周末去哪玩。"}
_rk = Fake([resp([text(_j2.dumps(_ro, ensure_ascii=False))], "end_turn")])
_r1 = CS.reflect(_rk, _T.isoformat())
_diary_before = memory.diary_lines()
results.append(ok(_r1 and _r1["saved"] == ["likes-hiking"] and _r1["forgot"] == ["hike-plan"] and memory.core("us") == "我们常聊周末去哪玩。"
                  and "全部记忆" in _rk.seen[0]["messages"][0]["content"] and "周末想爬山" in _rk.seen[0]["messages"][0]["content"]
                  and CS.reflect(_rk, _T.isoformat()) is None and len(_rk.seen) == 1 and not any("不该写进日记" in l for l in _diary_before),
                  "反思：通看全部记忆和最近的片段，合并、重写关系描述；一天只做一次，不动日记"))
for _n2, _txt in ((70, "两个月前在准备搬家"), (20, "三周前换了工作"), (19, "同一周还发了烧"), (1, "昨天去爬山了")):
    memory.add_diary(f"{_ago(_n2)} 20:00", _txt)
_wk = Fake([resp([text(f"摘要{i}")], "end_turn") for i in range(12)])
_done = CS.rollup(_wk, _T.isoformat())
_n_calls = len(_wk.seen)
_rd = memory.recent_diary()
results.append(ok(memory.week_of(_ago(20)) in _done and _ago(70)[:7] in _done and CS.rollup(_wk, _T.isoformat()) == [] and len(_wk.seen) == _n_calls
                  and "更早的（越早越概括）" in _rd and "那一周：摘要" in _rd and "昨天去爬山了" in _rd and "三周前换了工作" not in _rd
                  and "三周前换了工作" in _wk.seen[[i for i, c in enumerate(_wk.seen) if "换了工作" in c["messages"][0]["content"]][0]]["messages"][0]["content"],
                  "周/月摘要：过完的周和月各压成一段（只做一次），system 里最近几天逐条、更早的给摘要"))
# 大脑：自动回想进 system；压缩摘要重启后还在
_bb = B.Brain(client=Fake([resp([text("还没呢")], "end_turn")]))
_bb.ask("上次说的那个相机后来买了吗")
_sysd = _ctx(_bb.client.seen[0])
results.append(ok("这句话让你想起的" in _sysd and "想买二手相机" in _sysd and "想买二手相机" not in str(_bb.client.seen[0]["system"])
                  and B.TURN_MARK not in str(_bb.messages),
                  "大脑：每轮自动回想的内容跟在这句话前面（不进 system），这轮完了历史里只留原话"))
_b1 = B.Brain(client=Fake([])); _b1.resume = True; _b1.earlier = "前面聊过相机"; _b1.main.context_since = "2026-01-01T00:00:00"; _b1.main._save_earlier()
memory.log("user", "刚才说到哪了", "typed"); memory.log("assistant", "说到相机呀", "typed")
_b2 = B.Brain(client=Fake([resp([text("嗯嗯")], "end_turn")])); _b2.resume = True
_b2.ask("接着说")
results.append(ok("前面聊过相机" in _b2.client.seen[0]["system"][1]["text"] and any(m["content"] == "刚才说到哪了" for m in _b2.messages),
                  "服务重启后接着聊：压缩出来的摘要也还在"))
memory.MEM, memory.SESS = old_mem, old_sess

# ---- 经验只写做法：长篇、带"哪天犯错/道歉/很敏感"的经过会被退回（每轮进背景，写成罪状清单会让她畏手畏脚）
_lw1 = memory.write("lesson-x-short", "先看时间再说几点", "lesson", "要说几点之前，先用 date 看一眼电脑上的时间再开口。")
_lw2 = memory.write("lesson-x-story", "先看时间", "lesson", "要说几点之前先看时间。2026-12-13 20:35 我又犯了，TA对这点很敏感，我道歉了。")
_lw3 = memory.write("lesson-x-long", "先看时间", "lesson", "先看时间。" * 60)
results.append(ok(_lw1.startswith("已") and "只写做法" in _lw2 and "只写做法" in _lw3
                  and "不用为以前的错再道歉" in B.build_system(),
                  "经验只写做法：带经过的、太长的退回；背景里写明照着做就好、不用再道歉自证"))
memory.forget("lesson-x-short") if hasattr(memory, "forget") else None
