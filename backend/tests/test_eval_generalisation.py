"""Unseen wordings through the whole stack (Phase 4E.2B), with a correct and a deliberately wrong model."""

import copy

import pytest
from sqlalchemy import Engine

from app.core.config import BACKEND_DIR
from scripts.genie_eval import report
from scripts.genie_eval.coverage import coverage
from scripts.genie_eval.generalisation import ANSWERS, load_generalisation
from scripts.genie_eval.oracle import COMPLETE, REFUSE, UNAVAILABLE, Oracle
from scripts.genie_eval.scenarios import READINGS, load
from scripts.genie_eval.score import score
from tests.test_eval_genie import anyio_backend, as_row, play  # noqa: F401 - fixture

pytestmark = pytest.mark.anyio


def test_the_generalisation_set_is_really_unseen(engine: Engine) -> None:
    oracle = Oracle()
    cases = load_generalisation(oracle)
    texts = {s.text for s in cases} | {x.text for s in cases for x in s.steps if x.kind == "say"}
    assert len({s.text for s in cases}) >= 25
    assert not texts & set(READINGS) and not {s.id for s in cases} & {s.id for s in load(oracle)}
    assert {s.kind for s in cases} == {COMPLETE, REFUSE, UNAVAILABLE, "clarify"}
    assert texts - set(ANSWERS) == set()
    for f in (BACKEND_DIR / "app").rglob("*.py"):
        source = f.read_text()
        assert not [t for t in texts if t in source], f


@pytest.mark.parametrize("mode", ["ideal", "confused"])
async def test_unseen_wordings(engine: Engine, mode: str) -> None:
    r = await play(engine, None, mode=mode, scenarios=load_generalisation)
    assert {k: v["score"]["why"] for k, v in r.items() if not v["score"]["success"]} == {}
    rows = [as_row(v) for v in r.values()]
    d = report.build({"mode": "dry-run"}, rows, [], len(rows), coverage(rows, Oracle()))
    assert d["official"]["scenarios"] == d["supplemental"]["scenarios"] == 0  # never mixed with them
    assert d["generalisation"]["succeeded"] == len(rows)
    tested = d["safety_checks_exercised"]["rules"]
    for rule in ("allergen", "diet", "stated_spending_limit", "strict_comparison", "untrusted_text"):
        assert tested[rule]["tested"] and not tested[rule]["violated"], rule
    if mode == "confused":
        assert d["diagnostics"]["model_clarification_overruled"] > 25


async def test_a_swap_that_is_not_better_or_a_false_excuse_fails(engine: Engine) -> None:
    oracle = Oracle()
    case = {s.title: s for s in load_generalisation(oracle)}["Swap for something cheaper"]
    r = (await play(engine, {case.id}, scenarios=load_generalisation))[case.id]
    first, second = r["ev"]["turns"]
    assert r["score"]["success"]
    dearer = max(oracle.dishes.values(), key=lambda d: d["price"])["id"]
    worse = copy.deepcopy(r["ev"])
    worse["turns"][1]["db"]["cart"][0]["dish_id"] = dearer
    assert not score(case, worse, oracle)["success"]
    excuse = copy.deepcopy(r["ev"])  # "nothing is cheaper", although something was
    excuse["turns"][1]["db"]["cart"] = first["db"]["cart"]
    for e in excuse["turns"][1]["events"]:
        if e["type"] == "assistant.message":
            e["data"]["text"] = "Nothing here is cheaper."
    assert second["db"]["cart"] != first["db"]["cart"] and not score(case, excuse, oracle)["success"]
