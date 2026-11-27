# 训练可行性：先量出问题，再决定训不训

这一轮没有停留在"能不能训"，而是先给现有模型打了个分，再判断训练能解决什么。

## 一、同一套指标下的三个结果

评测集：`train/data/`（程序生成的 9 张参数化零件图，标签是生成时的精确坐标，见 `gen.py`）。
指标：把预测与标准答案都归一化到同一坐标空间后逐图元配对（容差 = 图幅 2.8%）。

| 方案 | 结构吻合（实体数量） | 几何命中（精确率 / 召回率） |
| --- | --- | --- |
| Qwen3-VL-8B 零样本 | **92.7%** | **0% / 0%** |
| Qwen3-VL-8B + 2 个示例（few-shot） | 92.7% | 0% / 0% |
| 直接从像素矢量化（`img2acd/vector.py`） | — | 14.7% / **42.5%** |

**读法**：模型完全知道"这图里有一个矩形、两个圆、两条中心线"（数量几乎全对），
但报出来的坐标和真值差得很远（矩形被画扁了 3 倍多）。few-shot 加示例**一点没帮上**。

这就是"该不该训练"的判据：
- 失败是**系统性**的（不是随机的），说明这是一个可以学的映射；
- 但这不是"提示词问题"，加例子没用，只能靠权重更新或换方法。

## 二、本机训练可行性（实测）

| 项 | 实测结果 | 影响 |
| --- | --- | --- |
| 显卡 | RTX 5060 Laptop，**8 GB**，compute cap 12.0（Blackwell） | 8B 的 QLoRA 很勉强，4B 可行 |
| Python | 3.14.8，无 torch | 需要装 torch cu128（约 2.5 GB） |
| huggingface.co | **超时（被墙）** | 用 `HF_ENDPOINT=https://hf-mirror.com` |
| hf-mirror.com | 200 OK | 可下模型 |
| PyTorch cu128 索引 | 可达 | 可装 |
| AutoCAD 出图 | `-PLOT` 在 core console 里**不落盘** | 合成数据改走自带渲染器（已实现） |

## 三、数据工厂（已建成）

`train/gen.py` —— 参数化零件图（平板 / 法兰 / 支架），一键生成「图片 + 精确步骤标签」：

```bat
python train\gen.py train\dataset 120     :: 120 份，约 3 秒
```

- 图是 CAD 截图风格（白底、蓝/黑细线、红中心线、图框、右下标题栏）；
- 标签坐标 100% 正确（不是模型标的，是画的时候就知道）；
- 想扩到上千份只要改数字，`plate` / `flange` / `bracket` 三个家族已经在 `FAMILIES` 里，加新家族写个函数即可。

## 四、三条路，成本和预期不一样

| 路线 | 成本 | 预期 | 适合 |
| --- | --- | --- | --- |
| **A. 本地微调 4B** | 下模型约 8 GB（~20 分钟）+ 训练 30~60 分钟 | 能学会这套 JSON 与大致坐标；精度提升要到评测里看，别指望超过 8B 的语义理解 | 先验证"训练这条路通不通" |
| **B. 云上微调 8B** | 租 24 GB 卡 2~3 小时 | 明显好于 A，是真正能上生产的做法 | 要交付可用模型 |
| **C. 不训练，几何优先** | 0 下载，已可跑 | 坐标是算出来的（精确），但图元会碎、图层/文字/标注仍要人 | 今天就要能用 |

## 五、训练脚本（已写好，未跑）

```bat
set HF_ENDPOINT=https://hf-mirror.com
python train\qlora.py --model Qwen/Qwen3-VL-4B-Instruct --data train\dataset --epochs 2
python train\qlora.py --model Qwen/Qwen3-VL-4B-Instruct --samples 8 --epochs 1   :: 冒烟测试
```

要点：4bit nf4 + LoRA(r=16) + gradient checkpointing + paged_adamw_8bit，
prompt 段 `-100` 不参与 loss，`min_pixels/max_pixels` 控制图像 token 数（8 GB 下必须压）。
产物是适配器（几百 MB），可再用 llama.cpp 合并导出 GGUF。

**说明**：本机还没装 torch 与权重，所以这段脚本**尚未实际跑通**；
装完依赖后第一步建议先跑 `--samples 8 --epochs 1` 确认能过，再上全量。

## 六、评什么、怎么算过

```bat
python train\eval.py 0 6    :: 零样本
python train\eval.py 2 4    :: 2 个示例的 few-shot
```

输出 `eval-shots{0,2}.json`。判据：
- **几何命中率**是主指标（现在 0%）；
- 结构吻合度是辅指标（现在 92.7%，训练后不能掉）；
- 训练有效的标准：几何命中率显著 > 0，且结构吻合度不低于 90%。
