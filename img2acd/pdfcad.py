# -*- coding: utf-8 -*-
"""CAD 导出 PDF → DXF 精确还原。

原理：CAD 打印出的 PDF 里线条是矢量路径（不是像素），直接搬进 CAD，
坐标精度 100%，不需要视觉模型猜坐标。

CLI:
    python -m img2acd.pdfcad 图纸.pdf out\\还原.dxf [--scale 1.4111] [--rotate -90] [--dwg]
"""
from __future__ import annotations

import collections
import math
import os
import sys
from typing import Dict, List, Optional, Tuple

import pymupdf

PT_TO_MM = 25.4 / 72.0
DEFAULT_SCALE = PT_TO_MM * 4.0     # A4 上按 1:4 出图 → 模型空间 mm

LAYER_OF_COLOR = {
    (0.0, 0.0, 0.0): ("轮廓线", 7, 0x000000),
    (0.0, 0.0, 1.0): ("标注", 5, 0x0000FF),
    (0.0, 0.8666700124740601, 0.43136999011039734): ("中心线", 3, 0x00AA00),
}
DEFAULT_LAYER = ("其他", 8, 0x808080)


def layer_for(d: dict) -> str:
    col = d.get("color")
    if isinstance(col, (list, tuple)):
        best, bestd = None, 9e9
        for k, v in LAYER_OF_COLOR.items():
            dist = sum((a - b) ** 2 for a, b in zip(col, k))
            if dist < bestd:
                bestd, best = dist, v
        if bestd < 0.05:
            return best[0]
    return DEFAULT_LAYER[0]


def bezier3(p0, p1, p2, p3, n: int = 14) -> List[Tuple[float, float]]:
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        pts.append((
            u ** 3 * p0.x + 3 * u ** 2 * t * p1.x + 3 * u * t ** 2 * p2.x + t ** 3 * p3.x,
            u ** 3 * p0.y + 3 * u ** 2 * t * p1.y + 3 * u * t ** 2 * p2.y + t ** 3 * p3.y,
        ))
    return pts


def collect(page, scale: float) -> List[tuple]:
    """把矢量路径收成 [(layer, pts, closed, thick)]，坐标已换算 mm（y 向上）。"""
    rm = page.rotation_matrix
    disp_h = page.rect.height

    def T(pt):
        xd = rm.a * pt.x + rm.c * pt.y + rm.e
        yd = rm.b * pt.x + rm.d * pt.y + rm.f
        return (xd * scale, (disp_h - yd) * scale)

    out: List[tuple] = []
    for d in page.get_drawings():
        layer = layer_for(d)
        thick = (d.get("width") or 0) >= 1.2
        for it in d["items"]:
            k = it[0]
            if k == "l":
                out.append((layer, [T(it[1]), T(it[2])], False, thick))
            elif k == "c":
                out.append((layer, [T(pymupdf.Point(x, y)) for x, y in bezier3(*it[1:5])], False, thick))
            elif k == "qu":
                q = it[1]
                out.append((layer, [T(p) for p in (q.ul, q.ur, q.lr, q.ll, q.ul)], True, thick))
            elif k == "re":
                r = it[1]
                cs = [(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1), (r.x0, r.y0)]
                out.append((layer, [T(pymupdf.Point(x, y)) for x, y in cs], True, thick))
    return out


def page_info(path: str) -> dict:
    """给比例反推用：页面尺寸、旋转、各图层的标注线长度样本。"""
    doc = pymupdf.open(path)
    page = doc[0]
    info = {"pages": doc.page_count, "rotation": page.rotation,
            "width": page.rect.width, "height": page.rect.height}
    doc.close()
    return info


def convert(src: str, dst: str, scale: Optional[float] = None,
            rotate: float = 0.0) -> Dict[str, object]:
    """PDF → DXF。返回 {'out','entities','size','stats'}。"""
    import ezdxf

    scale = DEFAULT_SCALE if scale is None else scale
    doc = pymupdf.open(src)
    page = doc[0]
    items = collect(page, scale)
    doc.close()
    if not items:
        raise ValueError(f"{src} 里没有可提取的矢量路径（可能是扫描件）")

    if rotate:
        a = math.radians(rotate)
        ca, sa = math.cos(a), math.sin(a)
        items = [(l, [(x * ca - y * sa, x * sa + y * ca) for x, y in pts], c, t)
                 for l, pts, c, t in items]

    xs = [x for _, pts, _, _ in items for x, y in pts]
    ys = [y for _, pts, _, _ in items for x, y in pts]
    dx, dy = -min(xs), -min(ys)

    dxf = ezdxf.new("R2018", setup=True)
    for name, color, true in (("轮廓线", 7, 0x000000), ("标注", 5, 0x0000FF),
                              ("中心线", 3, 0x00AA00), ("其他", 8, 0x808080)):
        if name not in dxf.layers:
            lay = dxf.layers.add(name, color=color)
            lay.dxf.true_color = true          # 7 号色在白底查看器里会渲染成白色
    msp = dxf.modelspace()

    stats: collections.Counter = collections.Counter()
    for layer, pts, closed, thick in items:
        attribs = {"layer": layer, "lineweight": 50 if thick else 18}
        if len(pts) == 2 and not closed:
            msp.add_line((pts[0][0] + dx, pts[0][1] + dy),
                         (pts[1][0] + dx, pts[1][1] + dy), dxfattribs=attribs)
            stats[layer + ":line"] += 1
        else:
            msp.add_lwpolyline([(x + dx, y + dy) for x, y in pts], close=closed, dxfattribs=attribs)
            stats[layer + ":poly"] += 1

    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    dxf.saveas(dst)
    return {
        "out": dst,
        "entities": sum(stats.values()),
        "size": (max(xs) - min(xs), max(ys) - min(ys)),
        "stats": dict(stats),
        "scale": scale,
    }


def measure_dim_lines(dxf_path: str, layer: str = "标注") -> List[float]:
    """量标注线的长度（降序）。图纸比例不写在标题栏时，用它反推 scale。"""
    import ezdxf

    doc = ezdxf.readfile(dxf_path)
    vals: List[float] = []
    for e in doc.modelspace():
        if e.dxftype() != "LINE" or e.dxf.layer != layer:
            continue
        s, t = e.dxf.start, e.dxf.end
        if abs(t.x - s.x) < 0.5:            # 竖直标注线
            L = abs(t.y - s.y)
        elif abs(t.y - s.y) < 0.5:          # 水平标注线
            L = abs(t.x - s.x)
        else:
            continue
        if L > 3:
            vals.append(L)
    return sorted(vals, reverse=True)


def _main() -> None:
    argv = sys.argv[1:]
    if len(argv) < 2:
        print(__doc__)
        return

    def opt(flag: str, default: str = "") -> str:
        i = argv.index(flag) if flag in argv else -1
        return argv[i + 1] if 0 <= i < len(argv) - 1 else default

    src, dst = argv[0], argv[1]
    scale = float(opt("--scale")) if "--scale" in argv else None
    rotate = float(opt("--rotate", "0"))
    info = convert(src, dst, scale, rotate)
    print(f"已写出: {info['out']}")
    print(f"缩放 1pt={info['scale']:.4f}mm  旋转 {rotate:g}°  "
          f"图幅 {info['size'][0]:.1f} x {info['size'][1]:.1f} mm  实体 {info['entities']}")
    for k, v in sorted(info["stats"].items()):
        print(f"  {k}: {v}")

    if "--dwg" in argv:
        from . import dxf2dwg
        dwg = os.path.splitext(dst)[0] + ".dwg"
        rc = dxf2dwg.convert(dst, dwg)
        if rc:
            print(f"转 DWG 失败（rc={rc}）", file=sys.stderr)
            sys.exit(rc)


if __name__ == "__main__":
    _main()
