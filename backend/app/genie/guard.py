"""The gate in front of every MCP call Genie makes: validate, tighten, or refuse, before execution.

Three origins:
- "planner": Genie's own deterministic code;
- "model": a call the model proposed in the bounded assist loop;
- "consent": the confirmation and approval handlers, the only origin that may place an order.

Checks, in order:
1. the tool exists on the server, and the origin may use it (the model never gets checkout, tracking
   or cancellation, and only the consent path may call place_order);
2. the arguments match the server's published input schema (no extra keys, types, bounds);
3. ids are ones Genie has actually seen in tool results this conversation (no invented ids);
4. add_to_cart only for a dish the user picked or named (the substitution guard), and never sets
   replace_existing_restaurant without an explicit yes in this turn;
5. the session's safety restrictions and limits are injected, so nothing proposed can loosen them;
6. place_order only with the pending preview's confirmation id, after an explicit yes in a later turn
   than the preview, with exactly the approval tokens the user approved.

The server enforces its own rules again; this layer protects consent and intent, which the server
cannot see.
"""

from dataclasses import dataclass
from typing import Any, Literal

from jsonschema import Draft202012Validator

from app.genie.references import matches_request
from app.genie.state import Conversation

Origin = Literal["planner", "model", "consent"]
MODEL_TOOLS = frozenset({"search_restaurants", "get_menu", "view_cart", "add_to_cart"})
CONSENT_ONLY = frozenset({"place_order"})
DIET_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}


class GuardRejected(Exception):
    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


@dataclass(frozen=True)
class Approved:
    name: str
    args: dict[str, Any]
    changed: tuple[str, ...]  # what the guard tightened or injected


class ToolGuard:
    def __init__(self, tools: list[dict[str, Any]]):
        self._schemas = {t["name"]: t.get("inputSchema", {"type": "object"}) for t in tools}
        self._validators = {n: Draft202012Validator(s) for n, s in self._schemas.items()}

    def check(self, name: str, args: dict[str, Any], origin: Origin, conv: Conversation) -> Approved:
        if name not in self._schemas:
            raise GuardRejected("UNKNOWN_TOOL", f"{name} is not a Twiggy tool.")
        if origin == "model" and name not in MODEL_TOOLS:
            raise GuardRejected("NOT_ALLOWED_FOR_MODEL", f"The model may not call {name}.")
        if name in CONSENT_ONLY and origin != "consent":
            raise GuardRejected("CONSENT_REQUIRED", "Orders are placed only after the user's explicit yes.")
        if not isinstance(args, dict):
            raise GuardRejected("INVALID_ARGUMENTS", "Arguments must be an object.")
        args = dict(args)
        changed: list[str] = []

        props = set(self._schemas[name].get("properties", {}))
        extra = set(args) - props
        if extra:
            raise GuardRejected("INVALID_ARGUMENTS", f"Unknown arguments for {name}: {sorted(extra)}.")

        handler = getattr(self, f"_{name}", None)
        if handler is not None:
            args = handler(args, origin, conv, changed)

        errors = sorted(self._validators[name].iter_errors(args), key=lambda e: list(e.path))
        if errors:
            raise GuardRejected("INVALID_ARGUMENTS", f"{name}: {errors[0].message}")
        return Approved(name, args, tuple(changed))

    # ---------------------------------------------------------------- per tool

    @staticmethod
    def _inject_restrictions(args: dict, conv: Conversation, changed: list[str]) -> None:
        """Session allergens and a stricter session diet: on every search and every menu."""
        avoid = sorted(set(args.get("exclude_allergens") or []) | set(conv.restrictions))
        if avoid != sorted(args.get("exclude_allergens") or []):
            changed.append("exclude_allergens")
        if avoid:
            args["exclude_allergens"] = avoid[:12]
        proposed = DIET_STRICTNESS.get(args.get("diet") or "nonveg", 0)
        if conv.diet and args.get("diet") != conv.diet and proposed < DIET_STRICTNESS[conv.diet]:
            args["diet"] = conv.diet
            changed.append("diet")

    def _search_restaurants(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        self._inject_restrictions(args, conv, changed)
        cap = conv.limits.per_dish_cap(1)
        if cap is not None and (args.get("max_price") is None or args["max_price"] > cap):
            args["max_price"] = max(cap, 1)
            changed.append("max_price")
        eta = conv.limits.max_eta_minutes
        if eta is not None and (args.get("max_eta_minutes") is None or args["max_eta_minutes"] > eta):
            args["max_eta_minutes"] = eta
            changed.append("max_eta_minutes")
        if origin == "model" and args.get("city"):
            args.pop("city")  # the user's delivery city comes from the profile
            changed.append("city")
        return args

    def _get_menu(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        rid = str(args.get("restaurant_id", "")).strip().upper()
        if rid not in conv.seen_restaurants:
            raise GuardRejected("UNKNOWN_ID", "That restaurant id has not appeared in any result.")
        args["restaurant_id"] = rid
        self._inject_restrictions(args, conv, changed)
        return args

    def _set_cart_limits(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        wanted = conv.limits.cart_limits(conv.diet, sorted(set(conv.restrictions)))
        given = dict(args.get("limits") or {})
        merged = {**given, **wanted}  # the session's limits always win
        if merged != given:
            changed.append("limits")
        args["limits"] = merged
        return args

    def _add_to_cart(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        did = str(args.get("dish_id", "")).strip().upper()
        dish = conv.seen_dishes.get(did)
        if dish is None:
            raise GuardRejected("UNKNOWN_ID", "That dish id has not appeared in any result.")
        named = any(matches_request(dish["name"], r["dish"]) for r in conv.requested)
        if did not in conv.authorised and not named:
            raise GuardRejected(
                "SUBSTITUTION_BLOCKED",
                f"{dish['name']} is not what the user asked for; offer it and wait for their choice.",
            )
        args["dish_id"] = did
        if args.get("replace_existing_restaurant"):
            a = conv.action
            if not (a and a.kind == "switch_restaurant" and a.confirmed_turn == conv.turn > a.asked_turn):
                raise GuardRejected("CONSENT_REQUIRED", "Starting a new cart needs the user's yes first.")
        avoid = sorted(set(conv.restrictions))
        wanted = conv.limits.cart_limits(conv.diet, avoid)
        given = dict(args.get("limits") or {})
        merged = {**given, **wanted}  # the session's limits always win: proposals cannot loosen them
        if merged != given:
            changed.append("limits")
        if merged:
            args["limits"] = merged
        return args

    def _cart_ref(self, args: dict, conv: Conversation, key: str = "dish_id") -> None:
        ref = str(args.get(key, "")).strip()
        in_cart = {line["dish_id"] for line in conv.cart_lines()}
        if ref.lower() != "last" and ref.upper() not in in_cart:
            raise GuardRejected("UNKNOWN_ID", "That item is not in the cart.")

    def _update_cart_item(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        self._cart_ref(args, conv)
        return args

    def _replace_cart_item(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        self._cart_ref(args, conv)
        new = args.get("new_dish_id")
        if new is not None and str(new).strip().upper() not in conv.authorised:
            raise GuardRejected("SUBSTITUTION_BLOCKED", "The replacement must be a dish the user chose.")
        return args

    def _clear_cart(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        if args.get("reset_limits"):
            a = conv.action
            if not (a and a.kind == "raise_limit" and a.confirmed_turn == conv.turn > a.asked_turn):
                raise GuardRejected("CONSENT_REQUIRED", "Dropping stated limits needs the user's yes first.")
        return args

    def _cancel_order(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        if not args.get("order_id") or args["order_id"] != conv.last_order_id:
            raise GuardRejected(
                "UNKNOWN_ID", "Only the order this conversation knows about can be cancelled."
            )
        return args

    def _place_order(self, args: dict, origin: str, conv: Conversation, changed: list[str]) -> dict:
        p = conv.preview
        if p is None or args.get("confirmation_id") != p.confirmation_id:
            raise GuardRejected("CONSENT_REQUIRED", "No preview is awaiting confirmation.")
        if not (p.confirmed_turn == conv.turn and conv.turn > p.preview_turn):
            raise GuardRejected(
                "CONSENT_REQUIRED", "The user has not said yes to this preview in a later turn."
            )
        acks = list(args.get("acknowledge") or [])
        a = conv.approval
        allowed = a.approved_tokens if (a is not None and a.confirmed_turn == conv.turn) else []
        if any(t not in allowed for t in acks):
            raise GuardRejected("CONSENT_REQUIRED", "Approval tokens are sent only after the user approved.")
        return args
