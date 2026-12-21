"""The interop harness's cleanup may run against the deployed database: it must delete only this run's eval
users, all or nothing."""

import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.core.config import Settings
from scripts.interop import cleanup
from tests.conftest import auth, eval_token, signup


def _user_id(client: TestClient, token: str) -> str:
    return client.get("/api/me", headers=auth(token)).json()["id"]


def _count(engine: Engine, ids: list[str]) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM users WHERE id = ANY(CAST(:ids AS uuid[]))"), {"ids": ids}
        ).scalar()


def test_deletes_only_this_runs_eval_users_and_their_data(
    client: TestClient, engine: Engine, settings: Settings
):
    started = time.time()
    token = eval_token(client)
    assert client.post("/api/cart/items", headers=auth(token), json={"dish_id": "D0001"}).status_code == 200
    bystander = _user_id(client, eval_token(client))
    ids = [_user_id(client, token)]

    assert cleanup(settings.sqlalchemy_url, ids, started, allow_remote=False) == []
    assert _count(engine, ids) == 0
    assert _count(engine, [bystander]) == 1


def test_refuses_everything_if_any_id_is_not_an_eval_user(
    client: TestClient, engine: Engine, settings: Settings
):
    started = time.time()
    real = _user_id(client, signup(client)["token"])
    ids = [_user_id(client, eval_token(client)), real]

    assert cleanup(settings.sqlalchemy_url, ids, started, allow_remote=False) == [
        "users: 2 (cleanup refused)"
    ]
    assert _count(engine, ids) == 2


def test_refuses_eval_users_created_before_the_run(client: TestClient, engine: Engine, settings: Settings):
    ids = [_user_id(client, eval_token(client))]

    assert cleanup(settings.sqlalchemy_url, ids, time.time() + 3600, allow_remote=False) != []
    assert _count(engine, ids) == 1


def test_remote_database_needs_explicit_permission():
    remote = "postgresql://owner@ep-example.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
    with pytest.raises(SystemExit, match="allow-remote-cleanup"):
        cleanup(remote, [str(uuid.uuid4())], time.time(), allow_remote=False)
