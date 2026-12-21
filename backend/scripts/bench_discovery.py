"""Read-only latency benchmark for discovery: catalogue load (database) and engine (pure Python).

    uv run python -m scripts.bench_discovery              # uses DATABASE_URL from backend/.env
    DATABASE_URL=postgresql://localhost/twiggy_dev uv run python -m scripts.bench_discovery

It never writes. The shopper is synthetic (no user row is created), every transaction is READ ONLY,
and the connection string is never printed: only whether the host is local.
"""

import argparse
import statistics
import time

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.domain.constants import CITY_CENTRES
from app.domain.discovery import search
from app.domain.policy import Criteria, Shopper, build_policy
from app.services.catalogue import load_city_catalogue

SCENARIOS = [
    (
        "veg spicy <=300 <=30min no peanut",
        "veg",
        ("peanut",),
        Criteria(min_spice=3, max_price=300, max_eta_minutes=30),
    ),
    ("paneer biryani (no match)", "veg", (), Criteria(query="paneer biryani")),
    ("chinese, soy allergy", "veg", ("soy",), Criteria(cuisines=("Chinese",))),
    ("egg fried rice, egg allergy", "eggetarian", ("egg",), Criteria(query="egg fried rice")),
    ("dessert <=150, tree nut", "veg", ("tree_nut",), Criteria(query="dessert", max_price=150)),
    ("everything, nonveg, limit 50", "nonveg", (), Criteria(limit=50)),
]


def pct(values: list[float], q: float) -> float:
    return sorted(values)[min(len(values) - 1, int(round(q * (len(values) - 1))))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=5)
    args = ap.parse_args()

    settings = get_settings()
    url = settings.sqlalchemy_url
    host = make_url(url).host or "localhost"
    engine = create_engine(url, pool_pre_ping=True)
    queries = 0

    def count(*_a: object) -> None:
        nonlocal queries
        queries += 1

    event.listen(engine, "before_cursor_execute", count)
    print(f"target: {'local' if host in ('localhost', '127.0.0.1') else 'remote'} Postgres")

    load_ms: list[float] = []
    engine_ms: list[float] = []
    per_scenario: dict[str, list[float]] = {}
    with Session(engine) as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        load_city_catalogue(db, "Bengaluru")  # warm the connection
        for _ in range(args.rounds):
            for city, (lat, lng) in CITY_CENTRES.items():
                queries = 0
                t0 = time.perf_counter()
                restaurants, dishes = load_city_catalogue(db, city)
                load_ms.append((time.perf_counter() - t0) * 1000)
                assert queries == 1, queries
                for label, diet, allergens, criteria in SCENARIOS:
                    shopper = Shopper(
                        diet, frozenset(allergens), frozenset(), 500, city, lat, lng, "city_centre"
                    )
                    t1 = time.perf_counter()
                    search(restaurants, dishes, build_policy(shopper, criteria))
                    ms = (time.perf_counter() - t1) * 1000
                    engine_ms.append(ms)
                    per_scenario.setdefault(label, []).append(ms)
        db.rollback()

    for label, values in (("catalogue load, 1 query", load_ms), ("engine, pure Python", engine_ms)):
        print(
            f"{label:<24} p50 {pct(values, 0.5):6.1f} ms   p95 {pct(values, 0.95):6.1f} ms   n={len(values)}"
        )
    for label, values in per_scenario.items():
        print(f"  {label:<36} mean {statistics.mean(values):.1f} ms")
    engine.dispose()


if __name__ == "__main__":
    main()
