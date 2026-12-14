"""终端客户端：连上 server.py，打字和 Monika 聊天，看她在做什么，回答风险确认。

用法：
  python cli.py          聊天（先在另一个终端开 python server.py）
  python cli.py --stop   只发一次"打断"就退出（可以绑到 Hyprland 快捷键）
  python cli.py --listen 让她现在就听（不用喊名字；她在说话就先停下），也是给快捷键用的
聊天里：有确认请求时，下一行输入 y / n 就是回答；输入 /stop 打断她；空行退出。
"""
import argparse
import asyncio
import sys
import threading

import aiohttp

from config import HOST, PORT, TOKEN_FILE

STATE_TEXT = {"thinking": "（思考中…）", "working": "（在做事…）", "speaking": "（在说话…）", "listening": "（在听…）"}


async def stop_once(port: int, kind: str = "stop") -> None:
    """只发一次 stop（或 listen：不用喊名字，现在就听）。给快捷键用：服务没开也安静退出。"""
    if not TOKEN_FILE.exists():
        return
    try:
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(f"http://{HOST}:{port}/ws", headers={"X-Monika-Token": TOKEN_FILE.read_text().strip()}) as ws:
                await ws.send_json({"type": kind})
    except aiohttp.ClientError:
        pass


async def main(port: int) -> None:
    if not TOKEN_FILE.exists():
        sys.exit(f"没有 {TOKEN_FILE}，先运行 python server.py")
    token = TOKEN_FILE.read_text().strip()
    confirms: list[str] = []  # 等回答的确认 id，先来先答
    stream = {"on": False, "any": False}  # on：正在流式打印一行；any：这轮打印过流式片段
    quitting = False
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str] = asyncio.Queue()

    def read_stdin():
        # 守护线程读键盘：卡在 readline 上也不会拖住退出（线程池里的线程会）
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, "")  # EOF

    threading.Thread(target=read_stdin, daemon=True).start()

    async with aiohttp.ClientSession() as s:
        try:
            ws = await s.ws_connect(f"http://{HOST}:{port}/ws", headers={"X-Monika-Token": token})
        except aiohttp.ClientError as e:
            sys.exit(f"连不上 Monika 服务（{e}）。先运行 python server.py")

        def out(line: str) -> None:
            if stream["on"]:  # 先把正在流式打印的那行收尾
                print()
                stream["on"] = False
            print(line, flush=True)

        async def receive():
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    continue
                ev = m.json()
                t = ev.get("type")
                if t == "hello":
                    extra = ("（语音开着，可以插话打断）" if ev.get("barge_in") else "（语音开着）") if ev.get("voice") else ""
                    out(f"已连上 Monika{extra}。打字聊天，/stop 打断，空行退出。")
                elif t == "user":
                    stream["any"] = False
                    if ev.get("origin") == "voice":
                        out(f"🎤 {ev['text']}")
                    elif ev.get("origin") == "task":
                        out("⏰ 定时任务到了")
                elif t == "budget":
                    out(f"💸 {ev['text']}")
                elif t == "delta":
                    if not stream["on"]:
                        print("Monika：", end="")
                        stream["on"] = stream["any"] = True
                    print(ev["text"], end="", flush=True)
                elif t == "message_end":
                    if stream["on"]:
                        print(flush=True)
                        stream["on"] = False
                elif t == "state" and ev["state"] == "speaking":
                    pass  # 边生成边说，单独一行"在说话"反而打断阅读
                elif t == "state" and ev["state"] in STATE_TEXT:
                    out(STATE_TEXT[ev["state"]])
                elif t == "interrupted":
                    out("（被打断了）")
                elif t == "stopped":
                    out(f"（已打断{'：你插话了' if ev.get('by') == 'voice' else ''}）")
                elif t == "tool":
                    icon = {"run_shell": "$", "type_text": "⌨️", "web_search": "🔍", "look_screen": "👀 看屏幕", "list_windows": "🪟 看窗口列表",
                            "click": "🖱️", "scroll": "🖱️ 滚动", "press_keys": "⌨️ 按键", "window": "🪟", "schedule_task": "⏰ 设任务", "list_tasks": "⏰ 看任务", "cancel_task": "⏰ 取消任务", "ledger": "💰 账本", "table": "📋 记录表", "script": "📜 脚本"}.get(ev["name"], ev["name"])
                    out(f"{icon} {ev['detail']}")
                elif t == "memory" and ev["action"] == "consolidate":
                    out(f"📔 整理了 {ev.get('name')} 的记忆：{ev.get('description')}")
                elif t == "memory" and ev["action"] == "search":
                    out(f"🔎 翻记忆：{ev.get('name')}")
                elif t == "memory" and ev["action"] != "read":
                    out(f"📝 {ev['action']} {ev.get('name')} {ev.get('description') or ''}".rstrip())
                elif t == "confirm":
                    confirms.append(ev["id"])
                    out(f"⚠️ 要执行：{ev['description']}。确认? [y/N]")
                elif t == "confirm_done":
                    if ev["id"] in confirms:
                        confirms.remove(ev["id"])
                    if ev.get("by") != "client":
                        out(f"（确认结束：{'同意' if ev['ok'] else '没执行'}，{ev.get('by')}）")
                elif t == "reply" and ev.get("origin") == "proactive":
                    out(f"💭 Monika：{ev['text']}")  # 她自己想起来说的
                elif t == "reply":
                    if not stream["any"] and ev["text"]:  # 没收到流式片段（比如出错）才整段打印
                        out(f"Monika：{ev['text']}")
                elif t == "error":
                    out(f"（出错：{ev['text']}）")
            if not quitting:
                print("Monika 服务断开了。")

        recv = asyncio.create_task(receive())
        try:
            while True:
                # 同时等键盘输入和服务端：服务断开就直接退出，不用再按一次回车
                rl = asyncio.ensure_future(lines.get())
                done, _ = await asyncio.wait({rl, recv}, return_when=asyncio.FIRST_COMPLETED)
                if recv in done:
                    rl.cancel()
                    break
                line = rl.result()
                if not line or not line.strip():
                    quitting = True
                    break
                line = line.strip()
                if line == "/stop":
                    await ws.send_json({"type": "stop"})
                elif confirms:
                    await ws.send_json({"type": "confirm", "id": confirms.pop(0), "ok": line.lower() in ("y", "yes")})
                else:
                    await ws.send_json({"type": "say", "text": line})
        finally:
            quitting = True
            await ws.close()
            recv.cancel()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--stop", action="store_true", help="只发一次打断就退出")
    ap.add_argument("--listen", action="store_true", help="让她现在就听你说话（不用喊名字），发完就退出")
    a = ap.parse_args()
    try:
        asyncio.run(stop_once(a.port) if a.stop else stop_once(a.port, "listen") if a.listen else main(a.port))
    except KeyboardInterrupt:
        print()
