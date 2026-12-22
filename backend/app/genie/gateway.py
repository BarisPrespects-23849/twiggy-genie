"""How Genie reaches the commerce system: the real MCP tools, through the official MCP client.

Genie never imports commerce code or touches the database (a test enforces that). Every action is a
`tools/call` to /mcp with the user's own bearer token, exactly as an external agent would make it, so
the server's rules (diet, allergens, limits, confirmation id, approval stages) apply to Genie too.

The token lives only inside the gateway: it is never put in conversation state, events or prompts.
A call that times out or loses its connection returns `uncertain=True`: its effect is unknown, and the
caller must reconcile by reading state (view_cart, track_order), never by blindly sending it again.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

import anyio
import httpx2
from mcp import Client
from mcp.client.oauth import BearerAuth
from mcp.client.streamable_http import streamable_http_client

READ_ONLY = frozenset({"search_restaurants", "get_menu", "view_cart", "track_order", "get_profile"})


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    code: str | None = None  # the error code when not ok
    uncertain: bool = False  # timeout or transport failure: the effect is unknown

    @property
    def error(self) -> dict[str, Any]:
        return self.data.get("error", {}) if not self.ok else {}


class ToolGateway(Protocol):
    async def list_tools(self) -> list[dict[str, Any]]: ...

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult: ...


def _failure(code: str, message: str, *, uncertain: bool) -> ToolResult:
    return ToolResult(False, {"error": {"code": code, "message": message}}, code, uncertain)


class McpGateway:
    """The authenticated MCP client for one user. Open it with `McpGateway.connect(url, token)`."""

    def __init__(self, client: Client, timeout_s: float):
        self._client = client
        self._timeout_s = timeout_s

    @classmethod
    @asynccontextmanager
    async def connect(
        cls, url: str, token: str, *, timeout_s: float = 15.0, allow_insecure_http: bool = False
    ) -> AsyncIterator["McpGateway"]:
        auth = BearerAuth(token, allow_insecure_http=allow_insecure_http)
        async with Client(url, auth=auth, read_timeout_seconds=timeout_s) as client:  # type: ignore[arg-type]
            yield cls(client, timeout_s)

    @classmethod
    @asynccontextmanager
    async def connect_asgi(
        cls, app: Any, token: str, *, url: str = "http://127.0.0.1/mcp", timeout_s: float = 15.0
    ) -> AsyncIterator["McpGateway"]:
        """The same MCP client, carried in-process to the app's own /mcp endpoint: every call still goes
        through the HTTP route, the Host check, bearer authentication and the tool's schema, exactly as an
        external client's would, but without a loopback socket or knowing the server's port. The token
        is held only by this client for the life of the context."""
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx2.Timeout(timeout_s),
        )
        async with (
            http,
            Client(streamable_http_client(url, http_client=http), read_timeout_seconds=timeout_s) as client,
        ):  # type: ignore[arg-type]
            yield cls(client, timeout_s)

    async def list_tools(self) -> list[dict[str, Any]]:
        listed = await self._client.list_tools()
        return [t.model_dump(by_alias=True, exclude_none=True, mode="json") for t in listed.tools]

    async def call(self, name: str, args: dict[str, Any]) -> ToolResult:
        try:
            with anyio.fail_after(self._timeout_s + 1.0):
                result = await self._client.call_tool(name, args)
        except TimeoutError:
            return _failure("TIMEOUT", f"{name} did not answer in time.", uncertain=True)
        except Exception as exc:  # noqa: BLE001 - transport and protocol failures: effect unknown
            timed_out = "timeout" in str(exc).lower() or "timed out" in str(exc).lower()
            code = "TIMEOUT" if timed_out else "TRANSPORT_ERROR"
            return _failure(code, f"{name} failed: {type(exc).__name__}", uncertain=True)
        text = result.content[0].text if result.content and hasattr(result.content[0], "text") else ""
        try:
            body = json.loads(text) if text else {}
        except json.JSONDecodeError:  # the SDK's own argument errors are plain text
            body = {"error": {"code": "INVALID_ARGUMENTS", "message": text[:300]}}
        if not isinstance(body, dict):
            return _failure("MALFORMED_RESULT", f"{name} returned an unexpected shape.", uncertain=False)
        if result.is_error:
            return ToolResult(False, body, str(body.get("error", {}).get("code") or "TOOL_ERROR"))
        return ToolResult(True, body)
