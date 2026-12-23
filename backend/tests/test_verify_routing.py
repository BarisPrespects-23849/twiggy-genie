"""The live check of Phase 4E.4B: frozen, new wording, and unable to send more than was approved."""

import difflib
import json
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest

from app.genie.config import GenieSettings
from app.genie.llm import ProviderError, RateLimits
from app.genie.pacing import Attempt, Ledger
from scripts import bench_compare as bc
from scripts import bench_models as b4
from scripts import verify_routing as vr
from scripts.genie_eval import generalisation, holdout
from scripts.genie_eval.safeguards import UnsafeRun

CASES = vr.load_cases()  # raises if the frozen file was edited
LITE, OSS = vr.MODELS["gemini"], vr.MODELS["groq"]


def test_the_plan_is_the_approved_one():
    per = Counter(m for c in CASES["extraction"] for m in c["models"])
    # the conversation adds at most two requests to Gemini and three to Groq
    assert per["gemini"] + 2 == vr.BUDGET["google"][2] == 13 and per["groq"] + 3 == vr.BUDGET["groq"][2] == 9
    assert {p: before + more for p, (_, before, more) in vr.BUDGET.items()} == {"google": 127, "groq": 37}


def test_the_fresh_wording_is_new():
    seen = [c["utterance"] for c in json.loads(b4.CASES.read_text())["extraction"]]
    seen += [x[2] for x in generalisation._SET] + [x[2] for x in holdout._SET]
    seen += [c["utterance"] for c in bc.load_cases()["extraction"]]
    fresh = [c["utterance"] for c in CASES["extraction"] if c["id"].startswith("F")]
    fresh += [CASES["chat"][k] for k in ("order", "ambiguous_consent", "change")]
    assert len(fresh) == 11
    for new in fresh:
        closest = max(difflib.SequenceMatcher(None, new.lower(), old.lower()).ratio() for old in seen)
        assert closest < 0.75, new


@pytest.mark.parametrize("case", CASES["extraction"], ids=lambda c: c["id"])
def test_a_correct_answer_passes_and_an_empty_one_fails(case: dict[str, Any]):
    good = vr.score(vr.Intent.model_validate(case["ideal"]), case)
    assert good["raw"]["passed"] and good["genie"]["passed"], good
    empty = vr.score(vr.Intent(intent="checkout"), case)
    assert not empty["raw"]["passed"]


def test_each_provider_has_its_own_hard_cap():
    split = vr.SplitLedger({"google": Ledger(None, 2), "groq": Ledger(None, 1)})
    split.record(Attempt(0, LITE, "x", 1))
    split.record(Attempt(0, OSS, "x", 1))
    with pytest.raises(ProviderError, match="budget"):
        split.record(Attempt(0, OSS, "x", 1))
    split.record(Attempt(0, LITE, "x", 1))
    with pytest.raises(ProviderError, match="budget"):
        split.record(Attempt(0, LITE, "x", 1))
    assert len(split.attempts) == 3


def ledgers(folder: Any, google: int, groq: int) -> None:
    for name, model, n in (("eval-4e-ledger.json", LITE, google), ("groq-ledger.json", OSS, groq)):
        rows = [{"ts": 0.0, "model": model, "purpose": "x", "est_tokens": 1}] * n
        (folder / name).write_text(json.dumps({"attempts": rows}))


@pytest.mark.parametrize(("google", "groq"), [(115, 28), (114, 29), (113, 28), (127, 37)])
def test_a_live_run_starts_only_from_the_known_counts(google: int, groq: int, tmp_path: Any):
    ledgers(tmp_path, google, groq)
    with pytest.raises(UnsafeRun):
        vr.live_ledgers(tmp_path)


def test_the_live_caps_are_the_approved_ones(tmp_path: Any):
    ledgers(tmp_path, 114, 28)
    parts, locks = vr.live_ledgers(tmp_path)
    assert {p: x.remaining() for p, x in parts.items()} == {"google": 13, "groq": 9}
    for lock in locks:
        lock.close()


@pytest.mark.parametrize(
    ("argv", "says"),
    [([], "--approved"), (["--approved", "30"], "--approved"), (["--approved", "22"], "--out"),
     (["--approved", "22", "--out", "NEW"], "GROQ_API_KEY")],
)  # fmt: skip
def test_a_live_run_is_refused_unless_confirmed(
    argv: list[str], says: str, tmp_path: Any, monkeypatch: Any, capsys: Any
):
    s = GenieSettings(_env_file=None, gemini_api_key="g")  # type: ignore[call-arg]
    s.groq_api_key = None
    monkeypatch.setattr(vr, "get_genie_settings", lambda: s)
    for name in ("GeminiProvider", "GroqProvider"):
        monkeypatch.setattr(vr, name, lambda *a, **k: pytest.fail("a live provider was built"))
    argv = [str(tmp_path / "r.json") if x == "NEW" else x for x in argv]
    assert vr.main(["--live", *argv]) == 2 and says in capsys.readouterr().err


def test_other_limits_than_the_free_plan_stop_the_run():
    check = vr.limit_check(GenieSettings(_env_file=None))  # type: ignore[call-arg]
    seen = lambda **kw: SimpleNamespace(limits=RateLimits(**kw))  # noqa: E731
    assert check(seen(requests_day=100, tokens_minute=8000)) is None  # type: ignore[arg-type]
    assert "14400" in (check(seen(requests_day=14400)) or "")  # type: ignore[arg-type]


def test_a_simulated_outage_costs_no_request():
    rec = vr.Recorder(vr.dry_provider(CASES, "ideal"))
    parts = {"google": Ledger(None, 1), "groq": Ledger(None, 1)}
    client = vr.Client(rec, vr.SplitLedger(parts), vr.Telemetry(), None, paced=False)
    client.gemini_down = True
    with pytest.raises(ProviderError) as e:
        client.generate(bc.extraction_request(LITE, CASES["extraction"][0]), purpose="t")
    assert e.value.kind == "unavailable" and e.value.status == 503
    assert parts["google"].count() == 0 and [r["simulated"] for r in rec.rows] == [True]
    assert client.health.snapshot()[LITE]["outcomes"] == {"unavailable": 1}
