"""Scheduled backups, restore and the upgrade pre-check (1.7.0, issue #195; FY-BAK-*, FY-UPG-*).

Every key, passphrase and CA here is made by the test in its own temporary data folder: no real key material."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import stat
import struct
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import select, text

from forgeyard import __version__, cli, extensions, migrate, notify
from forgeyard.backup import archive, make, restore, runs, state, upgrade as upgrade_check
from forgeyard.config import get_settings
from forgeyard.db import AuditEvent, BackupRun, BatchFile, ServerSetting, Session, get_engine, new_session, reset_engine
from forgeyard.security import crypto, tls
from tests.conftest import OWNER, make_client, sign_in

PASS = "lantern-harbour-copper-71"
sqlite_only = pytest.mark.sqlite  # restores a SQLite data folder


# ------------------------------------------------------------------ helpers
def setup_owner(c) -> None:
    from tests.conftest import SETUP_TOKEN

    r = c.post("/api/auth/setup", json={"setup_token": SETUP_TOKEN, "username": OWNER[0], "password": OWNER[1]})
    assert r.status_code == 200, r.text


def set_passphrase(c, passphrase=PASS) -> str:
    r = c.post("/api/backups/passphrase", json={"password": OWNER[1], "passphrase": passphrase,
                                                "passphrase_confirm": passphrase})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    return r.text


def add_provider(c) -> None:
    r = c.post("/api/providers", json={"name": "p1", "kind": "openai", "base_url": "https://api.example.com/v1",
                                       "api_key": "sk-test-123456"})
    assert r.status_code == 201, r.text


def add_batch_file(name="file-aaaaaaaaaaaaaaaaaaaaaaaa", body=b'{"custom_id":"1"}\n') -> Path:
    data = get_settings().data_dir
    (data / "batches").mkdir(mode=0o700, exist_ok=True)
    path = data / "batches" / f"{name}.jsonl"
    path.write_bytes(body)
    db = new_session()
    try:
        db.add(BatchFile(public_id=name, owner_key_id=1, purpose="batch", filename="in.jsonl", bytes=len(body), lines=1,
                         sha256="0" * 64, path=f"batches/{name}.jsonl",
                         expires_at=datetime.now(timezone.utc) + timedelta(days=7)))
        db.commit()
    finally:
        db.close()
    return path


def server_with_data(with_ca=True):
    """A server with an owner, a provider (a stored secret), a batch file, its CA, and a backup passphrase. Returns
    the client (started) and the kit."""
    if with_ca:
        tls.make_ca(get_settings().tls_dir)
    c = make_client()
    c.__enter__()
    setup_owner(c)
    add_provider(c)
    add_batch_file()
    kit = set_passphrase(c)
    return c, kit


def run_now(c) -> dict:
    r = c.post("/api/backups/run")
    assert r.status_code == 200, r.text
    return r.json()["run"]


def move_to(monkeypatch, folder: Path) -> None:
    """The next start (and settings) use another data folder: a new, empty server."""
    monkeypatch.setenv("DATA_DIR", str(folder))
    get_settings.cache_clear()
    reset_engine()
    crypto.reset()
    state.reset()


def audit(action: str) -> list:
    db = new_session()
    try:
        return [(e.actor_name, e.target, e.detail) for e in db.scalars(select(AuditEvent).where(AuditEvent.action == action))]
    finally:
        db.close()


def finding_ids(c) -> set[str]:
    return {f["id"] for f in c.get("/api/advisor").json()["findings"]}


def made_archive(monkeypatch, tmp_path):
    c, kit = server_with_data()
    try:
        r = run_now(c)
        assert r["ok"], r
        path = get_settings().backup_path / r["file"]
        kid = crypto.box().kid
    finally:
        c.__exit__(None, None, None)
    return path, kit, kid


# ------------------------------------------------------------------ the archive
@sqlite_only
def test_fy_bak_001_an_archive_holds_every_piece_sealed_and_opens_with_the_passphrase_or_the_kit(tmp_path, monkeypatch):
    """FY-BAK-001: "Back up now" makes forgeyard-backup-<version>-<time>.fybak (0600, folder 0700) whose header names the
    format, version, edition and that the database is in it; the body holds the database, secret.key, the CA and the
    batch file, each with its SHA-256 in the manifest; no key or CA text is readable in the file; it opens with the
    passphrase and with the emergency kit, and not with another passphrase."""
    path, kit, kid = made_archive(monkeypatch, tmp_path)
    assert path.name.startswith(f"forgeyard-backup-{__version__}-") and path.suffix == ".fybak"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    raw = path.read_bytes()
    assert raw[:8] == b"FYBACKUP" and b"PRIVATE KEY" not in raw and b"sk-test-123456" not in raw
    key = (get_settings().data_dir / "secret.key").read_bytes().strip()
    assert key not in raw
    header = restore.header_of(path)
    assert (header["format"], header["version"], header["server_version"], header["edition"], header["database"]) == (
        "forgeyard-backup", 1, __version__, "community", True)
    assert [r["type"] for r in header["recipients"]] == ["passphrase"]
    opened = restore.open_file(path, passphrase=PASS, dest=tmp_path / "x")
    members = {f["member"] for f in opened.manifest["files"]}
    assert members == {"forgeyard.db", "secret.key", "files/tls/ca.key", "files/tls/ca.crt",
                       "files/batches/file-aaaaaaaaaaaaaaaaaaaaaaaa.jsonl"}
    assert opened.manifest["secret_key_kid"] == kid == opened.manifest["db_secret_key_kid"]
    assert opened.manifest["ca_fingerprint"] == opened.manifest["db_ca_fingerprint"] is not None
    assert (tmp_path / "x" / "secret.key").read_bytes().strip() == key
    assert restore.open_file(path, kit=archive.read_kit(kit), dest=tmp_path / "y").manifest["files"]
    with pytest.raises(archive.ArchiveError, match="Wrong passphrase"):
        restore.open_file(path, passphrase="another-passphrase-0", dest=tmp_path / "z")
    assert not (tmp_path / "z").exists() or not any((tmp_path / "z").iterdir())


@sqlite_only
def test_fy_bak_002_a_changed_cut_or_reordered_archive_is_refused(tmp_path, monkeypatch):
    """FY-BAK-002: one changed byte in the header or in the body, an archive cut off at a chunk boundary or inside one,
    two chunks swapped, and a member not in the manifest are each refused with ArchiveError."""
    monkeypatch.setattr(archive, "CHUNK_BYTES", 4096)
    path, _, _ = made_archive(monkeypatch, tmp_path)
    raw = path.read_bytes()
    (n,) = struct.unpack(">I", raw[8:12])
    body = 12 + n
    sealed = 4096 + archive.TAG
    assert len(raw) - body > 3 * sealed, "the test needs several chunks"
    assert restore.open_file(path, passphrase=PASS, dest=tmp_path / "out-whole").manifest["files"]   # unchanged: opens

    def refused(data: bytes, name: str):
        bad = tmp_path / name
        bad.write_bytes(data)
        with pytest.raises(archive.ArchiveError):
            restore.open_file(bad, passphrase=PASS, dest=tmp_path / f"out-{name}")

    header_changed = raw[:12] + raw[12:body].replace(b'"database":true', b'"database":fals', 1) + raw[body:]
    assert header_changed != raw
    refused(header_changed, "header")
    flipped = bytearray(raw)
    flipped[body + 100] ^= 1
    refused(bytes(flipped), "byte")
    refused(raw[:body + 2 * sealed], "cut-at-boundary")
    refused(raw[:-5], "cut-inside")
    swapped = raw[:body] + raw[body + sealed:body + 2 * sealed] + raw[body:body + sealed] + raw[body + 2 * sealed:]
    refused(swapped, "swapped")


# ------------------------------------------------------------------ restore
@sqlite_only
def test_fy_bak_003_restore_into_an_empty_folder_brings_the_server_back_and_ends_every_session(tmp_path, monkeypatch):
    """FY-BAK-003: restored into an empty data folder (the server stopped), the server starts on it with the same
    secret key and CA, its stored secrets readable; every session is ended, `server.restored` is audited, Setup health
    asks to review keys and machines until an admin marks it reviewed, and the marker file is gone."""
    path, _, kid = made_archive(monkeypatch, tmp_path)
    ca_fp = tls.fingerprint((get_settings().tls_dir / "ca.crt").read_bytes())
    db = new_session()
    try:
        live_before = db.scalar(text("SELECT count(*) FROM sessions WHERE revoked_at IS NULL"))
    finally:
        db.close()
    assert live_before >= 1
    move_to(monkeypatch, tmp_path / "new-data")
    report = restore.restore(path, passphrase=PASS)
    data = get_settings().data_dir
    assert (data / "restored.json").is_file() and (data / "forgeyard.db").is_file()
    assert stat.S_IMODE((data / "secret.key").stat().st_mode) == 0o600
    assert stat.S_IMODE((data / "tls").stat().st_mode) == 0o700
    assert (data / "batches" / "file-aaaaaaaaaaaaaaaaaaaaaaaa.jsonl").read_bytes() == b'{"custom_id":"1"}\n'
    assert any("--copy" in w for w in report.warnings)
    with make_client() as c:
        assert crypto.box().kid == kid
        assert tls.fingerprint((data / "tls" / "ca.crt").read_bytes()) == ca_fp
        assert not (data / "restored.json").exists()
        db = new_session()
        try:
            assert db.scalar(select(Session).where(Session.revoked_at.is_(None))) is None
            assert {s.revoked_reason for s in db.scalars(select(Session))} == {"restored"}
        finally:
            db.close()
        (actor, target, detail), = audit("server.restored")
        assert (actor, target, detail["copy"], detail["sessions_ended"]) == ("cli", path.name, False, live_before)
        owner = sign_in(c, *OWNER)
        assert [p["name"] for p in owner.get("/api/providers").json()["providers"]] == ["p1"]
        assert "restored-review" in finding_ids(owner) and "restored-copy" not in finding_ids(owner)
        assert notify.sending()
        r = owner.post("/api/backups/restored/reviewed")
        assert r.status_code == 200 and r.json()["restored"]["reviewed"]["by"] == OWNER[0]
        assert "restored-review" not in finding_ids(owner)
        assert audit("backup.restore_reviewed")


@sqlite_only
def test_fy_bak_004_restore_refuses_a_folder_with_data_unless_forced(tmp_path, monkeypatch):
    """FY-BAK-004: restoring over a data folder that holds a database, a key or a CA is refused and writes nothing;
    with --force what was there (the database with its -wal and -shm too) is moved into data/replaced-<time>/ first."""
    path, _, _ = made_archive(monkeypatch, tmp_path)
    data = get_settings().data_dir
    before = sorted(p.name for p in data.iterdir())
    with pytest.raises(restore.RestoreRefused, match="already holds data"):
        restore.restore(path, passphrase=PASS)
    assert sorted(p.name for p in data.iterdir()) == before and not (data / "restored.json").exists()
    (data / "forgeyard.db-wal").write_bytes(b"stale")
    restore.restore(path, passphrase=PASS, force=True)
    aside = [p for p in data.iterdir() if p.name.startswith("replaced-")]
    assert len(aside) == 1 and {"forgeyard.db", "forgeyard.db-wal", "secret.key", "tls"} <= {p.name for p in aside[0].iterdir()}
    assert not (data / "forgeyard.db-wal").exists() and (data / "restored.json").is_file()


@sqlite_only
def test_fy_bak_005_a_newer_or_unknown_archive_is_refused_before_anything_is_written(tmp_path, monkeypatch):
    """FY-BAK-005: an archive made by a newer Forgeyard is refused from its header (no key asked), and one whose
    database is at a revision this code does not know (a newer version's, an extension's without the package) is
    refused naming the version and the extensions; the empty data folder stays empty."""
    path, _, _ = made_archive(monkeypatch, tmp_path)
    raw = path.read_bytes()
    (n,) = struct.unpack(">I", raw[8:12])
    header = json.loads(raw[12:12 + n])
    header["server_version"] = "99.0.0"
    newer = tmp_path / "newer.fybak"
    newer.write_bytes(archive.header_bytes(header) + raw[12 + n:])
    move_to(monkeypatch, tmp_path / "empty")
    with pytest.raises(restore.RestoreRefused, match="Forgeyard 99.0.0"):
        restore.restore(newer, passphrase=PASS)
    assert not any((tmp_path / "empty").iterdir())
    assert cli.main(["restore", str(newer), "--passphrase-file", str(_pass_file(tmp_path))]) == 2
    monkeypatch.setattr(restore, "unknown_revisions", lambda revs: ["ee_0099_future"])
    with pytest.raises(restore.RestoreRefused, match="ee_0099_future.*community edition"):
        restore.restore(path, passphrase=PASS)
    assert sorted(p.name for p in (tmp_path / "empty").iterdir()) == []


def _pass_file(tmp_path, text=PASS) -> Path:
    f = tmp_path / "pass.txt"
    f.write_text(text + "\n")
    return f


@sqlite_only
def test_fy_bak_006_a_copy_sends_nothing_until_an_admin_clears_it(tmp_path, monkeypatch):
    """FY-BAK-006: restored with --copy, the server sends no notification or heartbeat (notify.sending() is False,
    a test message is refused 409 notify_off, /api/info says outbound_held) and Setup health says so, until an admin
    clears it on Backups (audited); a user cannot."""
    path, _, _ = made_archive(monkeypatch, tmp_path)
    move_to(monkeypatch, tmp_path / "copy")
    restore.restore(path, passphrase=PASS, copy=True)
    with make_client() as c:
        owner = sign_in(c, *OWNER)
        assert state.outbound_held() and not notify.sending()
        assert owner.get("/api/info").json()["outbound_held"] is True
        assert "restored-copy" in finding_ids(owner)
        ch = owner.post("/api/notify/channels", json={"name": "ops", "kind": "webhook", "config": {},
                                                      "secret": "https://hooks.example.com/x"})
        if ch.status_code == 201:
            r = owner.post(f"/api/notify/channels/{ch.json()['id']}/test")
            assert r.status_code == 409 and r.json()["detail"]["code"] == "notify_off"
        from tests.conftest import add_user
        add_user(owner, "ursula")
        assert sign_in(c, "ursula", "quiet-meadow-4821").post("/api/backups/restored/release").status_code == 403
        r = owner.post("/api/backups/restored/release")
        assert r.status_code == 200 and r.json()["outbound_held"] is False
        assert notify.sending() and "restored-copy" not in finding_ids(owner) and audit("backup.copy_released")


# ------------------------------------------------------------------ pieces that must not be made again
@sqlite_only
def test_fy_bak_007_a_start_without_the_recorded_ca_is_refused_and_no_new_ca_is_made(tmp_path, monkeypatch):
    """FY-BAK-007: the first start records the CA in data/tls/; a later start with tls/ gone, or with another CA in it,
    is refused (PieceMissing, `serve` exits 2) and no CA is made, also by the replicas' CA path; `tls forget-ca --yes`
    (audited) lets the next start make and record a new one."""
    from forgeyard.security import replica_tls

    tls.make_ca(get_settings().tls_dir)
    with make_client() as c:
        setup_owner(c)
    recorded = tls.fingerprint((get_settings().tls_dir / "ca.crt").read_bytes())
    db = new_session()
    try:
        assert db.get(ServerSetting, state.CA_SETTING).value == {"fingerprint": recorded}
    finally:
        db.close()
    tls_dir = get_settings().tls_dir
    tls_dir.rename(tmp_path / "tls-away")
    reset_engine()
    with pytest.raises(state.PieceMissing, match="missing"):
        with make_client():
            pass
    assert not tls_dir.exists()
    monkeypatch.setattr("forgeyard.cli.uvicorn", None, raising=False)
    assert cli._serve() == 2 and not tls_dir.exists()
    with pytest.raises(replica_tls.IssueError):
        replica_tls.ensure_ca()
    with pytest.raises(tls.TlsError, match="a new one is not made"):   # the server certificate's path too
        tls.ensure()
    assert not (tls_dir / "ca.crt").exists()
    tls.make_ca(tls_dir)   # another CA
    reset_engine()
    with pytest.raises(state.PieceMissing, match="another server"):
        with make_client():
            pass
    assert cli.main(["tls", "forget-ca"]) == 2
    assert cli.main(["tls", "forget-ca", "--yes"]) == 0
    assert audit("tls.ca_forgotten")[0][2]["fingerprint"] == recorded
    reset_engine()
    state.reset()
    with make_client():
        pass
    db = new_session()
    try:
        assert db.get(ServerSetting, state.CA_SETTING).value["fingerprint"] == tls.fingerprint((tls_dir / "ca.crt").read_bytes())
    finally:
        db.close()


@sqlite_only
def test_fy_bak_008_each_piece_missing_from_a_restored_folder(tmp_path, monkeypatch):
    """FY-BAK-008 (split state): a restored folder with secret.key removed is refused at start (no new key); with tls/
    removed it is refused (no new CA); with a batch file removed it starts, and `restore --check` of an archive whose
    batch file was gone when it was made exits 1 naming the count."""
    path, _, _ = made_archive(monkeypatch, tmp_path)
    for piece in ("secret.key", "tls"):
        folder = tmp_path / f"without-{piece}"
        move_to(monkeypatch, folder)
        restore.restore(path, passphrase=PASS)
        target = folder / piece
        if target.is_dir():
            import shutil
            shutil.rmtree(target)
        else:
            target.unlink()
        with pytest.raises((crypto.SecretKeyError, state.PieceMissing)):
            with make_client():
                pass
        assert not (folder / piece).exists(), piece
    folder = tmp_path / "without-batch"
    move_to(monkeypatch, folder)
    restore.restore(path, passphrase=PASS)
    (folder / "batches" / "file-aaaaaaaaaaaaaaaaaaaaaaaa.jsonl").unlink()
    with make_client() as c:
        owner = sign_in(c, *OWNER)
        set_passphrase(owner)
        assert run_now(owner)["detail"]["missing_batch_files"] == 1
        newest = make.archives()[0]
    report = restore.rehearse(newest, passphrase=PASS)
    assert report.code == 1 and any("1 batch file" in w for w in report.warnings)


# ------------------------------------------------------------------ the schedule and the console
@sqlite_only
def test_fy_bak_009_scheduled_backups_wait_for_a_passphrase_run_once_a_day_and_keep_seven(tmp_path, monkeypatch):
    """FY-BAK-009: without a passphrase nothing runs and Setup health asks for one; with it, a check at 02:59 makes
    nothing, at 03:00 one archive (a `scheduled` run), again the same day nothing, the next day one more; after the
    tenth day seven archives are left; turned off, nothing runs."""
    with make_client() as c:
        setup_owner(c)
        tz = timezone(timedelta(hours=8))
        day = datetime(2026, 12, 1, 2, 59, tzinfo=tz)
        assert runs.tick(day.replace(hour=4)) is None and make.archives() == []
        assert "backup-passphrase" in finding_ids(c)
        set_passphrase(c)
        assert "backup-passphrase" not in finding_ids(c)
        assert runs.tick(day) is None
        stamps = iter(range(100))
        real_make = make.make
        monkeypatch.setattr(make, "make", lambda pk, **kw: real_make(
            pk, now=datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=next(stamps)), **kw))
        monkeypatch.setattr(runs, "utcnow", lambda: day.astimezone(timezone.utc) + timedelta(minutes=1))
        first = runs.tick(day + timedelta(minutes=1))
        assert first["ok"] and first["kind"] == "scheduled" and len(make.archives()) == 1
        assert runs.tick(day + timedelta(hours=5)) is None
        for d in range(1, 10):
            when = day + timedelta(days=d, minutes=1)
            monkeypatch.setattr(runs, "utcnow", lambda when=when: when.astimezone(timezone.utc))
            assert runs.tick(when)["ok"]
        assert len(make.archives()) == 7
        r = c.put("/api/backups/schedule", json={"enabled": False, "hour": 3, "keep": 7})
        assert r.status_code == 200 and audit("backup.schedule_changed")
        when = day + timedelta(days=11, minutes=1)
        assert runs.tick(when) is None


@sqlite_only
def test_fy_bak_010_the_console_lists_downloads_and_admins_only(tmp_path, monkeypatch):
    """FY-BAK-010: Backups shows the passphrase state, schedule, folder, archives and runs; "Back up now" without a
    passphrase is 409 backup_passphrase_unset; a wrong password does not set one (401, audited); a user gets 403
    everywhere; a download is the archive itself (audited) and a name outside the folder is 404."""
    from tests.conftest import add_user

    with make_client() as c:
        setup_owner(c)
        assert c.post("/api/backups/run").json()["detail"]["code"] == "backup_passphrase_unset"
        r = c.post("/api/backups/passphrase", json={"password": "not-it-at-all-1", "passphrase": PASS,
                                                    "passphrase_confirm": PASS})
        assert r.status_code == 401 and audit("backup.passphrase_failed")
        r = c.post("/api/backups/passphrase", json={"password": OWNER[1], "passphrase": "short",
                                                    "passphrase_confirm": "short"})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "weak_passphrase"
        kit = set_passphrase(c)
        assert archive.read_kit(kit).key and audit("backup.passphrase_set")
        run = run_now(c)
        info = c.get("/api/backups").json()
        assert info["passphrase"]["set"] and info["schedule"] == {"enabled": True, "hour": 3, "keep": 7}
        assert [a["name"] for a in info["archives"]] == [run["file"]] and info["runs"][0]["ok"]
        r = c.get(f"/api/backups/files/{run['file']}")
        assert r.status_code == 200 and r.content == (get_settings().backup_path / run["file"]).read_bytes()
        assert audit("backup.downloaded") and audit("backup.made")
        assert c.get("/api/backups/files/..%2Fsecret.key").status_code == 404
        add_user(c, "ursula")
        user = sign_in(c, "ursula", "quiet-meadow-4821")
        for method, url in (("get", "/api/backups"), ("post", "/api/backups/run"),
                            ("get", f"/api/backups/files/{run['file']}"), ("put", "/api/backups/schedule")):
            assert getattr(user, method)(url, **({"json": {"enabled": True, "hour": 3, "keep": 7}} if method == "put"
                                                 else {})).status_code == 403


@sqlite_only
def test_fy_bak_011_a_failed_backup_is_recorded_and_is_an_error_in_setup_health(tmp_path, monkeypatch):
    """FY-BAK-011: a backup that cannot be made leaves no file (no .part either), is a run with ok False and its
    error, and Setup health shows `backup-failed` as an error until the next good one."""
    with make_client() as c:
        setup_owner(c)
        set_passphrase(c)
        monkeypatch.setattr(make, "sqlite_copy", lambda *a: (_ for _ in ()).throw(make.BackupFailed("disk full")))
        r = run_now(c)
        assert r["ok"] is False and "disk full" in r["detail"]["error"]
        assert list(get_settings().backup_path.iterdir()) == []
        f = next(f for f in c.get("/api/advisor").json()["findings"] if f["id"] == "backup-failed")
        assert f["severity"] == "error"
        monkeypatch.undo()
        assert run_now(c)["ok"] and "backup-failed" not in finding_ids(c)


@sqlite_only
def test_fy_bak_012_cli_backup_restore_and_check(tmp_path, monkeypatch, caplog):
    """FY-BAK-012: `forgeyard backup` (no passphrase on the server: --passphrase-file) makes an archive and a `cli` run;
    `restore --check` exits 0 and restores nothing; a wrong passphrase exits 2; `restore --copy` into an empty folder
    exits 0 and the next start holds notifications."""
    with make_client() as c:
        setup_owner(c)
        add_provider(c)
    reset_engine()
    assert cli.main(["backup", "--passphrase-file", str(_pass_file(tmp_path, "short"))]) == 2
    assert cli.main(["backup", "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    path = make.archives()[0]
    db = new_session()
    try:
        assert [(r.kind, r.ok, r.file) for r in db.scalars(select(BackupRun))] == [("cli", True, path.name)]
    finally:
        db.close()
    reset_engine()
    move_to(monkeypatch, tmp_path / "target")
    assert cli.main(["restore", "--check", str(path), "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    assert not (tmp_path / "target").exists() or not (tmp_path / "target" / "forgeyard.db").exists()
    assert cli.main(["restore", str(path), "--passphrase-file", str(_pass_file(tmp_path, "wrong-passphrase-12"))]) == 2
    assert cli.main(["restore", str(path), "--copy", "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    with make_client():
        assert state.outbound_held()


@sqlite_only
def test_fy_bak_013_extension_hooks_add_files_refuse_starts_and_see_restores(tmp_path, monkeypatch):
    """FY-BAK-013: an extension's file (backup_files) goes into the archive and comes back on restore; its
    start_check refuses a start whose piece is missing; its restored hook runs once, at the first start; backup_made
    gets the archive; a backup_made hook that raises is recorded on the run and the archive stays."""
    seen = {"restored": [], "made": []}

    def register():
        reg = extensions.registry
        reg.backup_files(lambda s: [s.data_dir / "ext-tail.json"])
        reg.start_check(lambda s: None if (s.data_dir / "ext-tail.json").is_file() else "ext-tail.json is missing")
        reg.restored(lambda db, info: seen["restored"].append(info["archive"]))
        reg.backup_made(lambda db, made: seen["made"].append(made.path.name))

    monkeypatch.setattr(extensions, "load", lambda version=__version__: (extensions.registry.reset(), register(),
                                                                         extensions.registry)[2])
    (get_settings().data_dir / "ext-tail.json").write_text('{"tail": 7}')
    path, _, _ = made_archive(monkeypatch, tmp_path)
    assert seen["made"] == [path.name]
    move_to(monkeypatch, tmp_path / "back")
    restore.restore(path, passphrase=PASS)
    assert (tmp_path / "back" / "ext-tail.json").read_text() == '{"tail": 7}'
    with make_client():
        pass
    assert seen["restored"] == [path.name]
    with make_client():
        pass
    assert seen["restored"] == [path.name]
    (tmp_path / "back" / "ext-tail.json").unlink()
    reset_engine()
    with pytest.raises(state.PieceMissing, match="ext-tail.json is missing"):
        with make_client():
            pass
    (tmp_path / "back" / "ext-tail.json").write_text("{}")
    reset_engine()
    with make_client() as c:
        extensions.registry.backup_made(lambda db, made: 1 / 0)
        owner = sign_in(c, *OWNER)
        r = run_now(owner)
        assert r["ok"] and r["detail"]["hooks"][0]["error"].startswith("ZeroDivisionError")
        assert (get_settings().backup_path / r["file"]).is_file()


# ------------------------------------------------------------------ the upgrade pre-check
def test_fy_upg_001_every_migration_declares_its_effect():
    """FY-UPG-001: every migration (and an extension's) declares `forgeyard_effect` (additive, rewrites or removes) and
    a non-empty `forgeyard_note`; check-upgrade reports them."""
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(migrate.alembic_config())
    revs = list(script.walk_revisions("base", "heads"))
    assert len(revs) >= 31
    for rev in revs:
        m = rev.module
        assert getattr(m, "forgeyard_effect", None) in upgrade_check.EFFECTS, rev.revision
        assert isinstance(getattr(m, "forgeyard_note", None), str) and m.forgeyard_note.strip(), rev.revision
    assert {r.revision: r.module.forgeyard_effect for r in revs}["0019_remove_apps"] == "removes"


def test_fy_upg_002_a_migration_without_a_declaration_fails_the_check(tmp_path, monkeypatch):
    """FY-UPG-002: the check of FY-UPG-001 finds a migration without a declaration (an extension's, here)."""
    from alembic.script import ScriptDirectory

    versions = tmp_path / "ext_versions"
    versions.mkdir()
    (versions / "x_0001_thing.py").write_text(
        'revision = "x_0001_thing"\ndown_revision = None\nbranch_labels = ("x",)\ndepends_on = None\n'
        "def upgrade():\n    pass\n\ndef downgrade():\n    pass\n")
    extensions.registry.migrations(versions)
    script = ScriptDirectory.from_config(migrate.alembic_config())
    undeclared = [r.revision for r in script.walk_revisions("base", "heads")
                  if getattr(r.module, "forgeyard_effect", None) not in upgrade_check.EFFECTS]
    assert undeclared == ["x_0001_thing"]


def _db_at(monkeypatch, revision: str) -> None:
    with make_client() as c:
        setup_owner(c)
    cfg = migrate.alembic_config()
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, revision)
    reset_engine()


@sqlite_only
def test_fy_upg_003_check_upgrade_lists_pending_migrations_and_exits_by_what_needs_you(tmp_path, monkeypatch, capsys):
    """FY-UPG-003: check-upgrade lists the pending migrations with their effect; additive ones need nothing, one that
    rewrites data (0032, 1.7.1) or 0024 needs attention and exits 1; the database file is not written (same bytes, no
    -wal made); a database newer than the code exits 2; no database exits 2."""
    _db_at(monkeypatch, "0029_gpu_choice")
    db_file = get_settings().data_dir / "forgeyard.db"
    for side in ("-wal", "-shm"):
        Path(str(db_file) + side).unlink(missing_ok=True)
    before = db_file.read_bytes()
    code, r = upgrade_check.report()
    assert [(m["revision"], m["effect"]) for m in r["migrations"]] == [("0030_usage_per_deployment", "additive"),
                                                                       ("0031_backup_runs", "additive"),
                                                                       ("0032_node_teams", "rewrites"),
                                                                       ("0033_node_public_key", "additive"),
                                                                       ("0034_lora_adapters", "additive"),
                                                                       ("0035_unpin_removed_machines", "rewrites"),
                                                                       ("0036_training", "additive"),
                                                                       ("0037_dataset_source", "additive")]
    rewrites = [a for a in r["attention"] if a.startswith("Migration ")]
    assert code == 1 and [a.split()[1] for a in rewrites] == ["0032_node_teams", "0035_unpin_removed_machines"]
    assert db_file.read_bytes() == before and not Path(str(db_file) + "-wal").exists()
    assert cli.main(["check-upgrade", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["migrations"][0]["revision"] == "0030_usage_per_deployment"
    conn = sqlite3.connect(db_file)
    conn.execute("UPDATE alembic_version SET version_num = '0023_gpu_usage'")
    conn.commit()
    code, r = upgrade_check.report()
    assert code == 1 and any("0024_stable_ids rewrites" in a for a in r["attention"])
    conn.execute("UPDATE alembic_version SET version_num = '0099_future'")
    conn.commit()
    conn.close()
    code, r = upgrade_check.report()
    assert code == 2 and "downgrade" in r["problems"][0]
    db_file.unlink()
    assert upgrade_check.report()[0] == 2


@sqlite_only
def test_fy_upg_004_require_backup_hours_refuses_a_migrating_start_without_a_recent_backup(tmp_path, monkeypatch):
    """FY-UPG-004: with UPGRADE_REQUIRE_BACKUP_HOURS=24 a start that would migrate is refused (UpgradeRefused) and the
    database keeps its revision, until an archive with the database from the last 24 hours is in the backup folder;
    check-upgrade says so (exit 1). Without the setting the start only warns."""
    _db_at(monkeypatch, "0030_usage_per_deployment")
    monkeypatch.setenv("UPGRADE_REQUIRE_BACKUP_HOURS", "24")
    get_settings.cache_clear()
    code, r = upgrade_check.report()
    assert code == 1 and r["backup"]["refused"]
    with pytest.raises(migrate.UpgradeRefused):
        migrate.upgrade()
    reset_engine()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0030_usage_per_deployment"
    reset_engine()
    assert cli.main(["backup", "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    reset_engine()
    assert upgrade_check.report()[1]["backup"]["refused"] is False
    migrate.upgrade()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0037_dataset_source"


def test_fy_upg_005_restore_versions_compare_as_releases():
    """FY-UPG-005: release order for the newer-version refusal: rc before the release, numbers compared as numbers."""
    k = restore.version_key
    assert k("1.7.0rc3") < k("1.7.0") < k("1.7.1") < k("1.7.10") < k("1.10.0") and k("1.7") == k("1.7.0")


@sqlite_only
def test_fy_bak_014_an_archive_restores_into_postgresql_only_with_a_dump(tmp_path, monkeypatch):
    """FY-BAK-014: a SQLite archive is refused by a server set to PostgreSQL (DATABASE_URL), nothing written."""
    path, _, _ = made_archive(monkeypatch, tmp_path)
    move_to(monkeypatch, tmp_path / "pg")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:1/none")
    get_settings.cache_clear()
    with pytest.raises(restore.RestoreRefused, match="uses PostgreSQL"):
        restore.restore(path, passphrase=PASS)
    assert not (tmp_path / "pg" / "secret.key").exists()


def test_fy_bak_015_the_tar_members_are_checked(tmp_path):
    """FY-BAK-015: a member outside the allowed names (a path that climbs out, the backups folder, a link) is refused,
    and so is a well-sealed archive whose members differ from its manifest (a member changed before sealing)."""
    for name in ("../evil", "files/../secret.key", "files/backups/x", "/abs", "other.txt", "files/a\\b"):
        assert not restore._member_ok(name), name
    for name in ("forgeyard.db", "secret.key", "files/tls/ca.key", "files/batches/x.jsonl", "manifest.json"):
        assert restore._member_ok(name), name
    dek = os.urandom(32)
    pk = archive.derive(PASS)
    header, prefix = archive.new_header(created_at="2026-12-17T00:00:00+00:00", server_version=__version__,
                                        edition="community", database=False,
                                        recipients=[archive.passphrase_recipient(pk, dek)])
    out = io.BytesIO()
    hb = archive.header_bytes(header)
    out.write(hb)
    import hashlib

    w = archive.SealingWriter(out, dek, prefix, hashlib.sha256(hb).digest())
    with tarfile.open(fileobj=w, mode="w|gz") as tar:
        info = tarfile.TarInfo("files/link")
        info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(info)
    w.close()
    p = tmp_path / "evil.fybak"
    p.write_bytes(out.getvalue())
    with pytest.raises(archive.ArchiveError, match="should not"):
        restore.open_file(p, passphrase=PASS, dest=tmp_path / "x")

    def sealed(members: dict, name: str) -> Path:
        buf = io.BytesIO()
        buf.write(hb)
        w = archive.SealingWriter(buf, dek, prefix, hashlib.sha256(hb).digest())
        with tarfile.open(fileobj=w, mode="w|gz") as tar:
            for member, data in members.items():
                info = tarfile.TarInfo(member)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        w.close()
        path = tmp_path / name
        path.write_bytes(buf.getvalue())
        return path

    key = b"k" * 44
    listed = {"format": archive.FORMAT, "files": [{"member": "secret.key", "sha256": hashlib.sha256(key).hexdigest(),
                                                   "bytes": len(key)}]}
    good = sealed({"secret.key": key, "manifest.json": json.dumps(listed).encode()}, "good.fybak")
    assert restore.open_file(good, passphrase=PASS, dest=tmp_path / "good").manifest == listed
    changed = sealed({"secret.key": b"x" * 44, "manifest.json": json.dumps(listed).encode()}, "changed.fybak")
    with pytest.raises(archive.ArchiveError, match="does not match its manifest"):
        restore.open_file(changed, passphrase=PASS, dest=tmp_path / "changed")



# ------------------------------------------------------------------ training datasets (#575)
DATASET_ROWS = b"".join(json.dumps({"messages": [{"role": "user", "content": f"question {i}"},
                                                 {"role": "assistant", "content": f"answer {i}"}]}).encode() + b"\n"
                        for i in range(10))


def add_dataset(c, name: str) -> dict:
    r = c.post("/api/training/datasets", content=DATASET_ROWS, params={"name": name},
               headers={"X-Filename": f"{name}.jsonl"})
    assert r.status_code == 201, r.text
    return r.json()


def server_with_datasets():
    """server_with_data, the catalog's acceptance models, and two datasets: `kept`, and `gone` (deleted). Returns the
    client (started), kept's answer, gone's answer and the SHA-256 of kept's file on disk."""
    import hashlib

    from tests.test_scheduler import seed_catalog

    c, _ = server_with_data()
    seed_catalog()
    kept, gone = add_dataset(c, "kept"), add_dataset(c, "gone")
    assert c.delete(f"/api/training/datasets/{gone['id']}").status_code == 200
    sha = hashlib.sha256((get_settings().data_dir / "datasets" / f"{kept['id']}.jsonl").read_bytes()).hexdigest()
    return c, kept, gone, sha


@sqlite_only
def test_fy_bak_016_a_backup_carries_the_training_datasets_and_a_restore_puts_them_back(tmp_path, monkeypatch):
    """FY-BAK-016 (#575): an archive holds the file of every training dataset that is not deleted (`files/datasets/
    <id>.jsonl`, with its SHA-256 in the manifest), and not a deleted one's; the live-database reading (PostgreSQL's
    path) names the same files. Restored into an empty data folder, the file is back with the same SHA-256 as at
    upload (file 0600, folder 0700), the server lists the dataset and a training job can use it. A data folder that
    already has `datasets/` is refused without --force; with it, that folder is moved aside."""
    import hashlib

    c, kept, gone, sha = server_with_datasets()
    try:
        assert make._read_live(get_settings())["datasets"] == [f"datasets/{kept['id']}.jsonl"]
        r = run_now(c)
        assert r["ok"] and r["detail"]["missing_dataset_files"] == 0, r
        path = get_settings().backup_path / r["file"]
    finally:
        c.__exit__(None, None, None)
    opened = restore.open_file(path, passphrase=PASS, dest=tmp_path / "opened")
    members = {f["member"]: f["sha256"] for f in opened.manifest["files"]}
    assert members[f"files/datasets/{kept['id']}.jsonl"] == sha
    assert not [m for m in members if gone["id"] in m]
    assert opened.manifest["missing_dataset_files"] == []

    in_the_way = tmp_path / "in-the-way"
    (in_the_way / "datasets").mkdir(parents=True)
    move_to(monkeypatch, in_the_way)
    with pytest.raises(restore.RestoreRefused, match="datasets"):
        restore.restore(path, passphrase=PASS)
    restore.restore(path, passphrase=PASS, force=True)
    assert [p.name for p in in_the_way.glob("replaced-*/*")] == ["datasets"]

    move_to(monkeypatch, tmp_path / "new-data")
    restore.restore(path, passphrase=PASS)
    data = get_settings().data_dir
    stored = data / "datasets" / f"{kept['id']}.jsonl"
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == sha
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert stat.S_IMODE((data / "datasets").stat().st_mode) == 0o700
    assert sorted(p.name for p in (data / "datasets").iterdir()) == [f"{kept['id']}.jsonl"]
    with make_client() as c2:
        owner = sign_in(c2, *OWNER)
        assert owner.get(f"/api/training/datasets/{kept['id']}").json()["dataset"]["id"] == kept["id"]
        job = owner.post("/api/training/jobs", json={"model": "qwen3-4b", "training_file": kept["id"]})
        assert job.status_code == 201, job.text
        assert job.json()["training_file"] == kept["id"]


@sqlite_only
def test_fy_bak_017_a_dataset_file_missing_when_the_backup_runs_is_named_and_an_older_archive_restores(
        tmp_path, monkeypatch, caplog):
    """FY-BAK-017 (#575): a dataset whose file is gone from disk when the backup runs is listed in the manifest's
    `missing_dataset_files` and counted in the run (and `forgeyard backup` logs the count); `restore --check` exits 1 naming one dataset file. An archive
    shaped like one made before #575 (no dataset files, no `missing_dataset_files` in its manifest, dataset rows in
    its database) still restores: every other piece comes back, and the restore warns about the one missing file."""
    import hashlib

    c, kept, _, _ = server_with_datasets()
    try:
        r = run_now(c)
        assert r["ok"], r
        before_fix = get_settings().backup_path / r["file"]
        (get_settings().data_dir / "datasets" / f"{kept['id']}.jsonl").unlink()
        r = run_now(c)
        assert r["ok"] and r["detail"]["missing_dataset_files"] == 1, r
        missing = get_settings().backup_path / r["file"]
    finally:
        c.__exit__(None, None, None)
    reset_engine()
    caplog.clear()
    assert cli.main(["backup", "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    assert "1 training dataset file(s) the database names were not on disk" in caplog.text
    report = restore.rehearse(missing, passphrase=PASS)
    assert report.code == 1 and any("1 training dataset file" in w for w in report.warnings), report
    assert restore.open_file(missing, passphrase=PASS, dest=tmp_path / "m").manifest["missing_dataset_files"] == [
        f"datasets/{kept['id']}.jsonl"]

    # Re-seal the first archive without its dataset file and without the new manifest key (what a server before #575 wrote).
    opened = restore.open_file(before_fix, passphrase=PASS, dest=tmp_path / "old")
    manifest = dict(opened.manifest)
    del manifest["missing_dataset_files"]
    manifest["files"] = [f for f in manifest["files"] if not f["member"].startswith("files/datasets/")]
    dek = os.urandom(32)
    header, prefix = archive.new_header(created_at=manifest["created_at"], server_version=__version__,
                                        edition="community", database=True,
                                        recipients=[archive.passphrase_recipient(archive.derive(PASS), dek)])
    hb = archive.header_bytes(header)
    old = tmp_path / "older.fybak"
    with old.open("wb") as out:
        out.write(hb)
        w = archive.SealingWriter(out, dek, prefix, hashlib.sha256(hb).digest())
        with tarfile.open(fileobj=w, mode="w|gz") as tar:
            for f in manifest["files"]:
                tar.add(opened.folder / f["member"], arcname=f["member"])
            body = json.dumps(manifest).encode()
            info = tarfile.TarInfo(make.MANIFEST)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        w.close()
    move_to(monkeypatch, tmp_path / "from-older")
    report = restore.restore(old, passphrase=PASS)
    data = get_settings().data_dir
    assert any("1 training dataset file" in w for w in report.warnings), report
    assert (data / "batches" / "file-aaaaaaaaaaaaaaaaaaaaaaaa.jsonl").read_bytes() == b'{"custom_id":"1"}\n'
    assert not (data / "datasets").exists()
    with make_client() as c2:
        owner = sign_in(c2, *OWNER)
        assert [p["name"] for p in owner.get("/api/providers").json()["providers"]] == ["p1"]


# ------------------------------------------------------------------ trained adapters (#590)
ADAPTER_BYTES = {"adapter_config.json": b'{"peft_type": "LORA", "r": 8}', "adapter_model.safetensors": b"\x08" * 64}


def server_with_trained_adapter(job_id: int = 42):
    """server_with_data, the catalog's acceptance models and a trained adapter in the catalog (model kind "trained",
    meta naming training job `job_id` and its two files' sizes and SHA-256) with its files in data/adapters/<job id>/.
    Also a folder of adapter files no catalog entry names. Returns the client (started) and the files' SHA-256."""
    import hashlib

    from forgeyard.db import CatalogModel
    from forgeyard.training import adapters
    from tests.test_scheduler import seed_catalog

    c, _ = server_with_data()
    seed_catalog()
    sha = {}
    for job in (job_id, job_id + 1):   # job_id + 1: files on disk that no catalog entry names
        d = adapters.ensure_folder(job)
        for name, body in ADAPTER_BYTES.items():
            (d / name).write_bytes(body)
            os.chmod(d / name, 0o600)
            sha[name] = hashlib.sha256(body).hexdigest()
    db = new_session()
    try:
        base = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b"))
        db.add(CatalogModel(name="qwen3-4b-sql", source=f"trained://{job_id}", kind="trained", format="safetensors",
                            task="adapter", engine_args={}, size_bytes=1, base_model_id=base.id,
                            meta={"training_job_id": job_id, "training_job": "ftjob-x",
                                  "files": [{"path": n, "size": len(b), "sha256": sha[n]} for n, b in ADAPTER_BYTES.items()]}))
        db.commit()
    finally:
        db.close()
    return c, sha


@sqlite_only
def test_fy_bak_018_a_backup_carries_trained_adapters_and_a_restore_puts_them_where_the_server_serves_them(
        tmp_path, monkeypatch):
    """FY-BAK-018 (#590): an archive holds both files of every trained adapter in the catalog (`files/adapters/<job
    id>/<file>`, SHA-256 in the manifest), not adapter files no catalog entry names; the live-database reading
    (PostgreSQL's path) names the same files. A data folder that already has `adapters/` is refused without --force.
    Restored into an empty data folder, each file is back in the folder the server serves deployments from
    (training/adapters.folder), with the SHA-256 the catalog entry records, file 0600 and folders 0700."""
    import hashlib

    from forgeyard.db import CatalogModel
    from forgeyard.training import adapters

    c, sha = server_with_trained_adapter(42)
    try:
        want = ["adapters/42/adapter_config.json", "adapters/42/adapter_model.safetensors"]
        assert make._read_live(get_settings())["adapters"] == want
        r = run_now(c)
        assert r["ok"] and r["detail"]["missing_adapter_files"] == 0, r
        path = get_settings().backup_path / r["file"]
    finally:
        c.__exit__(None, None, None)
    opened = restore.open_file(path, passphrase=PASS, dest=tmp_path / "opened")
    members = {f["member"]: f["sha256"] for f in opened.manifest["files"]}
    assert {m: v for m, v in members.items() if m.startswith("files/adapters/")} == {
        "files/adapters/42/adapter_config.json": sha["adapter_config.json"],
        "files/adapters/42/adapter_model.safetensors": sha["adapter_model.safetensors"]}
    assert opened.manifest["missing_adapter_files"] == []

    in_the_way = tmp_path / "in-the-way"
    (in_the_way / "adapters").mkdir(parents=True)
    move_to(monkeypatch, in_the_way)
    with pytest.raises(restore.RestoreRefused, match="adapters"):
        restore.restore(path, passphrase=PASS)

    move_to(monkeypatch, tmp_path / "new-data")
    restore.restore(path, passphrase=PASS)
    served = adapters.folder(42)
    assert sorted(p.name for p in served.iterdir()) == sorted(ADAPTER_BYTES)
    assert not adapters.folder(43).exists()
    db = new_session()
    try:
        entry = db.scalar(select(CatalogModel).where(CatalogModel.name == "qwen3-4b-sql"))
        for f in entry.meta["files"]:
            stored = served / f["path"]
            assert hashlib.sha256(stored.read_bytes()).hexdigest() == f["sha256"]
            assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    finally:
        db.close()
    assert stat.S_IMODE(served.stat().st_mode) == 0o700
    assert stat.S_IMODE(served.parent.stat().st_mode) == 0o700


@sqlite_only
def test_fy_bak_019_a_trained_adapter_file_missing_when_the_backup_runs_is_named_and_counted(tmp_path, caplog):
    """FY-BAK-019 (#590): a trained adapter whose weights are gone from disk when the backup runs: the archive still
    holds its config, the manifest's `missing_adapter_files` names the weights, the run counts 1 and `forgeyard
    backup` logs it; `restore --check` exits 1 with a warning naming one adapter file."""
    from forgeyard.training import adapters

    c, _ = server_with_trained_adapter(42)
    try:
        (adapters.folder(42) / "adapter_model.safetensors").unlink()
        r = run_now(c)
        assert r["ok"] and r["detail"]["missing_adapter_files"] == 1, r
        path = get_settings().backup_path / r["file"]
    finally:
        c.__exit__(None, None, None)
    m = restore.open_file(path, passphrase=PASS, dest=tmp_path / "m").manifest
    assert m["missing_adapter_files"] == ["adapters/42/adapter_model.safetensors"]
    assert "files/adapters/42/adapter_config.json" in {f["member"] for f in m["files"]}
    report = restore.rehearse(path, passphrase=PASS)
    assert report.code == 1 and any("1 trained adapter file" in w for w in report.warnings), report
    reset_engine()
    caplog.clear()
    assert cli.main(["backup", "--passphrase-file", str(_pass_file(tmp_path))]) == 0
    assert "1 trained adapter file(s) the catalog names were not on disk" in caplog.text
