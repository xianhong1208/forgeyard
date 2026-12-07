#!/usr/bin/env bash
# Times the single-host install (compose/install.sh) three times, each from a clean folder and new volumes, on a
# host with Docker. Run it from a Forgeyard checkout, as an account that may use Docker:
#
#   scripts/time_single_host_install.sh [RUNS]
#
# Each run gets its own compose project (fy-timing-<n>), the CPU profile, port $PORT (default 7990, so a server on
# 7860 is not disturbed) and a model folder under its own temporary folder; `docker compose down -v` removes it
# afterwards. Nothing else on the host is touched, and no image is removed.
#
# Pull time is measured once, before the runs, with `docker compose pull`, only when the images are not on the host
# yet (images built here, such as forgeyard:timing, are on no registry: then the pull is skipped). "Pull included" is that pull plus each
# run's install time; the runs themselves start with the images present.
#
# Images: the release's (compose.yaml's defaults), or local builds of this checkout:
#   docker build -f Dockerfile.server -t forgeyard:timing . && docker build -f Dockerfile.agent -t forgeyard-agent:timing .
#   FORGEYARD_SERVER_IMAGE=forgeyard:timing FORGEYARD_AGENT_IMAGE=forgeyard-agent:timing scripts/time_single_host_install.sh
#
# Phases per run (seconds from the start of install.sh): compose up returned, server healthy, machine connected
# (install.sh done). Not included: creating the owner, adding and downloading a model, the first answer.
set -euo pipefail

RUNS="${1:-3}"
PORT="${PORT:-7990}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mktemp -d)"
echo "Results in $OUT"

now() { date +%s.%N; }
elapsed() { awk -v a="$1" -v b="$2" 'BEGIN { printf "%.1f", b - a }'; }

# The Docker version decides the health check's pace (2 s on 25+, 30 s before), so it goes into the summary.
DOCKER_VERSION="$(docker version --format '{{.Server.Version}}' 2>/dev/null)" || DOCKER_VERSION=unknown

# -------------------------------------------------------------- pull, once
PULL_DIR="$OUT/pull"
mkdir -p "$PULL_DIR"
cp "$ROOT/compose/compose.yaml" "$PULL_DIR/"
images=$(cd "$PULL_DIR" && PUBLIC_URL=https://127.0.0.1 FORGEYARD_JOIN_TOKEN=x COMPOSE_PROFILES=cpu \
    docker compose config --images | sort -u) || images=""
present=yes
[ -n "$images" ] || present=unknown
for image in $images; do
    docker image inspect "$image" >/dev/null 2>&1 || present=no
done
PULL=""
if [ "$present" = yes ]; then
    # Images built here (forgeyard:timing) exist on no registry: a pull would only fail. Nothing to measure.
    echo "pull: skipped (the images are already on this host)"
else
    start=$(now)
    (cd "$PULL_DIR" && PUBLIC_URL=https://127.0.0.1 FORGEYARD_JOIN_TOKEN=x COMPOSE_PROFILES=cpu \
        docker compose pull --ignore-buildable 2>&1 | tail -n 3) || echo "pull failed"
    PULL=$(elapsed "$start" "$(now)")
    echo "pull: ${PULL} s (images already present before: $present)"
fi

# -------------------------------------------------------------- the runs
printf 'run\tup_returned_s\tserver_healthy_s\tmachine_connected_s\n' > "$OUT/runs.tsv"
for n in $(seq 1 "$RUNS"); do
    dir="$OUT/run-$n"
    mkdir -p "$dir"
    cp "$ROOT/compose/compose.yaml" "$ROOT/compose/install.sh" "$dir/"
    export COMPOSE_PROJECT_NAME="fy-timing-$n"
    start=$(now)
    (cd "$dir" && sh install.sh --address 127.0.0.1 --port "$PORT" --gpu cpu --model-dir "$dir/models" 2>&1) |
        while IFS= read -r line; do printf '%s %s\n' "$(now)" "$line"; done > "$dir/install.log" || true
    at() { awk -v s="$start" -v p="$1" 'index($0, p) { printf "%.1f", $1 - s; exit }' "$dir/install.log"; }
    up=$(at "==> Waiting for the server")
    healthy=$(at "==> Waiting for this machine to join")
    connected=$(at "Forgeyard is running")
    printf '%s\t%s\t%s\t%s\n' "$n" "$up" "$healthy" "$connected" | tee -a "$OUT/runs.tsv"
    [ -n "$connected" ] || echo "run $n did not finish: see $dir/install.log"
    (cd "$dir" && docker compose down -v >/dev/null 2>&1) || true
    # The agent made the model folder's contents as root; nothing was downloaded, so this only removes empty folders.
    [ "$(id -u)" = 0 ] && rm -rf "$dir/models"
done
unset COMPOSE_PROJECT_NAME

# -------------------------------------------------------------- summary
awk -F'\t' -v pull="$PULL" -v present="$present" -v docker="$DOCKER_VERSION" 'NR > 1 && $4 != "" {
        n++; s += $4; if (min == "" || $4 < min) min = $4; if ($4 > max) max = $4 }
    END {
        if (!n) { print "no run finished"; exit 1 }
        printf "Docker %s\n", docker
        printf "install (pull excluded): %d runs, mean %.1f s, min %.1f s, max %.1f s, spread %.1f s\n", n, s / n, min, max, max - min
        if (pull != "") printf "pull: %.1f s (images present before: %s)\n", pull, present
        if (present == "no" && pull != "") printf "install (pull included): mean %.1f s\n", pull + s / n
        else print "install (pull included): not measured (the images were already on this host)"
    }' "$OUT/runs.tsv" | tee "$OUT/summary.txt"
