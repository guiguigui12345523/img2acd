"""步骤模型：解析模型输出、清洗校验、坐标换算、人类可读的步骤清单。"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

OPS = ("line", "polyline", "circle", "arc", "rect", "text", "dim")
STANDARD_LAYERS = {
    "OUTLINE": 7,
    "CENTER": 1,
    "DIM": 2,
    "TEXT": 3,
    "HATCH": 8,
    "HIDDEN": 4,
}
GRID = 1000.0


class PlanError(Exception):
    """模型输出无法变成可用计划。"""


# ---------------------------------------------------------------------- 步骤


@dataclass
class Step:
    op: str
    layer: str = "OUTLINE"
    desc: str = ""
    points: List[List[float]] = field(default_factory=list)
    center: Optional[List[float]] = None
    radius: float = 0.0
    start: float = 0.0
    end: float = 90.0
    closed: bool = False
    corner: Optional[List[float]] = None
    corner2: Optional[List[float]] = None
    text: str = ""
    at: Optional[List[float]] = None
    height: float = 5.0
    rotation: float = 0.0
    p1: Optional[List[float]] = None
    p2: Optional[List[float]] = None
    kind: str = "linear"
    dimtext: str = ""
    id: int = 0

    # -- 序列化
    def to_dict(self) -> Dict[str, Any]:
        d = {k: v for k, v in asdict(self).items() if not _is_empty(v)}
        d["op"] = self.op
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Step":
        s = Step(op=str(d.get("op", "")).strip().lower())
        s.layer = str(d.get("layer") or "OUTLINE").strip() or "OUTLINE"
        s.desc = str(d.get("desc") or d.get("description") or "").strip()
        s.points = _points(d.get("points"))
        s.center = _pt(d.get("center"))
        s.radius = _num(d.get("radius"))
        s.start = _num(d.get("start", d.get("start_angle", 0)))
        s.end = _num(d.get("end", d.get("end_angle", 90)))
        s.closed = bool(d.get("closed", False))
        s.corner = _pt(d.get("corner") or d.get("p1") if s.op == "rect" else d.get("corner"))
        s.corner2 = _pt(d.get("corner2") or d.get("p2") if s.op == "rect" else d.get("corner2"))
        s.text = str(d.get("text") or "")
        s.at = _pt(d.get("at") or d.get("position") or d.get("insert"))
        s.height = _num(d.get("height"), 5.0) or 5.0
        s.rotation = _num(d.get("rotation"), 0.0)
        s.kind = str(d.get("kind") or "linear").lower()
        s.dimtext = str(d.get("text") or d.get("dimtext") or "")
        s.p1 = _pt(d.get("p1")) or (_pt(d.get("points")) if s.op == "dim" else None)
        s.p2 = _pt(d.get("p2"))
        s.id = int(_num(d.get("id"), 0))
        # rect 兼容：给的是 points 两点
        if s.op == "rect" and not (s.corner and s.corner2) and len(s.points) >= 2:
            s.corner, s.corner2 = s.points[0], s.points[1]
        # dim 兼容：points 里三个点 = p1 p2 at
        if s.op == "dim":
            if not (s.p1 and s.p2) or s.p1 == s.p2:
                if len(s.points) >= 2:
                    s.p1, s.p2 = s.points[0], s.points[1]
                if len(s.points) >= 3:
                    s.at = s.points[2]
            s.layer = "DIM" if s.layer.upper() in ("OUTLINE", "", "0") else s.layer
            if s.dimtext and not s.text:
                s.text = s.dimtext
            s.kind = "aligned" if s.kind in ("aligned", "对齐") else "linear"
        return s

    # -- 显示
    def label(self) -> str:
        if self.op == "line":
            n = len(self.points)
            return f"LINE {n} 点" if n > 2 else "LINE"
        if self.op == "polyline":
            return f"PLINE {len(self.points)} 点" + (" 闭合" if self.closed else "")
        if self.op == "circle":
            return f"CIRCLE R{self.radius:g}"
        if self.op == "arc":
            return f"ARC R{self.radius:g} {self.start:g}°→{self.end:g}°"
        if self.op == "rect":
            return "RECTANG"
        if self.op == "text":
            return f"TEXT “{self.text[:12]}”"
        if self.op == "dim":
            return "DIMLINEAR" if self.kind == "linear" else "DIMALIGNED"
        return self.op.upper()

    def brief(self) -> str:
        def fmt(p):
            return f"{p[0]:.1f},{p[1]:.1f}"

        if self.op == "line" and self.points:
            if len(self.points) == 2:
                return f"{fmt(self.points[0])} → {fmt(self.points[1])}"
            return f"{fmt(self.points[0])} → … → {fmt(self.points[-1])}"
        if self.op == "polyline" and self.points:
            return f"起点 {fmt(self.points[0])}，{len(self.points)} 点"
        if self.op in ("circle", "arc") and self.center:
            return f"圆心 {fmt(self.center)}"
        if self.op == "rect" and self.corner and self.corner2:
            return f"{fmt(self.corner)} ↔ {fmt(self.corner2)}"
        if self.op == "text" and self.at:
            return f"位置 {fmt(self.at)}，字高 {self.height:g}"
        if self.op == "dim" and self.p1 and self.p2:
            return f"{fmt(self.p1)} ↔ {fmt(self.p2)}"
        return ""


# ---------------------------------------------------------------------- 计划


@dataclass
class Plan:
    title: str = "未命名"
    category: str = ""
    summary: str = ""
    layers: List[Dict[str, Any]] = field(default_factory=list)
    steps: List[Step] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    # -- 序列化
    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "title": self.title,
            "category": self.category,
            "summary": self.summary,
            "layers": self.layers,
            "steps": [s.to_dict() for s in self.steps],
            "notes": self.notes,
            "meta": self.meta,
        }

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Plan":
        p = Plan()
        p.title = str(d.get("title") or d.get("name") or "未命名").strip() or "未命名"
        p.category = str(d.get("category") or "").strip()
        p.summary = str(d.get("summary") or "").strip()
        p.layers = [l for l in (d.get("layers") or []) if isinstance(l, dict)]
        p.notes = [str(n).strip() for n in (d.get("notes") or []) if str(n).strip()]
        p.meta = d.get("meta") or {}
        raw_steps = d.get("steps") or d.get("ops") or []
        p.steps = [Step.from_dict(s) for s in raw_steps if isinstance(s, dict)]
        p.warnings = list(d.get("warnings") or [])
        return p

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
        return path

    @staticmethod
    def load(path: str) -> "Plan":
        with open(path, "r", encoding="utf-8") as f:
            return Plan.from_dict(json.load(f))

    def layer_names(self) -> List[str]:
        names = [str(l.get("name")) for l in self.layers if l.get("name")]
        for s in self.steps:
            if s.layer and s.layer not in names:
                names.append(s.layer)
        return names or ["OUTLINE"]

    def ensure_layers(self) -> None:
        """补齐步骤用到但 layers 里没声明的图层。"""
        declared = {str(l.get("name")): l for l in self.layers if l.get("name")}
        for s in self.steps:
            key = s.layer or "OUTLINE"
            if key not in declared:
                declared[key] = {"name": key, "color": STANDARD_LAYERS.get(key.upper(), 7)}
        self.layers = list(declared.values())


# ------------------------------------------------------------------ 解析与校验


def _is_empty(v: Any) -> bool:
    return v is None or v == [] or v == "" or (isinstance(v, (int, float)) and v == 0 and not isinstance(v, bool))


def _num(v: Any, default: float = 0.0) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v.replace("，", ","))
        if m:
            try:
                return float(m.group())
            except ValueError:
                return default
    return default


def _pt(v: Any) -> Optional[List[float]]:
    """接受 [x,y] / {x,y} / "x,y" / ["x","y"]。"""
    if v is None:
        return None
    if isinstance(v, dict):
        if "x" in v and "y" in v:
            return [_num(v["x"]), _num(v["y"])]
        return None
    if isinstance(v, str):
        parts = re.split(r"[,\s]+", v.strip())
        if len(parts) >= 2:
            return [_num(parts[0]), _num(parts[1])]
        return None
    if isinstance(v, (list, tuple)):
        if len(v) >= 2 and not isinstance(v[0], (list, tuple, dict)):
            return [_num(v[0]), _num(v[1])]
        if len(v) == 1:
            return _pt(v[0])
    return None


def _points(v: Any) -> List[List[float]]:
    """接受 [[x,y],…] / [[x,y],…] 平铺 / [{x,y},…]。"""
    if not v:
        return []
    if isinstance(v, dict):
        p = _pt(v)
        return [p] if p else []
    if isinstance(v, (list, tuple)):
        if v and not isinstance(v[0], (list, tuple, dict)):
            # 平铺 [x1,y1,x2,y2,…]
            flat = [_num(x) for x in v]
            if len(flat) % 2 == 0:
                return [[flat[i], flat[i + 1]] for i in range(0, len(flat), 2)]
            return []
        out = []
        for item in v:
            p = _pt(item)
            if p:
                out.append(p)
        return out
    return []


def extract_json(text: str) -> Dict[str, Any]:
    """从模型回答里抠出第一个完整 JSON 对象（容忍代码块、前后废话、尾逗号）。"""
    if not text or not text.strip():
        raise PlanError("模型没有返回内容")
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)

    start = s.find("{")
    if start < 0:
        raise PlanError("回答里没有 JSON 对象")
    depth = 0
    in_str = False
    esc = False
    end = -1
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        raise PlanError("JSON 括号不配对（可能被截断，试着降低步骤数量）")
    body = s[start:end]
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        fixed = re.sub(r",\s*([}\]])", r"\1", body)          # 尾逗号
        fixed = re.sub(r"//[^\n]*", "", fixed)                # 行注释
        fixed = fixed.replace("“", '"').replace("”", '"')     # 中文引号
        try:
            return json.loads(fixed)
        except json.JSONDecodeError as e:
            raise PlanError(f"JSON 语法错误：{e.msg}（第 {e.lineno} 行第 {e.colno} 列）") from None


def salvage_steps(text: str) -> Optional[Dict[str, Any]]:
    """把被截断的 JSON 抢救回来：保留已经写完整的 step 对象，其余丢掉。

    模型输出过长被 cut 时，JSON 一定缺右括号；但前面每一条步骤都是完整的，
    把它们拼回去仍然得到一份可用计划（总比整份作废强）。
    """
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    start = s.find("{")
    if start < 0:
        return None
    s = s[start:]
    m = re.search(r'"steps"\s*:\s*\[', s)
    if not m:
        return None
    prefix = s[: m.end()]
    i = m.end()
    items: List[str] = []
    while i < len(s):
        while i < len(s) and s[i] in " \t\r\n,":
            i += 1
        if i >= len(s) or s[i] != "{":
            break
        depth = 0
        in_str = False
        esc = False
        j = i
        closed = False
        while j < len(s):
            ch = s[j]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        items.append(s[i : j + 1])
                        i = j + 1
                        closed = True
                        break
            j += 1
        if not closed:
            break
    if not items:
        return None
    body = prefix + ",".join(items) + "]}"
    try:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", body))
    except json.JSONDecodeError:
        return None


def parse_plan(text: str) -> Plan:
    plan = Plan.from_dict(extract_json(text))
    normalize(plan)
    return plan


def normalize(plan: Plan) -> Plan:
    """清洗：丢掉不认识/无法用的步骤，去重，序号重排，坐标夹到 0..1000。"""
    good: List[Step] = []
    dropped: List[str] = []
    seen: Dict[str, int] = {}
    for i, s in enumerate(plan.steps, 1):
        reason = ""
        s.op = (s.op or "").lower()
        if s.op not in OPS:
            reason = f"不支持的 op「{s.op}」"
        elif s.op in ("line", "polyline"):
            s.points = _dedupe(s.points)
            if len(s.points) < 2:
                reason = "点数不足 2"
        elif s.op == "circle":
            if not s.center or s.radius <= 0:
                reason = "缺圆心或半径"
        elif s.op == "arc":
            if not s.center or s.radius <= 0:
                reason = "缺圆心或半径"
            if abs(s.end - s.start) < 0.5:
                s.end = s.start + 90
        elif s.op == "rect":
            if not (s.corner and s.corner2):
                reason = "缺两个角点"
            elif abs(s.corner[0] - s.corner2[0]) < 1 or abs(s.corner[1] - s.corner2[1]) < 1:
                reason = "矩形退化"
        elif s.op == "text":
            if not s.text.strip() or not s.at:
                reason = "缺文字或插入点"
            s.height = max(0.5, min(s.height, 200))
        elif s.op == "dim":
            if not (s.p1 and s.p2) or s.p1 == s.p2:
                reason = "缺两个标注点"
            if not s.at:
                s.at = _mid(s.p1, s.p2)
        if reason:
            dropped.append(f"第 {i} 步（{s.op}）：{reason}")
            continue
        # 去重：同图层同几何只画一次（模型/抢救常给出重复图元）
        key = _geometry_key(s)
        if key in seen:
            dropped.append(f"第 {i} 步（{s.op}）：与第 {seen[key]} 步重复")
            continue
        seen[key] = i
        # 夹坐标
        s.points = [_clamp(p) for p in s.points]
        for f in ("center", "corner", "corner2", "at", "p1", "p2"):
            v = getattr(s, f)
            if v:
                setattr(s, f, _clamp(v))
        s.radius = abs(s.radius)
        good.append(s)

    for i, s in enumerate(good, 1):
        s.id = i
    plan.steps = good
    plan.ensure_layers()
    if dropped:
        plan.warnings.extend(dropped)
    if not good:
        raise PlanError("没有任何可用步骤：" + "；".join(dropped[:5]))
    return plan


def _geometry_key(s: Step) -> str:
    """同类型 + 同图层 + 同坐标视为重复（坐标取 1 位小数，容忍浮点抖动）。"""
    def r(p):
        return f"{round(p[0], 1)},{round(p[1], 1)}"

    parts = [s.op, s.layer.upper()]
    if s.points:
        parts.append("|".join(r(p) for p in s.points) + ("C" if s.closed else ""))
    for f in ("center", "corner", "corner2", "at", "p1", "p2"):
        v = getattr(s, f)
        if v:
            parts.append(r(v))
    if s.radius:
        parts.append(f"r{round(s.radius, 1)}")
    if s.op in ("arc",):
        parts.append(f"{round(s.start, 1)}-{round(s.end, 1)}")
    if s.op == "text":
        parts.append(s.text.strip())
    return "#".join(parts)


def _clamp(p: List[float]) -> List[float]:
    return [max(0.0, min(float(p[0]), GRID)), max(0.0, min(float(p[1]), GRID))]


def _mid(a, b):
    if not a or not b:
        return None
    return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]


def _dedupe(pts: List[List[float]]) -> List[List[float]]:
    out: List[List[float]] = []
    for p in pts:
        if not out or math.dist(out[-1], p) > 1e-6:
            out.append(p)
    # 闭合折线去掉重复终点
    if len(out) >= 3 and math.dist(out[0], out[-1]) < 1e-6:
        out.pop()
    return out


# ------------------------------------------------------------------ 坐标换算


def to_drawing(plan: Plan, real_width: float = 0.0) -> None:
    """把 0..1000 网格坐标原地换算成 CAD 坐标（原点左下、y 向上）。

    real_width>0 时，画幅宽度 = real_width（图纸单位），否则按 1000 单位宽。
    """
    w = float(real_width) if real_width and real_width > 0 else GRID
    k = w / GRID

    def f(p):
        return [round(p[0] * k, 4), round((GRID - p[1]) * k, 4)]

    for s in plan.steps:
        s.points = [f(p) for p in s.points]
        if s.center:
            s.center = f(s.center)
        if s.corner:
            s.corner = f(s.corner)
        if s.corner2:
            s.corner2 = f(s.corner2)
        if s.at:
            s.at = f(s.at)
        if s.p1:
            s.p1 = f(s.p1)
        if s.p2:
            s.p2 = f(s.p2)
        s.radius = round(s.radius * k, 4)
        s.height = round(max(s.height * k, 0.5), 4)
    plan.meta["real_width"] = w
    plan.meta["grid"] = GRID
    plan.meta["converted"] = True


# ------------------------------------------------------------------ 人读清单


def to_markdown(plan: Plan, units: str = "mm") -> str:
    """生成"照着做就能画出来"的操作步骤清单。"""
    lines: List[str] = []
    lines.append(f"# {plan.title}")
    if plan.category:
        lines.append(f"类型：{plan.category}")
    if plan.summary:
        lines.append(f"说明：{plan.summary}")
    lines.append("")
    lines.append(f"共 {len(plan.steps)} 步，{len(plan.layer_names())} 个图层，单位 {units}。")
    lines.append("")
    lines.append("## 图层")
    lines.append("")
    lines.append("| 图层 | 颜色 | 用途 |")
    lines.append("| --- | --- | --- |")
    use = {
        "OUTLINE": "可见轮廓",
        "CENTER": "中心线/轴线",
        "DIM": "尺寸标注",
        "TEXT": "文字说明",
        "HATCH": "剖面线",
        "HIDDEN": "虚线",
    }
    for l in plan.layers:
        name = str(l.get("name", ""))
        lines.append(f"| {name} | {l.get('color', 7)} | {use.get(name.upper(), '')} |")
    lines.append("")
    lines.append("## 操作步骤")
    lines.append("")
    lines.append("| # | 命令 | 图层 | 关键参数 | 说明 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for s in plan.steps:
        lines.append(f"| {s.id} | {s.label()} | {s.layer} | {s.brief()} | {s.desc} |")
    if plan.notes:
        lines.append("")
        lines.append("## 需要人工补的步骤")
        lines.append("")
        for n in plan.notes:
            lines.append(f"- {n}")
    if plan.warnings:
        lines.append("")
        lines.append("## 自动修正记录")
        lines.append("")
        for w in plan.warnings:
            lines.append(f"- {w}")
    return "\n".join(lines) + "\n"


def summary_line(plan: Plan) -> str:
    kinds: Dict[str, int] = {}
    for s in plan.steps:
        kinds[s.op] = kinds.get(s.op, 0) + 1
    parts = "，".join(f"{k.upper()}×{v}" for k, v in sorted(kinds.items()))
    return f"{plan.title}：{len(plan.steps)} 步（{parts}）"
