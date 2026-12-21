"""Phase 4B provider foundation: schema compaction, tool declarations, capability checks, pacing, budget,
retries and telemetry. Everything runs on the deterministic mock provider: no network, no keys."""

import ast
import json
import re
from pathlib import Path

import pytest
from google.genai import types

from app.core.config import BACKEND_DIR
from app.genie.client import LLMClient
from app.genie.extraction import INTENT_SCHEMA
from app.genie.llm import LLMRequest, LLMResponse, Message, ProviderError, ToolSpec, Usage
from app.genie.models import REGISTRY, CapabilityError, estimated_cost_usd, spec_for, validate
from app.genie.pacing import Attempt, Ledger, Pacer, estimate_tokens
from app.genie.providers.mock import ScriptedProvider
from app.genie.schema import KEEP, compact
from app.genie.telemetry import Telemetry
from app.genie.tools import NEVER_FOR_MODEL, PHASE_TOOLS, MissingTool, declarations

FIXTURE = BACKEND_DIR / "tests" / "fixtures" / "mcp_tools.json"
TOOLS = json.loads(FIXTURE.read_text())
LITE = "gemini-3.5-flash-lite"


def _keys(node, found=None):
    found = set() if found is None else found
    if isinstance(node, dict):
        for k, v in node.items():
            found.add(k)
            if k == "properties":
                for sub in v.values():
                    _keys(sub, found)
            else:
                _keys(v, found)
    elif isinstance(node, list):
        for v in node:
            _keys(v, found)
    return found


# ---------------------------------------------------------------- schemas and declarations


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t["name"])
def test_compacted_input_schema_keeps_meaning_and_drops_noise(tool):
    raw, small = tool["inputSchema"], compact(tool["inputSchema"])
    keys = _keys(small) - set(_property_names(small))
    assert keys <= KEEP, keys - KEEP
    assert "$ref" not in json.dumps(small) and "$defs" not in json.dumps(small)
    assert set(small.get("properties", {})) == set(raw.get("properties", {}))
    assert small.get("required", []) == raw.get("required", [])
    assert len(json.dumps(small)) <= len(json.dumps(raw))
    types.Schema.from_json_schema(
        json_schema=types.JSONSchema.model_validate(small), raise_error_on_unsupported_field=True
    )


def _property_names(node, names=None):
    names = [] if names is None else names
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "properties":
                names += list(v)
                for sub in v.values():
                    _property_names(sub, names)
            else:
                _property_names(v, names)
    return names


def test_compact_inlines_refs_and_collapses_optional():
    schema = {
        "type": "object",
        "title": "X",
        "properties": {
            "limits": {"anyOf": [{"$ref": "#/$defs/L"}, {"type": "null"}], "default": None},
            "q": {"type": ["string", "null"], "description": "  free\n   text "},
        },
        "$defs": {"L": {"type": "object", "properties": {"max_total": {"type": "integer", "minimum": 1}}}},
    }
    assert compact(schema) == {
        "type": "object",
        "properties": {
            "limits": {"type": "object", "properties": {"max_total": {"type": "integer", "minimum": 1}}},
            "q": {"type": "string", "description": "free text"},
        },
    }


def test_checkout_tracking_and_cancellation_are_never_offered_to_the_model():
    for phase in PHASE_TOOLS:
        names = {d.name for d in declarations(phase, TOOLS)}
        assert not names & NEVER_FOR_MODEL
        assert {"preview_order", "place_order"} <= {t["name"] for t in TOOLS}  # they exist on the server


def test_declarations_are_compact_and_carry_no_output_schemas():
    full = len(json.dumps(TOOLS, separators=(",", ":")))
    browse = declarations("browse", TOOLS)
    size = sum(len(json.dumps(d.__dict__, separators=(",", ":"))) for d in browse)
    assert "outputSchema" not in json.dumps([d.__dict__ for d in browse])
    assert size < 6_500 and size < full / 4, (size, full)


def test_a_missing_server_tool_fails_loudly():
    with pytest.raises(MissingTool):
        declarations("browse", [t for t in TOOLS if t["name"] != "get_menu"])


def test_intent_schema_is_valid_for_gemini_structured_output():
    types.Schema.from_json_schema(
        json_schema=types.JSONSchema.model_validate(INTENT_SCHEMA), raise_error_on_unsupported_field=True
    )


def test_tool_fixture_matches_the_live_server(app):
    """The fixture used by tests and the benchmark must be the server's real tools/list."""
    import asyncio

    from app.mcp.server import build_mcp_server

    live = [
        t.model_dump(mode="json", by_alias=True, exclude_none=True)
        for t in asyncio.run(build_mcp_server(app.state).list_tools())
    ]
    assert live == TOOLS, "regenerate tests/fixtures/mcp_tools.json (see README, Phase 4B)"


# ---------------------------------------------------------------- capabilities


def _req(model=LITE, **kw):
    return LLMRequest(model=model, messages=(Message("user", "hi"),), **kw)


def test_capability_checks_refuse_before_any_request_is_spent():
    tool = ToolSpec("t", "d", {"type": "object", "properties": {}})
    with pytest.raises(CapabilityError, match="structured output"):
        validate(_req("gemma-4-31b-it", response_schema=INTENT_SCHEMA))
    with pytest.raises(CapabilityError, match="thinking"):
        validate(_req("gemini-3.8-flash", thinking_level="minimal"))
    with pytest.raises(CapabilityError, match="thinking"):
        validate(_req(LITE, thinking_level="low"))  # levels undocumented for Flash-Lite: never sent
    with pytest.raises(CapabilityError, match="tools in one request"):
        validate(_req(LITE, tools=(tool,), response_schema=INTENT_SCHEMA))
    with pytest.raises(CapabilityError, match="registry"):
        validate(_req("gemini-unknown"))
    assert validate(_req("gemma-4-31b-it", tools=(tool,), thinking_level="minimal")).id == "gemma-4-31b-it"


def test_registry_holds_the_account_quotas_and_never_invents_a_price():
    assert (spec_for(LITE).quota.rpm, spec_for(LITE).quota.rpd) == (15, 500)
    assert spec_for("gemini-3.8-flash").quota.rpd == 20
    assert spec_for("gemma-4-31b-it").quota.tpm == 16_000
    assert spec_for("gemma-4-31b-it").price is None
    assert estimated_cost_usd(spec_for("gemma-4-31b-it"), 1000, 1000) is None
    assert estimated_cost_usd(spec_for("gemini-3.8-flash"), 1_000_000, 0) == pytest.approx(0.75)
    assert all(s.price is None or s.price.source in ("verbatim", "summary") for s in REGISTRY.values())


# ---------------------------------------------------------------- pacing, budget, retries


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0
        self.slept: list[float] = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def _client(script, *, budget=None, path=None, clock=None, max_wait=65.0, retries=2):
    clock = clock or FakeClock()
    ledger = Ledger(path, budget)
    pacer = Pacer(ledger, clock=clock, sleep=clock.sleep, max_wait_s=max_wait)
    provider = ScriptedProvider(script)
    return (
        LLMClient(provider, pacer, Telemetry(), max_retries=retries, backoff=lambda a: 1.0),
        provider,
        ledger,
        clock,
    )


def test_requests_per_minute_are_paced_not_rejected():
    client, provider, _, clock = _client(["ok"] * 6)
    model = "gemini-3.8-flash"  # 5 requests/minute
    for _ in range(6):
        client.generate(_req(model), purpose="t")
    assert len(provider.requests) == 6
    assert clock.slept and clock.slept[0] == pytest.approx(60.0)


def test_a_wait_beyond_the_bound_fails_gracefully_without_sending():
    client, provider, _, _ = _client(["ok"] * 6, max_wait=5.0)
    for _ in range(5):
        client.generate(_req("gemini-3.8-flash"), purpose="t")
    with pytest.raises(ProviderError) as e:
        client.generate(_req("gemini-3.8-flash"), purpose="t")
    assert e.value.kind == "rate_limited" and len(provider.requests) == 5


def test_daily_quota_is_never_exceeded():
    clock = FakeClock()
    ledger = Ledger(None)
    ledger.attempts = [Attempt(clock() - 3600, "gemini-3.8-flash", "old", 10) for _ in range(20)]
    pacer = Pacer(ledger, clock=clock, sleep=clock.sleep)
    provider = ScriptedProvider(["ok"])
    with pytest.raises(ProviderError) as e:
        LLMClient(provider, pacer, Telemetry()).generate(_req("gemini-3.8-flash"), purpose="t")
    assert e.value.kind == "quota_exhausted" and provider.requests == []


def test_tokens_per_minute_quota_paces_large_requests():
    clock = FakeClock()
    client, provider, _, _ = _client(["ok"] * 3, clock=clock)
    big = LLMRequest(
        model="gemma-4-31b-it", messages=(Message("user", "x" * 27_000),)
    )  # ~9K tokens of 16K TPM
    client.generate(big, purpose="t")
    client.generate(big, purpose="t")
    assert clock.slept == [pytest.approx(60.0)]
    too_big = LLMRequest(model="gemma-4-31b-it", messages=(Message("user", "x" * 60_000),))
    with pytest.raises(ProviderError) as e:
        client.generate(too_big, purpose="t")
    assert e.value.kind == "capability" and len(provider.requests) == 2


def test_the_budget_counts_retries_and_survives_a_restart(tmp_path: Path):
    path = tmp_path / "ledger.json"
    flaky = [ProviderError("unavailable", "503", status=503), "ok", "ok"]
    client, provider, ledger, _ = _client(flaky, budget=3, path=path)
    client.generate(_req(), purpose="a")  # 2 attempts
    assert ledger.count() == 2
    again, provider2, ledger2, _ = _client(["ok", "ok"], budget=3, path=path)
    assert ledger2.count() == 2 and ledger2.remaining() == 1
    again.generate(_req(), purpose="b")
    with pytest.raises(ProviderError) as e:
        again.generate(_req(), purpose="c")
    assert e.value.kind == "quota_exhausted" and len(provider2.requests) == 1


def test_retries_are_bounded_and_honour_retry_after():
    errs = [ProviderError("rate_limited", "429", retry_after=7.0)] * 3
    client, provider, _, clock = _client(errs)
    with pytest.raises(ProviderError) as e:
        client.generate(_req(), purpose="t")
    assert e.value.kind == "rate_limited" and len(provider.requests) == 3
    assert clock.slept == [7.0, 7.0]


@pytest.mark.parametrize("kind", ["auth", "invalid_request", "quota_exhausted", "blocked"])
def test_permanent_errors_are_not_retried(kind):
    client, provider, _, _ = _client([ProviderError(kind, "x")])
    with pytest.raises(ProviderError):
        client.generate(_req(), purpose="t")
    assert len(provider.requests) == 1


def test_telemetry_records_tokens_latency_and_cost_but_no_content():
    resp = LLMResponse(
        model="gemini-3.8-flash", text="SECRET-REPLY", usage=Usage(1000, 200, 300), latency_ms=12.3
    )
    client, _, _, _ = _client([ProviderError("unavailable", "x", status=503), resp])
    client.generate(_req("gemini-3.8-flash", system="SECRET-PROMPT"), purpose="extract")
    failed, ok = client.telemetry.records
    assert (failed.outcome, failed.http_status, failed.attempt) == ("unavailable", 503, 0)
    assert (ok.outcome, ok.input_tokens, ok.output_tokens, ok.thinking_tokens) == ("ok", 1000, 200, 300)
    assert ok.est_cost_usd_if_paid == pytest.approx((1000 * 0.75 + 500 * 3.75) / 1e6)
    assert "SECRET" not in json.dumps([r.__dict__ for r in client.telemetry.records])


def test_token_estimate_counts_tools_and_schemas():
    base = estimate_tokens(_req())
    with_tools = estimate_tokens(_req(tools=declarations("browse", TOOLS)))
    assert with_tools > base + 1500


# ---------------------------------------------------------------- architecture


def test_genie_never_imports_the_commerce_internals():
    """Genie must reach the commerce system through MCP only, like any external agent."""
    forbidden = re.compile(r"^app\.(services|models|api|mcp|domain|seed)(\.|$)")
    for path in (BACKEND_DIR / "app" / "genie").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                assert not forbidden.match(name), f"{path.name} imports {name}"


def test_gemini3_refuses_a_function_call_without_its_signature():
    """Run 2 spent two requests on a hand-written prior call; this check now costs nothing."""
    from app.genie.llm import LLMRequest, Message, ToolCall
    from app.genie.models import CapabilityError, validate

    def req(model, signature):
        call = ToolCall("search_restaurants", {"query": "x"}, signature=signature)
        msgs = (Message("user", "hi"), Message("model", tool_calls=(call,)),
                Message("tool", tool_name="search_restaurants", tool_result={}))  # fmt: skip
        return LLMRequest(model=model, messages=msgs)

    for model in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.6-flash"):
        with pytest.raises(CapabilityError, match="signature"):
            validate(req(model, None))
        validate(req(model, b"sig"))
    validate(req("gemma-4-31b-it", None))  # not documented for Gemma: not enforced
