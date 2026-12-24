"""Who may use how much of the models' daily limits (app/genie/pacing.py, docs/model-budget.md).

The real pacer, client, circuits and router, with scripted models and a clock the test moves. No network, no
database. What a person sees when a limit is reached is in test_model_budget_turns.py.
"""

import json
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.chat import factory
from app.genie.client import LLMClient
from app.genie.config import GenieSettings
from app.genie.deadline import Deadline
from app.genie.health import ModelHealth
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError
from app.genie.models import GOOGLE_DAY, REGISTRY, Quota, spec_for
from app.genie.pacing import Attempt, Ledger, Pacer, Shares, day_start
from app.genie.providers.dispatch import ByModel
from app.genie.providers.groq import GroqProvider
from app.genie.providers.mock import ScriptedProvider
from app.genie.telemetry import Telemetry
from tests.test_genie_routing import GOOD, LITE, OLD, OSS, World, anyio_backend, error  # noqa: F401

FREE = Quota(10**6, 10**9, 10**6)
NOON = datetime(2026, 12, 24, 20, tzinfo=UTC).timestamp()  # 12:00 in California


class Clock:
    def __init__(self, now: float = NOON) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def ask(model: str = LITE, user: str | None = "asha", **kw: Any) -> LLMRequest:
    return LLMRequest(model, (Message("user", "hi"),), user=user, **kw)


def pacer(clock: Clock | None = None, *, shares: Shares | None = None, **quotas: Quota) -> Pacer:
    clock = clock or Clock()
    names = {"lite": LITE, "old": OLD, "oss": OSS}
    given = {names[k]: v for k, v in quotas.items()}
    return Pacer(
        Ledger(None, None), clock=clock, sleep=clock.sleep, max_wait_s=5.0,
        quotas=dict.fromkeys(REGISTRY, FREE) | given, shares=shares or Shares(),
    )  # fmt: skip


def client(p: Pacer, script: Any, **kw: Any) -> LLMClient:
    return LLMClient(ScriptedProvider(script), p, Telemetry(), **{"max_retries": 0, **kw})


def use(
    p: Pacer, n: int, model: str = LITE, user: str = "asha", *, ago_s: float = 120, est: int = 10
) -> None:
    """Requests sent earlier today."""
    p.ledger.attempts += [Attempt(p.clock() - ago_s, model, "t", est, user) for _ in range(n)]


def why(p: Pacer, model: str = LITE, user: str | None = "asha") -> str | None:
    """Why a request is not sent, or None after sending it."""
    try:
        p.acquire(spec_for(model), ask(model, user), "t")
    except ProviderError as err:
        return err.kind
    return None


# ---------------------------------------------------------------- one person


def test_a_person_has_150_requests_a_day_over_all_models() -> None:
    p = pacer()
    for i in range(150):
        assert why(p, (LITE, OLD, OSS)[i % 3]) is None
    assert {why(p, m) for m in (LITE, OLD, OSS)} == {"personal_limit"}
    assert p.ledger.count() == 150  # a refusal is not counted
    assert why(p, user="bela") is None


def test_the_limit_can_be_changed_or_turned_off() -> None:
    assert [why(q := pacer(shares=Shares(per_user=2))), why(q), why(q)] == [None, None, "personal_limit"]
    p = pacer(shares=Shares(per_user=None))
    use(p, 1000)
    assert why(p) is None


def test_a_request_of_no_person_is_not_divided() -> None:
    """Benchmarks and evaluation runs: only the account's limits apply."""
    p = pacer(lite=Quota(1000, 10**9, 500))
    use(p, 499, user="asha")
    assert why(p, user=None) is None and why(p, user=None) == "quota_exhausted"


# ---------------------------------------------------------------- what counts


def test_retries_and_fallbacks_count() -> None:
    p, clock = pacer(), Clock()
    c = client(p, [error("unavailable"), error("unavailable"), "ok"], max_retries=1, backoff=lambda _: 0.0)
    with pytest.raises(ProviderError):
        c.generate(ask(), purpose="t")
    c.generate(ask(OSS), purpose="t")
    assert [(a.model, a.user) for a in p.ledger.attempts] == [(LITE, "asha")] * 2 + [(OSS, "asha")]
    assert clock.now == NOON


def test_an_answer_that_comes_too_late_or_that_nobody_wants_was_still_a_request() -> None:
    p = pacer()
    for call_off in (False, True):
        clock = Clock()
        deadline = Deadline(5, clock=clock)

        def answer(request: LLMRequest, clock: Clock = clock, off: bool = call_off) -> LLMResponse:
            request.deadline.cancel() if off else clock.sleep(6)
            return LLMResponse(request.model, text="ok")

        with pytest.raises(ProviderError) as e:
            client(p, answer).generate(ask(deadline=deadline), purpose="t")
        assert e.value.kind == ("cancelled" if call_off else "late")
    assert p.ledger.count() == 2


def test_what_never_left_this_machine_costs_nobody_anything() -> None:
    p = pacer(shares=Shares(per_user=1), oss=Quota(1, 10**9, 100))
    # no provider for the model; a conversation Groq's format cannot express; a deadline that had passed
    no_groq = LLMClient(ByModel({}), p, Telemetry(), max_retries=0)
    broken = LLMClient(GroqProvider("not-a-key"), p, Telemetry(), max_retries=0)
    stray = LLMRequest(OSS, (Message("tool", tool_name="get_menu", tool_result={}),), user="asha")
    over = Deadline(5)
    over.cancel()
    for c, request in ((no_groq, ask(OSS)), (broken, stray), (client(p, ["ok"]), ask(deadline=over))):
        with pytest.raises(ProviderError):
            c.generate(request, purpose="t")
        assert p.ledger.count() == 0
    # no free slot within the time allowed
    assert why(p, OSS, "bela") is None and why(p, OSS, "asha") == "rate_limited"
    assert why(p, LITE, "asha") is None  # the one request asha has is still there


def test_a_connection_that_fails_counts() -> None:
    """It may have reached the provider, so it is never given back."""
    p = pacer()
    with pytest.raises(ProviderError):
        client(p, [error("unavailable")]).generate(ask(), purpose="t")
    assert p.ledger.count() == 1


@pytest.mark.anyio
async def test_both_requests_of_a_race_count() -> None:
    w = World({LITE: (12, GOOD), OSS: (1, GOOD)})
    w.pacer.shares = Shares()
    r = await read(w, "asha")
    assert r.model == OSS and [(a.model, a.user) for a in w.pacer.ledger.attempts] == [
        (LITE, "asha"), (OSS, "asha")]  # fmt: skip


# ---------------------------------------------------------------- the part kept for others


def test_the_last_30_percent_of_a_models_day_is_for_people_who_used_little() -> None:
    p = pacer(lite=spec_for(LITE).quota)
    use(p, 30, OSS, "heavy")
    use(p, 29, OSS, "light")
    use(p, 349, LITE, "others")
    assert why(p, user="heavy") is None  # the 350th
    p.clock.now += 60
    assert why(p, user="heavy") == "reserved"
    assert why(p, user="light") is None and why(p, user="new") is None
    assert why(p, user="light") == "reserved"  # that was the 30th
    use(p, 148, LITE, "others")
    assert why(p, user="new") == "quota_exhausted" == why(p, user="heavy")  # nothing left to keep


def test_each_model_has_a_reserve_of_its_own() -> None:
    p = pacer(lite=spec_for(LITE).quota, old=spec_for(OLD).quota)
    use(p, 350, LITE, "others")
    use(p, 40, OSS, "heavy")
    assert why(p, LITE, "heavy") == "reserved" and why(p, OLD, "heavy") is None


def test_the_reserve_also_holds_for_tokens_a_day() -> None:
    """Groq's tokens run out before its requests do: a reserve of requests alone would keep nothing."""
    p = pacer(oss=spec_for(OSS).quota)
    use(p, 40, LITE, "heavy")
    use(p, 50, OSS, "others", est=2780)  # 139,000 of 200,000 tokens, 50 of 100 requests
    big = {"max_output_tokens": 1500}  # with 400 to think
    with pytest.raises(ProviderError) as e:
        p.acquire(spec_for(OSS), ask(OSS, "heavy", **big), "t")
    assert e.value.kind == "reserved"
    p.acquire(spec_for(OSS), ask(OSS, "new", **big), "t")


def test_the_providers_pace_is_unchanged() -> None:
    p = pacer(lite=Quota(2, 10**9, 500))
    assert [why(p, user=u) for u in "abc"] == [None, None, "rate_limited"]


# ---------------------------------------------------------------- many at once


@pytest.mark.parametrize(("before", "users", "quota", "sent", "refused"), [
    (147, 1, 10**6, 3, "personal_limit"),  # 40 requests of one person, 3 left
    (0, 40, 5, 5, "quota_exhausted"),  # 40 people, 5 left in the model's day
])  # fmt: skip
def test_requests_at_the_same_moment_never_pass_a_limit(
    before: int, users: int, quota: int, sent: int, refused: str
) -> None:
    p = pacer(lite=Quota(10**6, 10**9, quota))
    use(p, before, OSS, "u0")
    start = threading.Barrier(40)
    provider = ScriptedProvider(lambda r: "ok")
    c = LLMClient(provider, p, Telemetry(), max_retries=0)

    def one(i: int) -> str:
        start.wait()
        try:
            c.generate(ask(user=f"u{i % users}"), purpose="t")
        except ProviderError as err:
            return err.kind
        return "sent"

    with ThreadPoolExecutor(40) as pool:
        assert Counter(pool.map(one, range(40))) == {"sent": sent, refused: 40 - sent}
    assert len(provider.requests) == sent


def test_heavy_users_at_the_same_moment_leave_the_reserve_alone() -> None:
    p = pacer(lite=Quota(10**6, 10**9, 100))
    for u in range(40):
        use(p, 30, OSS, f"u{u}")
    use(p, 65, LITE, "others")
    start = threading.Barrier(40)

    def one(i: int) -> str | None:
        start.wait()
        return why(p, user=f"u{i}")

    with ThreadPoolExecutor(40) as pool:
        assert Counter(pool.map(one, range(40))) == {None: 5, "reserved": 35}
    assert [why(p, user=f"new{i}") for i in range(31)] == [None] * 30 + ["quota_exhausted"]


# ---------------------------------------------------------------- a new day


def test_googles_day_and_a_persons_day_start_at_midnight_in_california() -> None:
    clock = Clock(datetime(2026, 12, 25, 7, 58, tzinfo=UTC).timestamp())  # 23:58 there, 13:28 in India
    p = pacer(clock, lite=Quota(1000, 10**9, 500, resets=GOOGLE_DAY))
    use(p, 150, LITE, "asha")
    use(p, 350, LITE, "bela")
    assert why(p) == "personal_limit" and why(p, user="new") == "quota_exhausted"
    assert p.next_day() == datetime(2026, 12, 25, 8, tzinfo=UTC).timestamp()
    clock.now = p.next_day() - 1
    assert why(p) == "personal_limit"
    clock.now += 1
    assert why(p) is None and why(p, user="new") is None


def test_groqs_day_is_the_last_24_hours() -> None:
    """Groq does not say when its day starts, so nothing comes back at a midnight we made up."""
    clock = Clock(datetime(2026, 12, 25, 7, 58, tzinfo=UTC).timestamp())
    p = pacer(clock, oss=Quota(1000, 10**9, 100))
    use(p, 100, OSS, "others", ago_s=0)
    clock.now = p.next_day() + 3600
    assert why(p, OSS) == "quota_exhausted"
    clock.now += 86_400
    assert why(p, OSS) is None


@pytest.mark.parametrize(("noon", "hours"), [((2026, 11, 1), 25), ((2027, 3, 14), 23), ((2026, 12, 24), 24)])
def test_days_on_which_the_clocks_change(noon: tuple[int, int, int], hours: int) -> None:
    clock = Clock(datetime(*noon, 20, tzinfo=UTC).timestamp())
    p = pacer(clock)
    start = day_start(clock.now, "America/Los_Angeles")
    assert p.next_day() - start == hours * 3600
    p.ledger.attempts = [Attempt(start, LITE, "t", 1, "asha") for _ in range(149)]
    clock.now = p.next_day() - 1  # up to 25 hours later: nothing of today was forgotten
    assert why(p) is None and why(p) == "personal_limit"


# ---------------------------------------------------------------- a restart


def test_after_a_restart_the_provider_s_own_limit_still_holds() -> None:
    """The counts live in this process. They start at zero, and the provider then says what it knows."""
    old = pacer()
    use(old, 150)
    assert why(old) == "personal_limit"
    p, t = pacer(), Clock()
    assert why(p) is None
    c = client(p, [error("quota_exhausted", status=429), "ok"], health=ModelHealth(clock=t))
    with pytest.raises(ProviderError):
        c.generate(ask(), purpose="t")
    assert not c.health.usable(LITE) and c.health.used_up(LITE)
    t.sleep(3601)  # one request an hour later finds out whether there is more
    assert c.health.usable(LITE) and not c.health.usable(LITE)
    c.generate(ask(), purpose="t")
    assert c.health.usable(LITE) and not c.health.used_up(LITE)


# ---------------------------------------------------------------- the router


async def read(w: World, user: str) -> Any:
    return await w.router.read(
        lambda m: LLMRequest(m, (Message("user", "hi"),), max_output_tokens=600, user=user),
        w.accept, purpose="t", budget=4,
    )  # fmt: skip


@pytest.mark.anyio
async def test_a_person_at_the_limit_is_told_at_once_and_nothing_is_sent() -> None:
    w = World({m: (1, GOOD) for m in (LITE, OSS, OLD)})
    w.pacer.shares = Shares(per_user=1)
    assert (await read(w, "asha")).model == LITE
    r = await read(w, "asha")
    assert (r.value, r.ms) == (None, 0) and set(r.skipped.values()) == {"personal_limit"}
    assert (await read(w, "bela")).model == LITE and w.order == [LITE, LITE]


@pytest.mark.anyio
async def test_a_model_kept_for_others_hands_over_to_the_next_one() -> None:
    w = World({m: (1, GOOD) for m in (LITE, OSS, OLD)}, quotas={LITE: Quota(1000, 10**9, 10)})
    w.pacer.shares = Shares(light_below=1)
    w.pacer.ledger.attempts = [Attempt(0.0, LITE, "t", 1, "asha") for _ in range(7)]
    assert (await read(w, "asha")).model == OSS and (await read(w, "bela")).model == LITE


@pytest.mark.anyio
async def test_the_second_request_of_a_race_is_not_sent_past_the_limit() -> None:
    w = World({LITE: (12, GOOD), OSS: (1, GOOD)})
    w.pacer.shares = Shares(per_user=1)
    r = await read(w, "asha")
    assert (r.model, r.ms) == (LITE, 12_000) and w.order == [LITE]


# ---------------------------------------------------------------- settings


def settings(**env: Any) -> GenieSettings:
    return GenieSettings(_env_file=None, **env)  # type: ignore[call-arg]


def test_the_defaults_are_the_agreed_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(factory, "get_genie_settings", lambda: settings(gemini_api_key="not-a-key"))
    genie = factory.build_genie(SimpleNamespace(genie_llm_enabled=True))  # type: ignore[arg-type]
    p = genie.llm.pacer
    assert p.shares == Shares(per_user=150, reserve=0.30, light_below=30)
    assert p.quotas[LITE] == p.quotas[OLD] == Quota(15, 250_000, 500, resets="America/Los_Angeles")
    assert p.quotas[OSS] == Quota(10, 8_000, 100, 200_000, counts_output=True)


def test_every_limit_is_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "GENIE_USER_DAILY_REQUESTS": "0", "GENIE_RESERVE_SHARE": "0.5", "GENIE_RESERVE_FOR_BELOW": "10",
        "GROQ_RPD": "50", "GENIE_MODEL_LIMITS": json.dumps({LITE: {"rpd": 400, "rpm": 5}, OSS: {"tpd": 9}}),
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    s = settings()
    assert s.shares() == Shares(per_user=None, reserve=0.5, light_below=10)
    q = s.quotas()
    assert (q[LITE].rpm, q[LITE].tpm, q[LITE].rpd) == (5, 250_000, 400) and q[LITE].resets
    assert (q[OSS].rpd, q[OSS].tpd, q[OSS].counts_output) == (50, 9, True) and q[OLD].rpd == 500


@pytest.mark.parametrize("limits", ['{"gemini-9": {"rpd": 77123}}', f'{{"{LITE}": {{"rdp": 77123}}}}',
                                    f'{{"{LITE}": {{"rpd": 0}}}}'])  # fmt: skip
def test_a_typing_mistake_in_the_limits_stops_the_start(monkeypatch: pytest.MonkeyPatch, limits: str) -> None:
    monkeypatch.setenv("GENIE_MODEL_LIMITS", limits)
    with pytest.raises(ValidationError) as e:
        settings()
    assert "genie_model_limits" in str(e.value) and "77123" not in str(e.value)
