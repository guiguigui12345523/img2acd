# AGENTS.md — 接手须知（img2acd / 2D 版）

> 给任何新会话 / 新 agent 的**第一份、也是唯一必读**的文件。
> 目标：**5 分钟内能改第一行代码**，不用先啃 16 KB 的 README。
> 本文件所有数字都是 **2026-12-02 在本机实跑**得到的（`unittest` 70 个用例、`cli doctor`、`cli --help`），不是从旧文档抄的。

---

## 0. 现在到什么程度

**2D 主链路是通的**：图片 → 叠坐标网格 → 本地视觉模型 → 步骤 JSON → `.scr`（GBK）→ accoreconsole → **DWG / DWT + AUDIT 复核**。

| 项 | 实测 |
|---|---|
| 单元测试 | **70 个用例 / 13.2 s / 全绿**（其中 8 个是显存闸门的打桩用例） |
| 自检 | `python -m img2acd.cli doctor` **全部 OK**：Python 3.14.8、Pillow+numpy、2 个视觉模型、llama-server、acad.exe、accoreconsole、acadiso.dwt、pywin32 |
| 能认的模型 | Qwen3-VL-8B（5900 MB，默认）/ gemma-4-12b-it（6958 MB） |
| 最难场景 | 支座三视图：整图识别两次都被截断 → 自动切**分区识别** → 合并 **55 步 / 55 实体 / 3 图层 / AUDIT 0 错误** |
| 出图通道 | `core`（默认，无人值守）/ `gui`（真开 CAD）/ `com`（实验，会被启动对话框挡住） |
| 边界 | 视觉模型给的是**估算坐标**不是测量；只支持 AutoCAD；样条/填充/螺纹/粗糙度走 `notes` 让人补 |

**一句话**：结构（几个视图、有哪些圆）很稳，**精确到 0.1 mm 要靠幅宽 + 人工微调**；矢量 PDF 走 `pdfcad` 那条路则 100% 准，别用模型。

---

## 1. 读什么、别读什么

| 想知道 | 读 |
|---|---|
| 现在能不能用、代码在哪、改哪里 | **本文件** |
| "我要干什么"怎么点（PDF 还原 / 图片识别 / 插图框 / 查规范） | `操作方法.md`（6 KB，按任务组织，含"文件落在哪"） |
| 验收怎么算过 | `REVIEW-验收清单.md`（7 KB，照着做能不能复现） |
| 做 3D 版 | `3D版-蒸馏与交接.md`（10 KB）+ `tools/probe3d.py`；**3D 项目本体在 `..\img2acd-3d\`** |
| 制图规范数据长什么样 | `img2acd/kb/README.md` |
| 安装步骤、参数含义、坑的来龙去脉 | `README.md`（16 KB，**只在装环境时读**，别通读） |
| 微调实验（已放弃） | `train/README.md` + `train/STATE.md`——**结论是 8G 卡跑不完，别重开** |

**别做的事**：不要通读 `README.md`；不要动 `dist/`（PyInstaller 打包产物，是生成物）；不要把 `out/` 里的旧产物当基准。

---

## 2. 数据流与代码锚点（行号 2026-12-02 核对）

```
图片 ──vlm.prepare_image──▶ 缩到长边 1400 + 叠 0~1000 网格 ──▶ llama-server
                                                              │
                    ┌─────────────────────────────────────────┘
                    ▼
        步骤 JSON（plan.py）─┬─▶ 清单 Markdown（给人看）
                             └─▶ .scr GBK（script.py）─▶ execute（core/gui/com）─▶ DWG/DWT + AUDIT
```

| 阶段 | 位置 |
|---|---|
| 模型/后端/AutoCAD 探测、自检 | `img2acd/config.py` — `DEFAULT_MODEL_ROOTS:19`、`LMSTUDIO_BACKENDS:26`、`class VisionModel:38`、`_pick:56`（**12K ctx 会被压到 8K**）、`discover_models:64`、`class Backend:114` |
| 提示词契约 | `img2acd/prompt.py` — `SYSTEM:5`、`CONTRACT:10`、`MULTIVIEW:66`（多视图摆放，最容易出错）、`CONTRACT_CROP:85`、`build_views_prompt:120`、`build_view_steps_prompt:134`、`build_user_prompt:153`、`build_repair_prompt:173` |
| 步骤模型 / 解析 / 坐标 | `img2acd/plan.py` — `OPS:12`（七种 op）、`STANDARD_LAYERS:13`、`GRID:21`、`class Step:32`、`class Plan:142`、`extract_json:273`（含代码块/尾逗号容错）、`salvage_steps:322`（截断抢救） |
| 步骤 → 命令 → .scr | `img2acd/script.py` — `INSUNITS:19`、`setup_lines:45`、`step_lines:65`、`plan_lines:97`、`save_lines:113`、`build_scr:124`、`write_scr:129`、`_encode_gbk:139` |
| 三个执行通道 + 复核 | `img2acd/execute.py` — `class RunResult:32`、`run_core:95`、`run_gui:187`、`_is_drawing:62`（DWG 魔数校验）、`AUDIT_ERR:28` |
| llama-server 管理 / 叠网格 / 分区识别 | `img2acd/vlm.py` — `prepare_image:59`（`max_side=1400`）、`port_open:79`（复用判定）、`class Server:172`（**拉起/复用/收尸**）、`chat:315`、`analyze_split:354`、`_remap:466`（**区块坐标换算回全局**） |
| **显存闸门** | `img2acd/vlm.py` — `FORCE_ENVS:100` / `MIN_FREE_ENVS:101`、`class VramError:104`、`gpu_memory:127`、`Server.need_mb` / `Server.check_vram`（在 `start()` 里、拉起进程之前调用） |
| 知识库参数 / 图框 | `img2acd/knowledge.py` — `load:27`、`brief:36`、`search:61`、`topic_brief:72`、`checklist:105`、`frame_entities:120` |
| 知识库检索（BM25） | `img2acd/kbsearch.py` — `SYNONYMS:27`、`_parse_topic:57`、`tokenize:94`、`expand_query:109`、`class Index:120` |
| PDF → DXF（精确还原） | `img2acd/pdfcad.py` — `PT_TO_MM:20`、`DEFAULT_SCALE:21`、`LAYER_OF_COLOR:23`（黑→轮廓/蓝→标注/绿→中心线）、`collect:56`、`convert:96`、`measure_dim_lines:149` |
| DXF → DWG | `img2acd/dxf2dwg.py` |
| CLI | `img2acd/cli.py` — `cmd_doctor:58`、`cmd_steps:91`、`cmd_run:119`、`cmd_all:140`、`cmd_serve:193`、`cmd_models:207`、`cmd_kb:232`；PDF 默认落 `out\还原\`（见 cli.py 第 259 行，**不写回 PDF 所在目录**） |
| 界面 | `img2acd/gui.py`（tkinter，707 行；工具箱在 `:133`） |

---

## 3. 环境（doctor 实测，都在位，不用装）

```
Python       C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe   （PATH 上的 python 是商店占位符，别用）
依赖         Pillow + numpy（必需）；pywin32（仅 COM 通道）；ezdxf/pymupdf（PDF 还原）；torch/peft（微调，已放弃）
视觉模型     D:\GGUF-models\models\unsloth\Qwen3-VL-8B-Instruct-GGUF\      [5900 MB，默认]
             D:\GGUF-models\models\unsloth\gemma-4-12b-it-GGUF\           [6958 MB]
llama-server C:\Users\Lenovo\.lmstudio\extensions\backends\llama.cpp-win-x86_64-nvidia-cuda12-avx2-2.84.0\llama-server.exe
AutoCAD      C:\Program Files\Autodesk\AutoCAD 2027\acad.exe + accoreconsole.exe
样板         C:\Users\Lenovo\AppData\Local\Autodesk\AutoCAD 2027\R26.0\chs\Template\acadiso.dwt
```

> ✅ **8 GB 显存只有一个坑位，所以拉起模型前有闸门**（`vlm.Server.check_vram`，与 3D 版同一套行为）：
>
> | 剩余显存 | 行为 |
> |---|---|
> | ≥ 需要量（本配置约 7.1 GB） | 放行，日志写「显存检查通过」 |
> | 需要量的 85%~100% | 放行但提示「可能变慢」，并点名占用者 |
> | < 85% | **拦下**，报错里写清三件事：谁占着 / 怎么腾 / 怎么硬来 |
>
> 拦下时的提示长这样（GUI 弹窗、CLI 打印的都是这段）：
> ```
> 显存不够，先不拉起视觉模型。
> 需要约 7120 MB（最低 6052 MB），现在只剩 600 MB（已用 7551/8151 MB）。
> 占用者：sd-webui(PID 4321, 7000 MB)
> 怎么办：① 等出图/视频跑完再识别；② 跑 D:\写个桂\_tools\释放显存.ps1 -Kill；③ 确实要硬来，设 IMG2CAD_VLM_FORCE=1。
> ```
> 环境变量（两个仓库共用同一组名字）：`IMG2CAD_VLM_FORCE=1` 硬来、`IMG2CAD_VLM_MIN_FREE_MB` 改阈值；
> 旧名 `IMG2ACD_VLM_*` 继续认。没有 `nvidia-smi` 时闸门直接放行，不会把正常流程挡死。

---

## 4. 跑法（复制即用，cwd = 仓库根）

```bat
:: 0) 自检三样：模型 / 推理后端 / AutoCAD
python -m img2acd.cli doctor

:: 1) 图片 → 步骤（JSON + Markdown），--width 是图纸真实宽度(mm)
python -m img2acd.cli steps samples\支座图纸.png --width 420

:: 2) 步骤 JSON → DWG（带 AUDIT 复核）
python -m img2acd.cli run out\支座图纸.steps.json -o 支座.dwg --verify

:: 3) 一把过：图片进，DWG 出
python -m img2acd.cli all samples\支座图纸.png --width 420 --fmt dwt

:: 4) 整目录批量
python -m img2acd.cli all D:\图纸 -o D:\图纸\cad --fmt dwg

:: 5) 不用模型的三件事
python -m img2acd.cli pdf 图纸.pdf --dwg            :: CAD 导出的 PDF → DXF → DWG（矢量精确，默认 1:4）
python -m img2acd.cli frame --sheet A4 --dwg        :: 标准图框 + 标题栏
python -m img2acd.cli kb "标注 公差"                 :: 制图规范专题检索

:: 单测（70 个，13.2 s，纯逻辑 + 闸门打桩，不依赖 AutoCAD / GPU / 模型）
python -m unittest discover -s tests -q
```

子命令全集：`doctor` `models` `set-default` `steps` `run` `all` `serve` `kb` `frame` `pdf`。
夹具：`samples\` 里有 `支座图纸.png`、`支座-原图.png` + 它的 `.steps.json` / `.steps.md`、`机械线稿.png`、`输出轴-原图.png`。

---

## 5. 七个已绕过的坑（都实测撞过，别再踩）

1. **空行 = 回车**。只有 `LINE` / `PLINE` / `-LAYER` 这类命令才带空行；`CIRCLE` 后跟空行会让它再问一次圆心，后面整条命令流错位。→ `script.py:step_lines:65`
2. **带 `/i` 样板开图时 `QSAVE` 不追问文件名**，会存回样板。所以 DWG 一律走 `SAVEAS 2018 <路径>`。→ `script.py:save_lines:113`
3. **DWT 要连答三问**：`SAVEAS` → `_T` → 路径 → `_M` → 样板说明。少一个 accoreconsole 就卡着不退。→ 同上
4. **图元画在"当前图层"上**，不是 `layer` 字段上。每步前必须 `CLAYER` 切一次（第一版忘了，18 个实体全落最后那层）。→ `script.py:setup_lines:45`
5. **中文要靠 GBK**：`.scr` 用 UTF-8 写，中文图层名会变成"图层名无效"。→ `script.py:_encode_gbk:139`
6. **8G 显存别贪上下文**：`-c 12288` 会让 KV cache 溢出到内存，一次推理从 40 秒变十几分钟；`-c 8192 -fa on` 正常。→ `config.py:_pick:56` 已经自动压到 8K
7. **`.scr` 先写 ASCII 临时目录再搬到目标路径**，否则中文路径直接写脚本会乱码。→ `execute.py:_free_tempdir:70` + `_publish:76`

### ⚠️ 一处文档与代码打架（没人拍板）

`README.md` 第 7 条坑写「`--image-min-tokens 1024` 是 Qwen-VL 的硬要求，低于它会偏」，
但**代码里是 512**（`vlm.py:128`，3D 版同）。两边只有一边对：

- 现状是 512 且能正常跑（这次 doctor / 单测都没问题）；
- 但"精度是否因此下降"**没验证过**。

要动之前先做对照实验（同一张图，512 vs 1024，比识别出的坐标误差），别凭文档改代码。

---

## 6. 口径（改代码前必须知道）

| 项 | 定值 | 在哪 |
|---|---|---|
| 步骤 op | **只有七种**：`line` `polyline` `circle` `arc` `rect` `text` `dim` | `plan.py:OPS:12` |
| 坐标 | 默认 **0~1000 网格**，原点左上、y 向下；给 `--width` 就按真实宽度换算并翻成 CAD 向上 | `plan.py:GRID:21` |
| 出图通道 | `core`（默认）/ `gui` / `com`（实验） | `execute.py` |
| 产物落点 | PDF 还原固定 `out\还原\`；其余按 `-o` | `cli.py` 第 259 行 |
| 画不出来的 | 剖面线、螺纹、粗糙度、样条 → 进 `notes` 让人补，**不硬塞命令** | `plan.py:Plan.notes` |
| 知识注入 | 三层：`brief()` 常在 / `topic_brief()` 按题检索 / `frame_to_dxf()` 直接出图框 | `knowledge.py` |

---

## 7. 改动守则

1. **先跑基线**：`python -m unittest discover -s tests -q` 必须 70 全绿，再动手。
2. **改 `script.py` 之后，至少人工看一遍生成的 `.scr`**——命令顺序错了 AutoCAD 不会报错，只会静态画歪。
3. **改 `plan.py` 的坐标换算**要同时跑 `tests/test_core.py` 里 y 翻转与网格换算的用例。
4. **别改 `pdfcad.DEFAULT_SCALE`**（1 pt = 1.4111 mm，即 1:4）——历史产物全是这个口径。
5. **新增能力先想清楚它属于哪一层**：矢量精确（`pdfcad`）＞ 规则（`plan` 的几何计算）＞ 视觉模型（`vlm`）。能用前两层就别让模型猜。
6. **产物必须校验**：`accoreconsole` 会"成功退出但什么都没写"，`execute._is_drawing:62` 用 DWG 魔数兜底；写新通道照抄。
7. 本仓库是 git 仓库（`origin = git@github.com:guiguigui12345523/img2acd.git`），**提交前 `git status` 看一遍有没有把 `out/`、`dist/` 带进去**。

---

## 8. 可直接粘贴的开场白（给新会话）

```
仓库 D:\写个桂\img2acd（2D 版：图片/PDF → AutoCAD 操作步骤 → DWG/DWT）。
先读根目录 AGENTS.md，再按需查 操作方法.md / REVIEW-验收清单.md。README 只在装环境时读，别通读。
现状（2026-12-02 实测）：70 个单测全绿（13.2 s），doctor 全项 OK，支座三视图分区识别 55 步 / AUDIT 0 错误。
任务：<要改的东西>。
验收：python -m unittest discover -s tests -q      ← 70 个必须仍全绿
      python -m img2acd.cli all samples\支座图纸.png -o out\t --width 420   ← 产物要真的落地
注意：8G 显存只有一个坑位。拉起视觉模型前有显存闸门（check_vram），不够会拦下并给出三步处置；
      改 script.py 后必须人工看一遍 .scr；产物一律用魔数/大小校验，别信退出码。
```

---

_本文件由 2026-12-02 的文档整理产出；数字取自当日实跑。3D 版对应文件：`..\img2acd-3d\AGENTS.md`。_
