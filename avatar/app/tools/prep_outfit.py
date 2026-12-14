#!/usr/bin/env python3
"""一套衣服（全身）→ 形象用的资源，并把 img/face.json 切到这套。

用法（在 avatar/app 目录，用系统 python3，要 cv2 / numpy / PIL）：
    python3 tools/prep_outfit.py winter

需要的文件（以 winter 为例）：
  img/clips/full/winter_916.png              站姿（1080x1920，每段视频的首尾帧）
  img/clips/full/winter_face/base.png        站姿脸部放大 3 倍的特写（768x768），裁自站姿图的 FACE_RECT
  img/clips/full/winter_face/blink.png       同一张特写，只有眼睛闭上
  img/clips/full/winter_face/mouth_half.png  只有嘴微张
  img/clips/full/winter_face/mouth_open.png  只有嘴张开
  img/clips/full/winter/<动作>.mp4           动作视频（文件名 = 动作名，小写字母加可选数字；带 _ 的不处理）

产出：
  img/clips/full/winter/v/<动作>.mp4         720x1280、每 12 帧一个关键帧
  img/clips/full/winter_blink.png / winter_m1.png / winter_m2.png   站姿图换上闭眼 / 半张 / 张开（只改脸那一块）
  img/clips/full/winter_face.png             脸部贴片图集 512x512：左上原样、右上闭眼、左下半张、右下张开；
                                             透明度 = 这一块要贴的范围（眼睛、嘴，边缘羽化）
  face.json 里：figures.bust 换成这套站姿；clips 换成这套的视频，每段带 track（每帧脸偏了多少、跟得准不准）
  旧的 face.json 已经另存在 img/_old_halfbody/face.json。
"""
import json, re, subprocess, sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

APP = Path(__file__).resolve().parent.parent
IMG = APP / "img"
FACE_JSON = IMG / "face.json"
NAME = re.compile(r"^[a-z]+\d*$")
FACE_RECT = {"winter": (412, 330, 256, 256)}   # 特写在站姿图（1080x1920）里的位置 x, y, 宽, 高
VW, VH = 720, 1280                             # 播放用的视频尺寸（半身取景时要放大，540 宽会糊）
SEARCH = 64                                    # 每帧在上一帧位置附近找脸的范围（播放尺寸的像素）


def load(p, size=None):
    im = Image.open(p).convert("RGB")
    if size:
        im = im.resize(size, Image.LANCZOS)
    return np.asarray(im).astype(np.float32)


def mask_of(base, var, grow):
    """变体和原图不一样的地方 → 羽化的范围（0~1）"""
    d = np.abs(var - base).sum(-1)
    m = (d > 30).astype(np.uint8)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))   # 去掉零星噪点
    m = cv2.dilate(m, np.ones((grow, grow), np.uint8))
    m = cv2.GaussianBlur(m.astype(np.float32), (0, 0), grow / 2.5)
    return np.clip(m * 1.4, 0, 1)


def encode(src, dst):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(src), "-an",
                    "-vf", f"scale={VW}:{VH}:flags=lanczos,fps=24", "-c:v", "libx264", "-preset", "slow",
                    "-crf", "18", "-g", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)], check=True)


def frames(path):
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, VH, VW, 3)


def corner_bg(fr):
    px = np.concatenate([fr[5:VH // 2, 5:40].reshape(-1, 3), fr[5:VH // 2, VW - 40:VW - 5].reshape(-1, 3)])
    return [int(v) for v in np.median(px, 0)]


def track(fr, tmpl, x0, y0):
    """每帧找脸：模板 = 站姿的眼睛到下巴（不含头发、蝴蝶结，免得被飘动的头发带偏）。返回 [dx, dy, 准不准 0~1]（播放尺寸像素）"""
    th, tw = tmpl.shape[:2]
    out, cx, cy = [], x0, y0
    for f in fr:
        g = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
        sx0, sy0 = max(0, cx - SEARCH), max(0, cy - SEARCH)
        sx1, sy1 = min(VW, cx + tw + SEARCH), min(VH, cy + th + SEARCH)
        r = cv2.matchTemplate(g[sy0:sy1, sx0:sx1], tmpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, loc = cv2.minMaxLoc(r)
        nx, ny = sx0 + loc[0], sy0 + loc[1]
        if score > .6:
            cx, cy = nx, ny
        out.append([cx - x0, cy - y0, round(float(score), 3)])
    return out


def main():
    outfit = sys.argv[1] if len(sys.argv) > 1 else "winter"
    full = IMG / "clips" / "full"
    still_p, fdir, cdir = full / f"{outfit}_916.png", full / f"{outfit}_face", full / outfit
    fx, fy, fw, fh = FACE_RECT[outfit]
    still = load(still_p)

    # ---- 脸部贴片
    base = load(fdir / "base.png")
    var = {k: load(fdir / f"{n}.png") for k, n in (("blink", "blink"), ("m1", "mouth_half"), ("m2", "mouth_open"))}
    eye_m = mask_of(base, var["blink"], 15)
    mouth_m = np.maximum(mask_of(base, var["m1"], 13), mask_of(base, var["m2"], 13))
    small = lambda a: cv2.resize(a, (fw, fh), interpolation=cv2.INTER_AREA)
    tiles = {"base": small(base), **{k: small(v) for k, v in var.items()}}
    em, mm = small(eye_m), small(mouth_m)
    atlas = np.zeros((512, 512, 4), np.float32)
    for (k, m), (ox, oy) in zip((("base", np.maximum(em, mm)), ("blink", em), ("m1", mm), ("m2", mm)),
                                ((0, 0), (256, 0), (0, 256), (256, 256))):
        t = cv2.resize(tiles[k], (256, 256), interpolation=cv2.INTER_AREA)
        atlas[oy:oy + 256, ox:ox + 256, :3] = t
        atlas[oy:oy + 256, ox:ox + 256, 3] = cv2.resize(m, (256, 256)) * 255
    Image.fromarray(atlas.clip(0, 255).astype(np.uint8), "RGBA").save(full / f"{outfit}_face.png")

    # 站姿图换脸：闭眼 / 半张 / 张开（贴片按范围羽化地盖上去）
    for k, m in (("blink", em), ("m1", mm), ("m2", mm)):
        im = still.copy()
        reg = im[fy:fy + fh, fx:fx + fw]
        im[fy:fy + fh, fx:fx + fw] = reg * (1 - m[..., None]) + tiles[k] * m[..., None]
        Image.fromarray(im.clip(0, 255).astype(np.uint8)).save(full / f"{outfit}_{k}.png")

    # 眼睛、嘴的位置（站姿图像素），给眨眼开关和脖子位置用
    def boxes(m, n):
        cnt, lab, st, _ = cv2.connectedComponentsWithStats((m > .5).astype(np.uint8))
        bs = sorted(st[1:], key=lambda s: -s[4])[:n]
        return [[int(fx + s[0]), int(fy + s[1]), int(s[2]), int(s[3])] for s in sorted(bs, key=lambda s: s[0])]
    eyes, mouth = boxes(em, 2), boxes(mm, 1)[0]

    # ---- 视频：转码 + 每帧跟脸
    sc = VW / still.shape[1]
    g_still = cv2.cvtColor(cv2.resize(still.astype(np.uint8), (VW, VH), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    tx, ty = int((fx + fw * .12) * sc), int((fy + fh * .38) * sc)       # 眉毛以下、脸颊之间，到下巴
    tmpl = g_still[ty:ty + int(fh * .55 * sc), tx:tx + int(fw * .76 * sc)]
    (cdir / "v").mkdir(exist_ok=True)
    clips = {}
    for src in sorted(cdir.glob("*.mp4")):
        name = src.stem
        if not NAME.match(name):
            continue
        dst = cdir / "v" / src.name
        if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
            encode(src, dst)
        fr = frames(dst)
        tr = track(fr, tmpl, tx, ty)
        ok = sum(1 for t in tr if t[2] > .75)
        print(f"{name}: {len(tr)} 帧，脸跟得准的 {ok} 帧，最大偏移 "
              f"{max(abs(t[0]) for t in tr)},{max(abs(t[1]) for t in tr)} 像素")
        clips[name] = {"file": f"clips/full/{outfit}/v/{src.name}", "crop": [0, 0, 1, 1], "bg": corner_bg(fr[0]),
                       "track": [[round(t[0] / VW, 5), round(t[1] / VH, 5), t[2]] for t in tr]}

    face = json.loads(FACE_JSON.read_text())
    face.setdefault("images", {}).update({outfit: f"clips/full/{outfit}_916.png",
                                          f"{outfit}_blink": f"clips/full/{outfit}_blink.png",
                                          f"{outfit}_m1": f"clips/full/{outfit}_m1.png",
                                          f"{outfit}_m2": f"clips/full/{outfit}_m2.png",
                                          f"{outfit}_face": f"clips/full/{outfit}_face.png"})
    H, W = still.shape[:2]
    face["figures"]["bust"] = {"image": outfit, "box": [0, 0, W, H], "crop": 1, "grid": True,
                               "eyes": eyes, "mouth": mouth,
                               "blinkImage": f"{outfit}_blink", "mouthImages": [f"{outfit}_m1", f"{outfit}_m2"]}
    # 旧设定稿里的静态姿势（另一身衣服）不再用
    for k in [k for k, v in face["figures"].items() if v.get("image", "").startswith("poses")]:
        del face["figures"][k]
    face["faceAtlas"] = {"image": f"{outfit}_face", "rect": [fx / W, fy / H, fw / W, fh / H]}
    face["outfit"] = outfit
    face["clips"] = clips
    FACE_JSON.write_text(json.dumps(face, ensure_ascii=False, indent=1) + "\n")
    print("眼睛", eyes, "嘴", mouth)
    print("现在的动作：" + "、".join(sorted(clips)))


if __name__ == "__main__":
    main()
