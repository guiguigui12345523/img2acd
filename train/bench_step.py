"""单步基准：量出 4B + LoRA 在 8G 卡上的真实 step 耗时，用来选参数。"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, r"D:\写个桂\img2acd")

import torch
from transformers import AutoProcessor, BitsAndBytesConfig, Qwen3VLForConditionalGeneration

MODEL = r"D:\models\ms\Qwen3-VL-4B-Instruct"
DATA = r"D:\写个桂\img2acd\train\dataset"


def build(proc, png, max_len):
    plan = json.load(open(os.path.splitext(png)[0] + ".json", encoding="utf-8"))
    plan.pop("meta", None)
    from img2acd import prompt as P

    msgs = [{"role": "user", "content": [
        {"type": "image", "image": png},
        {"type": "text", "text": P.build_user_prompt(1330, 900)}]}]
    prompt = proc.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    answer = json.dumps(plan, ensure_ascii=False, separators=(",", ":"))
    inputs = proc(text=[prompt + answer], images=[png], return_tensors="pt",
                  padding=True, truncation=True, max_length=max_len)
    n_prompt = len(proc.tokenizer(prompt)["input_ids"])
    labels = inputs["input_ids"].clone()
    labels[:, :n_prompt] = -100
    inputs["labels"] = labels
    return {k: (v.to("cuda") if hasattr(v, "to") else v) for k, v in inputs.items()}


def trial(max_px_tokens, max_len, grad_ckpt):
    max_pixels = max_px_tokens * 28 * 28
    from peft import LoraConfig, get_peft_model

    torch.cuda.empty_cache()
    processor = AutoProcessor.from_pretrained(
        MODEL, min_pixels=256 * 28 * 28, max_pixels=max_pixels)
    quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                               bnb_4bit_compute_dtype=torch.bfloat16,
                               bnb_4bit_use_double_quant=True)
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        MODEL, quantization_config=quant, device_map={"": 0}, torch_dtype=torch.bfloat16)
    model.config.use_cache = False
    model.gradient_checkpointing_enable(
        gradient_checkpointing_kwargs={"use_reentrant": False}) if grad_ckpt else None
    model = get_peft_model(model, LoraConfig(
        r=16, lora_alpha=32, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"]))
    model.train()

    png = os.path.join(DATA, "001-plate.png")
    batch = build(processor, png, max_len)
    seq = batch["input_ids"].shape[1]

    t0 = time.time()
    out = model(**batch)
    torch.cuda.synchronize()
    t_fwd = time.time() - t0

    t0 = time.time()
    out.loss.backward()
    torch.cuda.synchronize()
    t_bwd = time.time() - t0

    peak = torch.cuda.max_memory_allocated() / 1e9
    print(f"img={max_px_tokens:4d}tok max_len={max_len} ckpt={grad_ckpt} "
          f"seq={seq} fwd={t_fwd:.1f}s bwd={t_bwd:.1f}s peak={peak:.2f}GB", flush=True)
    del model, batch
    torch.cuda.empty_cache()


if __name__ == "__main__":
    for cfg in [(128, 768, True), (256, 1024, True), (384, 1536, True)]:
        try:
            trial(*cfg)
        except Exception as e:
            print(f"max_pixels={cfg[0]} 失败: {type(e).__name__}: {str(e)[:160]}", flush=True)
            torch.cuda.empty_cache()
