"""本地视觉模型：拉起 llama-server（带 mmproj 的 GGUF）、发图、拿回步骤 JSON。"""

from __future__ import annotations

import base64
import io
import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from typing import Callable, List, Optional, Tuple

from . import prompt as P
from .config import AppConfig, Backend
from .plan import Plan, PlanError, extract_json, normalize, parse_plan, salvage_steps

LogFn = Optional[Callable[[str], None]]


# ---------------------------------------------------------------- 图片预处理


def load_image_rgb(path: str):
    from PIL import Image

    im = Image.open(path)
    if im.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        conv = im.convert("RGBA")
        bg.paste(conv, mask=conv.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    return im


def annotate_grid(im, divisions: int = 10):
    """在图上叠加坐标网格（0..1000，左上原点），帮模型估坐标。"""
    from PIL import ImageDraw

    im = im.copy()
    draw = ImageDraw.Draw(im)
    w, h = im.size
    step_color = (235, 120, 120)
    for i in range(divisions + 1):
        x = int(w * i / divisions)
        y = int(h * i / divisions)
        draw.line([(x, 0), (x, h)], fill=step_color, width=1)
        draw.line([(0, y), (w, y)], fill=step_color, width=1)
        val = int(1000 * i / divisions)
        draw.text((x + 2, 2), str(val), fill=(200, 0, 0))
        draw.text((2, min(max(y - 10, 0), h - 12)), str(val), fill=(200, 0, 0))
    return im


def prepare_image(path: str, max_side: int = 1400, grid: bool = True) -> Tuple[str, Tuple[int, int]]:
    """返回 (data URI, 原始像素尺寸)。"""
    from PIL import Image

    im = load_image_rgb(path)
    size = im.size
    if max(im.size) > max_side:
        k = max_side / max(im.size)
        im = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
    if grid:
        im = annotate_grid(im)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return "data:image/jpeg;base64," + b64, size


# ------------------------------------------------------------------ 服务管理


def port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex((host, port)) == 0


def health(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url + "/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


class Server:
    """llama-server 进程管理：按需拉起、健康检查、退出时收尸。"""

    def __init__(self, cfg: AppConfig, log: LogFn = None):
        self.cfg = cfg
        self.log = log or (lambda s: None)
        self.proc: Optional[subprocess.Popen] = None
        self.log_path = os.path.join(os.path.expandvars("%TEMP%"), "img2acd-server.log")
        self._own = False

    @property
    def url(self) -> str:
        return self.cfg.server_url

    def running(self) -> bool:
        return health(self.url)

    def start(self, wait: float = 240.0) -> bool:
        if self.running():
            self.log(f"复用已运行的模型服务 {self.url}")
            return True
        be: Optional[Backend] = self.cfg.backend
        if not be or not be.ok:
            raise RuntimeError("没找到 llama-server.exe（LM Studio 或自带 llama.cpp 均可）")
        if not (self.cfg.model and self.cfg.mmproj):
            raise RuntimeError("没有可用的视觉模型（需要 *.gguf + mmproj*.gguf）")

        env = os.environ.copy()
        env["PATH"] = ";".join(be.extra_paths + [env.get("PATH", "")])
        args = [
            be.server,
            "-m", self.cfg.model,
            "--mmproj", self.cfg.mmproj,
            "-ngl", "99",
            "-c", str(self.cfg.ctx),
            "--image-min-tokens", "512",
            "--host", self.cfg.host,
            "--port", str(self.cfg.port),
            "--jinja",
            "-fa", "on",
            # 8G 显存下把 KV cache 量化，否则长输出会掉到 2 t/s
            "--cache-type-k", "q8_0",
            "--cache-type-v", "q8_0",
            "--no-warmup",
        ]
        self.log(f"启动模型服务：{os.path.basename(self.cfg.model)}")
        self._fh = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            args, stdout=self._fh, stderr=subprocess.STDOUT, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._own = True
        t0 = time.time()
        while time.time() - t0 < wait:
            if self.proc.poll() is not None:
                tail = self._tail()
                raise RuntimeError(f"模型服务启动失败（退出码 {self.proc.returncode}）：{tail}")
            if health(self.url):
                self.log(f"模型就绪（{time.time() - t0:.0f}s）")
                return True
            time.sleep(1.0)
        raise RuntimeError("模型服务启动超时，看日志：" + self.log_path)

    def _tail(self, n: int = 1200) -> str:
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as f:
                return f.read()[-n:]
        except OSError:
            return ""

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=8)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        if self._own:
            self.stop()


# ---------------------------------------------------------------------- 推理


def chat(url: str, messages: List[dict], max_tokens: int = 2000,
         temperature: float = 0.2, timeout: float = 900.0) -> Tuple[str, str]:
    """返回 (正文, finish_reason)。finish_reason == "length" 表示被截断。"""
    body = {
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.9,
        "max_tokens": max_tokens,
        "stream": False,
    }
    req = urllib.request.Request(
        url + "/v1/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"模型服务返回 {e.code}：{detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"连不上模型服务 {url}：{e.reason}") from None
    choice = data["choices"][0]
    msg = choice["message"]
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return (content or "").strip(), str(choice.get("finish_reason") or "")


def _to_uri(im) -> str:
    """PIL 图 → 叠网格 → JPEG data URI。"""
    im = annotate_grid(im)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def analyze_split(cfg: AppConfig, image_path: str, hint: str = "",
                  log: LogFn = None, max_views: int = 4, kb: str = "") -> Plan:
    """分区识别：先定位视图区块，再逐块裁图识别，最后换算回全局坐标合并。"""
    from PIL import Image

    say = log or (lambda s: None)
    say("分区识别：定位视图…")

    full = load_image_rgb(image_path)
    if max(full.size) > cfg.image_max_side:          # 与整图识别的缩放保持一致
        k = cfg.image_max_side / max(full.size)
        full = full.resize((max(1, int(full.width * k)), max(1, int(full.height * k))), Image.LANCZOS)
    W, H = full.size
    uri = _to_uri(full)

    views = _ask_views(cfg, uri, say, max_views)
    if not views:
        raise PlanError("没能定位出视图区块")

    parts: List[Plan] = []
    for i, v in enumerate(views, 1):
        x0, y0, x1, y1 = v["box"]
        pad = 0.03
        x0 = max(0.0, x0 - 1000 * pad)
        y0 = max(0.0, y0 - 1000 * pad)
        x1 = min(1000.0, x1 + 1000 * pad)
        y1 = min(1000.0, y1 + 1000 * pad)
        px = (int(x0 / 1000 * W), int(y0 / 1000 * H), int(x1 / 1000 * W), int(y1 / 1000 * H))
        if px[2] - px[0] < 40 or px[3] - px[1] < 40:
            say(f"  {v['name']} 区域太小，跳过")
            continue
        crop = full.crop(px)
        if max(crop.size) < 600:                     # 小块放大，细节看得清
            k = 600 / max(crop.size)
            crop = crop.resize((int(crop.width * k), int(crop.height * k)), Image.LANCZOS)
        say(f"  [{i}/{len(views)}] {v['name']}  {crop.width}×{crop.height}")
        raw, fin = chat(
            cfg.server_url,
            [{"role": "system", "content": P.SYSTEM},
             {"role": "user", "content": [
                 {"type": "text", "text": P.build_view_steps_prompt(v["name"], crop.width, crop.height, kb)},
                 {"type": "image_url", "image_url": {"url": _to_uri(crop)}}]}],
            max_tokens=3400,
        )
        sub, why = _try_parse(raw, fin)
        if sub is None:
            say(f"     这块没成（{why}），跳过")
            continue
        sx = (x1 - x0) / 1000.0
        sy = (y1 - y0) / 1000.0
        _remap(sub, x0, y0, sx, sy)
        sub.title = f"{sub.title or v['name']}"
        sub.meta["view"] = v["name"]
        parts.append(sub)
        say(f"     得到 {len(sub.steps)} 步")

    if not parts:
        raise PlanError("分区识别也没拿到可用步骤（试试只拍一个视图，或用 --hint 说明）")

    merged = Plan(
        title=parts[0].title if len(parts) == 1 else (parts[0].title.split("（")[0] + " 等视图"),
        category=parts[0].category,
        summary="；".join(f"{p.meta.get('view', '')}：{p.summary}" for p in parts if p.summary)[:300],
        layers=[],
        steps=[],
        notes=[],
        meta={"split": True, "views": [p.meta.get("view") for p in parts]},
    )
    seen = set()
    for p in parts:
        for l in p.layers:
            name = str(l.get("name"))
            if name not in seen:
                seen.add(name)
                merged.layers.append(l)
        merged.steps.extend(p.steps)
        merged.notes.extend(p.notes)
    normalize(merged)
    say(f"分区合并完成：{len(merged.steps)} 步，{len(merged.layers)} 个图层")
    return merged


def _ask_views(cfg: AppConfig, uri: str, say, max_views: int):
    raw, fin = chat(
        cfg.server_url,
        [{"role": "system", "content": P.SYSTEM},
         {"role": "user", "content": [
             {"type": "text", "text": P.build_views_prompt()},
             {"type": "image_url", "image_url": {"url": uri}}]}],
        max_tokens=500,
        temperature=0.1,
    )
    try:
        data = extract_json(raw)
    except PlanError as e:
        say(f"  视图定位失败：{e}，按整图当作一个视图处理")
        return [{"name": "全图", "box": [20.0, 20.0, 980.0, 980.0]}]
    out = []
    for v in (data.get("views") or [])[:max_views]:
        box = v.get("box") or v.get("bbox") or []
        if isinstance(box, (list, tuple)) and len(box) >= 4:
            try:
                x0, y0, x1, y1 = [float(x) for x in box[:4]]
            except (TypeError, ValueError):
                continue
            if x1 - x0 < 20 or y1 - y0 < 20:
                continue
            out.append({"name": str(v.get("name") or f"视图{len(out) + 1}"),
                        "box": [x0, y0, x1, y1]})
    return out


def _remap(plan: Plan, ox: float, oy: float, sx: float, sy: float) -> None:
    """把子图 0~1000 坐标换算到全局 0~1000 坐标。"""
    def f(p):
        return [round(ox + p[0] * sx, 3), round(oy + p[1] * sy, 3)]

    k = (sx + sy) / 2.0
    for s in plan.steps:
        s.points = [f(p) for p in s.points]
        for attr in ("center", "corner", "corner2", "at", "p1", "p2"):
            v = getattr(s, attr)
            if v:
                setattr(s, attr, f(v))
        if s.radius:
            s.radius = round(s.radius * k, 3)
        if s.height:
            s.height = round(s.height * k, 3)


def suggest_kb_query(cfg: AppConfig, uri: str, log: LogFn = None) -> str:
    """问模型一句：这张图要用到哪些制图规范？返回检索用的关键词。

    代价很小（约 60 token 输出），换来的是"按图检索"而不是靠人给 --kb。
    失败一律返回空串——知识库只是增强，不能因为一次小请求挂掉主流程。
    """
    say = log or (lambda s: None)
    text = ("看这张图纸，判断它主要涉及哪些制图规范知识点。"
            "可选：图层线型、文字样式、尺寸标注、图框标题栏、剖面线视图、表面粗糙度公差、基本图形编辑。"
            "只输出 JSON：{\"kb\":\"2~4个关键词，空格分隔\"}")
    try:
        raw, _ = chat(cfg.server_url,
                      [{"role": "system", "content": P.SYSTEM},
                       {"role": "user", "content": [
                           {"type": "text", "text": text},
                           {"type": "image_url", "image_url": {"url": uri}}]}],
                      max_tokens=80, temperature=0.0, timeout=180.0)
    except Exception as e:
        say(f"  自查规范失败（忽略）：{e}")
        return ""
    q = ""
    try:
        obj = json.loads(extract_json(raw) if "{" in raw else raw)
        q = str(obj.get("kb", "")).strip()
    except Exception:
        import re
        m = re.search(r'"kb"\s*:\s*"([^"]*)"', raw)
        q = m.group(1).strip() if m else ""
    if not q:                               # 再退一步：把回包里最像中文关键词的部分拿出来
        q = " ".join([w for w in str(raw).replace("，", " ").split() if w and not w.startswith("{")][:4])
    return q.strip()[:60]


def analyze_image(cfg: AppConfig, image_path: str, hint: str = "",
                  log: LogFn = None, max_tokens: int = 3000,
                  allow_split: bool = True, kb: str = "") -> Plan:
    """一张图 → 步骤计划。

    kb: 检索到的制图知识；传 "auto" 时让模型自己判断该查哪些规范。
    先整图问一次；如果输出被长度上限截断（复杂多视图很常见），
    退到「分区识别」：先定位各视图，再逐块裁图识别，最后按分区换算合并。
    """
    say = log or (lambda s: None)
    uri, (w, h) = prepare_image(image_path, cfg.image_max_side, grid=True)
    say(f"图片 {w}×{h} 已编码")

    # kb="auto"：让模型自己判断该查哪些规范，再检索注入（比让人手动给 --kb 省事）
    if (kb or "").strip().lower() == "auto":
        q = suggest_kb_query(cfg, uri, say)
        if q:
            from . import knowledge as KB
            kb = KB.topic_brief(q, k=2)
            say(f"模型自查规范：{q}" + ("" if kb else "（知识库没命中，按无注入继续）"))
        else:
            kb = ""

    def ask(text: str, budget: int) -> Tuple[str, str]:
        msgs = [
            {"role": "system", "content": P.SYSTEM},
            {"role": "user", "content": [
                {"type": "text", "text": text},
                {"type": "image_url", "image_url": {"url": uri}}]},
        ]
        return chat(cfg.server_url, msgs, max_tokens=budget)

    t0 = time.time()
    raw, finish = ask(P.build_user_prompt(w, h, hint, kb=kb), max_tokens)
    say(f"整图识别：{len(raw)} 字符（{time.time() - t0:.1f}s，finish={finish}）")

    # 整图这一步不给抢救：被截断说明图太复杂，直接走分区（分区结果更贴图）
    plan, problem = _try_parse(raw, finish, allow_salvage=False)
    if plan is not None:
        return _finalize(plan, cfg, image_path, w, h, t0, raw, finish)

    say(f"整图不合格（{problem}）")
    if not allow_split:
        raw2, finish2 = ask(P.build_user_prompt(w, h, hint,
                                                P.build_repair_prompt(problem, raw, finish == "length"),
                                                kb),
                            max_tokens)
        plan, problem2 = _try_parse(raw2, finish2)
        if plan is None:
            raise PlanError(f"{problem}；重试仍失败：{problem2}")
        return _finalize(plan, cfg, image_path, w, h, t0, raw2, finish2)

    # 分区识别（更稳，也更贴图）
    say("改用分区识别：先定位视图，再逐块画")
    try:
        plan = analyze_split(cfg, image_path, hint=hint, log=log, kb=kb)
    except PlanError as e:
        say(f"分区识别失败：{e}，再用整图重画一次")
        plan = None

    if plan is None or len(plan.steps) < 6:
        # 分区没给出像样的结果（简单图常见：一块只画了 1~2 步），回退整图重画
        if plan is not None:
            say(f"分区只得 {len(plan.steps)} 步，太单薄，回退整图重画")
        raw3, fin3 = ask(P.build_user_prompt(
            w, h, hint,
            P.build_repair_prompt("上一次没给出足够步骤", raw, truncated=True), kb), max_tokens)
        plan3, prob3 = _try_parse(raw3, fin3)
        if plan3 is not None:
            return _finalize(plan3, cfg, image_path, w, h, t0, raw3, fin3)
        if plan is None:
            raise PlanError(f"{problem}；重试仍失败：{prob3}")

    plan.meta.update({
        "image": os.path.abspath(image_path),
        "image_size": [w, h],
        "model": os.path.basename(cfg.model),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
    })
    return plan


def _finalize(plan: Plan, cfg: AppConfig, image_path: str, w: int, h: int,
              t0: float, raw: str, finish: str) -> Plan:
    plan.meta.update({
        "image": os.path.abspath(image_path),
        "image_size": [w, h],
        "model": os.path.basename(cfg.model),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_s": round(time.time() - t0, 1),
        "raw_chars": len(raw),
        "finish_reason": finish,
    })
    normalize(plan)
    return plan


def _try_parse(raw: str, finish: str, allow_salvage: bool = True):
    """先判截断再解析；截断的 JSON 尽量抢救出已完成的部分。"""
    if finish != "length":
        try:
            return parse_plan(raw), ""
        except PlanError as e:
            problem = str(e)
    else:
        problem = "输出达到长度上限被截断（步骤太多）"

    rescued = salvage_steps(raw) if allow_salvage else None
    if rescued:
        try:
            plan = Plan.from_dict(rescued)
            normalize(plan)
            plan.warnings.append(f"输出被截断，保留了已写完的 {len(plan.steps)} 步")
            return plan, ""
        except (PlanError, Exception):
            pass
    return None, problem
