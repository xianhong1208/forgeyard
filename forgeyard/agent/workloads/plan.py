"""How a replica is started: its environment and its command line, as pure functions.

Everything that decides what a workload can see lives here, so it can be tested without
starting anything:

- **The environment starts empty.** Never `os.environ`: the agent's own variables, tokens and
  credentials stay with the agent. A process gets PATH, HOME, LANG, USER/LOGNAME, what the spec
  declares, its GPU variables, its ports and FORGEYARD_* identity. A container gets only what
  the spec declares plus its GPU variables and identity (its image supplies the rest).
- **GPUs:** only the assigned cards, by UUID where the tools accept one.
"""

from __future__ import annotations

import re
from typing import Optional

BASIC_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
WRAPPER_NAME = "forgeyard-replica"
_PORT_REF = re.compile(r"\$\{(PORT(?:_[A-Z0-9_]+)?|MODEL_PATH|MODEL_FILE|MODEL_HUB|BIND_ADDRESS"
                       r"|ADAPTER_PATH_[0-9]{1,2}|TRAIN_IN|TRAIN_OUT)\}")


def port_var(name: str) -> str:
    return "PORT_" + re.sub(r"[^A-Z0-9]", "_", name.upper())


def _nvidia(gpus: list[dict]) -> list[dict]:
    return [g for g in gpus if g.get("vendor") == "nvidia"]


def _amd(gpus: list[dict]) -> list[dict]:
    return [g for g in gpus if g.get("vendor") == "amd"]


def needs_kfd(gpus: list[dict]) -> bool:
    """A container with AMD cards gets /dev/kfd (ROCm's compute interface) unless every card was
    given for an engine that uses only the render node (Vulkan: `"kfd": false`)."""
    return any(g.get("kfd", True) is not False for g in _amd(gpus))


def nvidia_ids(gpus: list[dict]) -> list[str]:
    """UUIDs ("GPU-…"), else indices. A UUID names one physical card whatever the enumeration
    order: CUDA numbers cards fastest-first by default, NVML and nvidia-smi by PCI bus, so an
    index can point at a different card in CUDA than the one Forgeyard assigned."""
    return [g.get("uuid") or str(g["index"]) for g in _nvidia(gpus)]


def amd_ids(gpus: list[dict]) -> list[str]:
    """ROCr UUIDs ("GPU-<KFD unique_id>"), else indices."""
    out = []
    for g in _amd(gpus):
        rocr = (g.get("detail") or {}).get("rocr_uuid") or g.get("rocr_uuid")
        out.append(rocr or str(g["index"]))
    return out


def gpu_env(gpus: list[dict], runtime: str) -> dict[str, str]:
    """GPU visibility variables. With no GPUs every vendor's list is empty, so CUDA and ROCm
    libraries see no device at all.

    NVIDIA: CUDA_VISIBLE_DEVICES and NVIDIA_VISIBLE_DEVICES hold the assigned UUIDs, with
    CUDA_DEVICE_ORDER=PCI_BUS_ID. AMD: ROCR_VISIBLE_DEVICES (the lowest layer, honoured by HIP,
    OpenCL and everything on ROCr) holds the ROCr UUIDs; HIP then numbers the visible cards 0..n-1,
    so HIP_VISIBLE_DEVICES lists exactly those. Inside a container the engine already hides the
    other cards and renumbers from 0, so there only NVIDIA_VISIBLE_DEVICES is set (the NVIDIA
    runtime reads it) and CUDA_/ROCR_ variables are left to the image when cards are assigned. HIP also reads
    CUDA_VISIBLE_DEVICES, so it is never "" for a container with AMD cards.
    """
    nv, amd = nvidia_ids(gpus), amd_ids(gpus)
    env: dict[str, str] = {}
    if runtime == "container":
        # A CUDA base image declares NVIDIA_VISIBLE_DEVICES=all; on a host whose default Docker
        # runtime is nvidia that alone would expose every card. Always overridden.
        env["NVIDIA_VISIBLE_DEVICES"] = ",".join(nv) if nv else "void"
        # HIP reads CUDA_VISIBLE_DEVICES too: "" would hide the AMD cards given to this container (a ROCm engine then
        # sees 0 devices). With AMD cards the engine passes only those, so no list is needed.
        if not nv and not amd:
            env["CUDA_VISIBLE_DEVICES"] = ""
        if not amd:
            env["ROCR_VISIBLE_DEVICES"] = ""
            env["HIP_VISIBLE_DEVICES"] = ""
        return env
    env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
    env["CUDA_VISIBLE_DEVICES"] = ",".join(nv)
    env["NVIDIA_VISIBLE_DEVICES"] = ",".join(nv) if nv else "void"
    env["ROCR_VISIBLE_DEVICES"] = ",".join(amd)
    env["HIP_VISIBLE_DEVICES"] = ",".join(str(i) for i in range(len(amd)))
    return env


LOOPBACK = "127.0.0.1"


def guarded(ports: list[dict]) -> bool:
    """A replica behind the agent's key guard: its ports carry an `internal` loopback port, where
    the engine listens, while the guard listens on `host_port` (see guard.py)."""
    return any(p.get("internal") for p in ports)


def listen_port(p: dict) -> int:
    """Where the process itself must listen: the internal loopback port when guarded."""
    return int(p.get("internal") or p["host_port"])


def port_env(ports: list[dict], runtime: str) -> dict[str, str]:
    """PORT (the first) and PORT_<NAME>: the host port for a process, which must listen on it (the
    internal loopback port when the replica is guarded). A container keeps its own port; the engine
    maps the host port to it."""
    env: dict[str, str] = {}
    for i, p in enumerate(ports):
        value = str(listen_port(p) if runtime == "process" else p.get("port") or p["host_port"])
        env[port_var(p["name"])] = value
        if i == 0:
            env["PORT"] = value
    return env


def identity_env(replica_id: str, workload: str, ordinal: int) -> dict[str, str]:
    return {"FORGEYARD_REPLICA": replica_id, "FORGEYARD_WORKLOAD": workload, "FORGEYARD_REPLICA_INDEX": str(ordinal)}


def _filled(spec_env: dict[str, str], values: Optional[dict[str, str]]) -> dict[str, str]:
    """Model replicas (M3): ${PORT}, ${MODEL_PATH}… in the recipe's environment values too."""
    if not values:
        return dict(spec_env)
    return {k: substitute([v], values)[0] for k, v in spec_env.items()}


def process_env(spec_env: dict[str, str], gpus: list[dict], ports: list[dict], *, home: str, user: str,
                replica_id: str, workload: str, ordinal: int, extra: Optional[dict[str, str]] = None,
                secret: Optional[dict[str, str]] = None) -> dict[str, str]:
    """`secret`: a model replica's internal key ({VLLM_API_KEY: …}, M4). Only ever placed in the
    environment, which other users cannot read (/proc/<pid>/environ is the owner's and root's),
    never in the arguments, which everyone sees in `ps`."""
    env = {"PATH": BASIC_PATH, "HOME": home, "LANG": "C.UTF-8", "USER": user, "LOGNAME": user}
    ports_env = port_env(ports, "process")
    env.update(_filled(spec_env, {**ports_env, **extra} if extra else None))  # reserved names cannot be declared
    env.update(secret or {})
    env.update(gpu_env(gpus, "process"))
    env.update(ports_env)
    env.update(identity_env(replica_id, workload, ordinal))
    return env


def container_env(spec_env: dict[str, str], gpus: list[dict], ports: list[dict], *, replica_id: str,
                  workload: str, ordinal: int, extra: Optional[dict[str, str]] = None,
                  secret: Optional[dict[str, str]] = None, cache: Optional[dict[str, str]] = None) -> dict[str, str]:
    """`secret` goes into the 0600 env file the engine CLI reads (--env-file), never into `-e`
    arguments of the `docker run` command line. `cache` (1.5.0): the engine cache's variable and its mount."""
    ports_env = port_env(ports, "container")
    env = _filled(spec_env, {**ports_env, **extra} if extra else None)
    env.update(cache or {})
    env.update(secret or {})
    env.update(gpu_env(gpus, "container"))
    env.update(ports_env)
    env.update(identity_env(replica_id, workload, ordinal))
    return env


def substitute(args: list[str], env: dict[str, str], extra: Optional[dict[str, str]] = None) -> list[str]:
    """${PORT} and ${PORT_<NAME>} in arguments become the assigned ports, ${BIND_ADDRESS} the address
    to listen on (127.0.0.1 behind the key guard), and for model replicas ${MODEL_PATH}, ${MODEL_FILE}
    and ${MODEL_HUB} the model's paths (1.7.2: ${ADAPTER_PATH_<i>} its LoRA adapters'); nothing else is expanded."""
    values = {**env, **(extra or {})}
    return [_PORT_REF.sub(lambda m: values.get(m.group(1), m.group(0)), a) for a in args]


def training_values(indir: str, outdir: str, *, container: bool) -> dict[str, str]:
    """What ${TRAIN_IN} and ${TRAIN_OUT} become (1.8.1, #577): the mounts in a container, the directories for a process."""
    from forgeyard.machines.protocol import TRAIN_IN_MOUNT, TRAIN_IN_VAR, TRAIN_OUT_MOUNT, TRAIN_OUT_VAR

    if container:
        return {TRAIN_IN_VAR: TRAIN_IN_MOUNT, TRAIN_OUT_VAR: TRAIN_OUT_MOUNT}
    return {TRAIN_IN_VAR: indir, TRAIN_OUT_VAR: outdir}


def model_values(paths: dict, *, container: bool, model: dict, bind: str,
                 adapter_paths: Optional[list] = None) -> dict[str, str]:
    """What ${MODEL_*} and ${BIND_ADDRESS} become: the read-only mount inside a container, the
    cache directory for a process; (1.7.2) ${ADAPTER_PATH_<i>}, the i-th LoRA adapter's directory."""
    from forgeyard.machines.protocol import ADAPTER_PATH_VAR
    from forgeyard.models import sources

    adapters = model.get("adapters") or []
    if container:
        c = sources.container_paths(model)
        out = {"MODEL_PATH": c["path"], "MODEL_HUB": c["hub"], "BIND_ADDRESS": "0.0.0.0"}
        if c["file"]:
            out["MODEL_FILE"] = c["file"]
        for i, a in enumerate(adapters):
            out[ADAPTER_PATH_VAR.format(i)] = sources.adapter_container_paths(a, i)["path"]
        return out
    out = {"MODEL_PATH": paths["path"], "MODEL_HUB": paths.get("hub") or paths["path"], "BIND_ADDRESS": bind}
    if paths.get("file"):
        out["MODEL_FILE"] = paths["file"]
    for i, p in enumerate(adapter_paths or []):
        out[ADAPTER_PATH_VAR.format(i)] = p["path"]
    return out


def ulimits(memory: Optional[int], gpus: list[dict]) -> list[str]:
    """Limits for the fallback without a systemd scope. No core dumps. A memory cap is an
    address-space limit (RLIMIT_AS), which GPU runtimes break (CUDA and ROCm reserve huge virtual
    ranges), so it is only applied to workloads without GPUs. CPU cannot be capped this way."""
    out = ["-c 0"]
    if memory and not gpus:
        out.append(f"-v {max(1, memory // 1024)}")
    return out


def process_argv(exe: str, args: list[str], exit_file: str, limits: list[str]) -> list[str]:
    """`sh` runs the program and writes its exit code to a file. The agent waits for its own
    children, but after an agent restart the processes it adopts are no longer its children;
    the file is how it still learns how they ended."""
    script = "f=$1; shift; "
    script += "".join(f"ulimit {lim} || exit 125; " for lim in limits)
    script += '"$@"; c=$?; printf %s "$c" > "$f" 2>/dev/null; exit $c'
    return ["/bin/sh", "-c", script, WRAPPER_NAME, exit_file, exe, *args]


def systemd_argv(unit: str, *, cpu: Optional[float], memory: Optional[int], uid: int, gid: int,
                 groups: list[int], inner: list[str]) -> list[str]:
    """A transient systemd scope (cgroup) with CPU and memory limits, then drop to the workload
    user with setpriv. Used when the agent runs as root on a systemd host."""
    argv = ["systemd-run", "--scope", "--quiet", "--collect", f"--unit={unit}"]
    if memory:
        argv += ["-p", f"MemoryMax={memory}", "-p", "MemorySwapMax=0"]
    if cpu:
        argv += ["-p", f"CPUQuota={int(round(cpu * 100))}%"]
    argv += ["--", "setpriv", f"--reuid={uid}", f"--regid={gid}"]
    argv += [f"--groups={','.join(str(g) for g in groups)}"] if groups else ["--clear-groups"]
    return argv + ["--", *inner]


def container_name(workload: str, replica_id: str) -> str:
    return f"fy-{workload}-{replica_id[:12]}"


# 1.6.9 (#428): /dev/shm for every container. Docker and Podman give 64 MiB by default; vLLM on 2 GPUs needs 160 MiB
# of shared memory between its processes and refuses to start without it. A tmpfs limit, not a reservation: memory is
# used only when the engine writes there. 2 GiB leaves room for more GPUs; --ipc=host would share the host's IPC
# namespace instead, which we do not want.
SHM_SIZE = "2g"

# 1.7 (#461): no container joins the engine's default network, where every other container on the host can reach an
# engine's own port past the key guard. Docker: one bridge for every replica, with inter-container traffic off (one
# network, so many replicas never run out of Docker's address pools, about 30 networks by default). Podman (whose
# bridges know no such option): a network of the replica's own, isolated from every other bridge (`isolate=strict`,
# netavark 1.7, Podman 4.6). A published port still reaches the container, from the host.
REPLICA_NETWORK = "forgeyard-replicas"
NO_ICC = "com.docker.network.bridge.enable_icc"
NETWORK_LABEL = "forgeyard.network"


def replica_network(podman: bool, name: str) -> str:
    """The network the container `name` joins: Podman's own per replica (named as the container), Docker's shared."""
    return name if podman else REPLICA_NETWORK


def network_create_argv(engine: str, *, podman: bool, network: str, agent_id: str) -> list[str]:
    """`network create` for replica_network: labelled, so an agent finds what it made (Podman's, to remove them)."""
    argv = [engine, "network", "create", "--driver", "bridge"]
    if podman:
        argv += ["--opt", "isolate=strict", "--label", f"{NETWORK_LABEL}=replica",
                 "--label", f"forgeyard.agent={agent_id}"]
    else:
        argv += ["--opt", f"{NO_ICC}=false", "--label", f"{NETWORK_LABEL}=replicas"]
    return argv + [network]


def network_isolates(podman: bool, inspected: dict) -> bool:
    """Whether a network, as `network inspect` shows it, keeps its containers from each other and from every other
    container: Docker's shared bridge must have inter-container traffic off (one of the same name made by someone
    else may not), Podman's own must be isolated strictly."""
    options = inspected.get("Options") or inspected.get("options") or {}
    if podman:
        return str(options.get("isolate", "")).lower() == "strict"
    return (inspected.get("Driver") == "bridge" and str(options.get(NO_ICC, "")).lower() == "false")


def container_run_argv(engine: str, *, name: str, image: str, command: Optional[list[str]], args: list[str],
                       env_file: str, labels: dict[str, str], ports: list[dict], bind: str,
                       cpu: Optional[float], memory: Optional[int], gpus: list[dict], gpu_mode: Optional[str],
                       render_devices: list[str], render_gids: list[int], log_max_bytes: int,
                       network: str, mounts: Optional[list[tuple[str, str]]] = None,
                       cache_mount: Optional[tuple[str, str]] = None,
                       out_mount: Optional[tuple[str, str]] = None) -> list[str]:
    """`docker run` / `podman run`. No --privileged, ever; no new privileges; only the assigned
    cards; host ports bound to one address (the agent's own on the network to the server), or, for
    a guarded replica, to loopback on its internal port (the agent's guard holds the published one).
    The volumes mounted are a model's cache entry, read-only (M3), and (1.5.0) at most one writable
    directory, the replica's own engine cache (`cache_mount`, agent/workloads/enginecache.py), or (1.8.1) a training
    job's output directory (`out_mount`, agent/workloads/training.py). /dev/shm is SHM_SIZE.
    `network` (1.7, #461): replica_network, never the engine's default one."""
    argv = [engine, "run", "-d", "--name", name, "--security-opt", "no-new-privileges", "--restart", "no",
            "--env-file", env_file]
    for key, value in sorted(labels.items()):
        argv += ["--label", f"{key}={value}"]
    size = f"{max(1, log_max_bytes // 2 // 1024**2)}m"
    if engine.endswith("podman"):
        argv += ["--log-driver", "k8s-file", "--log-opt", f"max-size={size}"]
    else:
        argv += ["--log-driver", "json-file", "--log-opt", f"max-size={size}", "--log-opt", "max-file=2"]
    argv += ["--shm-size", SHM_SIZE, "--network", network]
    for p in ports:
        if p.get("internal"):
            argv += ["-p", f"{LOOPBACK}:{p['internal']}:{p['port']}/tcp"]
        else:
            argv += ["-p", f"{bind}:{p['host_port']}:{p['port']}/tcp"]
    for host, inside in mounts or []:
        argv += ["--mount", f"type=bind,source={host},target={inside},ro=true"]
    for writable in (cache_mount, out_mount):
        if writable is not None:
            argv += ["--mount", f"type=bind,source={writable[0]},target={writable[1]}"]
    if cpu:
        argv += ["--cpus", f"{cpu:g}"]
    if memory:
        argv += ["--memory", str(memory)]
    nv = nvidia_ids(gpus)
    if nv:
        if gpu_mode == "cdi":
            for ident in nv:
                argv += ["--device", f"nvidia.com/gpu={ident}"]
        else:
            # The quotes are part of the value: docker splits --gpus on commas otherwise.
            argv += ["--gpus", f'"device={",".join(nv)}"']
    if _amd(gpus):
        if needs_kfd(gpus):
            argv += ["--device", "/dev/kfd"]
        for dev in render_devices:
            argv += ["--device", dev]
        for gid in render_gids:
            argv += ["--group-add", str(gid)]
    if command:
        argv += [f"--entrypoint={command[0]}"]
    argv.append(image)
    if command:
        argv += command[1:]
    return argv + list(args)


def env_file_text(env: dict[str, str]) -> str:
    # The spec refuses newlines in values, so one line per variable is exact.
    return "".join(f"{k}={v}\n" for k, v in env.items())
