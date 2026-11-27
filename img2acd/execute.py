"""执行引擎：把步骤计划真正喂进 AutoCAD，产出 DWG / DWT。

两条通道：
* core（默认）accoreconsole 后台批量 —— 稳定、无需人盯、适合批量；
* com          走 COM 驱动可见的 AutoCAD 窗口 —— 能看着它一条条画。
两者都先写到 ASCII 临时目录，成功后再搬运到目标路径，避开 .scr 的中文编码问题。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from . import script as S
from .config import AcadEnv, AppConfig, find_acad
from .plan import Plan

LogFn = Optional[Callable[[str], None]]

DWG_MAGIC = re.compile(rb"^AC10\d\d")
AUDIT_ERR = re.compile(r"共发现\s*(\d+)\s*个错误|Total errors found:\s*(\d+)", re.I)


@dataclass
class RunResult:
    ok: bool = False
    path: str = ""
    fmt: str = "dwg"
    engine: str = "core"
    elapsed: float = 0.0
    entities: Optional[int] = None
    audit_errors: Optional[int] = None
    log: List[str] = field(default_factory=list)
    error: str = ""

    def text(self) -> str:
        return "\n".join(self.log)


# ------------------------------------------------------------------ 公共工具


def _decode(out: bytes) -> str:
    """accoreconsole 的 stdout 是 UTF-16LE（无 BOM），中文版还需要按 mbcs 兜底。"""
    if b"\x00" in out[:80]:
        return out.decode("utf-16-le", "replace").replace("\x00", "")
    for enc in ("mbcs", "gbk", "utf-8"):
        try:
            return out.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return out.decode("utf-8", "replace")


def _is_drawing(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return bool(DWG_MAGIC.match(f.read(6)))
    except OSError:
        return False


def _free_tempdir(prefix: str = "img2acd-") -> str:
    d = os.path.join(tempfile.gettempdir(), prefix + uuid.uuid4().hex[:8])
    os.makedirs(d, exist_ok=True)
    return d


def _publish(src: str, dst: str) -> str:
    """把临时产物搬到目标路径（支持中文路径与覆盖）。"""
    dst = os.path.abspath(dst)
    os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
    if os.path.exists(dst):
        try:
            os.remove(dst)
        except OSError:
            pass
    try:
        shutil.move(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


# -------------------------------------------------------------------- 内核通道


def run_core(plan: Plan, out_path: str, fmt: str = "dwg", units: str = "mm",
             acad: Optional[AcadEnv] = None, template: str = "",
             timeout: float = 240.0, log: LogFn = None,
             keep_scr: Optional[str] = None) -> RunResult:
    say = log or (lambda s: None)
    acad = acad or find_acad()
    res = RunResult(fmt=fmt, engine="core")
    if not acad.console:
        res.error = "没找到 accoreconsole.exe（需要装 AutoCAD）"
        say(res.error)
        return res

    t0 = time.time()
    work = _free_tempdir()
    out_tmp = os.path.join(work, "out." + fmt)
    scr = os.path.join(work, "draw.scr")

    tmpl = template or acad.template
    tmpl_local = ""
    if tmpl and os.path.isfile(tmpl):
        # 样板也拷到 ASCII 目录，彻底规避路径编码问题
        tmpl_local = os.path.join(work, "base.dwt")
        try:
            shutil.copy2(tmpl, tmpl_local)
        except OSError:
            tmpl_local = tmpl

    # 目标不存在时才不会有"是否替换"提示（accoreconsole 会卡在那个提示上）
    if os.path.exists(out_tmp):
        try:
            os.remove(out_tmp)
        except OSError:
            pass
    S.write_scr(plan, scr, out_tmp, fmt, units)
    if keep_scr:
        os.makedirs(os.path.dirname(os.path.abspath(keep_scr)), exist_ok=True)
        shutil.copy2(scr, keep_scr)

    cmd = [acad.console, "/s", scr]
    if tmpl_local:
        cmd = [acad.console, "/i", tmpl_local, "/s", scr]
    say(f"内核执行：{os.path.basename(acad.console)} {'/i 样板 ' if tmpl_local else ''}/s draw.scr")
    say(f"  步骤 {len(plan.steps)} 条 → {fmt.upper()}")

    try:
        p = subprocess.run(cmd, cwd=work, capture_output=True, timeout=timeout)
        text = _decode(p.stdout + p.stderr)
        rc = p.returncode
    except subprocess.TimeoutExpired as e:
        subprocess.run(["taskkill", "/F", "/IM", "accoreconsole.exe"], capture_output=True)
        text = _decode((e.stdout or b"") + (e.stderr or b""))
        rc = "timeout"

    for line in text.splitlines():
        line = line.strip()
        if line:
            res.log.append(line)
            if len(res.log) % 25 == 0:
                say(line)

    if not os.path.exists(out_tmp) or not _is_drawing(out_tmp):
        res.error = f"内核没有产出 {fmt.upper()}（退出码 {rc}）"
        if "错误" in text or "error" in text.lower():
            bad = [l for l in text.splitlines() if "错误" in l or "error" in l.lower()][:5]
            res.error += "：" + "；".join(bad)
        say(res.error)
        shutil.rmtree(work, ignore_errors=True)
        return res

    res.path = _publish(out_tmp, out_path)
    res.ok = True
    res.elapsed = round(time.time() - t0, 1)
    res.entities = _count_hint(text)
    size_kb = os.path.getsize(res.path) // 1024
    say(f"完成：{res.path}（{size_kb} KB，{res.elapsed}s）")
    if plan.notes:
        say(f"另有 {len(plan.notes)} 条命令画不出来的步骤，见步骤清单的「需要人工补」")
    if not keep_scr:
        shutil.rmtree(work, ignore_errors=True)
    return res


def _count_hint(text: str) -> Optional[int]:
    m = re.search(r"模型空间.*?(\d+)\s*个对象|(\d+)\s*objects?\s+in\s+model", text, re.I)
    if m:
        return int(m.group(1) or m.group(2))
    return None


# --------------------------------------------------------------------- GUI 通道


def run_gui(plan: Plan, out_path: str, fmt: str = "dwg", units: str = "mm",
            acad: Optional[AcadEnv] = None, template: str = "",
            keep_open: bool = False, timeout: float = 240.0,
            log: LogFn = None) -> RunResult:
    """用 acad.exe /b 打开真正的 AutoCAD 窗口，把脚本喂进去执行。

    比 COM 稳：不依赖进程间消息泵，AutoCAD 忙不忙都照跑；脚本跑完 QUIT 退出。
    """
    say = log or (lambda s: None)
    acad = acad or find_acad()
    res = RunResult(fmt=fmt, engine="gui")
    if not acad.exe:
        res.error = "没找到 acad.exe"
        say(res.error)
        return res

    t0 = time.time()
    work = _free_tempdir("img2acd-gui-")
    out_tmp = os.path.join(work, "out." + fmt)
    scr = os.path.join(work, "draw.scr")
    if os.path.exists(out_tmp):
        try:
            os.remove(out_tmp)
        except OSError:
            pass

    plan2 = plan
    S.write_scr(plan2, scr, out_tmp, fmt, units)
    extra = [] if keep_open else ["_.QUIT"]
    if extra:
        with open(scr, "ab") as f:
            f.write(_encode_gbk_lines(extra))

    say(f"打开 AutoCAD 执行脚本（{'跑完自动关闭' if not keep_open else '保留窗口'}）")
    say(f"  步骤 {len(plan.steps)} 条 → {fmt.upper()}")
    p = subprocess.Popen([acad.exe, "/b", scr], cwd=work,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + timeout
    produced = False
    while time.time() < deadline:
        time.sleep(1.0)
        if os.path.exists(out_tmp) and os.path.getsize(out_tmp) > 0 and _is_drawing(out_tmp):
            produced = True
            break
        if p.poll() is not None:
            produced = os.path.exists(out_tmp) and _is_drawing(out_tmp)
            break
    if produced:
        if not keep_open:
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                p.terminate()
    else:
        res.error = f"AutoCAD 没能在 {timeout:.0f}s 内出图（看窗口里是否停在提示上）"
        say(res.error)
        if not keep_open:
            try:
                p.terminate()
            except Exception:
                pass
        shutil.rmtree(work, ignore_errors=True)
        return res

    res.path = _publish(out_tmp, out_path)
    res.ok = True
    res.elapsed = round(time.time() - t0, 1)
    say(f"完成：{res.path}（{os.path.getsize(res.path) // 1024} KB，{res.elapsed}s）")
    if not keep_open:
        p.wait(timeout=30) if p.poll() is None else None
    shutil.rmtree(work, ignore_errors=True) if p.poll() is not None else None
    return res


def _encode_gbk_lines(lines: List[str]) -> bytes:
    return ("\n".join(lines) + "\n").encode("gbk", "replace")


# --------------------------------------------------------------------- COM 通道

RPC_REJECTED = -2147418111
RPC_RETRY = -2147417846


def _com_call(fn, *args, tries: int = 40, delay: float = 0.4, **kwargs):
    """AutoCAD 忙起来会拒绝 COM 调用（RPC_E_CALL_REJECTED），这里统一重试。"""
    import pywintypes

    last = None
    for i in range(tries):
        try:
            return fn(*args, **kwargs)
        except pywintypes.com_error as e:
            code = e.args[0] if e.args else 0
            if code in (RPC_REJECTED, RPC_RETRY) or (code & 0xFFFF) in (0x80010001, 0x8001010A):
                last = e
                time.sleep(delay)
                continue
            raise
    raise RuntimeError(f"AutoCAD 一直忙，调用被拒绝：{last}")


def run_com(plan: Plan, out_path: str, fmt: str = "dwg", units: str = "mm",
            acad: Optional[AcadEnv] = None, template: str = "",
            visible: bool = True, keep_open: bool = False,
            log: LogFn = None) -> RunResult:
    say = log or (lambda s: None)
    acad = acad or find_acad()
    res = RunResult(fmt=fmt, engine="com")
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        res.error = "缺 pywin32：pip install pywin32（或用内核通道）"
        say(res.error)
        return res

    t0 = time.time()
    pythoncom.CoInitialize()
    try:
        say("连接 AutoCAD（首次启动可能要 20~40 秒）…")
        try:
            app = win32com.client.gencache.EnsureDispatch("AutoCAD.Application")
        except Exception:
            app = win32com.client.Dispatch("AutoCAD.Application")
        try:
            _com_call(setattr, app, "Visible", visible)
        except Exception as e:
            say(f"  设置可见性失败（忽略）：{e}")

        doc = _com_call(app.Documents.Add) if not template else _com_call(app.Documents.Add, template)
        say(f"  新文档：{doc.Name}")

        lines = S.plan_lines(plan, units) + S.save_lines(out_path, fmt, note=plan.title)
        # 分批发送：单次 SendCommand 太长时 AutoCAD 会截断
        batch: List[str] = []
        for line in lines:
            batch.append(line)
            if len(batch) >= 12:
                _com_call(doc.SendCommand, "\n".join(batch) + "\n")
                batch = []
        if batch:
            _com_call(doc.SendCommand, "\n".join(batch) + "\n")
        say(f"  命令已发送（{len(lines)} 行）")

        waited = 0.0
        while waited < 20.0 and not os.path.exists(out_path):
            time.sleep(0.5)
            waited += 0.5

        if not os.path.exists(out_path):
            res.error = "AutoCAD 没有写出文件（检查是否有弹窗挡住命令）"
            say(res.error)
        else:
            res.ok = _is_drawing(out_path)
            res.path = os.path.abspath(out_path)
            say(f"完成：{res.path}")

        try:
            _com_call(doc.Close, False)
        except Exception:
            pass
        if not keep_open:
            try:
                _com_call(app.Quit)
            except Exception:
                pass
    except Exception as e:
        res.error = (f"COM 通道失败：{e}\n"
                     "多半是 AutoCAD 正在显示对话框/尚未登录完成。"
                     "改用「打开 AutoCAD 跑脚本」（--engine gui）更稳。")
        say(res.error)
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass
    res.elapsed = round(time.time() - t0, 1)
    return res


# --------------------------------------------------------------------- 审计

CHECK_LISP = r"""_.AUDIT
_Y
(setq s (ssget "_X") i 0 types '() layers '())
(while (< i (sslength s))
  (setq e (entget (ssname s i))
        types (cons (cdr (assoc 0 e)) types)
        layers (cons (cdr (assoc 8 e)) layers)
        i (1+ i)))
(princ (strcat "\nV-TOTAL=" (itoa (sslength s))))
(princ (strcat "\nV-TYPES=" (vl-princ-to-string (vl-sort types '<))))
(princ (strcat "\nV-LAYERS=" (vl-princ-to-string (vl-sort layers '<))))
(princ (strcat "\nV-EXTMIN=" (vl-princ-to-string (getvar "EXTMIN"))))
(princ (strcat "\nV-EXTMAX=" (vl-princ-to-string (getvar "EXTMAX"))))
(princ)
"""


def _field(text: str, key: str) -> str:
    """LISP 的 princ 会在回显里重复一次，取第一个可信匹配。"""
    m = re.search(key + r'=(\([^\n]*?\)|"[^\n]*"|[^\s"\\]+)', text)
    if not m:
        return ""
    v = m.group(1).strip().strip('"')
    v = v.replace('\\n', " ").replace('"', "").strip()
    return v


def inspect_drawing(path: str, acad: Optional[AcadEnv] = None,
                    timeout: float = 120.0) -> Optional[dict]:
    """打开产物跑 AUDIT + AutoLISP 统计：实体数、类型、图层、范围。"""
    acad = acad or find_acad()
    if not acad.console or not os.path.isfile(path):
        return None
    work = _free_tempdir("img2acd-audit-")
    scr = os.path.join(work, "check.scr")
    with open(scr, "w", encoding="ascii", newline="\n") as f:
        f.write(CHECK_LISP)
    try:
        p = subprocess.run([acad.console, "/i", path, "/s", scr], cwd=work,
                           capture_output=True, timeout=timeout)
        text = _decode(p.stdout + p.stderr)
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/F", "/IM", "accoreconsole.exe"], capture_output=True)
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)

    info: dict = {}
    total = _field(text, "V-TOTAL")
    if total.isdigit():
        info["total"] = int(total)
    types = _field(text, "V-TYPES")
    if types:
        info["types"] = [t for t in re.split(r"[\s()]+", types) if t and t != "."]
    layers = _field(text, "V-LAYERS")
    if layers:
        info["layers"] = sorted({l for l in re.split(r"[\s()]+", layers) if l and l != "."})
    for k in ("V-EXTMIN", "V-EXTMAX"):
        v = _field(text, k)
        if v:
            info[k.split("-")[1].lower()] = v
    m = AUDIT_ERR.search(text)
    if m:
        info["audit_errors"] = int(m.group(1) or m.group(2))
    return info or None


def audit(path: str, acad: Optional[AcadEnv] = None, timeout: float = 120.0) -> Optional[int]:
    """只要 AUDIT 的错误个数（None = 没跑成）。"""
    info = inspect_drawing(path, acad, timeout)
    return None if not info else info.get("audit_errors")


# --------------------------------------------------------------------- 入口


def execute(plan: Plan, out_path: str, fmt: str = "dwg", units: str = "mm",
            cfg: Optional[AppConfig] = None, engine: str = "core",
            template: str = "", verify: bool = False,
            log: LogFn = None) -> RunResult:
    """统一执行入口：core / com。"""
    cfg = cfg or AppConfig()
    acad = cfg.acad or find_acad()
    fmt = (fmt or "dwg").lower().lstrip(".")
    if fmt not in ("dwg", "dwt"):
        raise ValueError("只支持 dwg / dwt")
    if not out_path.lower().endswith("." + fmt):
        out_path = os.path.splitext(out_path)[0] + "." + fmt

    if engine == "com":
        res = run_com(plan, out_path, fmt, units, acad=acad, template=template,
                      visible=cfg.visible, keep_open=cfg.keep_acad_open, log=log)
    elif engine == "gui":
        res = run_gui(plan, out_path, fmt, units, acad=acad, template=template,
                      keep_open=cfg.keep_acad_open, log=log)
    else:
        res = run_core(plan, out_path, fmt, units, acad=acad, template=template, log=log)

    if res.ok and verify:
        info = inspect_drawing(res.path, acad)
        if info:
            res.audit_errors = info.get("audit_errors")
            res.entities = info.get("total")
            if log:
                kinds = ",".join(info.get("types", [])[:8])
                lays = ",".join(info.get("layers", [])[:8])
                log(f"复核：实体 {info.get('total', '?')} 个（{kinds}）；"
                    f"图层 {lays}；AUDIT {info.get('audit_errors', '未跑成')} 个错误")
        elif log:
            log("复核未跑成（AutoCAD 内核不可用）")
    return res
