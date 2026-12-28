"""Joining a server and keeping the connection: hello, heartbeats, inventory, reconnects."""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit, urlunsplit

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, InvalidURI

from forgeyard import __version__
from forgeyard.agent import gpu_census, gpu_check, replica_tls, trust
from forgeyard.agent.backoff import Backoff
from forgeyard.agent.gpu_memory import ReplicaMemory
from forgeyard.agent.inventory import Inventory, fingerprint
from forgeyard.agent.relay import RelayClient
from forgeyard.agent.tunnel import TunnelClient
from forgeyard.machines.protocol import (
    CLOSE_PROTOCOL,
    CLOSE_REPLACED,
    CLOSE_REVOKED,
    FATAL_CLOSE_CODES,
    FEATURE_CACHE_ADMIN,
    FEATURE_ENGINE_ZIP,
    FEATURE_GPU_CHECK,
    FEATURE_GUARD_TLS,
    FEATURE_IMAGE_IDS,
    FEATURE_IMAGE_LOAD,
    FEATURE_IMAGE_REMOVE,
    FEATURE_IMAGE_SAVE,
    FEATURE_MODELS,
    FEATURE_PREFETCH,
    FEATURE_RELAY,
    FEATURE_RELAY_IMAGES,
    FEATURE_RELAY_SOURCE,
    FEATURE_TUNNEL,
    FEATURE_REPLICA_GUARD,
    FEATURE_REPLICA_KEYS,
    FEATURE_WORKLOAD_GUARD,
    FEATURE_WORKLOADS,
    JOIN_PATH,
    PROTOCOL_VERSION,
    SERVER_MESSAGES,
    STREAM_PATH,
)

log = logging.getLogger("forgeyard.agent")

# A full inventory is re-read every this many heartbeats (60 s) and sent when it changed.
INVENTORY_EVERY = 6
WELCOME_TIMEOUT = 15.0
ELSEWHERE_EVERY = 30.0   # seconds between two stream reconnects for agent_elsewhere (1.8.0, #196)

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3      # credential refused, revoked or removed
EXIT_JOIN_FAILED = 4
EXIT_INCOMPATIBLE = 5  # protocol mismatch, host not allowed, or a second agent with the same credential


def _detail(body: bytes) -> str:
    """The message of a refusal's JSON body (agent_api.deny), else the body."""
    try:
        detail = json.loads(body).get("detail")
        return str(detail.get("message") if isinstance(detail, dict) else detail)
    except (ValueError, AttributeError):
        return body.decode(errors="replace")


class AgentStop(Exception):
    """The agent must stop instead of reconnecting."""

    def __init__(self, message: str, exit_code: int):
        super().__init__(message)
        self.exit_code = exit_code


class JoinError(Exception):
    pass


def normalise_server(url: str) -> str:
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"--server must be an http:// or https:// address, got {url!r}")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def stream_url(server: str) -> str:
    parts = urlsplit(server)
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, parts.path + STREAM_PATH, "", ""))


def platform_info() -> dict:
    info = {"os": platform.system(), "kernel": platform.release(), "arch": platform.machine(),
            "python": platform.python_version()}
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                info["distro"] = line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return info


def join(server: str, token: str, *, name: Optional[str] = None, timeout: float = 15.0,
         ssl_context: Optional[ssl.SSLContext] = None, public_key: Optional[str] = None) -> dict:
    """Trade a join token for this machine's identity. Over https the server is verified with
    `ssl_context` (the pinned CA, see agent/trust.py), else with the system trust store. With `public_key` (1.7.1)
    a server of 1.7.1 or later stores the key and answers `credential: null`; an older one sends a credential."""
    fields = {"join_token": token, "protocol": PROTOCOL_VERSION, "name": name,
              "hostname": socket.gethostname(), "agent_version": __version__}
    if public_key:
        fields["public_key"] = public_key
    body = json.dumps(fields).encode()
    req = urllib.request.Request(server + JOIN_PATH, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "Accept": "application/json",
                                          "User-Agent": f"forgeyard-agent/{__version__}"})
    if ssl_context is None and server.startswith("https://"):
        ssl_context = trust.context(None)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("detail") or {}
        except ValueError:
            detail = {}
        message = detail.get("message") if isinstance(detail, dict) else None
        raise JoinError(f"The server refused to join (HTTP {e.code}): {message or e.reason}") from None
    except (urllib.error.URLError, OSError) as e:
        raise JoinError(trust.explain(e, server)) from None


def _detail(body: bytes) -> str:
    """The message of a refusal's JSON body (agent_api.deny), else the body."""
    try:
        detail = json.loads(body).get("detail")
        return str(detail.get("message") if isinstance(detail, dict) else detail)
    except (ValueError, AttributeError):
        return body.decode(errors="replace")


class Agent:
    def __init__(self, server: str, credential: Optional[str], inventory: Inventory, *, labels: Optional[dict] = None,
                 backoff: Optional[Backoff] = None, heartbeat: float = 10.0,
                 connector: Callable = connect, supervisor=None, ca_pem: Optional[str] = None,
                 install: Optional[dict] = None, identity=None):
        self.server = server
        # 1.7.1 (#466): the key pair (agent/identity.py). None: only the bearer `credential` (tests, and the behaviour
        # of agents before 1.7.1).
        self.identity = identity
        self._try_key = identity is not None and not identity.credential  # sign challenges instead of the bearer
        self._key_offer: Optional[dict] = None   # this bearer connection's signed offer of the key (hello agent_key)
        self._no_challenge = False   # the server hands out no challenge (before 1.7.1): offer only the public key
        self._bearer_refused = False   # AGENT_KEY_REQUIRED refused the credential: the key is the last try
        # 1.4.2 (#121): how this agent runs (agent/how_it_runs.py), for its update command; sent in hello.
        self.install = install
        # wss:// is verified against the pinned CA only (agent/trust.py); None: the system store.
        self.ssl_context = trust.context(ca_pem) if server.startswith("https://") else None
        self._https_hint = False
        self.credential = credential
        self.inventory = inventory
        self.labels = labels or {}
        self.backoff = backoff or Backoff()
        self.heartbeat = heartbeat
        self._connect = connector
        self._stop = asyncio.Event()
        self._fingerprint: Optional[list] = None
        self.name: Optional[str] = None
        self.sessions = 0  # connections that got a welcome (tests and logs)
        # Runs workloads (M2). None: an inventory-only agent, as in M1.
        self.supervisor = supervisor
        # 1.4 ("relay"): model files, engine archives and images through this server, and image files an admin
        # uploads ("image_load"), with this credential and the same TLS trust as the connection.
        token = identity.request_token if identity is not None else credential
        self.relay_client = RelayClient(server, self.ssl_context, token)
        self.relay_client.on_elsewhere = self.reconnect_elsewhere
        # 1.8.0 (#196): a server answered agent_elsewhere (it does not hold this stream): reconnect the stream.
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._elsewhere = asyncio.Event()
        self._elsewhere_at: Optional[float] = None
        models = getattr(supervisor, "models", None) if supervisor is not None else None
        if models is not None:
            models.relay_client = self.relay_client
        self.server_features: set[str] = set()
        self._answers: set[asyncio.Task] = set()
        # 1.7.0 (#194): requests from the server to this agent's replicas over connections the agent opens.
        self.tunnels = (TunnelClient(server, self.ssl_context, token, supervisor, on_elsewhere=self.reconnect_elsewhere)
                        if supervisor is not None else None)
        # 1.4.5 (#163): the binding name and CA the server gave in its welcome, and a wake-up for the certificate loop.
        self._tls_want: Optional[dict] = None
        self._tls_wake = asyncio.Event()
        # 1.4.1 ("relay_source"): sends a cached model file to the server for another machine.
        self._saving = False  # 1.4.1 ("image_save"): an image being sent for another machine
        self.sender = None
        if models is not None and getattr(models, "root", None) is not None:
            from forgeyard.agent.share import Sender

            self.sender = Sender(models, self.relay_client)
        # 1.4.5 (#202): whether new processes can still open the GPUs (agent/gpu_check.py), through the process runtime.
        process = (getattr(supervisor, "runtimes", None) or {}).get("process") if supervisor is not None else None
        self.gpu_check = (gpu_check.GpuCheck(process, simulated=getattr(inventory, "simulated", False))
                          if process is not None else None)
        self.gpu_check_every = gpu_check.CHECK_EVERY
        # 1.7.2 (#283): each replica's own GPU memory, sent with every heartbeat (agent/gpu_memory.py).
        self.memory = ReplicaMemory(inventory) if supervisor is not None else None
        self._accelerators: list[dict] = []

    def stop(self) -> None:
        self._stop.set()

    def reconnect_elsewhere(self) -> None:
        """1.8.0 (#196): a server answered one of this agent's tunnel, upload or send requests with agent_elsewhere: it
        shares its database with other servers and does not hold this agent's stream (a load balancer that sent the
        request to another server than the stream). Reconnect the stream, so the load balancer places it again; at most
        once per ELSEWHERE_EVERY. Thread-safe (the relay client calls it from a worker thread)."""
        now = time.monotonic()
        if self._loop is None or (self._elsewhere_at is not None and now - self._elsewhere_at < ELSEWHERE_EVERY):
            return
        self._elsewhere_at = now
        self._loop.call_soon_threadsafe(self._elsewhere.set)

    def hello(self, inventory: dict, local: Optional[tuple] = None) -> dict:
        """The first message. `local`: this connection's own (address, port), which (1.4.5, #171) the server
        compares with the peer it sees to tell whether this agent runs on its own host."""
        msg = {"v": PROTOCOL_VERSION, "type": "hello", "agent_version": __version__,
               "hostname": socket.gethostname(), "labels": self.labels, "platform": platform_info(),
               "runtimes": [], "simulated": self.inventory.simulated,
               "inventory": {"accelerators": inventory["accelerators"], "collectors": inventory["collectors"]}}
        if self.install:
            msg["install"] = self.install
        if self.identity is not None and self.identity.public_key:
            # 1.7.1 (#466): servers before 1.7.1 drop it. On a bearer connection, with a signed challenge.
            msg["agent_key"] = self._key_offer or {"public_key": self.identity.public_key}
        if self.supervisor is not None:
            msg["features"] = [FEATURE_WORKLOADS, FEATURE_REPLICA_KEYS, FEATURE_REPLICA_GUARD, FEATURE_IMAGE_IDS,
                               FEATURE_ENGINE_ZIP, FEATURE_WORKLOAD_GUARD]
            msg["runtimes"] = self.supervisor.available()
            msg["runtime_info"] = self.supervisor.runtime_info()
            # 1.7.0 (#194): the reverse tunnel, outside `features` (at most 16, what servers up to 1.4.0 accept).
            msg["runtime_info"]["tunnel"] = True
            tls = self._tls()
            if tls is not None:
                # 1.4.5 (#163): the guards serve TLS to a server that lists it too, and this is what they serve now.
                msg["features"].append(FEATURE_GUARD_TLS)
                if tls.report():
                    msg["runtime_info"]["tls"] = tls.report()
            # 1.4.5 (#171): the address replicas are published on (what the gateway dials), and this connection's
            # own end. Servers before 1.4.5 drop both.
            address = getattr(self.supervisor, "address", None)
            if address:
                msg["runtime_info"]["address"] = address
            if local and len(local) >= 2:
                msg["runtime_info"]["connection"] = {"address": local[0], "port": local[1]}
            if self.gpu_check is not None and self.gpu_check.last is not None:
                # 1.4.5 (#202): older servers drop it.
                msg["runtime_info"]["gpu_check"] = self.gpu_check.last
            cache = self.supervisor.model_cache_info()
            if cache is not None:
                msg["features"] += [FEATURE_MODELS, FEATURE_CACHE_ADMIN, FEATURE_PREFETCH]
                # 1.7.2 (#471): LoRA adapters fetched beside the model, outside `features` like the tunnel.
                msg["runtime_info"]["adapters"] = True
                # 1.8.1 (#577): training replicas (their directories live in the model cache), declared the same way.
                msg["runtime_info"]["training"] = True
                if getattr(self.supervisor.models, "relay_client", None) is not None:
                    msg["features"].append(FEATURE_RELAY)
                    if self.sender is not None:
                        msg["features"].append(FEATURE_RELAY_SOURCE)
                    if getattr(self.supervisor, "can_relay_images", lambda: False)():
                        msg["features"].append(FEATURE_RELAY_IMAGES)
                msg["model_cache"] = cache
            if getattr(self.supervisor, "can_load_images", lambda: False)():
                msg["features"].append(FEATURE_IMAGE_LOAD)
            if getattr(self.supervisor, "can_save_images", lambda: False)():
                msg["features"].append(FEATURE_IMAGE_SAVE)
            if getattr(self.supervisor, "can_remove_images", lambda: False)():
                msg["features"].append(FEATURE_IMAGE_REMOVE)
        # 1.7.1 (#468): what this machine's own settings let it run; servers before 1.7.1 drop it.
        rules = getattr(self.supervisor, "rules", None)
        msg.setdefault("runtime_info", {})["limits"] = (rules.report() if rules is not None
                                                        else {"workloads": self.supervisor is not None})
        # 1.5.4: the host's GPUs (sysfs) next to the ones this agent sees; servers before 1.5.4 drop it.
        census = gpu_census.for_agent(inventory["accelerators"], simulated=self.inventory.simulated)
        if census is not None:
            msg.setdefault("runtime_info", {})["gpu_census"] = census
        return msg

    @property
    def workloads(self) -> bool:
        return self.supervisor is not None and FEATURE_WORKLOADS in self.server_features

    async def run(self) -> int:
        """Connect, and reconnect after every drop, until stopped or refused for good. Workloads
        are supervised the whole time, connected or not."""
        supervising = asyncio.create_task(self.supervisor.run()) if self.supervisor is not None else None
        try:
            return await self._run()
        finally:
            if supervising is not None:
                supervising.cancel()
                await asyncio.gather(supervising, return_exceptions=True)
                await self.supervisor.close()

    async def _run(self) -> int:
        url = stream_url(self.server)
        self._loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            try:
                await self._session(url)
            except AgentStop as e:
                log.error("%s", e)
                return e.exit_code
            except InvalidStatus as e:
                status = e.response.status_code
                body = e.response.body or b""
                if status == 401 and not self._try_key and self.identity is not None and self.identity.can_sign():
                    # 1.7.1 (#466): the server registered this machine's key but the welcome that said so was lost
                    # (or the server refuses bearer credentials): the key pair it holds, once.
                    log.warning("The server refused this machine's bearer credential; trying its key pair.")
                    self._try_key = True
                    self._bearer_refused = b"bearer_refused" in body
                    continue
                if status == 401 and b"challenge_refused" in body and self._try_key:
                    # 1.8.0 (#196): the nonce, not the machine (it expired on the way, or the server that issued it
                    # restarted or has another secret key): a new challenge at the next try.
                    log.warning("The server refused this machine's signed challenge (%s); trying again with a new "
                                "one.", _detail(body))
                elif status == 401:
                    if b"host_mismatch" in body:
                        log.error("The server refused this machine's key: %s", _detail(body))
                    elif b"bearer_refused" in body or self._bearer_refused:
                        log.error("The server accepts only agents that hold a key pair (AGENT_KEY_REQUIRED), and it "
                                  "never registered this machine's key. Join again with a new token.")
                    else:
                        log.error("The server refused this machine's credential (revoked or removed). "
                                  "Join again with a new token.")
                    return EXIT_REFUSED
                if status == 421:
                    log.error("The server does not answer to the host name in --server. Add it to the server's "
                              "ALLOWED_HOSTS (or use its IP address).")
                    return EXIT_INCOMPATIBLE
                if status == 403:
                    log.error("The server refused the connection (HTTP 403).")
                    return EXIT_REFUSED
                log.warning("Connection refused with HTTP %s; retrying.", status)
            except ssl.SSLCertVerificationError as e:
                # Retried (the server may come back with the right certificate), but said loudly. explain() may
                # connect once more (#441): off the loop, which also runs the key guards.
                log.error("%s", await asyncio.to_thread(trust.explain, e, self.server))
            except (OSError, asyncio.TimeoutError, ConnectionClosed, InvalidHandshake, InvalidURI) as e:
                log.warning("Connection to %s lost or refused: %s", self.server, e or type(e).__name__)
                if (self.server.startswith("http://") and not self._https_hint
                        and isinstance(e, (InvalidHandshake, ConnectionClosed, EOFError))):
                    self._https_hint = True  # once per run: it would repeat on every retry
                    log.warning("If the server now uses HTTPS (Forgeyard 1.1 and later do by default), run once: "
                                "forgeyard agent trust --server https://%s --ca-fingerprint <fingerprint> (both are "
                                "on the server's Machines page). The machine keeps its credential.",
                                self.server.removeprefix("http://"))
            if self._stop.is_set():
                break
            delay = self.backoff.next()
            log.info("Reconnecting in %.1f s.", delay)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
        return EXIT_OK

    async def _authorization(self) -> str:
        """The stream's Authorization header: a signed challenge (1.7.1) or the bearer credential."""
        if not self._try_key:
            return f"Bearer {self.credential}"
        if not self.identity.can_sign():
            raise AgentStop("This machine has no key pair and no credential in its state directory. Join again with "
                            "a new token.", EXIT_REFUSED)
        from forgeyard.agent.identity import KeyAuthUnavailable

        try:
            return await asyncio.to_thread(self.identity.signed_authorization, self.server, self.ssl_context)
        except KeyAuthUnavailable as e:
            raise AgentStop(f"This machine is identified by its key pair, but {e}. Update the server, or join this "
                            "machine again.", EXIT_INCOMPATIBLE) from None
        except urllib.error.URLError as e:
            # The connection's own failure, so _run explains it as it does for the stream (a CA that changed: #441).
            raise (e.reason if isinstance(e.reason, OSError) else OSError(str(e.reason))) from None

    async def _offer_key(self) -> Optional[dict]:
        """1.7.1 (#466): on a connection the bearer credential opened, the key with a challenge signed for it, so the
        server registers it only when a key sign-in works over this path. None: offer only the public key (a server
        before 1.7.1, which ignores it; or no challenge now, and the next connection tries again)."""
        if self._try_key or self._no_challenge or self.identity is None or not self.identity.can_sign():
            return None
        from forgeyard.agent.identity import KeyAuthUnavailable

        try:
            return await asyncio.to_thread(self.identity.key_offer, self.server, self.ssl_context)
        except KeyAuthUnavailable:
            self._no_challenge = True
        except (OSError, ConnectionError, urllib.error.URLError) as e:
            log.warning("No challenge from the server to register this machine's key pair (%s); it keeps its bearer "
                        "credential for now.", e)
        return None

    async def _session(self, url: str) -> None:
        extra = {"ssl": self.ssl_context} if self.ssl_context is not None else {}
        authorization = await self._authorization()
        async with self._connect(url, additional_headers={"Authorization": authorization}, **extra,
                                 user_agent_header=f"forgeyard-agent/{__version__}", open_timeout=10,
                                 ping_interval=10, ping_timeout=20, close_timeout=5, max_size=2**20) as ws:
            inventory = await asyncio.to_thread(self.inventory.full)
            self._fingerprint = fingerprint(inventory)
            self._accelerators = inventory["accelerators"]
            if self._gpu_check_due():
                await asyncio.to_thread(self._run_gpu_check)
            local = getattr(ws, "local_address", None)
            if self.supervisor is not None:
                # Before the hello, which says where replicas are published (1.4.5, #171).
                self.supervisor.set_address(local[0] if local else None)
            self._key_offer = await self._offer_key()
            await ws.send(json.dumps(self.hello(inventory, local)))
            welcome = json.loads(await asyncio.wait_for(ws.recv(), WELCOME_TIMEOUT))
            if welcome.get("type") != "welcome":
                raise ConnectionError(f"expected welcome, got {welcome.get('type')}: {welcome.get('message')}")
            self.backoff.reset()
            self.sessions += 1
            self.name = welcome.get("name")
            self.server_features = set(welcome.get("features") or [])
            if self.identity is not None:
                session = welcome.get("session_token")
                if isinstance(session, dict):
                    self.identity.set_session(session.get("token"))
                answer = welcome.get("agent_key")
                if answer == "registered" and self.identity.credential:
                    await asyncio.to_thread(self.identity.registered)
                    self.credential = None
                    self._try_key = True
                elif isinstance(answer, str) and answer != "registered":
                    log.warning("The server did not register this machine's key pair (%s); it keeps using its bearer "
                                "credential. %s", answer, welcome.get("agent_key_detail") or "See the server's log.")
            interval = float(welcome.get("heartbeat_interval") or self.heartbeat)
            log.info("Connected to %s as %r (%d accelerators; heartbeat every %.0f s).", self.server, self.name,
                     len(inventory["accelerators"]), interval)
            self._elsewhere.clear()
            elsewhere = asyncio.create_task(self._elsewhere.wait())
            tasks = {asyncio.create_task(self._send_loop(ws, interval)), asyncio.create_task(self._receive_loop(ws)),
                     asyncio.create_task(self._stop.wait()), elsewhere}
            if self.workloads:
                self.supervisor.new_connection(self.server_features)
                tasks.add(asyncio.create_task(self._status_loop(ws)))
                if self.gpu_check is not None:
                    tasks.add(asyncio.create_task(self._gpu_check_loop(ws)))
                if self._tls() is not None and FEATURE_GUARD_TLS in self.server_features:
                    want = welcome.get("replica_tls") if isinstance(welcome.get("replica_tls"), dict) else None
                    if want is None:
                        log.error("The server reaches replicas over TLS but sent no certificate details: the key "
                                  "guards refuse every connection until it does. See the server's log.")
                    else:
                        self._tls_want = want
                        tasks.add(asyncio.create_task(self._tls_loop(ws)))
            elif self.supervisor is not None:
                log.warning("The server does not run workloads (an older Forgeyard); only reporting hardware.")
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in tasks:
                    t.cancel()
            if self._stop.is_set():
                await ws.close(1000, "agent stopping")
                return
            if elsewhere in done:
                log.warning("The server %s does not hold this machine's stream for its other requests (several "
                            "servers behind a load balancer without source-IP affinity for /agent/v1?): reconnecting "
                            "the stream.", self.server)
                await ws.close(1000, "agent reconnects")
                raise ConnectionError("reconnecting to the server that answers this machine's requests")
            for t in done:
                if not t.cancelled() and t.exception() is not None:
                    exc = t.exception()
                    if not isinstance(exc, ConnectionClosed):
                        raise exc
        self._check_close(ws.close_code, ws.close_reason)

    @staticmethod
    def _check_close(code: Optional[int], reason: Optional[str]) -> None:
        if code in FATAL_CLOSE_CODES:
            text = {CLOSE_REVOKED: "This machine was revoked or removed on the server. Join again with a new token.",
                    CLOSE_PROTOCOL: "The server speaks a different agent protocol. Use the agent from the same "
                                    "Forgeyard version as the server.",
                    CLOSE_REPLACED: "Another agent connected with this machine's credential (a copied state "
                                    "directory?). Stopping this one."}[code]
            raise AgentStop(text, EXIT_REFUSED if code == CLOSE_REVOKED else EXIT_INCOMPATIBLE)
        raise ConnectionError(f"closed by the server ({code} {reason or ''})".strip())

    async def _receive_loop(self, ws) -> None:
        ignored: set[str] = set()  # message types this agent does not know, already warned about
        async for message in ws:
            try:
                data = json.loads(message)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            kind = data.get("type")
            if isinstance(kind, str) and kind not in SERVER_MESSAGES:
                # 1.4.5 (#170): a newer server's message this agent does not know: ignored, with one warning.
                if kind not in ignored and len(ignored) < 16:
                    ignored.add(kind)
                    log.warning("The server sent a message this agent does not know (%r); ignored. A newer "
                                "server? Update the agent.", kind[:40])
                continue
            if kind == "error":
                log.warning("Server: %s (%s)", data.get("message"), data.get("code"))
            elif kind == "session_token" and self.identity is not None:
                self.identity.set_session(data.get("token"))
            elif kind == "desired" and self.workloads:
                self.supervisor.set_desired(data)
            elif kind == "logs_request" and self.workloads:
                task = asyncio.create_task(self._answer_logs(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif kind in ("cache_remove", "cache_prune") and self.workloads:
                task = asyncio.create_task(self._answer_cache(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif kind == "image_load" and self.workloads:
                task = asyncio.create_task(self._answer_image_load(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif kind in ("image_list", "image_save") and self.workloads and FEATURE_IMAGE_SAVE in self.server_features:
                task = asyncio.create_task(self._answer_image_list(ws, data) if kind == "image_list"
                                           else self._answer_image_save(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif kind == "image_remove" and self.workloads and FEATURE_IMAGE_REMOVE in self.server_features:
                task = asyncio.create_task(self._answer_image_remove(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif kind == "certificate" and self.workloads and self._tls() is not None:
                self._certificate(data)
            elif kind == "relay_send" and self.workloads and FEATURE_RELAY_SOURCE in self.server_features:
                task = asyncio.create_task(self._answer_relay_send(ws, data))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)
            elif (kind == "tunnel_open" and self.workloads and FEATURE_TUNNEL in self.server_features
                  and self.tunnels is not None and isinstance(data.get("tunnel"), str)):
                task = asyncio.create_task(self.tunnels.open(data["tunnel"]))
                self._answers.add(task)
                task.add_done_callback(self._answers.discard)

    # ------------------------------------------------------------------ 1.4.5 (#202): can new processes open the GPUs
    def _gpu_check_due(self) -> bool:
        if self.gpu_check is None:
            return False
        last = self.gpu_check.checked_at
        return last is None or time.monotonic() - last >= self.gpu_check_every

    def _run_gpu_check(self) -> Optional[dict]:
        try:
            return self.gpu_check.run(self._accelerators)
        except Exception:  # a check must never take the agent down
            log.exception("The GPU access check failed")
            return self.gpu_check.last
        finally:
            self.gpu_check.checked_at = time.monotonic()

    async def _gpu_check_loop(self, ws) -> None:
        """Every gpu_check_every seconds: probe again, and tell a server that lists "gpu_check" when the verdict or
        the failing devices changed (hello already carried the result the connection started with)."""
        sent = self.gpu_check.last
        while True:
            await asyncio.sleep(self.gpu_check_every)
            result = await asyncio.to_thread(self._run_gpu_check)
            if FEATURE_GPU_CHECK in self.server_features and gpu_check.changed(sent, result):
                await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "gpu_check",
                                          "gpu_check": result or {"ok": None}}))
                sent = result

    # ------------------------------------------------------------------ 1.4.5 (#163): the guards' certificate
    def _tls(self):
        """The guards' TLS (agent/replica_tls.py), or None: no workloads, or no cryptography package."""
        tls = getattr(self.supervisor, "tls", None) if self.supervisor is not None else None
        return tls if tls is not None and tls.usable else None

    async def _tls_loop(self, ws) -> None:
        """Ask for a certificate when there is none for this machine and CA, or when it gets old: now, then every
        hour. A request not answered within a minute is sent again; after a refusal, five minutes later."""
        tls = self._tls()
        while True:
            want = self._tls_want or {}
            reason = tls.wants(want.get("name"), want.get("ca"))
            now = asyncio.get_running_loop().time()
            waiting = tls.requested_at and now - tls.requested_at < replica_tls.ANSWER_WAIT and tls._pending
            resting = tls.refused_at and now - tls.refused_at < replica_tls.RETRY_AFTER
            if reason and not waiting and not resting:
                request_id, csr = await asyncio.to_thread(tls.request)
                tls.requested_at = now
                log.info("Asking the server for the key guards' certificate (%s).", reason)
                await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "cert_request", "request_id": request_id,
                                          "csr": csr}))
            self._tls_wake.clear()
            delay = replica_tls.CHECK_EVERY if not reason else replica_tls.ANSWER_WAIT / 4
            try:
                await asyncio.wait_for(self._tls_wake.wait(), delay)
            except asyncio.TimeoutError:
                pass

    def _certificate(self, data: dict) -> None:
        tls = self._tls()
        want = self._tls_want or {}
        if not tls.answers(data.get("request_id")):
            log.info("Ignored a certificate answer to an earlier request.")
            return
        if data.get("ok") is True:
            try:
                info = tls.install(data.get("request_id"), data.get("chain"), name=want.get("name"), ca=want.get("ca"))
            except (replica_tls.CertificateRefused, ValueError, OSError, ssl.SSLError) as e:
                log.error("The server's certificate for the key guards cannot be used: %s.", e)
                tls.refused(data.get("request_id"), asyncio.get_running_loop().time())
            else:
                log.info("The key guards serve TLS with a certificate for %s, valid until %s.", info["name"],
                         info["not_after"][:10])
        else:
            log.error("The server did not sign the key guards' certificate (%s): %s", data.get("code"),
                      data.get("reason"))
            tls.refused(data.get("request_id"), asyncio.get_running_loop().time())
        self._tls_wake.set()

    async def _answer_logs(self, ws, data: dict) -> None:
        replica = str(data.get("replica") or "")
        try:
            answer = await self.supervisor.logs(replica, int(data.get("lines") or 200))
        except Exception as e:  # a log request must never take the connection down
            answer = {"ok": False, "reason": f"could not read the output: {e}"}
        await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "logs", "request_id": data.get("request_id"),
                                  "replica": replica, **answer}))

    async def _answer_cache(self, ws, data: dict) -> None:
        """1.4 (cache_admin): remove a model, or the partial downloads, from the model cache."""
        partial = data.get("type") == "cache_prune"
        try:
            answer = await self.supervisor.cache_remove(None if partial else str(data.get("key") or ""),
                                                        partial=partial)
        except Exception as e:  # never take the connection down
            log.exception("Model cache removal failed")
            answer = {"ok": False, "code": "failed", "reason": f"could not remove it: {e}"[:400]}
        await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "cache_removed", "request_id": data.get("request_id"),
                                  **answer}))

    async def _answer_image_load(self, ws, data: dict) -> None:
        """1.4 ("image_load"): fetch an uploaded image file from the server and load it into the container engine.
        Only from this agent's own server, by a path of the upload's form."""
        import threading

        from forgeyard.agent import relay as relay_client

        path = str(data.get("path") or "")
        size = data.get("size") if isinstance(data.get("size"), int) and data.get("size") > 0 else None
        answer: dict
        if not relay_client.UPLOAD_PATH_RE.match(path) or not getattr(self.supervisor, "can_load_images", lambda: False)():
            answer = {"ok": False, "reason": "this agent cannot load images (no container engine), or the path is wrong"}
        else:
            cancel = threading.Event()
            try:
                opened = await asyncio.to_thread(self.relay_client.open, path)
                images = await self.supervisor.load_upload(opened, size, cancel)
                answer = {"ok": True, "images": images}
                if not images:
                    answer = {"ok": False, "reason": "the engine loaded nothing from that file"}
            except asyncio.CancelledError:
                cancel.set()
                raise
            except Exception as e:  # never take the connection down
                log.warning("Loading an uploaded image failed: %s", e)
                answer = {"ok": False, "reason": (str(e) or type(e).__name__)[:400]}
        await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "image_loaded", "request_id": data.get("request_id"),
                                  **answer}))

    def _image_engine(self):
        rt = self.supervisor.runtimes.get("container") if self.supervisor is not None else None
        return rt if rt is not None and getattr(self.supervisor, "can_save_images", lambda: False)() else None

    async def _answer_image_list(self, ws, data: dict) -> None:
        """1.4.1 ("image_save"): the images in the container engine, for an admin who copies one elsewhere."""
        rt = self._image_engine()
        try:
            if rt is None:
                answer = {"ok": False, "reason": "this agent has no container engine"}
            else:
                answer = {"ok": True, "images": await asyncio.to_thread(rt.list_images)}
                if FEATURE_IMAGE_REMOVE in self.server_features:
                    # 1.4.2: which image the agent runs from (never removed), and the space around the images.
                    answer["agent_image"] = await asyncio.to_thread(rt.agent_image)
                    answer.update(await asyncio.to_thread(rt.disk))
        except Exception as e:  # never take the connection down
            answer = {"ok": False, "reason": (str(e) or type(e).__name__)[:400]}
        await self._send_answer(ws, "image_listed", data, answer)

    async def _answer_image_remove(self, ws, data: dict) -> None:
        """1.4.2 ("image_remove"): remove one of the engine's images by its id, as an admin asked."""
        try:
            answer = await self.supervisor.remove_image(str(data.get("image") or ""))
        except Exception as e:  # never take the connection down
            log.exception("Removing an image failed")
            answer = {"ok": False, "code": "failed", "reason": (str(e) or type(e).__name__)[:400]}
        await self._send_answer(ws, "image_removed", data, answer)

    async def _answer_image_save(self, ws, data: dict) -> None:
        """1.4.1 ("image_save"): `docker save` one of the engine's own images (by its id) to this agent's own server,
        which passes it on to another machine. One at a time."""
        import threading

        from forgeyard.agent import relay as relay_client
        from forgeyard.agent.workloads.container import SaveFailed
        from forgeyard.models import fetch

        rt = self._image_engine()
        path = str(data.get("path") or "")
        cancel = threading.Event()
        sent = {"bytes": 0}
        if rt is None or not relay_client.IMAGE_SEND_PATH_RE.match(path):
            answer = {"ok": False, "reason": "this agent cannot save images, or the path is wrong"}
        elif self._saving:
            answer = {"ok": False, "reason": "this machine is already sending an image"}
        else:
            self._saving = True
            chunks = None
            try:
                entry, chunks = await asyncio.to_thread(rt.save_stream, str(data.get("image") or ""), cancel)

                def counted():
                    for chunk in chunks:
                        sent["bytes"] += len(chunk)
                        yield chunk

                await asyncio.to_thread(self.relay_client.post, path, counted(), None)
                answer = {"ok": True, "bytes": sent["bytes"], "image": entry}
                log.info("Sent image %s (%s) to the server for another machine: %.1f MiB.", entry["id"][:19],
                         ", ".join(entry["tags"]) or "no tag", sent["bytes"] / 1024**2)
            except asyncio.CancelledError:
                cancel.set()
                raise
            except (SaveFailed, relay_client.RelayRefused, fetch.FetchError, OSError) as e:
                log.warning("Sending an image to the server stopped: %s", e)
                answer = {"ok": False, "reason": (str(e) or type(e).__name__)[:400], "bytes": sent["bytes"]}
            except Exception as e:  # never take the connection down
                log.exception("Sending an image failed")
                answer = {"ok": False, "reason": (str(e) or type(e).__name__)[:400], "bytes": sent["bytes"]}
            finally:
                if chunks is not None:
                    await asyncio.to_thread(chunks.close)  # the engine's save is stopped if it still runs
                self._saving = False
        await self._send_answer(ws, "image_saved", data, answer)

    async def _send_answer(self, ws, kind: str, data: dict, answer: dict) -> None:
        try:
            await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": kind, "request_id": data.get("request_id"),
                                      **answer}))
        except ConnectionClosed:
            pass  # the server went away; it no longer waits for the answer

    async def _answer_relay_send(self, ws, data: dict) -> None:
        """1.4.1 ("relay_source"): send a cached model file to this agent's own server, for another machine."""
        import threading

        cancel = threading.Event()
        try:
            if self.sender is None:
                answer = {"ok": False, "code": "not_found", "reason": "this agent has no model cache"}
            else:
                answer = await asyncio.to_thread(self.sender.send, data, cancel)
        except asyncio.CancelledError:
            cancel.set()
            raise
        except Exception as e:  # never take the connection down
            log.warning("Sending a cached file failed: %s", e)
            answer = {"ok": False, "code": "failed", "reason": (str(e) or type(e).__name__)[:400]}
        try:
            await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "relay_sent", "request_id": data.get("request_id"),
                                      **answer}))
        except ConnectionClosed:
            pass  # the server went away; it no longer waits for the answer

    async def _status_loop(self, ws) -> None:
        sup = self.supervisor
        sup.report_event.set()  # whatever changed while the connection was down
        while True:
            await sup.report_event.wait()
            sup.report_event.clear()
            msg = sup.take_report()
            if msg is not None:
                await ws.send(json.dumps(msg))

    async def _send_loop(self, ws, interval: float) -> None:
        seq = 0
        while True:
            await asyncio.sleep(interval)
            seq += 1
            metrics = await asyncio.to_thread(self.inventory.metrics)
            beat = {"v": PROTOCOL_VERSION, "type": "heartbeat", "seq": seq, "metrics": metrics}
            if self.memory is not None:
                # 1.7.2 (#283): servers before 1.7.2 ignore it.
                beat["replicas"] = await asyncio.to_thread(self.memory.read, self.memory.targets(self.supervisor))
            await ws.send(json.dumps(beat))
            if seq % INVENTORY_EVERY == 0:
                inventory = await asyncio.to_thread(self.inventory.full)
                fp = fingerprint(inventory)
                if fp != self._fingerprint:
                    self._fingerprint = fp
                    self._accelerators = inventory["accelerators"]
                    log.info("Hardware changed; sending the full inventory.")
                    await ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "inventory", "inventory": {
                        "accelerators": inventory["accelerators"], "collectors": inventory["collectors"]}}))
