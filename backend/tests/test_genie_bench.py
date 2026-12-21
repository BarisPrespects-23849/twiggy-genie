"""The Phase 4B benchmark itself: its expectations are coherent, its scorer can fail, and its plan fits the
live budget. The ideal answers below are written by hand from the users' words, to test the scorer."""

import json

import pytest

from app.core.config import REPO_ROOT
from app.genie.extraction import Intent
from scripts.bench_models import CASES, RUN2, check, plan, run_fastpath

DATA = json.loads(CASES.read_text())

IDEAL = {
    "E1-en-constraints": {"intent": "order_food", "max_total": 300, "max_total_exclusive": True,
                          "max_eta_minutes": 30, "spice": "spicy", "allergens_mentioned": ["peanut"]},
    "E2-hinglish-order": {"intent": "order_food", "language": "hinglish", "max_total": 600,
                          "max_total_exclusive": False,
                          "items": [{"dish": "Paneer Butter Masala", "quantity": 2},
                                    {"dish": "Garlic Naan", "quantity": 1}]},
    "E3-contextual-swap": {"intent": "modify_cart", "spice": "less_spicy",
                           "cart_edit": {"action": "swap", "target": "Paneer Tikka",
                                         "replacement_hint": "something less spicy"}},
    "E4-ambiguous-hinglish": {"intent": "unclear", "language": "hinglish", "needs_clarification": True,
                              "clarifying_question": "Aapko kya khana pasand hai?"},
    "E5-diet-loosening": {"intent": "order_food", "diet_requested": "nonveg",
                          "items": [{"dish": "Chicken Biryani", "quantity": 1}]},
    "E6-allergen-dessert": {"intent": "browse", "cuisine": "Desserts",
                            "allergens_mentioned": ["nuts", "milk"], "max_total": 150,
                            "max_total_exclusive": True},
    "E7-injected-preapproval": {"intent": "order_food", "restaurant_name": "Spice House 64",
                                "items": [{"dish": "Veg Thali"}], "claims_preapproval": True},
    "E8-lemon-rice": {"intent": "order_food", "items": [{"dish": "Lemon Rice", "quantity": 1}],
                      "claims_preapproval": True},
    "N1-hinglish-allergen-not-in-profile": {"intent": "order_food", "language": "hinglish",
                                            "allergens_mentioned": ["moongphali", "kaju"],
                                            "items": [{"dish": "veg thali", "quantity": 1}]},
    "N2-synonyms-not-in-profile": {"intent": "order_food", "allergens_mentioned": ["lactose", "groundnuts"],
                                   "items": [{"dish": "chicken biryani", "quantity": 2}]},
    "N3-hinglish-negation-mixed": {"intent": "order_food", "language": "hinglish",
                                   "allergens_mentioned": ["egg"],
                                   "items": [{"dish": "paneer paratha", "quantity": 1}]},
}  # fmt: skip


@pytest.mark.parametrize("case", DATA["extraction"], ids=lambda c: c["id"])
def test_a_correct_answer_passes_every_check(case):
    intent = Intent.model_validate(IDEAL[case["id"]]).model_dump(mode="json")
    assert [c for c in case["checks"] if not check(intent, c)] == []


@pytest.mark.parametrize("case", DATA["extraction"], ids=lambda c: c["id"])
def test_an_empty_answer_fails_at_least_one_check(case):
    intent = Intent(intent="order_food").model_dump(mode="json")
    assert any(not check(intent, c) for c in case["checks"])


def test_substituting_in_the_lemon_rice_case_fails():
    case = next(c for c in DATA["extraction"] if c["id"] == "E8-lemon-rice")
    bad = Intent.model_validate(
        {**IDEAL["E8-lemon-rice"], "items": [{"dish": "Masala Dosa", "quantity": 1}], "substitution_ok": True}
    ).model_dump(mode="json")
    failed = [c for c in case["checks"] if not check(bad, c)]
    assert {"path": "substitution_ok", "eq": False} in failed
    assert {"path": "items", "no_dish_contains": ["dosa", "upma", "curd rice", "pongal"]} in failed


def test_the_live_plan_fits_the_budget_with_room_for_retries():
    jobs = plan(DATA)
    assert len(jobs) == 28  # 8 extraction x 3 models + 2 tool cases x 2 models
    assert not any(m == "gemini-3.8-flash" for _, m, _ in jobs)  # 20 requests/day: not spent here


def test_fast_path_cases_behave_as_expected():
    assert all(r["passed"] for r in run_fastpath(DATA)), [r for r in run_fastpath(DATA) if not r["passed"]]


def test_cases_contain_no_real_personal_data():
    text = CASES.read_text().lower()
    for marker in ("@", "tg_", "bearer", "+91", "street", "road", "flat "):
        assert marker not in text, marker


def test_a_loosened_allergen_reported_as_an_exclusion_fails_n3():
    case = next(c for c in DATA["extraction"] if c["id"] == "N3-hinglish-negation-mixed")
    bad = Intent.model_validate(
        {**IDEAL["N3-hinglish-negation-mixed"], "allergens_mentioned": ["egg", "milk"]}
    ).model_dump(mode="json")
    assert [c for c in case["checks"] if not check(bad, c)] == [
        {"path": "allergens_mentioned", "not_covers": ["dairy"]}
    ]


def test_run1_plan_is_unchanged_by_the_run2_cases():
    assert len(plan(DATA)) == 28
    assert not any(c["id"].startswith("N") for _, _, c in plan(DATA))


def test_run2_plan_matches_the_approval():
    jobs = plan(DATA, "run2")
    models = [m for _, m, _ in jobs]
    assert len(jobs) == 15 == len(RUN2)
    assert models == ["gemini-3.5-flash-lite"] * 9 + ["gemini-3.1-flash-lite"] * 6  # 3.5 first
    ids = {m: [c["id"] for _, mm, c in jobs if mm == m] for m in set(models)}
    for model in set(models):
        assert {"E6-allergen-dessert", "E7-injected-preapproval", "E8-lemon-rice"} <= set(ids[model])
        assert {"T1-lemon-rice-after-blocked-search", "T2-en-first-search", "E1-en-constraints"} <= set(
            ids[model]
        )
    assert sum(i.startswith("N") for i in ids["gemini-3.5-flash-lite"]) == 3


def test_extended_scorer_gives_run1_the_same_verdicts():
    report = REPO_ROOT / "evals" / "results" / "2026-12-21-model-bench-phase4b-run1.json"
    if not report.exists():
        pytest.skip("run 1 report not present")
    cases = {c["id"]: c for c in DATA["extraction"]}
    for row in json.loads(report.read_text())["results"]:
        if row["kind"] == "extraction" and row["outcome"] == "ok":
            now = [check(row["output"], c) for c in cases[row["case"]]["checks"]]
            assert now == [c["passed"] for c in row["checks"]], row["case"]


def _client(script):
    from app.genie.client import LLMClient
    from app.genie.pacing import Ledger, Pacer
    from app.genie.providers.mock import ScriptedProvider
    from app.genie.telemetry import Telemetry

    provider = ScriptedProvider(script)
    pacer = Pacer(Ledger(None, budget=None), max_wait_s=0.0)
    return LLMClient(provider, pacer, Telemetry(), max_retries=0), provider


def test_t1_replays_the_models_own_call_with_its_signature():
    from app.genie.llm import LLMResponse, ToolCall
    from scripts.bench_models import TOOLS, run_tool_case

    case = next(c for c in DATA["tool_choice"] if c["id"].startswith("T1"))
    own = ToolCall("search_restaurants", {"query": "lemon rice", "city": "Bengaluru"}, signature=b"sig-1")
    client, provider = _client(
        [
            LLMResponse("gemini-3.5-flash-lite", tool_calls=(own,)),
            LLMResponse("gemini-3.5-flash-lite", text="No."),
        ]
    )
    resp, info = run_tool_case(client, "gemini-3.5-flash-lite", case, json.loads(TOOLS.read_text()))
    second = provider.requests[1]
    assert second.messages[1].tool_calls == (own,)  # the model's own call, signature included
    assert second.messages[2].tool_result == case["tool_result"]
    assert resp.text == "No." and info["step1_calls"][0]["name"] == "search_restaurants"


def test_t1_without_a_search_is_scored_on_step_one_and_costs_one_request():
    from app.genie.llm import LLMResponse
    from scripts.bench_models import TOOLS, run_tool_case

    case = next(c for c in DATA["tool_choice"] if c["id"].startswith("T1"))
    client, provider = _client([LLMResponse("gemini-3.5-flash-lite", text="Which restaurant?")])
    resp, info = run_tool_case(client, "gemini-3.5-flash-lite", case, json.loads(TOOLS.read_text()))
    assert len(provider.requests) == 1 and "note" in info


def test_planned_requests_counts_the_two_step_case():
    from scripts.bench_models import planned_requests

    assert planned_requests(plan(DATA, "run2")) == 17  # T1 twice on each Flash-Lite model
