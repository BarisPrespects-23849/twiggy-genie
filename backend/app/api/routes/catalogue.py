"""Discovery endpoints. They are thin: the service does the work. `search_response` and `menu_response`
are shared with the MCP tools (app/mcp), which compact them further."""

from dataclasses import asdict

from fastapi import APIRouter, Query

from app.api.deps import DB, AppSettings, CurrentPrincipal
from app.domain.discovery import DishView, Outcome, RestaurantView
from app.domain.policy import Policy, Shopper
from app.schemas.catalogue import (
    AppliedOut,
    BlockedDishOut,
    DeliveryOut,
    DiagnosisOut,
    DishOut,
    MenuOut,
    NoteOut,
    RestaurantGroupOut,
    RestaurantOut,
    SearchIn,
    SearchOut,
)
from app.services.catalogue import MenuResult, get_menu, search_catalogue

router = APIRouter(tags=["catalogue"])


def _dish(v: DishView) -> DishOut:
    return DishOut(**asdict(v))


def _restaurant(v: RestaurantView) -> RestaurantOut:
    return RestaurantOut(**asdict(v))


def _applied(policy: Policy) -> AppliedOut:
    return AppliedOut(
        diet=policy.diet,
        allergens=sorted(policy.allergens),
        extra_allergens=sorted(policy.extra_allergens),
        default_budget=policy.shopper.default_budget,
    )


def _delivery(s: Shopper) -> DeliveryOut:
    return DeliveryOut(city=s.city, eta_basis=s.eta_basis)


def search_response(outcome: Outcome, shopper: Shopper) -> SearchOut:
    d = outcome.diagnosis
    return SearchOut(
        delivery=_delivery(shopper),
        applied=_applied(outcome.policy),
        ranking=outcome.ranking,
        total_matches=outcome.total_matches,
        dishes=[_dish(v) for v in outcome.dishes],
        restaurants=[
            RestaurantGroupOut(
                restaurant=_restaurant(g.restaurant),
                matching_dishes=g.matching_dishes,
                eta_range=g.eta_range,
                dishes=[_dish(v) for v in g.dishes],
            )
            for g in outcome.restaurants
        ],
        notes=[NoteOut(code=n.code, message=n.message) for n in outcome.notes],
        query_cuisine=outcome.query_cuisine,
        no_match=None
        if d is None
        else DiagnosisOut(
            summary=d.summary,
            conflicts=[NoteOut(code=n.code, message=n.message) for n in d.conflicts],
            blocked_by_safety=d.blocked_by_safety,
            blocked_by_availability=d.blocked_by_availability,
            preference_blockers=d.preference_blockers,
            single_relaxations=list(d.single_relaxations),
            closest_options=[_dish(v) for v in d.closest_options],
            similar_restaurants=list(d.similar_restaurants),
            reason=d.reason,
            facts=d.facts,
        ),
    )


def menu_response(m: MenuResult) -> MenuOut:
    return MenuOut(
        restaurant=_restaurant(m.restaurant),
        delivery=_delivery(m.shopper),
        applied=_applied(m.policy),
        accepting_orders_from_you=m.restaurant.accepting_orders,
        unavailable_reasons=[NoteOut(code=n.code, message=n.message) for n in m.unavailable_reasons],
        dishes=[_dish(v) for v in m.dishes],
        blocked_summary=m.blocked_summary,
        blocked=[BlockedDishOut(dish=_dish(v), reasons=list(r)) for v, r in m.blocked],
    )


@router.post("/api/catalogue/search", response_model=SearchOut)
def search(body: SearchIn, principal: CurrentPrincipal, db: DB, settings: AppSettings) -> SearchOut:
    result = search_catalogue(
        db, principal.user_id, body.to_criteria(), enforce_hours=settings.enforce_opening_hours
    )
    return search_response(result.outcome, result.shopper)


@router.get("/api/restaurants/{restaurant_id}/menu", response_model=MenuOut)
def menu(
    restaurant_id: str,
    principal: CurrentPrincipal,
    db: DB,
    settings: AppSettings,
    include_blocked: bool = Query(
        False, description="Also list dishes hidden by your diet or allergens, with reasons."
    ),
) -> MenuOut:
    m = get_menu(
        db,
        principal.user_id,
        restaurant_id.upper(),
        include_blocked=include_blocked,
        enforce_hours=settings.enforce_opening_hours,
    )
    return menu_response(m)
