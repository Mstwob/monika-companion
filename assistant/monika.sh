#!/usr/bin/env bash
# 一条命令启动 Monika：服务没在跑就先在后台起服务（日志写 ~/.local/share/monika/.runtime/server.log），然后打开聊天窗口。
#   ./monika.sh           文字模式
#   ./monika.sh --voice   同时开麦克风（只在这次是新起服务时生效）
#   ./monika.sh stop      全部关掉：服务（连带麦克风、回声消除）和形象窗口
#   ./monika.sh restart   重启服务（改了代码后用），再打开聊天
#   ./monika.sh avatar    服务没跑就先起，然后打开粒子形象窗口（右下角，置顶；可以在里面打字聊天）
#   ./monika.sh report [日期|--days 14]   自主行为日报：她自己做了什么、成没成（只读日志）
cd "$(dirname "$(readlink -f "$0")")" || exit 1
PY=.venv/bin/python
PORT="${MONIKA_PORT:-8765}"
# 运行时文件和日志在数据目录里（和 config.py 的 DATA 一致），不在代码目录
RT="${MONIKA_DATA:-$HOME/.local/share/monika}/.runtime"
up() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }

# 这个目录里跑的 server.py（不管是怎么启动的：看进程的工作目录或命令行里的完整路径）
server_pids() {
    for pid in $(pgrep -f "server.py"); do
        cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
        case "$cmd" in *python*server.py*) ;; *) continue ;; esac
        cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null)
        if [ "$cwd" = "$PWD" ] || [[ "$cmd" == *"$PWD/server.py"* ]]; then echo "$pid"; fi
    done
}
stop_server() {
    pids=$(server_pids)
    [ -z "$pids" ] && { echo "服务本来就没在跑。"; return; }
    kill $pids
    for _ in $(seq 25); do up || break; sleep 0.2; done
    echo "已停掉 Monika 服务。"
}

# 形象窗口的主进程（命令行里带 avatar/app，或者就在那个目录里启动的）
stop_avatar() {
    app=$(readlink -f ../avatar/app)
    for pid in $(pgrep -f electron); do
        cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)
        case "$cmd" in *--type=*) continue ;; *electron*) ;; *) continue ;; esac
        if [[ "$cmd" == *avatar/app* ]] || [ "$(readlink "/proc/$pid/cwd" 2>/dev/null)" = "$app" ]; then
            kill "$pid" && echo "已关掉形象窗口。"
        fi
    done
}

MODE=chat
case "$1" in
    stop) stop_server; stop_avatar; exit 0 ;;
    report) shift; exec "$PY" -m mind.report "$@" ;;
    restart) stop_server; shift ;;
    avatar) MODE=avatar; shift ;;
esac

if ! up; then
    mkdir -p "$RT"
    echo "启动 Monika 服务…（日志：$RT/server.log）"
    # -u：输出不缓冲，日志马上能看到（不然攒够一大块才写，出问题时看不到现场）
    setsid -f "$PY" -u "$PWD/server.py" "$@" >> "$RT/server.log" 2>&1 < /dev/null
    for _ in $(seq 50); do up && break; sleep 0.2; done
    up || { echo "服务没起来，看看日志："; tail -20 "$RT/server.log"; exit 1; }
fi
if [ "$MODE" = avatar ]; then
    ELECTRON=$(command -v electron43 || command -v electron)
    [ -z "$ELECTRON" ] && { echo "没找到 electron（sudo pacman -S electron43）"; exit 1; }
    setsid -f "$ELECTRON" "$PWD/../avatar/app" > "$RT/avatar.log" 2>&1 < /dev/null
    echo "形象窗口打开了（右下角）。点她会散开；Enter 打字，Esc 收起。"
    exit 0
fi
exec "$PY" cli.py
