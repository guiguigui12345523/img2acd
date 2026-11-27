# 验收清单（给验收的人用）

> 状态：**全部自动化测试通过（62 个）**，GUI 已实际启动截图核对，两条主链路各有真实产物。
> 验收不求"看代码"，求"照着做能不能复现"。

## 环境前提

| 项 | 要求 | 怎么确认 |
| --- | --- | --- |
| Python | 3.14（`C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe`） | 下面的命令都用这个解释器 |
| 依赖 | torch/transformers/peft 已装（微调用）；ezdxf / pymupdf / python-pptx（本工具新增能力用） | `python -m img2acd.cli doctor` |
| 视觉模型 | 至少一个 GGUF + 同目录 mmproj | `python -m img2acd.cli models` |
| AutoCAD | 2027（accoreconsole） | `doctor` 里「内核控制台」一行 |

> 注意：PATH 上的 `python` 是微软商店占位符，会报「Python was not found」。请用完整路径或 `py`。

## 一、回归测试（2 分钟）

```bat
cd /d D:\写个桂\img2acd
"C:\Users\Lenovo\AppData\Local\Programs\Python\Python314\python.exe" -m unittest discover -s tests
```

**期望**：`Ran 62 tests` + `OK`。里面覆盖：JSON 容错、坐标换算、`.scr` 编码、出图序列、
知识库检索质量、检索注入、图框生成、CLI 子命令存在性。

## 二、不需要模型的三件事（各 10 秒）

```bat
:: 1) 知识库检索
python -m img2acd.cli kb "公差" -k 2
```
期望：命中「尺寸样式与标注」「技术要求与表面粗糙度、形位公差」，带来源行。

```bat
:: 2) 出标准图框（A4 297×210，内框偏移 10，标题栏 180×56 贴右下）
python -m img2acd.cli frame --sheet A4 --dwg
```
期望：`out\A4-图框.dxf` + `out\A4-图框.dwg`；DXF 里 40 个图元、范围正好 297×210。

```bat
:: 3) CAD 导出的 PDF 精确还原
python -m img2acd.cli pdf "C:\Users\Lenovo\Downloads\零件图-支座.pdf" --probe --dwg
```
期望：`实体 1689`、`图幅 1107.8×759.8mm`、`1pt=1.4111mm`；`--probe` 打印 `316.1 316.1 316.1 232.0 …`。
产物位置：`out\还原\零件图-支座.dxf` 与 `.dwg`（**不再写回 PDF 所在目录**，这是验收反馈后改的）。

## 三、主链路（需要模型，1~3 分钟）

```bat
:: 图片 → 步骤，带知识库注入（--kb auto 让模型自己判断该查哪些规范）
python -m img2acd.cli steps samples\机械线稿.png --kb auto -o out\auto-demo.steps.json --md out\auto-demo.md
```
期望日志里出现：`模型自查规范：<关键词>` → `注入制图知识` → 步骤 JSON 与清单落盘。

```bat
:: 步骤 → DWG（走 accoreconsole，不弹 AutoCAD 界面）
python -m img2acd.cli run out\auto-demo.steps.json -o out\auto-demo.dwg
```
期望：生成 `out\auto-demo.dwg`，日志里 `内核执行：accoreconsole.exe /s draw.scr`。

## 四、界面（30 秒）

```bat
python -m img2acd.gui
```
对照检查：

- 第一行：① 打开图片 / ② 识别成步骤 / 生成脚本 / ③ 执行出图
- 第二行：模型 / 幅宽 / 格式 / 出图通道
- **第三行（本次新增）**：工具箱 → 插入标准图框… / PDF 还原… / 查制图规范… / ☐ 识别时自动查规范
- 点「插入标准图框…」→ 输 A4 → 输图名 → 日志页出现「图框已生成」「DWG：…」
- 点「查制图规范…」→ 输「公差」→ 日志页出现命中条目与来源

## 五、知识库内容核对（抽查 3 条，对着课件看）

课件原文位置：`D:\写个桂\_采集\超星-工程制图\第10章\`（`4.1`/`4.2`/`4.3` 三份 pptx 已抽成
`D:\写个桂\_采集\_text\pptx-*.txt`）。

| 知识库里的说法 | 课件原文 | 位置 |
| --- | --- | --- |
| 外框 297×210 细实线；内框各边偏移 10，粗实线 | 「绘制外框，细实线，297 mm X 210 mm」「绘制内框，粗实线，各边偏移10 mm」 | 4.1 第 3 页 |
| 标题栏外框粗、内线细；可用 TABLE/TABLESTYLE | 「标题栏外框用粗实线，内线用细实线」「标题栏也可用表格命令绘制」 | 4.1 第 4~7 页 |
| 超出尺寸线 2、起点偏移量 3、前缀 %%c、后缀 h6、上/下偏差 0.02/0.01 | 「超出尺寸线为2时」「起点偏移量为3时」「前缀输入 %%c」「上偏差 0.02，下偏差 0.01」 | 4.2 第 6、16、20 页 |
| 剖面线 BHATCH、角度 0/90、比例 1/4、关联、孤岛样式、HATCHEDIT | 「角度为0/90」「比例为1/4」「关联」「孤岛显示样式」「HATCHEDIT」 | 4.3 第 2~7 页 |

对应文件：`img2acd/kb/cad-standards.json`、`img2acd/kb/topics/01~07-*.md`。

## 六、已知边界（别当 bug 报）

1. **扫描件/手机照片**没有矢量可提，只能走视觉模型，坐标是估算（结构对、尺寸不准）。
2. **PDF 还原的图纸比例判不出来时**要手动给 `--scale`；`--probe` 会给候选长度帮你反推。
3. **PDF 里的文字已被转成轮廓线**，还原出来不能当文字改，形状一致。
4. **视频教程本体没下载**（采集阶段只登记了播放器地址），知识库不含视频。
5. 微调（4B QLoRA）在 8G 显存上没跑完，`train/STATE.md` 有进度和判据；豆包云电脑无 GPU，训练在云端不成立。
6. 界面是 tkinter，高 DPI 下按 1.0/1.25/1.75 缩放做过适配，但没在 4K+200% 的机器上验过。
7. **同一张图的输出长度会波动**：机械线稿连跑三次得到 6559 / 6387 / 1132 字符，前两次被 `max_tokens` 截断后自动回退到分区识别。这是 8B 模型自身的长短不稳定，不是 bug；急的话把 `--hint` 写细一点（如"只画主视图"）能显著缩短输出。
8. `--kb auto` 会多一次小请求（约 1~2 秒、最多 80 token 输出）用来判断该查哪些规范；不想付这个代价就手动给关键词。

## 七、这轮改了什么（对着 diff 看）

| 文件 | 改动 |
| --- | --- |
| `img2acd/knowledge.py` | 新增 `topic_brief()`（检索结果拼成提示词段落）；`brief_for()` 保留为别名 |
| `img2acd/kbsearch.py` | 修 `snippet()` 把「纯标题段」当摘要的 bug |
| `img2acd/prompt.py` | `build_user_prompt` / `build_view_steps_prompt` 支持 `kb=` 注入 |
| `img2acd/vlm.py` | `kb` 贯穿整图与分区两条路径；新增 `suggest_kb_query()`（`--kb auto`） |
| `img2acd/pdfcad.py` | 重构成 `convert()` API，新增 `measure_dim_lines()` |
| `img2acd/cli.py` | 新增 `kb` / `frame` / `pdf` 子命令、`--kb` 参数 |
| `img2acd/gui.py` | 新增「工具箱」三按钮 + 自动查规范勾选 |
| `img2acd/kb/topics/05-*.md` | 按课件补齐 关联 / 孤岛显示样式 / HATCHEDIT / SPLINE |
| `tests/test_kb_wiring.py` | 新增 15 个测试，锁住检索注入、摘要质量、auto 回包解析、CLI 命令面 |
| `README.md`、`img2acd/kb/README.md` | 同步用法与设计说明 |
