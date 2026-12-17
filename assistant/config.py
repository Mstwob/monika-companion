"""配置：读 .env，集中放常量。其他模块都从这里取。"""
import os
from pathlib import Path

BASE = Path(__file__).parent   # 代码所在目录（persona.md、screen_blocklist.txt、.env 在这里）
# 她的数据（记忆、对话、日志、定时任务、运行时文件）不放在代码目录里，免得哪天随代码一起被提交出去。
# MONIKA_DATA 可以另指（环境变量里设，.env 里设不管用：.env 在下面才读）。
DATA = Path(os.environ.get("MONIKA_DATA") or Path.home() / ".local/share/monika")
# 她自己那个浏览器的资料目录（登录状态在这里）。沙箱要把它盖住，所以只在这里定一次
BROWSER_PROFILE = Path(os.environ.get("MONIKA_BROWSER_PROFILE") or DATA / "chrome")


def load_env(path: Path = BASE / ".env") -> None:
    """读取项目里的 .env（KEY=VALUE）。.env 里填了的值优先于终端环境变量，
    这样终端里残留的旧 key 不会把它盖掉。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if v:
            os.environ[k] = v


load_env()

MODEL = os.environ.get("VA_MODEL", "claude-haiku-5-5")
WHISPER_MODEL = os.environ.get("VA_WHISPER", "base")  # 本地唤醒检测用的模型（没下载好就依次试 base、tiny、small 里有的；都没有就走 Groq）
GROQ_MODEL = os.environ.get("VA_GROQ_MODEL", "whisper-large-v3-turbo")  # 实测 6 句：turbo 错 2 字、large-v3 错 1 字；但 large-v3 在几乎没声音的片段上编出过"MING PAO CANADA"，所以还用 turbo
VOICE = os.environ.get("VA_VOICE", "zh-CN-XiaoxiaoNeural")
# 朗读引擎：有 VOLC_TTS_API_KEY 用豆包，其次 MINIMAX_API_KEY 用 MiniMax，都没有或出错退回 edge-tts。
# MONIKA_TTS=doubao / minimax / edge 只用指定的那家（出错仍退回 edge-tts）。
TTS_ENGINE = os.environ.get("MONIKA_TTS", "auto").lower()
TTS_MODEL = os.environ.get("MONIKA_TTS_MODEL", "speech-2.8-turbo")
TTS_VOICE_EN = os.environ.get("MONIKA_TTS_VOICE_EN", "Charming_Lady")  # 她整句说英文时用的音色
TTS_VOICE = os.environ.get("MONIKA_TTS_VOICE", "Chinese (Mandarin)_Gentle_Senior")  # 温柔学姐。系统音色 ID，或自己克隆/设计的音色 ID
DOUBAO_VOICE = os.environ.get("MONIKA_DOUBAO_VOICE", "zh_female_tianmeixiaoyuan_uranus_bigtts")  # 豆包 2.0 甜美小源
TTS_SPEED = float(os.environ.get("MONIKA_TTS_SPEED", "1.0"))      # 0.5–2
TTS_EMOTION = os.environ.get("MONIKA_TTS_EMOTION", "")            # 可选：happy / sad / calm / whisper 等，空 = 让模型自己定
# 麦克风音量：这台机器的数字麦克风开到 100% 录到的几乎全是电路噪声，25% 左右才听得清人声。
# 别的程序（浏览器的自动增益等）会把它调回去，所以语音模式每次启动都设一次。0 = 不管。
# 回声消除默认关：它的降噪把人声压得很低，这台机器上经它处理后喊她常常没反应、指令听不全；
# 直接听原始麦克风时实测 6 句的错字率是 1–2%。代价：她说话时不能用语音插话打断（cli /stop 和快捷键仍可以）。
# 戴耳机时可以设 MONIKA_ECHO_CANCEL=1 再试。
ECHO_CANCEL = os.environ.get("MONIKA_ECHO_CANCEL", "0") == "1"
MIC_SOURCE = os.environ.get("MONIKA_MIC", "")  # 指定录音设备（pactl list sources short 里的名字）；空 = 自动（见 listen.pick_mic）
# 蓝牙耳机的麦克风贴着嘴，100% / 50% 时人声顶满量程（念句子错字率 52–90%），30% 时说话音量约 7400、Groq 0 错字。
BT_MIC_VOLUME = float(os.environ.get("MONIKA_BT_MIC_VOLUME", "0.30"))
MIC_VOLUME = float(os.environ.get("MONIKA_MIC_VOLUME", "0.25"))
RATE = 16000
FRAME = 480  # 30ms
# 她说完话后多久之内不用再喊唤醒词就能接话（她主动说话、提醒之后也算）。太长的话旁人说话、电视声也会被当成对她说的
# 一句话说完后停多久算说完（秒）。0.8 时说话中间想一下就被切成两句分别发出去；太长她开口就慢。
END_SILENCE = float(os.environ.get("MONIKA_END_SILENCE", "1.2"))
# 按意思判断说完没有（speech/turn.py）：停顿时问 Haiku 这句说完了没有，说完了马上接话，没说完最多等 END_MAX 秒。0 = 只看停顿
SMART_END = os.environ.get("MONIKA_SMART_END", "1") != "0"
END_MAX = float(os.environ.get("MONIKA_END_MAX", "3.0"))
# 话交给她以后 Haiku 才判出"没说完"：她先别出声这么多秒；对方在这段时间里接着说，就把两段合成一句重新交给她
MERGE_WAIT = float(os.environ.get("MONIKA_MERGE_WAIT", "2.0"))
# 她说话时能不能直接开口打断：auto = 开了回声消除、或者声音从耳机出（麦克风听不到她自己）时可以；1 = 总是；0 = 不行
BARGE_IN = os.environ.get("MONIKA_BARGE_IN", "auto")
FOLLOWUP_SECONDS = int(os.environ.get("MONIKA_FOLLOW_SECONDS", "15"))
# 只用快捷键叫她（默认）：待机时不听名字，她说完也不接着听，她做事时也不听插话；
# 每次说话先按 Super+Z（cli.py --listen），停下用 Super+Shift+Z（cli.py --stop）。MONIKA_WAKE=1 恢复喊名字唤醒
WAKE_WORD = os.environ.get("MONIKA_WAKE", "0") == "1"
AUTO_FOLLOW = os.environ.get("MONIKA_AUTO_FOLLOW", "1" if WAKE_WORD else "0") == "1"   # 她说完后不用再按/喊就能接话
SPEAK_TYPED = os.environ.get("MONIKA_SPEAK_TYPED", "0") == "1"   # 打字的那轮也念出来（默认不念；形象窗口上的开关记在 .runtime/speak_typed，优先于它）
WAKE_MAX_LEN = 10.0   # 待机时一段声音超过这么久还没停顿：是音乐/视频，不是在叫她，不拿去识别
WAKE_UPLOADS = int(os.environ.get("MONIKA_WAKE_UPLOADS", "20"))  # 没有本地唤醒模型时，5 分钟内最多上传这么多段没叫到她的声音（0 = 不限）
TTS_AUTO_EMOTION = os.environ.get("MONIKA_TTS_AUTO_EMOTION", "1") != "0"  # 朗读时按句子内容带语气（只对豆包生效）
SESSION_IDLE_RESET = 120  # 停聊多久算"这段对话结束了"：之后整理记忆、写日记
# 闲聊用的模型（操作电脑、定时任务仍用 MODEL）。MONIKA_CHAT_MODEL=off 就全部用 MODEL。
CHAT_MODEL = os.environ.get("MONIKA_CHAT_MODEL", "claude-sonnet-5-5")
if CHAT_MODEL.lower() in ("off", "same", "none"):
    CHAT_MODEL = MODEL
# 要动手（操作电脑、跑命令、设任务）的轮次，动手前带着思考重新想一遍用的模型。默认和闲聊模型一样；
# 想让"理解对方要什么"更准又不想闲聊变贵，可以只把这个设成更强的模型（比如 claude-sonnet-5-5），只有要动手的轮次才用到它。
PLAN_MODEL = os.environ.get("MONIKA_PLAN_MODEL", "") or CHAT_MODEL
# 多久没说话才清空对话上下文（分钟）。清空后靠日记和"上次聊到的最后几句"接上。
CONTEXT_IDLE_RESET = int(os.environ.get("MONIKA_CONTEXT_MINUTES", "0")) * 60  # 停聊多久清空上下文；0 = 不清空（默认：她不该忘）

# 后台服务
HOST = "127.0.0.1"  # 只听本机
PORT = int(os.environ.get("MONIKA_PORT", "8765"))
RUNTIME = DATA / ".runtime"          # 运行时文件（token、花费、缓存、服务日志）
TOKEN_FILE = RUNTIME / "token"
CONFIRM_TIMEOUT = 120  # 客户端确认等多久，超时当作拒绝
