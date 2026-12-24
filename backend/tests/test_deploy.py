"""Deployment readiness: production configuration checks, readiness, proxy-aware rate limiting, the MCP
Host allowlist on a public domain, the least-privilege grants and the container recipe.

Fake URLs only for the configuration checks; nothing here connects to a remote database.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.routes import meta
from app.core.config import BACKEND_DIR, Settings
from app.core.deploy import ConfigurationError, check_production, production_problems
from app.main import create_app
from app.models import Base

SECRET = "pr0d-s3cret-value"
PROD_DB = f"postgresql://app:{SECRET}@ep-prod-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"


def prod(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "database_url": PROD_DB,
        "app_env": "production",
        "railway_public_domain": "twiggy.up.railway.app",
        "cors_origins": "https://genie.example.com",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


# ------------------------------------------------------------------ production configuration


def test_a_complete_production_configuration_passes() -> None:
    assert production_problems(prod()) == []
    check_production(prod())
    assert create_app(prod()) is not None  # no connection is made at creation


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"database_url": "postgresql://localhost/twiggy"}, "DATABASE_URL points at a local database"),
        ({"database_url": PROD_DB.replace("?sslmode=require", "")}, "DATABASE_URL must set sslmode"),
        ({"database_url": PROD_DB.replace("require", "disable")}, "DATABASE_URL must set sslmode"),
        ({"database_url_direct": PROD_DB.replace("?sslmode=require", "")}, "DATABASE_URL_DIRECT must set"),
        ({"railway_public_domain": None}, "No public host is allowed for /mcp"),
        ({"cors_origins": "*"}, "CORS_ORIGINS must list origins explicitly"),
        ({"allow_remote_database": True}, "ALLOW_REMOTE_DATABASE is a development override"),
    ],
)
def test_production_misconfigurations_are_refused_without_echoing_values(
    overrides: dict[str, Any], expected: str
) -> None:
    settings = prod(**overrides)
    problems = production_problems(settings)
    assert any(expected in p for p in problems), problems
    with pytest.raises(ConfigurationError) as exc:
        create_app(settings)
    message = str(exc.value)
    assert SECRET not in message and "neon.tech" not in message and "app:" not in message


def test_an_explicit_public_host_also_satisfies_the_mcp_check() -> None:
    settings = prod(railway_public_domain=None, mcp_allowed_hosts="api.twiggy.example,api.twiggy.example:*")
    assert production_problems(settings) == []
    local_only = prod(railway_public_domain=None, mcp_allowed_hosts="localhost:*,127.0.0.1:*,[::1]:*")
    assert production_problems(local_only)


def test_development_is_not_subject_to_production_checks() -> None:
    assert production_problems(Settings(_env_file=None, database_url="postgresql://localhost/x")) == []


def test_railway_domain_joins_the_mcp_host_allowlist() -> None:
    hosts = prod(mcp_allowed_hosts="api.twiggy.example").mcp_allowed_host_list
    assert hosts == ["api.twiggy.example", "twiggy.up.railway.app", "twiggy.up.railway.app:*"]


def test_client_ip_header_defaults_to_x_real_ip_only_on_railway() -> None:
    assert prod().effective_client_ip_header == "X-Real-IP"
    assert prod(client_ip_header="CF-Connecting-IP").effective_client_ip_header == "CF-Connecting-IP"
    assert (
        Settings(_env_file=None, database_url="postgresql://localhost/x").effective_client_ip_header is None
    )


# ------------------------------------------------------------------ against the local test database


@pytest.fixture
def railway_client(settings: Settings, engine: Any) -> Any:
    app = create_app(
        settings.model_copy(
            update={"railway_public_domain": "twiggy.up.railway.app", "eval_token_rate_limit_per_minute": 2}
        )
    )
    with TestClient(app, base_url="https://twiggy.up.railway.app") as c:
        yield c
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))


def test_rate_limits_key_on_the_proxy_client_ip_header(railway_client: TestClient) -> None:
    def mint(ip: str) -> int:
        return railway_client.post(
            "/api/eval/token", json={"city": "Pune"}, headers={"X-Real-IP": ip}
        ).status_code

    assert [mint("203.0.113.1") for _ in range(3)] == [200, 200, 429]
    assert mint("203.0.113.2") == 200  # another client is not throttled by the first one
    # X-Forwarded-For is not trusted for this: prepending a value does not create a new bucket.
    r = railway_client.post(
        "/api/eval/token",
        json={"city": "Pune"},
        headers={"X-Real-IP": "203.0.113.1", "X-Forwarded-For": "198.51.100.9"},
    )
    assert r.status_code == 429


def test_mcp_accepts_the_railway_host_and_refuses_others(railway_client: TestClient) -> None:
    token = railway_client.post(
        "/api/eval/token", json={"city": "Pune"}, headers={"X-Real-IP": "203.0.113.50"}
    ).json()["token"]
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-11-25",
    }
    ok = railway_client.post("/mcp", json=body, headers=headers)
    assert ok.status_code == 200, ok.text
    assert len(ok.json()["result"]["tools"]) == 13
    bad = railway_client.post("/mcp", json=body, headers={**headers, "Host": "evil.example.com"})
    assert bad.status_code == 421


def test_ready_reports_named_checks(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    r = client.get("/ready")
    assert r.status_code == 200
    checks = {"database": "ok", "schema": "ok", "access": "ok", "catalogue": "ok"}
    assert r.json() == {"status": "ok", "checks": checks}
    monkeypatch.setattr(meta, "EXPECTED_REVISION", "not_the_head")
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"]["schema"] == "migration_pending"


def test_ready_refuses_a_migration_without_its_grants(client: TestClient, engine: Engine) -> None:
    """The order of the two manual steps on Neon matters: every search and cart reads chat_restrictions."""
    role = "twiggy_ready_probe"

    def answer() -> tuple[int, dict[str, str]]:
        with engine.connect() as conn:
            conn.execute(text(f'SET ROLE "{role}"'))
            conn.commit()
            try:
                with Session(bind=conn) as db:
                    r = meta.ready(db)
            finally:  # the connection goes back to the pool: never as this role
                conn.rollback()
                conn.execute(text("RESET ROLE"))
                conn.commit()
        return r.status_code, json.loads(bytes(r.body))["checks"]

    def run(*statements: str) -> None:
        with engine.begin() as conn:
            for s in statements:
                conn.execute(text(s))

    run(
        f'DROP ROLE IF EXISTS "{role}"',
        f'CREATE ROLE "{role}" NOLOGIN',
        f'GRANT USAGE ON SCHEMA public TO "{role}"',
        f'GRANT SELECT ON ALL TABLES IN SCHEMA public TO "{role}"',
        f'REVOKE SELECT ON chat_restrictions FROM "{role}"',  # noqa: S608 - a fixed name
    )
    try:
        fine = {"database": "ok", "schema": "ok", "access": "ok", "catalogue": "ok"}
        assert answer() == (503, {**fine, "access": "grants_missing"})
        run(f'GRANT SELECT ON chat_restrictions TO "{role}"')
        assert answer() == (200, fine)
    finally:
        run(f'DROP OWNED BY "{role}"', f'DROP ROLE "{role}"')


# ------------------------------------------------------------------ least privilege and the image


def _granted_tables(sql: str) -> set[str]:
    tables: set[str] = set()
    for m in re.finditer(r"^GRANT [A-Z, ]+ ON ([a-z_, ]+) TO", sql, flags=re.M):
        tables |= {t.strip() for t in m.group(1).split(",")}
    return tables


def test_grants_cover_exactly_the_schema() -> None:
    sql = (BACKEND_DIR / "deploy/app_role_grants.sql").read_text()
    granted = _granted_tables(sql)
    assert granted == set(Base.metadata.tables) | {"alembic_version"}
    catalogue = re.search(r"^GRANT SELECT ON ([a-z_, ]+) TO", sql, flags=re.M)
    assert catalogue and {"restaurants", "dishes"} <= {t.strip() for t in catalogue.group(1).split(",")}
    assert "TRUNCATE" not in sql.replace("no TRUNCATE", "") and "ALL PRIVILEGES" not in sql
    assert not re.search(r"DELETE ON [a-z_, ]*\b(users|orders|order_items|order_events|dishes)\b", sql)


def test_container_recipe() -> None:
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text()
    froms = re.findall(r"^FROM (\S+)", dockerfile, flags=re.M)
    assert froms and all("@sha256:" in f for f in froms)  # base images pinned by digest
    assert "uv sync --frozen --no-dev" in dockerfile
    assert re.search(r"^USER 10001$", dockerfile, flags=re.M)  # not root
    assert "APP_ENV=production" in dockerfile
    cmd = re.search(r"^CMD (.+)$", dockerfile, flags=re.M)
    assert cmd and '"sh", "-c"' in cmd.group(1) and "${PORT:-8000}" in cmd.group(1)
    assert "--proxy-headers" in cmd.group(1) and "--host 0.0.0.0" in cmd.group(1)
    copied = re.findall(r"^COPY (?!--from)(.+) \S+$", dockerfile, flags=re.M)
    assert not any(x in " ".join(copied) for x in ("tests", "scripts", ".env", "twiggy_genie_v1"))
    ignored = (BACKEND_DIR / ".dockerignore").read_text().split()
    assert {".env", ".venv", "tests"} <= set(ignored)


def test_runtime_does_not_need_the_dataset(tmp_path: Path) -> None:
    settings = prod(dataset_dir=tmp_path / "absent")
    assert create_app(settings) is not None
