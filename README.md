# 图片 → AutoCAD 操作步骤 → 自动出图（img2acd）

把一张图纸图片，变成**一份能照着做的 AutoCAD 操作步骤清单**，再变成**真的 DWG / DWT 文件**。

- 看图的是本机的视觉大模型（Qwen3-VL-8B 或 Gemma-4-12B，GGUF 跑在 llama.cpp 上，不上传任何图）；
- 出图的是本机的 **AutoCAD 内核**（accoreconsole）或**AutoCAD 本体**（`acad.exe /b` 脚本）；
- 中间产物是一份可读可改的 JSON 步骤计划 + `.scr` 脚本，你随时能接手改。

![界面](docs/gui.png)

左边是原图，右边是识别出的步骤计划被 AutoCAD 真实画出来的样子：

![对比](docs/compare.png)

> 这是一张**三视图机械图**（最难的场景）。8B 模型给的是结构与比例的近似，不是抄图 —— 细节要靠人工补，见文末「边界」。

---

## 一句话说清两件事

| 你要的 | 它给的 |
| --- | --- |
| 把图片转成 ACD 操作步骤的软件 | 图形界面 + 命令行，图片进 → 步骤表/命令序列/JSON 出 |
| 自动执行脚本，输入 ACD 产出 DWG/DWT | `img2acd run` 或点「③ 执行出图」，AutoCAD 照着步骤画完并存盘 |

---

## 想做 3D 版？

2D 这条线已经跑通；要做「图纸 → 3D 实体」的同类型版本，先看 [3D版-蒸馏与交接.md](./3D版-蒸馏与交接.md)
（含 AutoCAD 3D 命令的实测结论与两个静默坑），并用 `python tools/probe3d.py` 快速验证内核能力。

## 先看操作方法

按"我要干什么"组织的操作步骤在 [操作方法.md](./操作方法.md)：PDF 还原 / 图片识别 / 插图框 / 查规范，
每种都写了「点哪个按钮、文件落在哪、出问题怎么办」。

## 快速开始

双击 **`启动.bat`**（自动找 Python、缺依赖会装、先跑一遍自检），然后：

1. **① 打开图片** —— 选一张 png/jpg/扫描件/手机拍照；
2. **② 识别成步骤** —— 首次会花 20~40 秒拉起本地视觉模型，识别本身约 30~60 秒；
3. 看右侧「操作步骤」表，不满意就上移/下移/删除，或到「步骤 JSON」里直接改数值再点**应用修改**；
4. **③ 执行出图** —— 选保存位置，选 `dwg` 或 `dwt`，出图。

命令行同样能做全套：

```bat
:: 自检：模型 / 推理后端 / AutoCAD 有没有就位
python -m img2acd.cli doctor

:: 只出步骤（JSON + 一份 Markdown 操作清单）
python -m img2acd.cli steps samples\支座图纸.png --width 420

:: 步骤 JSON → 出 DWG（带 AUDIT 复核）
python -m img2acd.cli run out\支座图纸.steps.json -o 支座.dwg --verify

:: 一把过：图片进，DWG 出
python -m img2acd.cli all samples\支座图纸.png --width 420 --fmt dwt

:: 整目录批量
python -m img2acd.cli all D:\图纸 -o D:\图纸\cad --fmt dwg
```

---

## 它到底怎么"转"的

```
图片 ──► 叠 0~1000 坐标网格 ──► Qwen3-VL（llama-server + mmproj）
                                     │
                                     ▼
                        步骤 JSON（图层 + 逐步命令 + 说明 + 人工补充项）
                                     │
                    ┌────────────────┴────────────────┐
                    ▼                                 ▼
            步骤清单 Markdown                  .scr 脚本（GBK）
            （给人看，能贴进工艺文件）                  │
                                                      ▼
                                accoreconsole / acad.exe /b 执行
                                                      │
                                                      ▼
                                              DWG / DWT + AUDIT 复核
```

**为什么给图叠网格**：视觉模型直接报像素坐标很不准。把图缩到长边 1400 内后叠一层 0~1000 的网格并标刻度，模型就能"读"出坐标，比空口估算稳得多。

**为什么步骤是命令而不是直接矢量化**：直接描边（另一个工具 `img2dwg` 干的事）给你一堆多段线，改不了、也没法解释；给成"第 3 步画外轮廓矩形，第 5 步画 R20 圆"，才能审、能改、能教人、能复现。

### 复杂图纸：自动切到「分区识别」

一次问完整张三视图，模型很容易写到上下文上限被截断。所以流程是：

```
整图识别 ──成功──► 用这份计划
   │
   └─被截断─► 先问「这张图有几个视图、各在哪块」
                └─► 按区块裁图、放大、逐块识别（每块只需 8~22 步）
                      └─► 把各块的 0~1000 坐标按区块位置换算回全局坐标，合并
```

实测一张支座三视图：整图识别两次都截断 → 自动识别出「主视图 / 俯视图 / 左视图」三块 → 前两块各出 32 / 23 步 → 合并 55 步 → 出图 55 个实体、3 个图层、AUDIT 0 错误。分区识别不但解决了截断，比整图识别的结果也更贴原图（因为模型只看一小块）。

---

## 三种出图通道

| 通道 | 命令 | 特点 | 什么时候用 |
| --- | --- | --- | --- |
| **后台内核**（默认） | `--engine core` | 不弹界面，`accoreconsole` 直接算，一步约 3~15 秒 | 批量、无人值守 |
| **打开 AutoCAD** | `--engine gui` | 真的开 AutoCAD 窗口，`/b` 脚本喂进去，跑完退出（界面里可选保留窗口） | 想看着它画、或要模板/打印样式生效 |
| **COM 驱动** | `--engine com` | 进程内调 AutoCAD COM，逐条 `SendCommand` | 需要跟已开着的 AutoCAD 交互；本机实测会被 CAD 的启动对话框挡住，标记为实验 |

三者都先写进 ASCII 临时目录再搬到目标路径 —— 因为 `.scr` 按 GBK 写，中文路径直接写脚本会乱码。

---

## 已知的坑（都已在代码里绕过）

这些都是实测撞出来的，不是猜的：

1. **空行=回车，会重复上一条命令**。所以脚本里只有 `LINE` / `PLINE` / `-LAYER` 这类需要回车结束的命令才带空行，`CIRCLE` 后面跟空行会让 AutoCAD 再问一次圆心，后面整条命令流全错位。
2. **带 `/i` 样板开图时，`QSAVE` 不会追问文件名**，会直接存回样板。所以 DWG 统一走 `SAVEAS 2018 <路径>`。
3. **DWT 保存要连答三问**：`SAVEAS` → `_T`（样板）→ 路径 → `_M`（公制）→ 样板说明。少一个答复，accoreconsole 就卡在那儿等输入，进程不退出。
4. **图元画在"当前图层"上**，不是 `layer` 字段上。所以每个步骤前都要 `CLAYER` 切一次当前层（第一版忘了，18 个实体全落在最后那个图层）。
5. **中文要靠 GBK**：`.scr` 用 UTF-8 写，中文图层名会变成"图层名无效"。
6. **8G 显存别贪上下文**：`-c 12288` 会让 KV cache 溢出到内存，一次推理从 40 秒变十几分钟；`-c 8192 -fa on` 正常。
7. **`--image-min-tokens 1024` 是 Qwen-VL 的硬要求**，低于它坐标定位会偏。

---

## 步骤 JSON 长什么样

```json
{
  "version": 1,
  "title": "带孔平板",
  "category": "机械零件图",
  "layers": [{"name": "OUTLINE", "color": 7}, {"name": "CENTER", "color": 1}],
  "steps": [
    {"id": 1, "op": "line", "layer": "CENTER", "points": [[150,500],[850,500]], "desc": "画水平中心线"},
    {"id": 2, "op": "rect", "layer": "OUTLINE", "corner": [150,300], "corner2": [850,700], "desc": "外轮廓"},
    {"id": 3, "op": "circle", "layer": "OUTLINE", "center": [500,500], "radius": 100, "desc": "中心孔"},
    {"id": 4, "op": "arc", "layer": "OUTLINE", "center": [500,500], "radius": 160, "start": 200, "end": 340},
    {"id": 5, "op": "text", "layer": "TEXT", "text": "平板", "at": [150,880], "height": 6, "rotation": 0},
    {"id": 6, "op": "dim", "layer": "DIM", "kind": "linear", "p1": [150,300], "p2": [850,300], "at": [500,250]}
  ],
  "notes": ["圆孔需要 Φ200 直径标注，命令行画完用 DIMDIAMETER 补"]
}
```

- 支持的 `op` 只有七种：`line` `polyline` `circle` `arc` `rect` `text` `dim`。
- 坐标默认在 **0~1000 网格**内（原点左上、y 向下）；给了 `--width` 就按图纸真宽换算，并把 y 翻成 CAD 向上。
- 模型画不出来的（剖面线、螺纹符号、表面粗糙度）不硬塞，落到 `notes` 里让你补 —— 这比给一条跑不通的命令有用。

---

## 参数怎么调

| 参数 | 说明 |
| --- | --- |
| **幅宽** | 图纸真实宽度（毫米）。填了它，出的图就是真实尺寸；不填按 1000 单位宽，进 CAD 再 `SCALE` |
| **单位** | mm/cm/m/in，写进 `INSUNITS` |
| **格式** | `dwg` 或 `dwt`（样板） |
| **出图通道** | 见上表 |
| **模型** | Qwen3-VL-8B（默认，看图更准）或 Gemma-4-12B（显存要求更高） |

`--hint` 可以给模型补背景，例如：`--hint "这是支座的三个视图，先主视图后俯视图"`。

---

## 自检与常见问题

```bat
python -m img2acd.cli doctor
```

**模型服务起不来？**
日志在 `%TEMP%\img2acd-server.log`。最常见是找不到 `llama-server.exe` 或 CUDA 运行库 —— 本工具会自动去 LM Studio 的 `extensions\backends` 里找，并把 CUDA vendor 目录加进 DLL 搜索路径（不设 PATH 会报 0xC0000135）。

**识别出来步骤很粗？**
先确认图够清楚（扫描件、翻拍会明显变差）；给 `--hint` 说明是什么图；把幅宽填上，比例对了坐标才有意义。

**出图失败 / 提示没产出文件？**
看界面「运行日志」。多半是步骤里有退化图形（零长线、半径 0），这种在解析阶段就被丢掉并记在「自动修正记录」里了。同一图层上几何完全重复的步骤也会被自动去重。

**同一张图两次结果不一样？**
模型有随机性（temperature 0.2），复杂图尤其明显。想要更稳：一条命令多跑几次留最好的那份，或把幅宽填上再跑。

**大图很慢？**
长边超过 1400 会先缩到 1400，这是速度和精度的折中；要抠细节可以调 `config.json` 里的 `image_max_side`。

**想确认出的图对不对？**
`--verify` 会用 AutoCAD 的 `AUDIT` 加 AutoLISP 统计，回报实体数、实体类型、图层、包围盒、错误数。例如：

```
复核：实体 18 个（CIRCLE,CIRCLE,DIMENSION×3,LINE×10,RECT...）；图层 CENTER,DIM,OUTLINE,TEXT；AUDIT 0 个错误
```

---

## 目录结构

```
img2acd/
├─ 启动.bat              一键启动（找 Python / 装依赖 / 自检 / 开界面）
├─ run_app.py            界面入口
├─ requirements.txt      Pillow + numpy（pywin32 仅 COM 通道需要）
├─ config.json           记住模型、幅宽、单位、通道等选择
├─ img2acd/
│  ├─ config.py          模型/推理后端/AutoCAD 探测，自检报告
│  ├─ prompt.py          提示词：图片 → 步骤 JSON 的契约与示例
│  ├─ plan.py            步骤模型、JSON 解析与清洗、坐标换算、Markdown 清单
│  ├─ script.py          步骤 → AutoCAD 命令序列 / .scr（GBK）/ 保存序列
│  ├─ execute.py         三个执行通道 + AUDIT/AutoLISP 复核
│  ├─ vlm.py             llama-server 进程管理、叠网格、发图、解析重试
│  ├─ knowledge.py       制图规范知识库：图框/标题栏/图层/特殊字符（读 kb/*.json）
│  ├─ kb/                制图规范数据（A4 图幅、标题栏 180×56、命令表、检查清单）
│  ├─ pdfcad.py          CAD 导出 PDF → DXF：矢量精确还原，坐标 100% 准
│  ├─ dxf2dwg.py         DXF → DWG（走 accoreconsole，不弹界面）
│  ├─ gui.py             tkinter 界面
│  └─ cli.py             命令行
├─ samples/              示例图（机械线稿 / 支座三视图）
├─ out/                  默认输出目录
└─ tests/                单元测试
```

## 测试

```bat
python -m unittest discover -s tests -v
```

覆盖：JSON 解析容错（代码块/尾逗号/坐标各种写法）、步骤清洗与丢步、网格→CAD 坐标换算与 y 翻转、命令序列生成（含闭合、圆弧、中文文字、图层切换）、`.scr` 的 GBK 编码、保存序列（DWG/DWT 分支）。出图链路需要 AutoCAD，测试里只在检测到 `accoreconsole` 时才跑。

## 边界

- 视觉模型给的是**估算坐标**，不是测量。图形结构（几个视图、有哪些圆、什么形状）很稳，精确到 0.1 毫米要靠幅宽 + 人工微调。
- 8B 模型看不懂"这是 Ø118 的配合孔、要留 H7 公差"这种工程语义；它画的是**看得见的轮廓**。复杂三视图会被简化成主特征，不是抄图。
- 文字会识别成真正的 `TEXT`，但手写体、极小字、竖排多半认不准 —— 认不准就不猜，宁缺勿错。
- 圆、圆弧、矩形是**真图元**；样条、椭圆、图案填充、螺纹符号、表面粗糙度走 `notes` 让人补。
- 只支持 AutoCAD（accoreconsole / acad.exe）。中望、浩辰的脚本语法接近但未验证。

## 制图规范知识库

`img2acd/kb/` 是知识库（来自 AutoCAD 机械制图课件 + 超星《工程图学基础》采集课件），分两层：

| 层 | 文件 | 作用 |
| --- | --- | --- |
| 结构化参数 | `kb/cad-standards.json` | 图幅、图框、标题栏网格、图层、命令、特殊字符、检查清单 |
| 可检索条目 | `kb/topics/*.md` | 七篇主题：图层与线型 / 文字样式 / 尺寸样式与标注 / 图框与标题栏 / 剖面线与视图表达 / 基本图形与编辑 / 技术要求与粗糙度公差 |

`knowledge.py` 读参数、出图框、转发检索；`kbsearch.py` 是检索实现
（中文二元组分词 + BM25 + 同义词扩展 + 字段加权 + 摘要抽取，零外部依赖、可解释）。

```bat
:: 命令行（推荐，参数都在 --help 里）
python -m img2acd.cli kb "标注 公差"                :: 检索专题库，看命中与摘要
python -m img2acd.cli frame --sheet A4 --dwg       :: 生成标准图框 + 标题栏
python -m img2acd.cli pdf 图纸.pdf --dwg --probe    :: PDF → DXF → DWG（矢量精确还原）

:: 生成步骤时注入知识：--kb 指定检索词（不填则拿 --hint 当检索词）
python -m img2acd.cli steps 图纸.png --kb "剖面线"
python -m img2acd.cli all samples --hint "支座三视图"
```

**界面里也有**：工具箱一行 → 「插入标准图框…」「PDF 还原…」「查制图规范…」，勾「识别时自动查规范」等价于 `--kb auto`（让模型自己判断该查哪些规范）。

**知识是怎么进模型的**（三层，代价递增）：

| 层 | 内容 | 何时注入 |
| --- | --- | --- |
| 底线规范 | `KB.brief()`：图幅/图框/标题栏/图层/字高/特殊字符 | 始终在 `prompt.CONTRACT` 里 |
| 按题检索 | `KB.topic_brief(q, k)`：BM25 命中 1~2 篇专题，每条摘要压到 120 字内 | 给了 `--kb`（或 `--hint`）时 |
| 直接出图 | `KB.frame_to_dxf()`：图框和标题栏不用模型画 | 调 `frame` 子命令时 |

`kbsearch.py` 是检索实现（中文二元组分词 + BM25 + 同义词扩展 + 字段加权 + 摘要抽取，零外部依赖、可解释）。
不检索全部专题是刻意的：整本规范塞进去只会稀释图片本身的注意力，实测反而更容易跑偏。

代码里：`KB.topic_brief(q)`（旧名 `KB.brief_for(q)` 等价）、`KB.search(q)`、`KB.brief()`。
明细见 `img2acd/kb/README.md`。

## PDF 直接还原（矢量图走这条，别用视觉模型）

扫描件/照片才适合"识别成步骤"。**CAD 导出的 PDF 里线条本身就是矢量**，可以直接搬进 CAD，
坐标 100% 准确，不需要估算：

```bat
python -m img2acd.cli pdf 图纸.pdf --dwg                 :: 默认按 1:4（1pt=1.4111mm）
python -m img2acd.cli pdf 图纸.pdf --scale 0.3771 --dwg   :: 比例不对时显式给
python -m img2acd.cli pdf 图纸.pdf --probe               :: 打印最长标注线，辅助反推比例

:: 产物统一落在 out\还原\（不是 PDF 所在目录）；--dwg 才会出 DWG
```

- 按 PDF 描边颜色分图层：黑→轮廓线、蓝→标注、绿→中心线。
- `--scale`：1pt 折合多少 mm。图上标了 1:4 就用 `1.4111`；被"缩放适配纸张"过的图纸要反推
  （量一条尺寸线的长度 ÷ 该尺寸的标注值）。
- 文字在 PDF 里已被转成轮廓线，所以尺寸数字不可编辑，但形状与原图一致。
- 实测：支座三视图 1689 个实体、输出轴 3525 个实体，肉眼与原图无差。
