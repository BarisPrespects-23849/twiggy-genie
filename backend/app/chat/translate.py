"""Genie's internal events → the public, versioned chat events (app/schemas/chat.py).

Pure: no I/O. One translator per turn (it numbers tool calls). Every payload is validated against the
contract model before it leaves, so the frontend can rely on the shapes. Card data comes from the MCP
tool results carried in Genie's events (already redacted by `app.genie.events.redact`); nothing is
taken from the model.
"""

import logging
from typing import Any

from pydantic import ValidationError

from app.genie.events import Event, redact
from app.schemas.chat import EVENT_TYPES

log = logging.getLogger(__name__)

Public = tuple[str, str, dict[str, Any]]  # (type, summary, data)

STATUSES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
_DIET_RECEIPT = {"veg": "veg", "jain": "jain", "eggetarian": "eggetarian"}


def receipt(applied: dict[str, Any] | None) -> list[str]:
    """'Why it is safe', from the filters the server says it applied to these results."""
    if not applied:
        return []
    out = [_DIET_RECEIPT[d]] if (d := applied.get("diet")) in _DIET_RECEIPT else []
    return out + [f"no {a.replace('_', ' ')}" for a in applied.get("avoiding") or []]


def dish_card(d: dict[str, Any], rid: str | None, rname: str | None, why: list[str]) -> dict[str, Any]:
    return {
        "dish_id": d["dish_id"],
        "name": d["name"],
        "price": d["price"],
        "veg_type": d.get("veg_type"),
        "spice": d.get("spice"),
        "rating": d.get("rating"),
        "eta_minutes": d.get("eta_minutes"),
        "allergens": list(d.get("allergens") or []),
        "restaurant_id": d.get("restaurant_id") or rid,
        "restaurant_name": d.get("restaurant_name") or rname,
        "receipt": why,
    }


def restaurant_results(args: dict[str, Any], r: dict[str, Any]) -> dict[str, Any]:
    why = receipt(r.get("applied"))
    cards = [
        {
            "restaurant_id": x["restaurant_id"],
            "name": x["name"],
            "cuisine": x.get("cuisine"),
            "rating": x.get("rating"),
            "accepting_orders": x.get("accepting_orders", True),
            "matching_dishes": x.get("matching_dishes"),
            "note": x.get("note"),
            "dishes": [dish_card(d, x["restaurant_id"], x["name"], why) for d in x.get("dishes") or []],
        }
        for x in r.get("restaurants") or []
    ]
    nm = r.get("no_match")
    no_match = None
    if nm:
        no_match = {
            "summary": nm.get("summary", ""),
            "blocked_for_safety": nm.get("blocked_for_safety"),
            "closest": [dish_card(d, None, None, why) for d in nm.get("closest_options") or []],
        }
    query = args.get("query") or args.get("cuisine") or args.get("restaurant_name")
    return {
        "query": query,
        "total_matches": r.get("total_matches", 0),
        "restaurants": cards,
        "no_match": no_match,
    }


def menu_results(r: dict[str, Any]) -> dict[str, Any]:
    why = receipt(r.get("applied"))
    rid, name = r["restaurant_id"], r["name"]
    return {
        "restaurant": {
            "restaurant_id": rid,
            "name": name,
            "cuisine": r.get("cuisine"),
            "rating": r.get("rating"),
            "accepting_orders": r.get("accepting_orders", True),
            "matching_dishes": len(r.get("dishes") or []),
            "note": r.get("note"),
            "dishes": [dish_card(d, rid, name, why) for d in r.get("dishes") or []],
        },
        "hidden_for_safety": sum((r.get("hidden") or {}).values()),
    }


def comparison(data: dict[str, Any]) -> dict[str, Any]:
    opts = data.get("options") or []
    options = [
        {
            "index": o["index"],
            "dish": {
                "dish_id": o["dish_id"],
                "name": o["name"],
                "price": o["price"],
                "spice": o.get("spice"),
                "eta_minutes": o.get("eta_minutes"),
                "restaurant_id": o.get("restaurant_id"),
                "restaurant_name": o.get("restaurant_name"),
            },
        }
        for o in opts
    ]

    def best(key: str) -> int | None:
        scored = [(o[key], o["index"]) for o in opts if o.get(key) is not None]
        return min(scored)[1] if len(scored) > 1 else None

    return {
        "prompt_id": data.get("prompt_id"),
        "alternative": bool(data.get("alternative")),
        "options": options,
        "cheapest": best("price"),
        "fastest": best("eta_minutes"),
        "mildest": best("spice"),
    }


def cart_snapshot(c: dict[str, Any]) -> dict[str, Any]:
    checkout = c.get("checkout") or {}
    return {
        "cart_version": c.get("cart_version", 0),
        "restaurant_id": c.get("restaurant_id"),
        "restaurant_name": c.get("restaurant_name"),
        "items": [
            {
                "dish_id": i["dish_id"],
                "name": i["name"],
                "quantity": i["quantity"],
                "unit_price": i["unit_price"],
                "line_total": i["line_total"],
                "veg_type": i.get("veg_type"),
                "spice": i.get("spice"),
                "allergens": list(i.get("allergens") or []),
                "problems": list(i.get("problems") or []),
            }
            for i in c.get("items") or []
        ],
        "total": c.get("total", 0),
        "eta_minutes": c.get("eta_minutes"),
        "limits": c.get("limits"),
        "ready_for_checkout": bool(checkout.get("ready")),
        "blocking": list(checkout.get("blocking") or []),
        "approvals_needed": list(checkout.get("approvals_needed") or []),
        "last_action": c.get("last_action"),
    }


def checkout_summary(d: dict[str, Any]) -> dict[str, Any]:
    return {
        "restaurant_id": d.get("restaurant_id"),
        "restaurant_name": d["restaurant"],
        "items": [
            {k: i[k] for k in ("dish_id", "name", "quantity", "unit_price", "line_total")}
            for i in d.get("items") or []
        ],
        "total": d["total"],
        "eta_minutes": d.get("eta_minutes"),
        "deliver_to": d.get("deliver_to"),
        "expires_in_seconds": d.get("expires_in_seconds"),
        "checks": d.get("checks"),
        "approvals_required": [a["code"] for a in d.get("approvals_required") or []],
        "allergen_notice": d.get("allergen_notice"),
    }


def order_timeline(d: dict[str, Any]) -> dict[str, Any]:
    reached = {s["status"]: s.get("at") for s in d.get("timeline") or []}
    steps = [{"status": s, "reached": s in reached, "at": reached.get(s)} for s in STATUSES]
    if "CANCELLED" in reached:
        steps.append({"status": "CANCELLED", "reached": True, "at": reached["CANCELLED"]})
    return {
        "source": d.get("source", "track"),
        "order_id": d["order_id"],
        "status": d["status"],
        "cancellable": d.get("cancellable"),
        "restaurant_name": d.get("restaurant_name"),
        "total": d.get("total"),
        "placed_at": d.get("placed_at"),
        "estimated_delivery_at": d.get("estimated_delivery_at"),
        "steps": steps,
    }


class Translator:
    def __init__(self) -> None:
        self.call_id = 0
        self._args: dict[str, Any] = {}

    def __call__(self, e: Event, *, prompt_id: str | None = None) -> list[Public]:
        out = [(t, s, validate(t, d)) for t, s, d in self._map(e, prompt_id)]
        return [(t, s, d) for t, s, d in out if d is not None]

    def _map(self, e: Event, prompt_id: str | None) -> list[Public]:  # noqa: PLR0911 - one case per type
        d, s = e.data, e.summary
        match e.type:
            case "turn_started":
                return [("turn.started", s, {"turn": d.get("turn", 0)})]
            case "activity":
                return [("agent.activity", s, {"kind": "progress", "details": {"stage": d.get("stage")}})]
            case "safety" | "notice":
                details = {k: v for k, v in d.items() if k != "check"}
                kind = "safety" if e.type == "safety" else "notice"
                return [("agent.activity", s, {"kind": kind, "check": d.get("check"), "details": details})]
            case "clarification":
                return [
                    (
                        "clarification.requested",
                        s,
                        {"question": s, "kind": d.get("kind"), "prompt_id": d.get("prompt_id")},
                    )
                ]
            case "tool_call":
                self.call_id += 1
                self._args = d.get("args") or {}
                data = {
                    "call_id": self.call_id,
                    "tool": d["tool"],
                    "label": s,
                    "args": self._args,
                    "origin": d.get("origin", "planner"),
                }
                return [("tool.started", s, data)]
            case "tool_result":
                done = {
                    "call_id": self.call_id,
                    "tool": d["tool"],
                    "ok": bool(d.get("ok")),
                    "code": d.get("code"),
                    "uncertain": bool(d.get("uncertain")),
                    "duration_ms": d.get("ms"),
                }
                out: list[Public] = [("tool.completed", s, done)]
                result = d.get("result") or {}
                if d.get("ok") and d["tool"] == "search_restaurants":
                    found = restaurant_results(self._args, result)
                    n = sum(len(r["dishes"]) for r in found["restaurants"])
                    out.append(
                        (
                            "results.restaurants",
                            f"{n} dishes at {len(found['restaurants'])} restaurants.",
                            found,
                        )
                    )
                elif d.get("ok") and d["tool"] == "get_menu":
                    out.append(
                        (
                            "results.dishes",
                            f"Menu of {result.get('name', 'the restaurant')}.",
                            menu_results(result),
                        )
                    )
                return out
            case "options":
                return [("results.comparison", s, comparison(d))]
            case "cart":
                return [("cart.updated", s, cart_snapshot(d["cart"]))] if d.get("cart") else []
            case "preview":
                return [("checkout.preview", s, checkout_summary(d))]
            case "confirmation_request":
                data = {
                    "prompt_id": d.get("prompt_id") or prompt_id,
                    "total": d.get("total", 0),
                    "held": bool(d.get("held")),
                }
                return [("confirmation.requested", s, data)]
            case "approval_request":
                data = {
                    "prompt_id": d.get("prompt_id"),
                    "code": d["code"],
                    "question": s,
                    "step": d["step"],
                    "of": d["of"],
                }
                return [("approval.requested", s, data)]
            case "order_status":
                kind = "order.placed" if d.get("source") == "placed" else "order.status"
                return [(kind, s, order_timeline(d))]
            case "message":
                data = {"text": d.get("text", s), "prompt_id": prompt_id, "source": d.get("source")}
                return [("assistant.message", s[:200], data)]
            case "error":
                code = str(d.get("code") or "ERROR")
                if code.startswith("MODEL_"):  # a provider hiccup Genie recovers from: progress, not an error
                    # one public code: which provider failed, and how, is for the server's log
                    data = {"kind": "notice", "check": "MODEL_UNAVAILABLE", "details": {}}
                    return [("agent.activity", s, data)]
                return [("error", s, {"code": code, "message": s, "recoverable": code != "UNCERTAIN"})]
            case _:  # turn_finished: the runner records turn.completed itself, with the final status
                return []


def validate(type_: str, data: dict[str, Any]) -> dict[str, Any] | None:
    """The payload as the contract model serialises it (redacted once more, defensively), or None if it
    does not fit: a malformed card is dropped rather than sent half-formed."""
    try:
        return EVENT_TYPES[type_].model_validate(redact(data)).model_dump(mode="json")
    except (ValidationError, KeyError) as exc:  # log the shape problem only: never the payload
        fields = (
            [".".join(map(str, e["loc"])) for e in exc.errors()][:5]
            if isinstance(exc, ValidationError)
            else []
        )
        log.warning("chat event dropped: type=%s fields=%s", type_, fields)
        return None
