# 训练进度（STATE）— 供定时任务续跑

最后更新：2026-11-27 02:06（凌晨暂停，10:00 续跑）

## 现在到哪一步了

| 项 | 状态 |
| --- | --- |
| torch 2.11.0+cu128 | ✅ 已装，`torch.cuda.is_available()` 为 True（RTX 5060 / sm_120） |
| transformers 5.24.1 / peft 0.22.0 / accelerate 1.16.0 / datasets / bitsandbytes 0.50.2 | ✅ 已装（清华源） |
| Qwen3-VL-4B 权重 | ✅ 已下到 `D:\models\ms\Qwen3-VL-4B-Instruct`（两个分片 4737MB + 3727MB，与仓库一致） |
| 4bit 加载 | ✅ 13.8s 装进显存，占用 **2.91 GB** |
| 数据工厂 | ✅ `train/gen.py` 已生成 120 份到 `train/dataset`（3.2 秒/120 张） |
| 评测脚本 | ✅ `train/eval.py`（llama.cpp 通道）、`train/eval_hf.py`（transformers 通道） |
| 冒烟训练（8 条 × 1 epoch） | ⚠️ **跑起来了但没走完**：GPU 100%、显存 7.79G，停在首个 logging step 之前被暂停 |
| 全量训练（120 条 × 2 epoch） | ⏳ 未开始 |
| 适配器评测对比 | ⏳ 未开始 |

## 昨晚量出来的基线（写报告要引用）

| 方案 | 结构吻合（实体数量） | 几何命中（精确率 / 召回率） |
| --- | --- | --- |
| Qwen3-VL-8B 零样本 | 92.7% | 0% / 0% |
| 8B + 2 个 few-shot 示例 | 92.7% | 0% / 0% |
| 像素矢量化（`img2acd/vector.py`） | — | 14.7% / 42.5% |

结论：失败是**系统性**的（知道画什么、报不准坐标），few-shot 无效 —— 这正是微调该解决的。

## 10:00 续跑的步骤（按顺序做，每步到"可停点"就停）

### 第 0 步：确认现场
```bat
python -c "import torch;print(torch.cuda.is_available(), torch.cuda.get_device_name(0))"
dir "D:\models\ms\Qwen3-VL-4B-Instruct"
```

### 第 1 步：冒烟（必做，限时）
```bat
cd /d D:\写个桂\img2acd
python train\qlora.py --model D:\models\ms\Qwen3-VL-4B-Instruct ^
  --samples 4 --epochs 1 --accum 1 --out train\adapter_smoke
```
- **判据**：15 分钟内必须打出 loss 行；30 分钟还没出，就降规格重试：
  `--max-pixels 384*28*28`（图像 token 减半）或 `--samples 2`。
- 若显存 OOM：先降 `max_pixels`，再降 `--samples`，最后才考虑换 2B 模型。

### 第 2 步：全量训练（可停点 = 每个 epoch 结束）
```bat
python train\qlora.py --model D:\models\ms\Qwen3-VL-4B-Instruct ^
  --data train\dataset --epochs 2 --out train\adapter
```
- 每 10 分钟看一次：`nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader`
- 预计 40~90 分钟。若 1 小时还没走到 epoch 1 结束，停下来按 1/3 数据（`--samples 40`）先出结论。

### 第 3 步：评测对比（可停点 = 两个评测都跑完）
```bat
python train\eval_hf.py --model D:\models\ms\Qwen3-VL-4B-Instruct --limit 6            :: 基座
python train\eval_hf.py --model D:\models\ms\Qwen3-VL-4B-Instruct ^
  --adapter train\adapter --limit 6 --tag hf-lora                                      :: 适配器
```
- 主指标：**几何命中率**（基线 0%），辅指标：结构吻合度（基线 92.7%，不能掉）。

### 第 4 步：写结论
结果写进 `train/RESULTS.md`，并在对话里汇报：
- 训练是否跑通、耗时、显存峰值；
- 适配器 vs 基座的几何命中率/召回率；
- 明确回答"本地 8G 训 4B 这条路值不值得继续 / 要不要转云上 8B"。

## 环境备注（省得重复踩）
- HuggingFace 直连超时；`hf-mirror.com` 只有 ~90KB/s；**ModelScope 的 curl 直链有 9MB/s**，下载模型优先用它。
- PyPI 直连慢（~70KB/s）；装包用 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。
- `bitsandbytes` 0.50.2 在 Windows + py3.14 可用；torch 会警告 triton 缺失，不影响。
- llama.cpp 服务（8123 端口）目前是停的；跑 llama 通道评测前要先启。
