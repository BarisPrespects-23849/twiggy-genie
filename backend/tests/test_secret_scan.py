"""scripts/secret_scan.sh and scripts/commit.sh fail closed on gitleaks' real exit status.

Each test builds a throwaway git repository under tmp_path, with global and system git config switched
off for the child processes only (GIT_CONFIG_GLOBAL, GIT_CONFIG_NOSYSTEM): the user's git configuration
is never read or changed. Synthetic secrets are assembled at run time, so this file contains none.
"""

import os
import secrets
import shutil
import stat
import string
import subprocess
from pathlib import Path

import pytest

from app.core.config import BACKEND_DIR

REPO = BACKEND_DIR.parent
SCAN = REPO / "scripts" / "secret_scan.sh"
COMMIT = REPO / "scripts" / "commit.sh"
CONFIG = REPO / ".gitleaks.toml"
GITLEAKS = shutil.which("gitleaks")
needs_gitleaks = pytest.mark.skipif(GITLEAKS is None, reason="gitleaks is not installed")


def _random(n: int) -> str:
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(n))


def github_token() -> str:
    return "gh" + "p_" + _random(36)  # split so no scanner sees a token in this file


def postgres_url() -> str:
    return "postgresql" + "://app:" + _random(20) + "@db.example.net/neondb"  # the repo's own rule


def groq_key() -> str:
    return "seen: gs" + "k_" + _random(52)  # no KEY= beside it: only the repo's own rule finds it


def _env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITLEAKS_"))}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.invalid",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.invalid",
        GITLEAKS_CONFIG=str(CONFIG),
    )
    env.update(extra)  # a test's overrides win
    return env


def _run(args: list[str], cwd: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed script paths, in a temporary repository
        args, cwd=cwd, env=_env(**extra), capture_output=True, text=True, timeout=60
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    assert _run(["git", "init", "-q", "-b", "main"], tmp_path).returncode == 0
    (tmp_path / "README.md").write_text("hello\n")
    assert _run(["git", "add", "README.md"], tmp_path).returncode == 0
    assert _run(["git", "commit", "-q", "-m", "init"], tmp_path).returncode == 0
    return tmp_path


def _stage(repo: Path, name: str, content: str) -> None:
    (repo / name).write_text(content)
    assert _run(["git", "add", name], repo).returncode == 0


def _head(repo: Path) -> str:
    return _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()


@needs_gitleaks
def test_clean_staged_changes_pass(repo: Path) -> None:
    _stage(repo, "notes.txt", "nothing secret here\n")
    r = _run([str(SCAN)], repo)
    assert r.returncode == 0 and "clean" in r.stdout


@needs_gitleaks
@pytest.mark.parametrize("make", [github_token, postgres_url, groq_key])
def test_a_synthetic_secret_fails_the_scan_and_blocks_the_commit(repo: Path, make) -> None:  # type: ignore[no-untyped-def]
    _stage(repo, "config.py", f"TOKEN = '{make()}'\n")
    scan = _run([str(SCAN)], repo)
    assert scan.returncode == 1 and "FAILED" in scan.stderr

    before = _head(repo)
    commit = _run([str(COMMIT), "-q", "-m", "should not happen"], repo)
    assert commit.returncode == 1 and "not committed" in commit.stderr
    assert _head(repo) == before  # the commit did not happen


@needs_gitleaks
def test_the_commit_wrapper_commits_when_clean(repo: Path) -> None:
    _stage(repo, "notes.txt", "fine\n")
    before = _head(repo)
    r = _run([str(COMMIT), "-q", "-m", "clean change"], repo)
    assert r.returncode == 0 and _head(repo) != before


@needs_gitleaks
def test_history_mode_finds_a_committed_secret(repo: Path) -> None:
    _stage(repo, "old.py", f"KEY = '{github_token()}'\n")
    assert _run(["git", "commit", "-q", "-m", "oops"], repo).returncode == 0  # bypassing the wrapper
    assert _run([str(SCAN), "--history"], repo).returncode == 1


def test_a_missing_scanner_fails_closed(repo: Path) -> None:
    _stage(repo, "notes.txt", "fine\n")
    r = _run([str(SCAN)], repo, GITLEAKS_BIN=str(repo / "no-such-gitleaks"))
    assert r.returncode == 1 and "gitleaks not found" in r.stderr
    before = _head(repo)
    assert _run([str(COMMIT), "-m", "x"], repo, GITLEAKS_BIN="/nonexistent/gitleaks").returncode == 1
    assert _head(repo) == before


def test_a_missing_config_fails_closed(repo: Path) -> None:
    r = _run(
        [str(SCAN)], repo, GITLEAKS_CONFIG=str(repo / "missing.toml"), GITLEAKS_BIN=GITLEAKS or "/bin/sh"
    )
    assert r.returncode == 1 and "config not found" in r.stderr


@pytest.mark.parametrize(
    ("body", "label"),
    [
        ("exit 2", "an error status"),
        ("kill -SEGV $$", "a crash"),
        ("exit 126", "not executable"),
    ],
)
def test_a_scanner_that_errors_or_crashes_fails_closed(repo: Path, body: str, label: str) -> None:
    fake = repo / "fake-gitleaks"
    fake.write_text(f"#!/bin/sh\n{body}\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    _stage(repo, "notes.txt", "fine\n")
    before = _head(repo)
    r = _run([str(COMMIT), "-m", "x"], repo, GITLEAKS_BIN=str(fake))
    assert r.returncode == 1, label
    assert "status" in r.stderr and _head(repo) == before


def test_an_unknown_option_fails(repo: Path) -> None:
    r = _run([str(SCAN), "--everything"], repo, GITLEAKS_BIN=GITLEAKS or "/bin/sh")
    assert r.returncode == 1 and "unknown option" in r.stderr
