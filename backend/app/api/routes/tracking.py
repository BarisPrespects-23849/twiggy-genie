"""GET /api/orders/events: every step of the signed-in person's orders, pushed when it happens (SSE).

    event: order.status   id: the time of that step in ms   data: {v, type, data: as GET /api/orders/{id}}
    event: stream.end     data.reason: nothing_on_the_way | time_limit | signed_out | replaced

`Last-Event-ID` brings what ended while the client was away. Reading an order by itself stays as it was, and
is what a client does when it has no stream.
"""

from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse

from app.api.deps import DB, SessionPrincipal
from app.api.routes.conversations import SSE_HEADERS, _release

router = APIRouter(tags=["checkout"])


@router.get(
    "/api/orders/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "Each step, as it happens."}},
)
async def order_events(
    principal: SessionPrincipal,
    request: Request,
    db: DB,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    await _release(db)  # the token check is done, and the stream uses its own short sessions
    given = last_event_id or ""
    last_seen = int(given) if given.isascii() and given.isdigit() and len(given) <= 15 else None
    events = request.app.state.order_feed.stream(principal, last_seen=last_seen)
    return StreamingResponse(events, media_type="text/event-stream", headers=SSE_HEADERS)
