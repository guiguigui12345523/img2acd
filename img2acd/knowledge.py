# -*- coding: utf-8 -*-
"""制图规范知识库：图框 / 标题栏 / 图层 / 命令 / 特殊字符。

数据源：kb/cad-standards.json（AutoCAD 机械制图课件，用户提供）。
本模块把知识变成两样东西：
  1) brief()          —— 给视觉模型看的紧凑规范摘要，注入 prompt
  2) frame_entities() —— 直接生成图框 + 标题栏的图元，可写 DXF/DWG

用法:
    python -m img2acd.knowledge                      # 打印规范摘要
    python -m img2acd.knowledge frame out\\A4.dxf     # 生成 A4 图框
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Optional

KB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kb", "cad-standards.json")

_cache: Optional[dict] = None

TRUE_COLOR = {7: 0x000000, 1: 0xFF0000, 2: 0xFFFF00, 3: 0x00AA00,
              8: 0x808080, 4: 0x00FFFF}


def load(path: str = KB_PATH) -> dict:
    global _cache
    if _cache is None or path != KB_PATH:
        with open(path, "r", encoding="utf-8") as f:
            _cache = json.load(f)
    return _cache


# ---------------------------------------------------------------- 提示词摘要
def brief() -> str:
    """给模型看的规范摘要：十几行，别抢走图片本身的注意力。"""
    kb = load()
    a4 = kb["sheets"]["A4"]
    off = kb["frame"]["inner"]["offset"]
    tb = kb["title_block"]
    cols = "/".join(str(c) for c in tb["cols"])
    rows = "/".join(str(r) for r in tb["rows"])
    sc = "  ".join(f"{k}→{v['render']}" for k, v in kb["special_chars"].items() if k.startswith("%%"))
    return f"""# 制图规范（画图框/标题栏/文字时必须照这个来）
- 图幅 A4 = {a4['w']}×{a4['h']} mm；外框细实线，内框各边向内偏移 {off} mm、粗实线。
- 标题栏 {tb['width']}×{tb['height']} mm，定位在内框**右下角**；列宽 {cols}，行高 {rows}。
- 标题栏外框粗实线、内线细实线；也可用 TABLE 命令建表（TABLESTYLE：对齐中上、页边距 1.5）。
- 图层与颜色：OUTLINE=7(粗) CENTER=1 DIM=2 TEXT=3 HATCH=8 HIDDEN=4 FRAME=7。
- 文字：长仿宋体，图名字高 7、标注 3.5、小字 2.5，宽度因子 1.0。
- 特殊字符：{sc}（例：Ø20 写 %%c20，45° 写 45%%d，±0.02 写 %%p0.02）。
- 图上已有图框的：图框只画外框+内框两个矩形，标题栏细节写进 notes，不要逐格画。
"""


def special_chars() -> Dict[str, str]:
    return {k: v["render"] for k, v in load()["special_chars"].items()}


# ---------------------------------------------------------------- 检索
def search(query: str, k: int = 3, kind: Optional[str] = None):
    """在制图规范条目里检索（BM25+同义词），返回命中的条目与摘要。"""
    from . import kbsearch
    return kbsearch.search(query, k=k, kind=kind)


def topics() -> List[str]:
    from . import kbsearch
    return [d["title"] for d in kbsearch.load_topics()]


def topic_brief(query: str, k: int = 2) -> str:
    """按关键词从专题库捞要点，拼成能塞进提示词的一小段；没命中回空串。

    这是知识库真正"起作用"的地方：模型看具体图纸时才按需注入对应规范，
    而不是每次把整本规范都塞进去（那样只会稀释图片本身的注意力）。
    """
    q = (query or "").strip()
    if not q:
        return ""
    try:
        from . import kbsearch
        hits = kbsearch.search(q, k=k)
    except Exception:                     # 知识库坏了不能拖垮主流程
        return ""
    if not hits:
        return ""
    lines = ["# 相关制图知识（课程知识库检索，适用于本图时照做）"]
    for h in hits:
        snip = h["snippet"].strip()
        if len(snip) > 120:                      # 注入要短，长了自己就成了噪音
            snip = snip[:120] + "…"
        lines.append(f"- {h['title']}：{snip}")
    # 抑制副作用：模型看到规范后容易加步骤（把标注/剖面线也画出来），反而被长度上限截断
    lines.append("- 以上只用于规范细节（图层、线宽、字高、%%c 这类写法）；"
                 "**不要因此增加步骤数量**，画不出来的（剖面线、粗糙度、公差框格）照旧写进 notes。")
    return "\n".join(lines)


def brief_for(query: str, k: int = 2) -> str:
    """按任务挑规范片段（topic_brief 的旧名字，语义完全相同）。"""
    return topic_brief(query, k=k)


def checklist() -> List[str]:
    return list(load()["checklist"])


# ---------------------------------------------------------------- 图框生成
def _grid(x0: float, y0: float, cols: List[float], rows: List[float]) -> List[float]:
    xs = [x0]
    for w in cols:
        xs.append(xs[-1] + w)
    ys = [y0 + sum(rows)]
    for h in rows:
        ys.append(ys[-1] - h)
    return xs, ys


def frame_entities(sheet: str = "A4", title: str = "") -> List[tuple]:
    """返回 [(layer, kind, payload, thick)]，单位 mm，原点在图纸左下角。

    kind: rect((p1,p2)) / line((p1,p2)) / text((文字, (x,y), 字高))
    """
    kb = load()
    if sheet not in kb["sheets"]:
        raise ValueError(f"不支持的图幅 {sheet}，可选 {list(kb['sheets'])}")
    sw, sh = kb["sheets"][sheet]["w"], kb["sheets"][sheet]["h"]
    off = kb["frame"]["inner"]["offset"]
    if isinstance(off, dict):                     # 支持 {left:25, other:10} 这类装订边写法
        left = off.get("left", 10)
        right = top = bottom = off.get("other", 10)
    else:
        left = right = top = bottom = off
    tb = kb["title_block"]
    cols, rows = tb["cols"], tb["rows"]
    tw, th = tb["width"], tb["height"]

    E: List[tuple] = []
    E.append(("FRAME", "rect", ((0, 0), (sw, sh)), False))                      # 外框 细
    E.append(("FRAME", "rect", ((left, bottom), (sw - right, sh - top)), True))  # 内框 粗

    x0, y0 = sw - right - tw, bottom              # 内框右下角
    E.append(("FRAME", "rect", ((x0, y0), (x0 + tw, y0 + th)), True))
    xs, ys = _grid(x0, y0, cols, rows)

    for x in xs[1:-1]:                                                 # 竖分隔线
        E.append(("FRAME", "line", ((x, y0), (x, y0 + th)), False))
    for y in ys[1:-1]:                                                 # 横分隔线
        E.append(("FRAME", "line", ((x0, y), (x0 + tw, y)), False))

    # 单元格文字：空串表示被左边合并，遇到下一个非空为止
    cells = tb.get("cells", [])
    for r, row in enumerate(cells):
        if r >= len(rows):
            break
        c = 0
        while c < min(len(row), len(cols) - 1):                        # 最后一列单独处理
            txt = (row[c] or "").strip()
            if not txt:
                c += 1
                continue
            span = 1
            while (c + span < min(len(row), len(cols) - 1)
                   and not (row[c + span] or "").strip()):
                span += 1
            xs_l, xs_r = xs[c], xs[min(c + span, len(xs) - 1)]
            cy = (ys[r] + ys[r + 1]) / 2
            E.append(("TEXT", "text", (txt, ((xs_l + xs_r) / 2, cy), 2.5), False))
            c += span

    right_labels = ["(单位名称)", "(图样名称)", "(图样代号)", "(投影符号)"]
    xr = (xs[-2] + xs[-1]) / 2
    for r in range(min(len(rows), len(right_labels))):
        E.append(("TEXT", "text", (right_labels[r], (xr, (ys[r] + ys[r + 1]) / 2), 2.5), False))

    if title:
        E.append(("TEXT", "text", (title, (x0 + 40, ys[1] - 3), 5), False))
    return E


def frame_to_dxf(path: str, sheet: str = "A4", title: str = "") -> int:
    """把图框写成 DXF，返回实体数。"""
    import ezdxf

    kb = load()
    doc = ezdxf.new("R2018", setup=True)
    for lay in kb["layers"]:
        name = lay["name"]
        if name not in doc.layers:
            l = doc.layers.add(name, color=lay["color"])
            l.dxf.true_color = TRUE_COLOR.get(lay["color"], 0x000000)
    msp = doc.modelspace()
    # 中文显示：txt.shx + gbcbig.shx 大字体（AutoCAD 里 STYLE 命令同款）
    if "HZ" not in doc.styles:
        st = doc.styles.add("HZ", font="txt.shx")
        st.dxf.bigfont = "gbcbig.shx"
    n = 0
    for layer, kind, payload, thick in frame_entities(sheet, title):
        at = {"layer": layer, "lineweight": 50 if thick else 18}
        if kind == "rect":
            p1, p2 = payload
            msp.add_lwpolyline([p1, (p2[0], p1[1]), p2, (p1[0], p2[1])], close=True, dxfattribs=at)
        elif kind == "line":
            msp.add_line(payload[0], payload[1], dxfattribs=at)
        else:
            txt, (tx, ty), h = payload
            msp.add_text(txt, height=h,
                         dxfattribs={**at, "layer": "TEXT", "style": "HZ"}).set_placement((tx, ty))
        n += 1
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    doc.saveas(path)
    return n


def _main() -> None:
    import sys
    argv = sys.argv[1:]

    def opt(flag: str, default: str = "") -> str:
        i = argv.index(flag) if flag in argv else -1
        return argv[i + 1] if 0 <= i < len(argv) - 1 else default

    if not argv:
        print(brief())
        return
    if argv[0] == "frame":
        out = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else "out/A4-图框.dxf"
        sheet = opt("--sheet", "A4")
        title = opt("--title", "")
        n = frame_to_dxf(out, sheet, title)
        print(f"已生成图框: {out}  ({sheet}, {n} 个图元)")
        return
    print(brief())


if __name__ == "__main__":
    _main()
