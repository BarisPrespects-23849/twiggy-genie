"""scripts/smoke_http.py never reaches a remote database by accident.

It once did: `--help` was no option, so the script started and connected with the address in backend/.env
before anything had checked it. Nothing here can repeat that. No test reads backend/.env, and the "remote"
server is a listener on this machine: its address names a remote host, and `hostaddr` leads back here.
"""

import socket
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.dbguard import RemoteDatabaseRefused
from scripts import smoke_http

VARIABLES = ("DATABASE_URL", "DATABASE_URL_DIRECT", "ALLOW_REMOTE_DATABASE", "APP_ENV", "WEB_PROXY_SECRET",
             "SMOKE_CLEANUP_DATABASE_URL", "PGHOST", "PGHOSTADDR", "PGSERVICE")  # fmt: skip


class StandIn:
    """Counts connections and hangs up on them."""

    def __init__(self) -> None:
        self.connections = 0
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        self.remote = f"postgresql://owner:s3cret-pw@db.example.com:{self.port}/neondb?hostaddr=127.0.0.1&connect_timeout=3"
        self.local = f"postgresql://owner:s3cret-pw@127.0.0.1:{self.port}/twiggy_dev?connect_timeout=3"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.socket.accept()
            except OSError:
                return
            self.connections += 1
            conn.close()


@pytest.fixture
def server() -> Iterator[StandIn]:
    s = StandIn()
    yield s
    s.socket.close()


@pytest.fixture
def env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stands for backend/.env, which these tests never open."""
    path = tmp_path / ".env"
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(smoke_http, "get_settings", lambda: Settings(_env_file=path))  # type: ignore[call-arg]
    monkeypatch.setattr(sys, "argv", ["smoke_http"])
    return path


def test_help_only_helps(
    server: StandIn, env_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file.write_text(f"DATABASE_URL={server.remote}\nALLOW_REMOTE_DATABASE=true\n")
    for option, status in (("--help", 0), ("--no-such-option", 2)):
        monkeypatch.setattr(sys, "argv", ["smoke_http", option])
        with pytest.raises(SystemExit) as stop:
            smoke_http.main()
        assert stop.value.code == status
    assert "usage" in capsys.readouterr().out
    assert server.connections == 0


def test_without_a_local_address_the_one_in_the_env_file_is_refused(server: StandIn, env_file: Path) -> None:
    env_file.write_text(f"DATABASE_URL={server.remote}\n")  # what happened: nothing was set for the run
    with pytest.raises(RemoteDatabaseRefused) as refused:
        smoke_http.main()
    assert "db.example.com" in str(refused.value) and "s3cret" not in str(refused.value)
    assert server.connections == 0


def test_a_remote_address_in_the_environment_is_refused(
    server: StandIn, env_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file.write_text(f"DATABASE_URL={server.local}\n")
    monkeypatch.setenv("DATABASE_URL", server.remote)
    with pytest.raises(RemoteDatabaseRefused):
        smoke_http.main()
    assert server.connections == 0


def test_a_remote_address_for_the_cleanup_is_refused_too(
    server: StandIn, env_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file.write_text(f"DATABASE_URL={server.local}\n")
    monkeypatch.setenv("SMOKE_CLEANUP_DATABASE_URL", server.remote)
    with pytest.raises(RemoteDatabaseRefused):
        smoke_http.main()
    assert server.connections == 0  # not even the local one was asked


def test_no_address_at_all_stops_without_printing_other_settings(server: StandIn, env_file: Path) -> None:
    env_file.write_text(f"DATABASE_URL_DIRECT={server.remote}\nWEB_PROXY_SECRET=s3cret-{'x' * 40}\n")
    with pytest.raises(ValidationError) as stop:
        smoke_http.main()
    assert "database_url" in str(stop.value) and "s3cret" not in str(stop.value)
    assert server.connections == 0


def test_the_stand_in_would_have_noticed(server: StandIn, env_file: Path) -> None:
    """The deliberate choice still works, and proves that a connection would be counted above."""
    env_file.write_text(f"DATABASE_URL={server.remote}\nALLOW_REMOTE_DATABASE=true\n")
    with pytest.raises(Exception, match="connection"):
        smoke_http.main()
    assert server.connections > 0
