# Verified hardware

[繁體中文](verified-hardware.zh-TW.md)

Every release is accepted on real machines before it is tagged, not only in CI. This page lists those
machines by hardware model and each release's pass counts, starting with 1.4.3. What ran on each kind of
machine is in the README's [Tested on](../README.md#tested-on).

## How a release is accepted

- **[`scripts/accept_all.py`](../scripts/accept_all.py)**, the full regression run: every shipped feature,
  checked through the server's API, `/v1` with the official OpenAI SDK, and the web console, on a running
  server with real agents and real engines. Each check reports PASS, FAIL or SKIP with its reason; a check
  that cannot run there (for example, too little free memory on a shared card) is skipped, never counted as
  passed. The run removes what it created.
- **[`scripts/accept_vision.py`](../scripts/accept_vision.py)**, the vision models: each one deployed with
  the built-in `vision` recipe and called at `/v1/vision/*` on a known photo, then the refusals and the
  usage it records.
- The other `scripts/accept_*.py` scripts cover single features in more depth (chat with images, audio and
  video; text to speech; image and video generation); [docs/development.md](development.md) lists them.

You can run the same scripts against your own server and machines
([how](guide/how-to.md#check-a-server-end-to-end)). The raw logs of these runs are not published: they
name machines and networks. Only the hardware models and the counts are.

## The machines

| Machine | Used for |
|---|---|
| NVIDIA A100 80GB PCIe, an 8-GPU host shared with other work (Forgeyard limited to its cards by a GPU allowlist) | GPU engines: vLLM, vLLM-Omni, llama.cpp (CUDA), stable-diffusion.cpp (CUDA), speaches, the vision image |
| AMD Ryzen AI MAX+ 395 with Radeon 8060S (Strix Halo APU) | Vulkan builds of llama.cpp and stable-diffusion.cpp, and the CPU; files and images through the server, for a machine without internet |
| x86-64 machine without a GPU | CPU engines as processes and containers |
| Google Gemini (`gemini-2.5-flash`) | the cloud tier: spill, cost and budgets |

## Results per release

| Release | Run | Machines | Passed | Failed |
|---|---|---|---|---|
| 1.4.7 | full regression (`accept_all.py`, all groups) on a new 1.4.7 server with a fresh data folder and a 1.4.7 agent on the CPU; the same 36 checks skipped as for 1.4.6, for the same reasons (no GPU machine, cloud provider, second machine or container engine on this server) | the A100 host's CPU | 134 | 0 |
| 1.4.7 | the web console (`accept_all.py` console group), the same server | the same | 31 | 0 |
| 1.4.7 | the agent fix: vLLM's ROCm image in a container with the environment and `docker run` arguments the 1.4.7 agent builds sees its card (`torch.cuda.device_count()` 1; 0 before the fix) | Ryzen AI MAX+ 395 (Radeon 8060S) | 1 | 0 |
| 1.4.6 | full regression (`accept_all.py`, all groups) on a new 1.4.6 server with a fresh data folder and a 1.4.6 agent on the CPU, which publishes its replicas on its own connection address, so every replica passed the new address check; the data folder started as 0700 and the database as 0600. The lab's GPU and Ryzen agents serve the 1.6 server and did not take part: 36 checks skipped: 25 because no GPU machine, cloud provider, second machine or container engine was given; a limited key's refusal of another model, which needs a second deployment; workload templates, which run only when asked; the console group, run on its own in the next row; 4 of the key-guard binding-name checks need a second machine serving TLS; an expired key (covered by a unit test); 2 picture and speech checks that need a model this run did not deploy; 1 information line (streamed speech). Then 40 wrong passwords sent at once to one account: 5 checked (401), 35 answered 429; `/api/docs` 404 and a Content-Security-Policy on the console | the A100 host's CPU | 134 | 0 |
| 1.4.6 | the web console (`accept_all.py` console group), the same server | the same | 31 | 0 |
| 1.4.5 | full regression of 1.4.5rc1 (`accept_all.py`, 13 checks skipped), with both machines on the rc agent, so the gateway reached every replica over TLS | A100 host, x86-64 CPU machine, Gemini | 432 | 0 |
| 1.4.5 | during development: full regression after the gateway and agent supervisor were split into smaller parts (#173; 29 checks skipped) | A100 host, x86-64 CPU machine, Gemini | 380 | 0 |
| 1.4.5 | during development: Gemma 4 12B at a 16k context on vLLM 0.32, the KV cache estimate against the engine's own figure (#201): 2.091 GiB estimated, 2.09 GiB in vLLM | A100 | 1 | 0 |
| 1.4.4 | full regression (`accept_all.py`, in two runs: 233 + 163) | A100 host, x86-64 CPU machine, Ryzen AI MAX+ 395, Gemini | 396 | 0 |
| 1.4.4 | zero-shot detection and image classification (`accept_vision.py`) | A100 | 77 | 0 |
| 1.4.4 | zero-shot detection and image classification (`accept_vision.py`) | Ryzen AI MAX+ 395, on the CPU | 71 | 0 |
| 1.4.4 | text classification on vLLM 0.32: three recommended models, the key guard, the Playground | A100 | all | 0 |
| 1.4.3 | full regression (`accept_all.py`) | A100 host, x86-64 CPU machine, Ryzen AI MAX+ 395, Gemini | 303 | 0 |
| 1.4.3 | the web console (`accept_all.py` console group) | the same | 31 | 0 |

The Ryzen AI MAX+ 395 machine was not part of the 1.4.5, 1.4.6 and 1.4.7 regression runs; for 1.4.7 it checked the agent fix.

Reports from other machines are welcome: see [CONTRIBUTING.md](../CONTRIBUTING.md).
