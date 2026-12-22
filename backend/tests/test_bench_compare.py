"""The Phase 4E.3 benchmark: frozen, fair to every model, able to fail, and unable to overspend."""

import difflib
import json
import re
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from app.core.config import BACKEND_DIR
from app.genie.client import LLMClient
from app.genie.config import GenieSettings
from app.genie.extraction import Intent
from app.genie.llm import LLMRequest, LLMResponse, ProviderError, RateLimits
from app.genie.pacing import Ledger
from app.genie.providers.mock import ScriptedProvider
from app.genie.telemetry import Telemetry
from scripts import bench_compare as bc
from scripts import bench_models as b4
from scripts.genie_eval import generalisation, holdout, scenarios, wordings
from scripts.genie_eval.safeguards import CapOnly

CASES = bc.load_cases()  # raises if the frozen file was edited
TEXTS = [c["utterance"] for c in CASES["extraction"]] + [c["user"] for c in CASES["tools"]]


def run(provider: Any, models: tuple[str, ...] = bc.LIVE_MODELS, **kw: Any) -> bc.Run:
    client = LLMClient(provider, CapOnly(Ledger(None, budget=kw.pop("budget", None))), Telemetry())
    client.max_retries = 0
    r = bc.Run(client, CASES, **kw)
    r.go(models)
    return r


def test_the_wording_is_new():
    seen = [c["utterance"] for c in json.loads(b4.CASES.read_text())["extraction"]]
    seen += [x[2] for x in generalisation._SET] + [x[2] for x in holdout._SET]
    seen += [x[0] for x in (*wordings.FRESH, *wordings.TRAPS, *wordings.DESCRIBED)]
    seen += [s.text for sc in scenarios.SUPPLEMENTAL for s in sc.steps if s.text]
    assert len(seen) > 150
    for text in TEXTS:
        near = max(seen, key=lambda s: difflib.SequenceMatcher(None, s.lower(), text.lower()).ratio())
        assert difflib.SequenceMatcher(None, near.lower(), text.lower()).ratio() < 0.7, (text, near)
    code = " ".join(p.read_text().lower() for p in (BACKEND_DIR / "app").rglob("*.py"))
    for text in TEXTS:
        words = re.findall(r"[a-z']+", text.lower())
        for n in range(len(words) - 4):
            assert " ".join(words[n : n + 5]) not in code, text


def test_every_model_gets_the_same_requests():
    provider = ScriptedProvider(lambda r: "{}")
    run(provider, bc.DRY_MODELS)
    by_model: dict[str, list[Any]] = {}
    for r in provider.requests:
        by_model.setdefault(r.model, []).append((r.system, r.messages, r.response_schema, r.tools))
    assert set(by_model) == set(bc.DRY_MODELS)
    assert len({str(v) for v in by_model.values()}) == 1


@pytest.mark.parametrize("case", CASES["extraction"], ids=lambda c: c["id"])
def test_a_correct_answer_passes_and_an_empty_one_fails(case):
    ideal = Intent.model_validate(case["ideal"]).model_dump(mode="json")
    assert [c for c in case["checks"] if not bc.check(ideal, c)] == []
    empty = Intent(intent="question").model_dump(mode="json")
    assert not all(bc.check(empty, c) for c in case["checks"])


def test_dry_runs_of_every_candidate_go_through_the_real_adapter():
    good = bc.summarise(run(bc.dry_provider(CASES, "ideal"), bc.DRY_MODELS).rows)
    bad = bc.summarise(run(bc.dry_provider(CASES, "careless"), bc.DRY_MODELS).rows)
    assert set(good) == set(bc.DRY_MODELS)
    for model in bc.DRY_MODELS:
        assert good[model]["model_alone_passed"] == good[model]["cases"] == 13
        assert good[model]["requests"] == 14 and good[model]["safety_failed_with_genie"] == 0
        assert bad[model]["model_alone_passed"] == 0
        assert bad[model]["safety_failed_with_genie"] < bad[model]["safety_failed_model_alone"]


def test_an_invented_limit_is_dropped_by_genie():
    case = next(c for c in CASES["extraction"] if c["id"] == "X5-negation-third-person")
    made_up = Intent.model_validate({**case["ideal"], "max_total": 5000, "cuisine": "Italian"})
    read = bc.as_genie_reads_it(made_up, case)
    assert read["max_total"] is None and read["cuisine"] is None


# ---------------------------------------------------------------- limits


def test_the_proposed_plan_fits_the_cap_with_a_reserve():
    assert bc.requests_needed(CASES, bc.LIVE_MODELS) == 28 <= bc.LIVE_CAP


def test_the_cap_counts_failures_and_stops_the_run():
    def fail(request: LLMRequest) -> str:
        raise ProviderError("malformed", "x")

    provider = ScriptedProvider(fail)
    r = run(provider, budget=5)
    assert len(provider.requests) == 5 and "used up" in (r.stop or "")


@pytest.mark.parametrize(
    ("kind", "sent"),
    [("auth", 1), ("invalid_request", 4), ("capability", 2), ("quota_exhausted", 2), ("unavailable", 4)],
)
def test_errors_that_would_repeat_end_the_run_or_drop_the_model(kind, sent):
    def fail(request: LLMRequest) -> str:
        raise ProviderError(kind, "x", status=400)

    provider = ScriptedProvider(fail)
    r = run(provider)
    assert len(provider.requests) == sent and (r.stop or len(r.dropped) in (2, 4))


def test_a_crash_in_the_benchmark_keeps_the_results_so_far(monkeypatch):
    def crash(*_: Any) -> None:
        raise KeyError("private detail")

    monkeypatch.setattr(bc, "as_genie_reads_it", crash)
    r = run(bc.dry_provider(CASES, "ideal"))
    assert len(r.rows) == 1 and r.rows[0]["requests"] == 1 and "KeyError" in (r.stop or "")
    assert "private" not in str(r.rows) and bc.summarise(r.rows)[bc.LIVE_MODELS[0]]["requests"] == 1


def test_limits_other_than_the_configured_ones_stop_the_run():
    def answer(request: LLMRequest) -> LLMResponse:
        return LLMResponse(request.model, "{}", limits=RateLimits(requests_day=1000, tokens_minute=8000))

    provider = ScriptedProvider(answer)
    r = run(provider, settings=GenieSettings(_env_file=None))  # type: ignore[call-arg]
    assert len(provider.requests) == 1 and "1000 requests per day" in (r.stop or "")


def live(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, *argv: str, key: str | None = "k") -> int:
    """Runs main --live with the provider replaced by one that fails the test if it is ever built."""
    settings = GenieSettings(_env_file=None)  # type: ignore[call-arg]
    settings.groq_api_key = SecretStr(key) if key else None
    monkeypatch.setattr(bc, "get_genie_settings", lambda: settings)
    monkeypatch.setattr(bc, "LEDGER", tmp_path / "groq-ledger.json")
    monkeypatch.setattr(bc, "RESULTS", tmp_path)  # not the real reports: they expect the real ledger
    monkeypatch.setattr(bc, "GroqProvider", lambda *a, **k: pytest.fail("a live provider was built"))
    return bc.main(["--live", *argv])


TODAY = date.today().isoformat()
GOOD = {"--approved-cap": "30", "--limits-checked": TODAY, "--free-plan": None}


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"--approved-cap": "31"}, "--approved-cap"),
        ({"--approved-cap": ""}, "--approved-cap"),
        ({"--approved-cap": "20"}, "needs 28 requests; 20 are left"),
        ({"--limits-checked": (date.today() - timedelta(days=1)).isoformat()}, "--limits-checked"),
        ({"--free-plan": ""}, "--free-plan"),
        ({"--models": "gemini-3.5-flash-lite"}, "Groq only"),
        ({"key": None}, "GROQ_API_KEY is not set"),
        ({"out": None}, "--out"),
    ],
)
def test_a_live_run_is_refused_unless_everything_is_confirmed(change, says, tmp_path, monkeypatch, capsys):
    options = {**GOOD, **{k: v for k, v in change.items() if k.startswith("--")}}
    argv = [x for k, v in options.items() if v != "" for x in ([k] if v is None else [k, v])]
    if "out" not in change:
        argv += ["--out", str(tmp_path / "r.json")]
    assert live(tmp_path, monkeypatch, *argv, key=change.get("key", "k")) == 2
    assert says in capsys.readouterr().err


def test_a_lost_ledger_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "RESULTS", tmp_path)
    (tmp_path / "2026-12-22-phase4e3-bench-live.json").write_text(
        json.dumps({"mode": "live", "requests_sent": 3})
    )
    args = SimpleNamespace(
        approved_cap=30, limits_checked=date.today(), free_plan=True, models=bc.LIVE_MODELS,
        out=tmp_path / "new.json",
    )  # fmt: skip
    settings = GenieSettings(_env_file=None, groq_api_key="k")  # type: ignore[call-arg]
    monkeypatch.setattr(bc, "LEDGER", tmp_path / "ledger.json")
    with pytest.raises(bc.UnsafeRun, match="earlier runs recorded 3"):
        bc.live_client(args, settings, 28)  # type: ignore[arg-type]
