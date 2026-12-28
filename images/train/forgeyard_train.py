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
- 1.8.2 (#605), only when job.json has `samples`: `samples.jsonl`, sample answers (below). A trainer that writes none
  is still valid: the job page then says the trainer sent no sample answers.

job.json: {"job": "ftjob-…", "base_repo": "<the base's Hugging Face repo>", "method": "lora" | "qlora",
"hyperparameters": {"n_epochs", "batch_size", "learning_rate", "lora_rank", "lora_alpha", "lora_dropout"} (numbers,
resolved by the server), "micro_batch", "max_length", "seed", "save_minutes", "validation": bool, and from 1.8.2
"samples": {"count", "max_tokens", "points", "prompts"} or null (no sample answers)}.

Sample answers (1.8.2, #605): the trainer answers the same few prompts with the base model (the adapter disabled:
the same weights, so a QLoRA job's base is the 4-bit base) before the first step and again at `points` evenly spaced
steps (25/50/75/100 % for 4), saving a checkpoint at each of them; those checkpoints stay (the others rotate, the
newest two kept). Prompts: `samples.prompts` (written by the person)
or the first `count` rows of valid.jsonl, else of train.jsonl (marked as seen in training). Greedy decoding, the job's
seed, at most `max_tokens` new tokens, eval mode with the KV cache, then back to training with its random state as
it was (a job trains the same with and without them). No round while stopping on
SIGTERM; a resumed job does not redo the rounds already in the file. samples.jsonl gets one line with the prompts,
then one line per round: {"kind": "round", "label": "base" | "step" | "final", "step", "total_steps", "seconds",
"answers": [{"i", "text", "tokens", "stop": "eos" | "length", "cut"}]}. Texts are cut at MAX_TEXT characters (and
shorter when a line would pass LINE_BYTES), with `cut` set; the raw text is kept, a `<think>` part included.

The adapter vLLM serves (1.7.2's adapter checks, forgeyard/models/adapters.py): LoRA on the linear layers only (no
embeddings, no lm_head, no `modules_to_save`, no DoRA, no bias), a rank vLLM takes, and `base_model_name_or_path`
set to the base's repository, which this program writes itself (the snapshot path means nothing elsewhere).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import signal
import sys
import time
from pathlib import Path

EXIT_PREEMPTED = 75
MAX_TEXT = 4000            # characters of one prompt message, reference or answer in samples.jsonl (#605)
LINE_BYTES = 96 * 1024     # one samples.jsonl line at most (the agent forwards a line up to 128 KiB)
PROMPT_MESSAGES = 8        # the last messages of a prompt kept in the file (the trainer answers the whole prompt)
GEN_BATCH = 5              # prompts generated together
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


def sample_points(total_steps: int, points: int) -> list[int]:
    """The steps of the sample rounds after the base: `points` evenly spaced, the last one the last step."""
    return sorted({max(1, -(-total_steps * k // points)) for k in range(1, points + 1)})


def sample_prompts(cfg: dict, valid_rows: list[dict] | None, train_rows: list[dict]) -> list[dict]:
    """The prompts of the sample rounds: the person's own, else the first rows of the validation file, else of the
    training file. A row's prompt is its messages before the last assistant turn; the reference is that turn."""
    own = [p for p in (cfg.get("prompts") or []) if isinstance(p, str) and p.strip()]
    if own:
        return [{"messages": [{"role": "user", "content": p}], "reference": None, "source": "user"} for p in own]
    rows, source = (valid_rows, "valid") if valid_rows else (train_rows, "train")
    out = []
    for row in rows[:int(cfg.get("count") or 5)]:
        msgs = list(row["messages"])
        last = max((k for k, m in enumerate(msgs) if m.get("role") == "assistant"), default=None)
        reference = msgs[last].get("content") if last is not None else None
        prompt = msgs[:last] if last is not None else msgs
        if prompt:
            out.append({"messages": prompt, "reference": reference, "source": source})
    return out


def cut(text, limit: int) -> tuple[str, bool]:
    text = "" if text is None else str(text)
    return (text, False) if len(text) <= limit else (text[:limit], True)


def fit_line(make) -> str:
    """make(limit) -> the line's object with its texts cut at `limit` characters; the JSON line of the largest limit
    up to MAX_TEXT that keeps it within LINE_BYTES."""
    limit = MAX_TEXT
    while True:
        line = json.dumps(make(limit))
        if len(line.encode("utf-8")) <= LINE_BYTES or limit <= 16:
            return line
        limit = int(limit * 0.7)


def prompts_line(prompts: list[dict], cfg: dict, total: int, points: list[int], quantized: bool) -> str:
    def make(limit: int) -> dict:
        out = []
        for i, p in enumerate(prompts):
            msgs = p["messages"][-PROMPT_MESSAGES:]
            was_cut = len(msgs) < len(p["messages"])
            kept = []
            for m in msgs:
                text, c = cut(m.get("content"), limit)
                was_cut |= c
                kept.append({"role": str(m.get("role"))[:16], "content": text})
            ref, c = cut(p["reference"], limit) if p["reference"] is not None else (None, False)
            out.append({"i": i, "messages": kept, "reference": ref, "source": p["source"], "cut": was_cut or c})
        return {"kind": "prompts", "prompts": out, "max_tokens": int(cfg["max_tokens"]), "total_steps": total,
                "points": points, "quantized": "4bit" if quantized else None}
    return fit_line(make)


def generate(model, tokenizer, prompts: list[dict], max_tokens: int, max_length: int, seed: int, torch) -> list[dict]:
    """Greedy answers to the prompts, in eval mode with the KV cache, then back to the mode the model was in."""
    from transformers import GenerationConfig

    was_training = model.training
    side, trunc = tokenizer.padding_side, tokenizer.truncation_side
    eos = model.generation_config.eos_token_id if getattr(model, "generation_config", None) else None
    eos = set(eos if isinstance(eos, list) else [eos] if eos is not None else []) | {tokenizer.eos_token_id}
    eos.discard(None)
    gen = GenerationConfig(max_new_tokens=max_tokens, do_sample=False, use_cache=True,
                           pad_token_id=tokenizer.pad_token_id, eos_token_id=sorted(eos) or None)
    device = next(model.parameters()).device
    answers = []
    model.eval()
    tokenizer.padding_side, tokenizer.truncation_side = "left", "left"
    # The training's random state is put back afterwards: a job trains the same with and without sample answers.
    rng = torch.random.fork_rng(devices=[device] if device.type == "cuda" else [])
    rng.__enter__()
    try:
        for start in range(0, len(prompts), GEN_BATCH):
            chunk = prompts[start:start + GEN_BATCH]
            texts = [tokenizer.apply_chat_template(p["messages"], tokenize=False, add_generation_prompt=True)
                     for p in chunk]
            enc = tokenizer(texts, return_tensors="pt", padding=True, truncation=True, max_length=max_length,
                            add_special_tokens=False).to(device)
            torch.manual_seed(seed)
            with torch.no_grad():
                out = model.generate(**enc, generation_config=gen)
            for row in out[:, enc["input_ids"].shape[1]:].tolist():
                end = next((k for k, t in enumerate(row) if t in eos), None)
                ids = row if end is None else row[:end]
                answers.append({"text": tokenizer.decode(ids, skip_special_tokens=True), "tokens": len(ids),
                                "stop": "length" if end is None else "eos"})
    finally:
        rng.__exit__(None, None, None)
        tokenizer.padding_side, tokenizer.truncation_side = side, trunc
        if was_training:
            model.train()
    return answers


def round_line(label: str, step: int, total: int, seconds: float, answers: list[dict]) -> str:
    def make(limit: int) -> dict:
        out = []
        for i, a in enumerate(answers):
            text, c = cut(a["text"], limit)
            out.append({"i": i, "text": text, "tokens": a["tokens"], "stop": a["stop"], "cut": c})
        return {"kind": "round", "label": label, "step": step, "total_steps": total, "seconds": round(seconds, 3),
                "answers": out}
    return fit_line(make)


def rounds_done(path: Path) -> tuple[bool, set[int]]:
    """(the prompts line is there, the steps of the rounds already written: 0 for the base)."""
    header, steps = False, set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False, steps
    for raw in lines:
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if line.get("kind") == "prompts":
            header = True
        elif line.get("kind") == "round" and isinstance(line.get("step"), int):
            steps.add(line["step"])
    return header, steps


def last_checkpoint(folder: Path) -> Path | None:
    found = []
    for p in folder.glob("checkpoint-*"):
        tail = p.name.removeprefix("checkpoint-")
        if p.is_dir() and tail.isdigit() and (p / "trainer_state.json").is_file():
            found.append((int(tail), p))
    return max(found)[1] if found else None


def prune_checkpoints(folder: Path, keep_steps, keep: int = 2) -> list[int]:
    """1.8.2 (#605): after a save, remove all but the newest `keep` checkpoints, never one at a sample point (each
    stays, to be deployed from the job page's table later); returns the steps removed. Without sample points this is
    what save_total_limit=2 did."""
    others = sorted(int(p.name.removeprefix("checkpoint-")) for p in folder.glob("checkpoint-*")
                    if p.is_dir() and p.name.removeprefix("checkpoint-").isdigit()
                    and int(p.name.removeprefix("checkpoint-")) not in set(keep_steps))
    gone = others[:-keep] if keep > 0 else others
    for step in gone:
        shutil.rmtree(folder / f"checkpoint-{step}")
    return gone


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
    max_length = int(job.get("max_length") or 2048)
    samples_cfg = job.get("samples") if isinstance(job.get("samples"), dict) else None
    prompts = sample_prompts(samples_cfg, valid_rows, train_rows) if samples_cfg else []
    samples_path = out / "samples.jsonl"

    class Samples(TrainerCallback):
        """1.8.2 (#605): the sample rounds (the module's docstring): the base before the first step, then at each
        sample point, where a checkpoint is saved too."""

        def __init__(self):
            self.total, self.points = total_steps, []

        def write(self, line: str) -> None:
            with samples_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

        def round(self, model, label: str, step: int) -> None:
            began = time.monotonic()
            if label == "base":
                with model.disable_adapter():
                    answers = generate(model, tokenizer, prompts, int(samples_cfg["max_tokens"]), max_length, seed,
                                       torch)
            else:
                answers = generate(model, tokenizer, prompts, int(samples_cfg["max_tokens"]), max_length, seed, torch)
            seconds = time.monotonic() - began
            self.write(round_line(label, step, self.total, seconds, answers))
            print(f"forgeyard-train: sample answers ({label}, step {step}) in {seconds:.1f} s.", flush=True)

        def label(self, step: int) -> str:
            return "final" if step == self.points[-1] else "step"

        def on_train_begin(self, a, state, control, model=None, **kw):  # noqa: ARG002
            self.total = state.max_steps or total_steps
            self.points = sample_points(self.total, int(samples_cfg["points"]))
            header, done = rounds_done(samples_path)
            if not header:
                self.write(prompts_line(prompts, samples_cfg, self.total, self.points, qlora))
            if 0 not in done:
                self.round(model, "base", 0)
            # Resumed from a checkpoint saved at a sample point whose round the stop skipped: these are its weights.
            step = state.global_step
            if step in self.points and step not in done:
                self.round(model, self.label(step), step)

        def on_step_end(self, a, state, control, model=None, **kw):  # noqa: ARG002
            step = state.global_step
            if step in self.points:
                control.should_save = True
                if not _stop["asked"]:
                    self.round(model, self.label(step), step)
            return control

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
            prune_checkpoints(out / "checkpoints", samples.points if samples else [])

    config = SFTConfig(
        output_dir=str(out / "checkpoints"), num_train_epochs=int(hp["n_epochs"]),
        per_device_train_batch_size=micro, gradient_accumulation_steps=accum,
        learning_rate=float(hp["learning_rate"]), lr_scheduler_type="cosine", warmup_steps=round(0.03 * total_steps),
        logging_steps=1, save_strategy="no", report_to=[], seed=seed,
        bf16=prec["bf16"], fp16=prec["fp16"], use_cpu=not torch.cuda.is_available(),
        gradient_checkpointing=torch.cuda.is_available(), max_length=max_length,
        packing=False, dataloader_num_workers=0, dataset_num_proc=1,
        eval_strategy="epoch" if valid_rows else "no", per_device_eval_batch_size=micro,
        optim="paged_adamw_8bit" if qlora else "adamw_torch")
    report = Report()
    samples = Samples() if prompts else None
    trainer = SFTTrainer(model=model, args=config, train_dataset=Dataset.from_list(train_rows),
                         eval_dataset=Dataset.from_list(valid_rows) if valid_rows else None,
                         processing_class=tokenizer, peft_config=peft_config,
                         callbacks=[report, samples] if samples else [report])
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
