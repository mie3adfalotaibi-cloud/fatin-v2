"""Fine-tune the local chat model on Fatin's exported data (QLoRA, optionally followed by DPO).

Runs on an internal GPU server, fully offline once the base model is on disk:

    pip install -r training/requirements.txt
    python -m fatin export-training                       # or from the dashboard: بيانات التدريب
    python training/finetune_lora.py --data data/training/20261028-101500 \
        --base /models/Qwen3-8B --out models/fatin-lora [--dpo]

Outputs: the LoRA adapter, a merged model (--merge) ready for GGUF conversion or vLLM, and
eval_report.json with validation loss and a grounding check on held-out examples.
See training/README.md for serving the result.
"""
import argparse
import json
import re
from pathlib import Path


def load_jsonl(path: Path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


NUM = re.compile(r"\d+")
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def numbers_grounded(answer: str, prompt: str) -> bool:
    """Same rule Fatin enforces at run time: every number in the answer must appear in the sources."""
    a, p = answer.translate(AR_DIGITS), prompt.translate(AR_DIGITS)
    return set(NUM.findall(a)) <= set(NUM.findall(p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="an export folder with sft_train.jsonl, sft_val.jsonl, dpo.jsonl")
    ap.add_argument("--base", required=True, help="local path (or hub id when online) of the base chat model")
    ap.add_argument("--out", required=True)
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--batch", type=int, default=2)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--max-len", type=int, default=2048)
    ap.add_argument("--no-4bit", action="store_true", help="train in bf16 instead of 4-bit (needs more GPU memory)")
    ap.add_argument("--dpo", action="store_true", help="after SFT, run DPO on corrected answers when there are enough pairs")
    ap.add_argument("--min-dpo-pairs", type=int, default=50)
    ap.add_argument("--merge", action="store_true", help="also write a merged full model for GGUF conversion / vLLM")
    ap.add_argument("--check", type=int, default=40, help="held-out examples to generate for the grounding check")
    a = ap.parse_args()

    import torch
    from datasets import Dataset
    from peft import LoraConfig, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import SFTConfig, SFTTrainer

    data, out = Path(a.data), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    train, val = load_jsonl(data / "sft_train.jsonl"), load_jsonl(data / "sft_val.jsonl")
    print(f"KB version {manifest['kb_version']}: {len(train)} train, {len(val)} val, {manifest['dpo_pairs']} DPO pairs")

    tok = AutoTokenizer.from_pretrained(a.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    quant = None if a.no_4bit else BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(a.base, quantization_config=quant, torch_dtype=torch.bfloat16, device_map="auto")
    if quant is not None:
        model = prepare_model_for_kbit_training(model)
    lora = LoraConfig(r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.05, task_type="CAUSAL_LM",
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])

    cfg = SFTConfig(output_dir=str(out / "sft"), num_train_epochs=a.epochs, learning_rate=a.lr, lr_scheduler_type="cosine",
                    warmup_ratio=0.03, per_device_train_batch_size=a.batch, gradient_accumulation_steps=a.grad_accum,
                    per_device_eval_batch_size=a.batch, eval_strategy="epoch", save_strategy="epoch", save_total_limit=2,
                    logging_steps=20, bf16=True, max_length=a.max_len, assistant_only_loss=True, report_to=[],
                    gradient_checkpointing=True, load_best_model_at_end=True, metric_for_best_model="eval_loss")
    trainer = SFTTrainer(model=model, args=cfg, train_dataset=Dataset.from_list(train), eval_dataset=Dataset.from_list(val),
                         processing_class=tok, peft_config=lora)
    trainer.train()
    report = {"kb_version": manifest["kb_version"], "base": a.base, "sft_eval": trainer.evaluate()}
    trainer.save_model(str(out / "adapter"))
    model = trainer.model

    if a.dpo:
        pairs = load_jsonl(data / "dpo.jsonl")
        if len(pairs) < a.min_dpo_pairs:
            print(f"DPO skipped: {len(pairs)} pairs (< {a.min_dpo_pairs}); keep correcting answers in the review loop")
        else:
            from trl import DPOConfig, DPOTrainer
            ds = Dataset.from_list([{"prompt": p["prompt"], "chosen": [{"role": "assistant", "content": p["chosen"]}],
                                     "rejected": [{"role": "assistant", "content": p["rejected"]}]} for p in pairs])
            dcfg = DPOConfig(output_dir=str(out / "dpo"), num_train_epochs=1, learning_rate=a.lr / 10, beta=0.1,
                             per_device_train_batch_size=1, gradient_accumulation_steps=a.grad_accum, bf16=True,
                             max_length=a.max_len, logging_steps=10, report_to=[], gradient_checkpointing=True)
            dpo = DPOTrainer(model=model, args=dcfg, train_dataset=ds, processing_class=tok)
            dpo.train()
            dpo.save_model(str(out / "adapter"))
            model = dpo.model
            report["dpo_pairs"] = len(pairs)

    # grounding check on held-out prompts: the fine-tuned model must not invent numbers
    model.eval()
    ok = declined = 0
    samples = []
    for ex in val[: a.check]:
        prompt_msgs = ex["messages"][:-1]
        ids = tok.apply_chat_template(prompt_msgs, add_generation_prompt=True, return_tensors="pt", enable_thinking=False).to(model.device)
        with torch.no_grad():
            gen = model.generate(ids, max_new_tokens=300, do_sample=False, pad_token_id=tok.pad_token_id)
        text = tok.decode(gen[0, ids.shape[1]:], skip_special_tokens=True).strip()
        g = numbers_grounded(text, prompt_msgs[-1]["content"])
        ok += g
        declined += "لا تتوفر لدي معلومة موثوقة" in text
        samples.append({"question": prompt_msgs[-1]["content"].rsplit("سؤال الموظف: ", 1)[-1], "answer": text,
                        "expected": ex["messages"][-1]["content"], "grounded": g})
    n = max(1, len(samples))
    report["grounding_check"] = {"examples": len(samples), "grounded_rate": round(ok / n, 3), "declined": declined}
    (out / "eval_samples.jsonl").write_text("\n".join(json.dumps(s, ensure_ascii=False) for s in samples), encoding="utf-8")

    if a.merge:
        merged_dir = out / "merged"
        base = AutoModelForCausalLM.from_pretrained(a.base, torch_dtype=torch.bfloat16, device_map="cpu")
        from peft import PeftModel
        merged = PeftModel.from_pretrained(base, str(out / "adapter")).merge_and_unload()
        merged.save_pretrained(str(merged_dir), safe_serialization=True)
        tok.save_pretrained(str(merged_dir))
        report["merged"] = str(merged_dir)

    (out / "eval_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report["grounding_check"], ensure_ascii=False))
    print("adapter:", out / "adapter")


if __name__ == "__main__":
    main()
