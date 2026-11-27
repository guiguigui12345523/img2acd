"""把步骤计划编译成 AutoCAD 脚本（.scr）与可读的命令序列。

经验规则（已在 AutoCAD 2027 + accoreconsole 实测）：
* 空行 = 回车，只在命令确实需要结束时才写，否则会重复上一条命令；
* 命令名用 `_` 前缀的英文名，中文版/英文版都能跑；
* .scr 按 GBK 写，中文图层名与中文文字才能被正确识别；
* DWG 用 QSAVE（同名直接覆盖，不弹窗）；DWT 用 SAVEAS → _T → 路径 → _M → 样板说明。
"""

from __future__ import annotations

import math
import os
import re
from typing import List, Tuple

from .plan import Plan, Step

INSUNITS = {
    "mm": 4,
    "cm": 5,
    "m": 6,
    "in": 1,
    "ft": 2,
    "无单位": 0,
    "unitless": 0,
}


def _fmt(v: float) -> str:
    s = f"{float(v):.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0", "-") else s


def _p(p) -> str:
    if not p:
        return "0,0"
    return f"{_fmt(p[0])},{_fmt(p[1])}"


def _n(v: float) -> str:
    return _fmt(v)


def setup_lines(plan: Plan, units: str = "mm") -> List[str]:
    """开图前的系统变量与图层准备。"""
    lines: List[str] = [
        "_.FILEDIA", "0",
        "_.CMDECHO", "0",
        "_.OSMODE", "0",
        "_.ATTDIA", "0",
        "_.MEASUREMENT", "1",
        "_.LUNITS", "2",
        "_.INSUNITS", str(INSUNITS.get(units, 4)),
        "_.LTSCALE", "1",
        "_.DIMASSOC", "1",
    ]
    for layer in plan.layers:
        name = str(layer.get("name") or "OUTLINE")
        color = layer.get("color", 7)
        lines += ["_.-LAYER", "_M", name, "_C", str(color), name, ""]
    return lines


def step_lines(step: Step) -> List[str]:
    """单个步骤 → AutoCAD 命令行序列。"""
    op = step.op
    if op == "line":
        return ["_.LINE"] + [_p(p) for p in step.points] + [""]
    if op == "polyline":
        body = ["_.PLINE"] + [_p(p) for p in step.points]
        return body + (["_C"] if step.closed else [""])
    if op == "circle":
        return ["_.CIRCLE", _p(step.center), _n(step.radius)]
    if op == "arc":
        c = step.center or [0, 0]
        a0 = math.radians(step.start)
        start_pt = [c[0] + step.radius * math.cos(a0), c[1] + step.radius * math.sin(a0)]
        sweep = (step.end - step.start) % 360
        if sweep <= 0:
            sweep = 360
        return ["_.ARC", "_C", _p(c), _p(start_pt), "_A", _n(sweep)]
    if op == "rect":
        return ["_.RECTANG", _p(step.corner), _p(step.corner2)]
    if op == "text":
        txt = _clean_text(step.text)
        # 文字内容为空时 AutoCAD 会一直要输入，跳过
        if not txt:
            return []
        return ["_.TEXT", _p(step.at), _n(step.height), _n(step.rotation), txt]
    if op == "dim":
        cmd = "_.DIMLINEAR" if step.kind != "aligned" else "_.DIMALIGNED"
        return [cmd, _p(step.p1), _p(step.p2), _p(step.at)]
    return []


def plan_lines(plan: Plan, units: str = "mm") -> List[str]:
    """整份计划 → 命令序列（不含保存）。"""
    lines = setup_lines(plan, units)
    current = ""
    for s in plan.steps:
        # 图元画在"当前图层"上，所以每一步前要把当前层切过去
        if (s.layer or "OUTLINE") != current:
            current = s.layer or "OUTLINE"
            lines += ["_.CLAYER", current]
        arr = step_lines(s)
        if arr:
            lines += arr
    lines += ["_.ZOOM", "_E", "_.REGEN"]
    return lines


def save_lines(out_path: str, fmt: str = "dwg", note: str = "img2acd") -> List[str]:
    """保存命令。路径必须是 ASCII（中文路径由执行器先落到临时目录再搬运）。"""
    path = out_path.replace("\\", "/")
    if fmt.lower() == "dwt":
        # 样板保存会追问测量单位与说明，一个都不能少，否则 accoreconsole 会挂住
        return ["_.SAVEAS", "_T", path, "_M", _clean_text(note) or "img2acd"]
    # 用 /i 带样板开图时，图纸已有名字，QSAVE 不会追问文件名（会存回样板），
    # 所以一律走显式 SAVEAS：格式关键字 + 目标路径。
    return ["_.SAVEAS", "2018", path]


def build_scr(plan: Plan, out_path: str, fmt: str = "dwg", units: str = "mm") -> str:
    lines = plan_lines(plan, units) + save_lines(out_path, fmt)
    return "\n".join(lines) + "\n"


def write_scr(plan: Plan, path: str, out_path: str, fmt: str = "dwg", units: str = "mm") -> str:
    """写 .scr（GBK）。无法用 GBK 表示的字符替换成 ?，避免整个文件读不了。"""
    text = build_scr(plan, out_path, fmt, units)
    data = _encode_gbk(text)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def _encode_gbk(text: str) -> bytes:
    try:
        return text.encode("gbk")
    except UnicodeEncodeError:
        return text.encode("gbk", "replace")


def _clean_text(s: str) -> str:
    s = str(s or "").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


def preview(plan: Plan, units: str = "mm", limit: int = 400) -> List[Tuple[int, str, str]]:
    """给界面用的命令预览：[(步号, 图层, '命令…')]。"""
    out: List[Tuple[int, str, str]] = []
    for s in plan.steps:
        arr = step_lines(s)
        if not arr:
            continue
        cmd = " ".join(a if a else "⏎" for a in arr)
        out.append((s.id, s.layer, cmd))
        if len(out) >= limit:
            break
    return out
