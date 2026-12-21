"""Settings must never expose database credentials through repr/str/dumps (they end up in logs)."""

import pytest

from app.core.config import Settings, to_sqlalchemy_url

SECRET = "npg_s3cr3tValue"
URL = f"postgresql://owner:{SECRET}@ep-x-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require"


def test_database_urls_are_masked_everywhere() -> None:
    s = Settings(_env_file=None, database_url=URL, database_url_direct=URL.replace("-pooler", ""))
    for rendered in (repr(s), str(s), str(s.model_dump()), s.model_dump_json()):
        assert SECRET not in rendered
    # ...while the engine still receives the real value, with the psycopg driver selected.
    assert s.sqlalchemy_url.startswith("postgresql+psycopg://") and SECRET in s.sqlalchemy_url
    assert "-pooler" not in s.migration_url


def test_validation_errors_do_not_echo_credentials() -> None:
    with pytest.raises(ValueError) as exc:
        Settings(_env_file=None, database_url=URL, app_env="production", password_hash_profile="fast")
    assert SECRET not in str(exc.value)


def test_migration_url_falls_back_to_pooled() -> None:
    s = Settings(_env_file=None, database_url=URL)
    assert s.migration_url == to_sqlalchemy_url(URL)
