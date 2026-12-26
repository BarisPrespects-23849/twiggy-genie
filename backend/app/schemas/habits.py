"""What a person's own past orders support, for the start page. Facts only: the page writes the sentences,
and a part the orders don't support is null."""

from pydantic import BaseModel, Field

from app.schemas.catalogue import DishOut
from app.schemas.checkout import UtcDatetime


class PastLineOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    price_then: int
    price: int | None = Field(description="What one costs now.")
    problem: str | None = Field(description="Why it can't be ordered now; null if it can.")


class PastOrderOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    cuisine: str
    placed_at: UtcDatetime
    items: list[PastLineOut]
    total: int | None = Field(description="At today's prices; null if something can't be ordered.")
    available: bool
    times: int | None = Field(
        default=None, description="How many of the last `of` delivered orders were this one."
    )
    of: int | None = None


class IdeasOut(BaseModel):
    """Dishes they have not had lately, of the kind they order most and within what they usually spend."""

    cuisine: str | None
    times: int | None = Field(
        description="Orders from this kind of kitchen, of the last `of` delivered ones."
    )
    of: int
    spend: int | None = Field(description="Their usual order total; the dishes cost no more.")
    dishes: list[DishOut]


class ForYouOut(BaseModel):
    delivered: int = 0
    usual: PastOrderOut | None = None
    last: PastOrderOut | None = None
    ideas: IdeasOut | None = None
