"""Qwen-VL 的 QLoRA 微调脚本（图片 → 步骤 JSON）。

在本机 8G 显存上能跑多大：
    2B / 4B   —— 4bit + gradient checkpointing，可以跑（seq 2048、batch 1）
    8B        —— 很勉强，容易 OOM；建议 16G 以上或用云卡

用法（先看 README 的训练可行性一节）：
    set HF_ENDPOINT=https://hf-mirror.com
    python train/qlora.py --model Qwen/Qwen3-VL-4B-Instruct --data train/dataset --epochs 2
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def build_dataset(data_dir: str, samples: int = 0):
    """把 (png, json) 变成对话样本：图片 + 指令 → 步骤 JSON 文本。"""
    from datasets import Dataset

    from img2acd import prompt as P

    items = sorted(glob.glob(os.path.join(data_dir, "*.png")))
    if samples:
        items = items[:samples]
    rows = []
    for png in items:
        js = os.path.splitext(png)[0] + ".json"
        if not os.path.isfile(js):
            continue
        plan = json.load(open(js, encoding="utf-8"))
        plan.pop("meta", None)
        rows.append({
            "image": png,
            "question": P.build_train_prompt(1330, 900),
            "answer": json.dumps(plan, ensure_ascii=False, separators=(",", ":")),
        })
    return Dataset.from_list(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3-VL-4B-Instruct")
    ap.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "dataset"))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "adapter"))
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--accum", type=int, default=8)
    ap.add_argument("--samples", type=int, default=0, help="只用前 N 条（冒烟测试）")
    ap.add_argument("--max-pixels", type=int, default=768 * 28 * 28)
    ap.add_argument("--log-steps", type=int, default=1)
    ap.add_argument("--max-len", type=int, default=1536)
    ap.add_argument("--save-strategy", default="epoch")
    args = ap.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import (AutoProcessor, BitsAndBytesConfig, Qwen2VLForConditionalGeneration,
                              Qwen3VLForConditionalGeneration, Trainer, TrainingArguments)

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    print("模型:", args.model, "| 数据:", args.data)

    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    try:
        model_cls = Qwen3VLForConditionalGeneration
    except AttributeError:
        model_cls = Qwen2VLForConditionalGeneration

    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True,
                                              min_pixels=256 * 28 * 28, max_pixels=args.max_pixels)
    model = model_cls.from_pretrained(args.model, quantization_config=quant,
                                      device_map={"": 0}, trust_remote_code=True,
                                      torch_dtype=torch.bfloat16)
    model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)

    lora = LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"],
    )
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    from qwen_vl_utils import process_vision_info
    args_max_len = [args.max_len]

    def collate(batch):
        texts, images, answers = [], [], []
        for b in batch:
            msgs = [
                {"role": "user", "content": [
                    {"type": "image", "image": b["image"]},
                    {"type": "text", "text": b["question"]}]},
            ]
            prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            img_inputs, _ = process_vision_info(msgs)
            texts.append(prompt)
            answers.append(b["answer"])
            images.append(img_inputs)
        full = [t + a for t, a in zip(texts, answers)]
        inputs = processor(text=full, images=[i[0] for i in images], return_tensors="pt",
                           padding=True, truncation=True, max_length=args_max_len[0])
        labels = inputs["input_ids"].clone()
        # prompt 段不参与 loss
        for i, t in enumerate(texts):
            n_prompt = len(processor.tokenizer(t)["input_ids"])
            labels[i, :n_prompt] = -100
        inputs["labels"] = labels
        return inputs

    train_ds = build_dataset(args.data, args.samples)

    targs = TrainingArguments(
        output_dir=args.out,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        learning_rate=args.lr,
        logging_steps=args.log_steps, log_level="info",
        save_strategy=args.save_strategy,
        bf16=True,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        optim="paged_adamw_8bit",
        report_to=[],
        remove_unused_columns=False,
    )
    trainer = Trainer(model=model, args=targs, train_dataset=train_ds,
                      data_collator=collate)
    trainer.train()
    trainer.save_model(args.out)
    processor.save_pretrained(args.out)
    print("已保存适配器到", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
