"""What a failing statement leaves in the log: the statement, never what the person wrote."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import create_db_engine


def test_an_error_does_not_quote_the_values(engine):
    own = create_db_engine(engine.url.render_as_string(hide_password=False))
    try:
        with own.connect() as c, pytest.raises(DBAPIError) as failed:
            c.execute(text("SELECT :said FROM no_such_table"), {"said": "I am allergic to peanuts"})
        assert "no_such_table" in str(failed.value) and "peanuts" not in str(failed.value)
    finally:
        own.dispose()
