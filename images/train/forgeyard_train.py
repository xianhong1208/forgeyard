"""Forgeyard's trainer (1.8.1, #41): one LoRA or QLoRA fine-tuning job, with TRL's SFTTrainer and PEFT.

    forgeyard-train --job <in>/job.json --model <base model dir> --data <in> --out <out>

The image of the built-in trainer recipe (forgeyard/recipes/trainers/trl-lora.yaml) runs it; a custom trainer recipe
may run another program that keeps the same contract (docs/design.md, "Fine-tuning"):

- in (read-only): `job.json` (below) and the dataset, `train.jsonl` (and `valid.jsonl`): chat rows, one JSON object
  per line with `messages: [{role, content}]`, already checked by the server;
- the base model (read-only): a Hugging Face snapshot directory (config.json, safetensors, tokenizer);
- out (writable, kept between attempts): `checkpoints/checkpoint-<step>/` (resumed from the newest at the next
  start), `metrics.jsonl` (one JSON object per logged step, appended: {step, total_steps, epoch, loss,
  learning_rate, grad_norm, eval_loss, at}; the agent forwards new lines to the server), `adapter/` (the trained
  PEFT adapter: adapter_config.json and adapter_model.safetensors) and `result.json` once it is written;
- exit code 0: the adapter is in `out/adapter`; 75 (EX_TEMPFAIL): stopped by SIGTERM or SIGINT, after saving a
  checkpoint when training had begun, to be started again later (a preempted job); anything else: failed.

job.json: {"job": "ftjob-…", "base_repo": "<the base's Hugging Face repo>", "method": "lora" | "qlora",
"hyperparameters": {"n_epochs", "batch_size", "learning_rate", "lora_rank", "lora_alpha", "lora_dropout"} (numbers,
resolved by the server), "micro_batch", "max_length", "seed", "save_minutes", "validation": bool}.

The adapter vLLM serves (1.7.2's adapter checks, forgeyard/models/adapters.py): LoRA on the linear layers only (no
embeddings, no lm_head, no `modules_to_save`, no DoRA, no bias), a rank vLLM takes, and `base_model_name_or_path`
set to the base's repository, which this program writes itself (the snapshot path means nothing elsewhere).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import time
from pathlib import Path

EXIT_PREEMPTED = 75
ADAPTER_FILES = ("adapter_config.json", "adapter_model.safetensors")
_stop = {"asked": False, "training": False}


def _on_signal(signum, frame):  # noqa: ARG001
    _stop["asked"] = True
    if not _stop["training"]:
        # Still loading: nothing to save; the next attempt resumes from the last checkpoint, if any.
        print(f"forgeyard-train: signal {signum} before training began; exiting to be resumed later.", flush=True)
        os._exit(EXIT_PREEMPTED)
    print(f"forgeyard-train: signal {signum}: saving a checkpoint, then exiting to be resumed later.", flush=True)


def load_job(path: Path) -> dict:
    job = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(job, dict) or job.get("method") not in ("lora", "qlora"):
        raise SystemExit("job.json: method must be lora or qlora")
    hp = job.get("hyperparameters") or {}
    for key in ("n_epochs", "batch_size", "learning_rate", "lora_rank", "lora_alpha", "lora_dropout"):
        if not isinstance(hp.get(key), (int, float)) or isinstance(hp.get(key), bool):
            raise SystemExit(f"job.json: hyperparameters.{key} must be a number")
    if not str(job.get("base_repo") or "").strip():
        raise SystemExit("job.json: base_repo is required (the adapter names the model it was trained on)")
    return job


def read_rows(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append({"messages": json.loads(line)["messages"]})
    return rows


def last_checkpoint(folder: Path) -> Path | None:
    found = []
    for p in folder.glob("checkpoint-*"):
        tail = p.name.removeprefix("checkpoint-")
        if p.is_dir() and tail.isdigit() and (p / "trainer_state.json").is_file():
            found.append((int(tail), p))
    return max(found)[1] if found else None


def precision(torch) -> dict:
    """bf16 on a GPU that has it (NVIDIA compute capability 8.0 and newer, AMD's ROCm builds), fp16 on older NVIDIA
    cards, float32 on a CPU."""
    if not torch.cuda.is_available():
        return {"bf16": False, "fp16": False, "dtype": torch.float32}
    if torch.cuda.is_bf16_supported():
        return {"bf16": True, "fp16": False, "dtype": torch.bfloat16}
    return {"bf16": False, "fp16": True, "dtype": torch.float16}


def fix_adapter_config(adapter: Path, base_repo: str) -> None:
    """What 1.7.2's checks require of the adapter: the base's repository as its base, no modules_to_save."""
    path = adapter / "adapter_config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["base_model_name_or_path"] = base_repo
    cfg["modules_to_save"] = None
    # PEFT writes "all-linear" out as every module's full path; the short names say the same to PEFT and vLLM.
    targets = cfg.get("target_modules")
    if isinstance(targets, list):
        cfg["target_modules"] = sorted({str(t).rsplit(".", 1)[-1] for t in targets})
    path.write_text(json.dumps(cfg, indent=2, sort_keys=True), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="forgeyard-train")
    ap.add_argument("--job", required=True, type=Path)
    ap.add_argument("--model", required=True, type=Path)
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    job = load_job(args.job)
    out = args.out
    (out / "checkpoints").mkdir(parents=True, exist_ok=True)
    metrics_path = out / "metrics.jsonl"

    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, TrainerCallback
    from trl import SFTConfig, SFTTrainer

    hp = job["hyperparameters"]
    seed = int(job.get("seed") or 0)
    torch.manual_seed(seed)
    prec = precision(torch)
    qlora = job["method"] == "qlora"
    train_rows = read_rows(args.data / "train.jsonl")
    valid_path = args.data / "valid.jsonl"
    valid_rows = read_rows(valid_path) if job.get("validation") and valid_path.is_file() else None

    batch = max(1, int(hp["batch_size"]))
    micro = max(1, min(batch, int(job.get("micro_batch") or batch)))
    accum = max(1, math.ceil(batch / micro))
    steps_per_epoch = max(1, math.ceil(len(train_rows) / (micro * accum)))
    total_steps = steps_per_epoch * int(hp["n_epochs"])

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    model_kw: dict = {"dtype": prec["dtype"]}
    if qlora:
        from transformers import BitsAndBytesConfig

        model_kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=prec["dtype"] if prec["dtype"] != torch.float32 else torch.bfloat16)
    model = AutoModelForCausalLM.from_pretrained(args.model, **model_kw)
    if qlora:
        from peft import prepare_model_for_kbit_training

        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)

    peft_config = LoraConfig(r=int(hp["lora_rank"]), lora_alpha=int(hp["lora_alpha"]),
                             lora_dropout=float(hp["lora_dropout"]), target_modules="all-linear", bias="none",
                             task_type="CAUSAL_LM")
    save_minutes = float(job.get("save_minutes") or 15)

    class Report(TrainerCallback):
        """One JSON line per log to metrics.jsonl; a checkpoint at least every save_minutes and when stopped."""

        def __init__(self):
            self.saved_at = time.monotonic()
            self.tokens = 0

        def on_log(self, a, state, control, logs=None, **kw):  # noqa: ARG002
            logs = logs or {}
            if isinstance(logs.get("num_tokens"), (int, float)):
                self.tokens = int(logs["num_tokens"])   # TRL's count of the tokens trained on so far
            line = {"step": state.global_step, "total_steps": state.max_steps or total_steps,
                    "epoch": round(float(state.epoch or 0), 4), "at": round(time.time(), 3)}
            # 1.8.1 (#604): TRL's token accuracy (top-1 match on the labelled tokens) and its token count too
            for key in ("loss", "learning_rate", "grad_norm", "eval_loss", "mean_token_accuracy", "eval_mean_token_accuracy",
                        "num_tokens"):
                if isinstance(logs.get(key), (int, float)):
                    line[key] = float(logs[key])
            if len(line) > 4:
                with metrics_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(line) + "\n")

        def on_step_end(self, a, state, control, **kw):  # noqa: ARG002
            if _stop["asked"]:
                control.should_save = True
                control.should_training_stop = True
            elif time.monotonic() - self.saved_at >= save_minutes * 60:
                control.should_save = True
            return control

        def on_save(self, a, state, control, **kw):  # noqa: ARG002
            self.saved_at = time.monotonic()

    config = SFTConfig(
        output_dir=str(out / "checkpoints"), num_train_epochs=int(hp["n_epochs"]),
        per_device_train_batch_size=micro, gradient_accumulation_steps=accum,
        learning_rate=float(hp["learning_rate"]), lr_scheduler_type="cosine", warmup_steps=round(0.03 * total_steps),
        logging_steps=1, save_strategy="no", save_total_limit=2, report_to=[], seed=seed,
        bf16=prec["bf16"], fp16=prec["fp16"], use_cpu=not torch.cuda.is_available(),
        gradient_checkpointing=torch.cuda.is_available(), max_length=int(job.get("max_length") or 2048),
        packing=False, dataloader_num_workers=0, dataset_num_proc=1,
        eval_strategy="epoch" if valid_rows else "no", per_device_eval_batch_size=micro,
        optim="paged_adamw_8bit" if qlora else "adamw_torch")
    report = Report()
    trainer = SFTTrainer(model=model, args=config, train_dataset=Dataset.from_list(train_rows),
                         eval_dataset=Dataset.from_list(valid_rows) if valid_rows else None,
                         processing_class=tokenizer, peft_config=peft_config, callbacks=[report])
    resume = last_checkpoint(out / "checkpoints")
    if resume is not None:
        print(f"forgeyard-train: resuming from {resume.name}.", flush=True)
    _stop["training"] = True
    if _stop["asked"]:
        return EXIT_PREEMPTED
    result = trainer.train(resume_from_checkpoint=str(resume) if resume else None)
    if _stop["asked"] and trainer.state.global_step < (trainer.state.max_steps or total_steps):
        # The callback saved a checkpoint (with the optimizer's state) at the step it stopped on.
        print(f"forgeyard-train: stopped at step {trainer.state.global_step}; checkpoint saved.", flush=True)
        return EXIT_PREEMPTED
    adapter = out / "adapter"
    trainer.model.save_pretrained(str(adapter), safe_serialization=True)
    fix_adapter_config(adapter, str(job["base_repo"]))
    for extra in adapter.iterdir():
        if extra.name not in ADAPTER_FILES:
            if extra.is_file():
                extra.unlink()
    (out / "result.json").write_text(json.dumps({
        "steps": trainer.state.global_step, "train_loss": float(result.training_loss),
        "trained_tokens": report.tokens,
        "files": sorted(p.name for p in adapter.iterdir())}), encoding="utf-8")
    print(f"forgeyard-train: done after {trainer.state.global_step} steps; adapter in {adapter}.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
