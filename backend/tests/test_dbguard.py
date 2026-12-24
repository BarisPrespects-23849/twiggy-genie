"""The development guard: a local app never talks to a remote database unless a run explicitly allows it.

Fake URLs only: nothing here opens a connection (create_app creates its engine lazily).
"""

import pytest

from app.core.config import Settings
from app.core.dbguard import RemoteDatabaseRefused, check_database_target, database_host, is_local_database
from app.main import create_app

NEON_LIKE = (
    "postgresql://owner:s3cret-pw@ep-example-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"
)


def settings(url: str, **kw: object) -> Settings:
    return Settings(_env_file=None, database_url=url, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://localhost/twiggy_dev",
        "postgresql://127.0.0.1:5432/twiggy_dev",
        "postgresql://[::1]/twiggy_dev",
        "postgresql:///twiggy_dev",  # Unix socket
        "postgresql:///twiggy_dev?host=/tmp",
        "postgresql+psycopg://user:pw@LOCALHOST/twiggy_dev",
    ],
)
def test_local_targets_are_allowed(url: str) -> None:
    assert is_local_database(url)
    check_database_target(settings(url))


@pytest.mark.parametrize(
    "url",
    [
        NEON_LIKE,
        "postgres://u:p@db.example.com/app",
        "postgresql://u:p@10.0.0.5/app",
        "postgresql://u:p@localhost.evil.com/app",
        "postgresql://localhost/app?host=db.example.com",  # libpq's host parameter wins
        "postgresql://localhost/app?hostaddr=203.0.113.9",  # and hostaddr is where it really connects
        "postgresql:///app?host=localhost&host=db.example.com",  # it tries every host in turn
        "postgresql://localhost,db.example.com/app",
        "postgresql:///app?service=somewhere",
    ],
)
def test_remote_targets_are_refused_in_development_and_test(url: str) -> None:
    assert not is_local_database(url)
    for env in ("development", "test"):
        with pytest.raises(RemoteDatabaseRefused) as exc:
            check_database_target(settings(url, app_env=env))
        message = str(exc.value)
        assert database_host(url) in message
        assert "s3cret" not in message and "owner" not in message  # the host only, never credentials


@pytest.mark.parametrize(
    ("variable", "url"),
    [
        ("PGHOST", "postgresql:///twiggy_dev"),
        ("PGSERVICE", "postgresql:///twiggy_dev"),
        ("PGHOSTADDR", "postgresql://localhost/twiggy_dev"),
    ],
)
def test_libpqs_own_variables_count(monkeypatch: pytest.MonkeyPatch, variable: str, url: str) -> None:
    assert is_local_database(url)
    monkeypatch.setenv(variable, "203.0.113.9")
    with pytest.raises(RemoteDatabaseRefused, match=r"203\.0\.113\.9"):
        check_database_target(settings(url))
    monkeypatch.setenv(variable, "127.0.0.1")
    assert is_local_database(url) == (variable != "PGSERVICE")


def test_create_app_fails_closed_before_connecting() -> None:
    with pytest.raises(RemoteDatabaseRefused, match="ALLOW_REMOTE_DATABASE"):
        create_app(settings(NEON_LIKE))


def test_an_explicit_override_or_production_allows_a_remote_database() -> None:
    check_database_target(settings(NEON_LIKE, allow_remote_database=True))
    check_database_target(settings(NEON_LIKE, app_env="production"))
    assert create_app(settings(NEON_LIKE, allow_remote_database=True)) is not None


def test_the_override_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOW_REMOTE_DATABASE", "true")
    check_database_target(settings(NEON_LIKE))
    monkeypatch.setenv("ALLOW_REMOTE_DATABASE", "false")
    with pytest.raises(RemoteDatabaseRefused):
        check_database_target(settings(NEON_LIKE))
