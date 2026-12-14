"""生成一个占位的形象设定稿（img/sheet.png + img/face.json），让形象窗口没有自己的立绘也能跑起来。

    /usr/bin/python3 avatar/app/tools/make_placeholder.py

画的是一个抽象的人形剪影（四个角度：正面、3/4、侧面、背面），粒子照着它取色。
想换成自己的角色：照 face.json 的格式放自己的设定稿和动作视频，见 tools/prep_outfit.py。
"""
import json
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "img"
BG = (197, 190, 181)
W, H = 260, 980
SKIN, HAIR, COAT, DARK, EYE = (240, 214, 196), (96, 70, 58), (92, 108, 140), (52, 54, 66), (60, 90, 80)


def figure(d: ImageDraw.ImageDraw, ox: int, view: str):
    cx = ox + W // 2
    sx = {"front": 1.0, "quarter": .85, "side": .6, "back": 1.0}[view]
    # 头发（后面）、脸
    d.ellipse([cx - 62 * sx, 30, cx + 62 * sx, 190], fill=HAIR)
    d.rectangle([cx - 60 * sx, 110, cx + 60 * sx, 330], fill=HAIR)
    if view != "back":
        off = {"front": 0, "quarter": 10, "side": 26}[view]
        d.ellipse([cx - 46 * sx + off, 60, cx + 46 * sx + off, 190], fill=SKIN)
        d.chord([cx - 52 * sx + off, 40, cx + 52 * sx + off, 130], 180, 360, fill=HAIR)
    d.rectangle([cx - 14, 185, cx + 14, 215], fill=SKIN)
    # 大衣、手臂
    d.polygon([(cx - 70 * sx, 215), (cx + 70 * sx, 215), (cx + 95 * sx, 640), (cx - 95 * sx, 640)], fill=COAT)
    for s in (-1, 1):
        if view == "side" and s == 1:
            continue
        x0 = cx + s * 70 * sx
        d.polygon([(x0, 225), (x0 + s * 28, 235), (x0 + s * 40, 560), (x0 + s * 14, 560)], fill=COAT)
        d.ellipse([x0 + s * 27 - 14, 552, x0 + s * 27 + 14, 588], fill=SKIN)
    # 腿、鞋
    for s in (-1, 1):
        x0 = cx + s * 28 * sx
        d.rectangle([x0 - 15, 640, x0 + 15, 920], fill=DARK)
        d.ellipse([x0 - 22, 905, x0 + 26, 945], fill=DARK)


def main():
    views = ["front", "quarter", "side", "back"]
    sheet = Image.new("RGB", (W * len(views), H), BG)
    d = ImageDraw.Draw(sheet)
    for i, v in enumerate(views):
        figure(d, i * W, v)
    # 正面的眼睛、嘴（眨眼、说话时在这里换颜色）
    cx = W // 2
    eyes = [[cx - 30, 118, 18, 16], [cx + 12, 118, 18, 16]]
    mouth = [cx - 10, 158, 20, 9]
    for e in eyes:
        d.ellipse([e[0], e[1], e[0] + e[2], e[1] + e[3]], fill=EYE)
    d.ellipse([mouth[0], mouth[1], mouth[0] + mouth[2], mouth[1] + mouth[3]], fill=(196, 120, 120))
    OUT.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT / "sheet.png")
    box = lambda i: [i * W, 0, W, H]
    face = {
        "_说明": "占位形象（tools/make_placeholder.py 生成）。sheet 是设定稿；figures 里每个角度：box=[x,y,宽,高]，eyes/mouth=[x,y,宽,高]；bg 是背景色。"
                 "clips 可以加动作视频：{\"名字\": {\"file\": \"clips/x.mp4\", \"crop\": [0,0,1,1], \"loop\": false}}。",
        "sheet": "sheet.png", "bg": list(BG),
        "figures": {
            "front": {"box": box(0), "eyes": eyes, "mouth": mouth, "crop": .47},
            "quarter": {"box": box(1), "crop": .47},
            "side": {"box": box(2), "crop": .47},
            "back": {"box": box(3), "crop": .47},
            "bust": {"box": box(0), "eyes": eyes, "mouth": mouth, "crop": .47},
        },
        "images": {}, "clips": {},
    }
    (OUT / "face.json").write_text(json.dumps(face, ensure_ascii=False, indent=1), encoding="utf-8")
    print("写好了：", OUT / "sheet.png", OUT / "face.json")


if __name__ == "__main__":
    main()
