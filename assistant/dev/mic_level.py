"""找麦克风合适的音量：你一直说话（比如从一数到四十），它每 4 秒换一档系统麦克风音量，量出每档的说话音量和是否顶满，
最后把麦克风设到最合适的那档，并记在 .runtime/mic_volume.json 里（Monika 启动时照着设）。只在本机量音量，不存录音、不上传。

    .venv/bin/python dev/mic_level.py
"""
import json
import subprocess
from pathlib import Path
import threading
import time

import numpy as np

import sys
ASSIST = Path(__file__).resolve().parent.parent  # assistant/（开发脚本放在 assistant/dev/ 里）
sys.path.insert(0, str(ASSIST))

from config import RUNTIME

LOG = RUNTIME / "mic_level.txt"  # 结果也写一份在这里（只有数字）
SAVED = LOG.parent / "mic_volume.json"  # 每个麦克风量出来的合适音量，listen.set_mic_volume 启动时照着设
_lines: list[str] = []


def say(text: str) -> None:
    print(text)
    _lines.append(text)

STEPS = [100, 60, 35, 20, 10, 5]  # 百分比
SECONDS = 4


def record(sec: float) -> np.ndarray:
    p = subprocess.Popen(["pw-record", "--rate", "16000", "--channels", "1", "--format", "s16", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf = bytearray()
    t = threading.Thread(target=lambda: [buf.extend(c) for c in iter(lambda: p.stdout.read(4096), b"")], daemon=True)
    t.start()
    time.sleep(sec)
    p.terminate()
    t.join(1)
    return np.frombuffer(bytes(buf[:len(buf) // 2 * 2]), np.int16).astype(np.float32)


def main() -> None:
    src = subprocess.run(["pactl", "get-default-source"], capture_output=True, text=True).stdout.strip()
    say(f"麦克风：{src}")
    input("按回车后开始，然后一直用平常音量说话（比如从一慢慢数到四十），大约 25 秒，中间不要停…")
    rows = []
    for v in STEPS:
        subprocess.run(["pactl", "set-source-volume", src, f"{v}%"])
        time.sleep(0.3)
        a = record(SECONDS)[4000:]  # 去掉开头的咔哒声
        frames = a[:len(a) // 1600 * 1600].reshape(-1, 1600)
        rms = np.sqrt((frames ** 2).mean(1)) if len(frames) else np.zeros(1)
        loud = float(np.percentile(rms, 80))
        peak = float(np.abs(a).max()) / 32768 if len(a) else 0.0
        top = float((np.abs(a) > 32000).mean()) * 100 if len(a) else 0.0
        rows.append((v, loud, peak, top))
        say(f"  音量 {v:3d}%：说话时 {loud:6.0f}  峰值 {peak:.2f}  顶满 {top:.2f}%")
    ok = [r for r in rows if r[3] < 0.05 and r[1] >= 1500]  # 几乎不顶满、又够响
    if ok:
        best = max(ok, key=lambda r: r[1])  # 不顶满的里面最响的
        say(f"选 {best[0]}%（说话时 {best[1]:.0f}，没有顶满）")
    else:
        best = min(rows, key=lambda r: abs(r[1] - 5000))
        say(f"没有哪一档又够响又不顶满，先设成最接近的 {best[0]}%")
    subprocess.run(["pactl", "set-source-volume", src, f"{best[0]}%"])
    LOG.parent.mkdir(exist_ok=True)
    saved = json.loads(SAVED.read_text(encoding="utf-8")) if SAVED.exists() else {}
    saved[src] = best[0]
    SAVED.write_text(json.dumps(saved, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"已记下：Monika 启动时会把这个麦克风设成 {best[0]}%（{SAVED.name}）")
    LOG.write_text("\n".join(_lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
