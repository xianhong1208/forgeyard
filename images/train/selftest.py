"""The trainer run for real on a CPU (1.8.1, #41): a tiny random chat model (tinymodel.py), a small dataset, and
forgeyard_train.py as the agent starts it. Exits 0 when every check holds, 1 with the first that does not.

    python selftest.py [--program "<command that runs forgeyard_train.py>"]

Checks (what the server and the agent rely on):
0. where Triton is installed (the CUDA and ROCm images), the C stub its GPU driver compiles on first use builds here,
   with the image's own compiler, C library headers and Python headers (#654: TRL's chunked log-prob kernel runs on
   Triton on CUDA, and an image without a C compiler failed every GPU job at step 0 while this CPU test passed);
1. a LoRA run exits 0 and leaves adapter/ with exactly adapter_config.json and adapter_model.safetensors, whose config
   names the base's repository, saves no whole module, and targets linear layers by their short names; metrics.jsonl
   has one line per step with a loss; result.json counts the steps and the tokens;
2. stopped with SIGTERM while it trains, it exits 75 and leaves a checkpoint;
3. started again on the same out directory, it resumes from that checkpoint (the metrics go on from the next step)
   and exits 0 with the adapter.

Needs the trainer's own environment (images/train/requirements-*.txt). CI runs it in the CPU venv, in the built CPU
image and in the built CUDA image (`--program "docker run …"` is not used: the image's own python runs it there).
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


def job(epochs: int) -> dict:
    return {"job": "ftjob-selftest", "base_repo": "forgeyard/tiny-chat", "method": "lora",
            "hyperparameters": {"n_epochs": epochs, "batch_size": 4, "learning_rate": 0.001, "lora_rank": 8,
                                "lora_alpha": 16, "lora_dropout": 0.0},
            "micro_batch": 2, "max_length": 64, "seed": 1, "save_minutes": 15, "validation": False}


def check(ok: bool, what: str) -> None:
    if not ok:
        print(f"FAIL: {what}", flush=True)
        sys.exit(1)
    print(f"ok: {what}", flush=True)


def triton_builds() -> None:
    """Compile each installed Triton GPU backend's driver.c as Triton does on its first GPU use, minus the GPU library:
    the shared object is linked but not loaded, so libcuda or libamdhip64 need not be there. Fails on a missing compiler
    (Triton's own "Failed to find C compiler"), missing libc headers or a missing Python.h."""
    try:
        import triton.backends
        from triton.runtime.build import compile_so_from_file
    except ImportError:
        print("ok: no Triton here, so nothing compiles C at run time", flush=True)
        return
    backends = sorted(p for p in Path(triton.backends.__file__).parent.iterdir() if (p / "driver.c").is_file())
    check(bool(backends), "Triton has a GPU backend with a driver.c")
    for backend in backends:
        try:
            compile_so_from_file(str(backend / "driver.c"), f"selftest_{backend.name}_utils",
                                 include_dirs=[str(backend / "include")])
        except Exception as e:   # what a GPU job would hit at step 0
            check(False, f"Triton's {backend.name} driver stub compiles ({type(e).__name__}: {e})")
        check(True, f"Triton's {backend.name} driver stub compiles")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--program", default=f"{shlex.quote(sys.executable)} {shlex.quote(str(HERE / 'forgeyard_train.py'))}")
    args = ap.parse_args()
    program = shlex.split(args.program)
    triton_builds()
    sys.path.insert(0, str(HERE))
    import tinymodel

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        model = tinymodel.make(root / "model")

        def run(name: str, n_rows: int, epochs: int, stop_after: float | None = None) -> tuple[int, Path, str]:
            inn, out = root / name / "in", root / name / "out"
            inn.mkdir(parents=True, exist_ok=True)
            (inn / "train.jsonl").write_text(rows(n_rows))
            (inn / "job.json").write_text(json.dumps(job(epochs)))
            argv = program + ["--job", str(inn / "job.json"), "--model", str(model), "--data", str(inn),
                              "--out", str(out)]
            log = (root / f"{name}.log").open("a")
            p = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)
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
    print("selftest passed", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
