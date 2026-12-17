"""离线测试（用法：.venv/bin/python dev/offline_test.py）。不调用任何 API、不开麦克风、不碰真实 memory/。
覆盖：记忆模块、工具循环、风险确认、thinking 签名、唤醒词、后台服务（WebSocket 事件、确认、鉴权）。"""
import asyncio, os, sys, tempfile
from pathlib import Path
from types import SimpleNamespace as NS

ASSIST = Path(__file__).resolve().parent.parent  # assistant/（开发脚本放在 assistant/dev/ 里）
sys.path.insert(0, str(ASSIST))
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-fake")
from mind import memory
from core import brain as B
from core import history as H
_nostamp = lambda c: B.STAMP_RE.sub("", c)  # 去掉程序加在对方每句话前面的时间
from core import executor as EX
from speech import voice as V
from speech import listen as L
from speech import session as SV
from speech import turn as TN

tmp = Path(tempfile.mkdtemp(prefix="monika-test-"))  # 不碰真实的 memory/ 和 sessions/
V.ENGINE_FILE, V.ENGINE = tmp / "tts_engine", V.TTS_ENGINE  # 不受形象窗口上选的朗读引擎影响
for _k in ("MINIMAX_API_KEY", "VOLC_TTS_API_KEY"):  # .env 里真的朗读 key 拿掉：测试里要用的自己设假的，绝不走到真接口
    os.environ.pop(_k, None)
B.MODEL_FILE, B.MODEL_KEY = tmp / "model", "default"  # 也不受形象窗口上选的模型影响
memory.MEM, memory.SESS = tmp / "memory", tmp / "sessions"
memory.BACKUPS = tmp / "memory_backups"  # 备份也写临时目录
EX.LOG_DIR = tmp / "logs"  # 操作日志也写临时目录
from core import budget as BG
from skills import tasks as TK
BG.LEDGER, TK.FILE = tmp / "spend.json", tmp / "tasks.json"  # 花费账本、定时任务也写临时目录
from mind import consolidate as CS
CS.WATERMARK = tmp / "consolidated_until"
CS.REFLECTED, CS.DEEP = tmp / "reflected_on", False  # 反思和周月摘要最后单独测（假 client 的回答是按脚本数好的）
from mind import recall as RC
RC.DB, RC.EMBED = tmp / "recall.db", False   # 向量缓存写临时目录；测试里不加载真的向量模型
H.EARLIER_FILE = tmp / "earlier.json"
from core import job as JB
from hands import browser as BW
from skills import claude_log as CL
CL.ROOT = tmp / "claude-projects"  # 不读真的 Claude Code 对话记录
CL.DESKTOP = tmp / "claude-desktop"  # 也不读真的桌面端对话信息
JB.FILE = tmp / "job.json"  # 长任务的进度也写临时目录
from skills import ledger as LG
LG.FILE = tmp / "ledger.csv"  # 账本也写临时目录
from skills import table as TB
from skills import script as SCR
TB.DIR, SCR.DIR = tmp / "tables", tmp / "scripts"  # 记录表和脚本也写临时目录
from mind import offsite as OS
OS.REMOTE, OS.STAMP, OS.GNUPG, OS.REPO = "", tmp / "offsite_last", tmp / "gnupg", tmp / "offsite"  # 绝不往真的备份仓库推
V.speak = lambda t: None  # 测试里不出声
from hands import computer as _CL
_CL.screen_locked = lambda: False  # 不看真的锁屏（对方离开电脑时真锁着，按键用例全会被拦）；锁屏的用例自己设
from perception import senses as SE
SE.IRQ_FILE = tmp / "no-interrupts"  # 不读真的键盘中断（测试跑着时有人打字，"有没有动静"就不准了）
SE._media = SE._audio = SE._battery = lambda: ""  # 不读真的播放器、声卡、电池；感知的用例自己设
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
results = []
H.COMPACT = False  # 上下文压缩会另起线程调 client；最后单独测
B.CONTEXT_IDLE_RESET = 0  # 默认不清空上下文；个别用例自己设
B.REPLAN = False  # 前面这些用例一问一答地喂假回答；“先想再动手”在最后单独测

# ---- 各部分按顺序在这个命名空间里执行（后面的部分会用到前面建的东西，顺序不能换）
PARTS = ['t1_core.py', 't2_service.py', 't3_voice.py', 't4_computer.py', 't5_memory.py', 't6_autonomy.py', 't7_sim.py']
for _part in PARTS:
    _pp = ASSIST / "dev" / "offline" / _part
    exec(compile(_pp.read_text(encoding="utf-8"), str(_pp), "exec"), globals())

print(f"\n{sum(results)}/{len(results)} 通过；临时目录 {tmp}")
sys.exit(0 if all(results) else 1)
