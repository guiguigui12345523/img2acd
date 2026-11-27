"""几何优先：直接从像素里矢量化出精确坐标，不用模型猜。

用来对比"让视觉模型报坐标"和"把坐标从像素里算出来"的精度差距。
复用 img2dwg 的矢量化内核（中线骨架、RDP 简化、圆/弧识别）。
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG2DWG = r"D:\写个桂\img2dwg"
if IMG2DWG not in sys.path:
    sys.path.insert(0, IMG2DWG)

from img2acd.plan import Plan, Step, normalize


def _params(max_side: int = 1400, **kw):
    from img2cad.pipeline import Params

    base = dict(mode="centerline", max_side=max_side, threshold_method="otsu",
                simplify=1.0, min_length=5.0, circle_tol=1.6, arc_min_sweep=25.0,
                units_per_px=1.0, flip_y=False, layer_name="OUTLINE", layer_by_color=False)
    base.update(kw)
    return Params(**base)


def trace_plan(image_path: str, max_side: int = 1400, **kw) -> Plan:
    """图片 → Plan（坐标已是"相对整张图"的 0~1000 空间）。"""
    from img2cad import pipeline as P

    params = _params(max_side, **kw)
    res = P.run(params, image_path=image_path)
    if res.error:
        raise RuntimeError(res.error)
    if not res.shapes:
        raise RuntimeError("图里没提取到线")

    ow, oh = res.orig_size
    scale = params.scale_per_px(ow)          # 1 像素 = scale 个"CAD 单位"
    # flip_y=False 时 CAD 坐标 = 像素坐标 * scale —— 反算回"相对整图 0~1000"
    kx = 1000.0 / (ow * scale) if scale else 1.0
    ky = 1000.0 / (oh * scale) if scale else 1.0
    kk = (kx + ky) / 2

    steps: List[Step] = []
    for sh in res.shapes:
        kind = getattr(sh, "kind", "polyline")
        pts = [[float(p[0]) * kx, float(p[1]) * ky] for p in sh.points]
        if kind == "circle" and sh.center is not None:
            steps.append(Step(op="circle", layer="OUTLINE",
                              center=[sh.center[0] * kx, sh.center[1] * ky],
                              radius=float(sh.radius) * kk, desc="矢量化得到的圆"))
        elif kind == "arc" and sh.center is not None:
            steps.append(Step(op="arc", layer="OUTLINE",
                              center=[sh.center[0] * kx, sh.center[1] * ky],
                              radius=float(sh.radius) * kk,
                              start=float(sh.start_angle), end=float(sh.end_angle),
                              desc="矢量化得到的圆弧"))
        elif len(pts) >= 2:
            steps.append(Step(op="polyline", layer="OUTLINE", points=pts,
                              closed=bool(sh.closed), desc="矢量化得到的折线"))

    plan = Plan(title="矢量化结果", layers=[{"name": "OUTLINE", "color": 7}], steps=steps)
    normalize(plan)
    plan.meta["trace"] = {"shapes": len(res.shapes), "orig_size": [ow, oh],
                          "threshold": res.threshold_used, "elapsed": res.elapsed}
    return plan


if __name__ == "__main__":
    p = trace_plan(sys.argv[1])
    print(f"{sys.argv[1]}: {len(p.steps)} 个图元  {p.meta['trace']}")
