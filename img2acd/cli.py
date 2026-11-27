"""命令行入口：把图片转成操作步骤，或把步骤直接喂进 AutoCAD 出图。

    python -m img2acd.cli doctor
    python -m img2acd.cli steps 图纸.png -o 图纸.json --md 图纸.md --width 420
    python -m img2acd.cli run 图纸.json -o 图纸.dwg
    python -m img2acd.cli all 图纸.png --fmt dwt --width 420
"""

from __future__ import annotations

import argparse
import glob
import os
import sys
import time
from typing import List, Optional

from . import execute as X
from .config import (OUT_DIR, AppConfig, discover_models, doctor, find_acad,
                     find_backend, load_config, save_config)
from .plan import Plan, summary_line, to_drawing, to_markdown
from .vlm import Server, analyze_image


def _say(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _base() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--model", help="模型目录名或 gguf 路径（默认用 config.json 里的）")
    p.add_argument("--port", type=int, default=0, help="模型服务端口（默认 8123）")
    p.add_argument("--stop-server", action="store_true", help="用完就关掉模型服务")
    p.add_argument("--quiet", action="store_true", help="少打印")
    return p


def _cfg(args) -> AppConfig:
    cfg = load_config()
    if args.port:
        cfg.port = args.port
    if getattr(args, "model", None):
        want = args.model
        models = discover_models()
        hit = next((m for m in models if m.key == want or os.path.abspath(m.model) == os.path.abspath(want)), None)
        if hit:
            cfg.model_key, cfg.model, cfg.mmproj, cfg.ctx = hit.key, hit.model, hit.mmproj, hit.ctx
        else:
            _say(f"没找到模型「{want}」，用默认 {os.path.basename(cfg.model)}")
    cfg.backend = find_backend()
    cfg.acad = find_acad()
    return cfg


# ------------------------------------------------------------------ 子命令实现


def cmd_doctor(args) -> int:
    print("\n".join(doctor()))
    models = discover_models()
    if models:
        print("\n可用视觉模型：")
        for m in models:
            print(f"  - {m.key}  →  {m.label}")
    return 0


def _kb_text(args) -> str:
    """按 --kb / --hint 检索制图知识；没有关键词就不注入。

    注意：--kb auto 必须原样传给 vlm，让模型自己判断该查哪些规范；
    这里若先按关键词检索，就会把 "auto" 当成普通词（能命中一堆含 AutoCAD 的条目），
    auto 分支永远走不到。
    """
    from . import knowledge as KB
    q = (getattr(args, "kb", "") or "").strip()
    if q.lower() == "auto":
        if not getattr(args, "quiet", False):
            _say("识别前由模型自查所需规范（--kb auto）")
        return "auto"
    if not q:
        q = (getattr(args, "hint", "") or "").strip()
    if not q:
        return ""
    txt = KB.topic_brief(q, k=2)
    if txt and not getattr(args, "quiet", False):
        _say(f"注入制图知识（查询：{q}）")
    return txt


def cmd_steps(args) -> int:
    cfg = _cfg(args)
    log = (lambda s: None) if args.quiet else _say
    out_json = args.out or os.path.splitext(args.image)[0] + ".steps.json"
    kb_text = _kb_text(args)
    server = Server(cfg, log=log)
    try:
        server.start()
        plan = analyze_image(cfg, args.image, hint=args.hint or "", log=log, kb=kb_text)
    finally:
        if args.stop_server:
            server.stop()

    os.makedirs(os.path.dirname(os.path.abspath(out_json)) or ".", exist_ok=True)
    plan.save(out_json)
    md_path = args.md or os.path.splitext(out_json)[0] + ".md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(to_markdown(plan, cfg.units))
    print(summary_line(plan))
    if plan.notes:
        print(f"需人工补 {len(plan.notes)} 处：")
        for n in plan.notes[:5]:
            print(f"  · {n}")
    print(f"步骤 JSON：{out_json}")
    print(f"步骤清单：{md_path}")
    return 0


def cmd_run(args) -> int:
    cfg = _cfg(args)
    log = (lambda s: None) if args.quiet else _say
    plan = Plan.load(args.plan)

    # 计划里记了网格坐标还是已换算的 CAD 坐标，看 meta
    if not plan.meta.get("converted"):
        to_drawing(plan, args.width or cfg.real_width or 0)
    elif args.width:
        _say(f"计划里坐标已换算过（幅宽 {plan.meta.get('real_width')}），--width 忽略")

    out = args.out or os.path.splitext(args.plan)[0] + "." + args.fmt
    res = X.execute(plan, out, fmt=args.fmt, units=args.units or cfg.units,
                    cfg=cfg, engine=args.engine or cfg.engine, verify=args.verify, log=log)
    if not res.ok:
        print("失败：", res.error, file=sys.stderr)
        return 1
    print(f"成功：{res.path}")
    return 0


def cmd_all(args) -> int:
    cfg = _cfg(args)
    log = (lambda s: None) if args.quiet else _say
    images: List[str] = []
    for item in args.images:
        if os.path.isdir(item):
            images += sorted(glob.glob(os.path.join(item, "*.png")) +
                             glob.glob(os.path.join(item, "*.jpg")) +
                             glob.glob(os.path.join(item, "*.jpeg")) +
                             glob.glob(os.path.join(item, "*.bmp")) +
                             glob.glob(os.path.join(item, "*.webp")))
        else:
            images.append(item)
    if not images:
        print("没找到图片", file=sys.stderr)
        return 1

    out_dir = args.out or OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    server = Server(cfg, log=log)
    failures: List[str] = []
    try:
        server.start()
        for i, img in enumerate(images, 1):
            base = os.path.splitext(os.path.basename(img))[0]
            print(f"\n=== [{i}/{len(images)}] {base} ===")
            try:
                plan = analyze_image(cfg, img, hint=args.hint or "", log=log, kb=_kb_text(args))
            except Exception as e:
                print(f"  识别失败：{e}", file=sys.stderr)
                failures.append(f"{base}: {e}")
                continue
            plan.save(os.path.join(out_dir, base + ".steps.json"))
            with open(os.path.join(out_dir, base + "-步骤.md"), "w", encoding="utf-8") as f:
                f.write(to_markdown(plan, cfg.units))
            if not plan.meta.get("converted"):
                to_drawing(plan, args.width or cfg.real_width or 0)
            res = X.execute(plan, os.path.join(out_dir, f"{base}.{args.fmt}"), fmt=args.fmt,
                            units=args.units or cfg.units, cfg=cfg,
                            engine=args.engine or cfg.engine, verify=args.verify, log=log)
            if not res.ok:
                failures.append(f"{base}: {res.error}")
    finally:
        if args.stop_server:
            server.stop()

    print("\n==== 汇总 ====")
    print(f"共 {len(images)} 张，成功 {len(images) - len(failures)} 张，输出目录 {out_dir}")
    for f in failures:
        print("  失败：", f)
    return 0 if not failures else 1


def cmd_serve(args) -> int:
    cfg = _cfg(args)
    cfg.backend = find_backend()
    s = Server(cfg, log=_say)
    s.start()
    print(f"模型服务已在 {cfg.server_url} 运行（Ctrl+C 退出）")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        s.stop()
    return 0


def cmd_models(args) -> int:
    cfg = load_config()
    print(f"当前默认：{cfg.model_key} → {cfg.model}")
    for m in discover_models():
        mark = "*" if m.key == cfg.model_key else " "
        print(f" {mark} {m.key:<34} {m.size_mb:>6} MB  {m.label}")
    return 0


def cmd_set_default(args) -> int:
    cfg = load_config()
    models = discover_models()
    hit = next((m for m in models if m.key == args.model), None)
    if not hit:
        print(f"没有这个模型：{args.model}", file=sys.stderr)
        return 1
    cfg.model_key, cfg.model, cfg.mmproj, cfg.ctx = hit.key, hit.model, hit.mmproj, hit.ctx
    save_config(cfg)
    print(f"默认模型改为 {hit.key}")
    return 0


# ------------------------------------------------------- 知识库 / 图框 / PDF 还原


def cmd_kb(args) -> int:
    from . import kbsearch
    res = kbsearch.search(args.query, k=args.k)
    if not res:
        print(f"没命中：{args.query}")
        return 1
    for r in res:
        print(f"[{r['score']:>6}] {r['title']}  {', '.join(r['hits']) or '正文匹配'}")
        print(f"        {r['snippet']}")
        print(f"        来源: {r['source']}")
    return 0


def cmd_frame(args) -> int:
    from . import dxf2dwg
    from . import knowledge as KB
    dxf = args.out or os.path.join(OUT_DIR, f"{args.sheet}-图框.dxf")
    n = KB.frame_to_dxf(dxf, args.sheet, args.title or "")
    print(f"图框 DXF：{dxf}（{n} 个图元，{args.sheet}）")
    if args.dwg:
        return dxf2dwg.convert(dxf, os.path.splitext(dxf)[0] + ".dwg")
    return 0


def cmd_pdf(args) -> int:
    from . import dxf2dwg, pdfcad
    # 默认写到 out\还原\，不要写回 PDF 所在目录（那里常是下载文件夹，最难找）
    default_dir = os.path.join(OUT_DIR, "还原")
    dst = args.out or os.path.join(default_dir,
                                  os.path.splitext(os.path.basename(args.pdf))[0] + ".dxf")
    info = pdfcad.convert(args.pdf, dst, args.scale or None, args.rotate)
    print(f"DXF（过程文件，可编辑）：{info['out']}")
    print(f"  实体 {info['entities']}  图幅 {info['size'][0]:.1f}×{info['size'][1]:.1f}mm  "
          f"1pt={info['scale']:.4f}mm")
    if args.probe:
        lens = pdfcad.measure_dim_lines(dst)[:6]
        print("最长标注线：" + "  ".join(f"{v:.1f}" for v in lens))
        print("若上面某个长度对应的标注值是 X，则正确 --scale = 当前值 × X ÷ 该长度")
    if args.dwg:
        dwg = os.path.splitext(dst)[0] + ".dwg"
        rc = dxf2dwg.convert(dst, dwg)
        if rc:
            return rc
        print(f"DWG（要用的文件，AutoCAD 打开它）：{dwg}")
    else:
        print("提示：加 --dwg 才会转成 DWG；DXF 只是过程文件。")
    return 0


# ---------------------------------------------------------------------- 解析


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="img2acd",
        description="图片 → AutoCAD 操作步骤 → 自动出图（DWG/DWT）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("doctor", help="自检：模型 / 推理后端 / AutoCAD 是否就位")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("models", help="列出本机可用的视觉模型")
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("set-default", help="切换默认视觉模型")
    p.add_argument("model", help="模型目录名，见 models 输出")
    p.set_defaults(func=cmd_set_default)

    p = sub.add_parser("steps", parents=[_base()], help="图片 → 操作步骤（JSON + Markdown）")
    p.add_argument("image")
    p.add_argument("-o", "--out", help="步骤 JSON 路径")
    p.add_argument("--md", help="步骤清单 Markdown 路径")
    p.add_argument("--width", type=float, default=0, help="图纸真实宽度（毫米），换算坐标用")
    p.add_argument("--hint", default="", help="给模型的补充说明，如“这是支座三视图”")
    p.add_argument("--kb", default="", help="检索制图知识的关键词；给 auto 让模型自己判断（不填则用 --hint）")
    p.set_defaults(func=cmd_steps)

    p = sub.add_parser("run", parents=[_base()], help="步骤 JSON → 进 AutoCAD 出图")
    p.add_argument("plan")
    p.add_argument("-o", "--out", help="输出路径（.dwg/.dwt）")
    p.add_argument("-f", "--fmt", default="dwg", choices=["dwg", "dwt"])
    p.add_argument("--width", type=float, default=0, help="若步骤 JSON 还没换算坐标，用这个幅宽")
    p.add_argument("--units", default="", choices=["", "mm", "cm", "m", "in", "ft"])
    p.add_argument("--engine", default="", choices=["", "core", "gui", "com"],
                   help="core=后台内核（默认）；gui=打开 AutoCAD 窗口执行；com=COM 驱动")
    p.add_argument("--verify", action="store_true", help="出图后用 AUDIT + AutoLISP 复核")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("all", parents=[_base()], help="一把过：图片/目录 → 步骤 → 出图")
    p.add_argument("images", nargs="+", help="图片文件或目录")
    p.add_argument("-o", "--out", help="输出目录（默认 out/）")
    p.add_argument("-f", "--fmt", default="dwg", choices=["dwg", "dwt"])
    p.add_argument("--width", type=float, default=0)
    p.add_argument("--units", default="", choices=["", "mm", "cm", "m", "in", "ft"])
    p.add_argument("--engine", default="", choices=["", "core", "gui", "com"])
    p.add_argument("--hint", default="")
    p.add_argument("--kb", default="", help="检索制图知识的关键词；给 auto 让模型自己判断（不填则用 --hint）")
    p.add_argument("--verify", action="store_true")
    p.set_defaults(func=cmd_all)

    p = sub.add_parser("serve", parents=[_base()], help="只启动模型服务（供界面/其它程序复用）")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("kb", help="检索制图知识库（专题库，BM25）")
    p.add_argument("query", help='关键词，如 "标注 公差"')
    p.add_argument("-k", type=int, default=3, help="返回条数")
    p.set_defaults(func=cmd_kb)

    p = sub.add_parser("frame", help="生成标准图框 + 标题栏（A4/A3/A2/A1/A0）")
    p.add_argument("-o", "--out", help="输出 DXF 路径（默认 out/<图幅>-图框.dxf）")
    p.add_argument("--sheet", default="A4", choices=["A0", "A1", "A2", "A3", "A4"])
    p.add_argument("--title", default="", help="图名（写进标题栏）")
    p.add_argument("--dwg", action="store_true", help="同时转成 DWG")
    p.set_defaults(func=cmd_frame)

    p = sub.add_parser("pdf", help="CAD 导出的 PDF → DXF（矢量精确还原）")
    p.add_argument("pdf")
    p.add_argument("-o", "--out", help="输出 DXF 路径")
    p.add_argument("--scale", type=float, default=0, help="1pt 折合 mm（默认 1.4111，即 1:4）")
    p.add_argument("--rotate", type=float, default=0, help="坐标系旋转角度（图纸横躺时用 ±90）")
    p.add_argument("--probe", action="store_true", help="打印最长标注线，辅助反推比例")
    p.add_argument("--dwg", action="store_true", help="同时转成 DWG")
    p.set_defaults(func=cmd_pdf)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"出错：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
