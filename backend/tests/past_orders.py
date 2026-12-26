"""Earlier orders for a test user, made the way every order is made: cart, preview, confirmation. Only the
clock is set back, so what a test reads afterwards is what the real services wrote."""

from datetime import datetime, timedelta
from typing import Any

import httpx

from app.core.clock import ManualClock


def order(
    base: str,
    headers: dict[str, str],
    clock: ManualClock,
    dishes: dict[str, int],
    *,
    days_ago: float = 1,
    cancel: bool = False,
) -> dict[str, Any]:
    """One order placed `days_ago`, delivered by now (or cancelled at once)."""
    now: datetime = clock.now()
    with httpx.Client(base_url=base, headers=headers, timeout=30) as http:

        def post(path: str, body: Any = None) -> Any:
            r = http.post(path, json=body)
            assert r.status_code in (200, 201), r.text
            return r.json()

        clock.set(now - timedelta(days=days_ago))
        try:
            for dish, n in dishes.items():
                post("/api/cart/items", {"dish_id": dish, "quantity": n})
            sent = {"confirmation_id": post("/api/checkout/preview")["confirmation_id"]}
            r = http.post("/api/checkout/place", json=sent)
            if r.status_code == 409:  # over the budget or ₹2,000: give the approvals it asks for
                sent["acknowledge"] = [x["acknowledge_token"] for x in r.json()["error"]["approvals_needed"]]
                r = http.post("/api/checkout/place", json=sent)
            assert r.status_code == 200, r.text
            if cancel:
                post(f"/api/orders/{r.json()['order_id']}/cancel")
            return r.json()
        finally:
            clock.set(now)
