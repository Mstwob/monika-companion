"""离线测试第 7 部分：24 小时自激模拟、体积护栏。
由 dev/offline_test.py 在同一个命名空间里按顺序执行（用到前面部分建的假 client、临时目录、打的补丁），不单独跑。"""
# flake8: noqa
# ---- 24 小时自激模拟：对方一整天不说话（白天在电脑前、中午和夜里走开），定时任务每 5 分钟一次、陪看、主动开口、自己做事、整理记忆都开着。
# 一个自主循环写下的东西不能变成另一个循环的触发条件（曾经定时任务让整理记忆跑了 135 次）。以后加新的自主循环，在这里加上它
import types as _ty, datetime as _rdt, time as _tS
from mind import offsite as _OF
class _Clk: now = _rdt.datetime(2026, 12, 21, 0, 0)
class _FDT(_rdt.datetime):
    @classmethod
    def now(cls, tz=None): return _Clk.now
class _FD(_rdt.date):
    @classmethod
    def today(cls): return _Clk.now.date()
_shim = _ty.SimpleNamespace(**{k: getattr(_rdt, k) for k in dir(_rdt) if not k.startswith("__")}); _shim.datetime, _shim.date = _FDT, _FD
_dt_mods = [memory, ST, PA, CS, RC]
_sv = dict(dt={m: m.dt for m in _dt_mods}, tk=TK.datetime, paths=(memory.MEM, memory.SESS, TK.FILE, CS.WATERMARK), snap=PR.snapshot,
           cap=SC.capture_window, se=SE.snapshot, ask=CS._ask, remote=_OF.REMOTE, notify=S.notify)
for _m in _dt_mods: _m.dt = _shim
TK.datetime = _FDT
memory.MEM, memory.SESS, TK.FILE, CS.WATERMARK = tmp / "sim_mem", tmp / "sim_sess", tmp / "sim_tasks.json", tmp / "sim_wm"
CS._fail.update(n=0, until=None); _OF.REMOTE = ""
_cons = []
CS._ask = lambda client, day, entries: (_cons.append((_Clk.now, len(entries))), {"summary": "", "memories": [], "forget": []})[1]
def _sim_snap(*_a):
    h = _Clk.now.hour
    at = 8 <= h < 13 or 16 <= h < 23
    return {"active": at, "present": at, "idle": 5 if at else 3600, "app": "mpv" if at else "", "app_for": 600, "back_after": 0, "back_ago": 99999}
PR.snapshot, SC.capture_window, SE.snapshot, S.notify = _sim_snap, (lambda *a, **k: (None, "")), (lambda: {}), (lambda t: None)
TK.add("看一眼下载进度", "interval", minutes=5, now=_Clk.now)
ST.add_want("给对方找一首新歌", kind="do", now=_Clk.now)
_sb = B.Brain(client=Fake([resp([text("嗯，好的")], "end_turn") for _ in range(3000)]))
_kinds = []
_ask0 = _sb.ask
_sb.ask = lambda text, kind="user", *a, **k: (_kinds.append((_Clk.now, kind, getattr(text, "together", False))), _ask0(text, kind, *a, **k))[1]
_sm = S.Monika(brain=_sb); _sm.emit = lambda *a, **k: None
_th2.Thread(target=_sm.worker, daemon=True).start()
_futs = []
_sub0 = _sm.submit
_sm.submit = lambda *a, **k: (_f := _sub0(*a, **k), _futs.append(_f))[0]
def _sim_until(end):
    while _Clk.now < end:
        if _Clk.now.hour == 9 and _Clk.now.minute == 0 and _Clk.now.second == 0:
            ST.set_together("一部动画", now=_Clk.now)   # 9 点开始陪看（对方说的那句不在模拟里）
        for job in (_sm.check_tasks, _sm.tidy_memory, _sm.reach_out):
            job(_Clk.now)
            while _futs:
                _futs.pop().result(timeout=20)
        _Clk.now += _rdt.timedelta(seconds=15)
_t0s = _tS.time()
_sim_until(_rdt.datetime(2026, 12, 22, 0, 0))
_day = [k for k in _kinds if k[0] < _rdt.datetime(2026, 12, 22)]
_n = lambda kind, tog=None: sum(1 for _, k, t in _day if k == kind and (tog is None or t == tog))
_sess_rows = [r for f in memory.SESS.glob("*.jsonl") for r in memory._jsonl(f)]
results.append(ok(not _cons and ST.load().get("last_user_at", "") == "" and not any(memory.from_person(r) for r in _sess_rows)
                  and all(r.get("via") in memory.TURNS for r in _sess_rows),
                  f"24 小时模拟：对方没说话，整理记忆 0 次（她自己的 {len(_day)} 轮都不算聊过），对话记录每行都标了来源"))
results.append(ok(_n("task") == 24 * 12 - 1 and _n("proactive", False) <= PA.MAX_PER_DAY and 1 <= _n("proactive", True) <= PA.TOGETHER_MAX
                  and _n("self") <= PA.SELF_MAX + PA.BROWSE_MAX
                  and all(_rdt.datetime(2026, 12, 21, 9) <= t < _rdt.datetime(2026, 12, 21, 12, 1) for t, k, tog in _day if tog),
                  f"24 小时模拟：各循环都在上限内（定时任务 {_n('task')}、主动开口 {_n('proactive', False)}、陪看 {_n('proactive', True)}、自己做事 {_n('self')}）"))
_Clk.now = _rdt.datetime(2026, 12, 22, 20, 0)
_sm.submit("我回来啦", "client").result(timeout=20)
_sim_until(_rdt.datetime(2026, 12, 22, 21, 30))
results.append(ok(len(_cons) == 1 and _cons[0][0] < _rdt.datetime(2026, 12, 22, 20, 5) and ST.load()["last_user_at"].startswith("2026-12-22 20:00"),
                  "对方说了一句：停聊 2 分钟后整理一次，只整理有对方说话的那段（前一整天她自己的巡看跳过），之后定时任务照跑也不再整理"))
for _m, _d in _sv["dt"].items(): _m.dt = _d
TK.datetime = _sv["tk"]
memory.MEM, memory.SESS, TK.FILE, CS.WATERMARK = _sv["paths"]
PR.snapshot, SC.capture_window, SE.snapshot, CS._ask, _OF.REMOTE, S.notify = _sv["snap"], _sv["cap"], _sv["se"], _sv["ask"], _sv["remote"], _sv["notify"]
CS._fail.update(n=0, until=None)
print(f"（24 小时模拟用了 {_tS.time() - _t0s:.0f} 秒）")

# ---- 体积护栏（控制技术债）：她运行时的代码（不含 dev/）一个文件不超过 1000 行、一个函数不超过 100 行。
# 已经超的列在 _SIZE_OK 里，上限就是现在的长度：只许变短，拆小了就把这一项删掉
import ast as _ast9
FILE_MAX, FUNC_MAX = 1000, 100
_SIZE_OK: dict = {}
_too_big = []
for _p9 in sorted(p for p in ASSIST.rglob("*.py") if not {".venv", "dev", "__pycache__"} & set(p.relative_to(ASSIST).parts)):
    _src9 = _p9.read_text(encoding="utf-8")
    if _src9.count("\n") > FILE_MAX:
        _too_big.append(f"{_p9.relative_to(ASSIST).as_posix()} {_src9.count(chr(10))} 行")
    _t9 = _ast9.parse(_src9)
    _cls9 = {f: c.name for c in _ast9.walk(_t9) if isinstance(c, _ast9.ClassDef) for f in c.body}
    for _f9 in _ast9.walk(_t9):
        if isinstance(_f9, (_ast9.FunctionDef, _ast9.AsyncFunctionDef)):
            _k9 = f"{_p9.relative_to(ASSIST).as_posix()}:{_cls9[_f9] + '.' if _f9 in _cls9 else ''}{_f9.name}"
            _n9 = _f9.end_lineno - _f9.lineno + 1
            if _n9 > _SIZE_OK.get(_k9, FUNC_MAX):
                _too_big.append(f"{_k9} {_n9} 行")
results.append(ok(not _too_big, f"体积护栏：文件 ≤ {FILE_MAX} 行、函数 ≤ {FUNC_MAX} 行（已超的只许变短）{_too_big or ''}"))
