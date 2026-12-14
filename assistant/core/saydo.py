"""说到做到：一轮回答结束时，用代码对一下她嘴上说的和这一轮真调过的工具。

她说"我记下啦"却没调 write_memory、说"到时候提醒你"却没调 schedule_task、说"回头帮你找找"却没记成自己要做的事、
说"已经帮你关掉了"这一轮却一个工具都没用——这些都是说了没做。对不上时 brain 给她补一次机会：要做就现在调工具做，
做不了就跟对方改口。一轮只查一次，不调 Claude、不花钱。

只认她自己"做完了/会去做"的说法；问句（"要我记下来吗？"）、否定（"还没记"）、说对方的（"你已经发了"）不算。
这不是"对方说了某句话就怎样"的规则：查的是她自己的话和她自己的动作对不对得上。
"""
import re

MEMORY_TOOLS = {"write_memory", "ledger", "table", "my_wants", "schedule_task", "job", "forget_memory"}
REMIND_TOOLS = {"schedule_task"}
LATER_TOOLS = {"my_wants", "schedule_task", "job"}
# 只是看看、查查的工具：她说"已经帮你关掉了/发出去了"时，这一轮只用过这些不算做了（要有一次成功的、真动手的操作）
LOOK_ONLY = {"look_screen", "list_windows", "search_memory", "read_memory", "list_tasks", "claude_sessions", "web_search", "avatar"}

# (名字, 正则, 需要的工具（None = 这一轮随便用过一个工具就算）, 给她的提示)
CHECKS = [
    ("memory", re.compile(r"(记下|记住|记好|记上|写进(记忆|本子|小本本)|存好)(来)?(了|啦|咯|喽)"), MEMORY_TOOLS,
     "这一轮没有调用 write_memory（也没记进账本、记录表）"),
    ("remind", re.compile(r"(到时候|到点|时间到了?|明天|今晚|晚上|早上|待会儿?|等会儿?|一会儿|[\d一二两三四五六七八九十半]+\s*(点|分钟|小时)(半|后|以后)?)"
                          r"[^。！？!?\n]{0,8}(提醒|叫|喊)你"
                          r"|(提醒|闹钟|定时)[^。！？!?\n]{0,4}(设|定|弄)好了|设(了|好了)(一个|个)?(提醒|闹钟|定时)"), REMIND_TOOLS,
     "这一轮没有调用 schedule_task，到时候不会有任何东西提醒"),
    ("later", re.compile(r"(回头|晚点|晚些|待会儿?|等会儿?|有空(的时候)?|下次|以后|改天)(我)?(再|会|就)?(帮你|给你)?"
                         r"(找找?|查查?|搜搜?|整理|讲给你|讲讲|发给你|做给你|挑|看看)"), LATER_TOOLS,
     "这一轮没有用 my_wants 记成你自己要做的事（也没设定时任务），以后不会有人提醒你去做"),
    ("done", re.compile(r"(我|帮你|给你)(已经)?(帮你|给你)?(把[^。！？!?\n]{0,20})?(发|删|关|改|存|装|打开|设|建)(好|掉|出去|上|开)?了"), None,
     "这一轮没有一次成功的动手操作（只看了看、查了查，或者动手的那步没成）"),
]

MARK = "〔程序核对：你说的和你做的对不上〕"
_SENT = re.compile(r"[^。！？!?\n]*[。！？!?\n]?")
_NEG = re.compile(r"(没|不|别|还没|没有|没能|不会)$")
_IF = re.compile(r"要是|如果|假如|的话|想让我|需要我|想要我")
_OTHER = re.compile(r"它|他们|网站|软件|应用|[Aa]pp|系统|闹钟|响铃|会响|自带")


def _sentences(text: str):
    for s in _SENT.findall(text or ""):
        s = s.strip()
        if s:
            yield s


def claims(text: str, used: set[str]) -> list[tuple[str, str, str]]:
    """她说了、但这一轮没做的：[(名字, 那句话, 提示)]。used：这一轮成功调用过的工具名（失败、被拒的不在里面）。"""
    out, seen = [], set()
    for s in _sentences(re.sub(r"〔[^〕]{0,40}〕", "", text)):
        if s.endswith(("？", "?")) or re.search(r"吗|要不要|好不好|需不需要|可以吗|行不行", s):
            continue
        for name, pat, need, hint in CHECKS:
            if name in seen:
                continue
            m = pat.search(s)
            if not m or _NEG.search(s[max(0, m.start() - 3):m.start()]):
                continue
            if name == "done" and re.search(r"你(已经)?把?[^。！？!?\n]{0,4}$", s[:m.start() + 2]):
                continue  # "你已经把它关了"说的是对方
            before = s[:m.start()]
            if _IF.search(before):
                continue  # "要是你想让我提醒你…"是问对方要不要，不是答应了
            if _OTHER.search(re.split(r"[，,；;：:]", before)[-1] + m.group(0)):
                continue  # "到点会响铃提醒你"说的是网站、软件，不是她
            ok = bool(used - LOOK_ONLY) if need is None else bool(used & need)
            if not ok:
                out.append((name, s[:60], hint))
                seen.add(name)
    return out


def nudge(found: list[tuple[str, str, str]]) -> str:
    """补一次机会时塞给她的话（程序的提示，不是对方说的）。"""
    lines = "\n".join(f"- 你说了「{s}」，但{hint}。" for _n, s, hint in found)
    return (MARK + "\n" + lines +
            "\n要做的就现在调用工具做（做完不用再解释一遍，简单应一声就行）；做不了、或者刚才说错了，就用一句话跟对方说清楚。"
            "不要提到这条核对，它不是对方说的话。")
