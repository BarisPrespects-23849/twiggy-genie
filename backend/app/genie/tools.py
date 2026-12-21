"""State-dependent tool declarations for the model, built from the server's own tools/list.

Only name, description and a compacted input schema are sent; output schemas never are (they are two
thirds of the 31 KB tools/list and models do not take them). The public MCP contract is untouched.

Checkout, tracking and cancellation are never offered to the model: Genie's code runs preview_order and
place_order (after an explicit yes in a later turn), and tracking/cancellation are deterministic fast
paths. A model therefore cannot place an order, whatever it reads or is told.
"""

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from app.genie.llm import ToolSpec
from app.genie.schema import compact

Phase = Literal["browse", "cart_edit"]

NEVER_FOR_MODEL = frozenset({"preview_order", "place_order", "track_order", "cancel_order"})

PHASE_TOOLS: dict[Phase, tuple[str, ...]] = {
    "browse": (
        "search_restaurants", "get_menu", "view_cart", "add_to_cart",
        "update_cart_item", "replace_cart_item", "clear_cart", "get_profile",
    ),
    "cart_edit": ("view_cart", "get_menu", "add_to_cart", "update_cart_item", "replace_cart_item"),
}  # fmt: skip

assert not any(set(names) & NEVER_FOR_MODEL for names in PHASE_TOOLS.values())


class MissingTool(LookupError):
    pass


def declarations(phase: Phase, mcp_tools: Iterable[Mapping[str, Any]]) -> tuple[ToolSpec, ...]:
    """mcp_tools: the tools/list entries (dicts with name, description, inputSchema)."""
    by_name = {t["name"]: t for t in mcp_tools}
    out = []
    for name in PHASE_TOOLS[phase]:
        if name not in by_name:
            raise MissingTool(f"server did not list {name!r}")
        tool = by_name[name]
        out.append(
            ToolSpec(
                name=name,
                description=" ".join(str(tool.get("description", "")).split()),
                parameters=compact(tool.get("inputSchema") or {"type": "object", "properties": {}}),
            )
        )
    return tuple(out)
