"""The platform's healthcheck path, `/startup`: closed until this process has seen a complete readiness check,
then answered without the database. `/ready` stays the truth about the database at every call.

Railway keeps calling the path after a deployment is live. Asking the database each time would keep Neon awake
round the clock (and use up its free hours), and a passing trouble there would restart a healthy server.
"""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, table

from app.api.routes import meta
from app.core.config import Settings
from app.core.db import create_db_engine, create_session_factory
from app.main import create_app

ALL_OK = {"database": "ok", "schema": "ok", "access": "ok", "catalogue": "ok"}
NOBODY_LISTENS = "postgresql+psycopg://nobody@127.0.0.1:1/none?connect_timeout=2"


@pytest.fixture
def fresh(settings: Settings, engine: Engine) -> Iterator[SimpleNamespace]:
    """A server that has just started, with every use of its database counted: connections taken from the pool
    and statements (the pool's own check of a connection included)."""
    app = create_app(settings)
    used: list[str] = []
    event.listen(app.state.engine, "checkout", lambda *_: used.append("connection"))
    event.listen(app.state.engine, "before_cursor_execute", lambda *a: used.append(a[2]))
    with TestClient(app) as client:
        yield SimpleNamespace(app=app, client=client, used=used)


def unplug(app: Any) -> Any:
    """The database is gone. Returns what puts it back."""
    working = app.state.session_factory
    app.state.session_factory = create_session_factory(create_db_engine(NOBODY_LISTENS))
    return lambda: setattr(app.state, "session_factory", working)


def test_it_opens_only_after_a_complete_check(
    fresh: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = meta.EXPECTED_REVISION
    monkeypatch.setattr(meta, "EXPECTED_REVISION", "a_newer_migration")
    for _ in range(3):  # every probe looks again; none of them is let through by the one before
        fresh.used.clear()
        r = fresh.client.get("/startup")
        assert r.status_code == 503
        assert r.json() == {"status": "unavailable", "checks": {**ALL_OK, "schema": "migration_pending"}}
        assert fresh.used
    monkeypatch.setattr(meta, "EXPECTED_REVISION", head)  # the migration was applied
    r = fresh.client.get("/startup")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_the_log_says_what_holds_a_deployment_back(
    fresh: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    unplug(fresh.app)
    fresh.client.get("/startup")
    assert "not started up yet: {'database': 'unreachable'}" in caplog.text
    assert "nobody" not in caplog.text and "127.0.0.1" not in caplog.text  # never the address or the role


def test_other_endpoints_do_not_open_it(fresh: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    assert fresh.client.get("/ready").status_code == 200
    assert fresh.client.get("/health").status_code == 200
    monkeypatch.setattr(meta, "EXPECTED_REVISION", "a_newer_migration")
    assert fresh.client.get("/startup").status_code == 503


def test_an_idle_server_leaves_the_database_alone(fresh: SimpleNamespace) -> None:
    first = fresh.client.get("/startup")
    assert first.status_code == 200 and "connection" in fresh.used
    fresh.used.clear()
    answers = [fresh.client.get("/startup") for _ in range(200)]
    assert {r.status_code for r in answers} == {200}
    assert fresh.used == []
    # It says since when, so nobody takes it for a check made just now.
    assert {r.text for r in answers} == {first.text} and first.json()["checked_at"]


def test_ready_still_sees_what_breaks_later(fresh: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    assert fresh.client.get("/startup").status_code == 200
    assert fresh.client.get("/ready").json() == {"status": "ok", "checks": ALL_OK}

    plug_in = unplug(fresh.app)
    assert fresh.client.get("/startup").status_code == 200  # a restart would not bring the database back
    r = fresh.client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"] == {"database": "unreachable"}
    assert fresh.client.get("/health").status_code == 503

    plug_in()  # nobody restarted anything
    assert fresh.client.get("/ready").status_code == 200

    monkeypatch.setattr(meta, "EXPECTED_REVISION", "a_newer_migration")
    r = fresh.client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"]["schema"] == "migration_pending"


def test_a_new_process_starts_closed(fresh: SimpleNamespace, settings: Settings) -> None:
    assert fresh.client.get("/startup").status_code == 200
    app = create_app(settings)
    plug_in = unplug(app)
    with TestClient(app) as client:
        r = client.get("/startup")
        assert r.status_code == 503 and r.json()["checks"] == {"database": "unreachable"}
        plug_in()
        assert client.get("/startup").status_code == 200


def test_an_unreadable_catalogue_is_reported_not_raised(
    fresh: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(meta, "Dish", table("no_such_table"))
    for path in ("/startup", "/ready"):
        r = fresh.client.get(path)
        assert r.status_code == 503 and r.json()["checks"] == {**ALL_OK, "catalogue": "unreadable"}
