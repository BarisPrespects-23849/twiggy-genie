"""The connection pool, and who may use it when.

A request keeps its session, and with it a connection, over several steps: the token check, the work, the
check of the answer. Each step needs a worker thread, and between two steps the thread goes to somebody else.
Without a limit, enough requests in one instant (about 50) block each other: all connections belong to
requests that wait for a thread, and all threads wait for a connection. Nothing moves until the pool's
timeout. More connections, threads or time only move the number at which that happens.

So a request first takes one of `PLACES` in `WaitingLine`, on the event loop, holding neither a thread nor a
connection. Whoever has a place always gets a connection, needs only a thread to finish, and gives everything
back before the answer is sent. MCP tools, token checks at /mcp and chat turns need no place: each takes a
connection and returns it within one step, on a thread it already has. The connections beyond `PLACES` are
theirs, so they always move on too, and their threads come free for the requests that have a place.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import busy

POOL_SIZE, MAX_OVERFLOW = 5, 5
PLACES = POOL_SIZE + MAX_OVERFLOW - 2  # must stay below the number of connections, see above
MAX_WAIT_S = 10.0  # for a place, or for a connection. The web app's server gives up after 15 to 20 s.


class WaitingLine:
    """At most `places` at the same time, first come, first served. The others wait, but not for ever."""

    def __init__(self, places: int = PLACES, patience_s: float = MAX_WAIT_S) -> None:
        self.free, self.patience_s = places, patience_s
        self._places = asyncio.Semaphore(places)

    @asynccontextmanager
    async def place(self) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(self.patience_s):
                await self._places.acquire()
        except TimeoutError:
            raise busy() from None
        self.free -= 1
        try:
            yield
        finally:
            self.free += 1
            self._places.release()


def create_db_engine(url: str) -> Engine:
    return create_engine(
        url,
        # An error quotes its statement, and errors are logged. The values are messages, allergies, hashes.
        hide_parameters=True,
        # Neon scales to zero and drops idle connections: check before use, recycle often.
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=POOL_SIZE,
        max_overflow=MAX_OVERFLOW,
        pool_timeout=MAX_WAIT_S,
        # Neon's pooled endpoint is PgBouncer in transaction mode; server-side prepared
        # statements can land on a different backend, so psycopg must not prepare them.
        connect_args={"prepare_threshold": None},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


async def take_place(request: Request) -> AsyncIterator[None]:
    async with request.app.state.line.place():
        yield


# scope="function": given back when the work is done, before the answer or a stream is sent. The default would
# keep place and connection for as long as the slowest reader takes.
def get_db(
    request: Request, _place: Annotated[None, Depends(take_place, scope="function")]
) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    abandoned = False
    try:
        yield session
    except (asyncio.CancelledError, GeneratorExit):
        # Cancelled by force: a shutdown whose grace period is over. Nobody waited for the request's thread,
        # which may be in the middle of a transaction. Closing the session under it would undo the first half
        # and let it commit the second. It stays the thread's, whose own commit or rollback gives back the
        # connection. After a thread that only read, Python does so when it collects the session, or the
        # process by ending, which is what it is doing.
        abandoned = True
        raise
    finally:
        if not abandoned:
            session.close()
