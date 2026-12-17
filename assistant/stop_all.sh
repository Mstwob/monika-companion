#!/usr/bin/env bash
# 全部关闭：后台服务 + 形象窗口（给桌面启动项的“全部关闭”用）。
cd "$(dirname "$(readlink -f "$0")")" || exit 1
./monika.sh stop
pkill -u "$USER" -f "electron.*$(dirname "$PWD")/avatar/app" && echo "形象窗口已关。"
notify-send -a Monika "Monika" "已全部关闭" 2>/dev/null
exit 0
