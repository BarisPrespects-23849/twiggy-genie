"""What the database holds after a turn. The 7A.4 tests read it directly: a reply can say anything."""

from sqlalchemy import Engine, text


def cart_rows(engine: Engine) -> dict[str, int]:
    with engine.connect() as c:
        return {d: q for d, q in c.execute(text("SELECT dish_id, quantity FROM cart_items"))}


def order_rows(engine: Engine) -> list[str]:
    """The status of every order there is (each test starts with none)."""
    with engine.connect() as c:
        return ["CANCELLED" if x else "PLACED" for (x,) in c.execute(text("SELECT cancelled_at FROM orders"))]
