"""给 Claude 的工具定义（名字、说明、参数）。工具的实现在 executor._run_tool 和各模块里。

这里的说明文字她每轮都会看到，改了会让提示缓存重写一次。"""
from hands import browser
from mind import memory
from perception import screen
from skills import tasks
from hands import ui

MEMORY_TOOLS = [
    {
        "name": "read_memory",
        "description": "读取一条长期记忆的完整内容。name 来自记忆索引。",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    },
    {
        "name": "write_memory",
        "description": "新增或更新一条长期记忆（同名即更新；旧的那版会自动存档，事情变了直接改成现在的情况，正文里带一句「以前是…」）。一条记忆只记一件事。时间写成确切日期，不写「明天」「下周」。",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "英文小写+数字+短横线，如 likes-spicy-food"},
                "description": {"type": "string", "description": "一句话概括，会显示在索引里，要写清楚便于以后想起来"},
                "type": {"type": "string", "enum": list(memory.TYPES)},
                "content": {"type": "string", "description": "详细内容，可以中文"},
                "expires": {"type": "string", "description": "YYYY-MM-DD，recent 类型必填"},
                "importance": {"type": "integer", "description": "1–5，不填是 3。5=这段关系里最要紧的事，1=可有可无"},
                "event": {"type": "string", "description": "这件事发生/要发生的日期 YYYY-MM-DD（有明确日期才填）"},
                "links": {"type": "array", "items": {"type": "string"}, "description": "相关的别的记忆的 name"},
            },
            "required": ["name", "description", "type", "content"],
        },
    },
    {
        "name": "search_memory",
        "description": "搜记忆（包括以前的版本）、以前聊过的片段、日记和对话原话。query 写要找的内容，可以是词（\"考试\"、\"妈妈 生日\"）也可以是一句话；"
                       "同一件事可以换几个说法多搜几次。要限定时间就给 since / until。",
        "input_schema": {"type": "object", "properties": {
            "query": {"type": "string"},
            "since": {"type": "string", "description": "只要这天及以后的，YYYY-MM-DD"},
            "until": {"type": "string", "description": "只要这天及以前的，YYYY-MM-DD"}}, "required": ["query"]},
    },
    {
        "name": "forget_memory",
        "description": "忘掉一条记忆（文件会被移到 memory/_forgotten，不会真的删除）。",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    },
]

AVATAR_FORMS = ("portrait", "shy", "think", "stretch", "idle", "orb", "heart", "cat", "star", "sleep", "text")

TOOLS = [
    {
        "name": "run_shell",
        "description": "在用户电脑上执行 bash 命令并返回输出（30 秒超时）。可用来调音量、查看文件、上网查东西等。"
                       "命令在沙箱里跑：看不到密钥和登录信息、改不了 Monika 自己的代码、没有图形界面——开程序用 window 的 launch；"
                       "xdg-open 网址、启动浏览器照常写，会转到沙箱外打开。",
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的 bash 命令"},
                "description": {"type": "string", "description": "用一句中文说明这条命令要做什么，风险操作时会读给用户确认"},
                "risky": {"type": "boolean", "description": "是否会删除/修改/覆盖数据、安装软件、发送消息或联网下载"},
            },
            "required": ["command", "description", "risky"],
        },
    },
    {
        "name": "type_text",
        "description": "往某个窗口的光标处输入文字（会先把焦点切到那个窗口）。黑名单窗口里不能输入。往 Claude 桌面端（对方的 Claude Code）里也可以打字、按回车发送。",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "window": {"type": "string", "description": "往哪个窗口输入：class 或标题里的字，比如 google-chrome"},
                "risky": {"type": "boolean", "description": "文字末尾带换行、打完就会发出消息或提交表单时设为 true"},
            },
            "required": ["text", "window"],
        },
    },
    {
        "name": "press_keys",
        "description": "在某个窗口里按键（会先把焦点切到那个窗口）。keys 例：\"ctrl+c\"、\"Return\"、\"ctrl+l, ctrl+v, Return\"（逗号分隔依次按）。修饰键 ctrl/shift/alt/super。",
        "input_schema": {
            "type": "object",
            "properties": {
                "keys": {"type": "string"},
                "window": {"type": "string", "description": "在哪个窗口按：class 或标题里的字，比如 google-chrome"},
                "description": {"type": "string", "description": "一句中文说明这样按要做什么"},
                "risky": {"type": "boolean", "description": "会不会发送消息、提交、删除、关掉东西"},
            },
            "required": ["keys", "window", "description", "risky"],
        },
    },
    {
        "name": "click",
        "description": "在屏幕上点鼠标。x、y 是最近一张截图里的像素坐标（截图要在两分钟内）。点完会自动带回一张新截图。",
        "input_schema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"}, "y": {"type": "number"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "double": {"type": "boolean", "description": "双击"},
                "description": {"type": "string", "description": "一句中文说明点的是什么、点了会怎样"},
                "risky": {"type": "boolean", "description": "会不会发送、购买、删除、提交、发布"},
            },
            "required": ["x", "y", "description", "risky"],
        },
    },
    {
        "name": "scroll",
        "description": "在截图的 (x, y) 位置滚动鼠标滚轮。",
        "input_schema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"}, "y": {"type": "number"},
                "direction": {"type": "string", "enum": ["up", "down"]},
                "amount": {"type": "integer", "description": "滚几格，1-15，默认 3"},
            },
            "required": ["x", "y", "direction"],
        },
    },
    {
        "name": "schedule_task",
        "description": ("设一个定时任务或提醒，到点时你会收到消息去做。kind：once（“几分钟/几小时后”给 in_minutes，具体时刻给 at=\"YYYY-MM-DD HH:MM\"）、"
                        "daily / weekdays（time=\"HH:MM\"）、weekly（time + days）、interval（minutes，至少 1）。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "what": {"type": "string", "description": "到点时要做什么 / 提醒什么，写清楚"},
                "kind": {"type": "string", "enum": list(tasks.KINDS)},
                "at": {"type": "string"}, "time": {"type": "string"},
                "days": {"type": "array", "items": {"type": "string", "enum": list(tasks.DAYS)}},
                "minutes": {"type": "integer"},
                "in_minutes": {"type": "number", "description": "kind=once：从现在起多少分钟后（十分钟后=10，两小时后=120）。相对时间一律用它，不要自己换算成时刻"},
            },
            "required": ["what", "kind"],
        },
    },
    {"name": "list_tasks", "description": "列出所有定时任务。", "input_schema": {"type": "object", "properties": {}}},
    {
        "name": "browser",
        "description": ("你自己的浏览器窗口（对方看得到）：把网页读成带编号的文字，按编号点击、输入，不用截图找坐标，又快又准。"
                        "action：open=打开网址（url；new_tab=true 另开标签页），返回页面内容；read=重新读当前页（more=true 接着看后面没给完的）；"
                        "click=点编号为 id 的元素；type=往编号为 id 的输入框里输入 text（会替换原有内容；enter=true 输完按回车）；"
                        "scroll=翻一屏（direction: down/up，用来加载下面更多内容）；back=后退；tabs=列出标签页；switch / close_tab=切到 / 关掉第 tab 个。"
                        "click、type、open、scroll、back 做完都直接返回新的页面内容，不用再 read。"
                        "点了会发出去、提交、付款、删除的，或者输入后按回车会发出去的，把 risky 设为 true 并写 description。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(browser.ACTIONS)},
                "url": {"type": "string"},
                "id": {"type": "integer", "description": "页面内容里方括号中的编号"},
                "text": {"type": "string"},
                "enter": {"type": "boolean"},
                "more": {"type": "boolean"},
                "new_tab": {"type": "boolean"},
                "direction": {"type": "string", "enum": ["down", "up"]},
                "tab": {"type": "integer"},
                "risky": {"type": "boolean"},
                "description": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "ui",
        "description": ("按界面结构操作桌面程序的窗口：把窗口里的按钮、输入框、菜单、列表、文字读成带编号的清单，按编号点击和输入。"
                        "不用截图、不会点歪、不抢对方的焦点（对方在别的窗口干活不受影响）。"
                        "action：read=读一个窗口（window 写 class 或标题里的字）；click=按下编号为 id 的元素；"
                        "type=往编号为 id 的输入框里填 text（替换原有内容；enter=true 填完按回车）。click 和 type 做完会带回新的界面内容。"
                        "读不出来的窗口（会直接告诉你）才用 look_screen + click。"
                        "点了会发出去、提交、付款、删除、关掉没保存的东西的，把 risky 设为 true 并写 description。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ui.ACTIONS)},
                "window": {"type": "string", "description": "窗口的 class 或标题里的字（list_windows 能看到）"},
                "id": {"type": "integer", "description": "read 结果里方括号中的编号"},
                "text": {"type": "string"},
                "enter": {"type": "boolean"},
                "risky": {"type": "boolean"},
                "description": {"type": "string"},
            },
            "required": ["action", "window"],
        },
    },
    {
        "name": "claude_sessions",
        "description": ("直接读这台电脑上 Claude Code 对话（包括 Claude 桌面端「Code」里的对话）的记录，不用截图翻页。"
                        "action：list=最近的几个对话（标题、文件夹、最后说的一句，以及现在的状态：正在做 / 正在跑命令 / 在等对方点确认 / 在等对方回答问题 / 说完了在等对方说话 / 断了）；"
                        "read=读一个对话最后那部分（session 写标题里的字，不写就是最近在动的那个；earlier=1、2… 往前翻）；"
                        "open=让 Claude 桌面端直接切到那个对话（要去里面回话、点确认框之前用，省得在侧边栏里找）。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "read", "open"]},
                "session": {"type": "string", "description": "对话标题里的字"},
                "earlier": {"type": "integer", "description": "往前翻几段，0 = 最后那段"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "job",
        "description": ("记下手上这件要走很多步的事和做到哪了（存在硬盘上：步数用完、被打断、服务重启后都能接着做）。"
                        "action：start=开始一件事（goal 写对方要的结果，steps 写打算怎么做，一步一句，最多 12 步）；"
                        "done=勾掉做完的步骤（steps 是第几步的数字列表，可带 note）；note=只记一句现在的情况（比如卡在哪、做到一半的中间结果）；"
                        "finish=整件事做完并核实过了；drop=对方说不做了。"
                        "一两步就能做完的事不用记。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "done", "note", "finish", "drop"]},
                "goal": {"type": "string"},
                "steps": {"type": "array", "items": {"type": ["string", "integer"]}, "description": "start 时是步骤的文字；done 时是第几步的数字"},
                "note": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "my_wants",
        "description": ("你自己想做的事（不是对方交代的：交代的事直接做，到点做的用 schedule_task）。"
                        "聊着聊着你自己起了个念头——想给对方找首合适的歌、想查查对方提过的那家店、想把那个笑话讲给对方、想以后学会做某件事——就记下来，以后真的去做。"
                        "action：add=记一件（text 写想做什么；kind=do 是对方不在电脑前时你自己用浏览器、搜索去做的事，kind=say 是等对方在的时候想说、想给对方看的；"
                        "after 写最早什么时候，YYYY-MM-DD HH:MM，不写就是现在）；done=做完了（key 是编号，note 写做成了什么）；drop=不想做了；list=看看现在记着的。"
                        "说了「我回头帮你找找」「下次讲给你听」这类以后要做的话，就要记一件，不然就别那样说。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "done", "drop", "list"]},
                "text": {"type": "string"},
                "kind": {"type": "string", "enum": ["do", "say"]},
                "after": {"type": "string"},
                "key": {"type": "string", "description": "done / drop 时：编号或者那件事的几个字"},
                "note": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "send_to_phone",
        "description": ("把你找到的好东西（文章、视频、歌、新消息……）发到对方手机上（Telegram 私聊，只有对方看得到）。"
                        "对方不在电脑前、你自己逛到值得给 TA 看的东西时用；对方就在跟前时直接说就行。"
                        "text 写一两句你自己的话（为什么想给 TA 看），url 填链接。一天最多几条，同一个链接不发第二遍；没有真值得的就别发。"),
        "input_schema": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "url": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "together",
        "description": ("陪对方一起看视频、看剧、听歌。对方说「陪我看」「一起看/听」时 action=start（what 写在看什么）；"
                        "开始后每隔几分钟你会瞄一眼对方的屏幕，像坐在旁边一样偶尔说一句。对方说不看了、看完了、别吵了就 action=stop。"),
        "input_schema": {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": ["start", "stop"]}, "what": {"type": "string"}},
            "required": ["action"],
        },
    },
    {
        "name": "ledger",
        "description": ("对方的账本（固定一个文件，代码算账）。对方说花了/收了多少钱、让你记账，就用它记，不要写进记忆或自己建文件。"
                        "action：add=记一笔（amount 正数，kind 支出/收入，默认支出；category 用短的常用类别，如 吃饭/交通/购物/房租/娱乐/工资；"
                        "date 写 YYYY-MM-DD 或 今天/昨天/前天，不写就是今天；一句话里几笔就调几次）；"
                        "list=看账（带编号）；sum=汇总（总支出、总收入、按 by 分组的支出，数字以它为准，不要自己算）；"
                        "fix=改（id 来自 list，可以是几个编号的列表，只给要改的字段）；delete=删（会问对方确认）。"
                        "list/sum 的时间：month 写 YYYY-MM 或 本月/上月/全部，或者 from/to 写日期；都不写是本月。"
                        "固定几列以外的信息用 fields 记成栏目，第一次用到的栏目名自动成为新的一列，对方想要新的记法就自己加：比如要报销的记 "
                        "fields={\"报销\":\"待报销\"}，报完了 fix 成 \"已报销\"；问还有多少没报就 sum 带 where={\"报销\":\"待报销\"}。"
                        "栏目名和值保持前后一致（同一个意思别换说法），list/sum 结果里能看到现有栏目。"
                        "where 按任意栏目筛（值写「（没填）」筛空的），by 按任意栏目分组（默认类别）。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "sum", "fix", "delete"]},
                "amount": {"type": "number"},
                "kind": {"type": "string", "enum": ["支出", "收入"]},
                "category": {"type": "string"},
                "note": {"type": "string", "description": "买了什么、在哪，一句话"},
                "date": {"type": "string"},
                "fields": {"type": "object", "additionalProperties": {"type": "string"}, "description": "自定义栏目：{栏目名: 值}"},
                "month": {"type": "string"},
                "from": {"type": "string"},
                "to": {"type": "string"},
                "where": {"type": "object", "additionalProperties": {"type": "string"}, "description": "list/sum 只看这些栏目等于这些值的"},
                "by": {"type": "string", "description": "sum 按哪个栏目分组，默认 类别"},
                "id": {"type": ["integer", "array"], "items": {"type": "integer"}},
            },
            "required": ["action"],
        },
    },
    {
        "name": "table",
        "description": ("你自己建的记录表：对方要你帮着记的、会反复记的东西（体重、吃药、读书、运动、打卡、待买清单……），建一张表来记，"
                        "不要写进记忆（记忆记的是事实和喜好，不是一条一条的流水），也不要自己建文件。记账、花钱、报销用 ledger，不在这里。"
                        "action：tables=看有哪些表；create=建表（name 短的中文名，columns 列名列表，日期会自动有；description 一句用途）；"
                        "add=记一条（values {列名: 值}，date 写 YYYY-MM-DD 或 今天/昨天/前天，不写就是今天；新列名会自动加一列）；"
                        "list=看记录（带编号）；sum=统计（column 数字列：合计、平均、最小、最大、第一条和最近一条；by 按某列分组；数字以它为准，不要自己算）；"
                        "fix=改（id 可以是几个编号的列表）；delete=删记录、drop=删整张表（都会问对方确认）。"
                        "list/sum 默认看全部日期，month 写 YYYY-MM 或 本月/上月，或者 from/to；where {列名: 值} 筛选。"
                        "建表前先看已有的表（system 里列着），同一件事用同一张表、同样的列名，数字列只写数字（单位写进列名，如 体重kg）。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["tables", "create", "add", "list", "sum", "fix", "delete", "drop"]},
                "name": {"type": "string", "description": "表名"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "description": {"type": "string"},
                "values": {"type": "object", "additionalProperties": {"type": "string"}},
                "date": {"type": "string"},
                "month": {"type": "string"},
                "from": {"type": "string"},
                "to": {"type": "string"},
                "where": {"type": "object", "additionalProperties": {"type": "string"}},
                "column": {"type": "string", "description": "sum 统计哪一列的数字"},
                "by": {"type": "string"},
                "id": {"type": ["integer", "array"], "items": {"type": "integer"}},
            },
            "required": ["action"],
        },
    },
    {
        "name": "script",
        "description": ("你自己写、存下来反复用的小脚本（bash 或 python）：要跑命令、要动文件、要联网抓东西，而且以后还会再做的事"
                        "（整理下载文件夹、查某个网页上的价格、批量改文件名……）。只做一次的事直接 run_shell，不用存脚本。"
                        "action：list=看有哪些脚本；read=看脚本内容；save=存（新建或改；name 短名，lang bash/python，code 完整代码，"
                        "description 一句用途（确认时给对方看），usage 一句参数怎么传）；run=运行（args 参数列表，timeout 秒，默认 60，最多 300）；delete=删。"
                        "存脚本会问对方确认；里面有删除、移动、往外发、安装这类操作的，每次运行还会再问。读密钥、截屏、模拟键鼠、碰你自己的代码和数据的脚本存不了。"
                        "python 用系统自带的 python3，只有标准库靠得住。写完先 run 一次看结果，出错了 read 看代码、改好再 save。"
                        "要定期跑就 schedule_task，what 写「运行脚本 X」。脚本输出要简短，把要紧的结果打印出来。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "read", "save", "run", "delete"]},
                "name": {"type": "string"},
                "lang": {"type": "string", "enum": ["bash", "python"]},
                "code": {"type": "string"},
                "description": {"type": "string"},
                "usage": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "timeout": {"type": "number"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "cancel_task",
        "description": "取消一个定时任务（id 来自 list_tasks）。",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
    },
    {
        "name": "window",
        "description": ("管理窗口：focus=切到某个窗口（target 是 class 或标题里的字，所有工作区都找）；"
                        "workspace=切到工作区（target 是编号）；move_to_workspace=把当前窗口移到工作区；"
                        "fullscreen=当前窗口全屏切换；close=关掉一个窗口（target 写它的 class 或标题里的字，不写就是当前窗口；直接关，不用问）；launch=启动程序（target 是命令，如 firefox）。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["focus", "workspace", "move_to_workspace", "fullscreen", "close", "launch"]},
                "target": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "look_screen",
        "description": ("截图来看。给 window 就只截那个窗口，不用切过去（别的工作区上的也行，不打扰对方）；"
                        "不给 window 就按 target 截。黑名单窗口（密码、银行、聊天等）会被涂黑或拒绝。"),
        "input_schema": {
            "type": "object",
            "properties": {"target": {"type": "string", "enum": list(screen.TARGETS),
                                      "description": "screen=当前显示器整屏；window=当前聚焦的窗口；select=让用户用鼠标框选一块"},
                           "window": {"type": "string", "description": "可选：只截这个窗口（class 或标题里的字，比如 google-chrome）"},
                           "wait": {"type": "number", "description": "可选：先等几秒再截（等页面加载），最多 3"}},
            "required": ["target"],
        },
    },
    {
        "name": "list_windows",
        "description": "列出所有工作区的窗口（class、标题、在哪个工作区），不截图。",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "avatar",
        "description": ("改变你在桌面形象窗口里的样子：你的身体是粒子做的，可以重新排列成别的东西，过几秒自己变回来。"
                        "对方让你变、或者你想表达心情时用（开心→heart，害羞/撒娇→cat，得意→star，想说一个词→text）。"
                        "只是好玩的小动作，不用每句话都变。"),
        "input_schema": {
            "type": "object",
            "properties": {
                "form": {"type": "string", "enum": list(AVATAR_FORMS),
                         "description": "portrait=平时的样子；shy=脸红捂脸害羞；think=托腮想事情；stretch=伸伸胳膊；idle=理理头发看看四周；orb=一团光球；heart=爱心；cat=小猫；star=星星；sleep=缩成一团睡觉；text=粒子拼出 text 里的字（shy/think/stretch/idle 是一段几秒的动作，做完自己回到平时的样子）"},
                "text": {"type": "string", "description": "form=text 时要拼的字，最多 6 个字（比如 晚安、加油、♥）"},
                "seconds": {"type": "number", "description": "保持几秒再变回 portrait，默认 6，最多 60；0 表示一直保持"},
            },
            "required": ["form"],
        },
    },
]

WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}
