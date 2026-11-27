"""路径与运行环境探测：本地视觉模型、llama.cpp 运行时、AutoCAD 内核。"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config.json")
OUT_DIR = os.path.join(ROOT, "out")
SAMPLE_DIR = os.path.join(ROOT, "samples")

DEFAULT_MODEL_ROOTS = [
    r"D:\GGUF-models\models",
    os.path.expanduser(r"~\.lmstudio\models"),
    r"C:\models",
    r"D:\models",
]

LMSTUDIO_BACKENDS = os.path.expanduser(r"~\.lmstudio\extensions\backends")
AUTODESK_DIRS = [
    r"C:\Program Files\Autodesk",
    r"C:\Program Files (x86)\Autodesk",
    r"D:\Program Files\Autodesk",
]


# ------------------------------------------------------------------ 视觉模型


@dataclass
class VisionModel:
    """一个可用的本地视觉 GGUF 组合（主干 + mmproj）。"""

    key: str
    label: str
    model: str
    mmproj: str
    ctx: int = 12288
    extra_args: List[str] = field(default_factory=list)

    @property
    def size_mb(self) -> int:
        try:
            return int((os.path.getsize(self.model) + os.path.getsize(self.mmproj)) / (1024 * 1024))
        except OSError:
            return 0


def _pick(ctx_default: int, name: str) -> int:
    """小显存机器的上下文降级：8G 卡给 12288 够用，更大的模型收一点。"""
    n = name.lower()
    if "gemma-4-12b" in n:
        return min(ctx_default, 8192)
    return ctx_default


def discover_models(roots: Optional[List[str]] = None) -> List[VisionModel]:
    """扫描模型根目录：目录内同时有 *.gguf 与 mmproj*.gguf 才算一个视觉模型。"""
    roots = roots or DEFAULT_MODEL_ROOTS
    found: List[VisionModel] = []
    seen = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        pattern = os.path.join(root, "**", "*.gguf")
        for path in glob.iglob(pattern, recursive=True):
            d = os.path.dirname(path)
            if d in seen:
                continue
            base = os.path.basename(path).lower()
            if "mmproj" in base:
                continue
            mm = [
                p
                for p in glob.glob(os.path.join(d, "*.gguf"))
                if "mmproj" in os.path.basename(p).lower()
            ]
            if not mm:
                continue
            seen.add(d)
            key = os.path.basename(d).lower()
            label = _friendly_name(os.path.basename(d), os.path.basename(path))
            found.append(
                VisionModel(
                    key=key,
                    label=label,
                    model=path,
                    mmproj=sorted(mm)[0],
                    ctx=_pick(12288, os.path.basename(d)),
                )
            )
    found.sort(key=lambda m: (0 if "vl" in m.label.lower() else 1, m.size_mb))
    return found


def _friendly_name(dirname: str, filename: str) -> str:
    name = dirname
    for noise in ("-GGUF", "_gguf", "-Instruct", "_Instruct"):
        name = name.replace(noise, "")
    return f"{name}（{os.path.basename(filename)}）"


# ------------------------------------------------------------- llama.cpp 运行时


@dataclass
class Backend:
    server: str
    extra_paths: List[str]

    @property
    def ok(self) -> bool:
        return bool(self.server and os.path.isfile(self.server))


def find_backend() -> Optional[Backend]:
    """找 llama-server.exe，并把同目录与 cuda vendor 目录一起塞进 DLL 搜索路径。

    LM Studio 会把 CUDA 运行库单独放在 vendor 目录，不设 PATH 会 0xC0000135。
    """
    candidates: List[str] = []
    env = os.environ.get("IMG2ACD_LLAMA_SERVER")
    if env:
        candidates.append(env)
    which = shutil.which("llama-server")
    if which:
        candidates.append(which)

    if os.path.isdir(LMSTUDIO_BACKENDS):
        patterns = [
            "llama.cpp-win-x86_64-nvidia-cuda*-*/llama-server.exe",
            "llama.cpp-win-x86_64-vulkan-*/*/llama-server.exe",
            "llama.cpp-*/*/llama-server.exe",
        ]
        hits: List[str] = []
        for pat in patterns:
            hits.extend(glob.glob(os.path.join(LMSTUDIO_BACKENDS, pat)))
        # 优先 cuda12、版本号大的
        hits.sort(key=lambda p: (("cuda12" not in p), p), reverse=False)
        candidates.extend(sorted(set(hits), reverse=True))

    for exe in candidates:
        if not exe or not os.path.isfile(exe):
            continue
        d = os.path.dirname(exe)
        paths = [d]
        vendor_root = os.path.join(os.path.dirname(LMSTUDIO_BACKENDS), "backends", "vendor")
        for v in glob.glob(os.path.join(vendor_root, "win-llama-cuda12-vendor-*")):
            paths.append(v)
        for v in glob.glob(os.path.join(vendor_root, "win-llama-cuda-vendor-*")):
            paths.append(v)
        return Backend(server=exe, extra_paths=paths)
    return None


# ------------------------------------------------------------------- AutoCAD


@dataclass
class AcadEnv:
    exe: str = ""
    console: str = ""
    version: str = ""
    template: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.console and os.path.isfile(self.console))


def _version_key(path: str):
    import re

    m = re.search(r"AutoCAD (\d{4})", path)
    return int(m.group(1)) if m else 0


def find_acad() -> AcadEnv:
    exes: List[str] = []
    for base in AUTODESK_DIRS:
        exes.extend(glob.glob(os.path.join(base, "AutoCAD *", "acad.exe")))
    for base in AUTODESK_DIRS:
        exes.extend(glob.glob(os.path.join(base, "AutoCAD *", "accoreconsole.exe")))
    exes.sort(key=_version_key, reverse=True)

    env = AcadEnv()
    for p in exes:
        if os.path.basename(p).lower() == "acad.exe" and not env.exe:
            env.exe = p
        if os.path.basename(p).lower() == "accoreconsole.exe" and not env.console:
            env.console = p
    if env.exe:
        m = _version_key(env.exe)
        env.version = f"AutoCAD {m}" if m else "AutoCAD"
    env.template = find_template()
    return env


def find_template() -> str:
    """找公制样板 acadiso.dwt：优先当前用户的 AutoCAD 模板目录。"""
    env_file = os.environ.get("IMG2ACD_TEMPLATE")
    if env_file and os.path.isfile(env_file):
        return env_file
    roots = [
        os.path.expandvars(r"%LOCALAPPDATA%\Autodesk"),
        r"C:\Program Files\Autodesk",
    ]
    hits: List[str] = []
    for r in roots:
        if not os.path.isdir(r):
            continue
        hits.extend(glob.glob(os.path.join(r, "**", "acadiso.dwt"), recursive=True))
    # 用户目录优先（可写、带个人设置）
    hits.sort(key=lambda p: (0 if "AppData" in p else 1, len(p)))
    return hits[0] if hits else ""


# --------------------------------------------------------------------- 配置


@dataclass
class AppConfig:
    model_key: str = ""
    model: str = ""
    mmproj: str = ""
    ctx: int = 12288
    port: int = 8123
    host: str = "127.0.0.1"
    image_max_side: int = 1400
    real_width: float = 0.0
    units: str = "mm"
    engine: str = "core"  # core | com
    keep_acad_open: bool = False
    visible: bool = True

    # 运行时探测结果（不写进 json）
    backend: Optional[Backend] = field(default=None, repr=False)
    acad: Optional[AcadEnv] = field(default=None, repr=False)

    @property
    def server_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ready(self) -> bool:
        return bool(self.model and self.mmproj and os.path.isfile(self.model))


def load_config(models: Optional[List[VisionModel]] = None) -> AppConfig:
    cfg = AppConfig()
    raw: Dict = {}
    if os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            raw = {}

    for k in ("port", "host", "real_width", "units", "engine", "image_max_side",
              "keep_acad_open", "visible", "ctx"):
        if k in raw:
            setattr(cfg, k, raw[k])

    models = models if models is not None else discover_models()
    want = raw.get("model_key") or os.environ.get("IMG2ACD_MODEL", "")
    chosen = None
    if want:
        chosen = next((m for m in models if m.key == want), None)
    if chosen is None and models:
        chosen = models[0]
    if chosen is not None:
        cfg.model_key = chosen.key
        cfg.model = chosen.model
        cfg.mmproj = chosen.mmproj
        cfg.ctx = chosen.ctx
    # 显式覆盖
    if raw.get("model") and os.path.isfile(raw["model"]):
        cfg.model = raw["model"]
    if raw.get("mmproj") and os.path.isfile(raw["mmproj"]):
        cfg.mmproj = raw["mmproj"]
    return cfg


def save_config(cfg: AppConfig) -> None:
    data = {
        "model_key": cfg.model_key,
        "model": cfg.model,
        "mmproj": cfg.mmproj,
        "ctx": cfg.ctx,
        "port": cfg.port,
        "host": cfg.host,
        "real_width": cfg.real_width,
        "units": cfg.units,
        "engine": cfg.engine,
        "image_max_side": cfg.image_max_side,
        "keep_acad_open": cfg.keep_acad_open,
        "visible": cfg.visible,
    }
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def doctor() -> List[str]:
    """自检报告：环境缺什么，一次说清楚。"""
    lines: List[str] = []
    lines.append(f"Python      : {sys.version.split()[0]} ({sys.executable})")
    try:
        import PIL  # noqa: F401

        import numpy  # noqa: F401

        lines.append("Pillow/numpy: OK")
    except Exception as e:  # pragma: no cover
        lines.append(f"Pillow/numpy: 缺失（{e}）→ pip install pillow numpy")

    models = discover_models()
    if models:
        for m in models:
            lines.append(f"视觉模型    : {m.label}  [{m.size_mb} MB]")
    else:
        lines.append("视觉模型    : 未找到（需要 *.gguf + mmproj*.gguf 同目录）")

    be = find_backend()
    lines.append(f"llama-ser   : {be.server if be else '未找到'}")

    acad = find_acad()
    lines.append(f"AutoCAD     : {acad.exe or '未找到'}")
    lines.append(f"内核控制台  : {acad.console or '未找到'}")
    lines.append(f"公制样板    : {acad.template or '未找到（不影响出 DWG）'}")

    try:
        import win32com.client  # noqa: F401

        lines.append("pywin32     : OK（COM 通道可用）")
    except Exception:
        lines.append("pywin32     : 缺失（只影响 COM 通道；accoreconsole 通道不需要）")
    return lines


if __name__ == "__main__":
    print("\n".join(doctor()))
