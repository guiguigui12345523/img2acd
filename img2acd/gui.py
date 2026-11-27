"""图形界面：打开图 → 识别成步骤 → 改一改 → 一键出 DWG/DWT。"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from . import execute as X
from . import script as S
from .config import (OUT_DIR, AppConfig, discover_models, find_acad, find_backend,
                     find_template, load_config, save_config)
from .plan import Plan, PlanError, Step, normalize, summary_line, to_drawing, to_markdown
from .vlm import Server, analyze_image

IMAGE_TYPES = [
    ("图片", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff"),
    ("所有文件", "*.*"),
]
FMT_CHOICES = ("dwg", "dwt")
ENGINE_CHOICES = (("core", "后台内核（快，无界面）"), ("gui", "打开 AutoCAD 窗口执行"), ("com", "COM 驱动（实验）"))


def _enable_dpi() -> None:
    """让 Windows 高分屏下的界面不发虚（失败就算了）。"""
    try:
        from ctypes import windll

        try:
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _dpi_scale() -> float:
    try:
        from ctypes import windll

        return max(1.0, windll.user32.GetDpiForSystem() / 96.0)
    except Exception:
        return 1.0


class App(tk.Tk):
    def __init__(self, image: str = ""):
        _enable_dpi()
        super().__init__()
        self.title("图片 → AutoCAD 操作步骤 → DWG/DWT")
        self.minsize(960, 600)

        self.cfg: AppConfig = load_config()
        self.models = discover_models()
        self.plan: Optional[Plan] = None
        self.image_path: str = ""
        self._photo = None
        self._pil = None
        self._zoom = 1.0
        self._busy = False
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.server: Optional[Server] = None

        self._build_ui()
        self._fit_window()
        self.after(120, self._pump)
        if image:
            self.load_image(image)

    # ------------------------------------------------------------------ 界面
    def _fit_window(self) -> None:
        """默认最大化：高分屏/多屏下按像素算容易跑偏，铺满最省事。"""
        self.update_idletasks()
        try:
            self.state("zoomed")
        except Exception:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            self.geometry(f"{min(int(sw * 0.94), 1400)}x{min(int(sh * 0.90), 900)}+40+40")
        try:  # Tk 按 96dpi 算字号，高分屏要跟着放大，否则字太小
            self.tk.call("tk", "scaling", 1.3333 * _dpi_scale())
        except Exception:
            pass

    def _build_ui(self) -> None:
        bar = ttk.Frame(self, padding=(10, 8))
        bar.pack(fill="x")

        ttk.Button(bar, text="① 打开图片…", command=self.ask_open).pack(side="left")
        self.btn_analyze = ttk.Button(bar, text="② 识别成步骤", command=self.do_analyze)
        self.btn_analyze.pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="生成脚本", command=self.do_export_script).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="③ 执行出图", command=self.do_execute).pack(side="left", padx=(6, 0))

        # 选项放第二行：高分屏下第一行塞不下，宁可分两行也别把控件挤到屏幕外
        opts = ttk.Frame(self, padding=(10, 0, 10, 6))
        opts.pack(fill="x")

        ttk.Label(opts, text="模型").pack(side="left")
        self.var_model = tk.StringVar()
        labels = {m.key: m.label for m in self.models}
        self.cmb_model = ttk.Combobox(opts, state="readonly", width=26,
                                      values=[labels.get(m.key, m.key) for m in self.models])
        if self.models:
            idx = next((i for i, m in enumerate(self.models) if m.key == self.cfg.model_key), 0)
            self.cmb_model.current(idx)
            self.var_model.set(self.models[idx].key)
        self.cmb_model.bind("<<ComboboxSelected>>", lambda e: self._on_model())
        self.cmb_model.pack(side="left", padx=(4, 14))

        ttk.Label(opts, text="幅宽").pack(side="left")
        self.var_width = tk.StringVar(value=str(self.cfg.real_width or ""))
        ttk.Entry(opts, textvariable=self.var_width, width=7).pack(side="left", padx=(2, 2))
        self.var_units = tk.StringVar(value=self.cfg.units)
        ttk.Combobox(opts, state="readonly", width=4, textvariable=self.var_units,
                     values=["mm", "cm", "m", "in"]).pack(side="left", padx=(0, 14))

        ttk.Label(opts, text="格式").pack(side="left")
        self.var_fmt = tk.StringVar(value="dwg")
        ttk.Combobox(opts, state="readonly", width=5, textvariable=self.var_fmt,
                     values=list(FMT_CHOICES)).pack(side="left", padx=(2, 14))

        ttk.Label(opts, text="出图通道").pack(side="left")
        self.var_engine = tk.StringVar(value="后台内核（快，无界面）")
        ttk.Combobox(opts, state="readonly", width=18, textvariable=self.var_engine,
                     values=[v for _, v in ENGINE_CHOICES]).pack(side="left", padx=(2, 0))

        # 工具箱：不用模型也能干的三件事（图框/PDF 还原/查规范）+ 识别时自动查规范
        tools_bar = ttk.Frame(self, padding=(10, 0, 10, 6))
        tools_bar.pack(fill="x")
        ttk.Label(tools_bar, text="工具箱").pack(side="left")
        ttk.Button(tools_bar, text="插入标准图框…", command=self.do_frame).pack(side="left", padx=(6, 0))
        ttk.Button(tools_bar, text="PDF 还原…", command=self.do_pdf).pack(side="left", padx=(6, 0))
        ttk.Button(tools_bar, text="查制图规范…", command=self.do_kb).pack(side="left", padx=(6, 0))
        ttk.Button(tools_bar, text="打开输出目录", command=lambda: self._reveal(OUT_DIR)
                   ).pack(side="left", padx=(6, 0))
        self.var_kb_auto = tk.BooleanVar(value=False)
        ttk.Checkbutton(tools_bar, text="识别时自动查规范（+几秒）",
                        variable=self.var_kb_auto).pack(side="left", padx=(14, 0))

        # 主体：左预览 / 右步骤（栅格定比例，比 Panedwindow 可控）
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        body.columnconfigure(0, weight=44)
        body.columnconfigure(1, weight=56)
        body.rowconfigure(0, weight=1)
        self.body = body

        left = ttk.Frame(body)
        left.grid(row=0, column=0, sticky="nsew")
        self.canvas = tk.Canvas(left, bg="#2b2b2b", highlightthickness=0, width=10, height=10)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self._redraw())
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.lbl_img = ttk.Label(left, text="点「打开图片」开始", anchor="w")
        self.lbl_img.pack(fill="x", pady=(4, 0))

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True)

        # 步骤表
        tab_steps = ttk.Frame(self.nb)
        self.nb.add(tab_steps, text="操作步骤")
        tools = ttk.Frame(tab_steps)
        tools.pack(fill="x", pady=(4, 2))
        ttk.Button(tools, text="上移", width=6, command=lambda: self._move(-1)).pack(side="left")
        ttk.Button(tools, text="下移", width=6, command=lambda: self._move(1)).pack(side="left", padx=2)
        ttk.Button(tools, text="删除", width=6, command=self._delete).pack(side="left")
        ttk.Button(tools, text="保存步骤…", command=self.save_steps).pack(side="left", padx=(8, 0))
        ttk.Button(tools, text="载入步骤…", command=self.load_steps).pack(side="left", padx=(4, 0))

        cols = ("id", "cmd", "layer", "desc")
        self.tree = ttk.Treeview(tab_steps, columns=cols, show="headings", height=14)
        for c, t, w in (("id", "#", 40), ("cmd", "命令", 150),
                        ("layer", "图层", 100), ("desc", "参数与说明", 520)):
            self.tree.column(c, width=int(w * _dpi_scale()),
                             anchor="w" if c != "id" else "center")
        vs = ttk.Scrollbar(tab_steps, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        # 命令序列
        tab_cmd = ttk.Frame(self.nb)
        self.nb.add(tab_cmd, text="命令序列")
        self.txt_cmd = tk.Text(tab_cmd, wrap="none", font=("Consolas", 10))
        self.txt_cmd.pack(fill="both", expand=True)

        # 计划 JSON（可编辑后应用）
        tab_json = ttk.Frame(self.nb)
        self.nb.add(tab_json, text="步骤 JSON（可改）")
        jbar = ttk.Frame(tab_json)
        jbar.pack(fill="x")
        ttk.Button(jbar, text="应用修改", command=self.apply_json).pack(side="left")
        ttk.Label(jbar, text="改完点一下，坐标会自动重算", foreground="#666").pack(side="left", padx=8)
        self.txt_json = tk.Text(tab_json, wrap="none", font=("Consolas", 10))
        self.txt_json.pack(fill="both", expand=True)

        # 日志
        tab_log = ttk.Frame(self.nb)
        self.nb.add(tab_log, text="运行日志")
        self.txt_log = tk.Text(tab_log, wrap="word", font=("Microsoft YaHei UI", 9))
        self.txt_log.pack(fill="both", expand=True)

        # 状态栏
        status = ttk.Frame(self, padding=(10, 0, 10, 8))
        status.pack(fill="x")
        self.var_status = tk.StringVar(value="就绪")
        ttk.Label(status, textvariable=self.var_status).pack(side="left")
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=160)
        self.progress.pack(side="right")

    # -------------------------------------------------------------- 小工具
    def log(self, msg: str) -> None:
        """线程安全：工作线程里调用会走队列。"""
        if threading.current_thread() is threading.main_thread():
            self._log_now(msg)
        else:
            self.q.put(("log", msg))

    def _log_now(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.txt_log.insert("end", f"[{stamp}] {msg}\n")
        self.txt_log.see("end")

    def status(self, msg: str) -> None:
        self.var_status.set(msg)

    def _set_busy(self, busy: bool, msg: str = "") -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for w in (self.btn_analyze,):
            w.configure(state=state)
        if busy:
            self.progress.start(60)
            if msg:
                self.status(msg)
        else:
            self.progress.stop()
            self.status(msg or "就绪")

    def _pump(self) -> None:
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._log_now(payload)
                elif kind == "status":
                    self.status(payload)
                elif kind == "done":
                    self._set_busy(False, payload[0] if payload else "完成")
                    if len(payload) > 1 and callable(payload[1]):
                        payload[1]()
                elif kind == "error":
                    self._set_busy(False, "出错")
                    self._log_now("❌ " + payload)
                    messagebox.showerror("出错", payload)
        except queue.Empty:
            pass
        self.after(120, self._pump)

    def _async(self, fn, done_msg: str = "", on_done=None) -> None:
        if self._busy:
            return
        self._set_busy(True)

        def work():
            try:
                fn()
                self.q.put(("done", (done_msg, on_done)))
            except Exception as e:
                self.q.put(("error", str(e)))
                self.log(traceback.format_exc())

        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------------------- 工具箱
    def _reveal(self, path: str) -> None:
        """在资源管理器里打开文件所在目录（或目录本身）。"""
        try:
            if os.path.isdir(path):
                os.startfile(path)
            elif os.path.isfile(path):
                os.startfile(os.path.dirname(path))
            else:
                messagebox.showinfo("还没生成", f"目录不存在：{path}")
        except Exception as e:                     # 打开资源管理器失败不该影响主流程
            self.log(f"打开目录失败：{e}")

    def do_frame(self) -> None:
        """生成标准图框 + 标题栏：纯几何，不经过视觉模型。"""
        from tkinter import simpledialog

        from . import dxf2dwg
        from . import knowledge as KB

        sheet = simpledialog.askstring("插入图框", "图幅（A4/A3/A2/A1/A0）",
                                       initialvalue="A4", parent=self)
        if not sheet:
            return
        sheet = sheet.strip().upper()
        if sheet not in KB.load()["sheets"]:
            messagebox.showerror("图幅不对", f"可选：{', '.join(KB.load()['sheets'])}")
            return
        title = simpledialog.askstring("插入图框", "图名（可留空）", initialvalue="", parent=self) or ""
        out = os.path.join(OUT_DIR, f"{sheet}-图框.dxf")
        self._last_out = {"dxf": out, "dwg": os.path.splitext(out)[0] + ".dwg"}

        def work():
            n = KB.frame_to_dxf(out, sheet, title)
            self.log(f"图框已生成：{out}（{n} 个图元）")
            dwg = os.path.splitext(out)[0] + ".dwg"
            rc = dxf2dwg.convert(out, dwg)
            if rc:
                raise RuntimeError(f"转 DWG 失败（rc={rc}）")
            self.log(f"DWG：{dwg}")

        def done():
            d = self._last_out
            messagebox.showinfo(
                "图框已生成",
                f"要用的文件（AutoCAD 打开它）：\n{d['dwg']}\n\n"
                f"过程文件（可二次编辑）：\n{d['dxf']}\n\n"
                "点「打开输出目录」能直接看到这两个文件。",
                parent=self)
            self._reveal(d["dwg"])

        self._async(work, done_msg=f"{sheet} 图框已出图", on_done=done)

    def do_pdf(self) -> None:
        """CAD 导出的 PDF → DXF/DWG：矢量精确还原，坐标不靠猜。

        产物统一放 out\\还原\\，不再写回 PDF 所在目录（Downloads 里最难找）。
        """
        from tkinter import simpledialog

        from . import dxf2dwg, pdfcad

        path = filedialog.askopenfilename(title="选 CAD 导出的 PDF",
                                          filetypes=[("PDF", "*.pdf"), ("所有文件", "*.*")])
        if not path:
            return
        scale = simpledialog.askstring(
            "还原比例", "1pt 折合多少 mm？\n（图上标 1:4 填 1.4111；不确定就留空）",
            initialvalue="1.4111", parent=self)
        if scale is None:
            return
        try:
            s = float(scale.strip()) if scale.strip() else None
        except ValueError:
            messagebox.showerror("比例不对", "要一个数字，比如 1.4111")
            return

        out_dir = os.path.join(OUT_DIR, "还原")
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(path))[0]
        dst = os.path.join(out_dir, base + ".dxf")
        self._last_out = {"dxf": dst, "dwg": os.path.splitext(dst)[0] + ".dwg"}

        def work():
            info = pdfcad.convert(path, dst, s, 0.0)
            self.log(f"DXF：{info['out']}  实体 {info['entities']}  "
                     f"图幅 {info['size'][0]:.1f}×{info['size'][1]:.1f} mm  1pt={info['scale']:.4f}mm")
            dwg = os.path.splitext(dst)[0] + ".dwg"
            rc = dxf2dwg.convert(dst, dwg)
            if rc:
                raise RuntimeError(f"转 DWG 失败（rc={rc}）")
            self.log(f"DWG：{dwg}")

        def done():
            d = self._last_out
            messagebox.showinfo(
                "PDF 还原完成",
                f"要用的文件（AutoCAD 打开它）：\n{d['dwg']}\n\n"
                f"过程文件（DXF，可在 CAD 里继续改）：\n{d['dxf']}\n\n"
                "已经打开输出目录，双击 .dwg 就能看。\n"
                "比例不对的话，重新点「PDF 还原…」换一个数（1:1 填 0.3528，1:4 填 1.4111）。",
                parent=self)
            self._reveal(d["dwg"])

        self._async(work, done_msg="PDF 还原完成", on_done=done)

    def do_kb(self) -> None:
        """查制图规范：检索专题库，结果写进日志页（不阻塞界面）。"""
        from tkinter import simpledialog

        from . import kbsearch

        q = simpledialog.askstring("查制图规范", "关键词（如 公差 / 剖面线 / 图框）", parent=self)
        if not q or not q.strip():
            return
        hits = kbsearch.search(q.strip(), k=5)
        if not hits:
            self.log(f"没命中：{q}")
            return
        self.log(f"查询「{q}」→ {len(hits)} 条")
        for h in hits:
            self.log(f"  [{h['score']:.1f}] {h['title']}  {', '.join(h['hits']) or '正文匹配'}")
            self.log(f"      {h['snippet'][:160]}")
            self.log(f"      来源：{h['source']}")

    # -------------------------------------------------------------- 图片预览
    def ask_open(self) -> None:
        path = filedialog.askopenfilename(title="选一张图", filetypes=IMAGE_TYPES)
        if path:
            self.load_image(path)

    def load_image(self, path: str) -> None:
        from PIL import Image, ImageTk

        try:
            self._pil = Image.open(path).convert("RGB")
        except Exception as e:
            messagebox.showerror("打不开", f"{path}\n{e}")
            return
        self.image_path = path
        self._zoom = 0.0
        biggest = int(self.cfg.image_max_side)
        self.lbl_img.configure(
            text=f"{os.path.basename(path)}   {self._pil.width}×{self._pil.height}"
            f"   识别时缩到长边 {biggest}px 并叠加 0-1000 坐标网格"
        )
        self.title(f"图片 → AutoCAD 操作步骤  —  {os.path.basename(path)}")
        self._redraw()

    def _redraw(self) -> None:
        if not self._pil:
            return
        from PIL import Image, ImageTk

        cw = max(self.canvas.winfo_width(), 60)
        ch = max(self.canvas.winfo_height(), 60)
        if self._zoom <= 0:  # 适配窗口
            k = min(cw / self._pil.width, ch / self._pil.height)
        else:
            k = self._zoom
        w, h = max(1, int(self._pil.width * k)), max(1, int(self._pil.height * k))
        im = self._pil.resize((w, h), Image.LANCZOS)
        self._photo = ImageTk.PhotoImage(im)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._photo, anchor="center")
        self._fit = k

    def _on_wheel(self, e) -> None:
        if not self._pil:
            return
        base = self._zoom if self._zoom > 0 else getattr(self, "_fit", 1.0)
        self._zoom = max(0.05, min(base * (1.15 if e.delta > 0 else 1 / 1.15), 8))
        self._redraw()

    def _on_press(self, e) -> None:
        self._drag = (e.x, e.y, self.canvas.canvasx(0), self.canvas.canvasy(0))

    def _on_drag(self, e) -> None:
        if not getattr(self, "_drag", None):
            return
        _, _, x0, y0 = self._drag
        self.canvas.scan_dragto(int(x0 - e.x), int(y0 - e.y), gain=1)

    # -------------------------------------------------------------- 模型切换
    def _on_model(self) -> None:
        idx = self.cmb_model.current()
        if 0 <= idx < len(self.models):
            m = self.models[idx]
            self.cfg.model_key, self.cfg.model, self.cfg.mmproj, self.cfg.ctx = (
                m.key, m.model, m.mmproj, m.ctx)
            self.log(f"模型切换为 {m.label}")
            save_config(self.cfg)

    # ---------------------------------------------------------------- 识别
    def _hint(self) -> str:
        return ""

    def do_analyze(self) -> None:
        if not self.image_path:
            messagebox.showinfo("先选图", "点「打开图片」选一张图。")
            return

        def work():
            self.cfg.real_width = self._width_value()
            self.cfg.backend = find_backend()
            self.cfg.acad = find_acad()
            self.server = Server(self.cfg, log=self.log)
            self.log("启动/复用本地视觉模型…")
            self.server.start()
            self.log(f"开始识别：{os.path.basename(self.image_path)}")
            t0 = time.time()
            plan = analyze_image(self.cfg, self.image_path, log=self.log,
                                 kb="auto" if self.var_kb_auto.get() else "")
            if self._width_value() > 0:
                to_drawing(plan, self._width_value())
            plan.meta["units"] = self.var_units.get()
            self.plan = plan
            self.log(f"识别完成：{summary_line(plan)}（{time.time() - t0:.1f}s）")

        self._async(work, "识别完成", on_done=self._refresh_all)

    def _width_value(self) -> float:
        try:
            return max(0.0, float(self.var_width.get().strip() or 0))
        except ValueError:
            return 0.0

    # -------------------------------------------------------------- 步骤编辑
    def _refresh_all(self) -> None:
        self._refresh_tree()
        self._refresh_cmd()
        self._refresh_json()
        if self.plan:
            self.status(summary_line(self.plan))
            if self.plan.notes:
                self.log("需要人工补的：" + "；".join(self.plan.notes[:6]))

    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if not self.plan:
            return
        for s in self.plan.steps:
            self.tree.insert("", "end", iid=str(s.id),
                             values=(s.id, s.label(), s.layer,
                                     (s.brief() + "  " + s.desc).strip()))

    def _refresh_cmd(self) -> None:
        self.txt_cmd.delete("1.0", "end")
        if not self.plan:
            return
        units = self.var_units.get()
        for i, layer, line in S.preview(self.plan, units):
            self.txt_cmd.insert("end", f"{i:>3} [{layer}] {line}\n")
        self.txt_cmd.insert("end", "\n— 保存 —\n")
        for line in S.save_lines(os.path.join(OUT_DIR, "出图.dwg"),
                                 self.var_fmt.get(), self.plan.title):
            self.txt_cmd.insert("end", line + "\n")

    def _refresh_json(self) -> None:
        self.txt_json.delete("1.0", "end")
        if self.plan:
            self.txt_json.insert("1.0", json.dumps(self.plan.to_dict(), ensure_ascii=False, indent=2))

    def _selected_index(self) -> int:
        sel = self.tree.selection()
        if not sel or not self.plan:
            return -1
        try:
            return int(sel[0]) - 1
        except ValueError:
            return -1

    def _move(self, delta: int) -> None:
        if not self.plan:
            return
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0]) - 1
        j = i + delta
        if 0 <= j < len(self.plan.steps):
            steps = self.plan.steps
            steps[i], steps[j] = steps[j], steps[i]
            for k, s in enumerate(steps, 1):
                s.id = k
            self._refresh_all()
            self.tree.selection_set(str(j + 1))

    def _delete(self) -> None:
        if not self.plan:
            return
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0]) - 1
        if 0 <= i < len(self.plan.steps):
            self.plan.steps.pop(i)
            for k, s in enumerate(self.plan.steps, 1):
                s.id = k
            self._refresh_all()
            self.log(f"删除第 {i + 1} 步")

    def apply_json(self) -> None:
        raw = self.txt_json.get("1.0", "end").strip()
        try:
            plan = Plan.from_dict(json.loads(raw))
            normalize(plan)
        except Exception as e:
            messagebox.showerror("JSON 有错", str(e))
            return
        if self._width_value() > 0:
            to_drawing(plan, self._width_value())
        self.plan = plan
        self._refresh_all()
        self.log("已应用手工修改的步骤")

    def save_steps(self) -> None:
        if not self.plan:
            return
        path = filedialog.asksaveasfilename(
            title="保存步骤 JSON", defaultextension=".json",
            initialfile=(os.path.splitext(os.path.basename(self.image_path))[0] or "步骤") + ".steps.json",
            filetypes=[("步骤 JSON", "*.json")])
        if not path:
            return
        self.plan.save(path)
        md = os.path.splitext(path)[0] + ".md"
        with open(md, "w", encoding="utf-8") as f:
            f.write(to_markdown(self.plan, self.var_units.get()))
        self.log(f"已保存 {path} 与 {os.path.basename(md)}")

    def load_steps(self) -> None:
        path = filedialog.askopenfilename(title="载入步骤 JSON", filetypes=[("步骤 JSON", "*.json")])
        if not path:
            return
        try:
            self.plan = Plan.load(path)
            if not self.plan.meta.get("converted") and self._width_value() > 0:
                to_drawing(self.plan, self._width_value())
        except Exception as e:
            messagebox.showerror("读不了", str(e))
            return
        self._refresh_all()
        self.log(f"已载入 {path}")

    # -------------------------------------------------------------- 出图
    def do_export_script(self) -> None:
        if not self.plan:
            messagebox.showinfo("还没有步骤", "先识别一张图，或载入步骤 JSON。")
            return
        base = os.path.splitext(os.path.basename(self.image_path or "drawing"))[0] or "drawing"
        path = filedialog.asksaveasfilename(
            title="另存 AutoCAD 脚本", defaultextension=".scr", initialfile=base + ".scr",
            filetypes=[("AutoCAD 脚本", "*.scr")])
        if not path:
            return
        fmt = self.var_fmt.get()
        plan = self.plan
        if not plan.meta.get("converted"):
            to_drawing(plan, self._width_value())
        target = os.path.splitext(path)[0] + "." + fmt
        S.write_scr(plan, path, target, fmt, self.var_units.get())
        plan.save(os.path.splitext(path)[0] + ".steps.json")
        self.log(f"已生成 {path}（脚本里最后会存成 {os.path.basename(target)}）")
        messagebox.showinfo("脚本已生成",
                            f"{path}\n\n两种用法：\n"
                            f"1. 本软件点「执行出图」自动跑；\n"
                            f"2. 在 AutoCAD 里输入 SCRIPT 命令选这个 .scr。")

    def do_execute(self) -> None:
        if not self.plan:
            messagebox.showinfo("还没有步骤", "先识别一张图，或载入步骤 JSON。")
            return
        fmt = self.var_fmt.get()
        base = os.path.splitext(os.path.basename(self.image_path or "drawing"))[0] or "drawing"
        path = filedialog.asksaveasfilename(
            title="保存为", defaultextension="." + fmt, initialfile=base + "." + fmt,
            filetypes=[(fmt.upper(), "*." + fmt)])
        if not path:
            return
        plan = self.plan
        if not plan.meta.get("converted"):
            to_drawing(plan, self._width_value())
        cfg = self.cfg
        cfg.acad = find_acad()
        cfg.backend = find_backend()
        engine = next((k for k, v in ENGINE_CHOICES if v == self.var_engine.get()), "core")
        units = self.var_units.get()
        cfg.real_width = self._width_value()
        cfg.units = units
        cfg.engine = engine
        # 选"打开 AutoCAD 窗口"时把窗口留着，方便看着画完
        cfg.keep_acad_open = engine == "gui"
        save_config(cfg)

        def work():
            self.log(f"开始出图：{os.path.basename(path)}（{engine} 通道，{fmt.upper()}）")
            res = X.execute(plan, path, fmt=fmt, units=units, cfg=cfg,
                            engine=engine, verify=True, log=self.log)
            if not res.ok:
                raise RuntimeError(res.error)
            self.log(f"完成：{res.path}")
            self._last_output = res.path

        self._async(work, "出图完成", on_done=lambda: self._after_execute(path))

    def _after_execute(self, path: str) -> None:
        out = getattr(self, "_last_output", path)
        if os.path.exists(out):
            if messagebox.askyesno("完成", f"{out}\n\n现在打开所在文件夹吗？"):
                try:
                    os.startfile(os.path.dirname(out))
                except Exception:
                    pass
            else:
                self.status("完成：" + os.path.basename(out))


def main(image: str = "") -> None:
    app = App(image)
    app.mainloop()


if __name__ == "__main__":
    main()



