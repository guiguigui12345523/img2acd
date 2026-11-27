"""数据工厂：批量造「图纸图片 + 精确步骤标签」，用于训练与评测。

生成的是参数化零件图（板/法兰/轴/支架），渲染成 CAD 截图风格（白底、蓝黑线、细线、图框），
标签就是生成时用的那份步骤计划 —— 坐标 100% 正确，不需要人工标注。
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
from typing import Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw, ImageFont

from img2acd.plan import Plan, Step, normalize

OUTLINE = (35, 55, 220)
CENTER = (200, 40, 40)
DIM = (30, 90, 200)
TEXT = (20, 20, 20)
HIDDEN = (120, 60, 160)


# ------------------------------------------------------------------ 图形家族


def _plate(rng: random.Random) -> Plan:
    """带孔平板：外轮廓 + 中心线 + 若干孔 + 尺寸 + 图名。"""
    w = rng.uniform(300, 420)
    h = rng.uniform(200, 320)
    x0 = (1000 - w) / 2
    y0 = (1000 - h) / 2
    x1, y1 = x0 + w, y0 + h
    steps: List[Step] = []

    steps.append(Step(op="line", layer="CENTER", points=[[x0 - 30, (y0 + y1) / 2], [x1 + 30, (y0 + y1) / 2]]))
    steps.append(Step(op="line", layer="CENTER", points=[[(x0 + x1) / 2, y0 - 30], [(x0 + x1) / 2, y1 + 30]]))
    steps.append(Step(op="rect", layer="OUTLINE", corner=[x0, y0], corner2=[x1, y1]))

    n = rng.choice([0, 1, 2, 4])
    r = rng.uniform(30, 55)
    if n == 1:
        steps.append(Step(op="circle", layer="OUTLINE", center=[(x0 + x1) / 2, (y0 + y1) / 2], radius=r))
    elif n == 2:
        off = w * 0.22
        steps.append(Step(op="circle", layer="OUTLINE", center=[(x0 + x1) / 2 - off, (y0 + y1) / 2], radius=r))
        steps.append(Step(op="circle", layer="OUTLINE", center=[(x0 + x1) / 2 + off, (y0 + y1) / 2], radius=r))
    elif n == 4:
        m = 55
        for cx, cy in ((x0 + m, y0 + m), (x1 - m, y0 + m), (x0 + m, y1 - m), (x1 - m, y1 - m)):
            steps.append(Step(op="circle", layer="OUTLINE", center=[cx, cy], radius=r * 0.55))
            steps.append(Step(op="circle", layer="HIDDEN", center=[cx, cy], radius=r * 0.8))

    steps.append(Step(op="dim", layer="DIM", kind="linear", p1=[x0, y0], p2=[x0, y1], at=[x0 - 45, y0]))
    steps.append(Step(op="dim", layer="DIM", kind="linear", p1=[x0, y1], p2=[x1, y1], at=[x1, y1 + 45]))
    steps.append(Step(op="text", layer="TEXT", text="平板", at=[x0, y1 + 80], height=26))
    return Plan(title="平板", category="机械零件图", layers=_layers(steps), steps=steps)


def _flange(rng: random.Random) -> Plan:
    """法兰盘：外圆 + 内孔 + 螺栓孔 + 中心线。"""
    cx, cy = 500, 480
    R = rng.uniform(200, 300)
    steps: List[Step] = [
        Step(op="line", layer="CENTER", points=[[cx - R - 60, cy], [cx + R + 60, cy]]),
        Step(op="line", layer="CENTER", points=[[cx, cy - R - 60], [cx, cy + R + 60]]),
        Step(op="circle", layer="OUTLINE", center=[cx, cy], radius=R),
        Step(op="circle", layer="OUTLINE", center=[cx, cy], radius=R * rng.uniform(0.35, 0.55)),
    ]
    n = rng.choice([4, 6, 8])
    rr = R * rng.uniform(0.65, 0.8)
    hr = R * rng.uniform(0.05, 0.09)
    for i in range(n):
        a = 2 * math.pi * i / n + rng.uniform(-0.05, 0.05)
        steps.append(Step(op="circle", layer="HIDDEN",
                          center=[cx + rr * math.cos(a), cy + rr * math.sin(a)], radius=hr))
    steps.append(Step(op="text", layer="TEXT", text="法兰盘", at=[cx - 160, cy + R + 80], height=26))
    return Plan(title="法兰盘", category="机械零件图", layers=_layers(steps), steps=steps)


def _bracket(rng: random.Random) -> Plan:
    """支架：矩形底 + 上方圆头 + 圆弧过渡。"""
    w = rng.uniform(280, 380)
    h = rng.uniform(180, 240)
    x0 = (1000 - w) / 2
    y1 = 780
    y0 = y1 - h
    x1 = x0 + w
    cx, cy = (x0 + x1) / 2, y0
    R = w * rng.uniform(0.26, 0.34)
    steps: List[Step] = [
        Step(op="line", layer="CENTER", points=[[cx, y0 - R - 40], [cx, y1 + 40]]),
        Step(op="line", layer="CENTER", points=[[x0 - 40, y1 - 6], [x1 + 40, y1 - 6]]),
        Step(op="polyline", layer="OUTLINE", closed=True,
             points=[[x0, y1], [x0, y0], [x1, y0], [x1, y1]]),
        Step(op="arc", layer="OUTLINE", center=[cx, cy], radius=R, start=0, end=180),
        Step(op="circle", layer="OUTLINE", center=[cx, cy], radius=R * 0.55),
        Step(op="line", layer="CENTER", points=[[x0, y1 - 6], [x1, y1 - 6]]),
        Step(op="dim", layer="DIM", kind="linear", p1=[x0, y1], p2=[x1, y1], at=[cx, y1 + 55]),
        Step(op="text", layer="TEXT", text="支架", at=[x0, y1 + 100], height=26),
    ]
    return Plan(title="支架", category="机械零件图", layers=_layers(steps), steps=steps)


def _layers(steps: List[Step]) -> List[Dict]:
    color = {"OUTLINE": 5, "CENTER": 1, "DIM": 2, "TEXT": 3, "HIDDEN": 4, "HATCH": 8}
    names = []
    for s in steps:
        if s.layer not in names:
            names.append(s.layer)
    return [{"name": n, "color": color.get(n, 7)} for n in names]


FAMILIES = {"plate": _plate, "flange": _flange, "bracket": _bracket}


# -------------------------------------------------------------------- 渲染


def render(plan: Plan, path: str, size=(1330, 900), seed: int = 0) -> str:
    """CAD 截图风格：白底、蓝/黑细线、红色中心线、顶部图框。"""
    rng = random.Random(seed)
    W, H = size
    img = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 15)
        small = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 12)
    except OSError:
        font = small = ImageFont.load_default()

    m = 18
    d.rectangle([m, m, W - m, H - m], outline=(120, 120, 120), width=1)

    # 图元落在中间区域，四周留出图框与标题栏
    pad = 70
    dx, dy = pad, pad
    sx = (W - 2 * pad) / 1000.0
    sy = (H - 2 * pad - 60) / 1000.0
    k = min(sx, sy)

    def t(p):
        return (dx + p[0] * k, dy + p[1] * k)

    for s in plan.steps:
        col = {"CENTER": CENTER, "DIM": DIM, "TEXT": TEXT, "HIDDEN": HIDDEN}.get(s.layer, OUTLINE)
        wdt = 1 if s.layer in ("CENTER", "DIM", "HIDDEN") else 2
        if s.op in ("line", "polyline") and s.points:
            pts = [t(p) for p in s.points]
            if s.op == "polyline" and s.closed:
                pts = pts + [pts[0]]
            d.line(pts, fill=col, width=wdt)
        elif s.op == "circle" and s.center:
            cx, cy = t(s.center)
            r = s.radius * k
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=wdt)
        elif s.op == "arc" and s.center:
            cx, cy = t(s.center)
            r = s.radius * k
            d.arc([cx - r, cy - r, cx + r, cy + r], start=-s.end, end=-s.start, fill=col, width=wdt)
        elif s.op == "rect" and s.corner and s.corner2:
            a, b = t(s.corner), t(s.corner2)
            d.rectangle([min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])],
                        outline=col, width=wdt)
        elif s.op == "text" and s.at:
            d.text(t(s.at), s.text, fill=col, font=font)
        elif s.op == "dim" and s.p1 and s.p2 and s.at:
            a, b = t(s.p1), t(s.p2)
            d.line([a, b], fill=col, width=1)
            for q in (a, b):
                d.line([(q[0] - 4, q[1]), (q[0] + 4, q[1])], fill=col, width=1)
                d.line([(q[0], q[1] - 4), (q[0], q[1] + 4)], fill=col, width=1)

    # 右侧标题栏（真实图纸都有，模型要学会忽略它）
    bx = W - 300
    d.rectangle([bx, H - 130, W - m, H - m], outline=(120, 120, 120), width=1)
    d.line([(bx, H - 96), (W - m, H - 96)], fill=(150, 150, 150), width=1)
    d.text((bx + 10, H - 122), "比例 1:4    材料", fill=(80, 80, 80), font=small)
    d.text((bx + 10, H - 88), plan.title, fill=(40, 40, 40), font=font)
    img.save(path)
    # 记下"网格坐标 → 图像 0~1000 坐标"的映射，评测时把标签换到模型坐标系
    plan.meta["render"] = {"w": W, "h": H, "dx": dx, "dy": dy, "k": k}
    return path


def grid_to_image(px: float, py: float, m: Dict) -> List[float]:
    """把生成用的 0~1000 网格坐标换成"相对整张图"的 0~1000 坐标。"""
    return [(m["dx"] + px * m["k"]) / m["w"] * 1000.0,
            (m["dy"] + py * m["k"]) / m["h"] * 1000.0]


# ---------------------------------------------------------------------- 入口


def generate(out_dir: str, count: int, seed: int = 20261127) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    rng = random.Random(seed)
    made = []
    for i in range(count):
        fam = list(FAMILIES)[i % len(FAMILIES)]
        plan = FAMILIES[fam](rng)
        normalize(plan)
        name = f"{i + 1:03d}-{fam}"
        png = os.path.join(out_dir, name + ".png")
        render(plan, png, seed=i)
        plan.meta["family"] = fam
        plan.save(os.path.join(out_dir, name + ".json"))
        made.append(name)
    return made


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 9
    names = generate(out, n)
    print(f"生成 {len(names)} 份到 {out}")
    for x in names:
        print("  ", x)
