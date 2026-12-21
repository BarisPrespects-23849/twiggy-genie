"""The suite drops and rebuilds the public schema, so it must refuse any non-local or non-"test" database.
Uses fake Neon-shaped URLs only; never connects anywhere."""

import pytest

from tests.conftest import _assert_safe_target

FAKE_NEON = (
    "postgresql://owner:npg_fake@ep-fake-123456-pooler.c-5.ap-southeast-1.aws.neon.tech/{db}?sslmode=require"
)


@pytest.mark.parametrize(
    "url",
    [
        FAKE_NEON.format(db="neondb"),  # production-like database
        FAKE_NEON.format(db="twiggy_test"),  # remote host even if the name says test
        FAKE_NEON.replace("-pooler", "").format(db="neondb"),  # direct endpoint
        "postgresql://localhost/twiggy_dev",  # local but not a test database
    ],
)
def test_guard_refuses_unsafe_targets(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOW_REMOTE_TEST_DB", raising=False)
    with pytest.raises(pytest.exit.Exception) as exc:
        _assert_safe_target(url)
    assert "npg_fake" not in str(exc.value)  # the refusal message must not echo the password


@pytest.mark.parametrize("url", ["postgresql://localhost/twiggy_test", "postgresql:///twiggy_test"])
def test_guard_allows_local_test_database(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOW_REMOTE_TEST_DB", raising=False)
    _assert_safe_target(url)  # does not raise
