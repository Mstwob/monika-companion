"""离线测试第 3 部分：朗读、麦克风、说完判定、先应一声、记性作息、语音服务。
由 dev/offline_test.py 在同一个命名空间里按顺序执行（用到前面部分建的假 client、临时目录、打的补丁），不单独跑。"""
# flake8: noqa
# ---- 16) 朗读引擎：有 key 用 MiniMax（hex 解成 mp3），出错退回 edge-tts 并停用一阵
from speech import voice as _V16
results.append(ok(_V16.english("I'm right here with you.") and not _V16.english("Claude 那边好了") and not _V16.english("OK")
                  and _V16._minimax_voice("Good night, my love.")["voice_setting"]["voice_id"] == _V16.TTS_VOICE_EN == "Charming_Lady"
                  and _V16._minimax_voice("晚安呀")["voice_setting"]["voice_id"] == _V16.TTS_VOICE
                  and _V16._minimax_voice("Good night, my love.")["language_boost"] == "English",
                  "MiniMax 朗读：整句英文换英文的声音（Charming_Lady），中文和夹几个英文词的中文还是中文的声音"))
import io as _io, json as _js
sent = []
class _Resp(_io.BytesIO):
    def __enter__(s): return s
    def __exit__(s, *a): return False
def fake_open(req, timeout=0):
    sent.append((req.full_url, dict(req.header_items()), _js.loads(req.data)))
    return _Resp(_js.dumps(mm_reply["v"]).encode())
mm_reply = {"v": {"data": {"audio": b"ID3fake".hex(), "status": 2}, "extra_info": {"usage_characters": 6}, "base_resp": {"status_code": 0}}}
old_open, old_edge, old_key = V.urllib.request.urlopen, V._synth_edge, os.environ.get("MINIMAX_API_KEY")
edge_calls = []
V.urllib.request.urlopen = fake_open
V._synth_edge = lambda t, path: (edge_calls.append(t), open(path, "wb").write(b"edge"))[0]
old_volc = os.environ.pop("VOLC_TTS_API_KEY", None)
os.environ["MINIMAX_API_KEY"] = "mm-test"; V._off_until.clear(); V.tts_chars = 0
f1 = V.synth("你好呀")
url, hdr, body = sent[0]
results.append(ok(open(f1, "rb").read() == b"ID3fake" and url == V.MINIMAX_URL and hdr.get("Authorization") == "Bearer mm-test"
                  and body["model"] == "speech-2.8-turbo" and body["text"] == "你好呀" and body["voice_setting"]["voice_id"] and not edge_calls
                  and V.tts_chars == 6, "有 key：用 MiniMax turbo 合成，hex 解成 mp3，记下计费字符数"))
mm_reply["v"] = {"base_resp": {"status_code": 1004, "status_msg": "auth failed"}}
f2 = V.synth("第二句"); f3 = V.synth("第三句")
results.append(ok(open(f2, "rb").read() == b"edge" and edge_calls == ["第二句", "第三句"] and len(sent) == 2,
                  "MiniMax 出错：这句退回 edge-tts，之后 5 分钟不再试 MiniMax"))
del os.environ["MINIMAX_API_KEY"]; V._off_until.clear()
f4 = V.synth("没 key")
results.append(ok(len(sent) == 2 and edge_calls[-1] == "没 key", "没 key：直接用 edge-tts"))
# 两家都有：先 MiniMax，出错换豆包（豆包回来的是几个连着的 JSON，音频拼起来），再出错退回 edge
class _Raw(_Resp): pass
db_raw = {"v": b""}
def fake_open2(req, timeout=0):
    sent.append((req.full_url, dict(req.header_items()), _js.loads(req.data)))
    return _Raw(db_raw["v"]) if req.full_url == V.DOUBAO_URL else _Resp(_js.dumps(mm_reply["v"]).encode())
import base64 as _b64
db_raw["v"] = (_js.dumps({"code": 0, "data": _b64.b64encode(b"ID3a").decode()}) + "\n" + _js.dumps({"code": 0, "data": _b64.b64encode(b"bc").decode()})
               + _js.dumps({"code": 20000000, "message": "OK", "data": None, "usage": {"text_words": 4}})).encode()
V.urllib.request.urlopen = fake_open2
os.environ["VOLC_TTS_API_KEY"] = "db-test"; os.environ["MINIMAX_API_KEY"] = "mm-test"; V._off_until.clear(); V.tts_chars = 0; del sent[:]
mm_reply["v"] = {"data": {"audio": b"ID3fake".hex()}, "extra_info": {"usage_characters": 6}, "base_resp": {"status_code": 0}}
f8 = V.synth("两家都有")
results.append(ok(open(f8, "rb").read() == b"ID3fake" and [u for u, _, _ in sent] == [V.MINIMAX_URL], "两家都有 key：先用 MiniMax"))
os.remove(f8); del sent[:]; V.tts_chars = 0
mm_reply["v"] = {"base_resp": {"status_code": 1004, "status_msg": "auth failed"}}
f5 = V.synth("回来啦")
url, hdr, body = sent[1]
results.append(ok(open(f5, "rb").read() == b"ID3abc" and len(sent) == 2 and sent[0][0] == V.MINIMAX_URL and url == V.DOUBAO_URL and hdr.get("X-api-key") == "db-test"
                  and hdr.get("X-api-resource-id") == "seed-tts-2.0" and body["req_params"]["text"] == "回来啦"
                  and body["req_params"]["speaker"] == V.DOUBAO_VOICE and "xiaoyuan" in V.DOUBAO_VOICE and V.tts_chars == 4,
                  "MiniMax 出错：换豆包（甜美小源），几段音频拼成一个 mp3，记下计费字数"))
db_raw["v"] = _js.dumps({"code": 45000030, "message": "requested resource not granted"}).encode()
f6 = V.synth("第二句"); f7 = V.synth("第三句")
results.append(ok(open(f6, "rb").read() == b"edge" and [u for u, _, _ in sent].count(V.MINIMAX_URL) == 1 and [u for u, _, _ in sent].count(V.DOUBAO_URL) == 2,
                  "豆包也出错：退回 edge-tts；出错的那家 5 分钟内不再试"))
os.remove(f5); os.remove(f6); os.remove(f7)
del os.environ["VOLC_TTS_API_KEY"], os.environ["MINIMAX_API_KEY"]; V._off_until.clear()
if old_volc: os.environ["VOLC_TTS_API_KEY"] = old_volc
for f in (f1, f2, f3, f4): os.remove(f)
V.urllib.request.urlopen, V._synth_edge = old_open, old_edge
if old_key: os.environ["MINIMAX_API_KEY"] = old_key

# ---- 17) 朗读的钱进每日预算；额度用完改用免费的；按句子带语气
BG.LEDGER.unlink(missing_ok=True)
BG.add_tts("doubao", 10000); BG.add_tts("minimax", 5000); BG.add_tts("edge", 999)
td = BG.today()
results.append(ok(abs(td["tts"] - 4.0 / BG.CNY_PER_USD) < 1e-9 and abs(td["total"] - td["tts"]) < 1e-9, "云端朗读按计费字符数记进每日花费（豆包 3 元/万、MiniMax 2 元/万，edge 不要钱）"))
BG.LEDGER.unlink(missing_ok=True)
tts_calls, sent_bodies = [], []
o_edge, o_db, o_open, o_volc, o_budget = V._synth_edge, V._synth_doubao, V.urllib.request.urlopen, os.environ.get("VOLC_TTS_API_KEY"), BG.DAILY_BUDGET
V._synth_edge = lambda t, p: (tts_calls.append("edge"), open(p, "wb").write(b"x"))
V._synth_doubao = lambda t, p: (tts_calls.append("doubao"), open(p, "wb").write(b"x"))
os.environ["VOLC_TTS_API_KEY"] = "k"; V._off_until.clear(); _mm_real = os.environ.pop("MINIMAX_API_KEY", None)  # 只留豆包，别碰到真的 MiniMax
fa = V.synth("你好"); BG.DAILY_BUDGET = 0.0; fb = V.synth("你好"); BG.DAILY_BUDGET = o_budget
if _mm_real: os.environ["MINIMAX_API_KEY"] = _mm_real
results.append(ok(tts_calls == ["doubao", "edge"], "今天额度用完后朗读改用免费的 edge-tts"))
V._synth_doubao = o_db
class _R:
    def __enter__(s): return s
    def __exit__(s, *a): return False
    def read(s): return _js.dumps({"code": 0, "data": _b64.b64encode(b"mp3").decode(), "usage": {"text_words": 5}}).encode()
def _cap(req, timeout=0): sent_bodies.append(_js.loads(req.data)); return _R()
V.urllib.request.urlopen = _cap
V.MOOD_HINT = lambda: ""  # 别的用例里起过服务，会接上 state.voice_hint
fc = tmp / "emo1.mp3"; V._synth_doubao("晚安呀，做个好梦", str(fc)); V._synth_doubao("我去看看那个文件", str(fc))
results.append(ok(V.emotion_of("哈哈，太好了")[0] == "happy" and V.emotion_of("辛苦了，抱抱")[0] == "sad" and V.emotion_of("我看看") == ("", "")
                  and "哄人睡觉" in sent_bodies[0]["req_params"]["additions"] and "additions" not in sent_bodies[1]["req_params"]
                  and abs(BG.today()["tts"] - 10 * 3 / 10000 / BG.CNY_PER_USD) < 1e-12, "朗读按句子内容带语气指令（豆包），平常的句子不带"))
V._synth_edge, V.urllib.request.urlopen = o_edge, o_open
for f in (fa, fb): os.remove(f)
if o_volc: os.environ["VOLC_TTS_API_KEY"] = o_volc
else: del os.environ["VOLC_TTS_API_KEY"]
V._off_until.clear(); BG.LEDGER.unlink(missing_ok=True)

# ---- 18) 麦克风：像人声才算插话；一直响没停顿的标出来并抬高底噪
import numpy as _np
def fake_mic(sig):
    mc = object.__new__(L.Mic); mc.cut, mc.noise, mc.target = False, 200.0, None
    data = _np.concatenate([_np.zeros(8000, _np.int16), sig.astype(_np.int16), _np.zeros(32000, _np.int16)]).tobytes()
    mc.proc = NS(stdout=_io.BytesIO(data)); return mc
def heard(sig, max_len=15.0):
    mc, fired = fake_mic(sig), []
    mc.listen(wait=3, max_len=max_len, on_speech=lambda: fired.append(1))
    return bool(fired), mc
_tt = _np.arange(16000 * 2) / 16000
speechy = 5000 * sum(_np.sin(2 * _np.pi * 150 * k * _tt) / k for k in range(1, 6))       # 有音高的声音：像元音
rng = _np.random.default_rng(1)
clicks = _np.zeros(16000 * 4, _np.float32)
for i in range(0, len(clicks) - 400, 2080): clicks[i:i + 240] = rng.normal(0, 9000, 240)   # 敲键盘：短促的宽带噪声
cough = rng.normal(0, 8000, 8000)
results.append(ok(heard(speechy)[0] and not heard(clicks)[0] and not heard(cough)[0], "插话打断：像人声才算，敲键盘、咳嗽这类噪声不打断"))
_tm = _np.arange(16000 * 12) / 16000
f_music, m_music = heard(4000 * _np.sin(2 * _np.pi * 220 * _tm), max_len=10.0)
results.append(ok(m_music.cut and m_music.noise > 1000 and not heard(speechy)[1].cut, "一直响着没停顿的声音标成截断，并把底噪抬上去"))

# ---- 18b) 按意思判断说完没有（speech/turn.py）：停顿时问 Haiku，说完了马上结束，没说完多等一会儿
def mic_with(sig, tail_sec, verdict):
    mc = object.__new__(L.Mic); mc.cut, mc.noise, mc.target = False, 200.0, None
    data = _np.concatenate([_np.zeros(8000, _np.int16), sig.astype(_np.int16), _np.zeros(int(16000 * tail_sec), _np.int16)]).tobytes()
    mc.proc = NS(stdout=_io.BytesIO(data)); mc.end_verdict = verdict
    return mc
_one = speechy[:16000]
_len = lambda v: len(mic_with(_one, 4, v).listen(wait=3)) / 16000
_t_none, _t_yes, _t_no = _len(lambda: None), _len(lambda: True), _len(lambda: False)
results.append(ok(_t_yes < _t_none - 0.6 and abs(_t_none - _t_yes - (L.END_SILENCE - L.SPEC_PAUSE)) < 0.1 and abs(_t_no - _t_none - (L.END_MAX - L.END_SILENCE)) < 0.1,
                  f"判出说完了就马上结束（{_t_yes:.1f}s），没说完多等到 END_MAX（{_t_no:.1f}s），判不出照旧（{_t_none:.1f}s）"))
_fk = lambda out: Fake([resp([text(out)], "end_turn")])
results.append(ok(TN.finished(_fk("完"), "帮我开一下灯") is True and TN.finished(_fk("没"), "我想那个") is False
                  and TN.finished(NS(messages=NS(create=lambda **k: 1 / 0)), "嗯") is None and TN.finished(_fk("完"), "  ") is None,
                  "Haiku 回「完」算说完、「没」算没说完；出错、空话判不了"))
_fc = _fk("完"); TN.finished(_fc, "火锅", "你晚上想吃什么呀？")
results.append(ok("你晚上想吃什么呀？" in _fc.seen[0]["messages"][0]["content"] and _fc.seen[0]["model"] == TN.MODEL and _fc.seen[0]["max_tokens"] <= 8
                  and TN.last_reply([{"role": "assistant", "content": [text("你晚上想吃什么呀？")]}, {"role": "user", "content": "火锅"}]) == "你晚上想吃什么呀？",
                  "判断时带上她刚说的最后一句（「火锅」这种回答才判得对），用小模型、只回一个字"))
_old_sm = TN.SMART_END; TN.SMART_END = False
results.append(ok(TN.finished(_fk("完"), "帮我开灯") is None, "MONIKA_SMART_END=0：不问 Haiku，只看停顿"))
TN.SMART_END = _old_sm
tm = S.Monika(brain=B.Brain(client=Fake([])), speaker=FakeSpeaker()); tm.emit = lambda t, **d: None
import time as _clock
tm.follow_until, tm.busy = _clock.time() + 60, False
_old_tr, _old_fin = L.transcribe, TN.finished
L.transcribe, TN.finished = (lambda a, wake=False: "我想买那个"), (lambda c, t, b="": t == "我想买那个" and False)
_mic = NS(); _spec = tm._early_stt(_mic); _spec["on"] = True
_mic.on_pause(_np.zeros(16000, _np.float32)); _spec["cur"]["th"].join(2)
for _ in range(50):
    if "end" in _spec["cur"]: break
    _clock.sleep(0.02)
_v_on = _mic.end_verdict(); _spec["on"] = False
results.append(ok(_v_on is False and _mic.end_verdict() is None and _spec["cur"]["text"] == "我想买那个",
                  "停顿时先识别，识别出的文字接着判说完没有，结果交给麦克风；这次 listen 结束后不再用"))
L.transcribe, TN.finished = _old_tr, _old_fin

# ---- 18c) 话交出去以后才判出"没说完"：她先别出声；对方接着说就合成整句，前半句那轮收回
class _CutFake(Fake):
    def create(self, **kw):
        wb2.interrupt(); return super().create(**kw)
wb2 = B.Brain(client=Fake([resp([text("好呀。")], "end_turn")]))
wb2.ask("今天好累")
_n_before = len(wb2.messages)
wb2.client = _CutFake([resp([text("要我帮你")], "end_turn")])
wb2.ask("我想买那个")
_cut_ok = wb2.last_turn and wb2.last_turn["cut"] and not wb2.last_turn["acted"]  # 生成了「要我帮你」但没念出来，也收回
results.append(ok(_cut_ok and wb2.withdraw_last() and len(wb2.messages) == _n_before and not wb2.withdraw_last(),
                  "被后半句打断、没说没做的那半轮能整个收回（只收一次）"))
wb2.last_turn = {"start": _n_before, "cut": True, "acted": True, "said": False}
_n_now = len(wb2.messages)
results.append(ok(not wb2.withdraw_last() and len(wb2.messages) == _n_now, "已经动过手的那轮不收回（做过的事得留在记录里）"))
tm.speaker = FakeSpeaker(); tm.speaker.sounded_since = lambda t: False
tm.brain._turn_tools = []
_now = _clock.time()
tm.handed = {"cmd": "我想买那个。", "t": _now, "box": {"end": False}}
_c1 = tm._continues(_now + 1.0)
_c2 = tm._continues(_now + SV.MERGE_WAIT + 0.5)
tm.handed["box"] = {"end": True}; _c3 = tm._continues(_now + 1.0)
tm.handed["box"] = {"end": False}; tm.brain._turn_tools = [["click", False]]; _c4 = tm._continues(_now + 1.0)
tm.brain._turn_tools = []; tm.speaker.sounded_since = lambda t: True; _c5 = tm._continues(_now + 1.0)
results.append(ok(_c1 and not _c2 and not _c3 and not _c4 and not _c5,
                  "接着说才合并：判了没说完、几秒内开口、她还没出声也没动手；否则当新的一句"))
_subs = []
from concurrent.futures import Future as _Fut
def _fake_submit(text, origin, **k):
    f = _Fut(); f.set_result(""); _subs.append((text, origin, k)); return f
tm.submit, tm._merge_prev = _fake_submit, "我想买那个。"
tm._hand_over(NS(start=lambda: None, stop=lambda: None), "就是上次那个耳机", _now, {"end": True})
results.append(ok(_subs[-1] == ("我想买那个，就是上次那个耳机", "voice", {"merge": True}) and tm._merge_prev is None
                  and tm.handed["box"] is None, "后半句交出去时和前半句合成整句，标明要收回前半句那轮"))
tm.speaker.hold_until = 0.0
_pf = _Fut(); _bx = {}
tm._hold_if_unfinished(_bx, _pf, _now); _bx["end"] = False
for _ in range(40):
    if tm.speaker.hold_until: break
    _clock.sleep(0.02)
_hold = tm.speaker.hold_until
tm.speaker.hold_until = 0.0; _bx2 = {"end": True}
tm._hold_if_unfinished(_bx2, _pf, _now); _clock.sleep(0.15)
results.append(ok(abs(_hold - (_now + SV.MERGE_WAIT)) < 0.01 and tm.speaker.hold_until == 0.0, "判出没说完：她先别出声，留几秒给对方接着说；说完了就不等"))
_pf.set_result("")

# ---- 18d) 先应一声（speech/ack.py）：交话 1 秒还没出声就先"嗯……"，不让对方干等
from speech import ack as AK
results.append(ok(AK.kind_of("帮我打开浏览器") == "do" and AK.kind_of("你觉得这个好看吗") == "ask" and AK.kind_of("今天好累") == "chat"
                  and all(AK.choose("今天好累") != AK.choose("今天好累") for _ in range(10)),
                  "按这句话的样子挑应哪一声（让她做事 / 问她 / 随便说说），同一类不连着重复"))
class _AckSpk(FakeSpeaker):
    def __init__(self): super().__init__(); self.clips, self.hold_until, self.snd = [], 0.0, False
    def play_clip(self, path, text): self.clips.append(text)
    def sounded_since(self, t): return self.snd
_old_ack = (AK.ACK_DELAY, AK.clip)
AK.ACK_DELAY, AK.clip = 0.05, (lambda text: "/x/" + text)
def _acked(setup=lambda sp, f: None):
    sp = _AckSpk(); tm.speaker = sp; f = _Fut(); setup(sp, f)
    tm._ack_later(f, "帮我打开浏览器", _clock.time()); _clock.sleep(0.25)
    return sp.clips
_a1 = _acked()
_a2 = _acked(lambda sp, f: setattr(sp, "snd", True))
_a3 = _acked(lambda sp, f: f.set_result(""))
_a4 = _acked(lambda sp, f: setattr(sp, "hold_until", _clock.time() + 5))
results.append(ok(len(_a1) == 1 and _a1[0] in AK.ACKS["do"] and not _a2 and not _a3 and not _a4,
                  "交话后还没出声就先应一声；已经出声、这轮做完了、在等对方接着说时都不应"))
AK.ACK_DELAY, AK.clip = _old_ack
_ev = []
tm.emit = lambda t, **d: _ev.append((t, d)); tm.speaker = NS(last=(0.6, [0.1, 0.5]))
tm._mark = lambda *a: _ev.append(("mark", {}))
tm._on_speak_start(V.Clip("嗯……"))
results.append(ok(("ack", {"text": "嗯……", "seconds": 0.6, "env": [0.1, 0.5]}) in _ev and not any(t in ("speak", "delta", "mark") for t, _ in _ev),
                  "应的那一声只发 ack（对嘴型），不出字、不算进首句出声的耗时"))
import tempfile as _tf2, queue as _q2
_sp = object.__new__(V.Speaker); _sp.cond, _sp.play_q, _sp.pending, _sp.gen = threading.Condition(), _q2.Queue(), 0, 3
_src = _tf2.mktemp(suffix=".mp3"); open(_src, "wb").write(b"abc")
_sp.play_clip(_src, "嗯……")
_g, _pth, _txt = _sp.play_q.get_nowait()
results.append(ok(_g == 3 and _pth != _src and open(_pth, "rb").read() == b"abc" and getattr(_txt, "clip", False) and _sp.pending == 1 and os.path.exists(_src),
                  "放现成的短音：排进播放队列的是一份拷贝（播完会删），原文件留着"))
os.remove(_pth); os.remove(_src)
# 垫话给正文让路：检查完到排队之间正文来了就不放；排着还没放时正文来了就扔掉；正在放时正文的声音好了就停掉
open(_src, "wb").write(b"abc")
_sp.pending = 1
_sp.play_clip(_src, "嗯……")
_ck1 = _sp.play_q.empty() and _sp.pending == 1
_sp.pending, _sp.hold_until, _sp.said_at, _sp.on_start, _sp.on_end = 0, 0.0, 0.0, (lambda t: _started.append(t)), None
_started = []
_sp.play_clip(_src, "嗯……")
_, _pth, _ = _sp.play_q.queue[0]
_sp.said_at = _clock.time() + 1      # 排队之后来了正文
threading.Thread(target=_sp._play_loop, daemon=True).start()
with _sp.cond:
    _sp.cond.wait_for(lambda: _sp.pending == 0, 3)
_ck2 = _sp.pending == 0 and not _started and not os.path.exists(_pth)
_sp.gen += 1                         # 让上面那个播放线程以后拿到的都是旧代号（这里不再往它的队列放东西）
_sp.play_q = _q2.Queue()
import subprocess as _subp
_pr = _subp.Popen(["sleep", "5"]); _t0 = _clock.time()
_sp.play_q.put((_sp.gen, "/x/正文.mp3", "正文"))
_sp._wait_clip(_pr, _sp.gen, V.Clip("嗯……"))
_ck3 = _pr.wait(1) is not None and _clock.time() - _t0 < 1
_sp.play_q = _q2.Queue(); _sq = _q2.Queue()
_sp.play_q.put((_sp.gen, _sq, "正文"))   # 流式的正文还没收到声音：垫话照常放完
_pr = _subp.Popen(["sleep", "0.3"]); _t0 = _clock.time()
_sp._wait_clip(_pr, _sp.gen, V.Clip("嗯……"))
_ck4 = _pr.returncode == 0 and _clock.time() - _t0 >= 0.25
results.append(ok(_ck1 and _ck2 and _ck3 and _ck4, "垫话给正文让路：已有正文不排、排着时正文来了不放、正文声音好了就停，正文还在合成时照常放完"))
os.remove(_src)

# ---- 18e) 记性和作息像人：自动想起的旧事时间只记个大概；深夜有点倦、早上慢半拍（只影响语气）
from mind import recall as _RC
_td = _d2.date(2026, 12, 17)
_b = lambda d: _RC.blur(f"{d} 21:13 对方：我们去看海吧", d, _td)
results.append(ok(_b("2026-12-15") == "2026-12-15 21:13 对方：我们去看海吧" and _b("2026-11-20") == "11-20 对方：我们去看海吧"
                  and _b("2026-08-03") == "2026-08 对方：我们去看海吧" and _RC.blur("没有日期的", "x", _td) == "没有日期的",
                  "自动想起的旧事：一周内记到几点几分，两个月内只记哪天，更早只记哪个月"))
_r0, _r1, _r2 = ST.rhythm(D(12, 12, 0, 40)), ST.rhythm(D(12, 12, 7, 0)), ST.rhythm(D(12, 12, 16, 0))
_old_rh = ST.RHYTHM; ST.RHYTHM = False; _r3 = ST.rhythm(D(12, 12, 0, 40)); ST.RHYTHM = _old_rh
results.append(ok("倦" in _r0 and "别因此催对方睡觉" in _r0 and "刚醒" in _r1 and _r2 == "" and _r3 == "" and "倦" in ST.text(D(12, 12, 0, 40)),
                  "她自己的作息：深夜有点倦（不拿来催睡）、早上慢半拍、白天正常；可以关掉"))

# ---- 19) 关于她自己的记忆（me）
results.append(ok(memory.write("likes-rainy-days", "Monika 喜欢下雨天", "me", "我说过喜欢下雨天，喜欢听雨声").startswith("已新增")
                  and "[me] likes-rainy-days" in B.build_system() and "me" in CS.SCHEMA["properties"]["memories"]["items"]["properties"]["type"]["enum"]
                  and "me=你自己的事" in B.ABILITIES, "她自己的事可以记成 me，进索引，整理时也能补记"))
memory.forget("likes-rainy-days")

# ---- 20) 语音服务：打字那轮也朗读；她说完话（回答/主动开口）后开免唤醒窗口；没本地模型时上传有上限；麦克风断了重连
vspk = FakeSpeaker()
vm = S.Monika(brain=B.Brain(client=Fake([resp([text("好呀。我在呢。")], "end_turn"), resp([text("好久没听你说话啦")], "end_turn")])), speaker=vspk)
vm.emit = lambda t, **d: None
vm.use_voice, vm.mic = True, object()
_th2.Thread(target=vm.worker, daemon=True).start()
vm.brain.client.script.insert(0, resp([text("嗯嗯，看到啦。")], "end_turn"))
SV.AUTO_FOLLOW = True
vm.submit("在吗", "client").result(timeout=5)
results.append(ok(vspk.said == [] and not vm.speak_typed, "纯文字聊天（默认）：打字那轮不念出来"))
vm.set_speak_typed(True)
results.append(ok((tmp / "speak_typed").read_text() == "1", "打字念不念的开关记下来"))
vm.submit("你好", "client").result(timeout=5)
typed_ok = vspk.said == ["好呀。", "我在呢。"] and vm.follow_until > _t.time() + SV.FOLLOWUP_SECONDS - 3
vm.follow_until = 0.0; vspk.said.clear(); notes.clear()
vm.submit(PA.prompt("x"), "proactive").result(timeout=5)
results.append(ok(typed_ok and vspk.said == ["好久没听你说话啦"] and vm.follow_until > _t.time(), "开着语音：打字那轮也念出来；她说完（含主动开口）后不用喊名字就能接话"))
quota = [vm._wake_quota() for _ in range(SV.WAKE_UPLOADS + 2)]
results.append(ok(all(quota[:SV.WAKE_UPLOADS]) and not any(quota[SV.WAKE_UPLOADS:]) and vm.wake_paused, "没有本地唤醒模型：5 分钟内上传去认唤醒词的次数有上限"))
class _Stop(BaseException): pass
tries = []
def flaky_session():
    tries.append(1)
    if len(tries) < 3: raise RuntimeError("麦克风流中断（pw-record 退出）")
    raise _Stop()
vm._voice_session = flaky_session
o_time, o_groq = SV.time, os.environ.get("GROQ_API_KEY")
SV.time = NS(time=_t.time, sleep=lambda sec: None); os.environ["GROQ_API_KEY"] = "k"
try: vm.voice_loop()
except _Stop: pass
SV.time = o_time
if o_groq: os.environ["GROQ_API_KEY"] = o_groq
else: del os.environ["GROQ_API_KEY"]
results.append(ok(len(tries) == 3, "麦克风断了：语音线程不退出，等一下重连"))

# 重启后接上刚才的对话
import datetime as _dt
for _f in memory.SESS.glob("*.jsonl"): _f.unlink()
_n = _dt.datetime.now()
def _row(sec, role, t): return _js.dumps({"t": (_n - _dt.timedelta(seconds=sec)).isoformat(timespec="seconds"), "role": role, "text": t}, ensure_ascii=False)
(memory.SESS / f"{_n.date().isoformat()}.jsonl").write_text("\n".join([
    _row(9000, "user", "很久以前的话"), _row(8990, "assistant", "很久以前的回答"),
    _row(300, "user", "转写老是错"), _row(290, "assistant", "是麦克风的问题吧"),
    _row(200, "user", "【定时任务】喝水"), _row(190, "assistant", "该喝水啦"),
    _row(100, "user", "啊"), _row(95, "user", "好烦"), _row(90, "assistant", "慢慢来"), _row(20, "user", "没回答的一句")]) + "\n", encoding="utf-8")
rt = memory.recent_turns(1800)
results.append(ok([m["role"] for m in rt] == ["user", "assistant", "user", "assistant"] and rt[0]["content"] == "转写老是错"
                  and rt[2]["content"] == "啊\n好烦" and "喝水" not in str(rt), "重启接话：只要这一段、交替、去掉定时任务和没回答的"))
results.append(ok(memory.recent_turns(10) == [], "重启接话：最后一句太久以前就不接"))
rb = B.Brain(client=Fake([resp([text("嗯")], "end_turn")]))
rb.resume = True
rb.ask("还在吗")
results.append(ok(len(rb.client.seen[0]["messages"]) == 7 and rb.client.seen[0]["messages"][0]["content"] == "很久以前的话", "重启接话：默认不清空，新启动的第一轮接上之前的对话（几天以内）"))
B.CONTEXT_IDLE_RESET = 1800
rb = B.Brain(client=Fake([resp([text("嗯")], "end_turn")])); rb.resume = True
rb.ask("还在吗")
B.CONTEXT_IDLE_RESET = 0
results.append(ok(rb.client.seen[0]["messages"][0]["content"] == "转写老是错", "重启接话：设了停聊清空时只接那一段"))

# 快捷键"现在就听"
lm = S.Monika(brain=B.Brain(client=Fake([])))
lev = []; lm.emit = lambda t, **d: lev.append((t, d))
lm.listen_now()
results.append(ok(lev and lev[0][0] == "error" and lm.follow_until == 0, "快捷键听：没开语音时只报一条 error"))
lm.use_voice, lm.mic = True, object(); del lev[:]
lm.listen_now()
results.append(ok(lm.follow_until > __import__('time').time() + 5 and ("state", {"state": "listening"}) in lev, "快捷键听：打开免唤醒窗口并显示在听"))

# 识别幻觉
results.append(ok(L.clean("词曲 李宗盛") == "" and L.clean("Og hann er það er alveg?") == "" and L.clean("hey") == "hey"
                  and L.clean("帮我打开谷歌浏览器。") == "帮我打开谷歌浏览器。" and L.clean("打开 YouTube") == "打开 YouTube",
                  "识别幻觉：片尾字幕那类的话、被听成外语的丢掉，正常的话留着"))

# 朗读的音量曲线（对嘴型用）
import wave as _wv
_p = os.path.join(tmp, "env.wav")
with _wv.open(_p, "wb") as _w:
    _w.setnchannels(1); _w.setsampwidth(2); _w.setframerate(16000)
    _t = _np.arange(16000) / 16000
    _w.writeframes((_np.concatenate([_np.sin(_t * 2 * _np.pi * 220) * 20000, _np.zeros(16000)])).astype(_np.int16).tobytes())
_sec, _env = V.envelope(_p)
results.append(ok(abs(_sec - 2.0) < 0.1 and len(_env) in (39, 40, 41) and min(_env[2:18]) > 0.8 and max(_env[22:]) < 0.05, "音量曲线：响的地方接近 1，静音接近 0"))
results.append(ok(V.envelope(os.path.join(tmp, "没有这个文件.mp3")) == (0.0, []), "音量曲线：解不出来不报错"))

# ---- 检查后修的四个问题
import time as _tm
# tasks.json 坏了：留备份，不是悄悄当成空的再盖掉
TK.FILE.write_text("[{坏的", encoding="utf-8")
results.append(ok(TK._load() == [] and any("坏的" in f.read_text(encoding="utf-8") for f in TK.FILE.parent.glob("tasks.json.bad-*")),
                  "tasks.json 读不出来：原文件另存一份"))
TK.FILE.unlink(missing_ok=True)

# run_shell：后台程序不拖住返回；超时、打断都会停
_t0 = _tm.time()
_r = EX.run_shell("sleep 5 & echo started")
results.append(ok("started" in _r and "[exit 0]" in _r and _tm.time() - _t0 < 2, "run_shell：用 & 起的后台程序不用等它退出"))
_t0 = _tm.time()
_r = EX.run_shell("echo before; sleep 5", timeout=0.3)
results.append(ok("被终止" in _r and "before" in _r and _tm.time() - _t0 < 2, "run_shell：超时就停，已有的输出带回来"))
_ev = _th2.Event(); _ev.set()
_t0 = _tm.time()
results.append(ok("打断" in EX.run_shell("sleep 5", _ev) and _tm.time() - _t0 < 2, "run_shell：打断时命令马上停"))

# 打开网址/启动浏览器的程序放到后台、马上返回：不管命令怎么写（连着 && sleep、管道），都不等它，超时也杀不到它
_bin = tmp / "fakebin"; _bin.mkdir(exist_ok=True)
(_bin / "xdg-open").write_text("#!/bin/sh\nsleep 5\n"); (_bin / "xdg-open").chmod(0o755)  # 假的：像浏览器没开时那样挂着
_old_env = EX.shell_env
EX.shell_env = lambda: {**_old_env(), "PATH": f"{_bin}:{os.environ['PATH']}"}
_t0 = _tm.time()
_r = EX.run_shell('xdg-open "https://www.youtube.com" && echo opened | cat')
_fast = _tm.time() - _t0
_t0 = _tm.time()
_r2 = EX.run_shell("true; sleep 2")
EX.shell_env = _old_env
results.append(ok(_fast < 1.5 and "opened" in _r and _tm.time() - _t0 >= 1.8,
                  "xdg-open 这类打开程序放到后台马上返回（连着别的命令也一样）；普通命令照常等"))

# 语音确认：没听清再问一次，不当成拒绝
class _FakeMic:
    def start(self): pass
    def listen(self, wait=None, max_len=15.0, on_speech=None): return _np.zeros(16000, dtype=_np.float32)
_heard, _old_tr = [], L.transcribe
L.transcribe = lambda audio, wake=False: _heard.pop(0)
mv = S.Monika(brain=B.Brain(client=Fake([])))
_evs = []
mv.emit = lambda t, **d: _evs.append((t, d))
mv.mic, mv.origin = _FakeMic(), "voice"
_heard[:] = ["", "确认"]
results.append(ok(mv.confirm("删文件") is True and _evs[-1][1]["by"] == "voice" and not _heard, "语音确认：第一次没听清，再问一次听到确认就执行"))
_heard[:] = ["。", ""]
results.append(ok(mv.confirm("删文件") is False and _evs[-1][1]["by"] == "unheard", "语音确认：两次都没听清才取消，记成没听清而不是拒绝"))
_heard[:] = ["不要"]
results.append(ok(mv.confirm("删文件") is False and _evs[-1][1]["by"] == "voice" and not _heard, "语音确认：说了不要就不再问"))
mv.origin, mv.speak_typed = "client", True
_heard[:] = ["确认"]
results.append(ok(mv.confirm("关标签页") is True and _evs[-1][1]["by"] == "voice", "打字那轮也念出来时，确认也能用说的"))
mv.speak_typed, _clients0 = False, mv.clients
mv.clients = set()
_heard[:] = ["确认"]
results.append(ok(mv.confirm("关标签页") is False and _evs[-1][1]["by"] == "no-client" and _heard == ["确认"], "纯文字聊天：打字那轮的确认不念出来问，只弹按钮"))
mv.clients = _clients0
L.transcribe = _old_tr

# 定时任务那轮，对方不在电脑前：风险操作直接不做，不干等确认超时
mv.mic, mv.origin, mv.clients = None, "task", {object()}
_now = _tm.time()
PR._s.clear(); PR._s.update(sig=None, last_active=_now - 3600, since=_now - 7200, back_at=_now - 7200, back_after=0.0, app="", app_since=_now)
_t0 = _tm.time()
results.append(ok(mv.confirm("发邮件") is False and _evs[-1][1]["by"] == "away" and _tm.time() - _t0 < 1, "任务轮对方不在：风险操作马上拒绝，不占着队列"))
PR._s["last_active"] = _now
S.CONFIRM_TIMEOUT, _old_ct = 0.2, S.CONFIRM_TIMEOUT
results.append(ok(mv.confirm("发邮件") is False and _evs[-1][1]["by"] == "timeout", "任务轮对方在电脑前：照旧弹确认等回答"))
S.CONFIRM_TIMEOUT = _old_ct
PR.reset()

# 〔动作〕标记：大模型按心情选动作，标记不显示、不朗读，变成 avatar 事件；被切在两段 delta 中间也行
_mev = []
_mf = B.MoodFilter(lambda k, **kw: _mev.append((k, kw)))
_out = _mf.feed("〔smi") + _mf.feed("le〕好呀，") + _mf.feed("〔none〕今天〔这不是标记〕") + _mf.flush()
results.append(ok(_out == "好呀，今天〔这不是标记〕" and _mev == [("avatar", {"form": "smile", "mood": True})],
                  "动作标记：摘掉 〔smile〕〔none〕，只发一次 avatar 事件，普通的〔〕原样留着"))
results.append(ok(B.strip_moods("〔shy〕才没有") == "才没有" and "〔smile〕" in B.ABILITIES and "{MOODS_TEXT}" not in B.ABILITIES,
                  "动作标记：最终回答里也去掉；system 里列出了可选动作"))
