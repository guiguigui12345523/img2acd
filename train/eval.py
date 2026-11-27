"""评测：把模型输出的步骤计划和"标准答案"逐图元比对，给出可复现的分数。

用来回答两个问题：
1. 现在的 8B 模型到底准到什么程度（按实体匹配率，不是"看着还行"）；
2. 给几个"图片 → 步骤"示例（few-shot）有没有用 —— 这直接预示微调值不值得做。
"""

from __future__ import annotations

import json
import math
import os
import sys
from typing import Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img2acd import prompt as P
from img2acd.config import AppConfig, find_acad, find_backend, load_config
from img2acd.plan import Plan, Step, parse_plan, salvage_steps
from img2acd.vlm import Server, chat, prepare_image

TOL = 28.0          # 网格单位（= 2.8% 图幅）算"位置对上"
R_TOL = 0.35        # 半径相对误差


def _key_pos(s: Step) -> List[Tuple[float, float]]:
    """取这个实体的"定位点"。"""
    if s.op == "circle":
        return [(s.center[0], s.center[1])]
    if s.op == "arc":
        return [(s.center[0], s.center[1]), (s.radius, s.radius)]
    if s.op == "rect":
        a, b = s.corner, s.corner2
        return [(min(a[0], b[0]), min(a[1], b[1])), (max(a[0], b[0]), max(a[1], b[1]))]
    if s.points:
        return [tuple(s.points[0]), tuple(s.points[-1])]
    return []


def _kind(s: Step) -> str:
    if s.op == "circle":
        return "circle"
    if s.op == "arc":
        return "arc"
    if s.op in ("line", "polyline", "rect"):
        return "linear"
    return s.op


def match(pred: Plan, gt: Plan) -> Tuple[int, int, int]:
    """返回 (命中, 预测数, 标准答案数)。线性图元按端点距离配对。"""
    p_by = {}
    for s in pred.steps:
        p_by.setdefault(_kind(s), []).append(s)
    g_by = {}
    for s in gt.steps:
        g_by.setdefault(_kind(s), []).append(s)

    hit = 0
    total_pred = 0
    total_gt = 0
    for kind in ("linear", "circle", "arc"):
        ps = list(p_by.get(kind, []))
        gs = list(g_by.get(kind, []))
        total_pred += len(ps)
        total_gt += len(gs)
        used = set()
        for s in ps:
            kp = _key_pos(s)
            if not kp:
                continue
            best, bi = TOL, -1
            for i, g in enumerate(gs):
                if i in used:
                    continue
                kg = _key_pos(g)
                if not kg:
                    continue
                if kind == "circle":
                    d = math.dist(kp[0], kg[0])
                    if s.radius > 0:
                        d += abs(s.radius - g.radius) / max(g.radius, 1e-6) * 30
                else:
                    if len(kp) == 1 or len(kg) == 1:
                        d = math.dist(kp[0], kg[0])
                    else:
                        d = min(math.dist(kp[0], kg[0]) + math.dist(kp[1], kg[1]),
                                math.dist(kp[0], kg[1]) + math.dist(kp[1], kg[0])) / 2
                if d < best:
                    best, bi = d, i
            if bi >= 0:
                used.add(bi)
                hit += 1
    return hit, total_pred, total_gt


def bbox_norm(plan: Plan) -> Plan:
    """把计划里所有图元按"内容包围盒"缩放到 50~950。

    模型是按内容包围盒归一化坐标的，标签是按整图算的 —— 不先统一就永远对不上。
    """
    xs: List[float] = []
    ys: List[float] = []
    for s in plan.steps:
        for p in s.points:
            xs.append(p[0]); ys.append(p[1])
        for attr in ("center", "corner", "corner2", "at", "p1", "p2"):
            v = getattr(s, attr)
            if v:
                xs.append(v[0]); ys.append(v[1])
        if s.center and s.radius:
            xs += [s.center[0] - s.radius, s.center[0] + s.radius]
            ys += [s.center[1] - s.radius, s.center[1] + s.radius]
    if not xs:
        return plan
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    sx = 900.0 / max(x1 - x0, 1e-6)
    sy = 900.0 / max(y1 - y0, 1e-6)
    k = (sx + sy) / 2

    def f(p):
        return [50 + (p[0] - x0) * sx, 50 + (p[1] - y0) * sy]

    for s in plan.steps:
        s.points = [f(p) for p in s.points]
        for attr in ("center", "corner", "corner2", "at", "p1", "p2"):
            v = getattr(s, attr)
            if v:
                setattr(s, attr, f(v))
        if s.radius:
            s.radius *= k
    return plan


def to_image_space(plan: Plan, m: Dict) -> Plan:
    """把标准答案的 0~1000 网格坐标换算到"相对整张图"的坐标。"""
    from gen import grid_to_image  # type: ignore

    out = Plan(title=plan.title, steps=[])
    for s in plan.steps:
        t = Step(op=s.op, layer=s.layer, desc=s.desc, closed=s.closed, kind=s.kind,
                 text=s.text, rotation=s.rotation, height=s.height)
        t.points = [grid_to_image(p[0], p[1], m) for p in s.points]
        for attr in ("center", "corner", "corner2", "at", "p1", "p2"):
            v = getattr(s, attr)
            if v:
                setattr(t, attr, grid_to_image(v[0], v[1], m))
        t.radius = s.radius * m["k"] / m["w"] * 1000.0
        t.height = s.height * m["k"] / m["w"] * 1000.0
        out.steps.append(t)
    return out


def one(cfg: AppConfig, png: str, gt_name: str, shots: int = 0) -> Dict:
    gt_raw = json.load(open(gt_name, encoding="utf-8"))
    gt = Plan.from_dict(gt_raw)
    m = gt_raw.get("meta", {}).get("render")
    uri, (w, h) = prepare_image(png, cfg.image_max_side, grid=True)

    content = []
    if shots:
        for i in range(shots):
            ex_png = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples", f"ex{i + 1}-plate.png")
            ex_json = os.path.splitext(ex_png)[0] + ".json"
            if not (os.path.exists(ex_png) and os.path.exists(ex_json)):
                continue
            ex_uri, _ = prepare_image(ex_png, cfg.image_max_side, grid=True)
            ex_plan = json.load(open(ex_json, encoding="utf-8"))
            ex_plan.pop("meta", None)
            content.append({"type": "text", "text": "示例：这张图的正确步骤是"})
            content.append({"type": "image_url", "image_url": {"url": ex_uri}})
            content.append({"type": "text",
                            "text": "{\"plan\":" + json.dumps(ex_plan, ensure_ascii=False) + "}"})
    content.append({"type": "text", "text": "现在这张：\n" + P.build_user_prompt(w, h)})
    content.append({"type": "image_url", "image_url": {"url": uri}})

    raw, fin = chat(cfg.server_url,
                    [{"role": "system", "content": P.SYSTEM},
                     {"role": "user", "content": content}],
                    max_tokens=3000)
    try:
        pred = parse_plan(raw)
    except Exception:
        rescued = salvage_steps(raw)
        if not rescued:
            return {"png": os.path.basename(png), "ok": False, "hit": 0,
                    "pred": 0, "gt": len(gt.steps), "finish": fin}
        pred = Plan.from_dict(rescued)
        from img2acd.plan import normalize
        normalize(pred)

    gt_img = bbox_norm(to_image_space(gt, m))
    pred = bbox_norm(pred)
    hit, np_, ng = match(pred, gt_img)
    return {"png": os.path.basename(png), "ok": True, "hit": hit,
            "pred": np_, "gt": ng, "finish": fin,
            "gt_total": len(gt.steps)}


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    data = os.path.join(here, "data")
    shots = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 6

    cfg = load_config()
    cfg.backend = find_backend()
    cfg.acad = find_acad()
    Server(cfg, log=lambda s: None).start()

    names = sorted(f[:-4] for f in os.listdir(data) if f.endswith(".png"))[:limit]
    rows = []
    H = Pn = G = 0
    for n in names:
        r = one(cfg, os.path.join(data, n + ".png"), os.path.join(data, n + ".json"), shots)
        rows.append(r)
        H += r["hit"]; Pn += r["pred"]; G += r["gt"]
        print(f"  {n:14s} hit={r['hit']:3d} pred={r['pred']:3d} gt={r['gt']:3d}"
              f"  finish={r['finish']}")
    print(f"\nshots={shots}  样本={len(rows)}")
    print(f"  实体命中 {H}  |  预测 {Pn}  |  标准 {G}")
    count_acc = sum(1.0 - min(abs(r["pred"] - r["gt"]) / max(r["gt"], 1), 1.0) for r in rows) / max(len(rows), 1)
    print(f"  精确率 {H / max(Pn,1):.2%}  召回率 {H / max(G,1):.2%}  数量吻合度 {count_acc:.1%}")
    json.dump({"shots": shots, "rows": rows,
               "precision": H / max(Pn, 1), "recall": H / max(G, 1)},
              open(os.path.join(here, f"eval-shots{shots}.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
