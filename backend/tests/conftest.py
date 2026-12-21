"""Test fixtures.

Tests run against a real Postgres (TEST_DATABASE_URL, default postgresql://localhost/twiggy_test).
The schema is rebuilt from the Alembic migrations (upgrade, downgrade, upgrade) and seeded from the
real dataset once per session. User tables are truncated after every test.

Safety: the run is refused unless the database name contains "test" and the host is local, so
the suite can never wipe Neon. Set ALLOW_REMOTE_TEST_DB=1 to target e.g. a Neon test branch.
"""

import os
from collections.abc import Iterator
from typing import Any

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from alembic import command
from app.core.config import BACKEND_DIR, Settings, to_sqlalchemy_url
from app.main import create_app
from app.seed.catalogue import seed_catalogue

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost/twiggy_test")


def _assert_safe_target(url: str) -> None:
    parsed = make_url(to_sqlalchemy_url(url))
    local = parsed.host in (None, "", "localhost", "127.0.0.1")
    if "test" not in (parsed.database or "") or not (local or os.environ.get("ALLOW_REMOTE_TEST_DB") == "1"):
        pytest.exit(
            f"Refusing to run tests against {parsed.render_as_string(hide_password=True)}: "
            "the database name must contain 'test' and the host must be local.",
            returncode=2,
        )


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark every test that needs the database (and therefore the dataset) as `db`, so CI without the
    dataset can still run the rest with `-m "not db"`."""
    for item in items:
        if "engine" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def settings() -> Settings:
    _assert_safe_target(TEST_DATABASE_URL)
    return Settings(
        _env_file=None,
        database_url=TEST_DATABASE_URL,
        app_env="test",
        password_hash_profile="fast",
        auth_rate_limit_per_minute=1000,
        eval_token_rate_limit_per_minute=1000,
    )


@pytest.fixture(scope="session")
def engine(settings: Settings) -> Iterator[Engine]:
    if not (settings.dataset_dir / "dishes.json").is_file():
        pytest.exit(
            f"Dataset not found at {settings.dataset_dir}. It is not committed to the repo; "
            "install it with scripts/fetch_dataset.sh <URL from the competition brief>.",
            returncode=2,
        )
    eng = create_engine(settings.sqlalchemy_url)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cfg = alembic_config(settings.sqlalchemy_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")  # every migration must be reversible
    command.upgrade(cfg, "head")
    seed_catalogue(eng, settings.dataset_dir)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def app(settings: Settings, engine: Engine) -> Any:
    return create_app(settings)


@pytest.fixture
def client(app: Any, engine: Engine) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE users CASCADE"))
    app.state.rate_limiter.reset()


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


# ---------- helpers ----------

DEFAULT_PASSWORD = "correct-horse-battery"


def signup(client: TestClient, email: str = "asha@example.com", **overrides: Any) -> dict[str, Any]:
    body = {
        "email": email,
        "password": DEFAULT_PASSWORD,
        "display_name": "Asha",
        "diet": "veg",
        "allergens": ["peanut"],
        "default_budget": 500,
        "address": {"label": "Home", "line1": "12 MG Road", "city": "Bengaluru"},
    }
    body.update(overrides)
    resp = client.post("/api/auth/signup", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def eval_token(client: TestClient, **profile: Any) -> str:
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
    resp = client.post("/api/eval/token", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]
