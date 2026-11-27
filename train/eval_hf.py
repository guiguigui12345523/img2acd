"""用 transformers 直接评测"基座 + LoRA 适配器"，不依赖 llama.cpp。

    python train/eval_hf.py --model Qwen/Qwen3-VL-4B-Instruct --adapter train/adapter --limit 6
    python train/eval_hf.py --model Qwen/Qwen3-VL-4B-Instruct --limit 6        :: 只测基座
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from img2acd import prompt as P  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3-VL-4B-Instruct")
    ap.add_argument("--adapter", default="")
    ap.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--max-new", type=int, default=2200)
    ap.add_argument("--tag", default="hf")
    ap.add_argument("--prompt", default="full", choices=["full", "train"])
    args = ap.parse_args()

    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    import torch
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True,
                                              min_pixels=256 * 28 * 28, max_pixels=1024 * 28 * 28)
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        args.model, torch_dtype=torch.bfloat16, device_map={"": 0}, trust_remote_code=True)
    if args.adapter:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, args.adapter)
    model.eval()

    # 复用评测逻辑
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    spec = importlib.util.spec_from_file_location("ev", os.path.join(here, "eval.py"))
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    from img2acd.plan import Plan, parse_plan, salvage_steps, normalize

    names = sorted(f[:-4] for f in os.listdir(args.data) if f.endswith(".png"))[: args.limit]
    H = Pn = G = 0
    rows = []
    for n in names:
        png = os.path.join(args.data, n + ".png")
        gt_raw = json.load(open(os.path.join(args.data, n + ".json"), encoding="utf-8"))
        gt = Plan.from_dict(gt_raw)
        m = gt_raw["meta"]["render"]

        msgs = [{"role": "user", "content": [
            {"type": "image", "image": png},
            {"type": "text", "text": P.build_train_prompt(m["w"], m["h"]) if args.prompt == "train" else P.build_user_prompt(m["w"], m["h"])}]}]
        prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = processor(text=[prompt], images=[png], return_tensors="pt").to(model.device)
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=args.max_new,
                                 do_sample=False, temperature=None, top_p=None)
        text = processor.batch_decode(out[:, inputs["input_ids"].shape[1]:],
                                      skip_special_tokens=True)[0]
        try:
            pred = parse_plan(text)
        except Exception:
            r = salvage_steps(text)
            if not r:
                print(f"  {n:14s} 解析失败")
                rows.append({"png": n, "ok": False, "hit": 0, "pred": 0, "gt": len(gt.steps)})
                G += len(gt.steps)
                continue
            pred = normalize(Plan.from_dict(r))

        gtn = ev.bbox_norm(ev.to_image_space(gt, m))
        pn = ev.bbox_norm(pred)
        hit, np_, ng = ev.match(pn, gtn)
        H += hit; Pn += np_; G += ng
        rows.append({"png": n, "ok": True, "hit": hit, "pred": np_, "gt": ng})
        print(f"  {n:14s} hit={hit:2d} pred={np_:3d} gt={ng:3d}")

    print(f"\n[{args.tag}] 实体 {H}/{Pn}  精确率 {H / max(Pn,1):.1%}  召回率 {H / max(G,1):.1%}")
    json.dump({"tag": args.tag, "rows": rows, "precision": H / max(Pn, 1),
               "recall": H / max(G, 1)},
              open(os.path.join(here, f"eval-{args.tag}.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
