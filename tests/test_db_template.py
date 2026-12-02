"""The tests' migrated database template (tests/dbtemplate.py): an app started on an empty database by a test gets
what the migrations would have made, with its own secret key, and the real migrations still run wherever a test
prepared a database itself."""
import base64
import secrets
import stat

from alembic import command
from sqlalchemy import inspect, select

from forgeyard.config import get_settings
from forgeyard.db import ServerSetting, get_engine, new_session, reset_engine
from forgeyard.migrate import alembic_config, upgrade
from forgeyard.security import crypto
from tests import dbtemplate
from tests.conftest import PG_URL, _wipe, make_client


def _schema() -> dict:
    """Tables with their columns, indexes, foreign keys and unique constraints, plus the alembic revision."""
    with get_engine().connect() as conn:
        insp = inspect(conn)
        out = {}
        for t in insp.get_table_names():
            out[t] = (sorted((c["name"], str(c["type"]), c["nullable"]) for c in insp.get_columns(t)),
                      sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in insp.get_indexes(t)),
                      sorted((tuple(f["constrained_columns"]), f["referred_table"]) for f in insp.get_foreign_keys(t)),
                      sorted(tuple(u["column_names"]) for u in insp.get_unique_constraints(t)))
        out["@revision"] = sorted(r[0] for r in conn.exec_driver_sql("SELECT version_num FROM alembic_version"))
    return out


def _recorded_kid() -> str:
    db = new_session()
    try:
        return db.scalar(select(ServerSetting).where(ServerSetting.key == crypto.SETTING_KEY)).value["kid"]
    finally:
        db.close()


def _new_data_dir(monkeypatch, path):
    monkeypatch.setenv("DATA_DIR", str(path))
    get_settings.cache_clear()
    reset_engine()
    crypto.reset()
    if PG_URL:
        _wipe(PG_URL)


def test_fy_dbt_001_an_app_start_on_an_empty_database_gets_the_migrated_schema(tmp_path, monkeypatch):
    """FY-DBT-001: a start on an empty database copies the template, and the result is the schema (tables,
    columns, indexes, keys, revision) a real run of every migration makes."""
    before = dict(dbtemplate.stats)
    with make_client() as c:
        assert c.get("/api/health").status_code == 200
    assert dbtemplate.stats["template"] == before["template"] + 1
    copied = _schema()
    _new_data_dir(monkeypatch, tmp_path / "real")
    upgrade()
    assert _schema() == copied


def test_fy_dbt_002_every_copy_gets_its_own_secret_key(tmp_path, monkeypatch):
    """FY-DBT-002: as migration 0008 on a new server: a new key file (mode 0600) in the data directory, and its id
    recorded in the database; a second server in the same test gets another key."""
    kids = []
    for name in ("one", "two"):
        _new_data_dir(monkeypatch, tmp_path / name)
        with make_client():
            pass
        path = get_settings().secret_key_path
        assert path.parent == tmp_path / name and stat.S_IMODE(path.stat().st_mode) == 0o600
        key = crypto.load_key(create=False)
        assert _recorded_kid() == crypto.key_id(key)
        kids.append(_recorded_kid())
    assert kids[0] != kids[1]


def test_fy_dbt_003_a_database_a_test_prepared_runs_the_real_migrations(monkeypatch):
    """FY-DBT-003: a database at an older revision (a test about a migration), a key given by FORGEYARD_SECRET_KEY
    and a key file already in place are not replaced by the template: the start runs the migrations."""
    cfg = alembic_config()
    with get_engine().begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0007")
    reset_engine()
    before = dict(dbtemplate.stats)
    with make_client():
        pass
    assert dbtemplate.stats == {"template": before["template"], "migrations": before["migrations"] + 1}
    assert _schema()["@revision"] == _head()

    _new_data_dir(monkeypatch, get_settings().data_dir.parent / "env-key")
    key = secrets.token_bytes(crypto.KEY_BYTES)
    monkeypatch.setenv(crypto.KEY_ENV, base64.urlsafe_b64encode(key).decode())
    get_settings.cache_clear()
    with make_client():
        pass
    assert dbtemplate.stats["migrations"] == before["migrations"] + 2
    assert _recorded_kid() == crypto.key_id(key) and not get_settings().secret_key_path.exists()

    monkeypatch.delenv(crypto.KEY_ENV)
    _new_data_dir(monkeypatch, get_settings().data_dir.parent / "key-file")
    path = get_settings().secret_key_path
    path.parent.mkdir(parents=True)
    path.write_text(base64.urlsafe_b64encode(key).decode() + "\n")
    path.chmod(0o600)
    with make_client():
        pass
    assert dbtemplate.stats["migrations"] == before["migrations"] + 3 and _recorded_kid() == crypto.key_id(key)


def _head() -> list[str]:
    from alembic.script import ScriptDirectory

    return sorted(ScriptDirectory.from_config(alembic_config()).get_heads())
