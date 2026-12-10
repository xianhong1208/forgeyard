#!/bin/sh
# Forgeyard on one Linux host (compose.yaml next to this file): writes .env, starts the server and an
# agent for this machine, waits until the machine has joined, and prints where to go next.
#
#   sh install.sh [--address HOST] [--port 7860] [--gpu auto|nvidia|amd|cpu] [--model-dir DIR]
#
#   --address    the name or address people and other machines use for this host (default: its address
#                towards the network). It goes into PUBLIC_URL and the server certificate.
#   --port       the server's port (default 7860)
#   --gpu        which agent to start (default auto: NVIDIA when nvidia-smi sees a GPU, AMD when /dev/kfd
#                exists, else CPU only)
#   --model-dir  where models are kept on this host (default /srv/forgeyard-models)
#
# Run it with an account that may use Docker (root, or the docker group). It never overwrites .env: the
# join token in it is the one the server took on its first start. The guide: docs/guide/quick-start.md.
set -eu

ADDRESS=""
PORT=7860
GPU=auto
MODEL_DIR=/srv/forgeyard-models
WAIT_SERVER=300   # seconds: the first start makes the database and the CA
WAIT_AGENT=180

die() {
    printf 'install.sh: %s\n' "$*" >&2
    exit 1
}

while [ $# -gt 0 ]; do
    case "$1" in
        --address) [ $# -ge 2 ] || die "--address needs a value"; ADDRESS="$2"; shift 2 ;;
        --port) [ $# -ge 2 ] || die "--port needs a value"; PORT="$2"; shift 2 ;;
        --gpu) [ $# -ge 2 ] || die "--gpu needs a value"; GPU="$2"; shift 2 ;;
        --model-dir) [ $# -ge 2 ] || die "--model-dir needs a value"; MODEL_DIR="$2"; shift 2 ;;
        -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
        *) die "unknown option $1 (try --help)" ;;
    esac
done

cd "$(dirname "$0")"
[ -f compose.yaml ] || die "compose.yaml is not next to install.sh"
if [ -e .env ]; then
    die ".env already exists: Forgeyard is installed here. Start it with 'docker compose up -d'. To start over
with a new server (this deletes its data, models stay): 'docker compose down -v && rm .env', then run install.sh again."
fi

case "$PORT" in
    ''|*[!0-9]*) die "--port must be a number" ;;
esac
case "$MODEL_DIR" in
    /*) ;;
    *) die "--model-dir must be an absolute path" ;;
esac
case "$MODEL_DIR" in
    *[!A-Za-z0-9._/-]*) die "--model-dir may hold only letters, digits, '.', '_', '-' and '/'" ;;
esac

docker info >/dev/null 2>&1 || die "cannot use Docker here: run as root, or as an account in the docker group"
docker compose version >/dev/null 2>&1 || die "'docker compose' is missing: install the Docker Compose plugin"
# Docker 24 runs the images, but it does not know the health check's start interval (2 s, Docker 25+): it checks
# the starting server every 30 s, so the install waits about half a minute longer (36.7 s mean on 24.0.5, 3 runs).
DOCKER_VERSION="$(docker version --format '{{.Server.Version}}' 2>/dev/null)" || DOCKER_VERSION=""
case "$DOCKER_VERSION" in
    2[0-4].*|1[0-9].*)
        echo "Docker $DOCKER_VERSION: Forgeyard runs on it, but it checks the starting server every 30 s instead of" \
             "every 2 s (Docker 25 and newer), so this takes about half a minute longer." ;;
esac
PROJECT="${COMPOSE_PROJECT_NAME:-forgeyard}"
if docker volume inspect "${PROJECT}_server-data" >/dev/null 2>&1; then
    die "the server volume ${PROJECT}_server-data exists, but .env does not. A new .env would bring a new join token,
which that server refuses once its machine has joined. Either write .env again by hand (COMPOSE_PROFILES, PUBLIC_URL,
FORGEYARD_PORT, FORGEYARD_MODEL_DIR, and an empty FORGEYARD_JOIN_TOKEN=), or delete the old server for a new one:
docker volume rm ${PROJECT}_server-data ${PROJECT}_agent-state ${PROJECT}_ca"
fi

if [ -z "$ADDRESS" ]; then
    ADDRESS="$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)" || true
fi
if [ -z "$ADDRESS" ]; then
    ADDRESS="$(hostname -I 2>/dev/null | cut -d ' ' -f 1)" || true
fi
[ -n "$ADDRESS" ] || die "cannot find this host's address: pass --address <name or IP address>"
case "$ADDRESS" in
    *[!A-Za-z0-9.:-]*) die "--address must be a host name or an IP address" ;;
    *:*) URL_HOST="[$ADDRESS]" ;;
    *) URL_HOST="$ADDRESS" ;;
esac
PUBLIC_URL="https://$URL_HOST:$PORT"
[ "$PORT" = 443 ] && PUBLIC_URL="https://$URL_HOST"

if [ "$GPU" = auto ]; then
    if command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
        GPU=nvidia
    elif [ -e /dev/kfd ]; then
        GPU=amd
    else
        GPU=cpu
    fi
fi
EXTRA=""
case "$GPU" in
    cpu) ;;
    nvidia)
        docker info --format '{{json .Runtimes}}' 2>/dev/null | grep -q nvidia \
            || die "Docker cannot give containers NVIDIA GPUs: install the NVIDIA Container Toolkit, or use --gpu cpu"
        ;;
    amd)
        [ -e /dev/kfd ] && [ -e /dev/dri ] || die "/dev/kfd or /dev/dri is missing: install ROCm, or use --gpu cpu"
        VIDEO_GID="$(getent group video | cut -d: -f3)"
        [ -n "$VIDEO_GID" ] || die "this host has no video group"
        RENDER_GID="$(getent group render | cut -d: -f3)"
        # An older system without a render group: the video group is all the cards need. compose.yaml lists
        # two groups, so the second one is the image's own video group, by name.
        [ -n "$RENDER_GID" ] || RENDER_GID=video
        EXTRA="VIDEO_GID=$VIDEO_GID
RENDER_GID=$RENDER_GID"
        ;;
    *) die "--gpu is auto, nvidia, amd or cpu" ;;
esac

# The join token: fyj_ and 64 hex digits (256 random bits), as the server wants it.
TOKEN="fyj_$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')"
[ ${#TOKEN} -eq 68 ] || die "could not read 32 random bytes from /dev/urandom"

umask 077
cat > .env <<EOF
# Written by install.sh on $(date -u +%Y-%m-%dT%H:%MZ). Keep it: it holds the join token the server took on
# its first start. Changing FORGEYARD_JOIN_TOKEN after the machine joined stops the server's start;
# emptying it (FORGEYARD_JOIN_TOKEN=) is fine once the machine has joined.
COMPOSE_PROFILES=$GPU
PUBLIC_URL=$PUBLIC_URL
FORGEYARD_PORT=$PORT
FORGEYARD_MODEL_DIR=$MODEL_DIR
FORGEYARD_JOIN_TOKEN=$TOKEN
${EXTRA}
EOF
umask 022

if [ "$GPU" = nvidia ] && [ ! -e compose.override.yaml ]; then
    # Also pass the NVIDIA device nodes themselves, as the Machines page's docker run does: the ones
    # --gpus gives are taken away from new processes by the host's next `systemctl daemon-reload`.
    DEVICES=""
    for d in /dev/nvidiactl /dev/nvidia-uvm /dev/nvidia-uvm-tools /dev/nvidia-modeset /dev/nvidia[0-9]*; do
        [ -e "$d" ] && DEVICES="$DEVICES
      - $d"
    done
    if [ -n "$DEVICES" ]; then
        printf '# Written by install.sh: the NVIDIA device nodes of this host.\nservices:\n  agent-nvidia:\n    devices:%s\n' \
            "$DEVICES" > compose.override.yaml
    fi
fi

AGENT="agent-$GPU"
echo "==> Starting Forgeyard ($AGENT) at $PUBLIC_URL"
docker compose up -d

echo "==> Waiting for the server"
waited=0
while :; do
    id="$(docker compose ps -q server 2>/dev/null || true)"
    health="$( [ -n "$id" ] && docker inspect --format '{{.State.Health.Status}}' "$id" 2>/dev/null || true)"
    [ "$health" = healthy ] && break
    if [ "$waited" -ge "$WAIT_SERVER" ]; then
        docker compose logs --tail 40 server >&2 || true
        die "the server is not healthy after ${WAIT_SERVER} s (its log is above)"
    fi
    sleep 2
    waited=$((waited + 2))
done

echo "==> Waiting for this machine to join"
waited=0
while ! docker compose logs "$AGENT" 2>/dev/null | grep -q "Connected to https://"; do
    if [ "$waited" -ge "$WAIT_AGENT" ]; then
        docker compose logs --tail 40 "$AGENT" >&2 || true
        die "the agent has not connected after ${WAIT_AGENT} s (its log is above)"
    fi
    sleep 2
    waited=$((waited + 2))
done

FINGERPRINT="$(docker compose logs server 2>/dev/null | sed -n 's/.*CA fingerprint \(sha256:[0-9a-f]*\).*/\1/p' | tail -n 1)"
SETUP="$(docker compose exec -T server cat /data/secrets.json 2>/dev/null | sed -n 's/.*"SETUP_TOKEN": *"\([^"]*\)".*/\1/p')"

echo
echo "Forgeyard is running, and this machine has joined it."
echo
echo "  Console:         $PUBLIC_URL"
echo "  CA fingerprint:  ${FINGERPRINT:-see 'docker compose logs server'}"
if [ -n "$SETUP" ]; then
    echo "  Create the owner: $PUBLIC_URL/setup with the setup token"
    echo
    echo "      $SETUP"
fi
echo
echo "Your browser warns about the certificate the first time: Forgeyard made its own certificate authority."
echo "After setup, Trust this server (account menu) installs it; compare the fingerprint above."
echo "Logs: docker compose logs -f server $AGENT"
