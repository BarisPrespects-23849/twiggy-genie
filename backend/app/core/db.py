from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def create_db_engine(url: str) -> Engine:
    return create_engine(
        url,
        # Neon scales to zero and drops idle connections: check before use, recycle often.
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=5,
        max_overflow=5,
        # Neon's pooled endpoint is PgBouncer in transaction mode; server-side prepared
        # statements can land on a different backend, so psycopg must not prepare them.
        connect_args={"prepare_threshold": None},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session
