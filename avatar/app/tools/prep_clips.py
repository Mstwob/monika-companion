#!/usr/bin/env python3
"""把 img/clips/ 里的动作视频转成形象用的小视频，并登记到 img/face.json。

用法（在 avatar/app 目录）：
    python3 tools/prep_clips.py            # 处理新的或改过的
    python3 tools/prep_clips.py --all      # 全部重做

规则：
  - 文件名就是动作名：wave.mp4、talk2.mp4（同一动作的第几段）……名字只能是小写字母加可选数字。
    以 _ 开头、带 _orig / _side 之类下划线的不处理。
  - 输出 img/clips/v/<名字>.mp4：540x960、24 帧、无声、每 12 帧一个关键帧（跳回开头快）。
    原来 1080x1920 的视频没有硬件解码时很吃 CPU，每帧传显卡也慢，形象会一顿一顿的。
  - 背景色取第一帧上半部分两侧的中位数，写进 face.json 的 clips[名字].bg（抠背景用）。
"""
import json, re, subprocess, sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
CLIPS = APP / "img" / "clips"
OUT = CLIPS / "v"
FACE = APP / "img" / "face.json"
NAME = re.compile(r"^[a-z]+\d*$")


def corner_bg(path: Path) -> list[int]:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-frames:v", "1",
                          "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    # 只取上半部分的两侧（下面两个角常有人物的衣服），取中位数
    w, h, px = 108, 192, []
    for y in range(2, h // 2):
        for x in list(range(2, 10)) + list(range(w - 10, w - 2)):
            i = (y * w + x) * 3
            px.append(raw[i:i + 3])
    return [sorted(p[c] for p in px)[len(px) // 2] for c in range(3)]


def main() -> None:
    redo = "--all" in sys.argv
    OUT.mkdir(exist_ok=True)
    face = json.loads(FACE.read_text())
    clips = face.setdefault("clips", {})
    done = []
    for src in sorted(CLIPS.glob("*.mp4")):
        name = src.stem
        if not NAME.match(name):
            continue
        dst = OUT / src.name
        if dst.exists() and not redo and dst.stat().st_mtime >= src.stat().st_mtime and name in clips:
            continue
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-an",
                        "-vf", "scale=540:960:flags=lanczos,fps=24", "-c:v", "libx264", "-preset", "slow",
                        "-crf", "18", "-g", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)],
                       check=True)
        old = clips.get(name, {})
        clips[name] = {"file": f"clips/v/{src.name}", "crop": old.get("crop", [0, 0, 1, 1]), "bg": corner_bg(dst)}
        if "loop" in old:
            clips[name]["loop"] = old["loop"]
        done.append(name)
    FACE.write_text(json.dumps(face, ensure_ascii=False, indent=1) + "\n")
    print("处理了：" + ("、".join(done) if done else "（没有新的）"))
    print("现在的动作：" + "、".join(sorted(clips)))


if __name__ == "__main__":
    main()
