# Forgeyard's trainer (1.8.1, #41): the image of the built-in trainer recipe (forgeyard/recipes/trainers/trl-lora.yaml),
# which runs one LoRA or QLoRA fine-tuning job with TRL's SFTTrainer and PEFT (forgeyard_train.py has the contract).
# One image per hardware:
#
#   docker build -t forgeyard-train:<version> images/train                                # CPU, amd64 + arm64
#   docker build -t forgeyard-train:<version>-cuda --build-arg VARIANT=cuda images/train   # NVIDIA, amd64
#   docker build -t forgeyard-train:<version>-rocm --build-arg VARIANT=rocm images/train   # AMD, amd64
#   docker run --rm -v <base>:/models/base:ro -v <in>:/job/in:ro -v <out>:/job/out forgeyard-train:<version> \
#     --job /job/in/job.json --model /models/base --data /job/in --out /job/out           # what the recipe runs
#
# The dependencies are pinned with hashes (requirements-*.txt, from compile.sh), the base image by digest. The CUDA
# variant runs torch +cu130: NVIDIA driver 580 or newer. Licences: torch BSD-3-Clause; transformers, PEFT, TRL,
# accelerate and datasets Apache-2.0; bitsandbytes MIT. No model is baked in: the base comes from the machine's model
# cache, read-only. It needs no network (HF_HUB_OFFLINE) and runs as an unprivileged user; /job/out must be writable
# by it (the agent makes that directory for it). The CUDA and ROCm variants also carry a C compiler (gcc, libc6-dev):
# Triton, which TRL's chunked log-prob kernel runs on there, compiles a small C stub on its first GPU use (#654);
# selftest.py builds that stub, so a CPU run of the self-test fails when the compiler is missing.

FROM python:3.13-slim-trixie@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90 AS base

FROM base AS deps
ARG VARIANT=cpu
COPY requirements-cpu.txt requirements-cuda.txt requirements-rocm.txt /tmp/
RUN set -eu; \
    case "$VARIANT" in \
      cpu) index=https://download.pytorch.org/whl/cpu ;; \
      cuda) index=https://download.pytorch.org/whl/cu130 ;; \
      rocm) index=https://download.pytorch.org/whl/rocm7.2 ;; \
      *) echo "VARIANT must be cpu, cuda or rocm" >&2; exit 1 ;; \
    esac; \
    python -m venv /opt/train; \
    /opt/train/bin/pip install --no-cache-dir --disable-pip-version-check --require-hashes \
      --extra-index-url "$index" -r "/tmp/requirements-$VARIANT.txt"

FROM base
ARG VARIANT=cpu
ARG VERSION=dev
LABEL org.opencontainers.image.title="Forgeyard trainer" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.version="${VERSION}" \
      org.forgeyard.train.variant="${VARIANT}"
# hadolint ignore=DL3008
RUN set -eu; \
    if [ "$VARIANT" != cpu ]; then \
      apt-get update; \
      apt-get install -y --no-install-recommends gcc libc6-dev; \
      rm -rf /var/lib/apt/lists/*; \
    fi
COPY --from=deps /opt/train /opt/train
COPY forgeyard_train.py tinymodel.py selftest.py /app/
RUN useradd --system --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin train
USER 10001
ENV PYTHONUNBUFFERED=1 HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 HF_HOME=/tmp/hf TRITON_CACHE_DIR=/tmp/triton
HEALTHCHECK NONE
ENTRYPOINT ["/opt/train/bin/python", "/app/forgeyard_train.py"]
