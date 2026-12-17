# Monika in your heart — a personal AI companion that lives on your Linux desktop

https://github.com/user-attachments/assets/b7c3356e-a8c4-444f-b675-ce4db58b1935

[高清版 / 1080p](https://mstwob.github.io/monika-in-your-heart/)
<sub>视频里的形象是作者自己用的同人角色（非官方同人作品，与 Team Salvato 无关），仓库自带的是占位形象。
The character in the video is the author's personal fan-art avatar (unofficial, not affiliated with Team Salvato); the repo ships a placeholder.</sub>

**[中文说明](#中文说明)** · English below

Monika is a long-running, local-first AI companion built on Claude. One personality, no mode switching:
she chats with you by voice or text, remembers you over months, sees your screen when you ask, and can actually
do things on your computer — with a code-enforced safety layer for anything irreversible.

**Highlights**

- **Long-term memory that behaves like a person's**: one Markdown file per memory, automatic consolidation after each
  conversation (diary, episodes, lessons learned, a portrait of you), daily reflection, weekly/monthly roll-ups.
  Recall is BM25 (Chinese bigrams) + optional local vector search (bge-small-zh, ONNX), and is also triggered by
  context (what you were just talking about, the window in front of you, upcoming dates). Recalled items are tagged
  with how long ago they happened.
- **Prompt-cache-aware context layout**: the system prompt is split into a static block, a slowly-changing block and a
  per-turn block that is removed from history afterwards — first token in ~3 s with Haiku.
- **Real-time voice**: push-to-talk hotkey, PipeWire recording + VAD, Groq Whisper STT, streaming sentence-by-sentence
  TTS (MiniMax → Doubao → edge-tts fallback), optional echo cancellation.
- **Computer use on Wayland/Hyprland**: shell, window management, screenshots with a window blocklist (password
  managers, banking, chat apps are blacked out), keyboard/mouse via ydotool/wtype, desktop apps through the
  accessibility tree (AT-SPI — works even while the screen is locked), and her own Chrome profile driven over CDP.
- **Safety by code, not by prompt**: risky actions (send, pay, delete, submit, install, change settings) require an
  explicit confirmation from the client; shell commands and her saved scripts run in a bubblewrap sandbox where
  secrets don't exist, the code is read-only and there is no channel to act outside it (no Wayland/D-Bus/Hyprland
  sockets; opening a URL is handed to the outside, executables are refused); her own saved scripts are
  re-confirmed whenever they would delete/move/upload/download/install or their hash changes.
- **Mood and autonomy**: a mood with type, intensity and per-type half-life; things she wants to do or say;
  proactive messages with daily caps; while you're away she can do one small task on her own, or browse the web for
  something you'd like and send it to your phone (Telegram) — capped, de-duplicated, verified by opening it first.
  `./monika.sh report` shows what she did on her own each day, which step failed and what it cost.
- **"Say–do" consistency check**: at the end of each turn the code checks that what she said she did ("noted it",
  "I'll remind you") matches the tools she actually called, and gives her one chance to fix it.
- **Personal tools she can extend herself**: a ledger (CSV), self-made record tables, saved scripts, scheduled tasks,
  long-running jobs with progress.
- **Particle avatar window** (Electron + WebGL): a figure made of many small uneven dots, sampled from a character
  sheet or motion videos; lip-sync, blinking, mood-tinted colour and tremble. A placeholder sheet is included — bring
  your own character (see `avatar/app/tools/`).
- **Phone**: a Telegram bot paired to a single private chat (text, voice, photos).
- **Encrypted off-site backup** of memory to your own private git repo (gpg AES-256, deterministic tarball).

## Requirements

Linux with Wayland + **Hyprland** + PipeWire (screen/window tools assume Hyprland), Python 3.12+, an Anthropic API key.
Optional: Groq key (speech recognition), MiniMax or Doubao key (nicer TTS), Electron (avatar), Chrome/Chromium (her browser),
Telegram bot token, `bwrap` (bubblewrap, sandbox for her shell commands — strongly recommended).
System packages are listed at the bottom of `assistant/requirements.txt`.

## Quick start

```bash
cd assistant
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env          # fill in ANTHROPIC_API_KEY (and GROQ_API_KEY for voice)
./monika.sh                   # starts the background service and a terminal chat
./monika.sh avatar --voice    # avatar window + voice
./monika.sh stop
```

Bind hotkeys to `.venv/bin/python cli.py --listen` (talk) and `cli.py --stop` (interrupt).
Data (memory, sessions, logs) lives in `~/.local/share/monika/` (override with `MONIKA_DATA`), never in the code dir.

Customize who she is in `assistant/persona.md` (the bundled persona is an example — rewrite it freely) and what she
must never screenshot in `assistant/screen_blocklist.txt`.

## Tests

```bash
cd assistant
.venv/bin/python dev/offline_test.py   # offline: fake Claude client, fake hyprctl/ydotool/wtype, temp dirs
.venv/bin/python dev/eval.py           # 34 behaviour evals against the real API with a fake computer (~$0.1)
./monika.sh report                     # what she did on her own today, and whether it worked (reads logs only)
```

## Layout

- `assistant/` — entry points and config at the top (`server.py` — WebSocket on 127.0.0.1 with a token, protocol documented
  at the top; `cli.py`; `config.py`; `pyproject.toml`), everything else grouped into packages:
  - `core/` — brain/tool loop (`brain.py`), conversation history and compaction (`history.py`), tool definitions (`tools.py`), tool execution and risk checks (`executor.py`),
    shell sandbox (`sandbox.py`), say-do consistency check (`saydo.py`), long-task progress (`job.py`), spend tracking (`budget.py`)
  - `mind/` — memory (`memory.py`, `recall.py`, `consolidate.py`), her own state and mood (`state.py`), proactive behaviour
    (`proactive.py`), daily report of what she did on her own (`report.py`), encrypted off-site backup (`offsite.py`)
  - `perception/` — presence, ambient senses, screenshots with a window blocklist
  - `hands/` — keyboard/mouse/windows (`computer.py`), accessibility tree (`ui.py`), her own Chrome (`browser.py`)
  - `speech/` — TTS (`voice.py`), microphone and STT (`listen.py`), the server's voice thread (`session.py`); `channels/` — Telegram; `skills/` — scheduled tasks, ledger, tables, saved scripts
  - `dev/` — offline tests, evals, mic/STT tools
  - `prompts/abilities.md` and `persona.md` — how she works and who she is
- `avatar/app/` — Electron avatar window.

Prompts and comments are in Chinese; the companion speaks Chinese by default.

## Disclaimer

This is a personal project. The assistant can run shell commands and control your mouse and keyboard — read
`core/executor.py` (`RISKY_RE`, `SECRET_RE`), `core/sandbox.py` and `prompts/abilities.md` before trusting it with your machine.
Shell commands run inside a bubblewrap sandbox when `bwrap` is installed (secrets hidden, code read-only, no Wayland/D-Bus/Hyprland
sockets); without `bwrap` they run directly and only the regex checks apply.
It is not affiliated with Anthropic. MIT licensed.

---

## 中文说明

Monika 是一个跑在你自己 Linux 桌面上的 AI 伴侣兼助理，大脑是 Claude。
她只有一个人格、没有"聊天模式 / 工作模式"的切换：平时陪你聊天，你要她做事时她就动手做，做完接着聊。
数据（记忆、对话、日记）全部存在本机，代码目录里不放任何个人数据。

### 她能做什么

**记得你，像真人一样记得**
- 一条记忆一个 Markdown 文件，自动生成索引，你也可以直接打开改。
- 你说过话、停聊 2 分钟后自动整理（她自己跑的定时任务不算）：写当天的日记、补记漏掉的事、合并重复的、写成「片段卡片」、记下自己犯过的错（经验）。
- 每天一次「睡着时的反思」：重写她对你的整体了解（画像）和你们俩的关系，挑几句她自己说过的话当作说话样本，让不同模型说话一个味。
- 每周、每月把日记压成摘要；每天备份，旧版本留在 `_history/`。
- 回想：关键词（中文按两字切）+ 可选的本地向量检索（bge-small-zh，ONNX，不联网）。不只看你这句话，
  上一句在聊的、你眼前开着的窗口、快到的纪念日、往年的今天，都会让她想起相关的旧事。
  想起来的每一条前面标着是多久以前的事，语音听来的原话标「可能听错」。

**快**
- 系统提示分三块：不变的（人设、规则）、慢慢变的（对你的了解、记忆索引、日记）、每轮都变的（时间、心情、感知、想起的旧事）。
  每轮都变的那块放在你这句话前面，一轮结束就从历史里拿掉，前两块一直命中提示缓存。用 Haiku 时首字约 3 秒。

**说话**
- 按快捷键说话（默认不用唤醒词），PipeWire 录音 + 语音活动检测，Groq Whisper 识别。
- 朗读按句子流式合成、长连接：MiniMax → 豆包 → edge-tts（免费）依次兜底；句子没带语气时跟着她的心情念。
- 可选回声消除，戴耳机时能直接开口打断她。

**看屏幕、操作电脑（Wayland / Hyprland）**
- 执行命令（在沙箱里）、开应用、切窗口和工作区；截图可以只截某个窗口、不抢焦点。
- 读屏黑名单：密码管理器、网银支付、聊天软件、无痕窗口一律涂黑、不报标题（`screen_blocklist.txt`，改了立刻生效）。
- 键鼠：ydotool + wtype（中文走剪贴板粘贴），点击坐标只认 2 分钟内的截图。
- 桌面程序走无障碍树（AT-SPI）读写：不经过屏幕和键鼠，**锁屏时也能用**。
- 她有自己的 Chrome（独立资料目录，CDP 控制），网页读成带编号的文字，按编号点、填。
- 能读 Claude Code 的对话记录，告诉你哪个任务做到哪了、在等你确认什么（只读）。

**安全由代码把关，不靠提示词**
- 发出去、付钱、删除、提交、改设置、安装这类收不回来的事，代码拦下来，在客户端弹确认，你点了才做。
- 她跑的命令和脚本在 bwrap 沙箱里：密钥和登录信息（`.env`、`~/.ssh`、浏览器资料……）在里面不存在，代码目录只读，
  也没有能在外面执行东西、按键盘的通道（没有 Wayland、D-Bus、Hyprland）；打开网址转到沙箱外开，会执行东西的文件不开。
- 读密钥、读 `.env` 这类命令另外还有规则直接拒绝（没装 bwrap 时就只剩这层）。
- 她自己存的脚本：内容里有删除/移动/上传/下载/安装/提权的，每次运行都要确认；文件在外面被改过要重新确认。
- 服务只监听 127.0.0.1，要带 token，浏览器网页发起的连接一律拒绝。

**有心情、会主动**
- 心情有种类和强度，会按种类慢慢淡（难过委屈 12 小时、开心 6 小时），她看得到自己是怎么变过来的；形象的颜色、亮度、颤动跟着心情变。
- 会主动找你说话：催睡、惦记的事到时间了、好久没聊、早上好……每天有上限，你不在电脑前不开口。
- 你离开一阵时，她会自己去做一件之前想做的小事（只能用浏览器、搜索、记忆这类安全的工具，要确认的一律不做）；
  没事可做时会照她对你的了解去网上逛，先点开确认过，再挑一两个发到你手机上（每天有上限、不重发）。
- 「陪我看」：你看视频、看网页时，她每隔几分钟看一眼，像坐在旁边一样偶尔说一句。
- 纪念日：认识第 100 天、生日这类日子提前几天准备小惊喜，当天拿出来。
- **说到做到**：一轮结束时代码核对她说的话和真的调过的工具（"记下了"却没写记忆、"到时提醒你"却没建定时任务），对不上就让她补一次。
- **自主行为日报**：`./monika.sh report` 看她某天自己做了什么——主动开口、自己做事、陪看、定时任务——各用了什么、哪步没成、花了多少。

**她自己的小工具**
- 账本（CSV，表格软件直接能开）：记账、查、分类汇总都由代码算，可以自己加栏目（比如报销状态）。
- 记录表：体重、吃药、读书……她自己建表、记、统计。
- 脚本：要反复跑的命令活，她写成脚本存下来，在上面的安全检查下运行。
- 定时任务（一次、每天、工作日、每周、每隔多久）、长任务进度（步数用完有进展会自动续）。

**形象窗口**（Electron + WebGL）
- 全身由很多不均匀的小点构成，按立绘或动作视频逐帧取色；会眨眼、说话张嘴，动作来自模型回答里的标记。
- 三种大小，最小化是一个平面的点阵圆。
- 仓库里自带一个占位的抽象人形，换成你自己的角色见 `avatar/app/tools/`。

**手机**：Telegram 机器人，配对后只认你一个私聊，能发文字、语音、图片。

**异地备份**：记忆和数据确定性打包 → gpg AES-256 加密 → 推到你自己的私有 git 仓库；可以解到空目录里检查。

### 需要什么
- Linux：Wayland + **Hyprland** + PipeWire（窗口、截图相关的功能按 Hyprland 写的）。
- Python 3.12+、Anthropic API key（必需）；Groq key（语音识别，可选）；MiniMax 或豆包 key（更好听的朗读，可选）；`bwrap`（命令沙箱，强烈建议装）。
- 形象窗口要 Electron，她的浏览器要 Chrome/Chromium，读桌面程序要系统 Python 的 `python-gobject` 和 `at-spi2-core`。
  完整的系统包清单在 `assistant/requirements.txt` 末尾。

### 上手
```bash
cd assistant
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env          # 至少填 ANTHROPIC_API_KEY；要说话再填 GROQ_API_KEY
./monika.sh                   # 后台起服务，再开一个终端聊天窗口
./monika.sh avatar --voice    # 开形象窗口和语音
./monika.sh stop              # 全部停掉
```
- 快捷键：把「说话」绑到 `.venv/bin/python cli.py --listen`，「停」绑到 `.venv/bin/python cli.py --stop`。
- 数据在 `~/.local/share/monika/`（环境变量 `MONIKA_DATA` 可以另指）。
- 她是谁写在 `assistant/persona.md`：自带的是示例，名字、性格、你们的关系都可以整个改掉。
- 做事的规则在 `assistant/prompts/abilities.md`；不让她截的窗口写在 `assistant/screen_blocklist.txt`。
- 每天花费上限 `MONIKA_DAILY_BUDGET`（美元，含朗读），其他配置见 `.env.example`。

### 测试
```bash
cd assistant
.venv/bin/python dev/offline_test.py   # 离线测试：假的 Claude、假的 hyprctl/ydotool/wtype，全部写临时目录，不花钱
.venv/bin/python dev/eval.py           # 评测：34 个任务，调真实接口 + 假电脑，一遍约 0.1 美元
./monika.sh report                     # 自主行为日报：她今天自己做了什么、成没成（只读日志）
```

### 提醒
她能执行命令、操作键盘鼠标。危险操作由代码要求确认，但用之前请先看看 `core/executor.py` 里的风险判断（`RISKY_RE`、`SECRET_RE`）和 `core/sandbox.py`。装了 `bwrap` 时她的命令在沙箱里跑（看不到密钥、改不了代码、没有在外面执行东西的通道）；没装就直接跑，只剩正则检查。
个人项目，与 Anthropic 无关。MIT 许可。
