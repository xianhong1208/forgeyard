"""1.7.0 (#441): a server behind a proxy that ends TLS with its own certificate (Cloudflare, ngrok). The join commands
for such an address carry no CA fingerprint, Setup health says why, and an agent that pinned the CA and meets the
proxy's certificate says what to do (FY-FRONT-*).

The proxy here is a stand-in that does what Cloudflare does to a connection: TLS ends at it with a certificate of
another CA, and it opens its own TLS connection to the server."""

import asyncio
import datetime as dt
import select
import socket
import ssl
import threading
import time

import pytest

from forgeyard.agent import state, trust
from forgeyard.agent.backoff import Backoff
from forgeyard.agent.client import Agent
from forgeyard.agent.identity import Identity
from forgeyard.agent.inventory import SIMULATION_ENV, SimulatedInventory
from forgeyard.cli import main as cli_main
from forgeyard.config import get_settings
from forgeyard.security import front, tls
from tests.conftest import OWNER, SETUP_TOKEN, fast_heartbeat
from tests.ports import held_port
from tests.tls_helpers import LiveTLS, ca_of, https

PROXY_ORG = "Stand-in Edge CA"


def _other_ca(d):
    """A CA that is not the server's (organization PROXY_ORG) and a certificate it signed for 127.0.0.1."""
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    d.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, PROXY_ORG),
                         x509.NameAttribute(NameOID.COMMON_NAME, "Stand-in Edge Root")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
          .not_valid_after(now + dt.timedelta(days=30))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                       content_commitment=False, key_encipherment=False, data_encipherment=False,
                                       key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(ca_key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    (d / "ca.crt").write_bytes(ca.public_bytes(pem))
    (d / "edge.crt").write_bytes(leaf.public_bytes(pem))
    (d / "edge.key").write_bytes(key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                                   serialization.NoEncryption()))
    return d / "ca.crt"


class Edge:
    """TLS ends here (another CA's certificate); each connection goes on to the server over TLS of its own."""

    def __init__(self, upstream_port: int, cert_dir):
        self.upstream = upstream_port
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(str(cert_dir / "edge.crt"), str(cert_dir / "edge.key"))
        self.up_ctx = ssl._create_unverified_context()
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port: int = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []

    @property
    def url(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    def __enter__(self):
        t = threading.Thread(target=self._accept, daemon=True)
        t.start()
        self.threads.append(t)
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.sock.close()
        for t in self.threads:
            t.join(5)

    def _accept(self):
        self.sock.settimeout(0.1)
        while not self.stop.is_set():
            try:
                raw, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            t = threading.Thread(target=self._pump, args=(raw,), daemon=True)
            t.start()
            self.threads.append(t)

    def _pump(self, raw):
        try:
            down = self.ctx.wrap_socket(raw, server_side=True)
            up = self.up_ctx.wrap_socket(socket.create_connection(("127.0.0.1", self.upstream), timeout=5),
                                         server_hostname="127.0.0.1")
        except (OSError, ssl.SSLError):
            raw.close()
            return
        pair = {down: up, up: down}
        try:
            while not self.stop.is_set():
                # timing: a short poll so the stand-in notices the end of the test; not a bound on anything
                ready, _, _ = select.select([down, up], [], [], 0.1)
                for s in ready + [s for s in (down, up) if s.pending()]:
                    data = self._read(s)
                    if data is None:
                        continue
                    if not data:
                        return
                    pair[s].sendall(data)
        except (OSError, ssl.SSLError):
            return
        finally:
            for s in (down, up):
                try:
                    s.close()
                except OSError:
                    pass

    @staticmethod
    def _read(s: ssl.SSLSocket) -> bytes | None:
        """The data `s` has now; None when what arrived carried none. (#595) A readable TLS socket may hold only a
        record with no data, such as the server's TLS 1.3 session tickets: a blocking read then waited for the
        server's answer while the client's request sat unread on the other side, until the 5 s timeout closed both
        and the client saw "Connection reset by peer". It happened when the client was slow to send its request."""
        timeout = s.gettimeout()
        s.settimeout(0)
        try:
            return s.recv(65536)
        except ssl.SSLWantReadError:
            return None
        finally:
            s.settimeout(timeout)


@pytest.fixture()
def live(monkeypatch, tmp_path):
    monkeypatch.setenv(SIMULATION_ENV, "1")
    fast_heartbeat(monkeypatch)
    port = held_port()
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", str(port))
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    get_settings.cache_clear()
    front.reset()
    edge_ca = _other_ca(tmp_path / "edge")
    with LiveTLS(port) as srv:
        ca = ca_of(get_settings().data_dir)
        _, headers = https(port, "POST", "/api/auth/setup", ca,
                           {"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
        cookie = headers.get("set-cookie", "").split(";")[0]
        with Edge(port, tmp_path / "edge") as edge:
            yield srv, ca, cookie, edge, edge_ca.read_text()
    front.reset()


def _token(port: int, ca: str, cookie: str) -> dict:
    return https(port, "POST", "/api/machines/join-tokens", ca, {}, cookie)[0]


def test_fy_front_001_join_commands_through_a_proxy_carry_no_fingerprint(live, tmp_path, monkeypatch):
    """FY-FRONT-001: a join dialog opened at the server's own address pins its CA. Opened through the proxy, every
    command for that address leaves the fingerprint out, and `proxy_certificate` names the address and the issuer.
    An agent then joins through the proxy with its system's trust store and comes online over the proxy."""
    srv, ca, cookie, edge, edge_ca = live
    direct = _token(srv.port, ca, cookie)
    fp = tls.fingerprint(ca)
    assert direct["ca_fingerprint"] == fp and direct["proxy_certificate"] is None
    assert direct["command"].endswith(f"--ca-fingerprint {fp}")

    issued = _token(edge.port, edge_ca, cookie)   # the browser reached the server through the proxy
    assert issued["server_url"] == edge.url
    assert issued["ca_fingerprint"] is None
    assert issued["proxy_certificate"] == {"url": edge.url, "issuer": PROXY_ORG, "publicly_trusted": False}
    every = [issued["command"], issued["trust_command"], issued["install_command"],
             *issued["docker_commands"].values(), issued["config_file"]]
    assert not any(fp in c or fp.removeprefix("sha256:") in c for c in every if c)
    assert "--ca-fingerprint" not in issued["command"] and "--ca-fingerprint" not in issued["trust_command"]

    # This machine's trust store knows the proxy's CA, as every machine knows Cloudflare's.
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "edge" / "ca.crt"))
    front.reset()
    assert _token(edge.port, edge_ca, cookie)["proxy_certificate"]["publicly_trusted"] is True

    state_dir = tmp_path / "agent"
    seen = {}

    async def fake_run(self):
        seen.update(server=self.server, ctx=self.ssl_context)
        return 0

    with monkeypatch.context() as m:
        m.setattr(Agent, "run", fake_run)
        assert cli_main(["agent", "--server", edge.url, "--join-token", issued["token"], "--state-dir", str(state_dir),
                         "--no-workloads", "--simulate-inventory", "nvidia-a100x8"]) == 0
    saved = state.load(state_dir)
    assert saved["server"] == edge.url and trust.load_ca(state_dir) is None   # nothing pinned: the system store

    def status():
        return https(srv.port, "GET", "/api/machines", ca, cookie=cookie)[0]["machines"][0]["status"]

    async def scenario():
        # 1.7.1 (#466): a key pair; the signed challenge names the proxy's host, the one the agent dials
        agent = Agent(edge.url, None, SimulatedInventory("nvidia-a100x8"),
                      backoff=Backoff(base=0.05, cap=0.2), ca_pem=None, identity=Identity.load(state_dir, saved))
        run = asyncio.create_task(agent.run())
        deadline = time.monotonic() + 15   # timing: the first connection and heartbeat over the stand-in proxy
        while time.monotonic() < deadline and await asyncio.to_thread(status) != "online":
            await asyncio.sleep(0.05)
        online = await asyncio.to_thread(status) == "online"
        agent.stop()
        await asyncio.wait_for(run, 5)
        return online

    assert asyncio.run(scenario())


def test_fy_front_002_no_answer_keeps_the_pin(live, monkeypatch):
    """FY-FRONT-002: when the server cannot reach the address the command names (nothing listens there), the
    command pins the CA as before 1.7.0, and nothing is reported."""
    srv, ca, cookie, _edge, _ = live
    dead = held_port()
    monkeypatch.setenv("PUBLIC_URL", f"https://127.0.0.1:{dead}")
    get_settings.cache_clear()
    issued = _token(srv.port, ca, cookie)
    assert issued["server_url"] == f"https://127.0.0.1:{dead}"
    assert issued["ca_fingerprint"] == tls.fingerprint(ca) and issued["proxy_certificate"] is None
    found = https(srv.port, "GET", "/api/advisor", ca, cookie=cookie)[0]["findings"]
    assert "proxy-certificate" not in {f["id"] for f in found}


def test_fy_front_003_setup_health_names_the_proxy_certificate(live, tmp_path, monkeypatch):
    """FY-FRONT-003: PUBLIC_URL served by the proxy: Setup health has `proxy-certificate`, a warning while no trust
    store accepts the proxy's certificate (agents would refuse it), information once one does. PUBLIC_URL at the
    server itself: no finding."""
    srv, ca, cookie, edge, _ = live

    def finding():
        found = https(srv.port, "GET", "/api/advisor", ca, cookie=cookie)[0]["findings"]
        return next((f for f in found if f["id"] == "proxy-certificate"), None)

    monkeypatch.setenv("PUBLIC_URL", srv.url)
    get_settings.cache_clear()
    assert finding() is None

    monkeypatch.setenv("PUBLIC_URL", edge.url)
    get_settings.cache_clear()
    f = finding()
    assert f is not None and f["severity"] == "warning" and edge.url in f["title"] and PROXY_ORG in f["detail"]

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "edge" / "ca.crt"))
    front.reset()
    f = finding()
    assert f is not None and f["severity"] == "info" and "machines" in f["pages"]


def test_fy_front_004_a_pinned_agent_says_the_proxy_certificate_is_the_problem(live, tmp_path, monkeypatch):
    """FY-FRONT-004: an agent that pinned the server's CA and reaches it through the proxy is refused. When its
    system trusts the proxy's certificate, the reason names the issuer and says to join again without the
    fingerprint and with a new state directory; otherwise the reason stays the general one."""
    srv, ca, _cookie, edge, _ = live
    with pytest.raises(trust.TrustError) as plain:
        trust.verify(edge.url, ca)
    assert "changed on purpose" in str(plain.value) and PROXY_ORG not in str(plain.value)

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "edge" / "ca.crt"))
    with pytest.raises(trust.TrustError) as named:
        trust.verify(edge.url, ca)
    text = str(named.value)
    assert PROXY_ORG in text and "without the CA fingerprint" in text and "new state directory" in text
    trust.verify(srv.url, ca)   # the server's own address is still fine with the pin
