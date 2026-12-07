#!/usr/bin/env bash
# Smoke test of the single-host install (CI, after building both images): compose/install.sh and
# compose/compose.yaml with real Docker, CPU profile, then each piece of the split state missing or changed:
#   1. install: the server healthy, this machine joined with the .env token, the owner set up with the
#      setup token install.sh printed, the join token in no log;
#   2. down and up again: the same machine comes back, the used token is not taken again;
#   3. the token in .env changed after the join: the server refuses to start and says why; set back, or emptied,
#      it starts;
#   4. the server's data lost, the agent's state kept: the agent refuses the new CA, loudly;
#   5. `down -v`, .env removed, install.sh again: a new install; then its agent's state lost: the join is
#      refused (the token is used up), and a join token from the Machines page with `docker compose run … join`
#      brings the machine back.
#
#   scripts/single_host_smoke.sh forgeyard:ci forgeyard-agent:ci
set -euo pipefail

export FORGEYARD_SERVER_IMAGE="${1:?usage: $0 SERVER_IMAGE AGENT_IMAGE}"
export FORGEYARD_AGENT_IMAGE="${2:?usage: $0 SERVER_IMAGE AGENT_IMAGE}"
PORT="${PORT:-7899}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
export COMPOSE_PROJECT_NAME="fy-smoke-onehost-$$"
URL="https://127.0.0.1:$PORT"
PASSWORD="amber-harbor-7316"

cleanup() {
    (cd "$WORK" && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
    # The agent runs as root and makes the model folder's contents root's: emptied from a container.
    if [ -d "$WORK/models" ]; then
        docker run --rm --entrypoint sh -v "$WORK/models:/models" "$FORGEYARD_AGENT_IMAGE" -c 'rm -rf /models/* /models/.[!.]*'
    fi
    rm -rf "$WORK"
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    (cd "$WORK" && docker compose ps -a && docker compose logs --tail 60) >&2 || true
    exit 1
}

# wait_for SECONDS DESCRIPTION COMMAND...: until COMMAND succeeds
wait_for() {
    local limit="$1" what="$2"
    shift 2
    local start=$SECONDS
    until "$@" >/dev/null 2>&1; do
        (( SECONDS - start < limit )) || fail "$what (after ${limit} s)"
        sleep 2
    done
}

# grep without -q reads to the end: an early exit would fail the pipeline (pipefail) on docker's SIGPIPE
logs_have() { docker compose logs "$1" 2>&1 | grep -F -- "$2" >/dev/null; }
token() { sed -n 's/^FORGEYARD_JOIN_TOKEN=//p' .env; }

# api METHOD PATH [JSON]: the console's API as the owner (signs in first), printing the JSON answer
api() {
    python3 - "$URL" "$WORK/ca.pem" "$PASSWORD" "$@" <<'EOF'
import http.cookiejar, json, ssl, sys, urllib.error, urllib.request
base, ca, password, method, path = sys.argv[1:6]
body = sys.argv[6] if len(sys.argv) > 6 else None
opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=ca)),
                                     urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(m, p, data=None):
    req = urllib.request.Request(base + p, method=m, data=data.encode() if data else None,
                                 headers={"Content-Type": "application/json", "X-Forgeyard": "1", "Origin": base})
    with opener.open(req) as r:
        return json.loads(r.read() or b"null")
call("POST", "/api/auth/login", json.dumps({"username": "owner", "password": password}))
print(json.dumps(call(method, path, body)))
EOF
}

machines() { api GET /api/machines | python3 -c 'import json,sys; print(" ".join(sorted(m["name"]+":"+m["status"] for m in json.load(sys.stdin)["machines"])))'; }
online_count() { [ "$(machines | tr ' ' '\n' | grep -c ':online$')" = "$1" ]; }

cp "$ROOT/compose/compose.yaml" "$ROOT/compose/install.sh" "$WORK/"
cd "$WORK"

echo "==> 1. install"
docker compose config -q 2>/dev/null && fail "compose.yaml must need .env (FORGEYARD_JOIN_TOKEN, PUBLIC_URL)"
sh install.sh --address 127.0.0.1 --port "$PORT" --gpu cpu --model-dir "$WORK/models" | tee install.out
[ "$(stat -c %a .env)" = 600 ] || fail ".env is not mode 0600"
docker compose config -q || fail "docker compose config refuses the file with .env"
docker compose exec -T server cat /data/tls/ca.crt > ca.pem
SETUP="$(grep -A 2 'Create the owner' install.out | tail -n 1 | tr -d ' ')"
[ -n "$SETUP" ] || fail "install.sh printed no setup token"
grep -qF "$(token)" install.out && fail "install.sh printed the join token"
python3 - "$URL" ca.pem "$SETUP" "$PASSWORD" <<'EOF'
import json, ssl, sys, urllib.request
base, ca, setup, password = sys.argv[1:5]
req = urllib.request.Request(base + "/api/auth/setup", method="POST",
                             data=json.dumps({"setup_token": setup, "username": "owner", "password": password}).encode(),
                             headers={"Content-Type": "application/json", "X-Forgeyard": "1", "Origin": base})
urllib.request.urlopen(req, context=ssl.create_default_context(cafile=ca)).read()
EOF
wait_for 60 "the machine is online" online_count 1
api GET "/api/audit?action=machine.joined" | grep -F '"actor": "BOOTSTRAP_JOIN_TOKEN"' >/dev/null || fail "audit: joined by BOOTSTRAP_JOIN_TOKEN"
docker compose logs 2>&1 | grep -F "$(token | cut -c5-)" >/dev/null && fail "the join token is in a log"
FIRST="$(machines)"
echo "machines: $FIRST"

echo "==> 2. down and up again"
docker compose down
docker compose up -d
wait_for 120 "the same machine is back online" online_count 1
[ "$(machines)" = "$FIRST" ] || fail "machines changed: $(machines)"
logs_have server "is not accepted again" || fail "the server does not say the token is used"

echo "==> 3. the token changed after the join"
cp .env env.saved
sed -i "s/^FORGEYARD_JOIN_TOKEN=.*/FORGEYARD_JOIN_TOKEN=fyj_$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')/" .env
docker compose up -d server
wait_for 90 "the server refuses the changed token" logs_have server "BOOTSTRAP_JOIN_TOKEN is not the one this server took"
logs_have server "Application startup failed" || fail "the server started with a changed token"
cp env.saved .env
docker compose up -d
wait_for 120 "back online with the token set back" online_count 1
sed -i "s/^FORGEYARD_JOIN_TOKEN=.*/FORGEYARD_JOIN_TOKEN=/" .env
docker compose up -d
wait_for 120 "online with the token emptied after the join" online_count 1
cp env.saved .env

echo "==> 4. the server's data lost, the agent's state kept"
docker compose down
docker volume rm "${COMPOSE_PROJECT_NAME}_server-data"
docker compose up -d
wait_for 120 "the agent refuses the new CA" logs_have agent-cpu "is not the server this agent trusts"

echo "==> 5. a new install, then its agent's state lost"
docker compose down -v
rm .env
sh install.sh --address 127.0.0.1 --port "$PORT" --gpu cpu --model-dir "$WORK/models" | tee install.out
docker compose exec -T server cat /data/tls/ca.crt > ca.pem
SETUP="$(grep -A 2 'Create the owner' install.out | tail -n 1 | tr -d ' ')"
python3 - "$URL" ca.pem "$SETUP" "$PASSWORD" <<'EOF'
import json, ssl, sys, urllib.request
base, ca, setup, password = sys.argv[1:5]
req = urllib.request.Request(base + "/api/auth/setup", method="POST",
                             data=json.dumps({"setup_token": setup, "username": "owner", "password": password}).encode(),
                             headers={"Content-Type": "application/json", "X-Forgeyard": "1", "Origin": base})
urllib.request.urlopen(req, context=ssl.create_default_context(cafile=ca)).read()
EOF
wait_for 60 "the new install's machine is online" online_count 1
docker compose stop agent-cpu
docker compose rm -f agent-cpu
docker volume rm "${COMPOSE_PROJECT_NAME}_agent-state"
docker compose up -d
wait_for 90 "the used token is refused" logs_have agent-cpu "The server refused to join (HTTP 403)"
PAGE="$(api POST /api/machines/join-tokens | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
docker compose stop agent-cpu
docker compose run --rm --no-deps -e FORGEYARD_JOIN_TOKEN="$PAGE" agent-cpu join
docker compose up -d
wait_for 120 "the machine is back with a page token" online_count 1
[ "$(machines | wc -w)" = 2 ] || fail "expected the old machine (offline) and the new one: $(machines)"

echo "==> 6. clean"
docker compose down -v
echo "single-host smoke test: OK"
