"""The trainer run for real on a CPU (1.8.1, #41): a tiny random chat model (tinymodel.py), a small dataset, and
forgeyard_train.py as the agent starts it. Exits 0 when every check holds, 1 with the first that does not.

    python selftest.py [--program "<command that runs forgeyard_train.py>"]

Checks (what the server and the agent rely on):
1. a LoRA run exits 0 and leaves adapter/ with exactly adapter_config.json and adapter_model.safetensors, whose config
   names the base's repository, saves no whole module, and targets linear layers by their short names; metrics.jsonl
   has one line per step with a loss; result.json counts the steps and the tokens;
2. stopped with SIGTERM while it trains, it exits 75 and leaves a checkpoint;
3. started again on the same out directory, it resumes from that checkpoint (the metrics go on from the next step)
   and exits 0 with the adapter;
4. sample answers (1.8.2, #605): with `samples` in job.json, samples.jsonl has the prompts (the first training rows,
   marked as such) and one round for the base and for each sample point (25/50/75/100 %), each with an answer per
   prompt, and the checkpoint of every point stays while the others rotate (the newest two kept); the same job run
   again with the same seed writes the same answers (greedy); with dropout on, the job trains exactly as without sample
   answers (same losses: back in train mode, its random state untouched); with a validation file the prompts come from
   it, with its reference answers;
5. stopped with SIGTERM during the base round, it writes no round for the step it stops on; started again it does not
   redo the base round, answers at the step it resumed from, and ends with each round exactly once.

Needs the trainer's own environment (images/train/requirements-cpu.txt). CI runs it in that venv and in the built CPU
image (`--program "docker run …"` is not used: the image's own python runs it there).
"""

from __future__ import annotations

import argparse
import json
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rows(n: int) -> str:
    row = {"messages": [{"role": "system", "content": "you are helpful ."},
                        {"role": "user", "content": "what is the answer ?"},
                        {"role": "assistant", "content": "forty two ."}]}
    return "".join(json.dumps(row) + "\n" for _ in range(n))


def job(epochs: int, samples: dict | None = None, batch: int = 4, dropout: float = 0.0,
        save_minutes: float = 15) -> dict:
    out = {"samples": samples, **job_fields(epochs, batch)}
    out["hyperparameters"]["lora_dropout"] = dropout
    out["save_minutes"] = save_minutes
    return out


def job_fields(epochs: int, batch: int) -> dict:
    return {"job": "ftjob-selftest", "base_repo": "forgeyard/tiny-chat", "method": "lora",
            "hyperparameters": {"n_epochs": epochs, "batch_size": batch, "learning_rate": 0.001, "lora_rank": 8,
                                "lora_alpha": 16, "lora_dropout": 0.0},
            "micro_batch": min(2, batch), "max_length": 64, "seed": 1, "save_minutes": 15, "validation": False}


def valid_rows(n: int) -> str:
    row = {"messages": [{"role": "user", "content": "is the cat a dog ?"}, {"role": "assistant", "content": "no ."}]}
    return "".join(json.dumps(row) + "\n" for _ in range(n))


def read_samples(out: Path) -> tuple[dict, list[dict]]:
    lines = [json.loads(x) for x in (out / "samples.jsonl").read_text().splitlines()]
    head = [x for x in lines if x["kind"] == "prompts"]
    return (head[0] if len(head) == 1 else {}), [x for x in lines if x["kind"] == "round"]


def check(ok: bool, what: str) -> None:
    if not ok:
        print(f"FAIL: {what}", flush=True)
        sys.exit(1)
    print(f"ok: {what}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--program", default=f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'forgeyard_train.py'))}")
    args = ap.parse_args()
    program = shlex.split(args.program)
    sys.path.insert(0, str(HERE))
    import tinymodel

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        model = tinymodel.make(root / "model")

        def run(name: str, n_rows: int, epochs: int, stop_after: float | None = None, samples: dict | None = None,
                valid: int = 0, batch: int = 4, stop_on_prompts: bool = False,
                dropout: float = 0.0, save_minutes: float = 15) -> tuple[int, Path, str]:
            inn, out = root / name / "in", root / name / "out"
            inn.mkdir(parents=True, exist_ok=True)
            (inn / "train.jsonl").write_text(rows(n_rows))
            spec = job(epochs, samples, batch, dropout, save_minutes)
            if valid:
                (inn / "valid.jsonl").write_text(valid_rows(valid))
                spec["validation"] = True
            (inn / "job.json").write_text(json.dumps(spec))
            argv = program + ["--job", str(inn / "job.json"), "--model", str(model), "--data", str(inn),
                              "--out", str(out)]
            log = (root / f"{name}.log").open("a")
            p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
            if stop_on_prompts:   # SIGTERM once the prompts line is written: the base round is running
                path = out / "samples.jsonl"
                deadline = time.monotonic() + 300   # timing: a tiny model loads in seconds on any CI runner
                while time.monotonic() < deadline and p.poll() is None:
                    if path.is_file() and path.read_text().startswith("{"):
                        p.send_signal(signal.SIGTERM)
                        break
                    time.sleep(0.005)
            if stop_after is not None:
                metrics = out / "metrics.jsonl"
                deadline = time.monotonic() + 300   # timing: a tiny model loads in seconds on any CI runner
                while time.monotonic() < deadline and p.poll() is None:
                    if metrics.is_file() and len(metrics.read_text().splitlines()) >= stop_after:
                        p.send_signal(signal.SIGTERM)
                        break
                    time.sleep(0.05)
            code = p.wait(timeout=600)   # timing: generous; the runs take seconds
            log.close()
            return code, out, (root / f"{name}.log").read_text()

        code, out, text = run("lora", 24, 2)
        check(code == 0, f"a LoRA run exits 0 (got {code}){'' if code == 0 else chr(10) + text[-3000:]}")
        adapter = out / "adapter"
        check(sorted(p.name for p in adapter.iterdir()) == ["adapter_config.json", "adapter_model.safetensors"],
              "adapter/ holds exactly adapter_config.json and adapter_model.safetensors")
        cfg = json.loads((adapter / "adapter_config.json").read_text())
        check(cfg["base_model_name_or_path"] == "forgeyard/tiny-chat", "the adapter names the base's repository")
        check(not cfg.get("modules_to_save"), "the adapter saves no whole module")
        check(cfg["r"] == 8 and cfg["lora_alpha"] == 16, "the adapter has the job's rank and alpha")
        check(set(cfg["target_modules"]) == {"q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj",
                                             "down_proj"}, "the adapter targets every linear layer by short name")
        lines = [json.loads(x) for x in (out / "metrics.jsonl").read_text().splitlines()]
        check([x["step"] for x in lines] == list(range(1, 13)) and all("loss" in x for x in lines),
              "metrics.jsonl has steps 1 to 12, each with a loss")
        check(all(0 <= x.get("mean_token_accuracy", -1) <= 1 and x.get("num_tokens", 0) > 0 for x in lines),
              "each line carries TRL's token accuracy (0 to 1) and its token count (#604)")
        result = json.loads((out / "result.json").read_text())
        check(result["steps"] == 12 and result["trained_tokens"] > 0, "result.json counts 12 steps and the tokens")

        code, out, text = run("stop", 4000, 1, stop_after=5)
        check(code == 75, f"stopped with SIGTERM it exits 75 (got {code})")
        ckpts = sorted((out / "checkpoints").glob("checkpoint-*"))
        check(len(ckpts) == 1 and (ckpts[0] / "trainer_state.json").is_file(), "it left one checkpoint")
        step = int(ckpts[0].name.removeprefix("checkpoint-"))
        check(not (out / "adapter").exists(), "a stopped run writes no adapter")

        code, out, text = run("stop", 4000, 1)
        check(code == 0, f"started again it exits 0 (got {code})")
        check(f"resuming from checkpoint-{step}" in text, f"it resumed from checkpoint-{step}")
        lines = [json.loads(x) for x in (out / "metrics.jsonl").read_text().splitlines()]
        steps = [x["step"] for x in lines]
        check(steps[-1] == 1000 and step + 1 in steps and steps.count(step + 1) == 1,
              "the metrics go on from the step after the checkpoint to the last step")
        check((out / "adapter" / "adapter_model.safetensors").is_file(), "the resumed run wrote the adapter")
        # 4. sample answers (#605)
        cfg = {"count": 3, "max_tokens": 48, "points": 4}
        seconds = []
        # save_minutes 0.0001: a checkpoint after (nearly) every step, so the rotation runs while training
        code, out, text = run("samples", 24, 2, samples=cfg, save_minutes=0.0001)
        check(code == 0, f"a run with sample answers exits 0 (got {code}){'' if code == 0 else chr(10) + text[-3000:]}")
        head, rounds = read_samples(out)
        check(len(head.get("prompts", [])) == 3 and all(p["source"] == "train" for p in head["prompts"])
              and head["prompts"][0]["messages"][-1] == {"role": "user", "content": "what is the answer ?"}
              and head["prompts"][0]["reference"] == "forty two .",
              "the prompts are the first 3 training rows (marked as such), each with its reference answer")
        check([(r["label"], r["step"]) for r in rounds] == [("base", 0), ("step", 3), ("step", 6), ("step", 9),
                                                             ("final", 12)],
              "one round for the base and at 25/50/75/100 % of the 12 steps")
        check(all(len(r["answers"]) == 3 and all(a["stop"] in ("eos", "length") and 0 <= a["tokens"] <= 48
                                                  for a in r["answers"]) for r in rounds),
              "each round answers every prompt, with at most 48 new tokens")
        check(any(a["text"] for r in rounds for a in r["answers"]), "the answers have text")
        steps = sorted(int(p.name.removeprefix("checkpoint-")) for p in (out / "checkpoints").glob("checkpoint-*"))
        others = [s for s in steps if s not in (3, 6, 9, 12)]
        check({3, 6, 9, 12} <= set(steps) and 1 <= len(others) <= 2 and others == sorted(others)[-2:]
              and max(others) >= 10,
              f"every sample point keeps its checkpoint (3, 6, 9, 12); the others rotate, at most the newest two "
              f"stay (got {steps})")
        seconds += [r["seconds"] for r in rounds]
        code, again, text = run("samples-again", 24, 2, samples=cfg)
        _, rounds2 = read_samples(again)
        check(code == 0 and [[a["text"] for a in r["answers"]] for r in rounds2]
              == [[a["text"] for a in r["answers"]] for r in rounds],
              "the same job with the same seed gives the same answers in every round (greedy)")
        seconds += [r["seconds"] for r in rounds2]

        def losses(out: Path) -> list[float]:
            return [json.loads(x)["loss"] for x in (out / "metrics.jsonl").read_text().splitlines()]
        code_a, plain, _ = run("dropout-plain", 24, 2, dropout=0.3)
        code_b, with_samples, _ = run("dropout-samples", 24, 2, samples=cfg, dropout=0.3)
        check(code_a == 0 and code_b == 0 and losses(plain) == losses(with_samples),
              "with dropout on, a job trains exactly as without sample answers (the same loss at every step)")
        code, out, text = run("samples-valid", 8, 1, samples={"count": 5, "max_tokens": 16, "points": 1}, valid=2)
        head, rounds = read_samples(out)
        check(code == 0 and [p["source"] for p in head["prompts"]] == ["valid", "valid"]
              and head["prompts"][0]["reference"] == "no ." and [r["label"] for r in rounds] == ["base", "final"],
              "with a validation file the prompts are its rows (2 of 5 asked), base and final rounds")

        # 5. a stop during the base round, then the resume (#605)
        stop_cfg = {"count": 5, "max_tokens": 100, "points": 2}
        code, out, text = run("samples-stop", 4, 1, samples=stop_cfg, batch=2, stop_on_prompts=True)
        check(code == 75, f"stopped during the base round it exits 75 (got {code}){'' if code == 75 else chr(10) + text[-3000:]}")
        _, rounds = read_samples(out)
        ckpts = sorted((out / "checkpoints").glob("checkpoint-*"))
        check([r["step"] for r in rounds] == [0] and [c.name for c in ckpts] == ["checkpoint-1"],
              "it finished the base round, saved checkpoint-1 and wrote no round for step 1 while stopping")
        code, out, text = run("samples-stop", 4, 1, samples=stop_cfg, batch=2)
        _, rounds = read_samples(out)
        check(code == 0 and [(r["label"], r["step"]) for r in rounds] == [("base", 0), ("step", 1), ("final", 2)],
              "started again: no second base round, the round of step 1 from its checkpoint, then the final one")
        seconds += [r["seconds"] for r in rounds]
        print(f"sample rounds: {len(seconds)}, seconds min {min(seconds):.3f} median "
              f"{sorted(seconds)[len(seconds) // 2]:.3f} max {max(seconds):.3f}", flush=True)
    print("selftest passed", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
