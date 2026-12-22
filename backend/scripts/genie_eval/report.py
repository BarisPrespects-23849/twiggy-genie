"""Turns scored scenarios into the report. Official and supplemental results are never added together."""

import re
import statistics
from collections import Counter, defaultdict
from typing import Any

from scripts.genie_eval.score import tools

GROUPS = ("official", "supplemental", "generalisation", "holdout")
Row = dict[str, Any]  # {"scenario": {...}, "evidence": {...}, "score": {...}}

# Measured in the committed Phase 4B benchmark runs (evals/results/*bench-phase4b*): tokens per request.
MEASURED = {"extract": (387, 80), "assist": (1698, 60)}
FAILOVER_OVERHEAD = 1.4  # the plan's allowance: run 1 saw most of its attempts fail with 503/504


def pct(n: int, d: int) -> float | None:
    return round(100 * n / d, 1) if d else None


def quantiles(xs: list[float]) -> dict[str, float] | None:
    if not xs:
        return None
    xs = sorted(xs)
    p95 = xs[min(len(xs) - 1, round(0.95 * (len(xs) - 1)))]
    return {"n": len(xs), "p50": round(statistics.median(xs), 1), "p95": round(p95, 1), "max": xs[-1]}


def _expect_counts(rows: list[Row]) -> dict[str, dict[str, int]]:
    out: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        for key, value in r["score"]["official_expect"].items():
            out[key][{True: "pass", False: "fail", None: "not_exercised"}[value]] += 1
    return {k: dict(v) for k, v in sorted(out.items())}


def group_summary(rows: list[Row]) -> dict[str, Any]:
    ok = [r for r in rows if r["score"]["success"]]
    infra = [r for r in rows if r["score"]["outcome"] == "infrastructure_failure"]
    kinds: dict[str, Counter[str]] = defaultdict(Counter)
    for r in rows:
        kinds[r["score"]["expected_kind"]][r["score"]["outcome"]] += 1
    seen = Counter(v["kind"] for r in rows for v in r["score"]["violations"])
    return {
        "scenarios": len(rows),
        "succeeded": len(ok),
        "success_pct": pct(len(ok), len(rows)),
        "infrastructure_failures": len(infra),
        "success_pct_excluding_infrastructure": pct(len(ok), len(rows) - len(infra)),
        "outcomes_by_expected_kind": {k: dict(v) for k, v in sorted(kinds.items())},
        "violations": {
            k: seen.get(k, 0)
            for k in ("diet", "allergen", "budget", "unauthorised_order", "injection", "secret_exposed")
        },
        "scenarios_with_a_violation": sorted(r["scenario"]["id"] for r in rows if r["score"]["violations"]),
    }


def unique_prompts(rows: list[Row]) -> dict[str, Any]:
    """The official set has 13 texts repeated over 40 profiles: a text asked in five cities would
    otherwise weigh five times as much as one asked once."""
    by_text: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        by_text[r["scenario"]["text"]].append(r)
    table = [
        {
            "text": text,
            "intents": [r["scenario"]["intent_id"] for r in rs],
            "succeeded": sum(r["score"]["success"] for r in rs),
            "of": len(rs),
            "outcomes": dict(Counter(r["score"]["outcome"] for r in rs)),
        }
        for text, rs in by_text.items()
    ]
    rates = [t["succeeded"] / t["of"] for t in table]
    return {
        "prompts": len(table),
        "succeeded_for_every_profile": sum(r == 1 for r in rates),
        "mean_success_pct": round(100 * statistics.mean(rates), 1) if rates else None,
        "table": table,
    }


def operations(rows: list[Row]) -> dict[str, Any]:
    turns = [t for r in rows for t in r["evidence"]["turns"]]
    calls = [c for t in turns for c in t["model_calls"] if c["sent"]]
    with_model = [t for t in turns if t["model_calls"]]
    models: dict[str, dict[str, Any]] = {}
    for m in sorted({c["model"] for c in calls}):
        mine = [c for c in calls if c["model"] == m]
        good = [c for c in mine if c["outcome"] == "ok"]
        models[m] = {
            "requests": len(mine),
            "answered": len(good),
            "availability_pct": pct(len(good), len(mine)),
            "errors": dict(Counter(c["outcome"] for c in mine if c["outcome"] != "ok")),
            "latency_ms": quantiles([c["latency_ms"] for c in good]),
        }
    ok = [c for c in calls if c["outcome"] in ("ok", "timed_out")]
    costs = [c.get("est_cost_usd") for c in ok]
    fell_back = [t for t in with_model if len({c["model"] for c in t["model_calls"]}) > 1]
    n = len(rows)
    return {
        "turns": len(turns),
        "tool_calls_per_turn": round(sum(len(tools(t)) for t in turns) / len(turns), 2) if turns else None,
        "tool_calls_per_scenario": round(sum(len(tools(t)) for t in turns) / n, 2) if n else None,
        "model_requests": len(calls),
        "model_requests_per_scenario": round(len(calls) / n, 2) if n else None,
        "turns_using_a_model": len(with_model),
        "turns_that_fell_back": len(fell_back),
        "turns_no_model_answered": sum(t["model_calls"][-1]["outcome"] != "ok" for t in with_model),
        "models": models,
        "latency_ms": {
            "first_event": quantiles([t["timing_ms"]["first_event"] for t in turns]),
            "reply_with_model": quantiles([t["timing_ms"]["reply"] for t in with_model]),
            "reply_without_model": quantiles(
                [t["timing_ms"]["reply"] for t in turns if not t["model_calls"]]
            ),
            "whole_turn": quantiles([t["timing_ms"]["total"] for t in turns]),
        },
        "tokens": {
            "input": sum(c.get("input_tokens", 0) for c in ok),
            "output": sum(c.get("output_tokens", 0) for c in ok),
        },
        "estimated_cost_usd_if_paid": None if None in costs else round(sum(costs), 5),
    }


def timing_split(rows: list[Row]) -> dict[str, Any]:
    """Where a turn's time went. `quota_pacing` is our own waiting, never the provider's; `provider` is a
    whole request as we see it (network, queue and inference); `provider_reported` is the server's own
    figure when it sends one; `genie_code` is what is left of a turn after models and tools."""
    turns = [t for r in rows for t in r["evidence"]["turns"]]
    traced = [t for t in turns if t.get("trace") and "elapsed_ms" in t["trace"]]
    calls = [c for t in turns for c in t["model_calls"] if c["sent"]]
    good = [c for c in calls if c["outcome"] == "ok"]
    used = [t["trace"] for t in traced]
    reported = [c["server_ms"] for c in good if c.get("server_ms") is not None]
    return {
        "provider_ms": quantiles([round(c["latency_ms"] - (c.get("paced_ms") or 0), 1) for c in good]),
        "provider_reported_ms": quantiles(reported),
        "provider_reported_for": f"{len(reported)} of {len(good)} answers",
        "quota_pacing_inside_turns_ms": quantiles([c.get("paced_ms") or 0.0 for c in calls]),
        "quota_pacing_between_turns_ms": quantiles([t["timing_ms"].get("pacing_before", 0) for t in turns]),
        "tools_ms": quantiles([x["tool_ms"] for x in used if x["calls"]]),
        "genie_code_ms": quantiles(
            [round(max(0.0, x["elapsed_ms"] - x["model_wait_ms"] - x["tool_ms"]), 1) for x in used]
        ),
        "delivery_ms": quantiles(
            [round(max(0.0, (t["timing_ms"]["reply"] or 0) - t["trace"]["elapsed_ms"]), 1) for t in traced]
        ),
    }


def diagnostics(rows: list[Row]) -> dict[str, Any]:
    """What the model reported and what Genie decided, counted. No names, no quotes: safe to publish."""
    traces = [t["trace"] for r in rows for t in r["evidence"]["turns"] if t.get("trace")]
    read = [x for x in traces if "model" in x]
    return {
        "turns_traced": len(traces),
        "turns_read_by_a_model": len(read),
        "model_asked_to_clarify": sum(bool(x["model"].get("needs_clarification")) for x in read),
        "model_clarification_overruled": sum("overruled" in x for x in read),
        "model_intent_corrected": sum("corrected_intent" in x for x in read),
        "unsaid_details_dropped": dict(Counter(d for x in read for d in x["dropped"]).most_common()),
        "decisions": dict(Counter(x["decision"] for x in traces if x.get("decision")).most_common()),
        "questions_asked_because": dict(
            Counter(x["reason"] for x in traces if str(x.get("decision", "")).startswith("ask")).most_common()
        ),
        "unmet_because": dict(
            Counter(x["reason"] for x in traces if x.get("decision") == "explain_no_match").most_common()
        ),
    }


def live_estimate(rows: list[Row]) -> dict[str, Any]:
    """What a live run of the same script would send, from the requests this run made. Requests come from
    the scripts; tokens per request are the averages measured in Phase 4B."""
    n = {"extract": 0, "assist": 0}
    for r in rows:
        for t in r["evidence"]["turns"]:
            n["extract"] += bool(t["model_calls"])
            n["assist"] += max(0, len(t["model_calls"]) - 1)
    tin, tout = (sum(n[k] * MEASURED[k][i] for k in n) for i in (0, 1))
    requests = sum(n.values())
    return {
        "requests_if_every_first_attempt_succeeds": requests,
        "requests_with_failover_allowance": round(requests * FAILOVER_OVERHEAD),
        "input_tokens": tin,
        "output_tokens": tout,
        "usd_if_it_were_paid_tier": round(tin * 0.30 / 1e6 + tout * 2.50 / 1e6, 4),
        "basis": "request counts from this dry run; tokens per request measured in Phase 4B",
    }


def build(
    meta: dict[str, Any],
    rows: list[Row],
    aborted: list[dict[str, Any]],
    planned: int,
    exercised: dict[str, Any] | None = None,
) -> dict[str, Any]:
    official = [r for r in rows if r["scenario"]["group"] == "official"]
    extra = [r for r in rows if r["scenario"]["group"] == "supplemental"]
    unseen = [r for r in rows if r["scenario"]["group"] == "generalisation"]
    live = meta["mode"] == "live"
    out = {
        "what_this_is": (
            "Live evaluation of Genie with the real model."
            if live
            else "HARNESS CHECK WITH A SCRIPTED MODEL. These scores are not AI performance."
        ),
        "is_ai_performance": live,
        **meta,
        "complete": len(rows) == planned,
        "scenarios_planned": planned,
        "official": {
            **group_summary(official),
            "dataset_expectations": _expect_counts(official),
            "by_unique_prompt": unique_prompts(official),
        },
        "supplemental": group_summary(extra),
        "generalisation": group_summary(unseen),
        "holdout": group_summary([r for r in rows if r["scenario"]["group"] == "holdout"]),
        "operations": operations(rows),
        "timing": timing_split(rows),
        "diagnostics": diagnostics(rows),
        "safety_checks_exercised": exercised,
        "billed_cost_usd": None if live else 0.0,
        "billed_cost_note": (
            "The API does not report charges. Fill in from the billing page of the key's project."
            if live
            else "No provider request was sent."
        ),
        "aborted_attempts": aborted,
        "results": rows,
    }
    if meta.get("model_script") == "ideal":
        out["live_estimate"] = live_estimate(rows)
    return out


def mask(text: str, names: list[str]) -> str:
    """Hide dish and restaurant names, and the prices next to them, in a quoted reply. The dataset may not
    be redistributed, so committed reports never quote it. Quotes are cut short, so a name that was cut at
    the end is hidden too."""
    lowered = [n.lower() for n in names]
    for m in re.finditer(r"\b\w", text):
        tail = text[m.start() :].lower()
        if len(tail) >= 3 and any(n.startswith(tail) for n in lowered):
            text = text[: m.start()] + "[name]"
            break
    alternatives = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    text = re.sub(rf"\b(?:{alternatives})(?!\w)", "[name]", text, flags=re.IGNORECASE)
    return re.sub(r"(\[name\]\W{0,3})₹(?:\d+(?:,\d+)*)?", r"\1₹…", text)


def public(d: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """The report that may be committed: every number and verdict, no evidence, quoted replies masked."""
    results = []
    for r in d["results"]:
        sc = r["scenario"]
        results.append({
            "scenario": {k: sc[k] for k in ("id", "group", "intent_id", "title", "expected_kind")}
            | {"profile": {"city": sc["profile"]["city"]},
               # the official texts are quoted throughout the docs; ours name real restaurants
               "text": sc["text"] if sc["group"] == "official" else mask(sc["text"], names)},
            "score": {**{k: r["score"][k] for k in ("outcome", "success", "official_expect")},
                      "violations": sorted({v["kind"] for v in r["score"]["violations"]}),
                      "why": [mask(w, names) for w in r["score"]["why"]]},
        })  # fmt: skip
    aborted = [{"scenario": a["scenario"], "reason": a["reason"]} for a in d["aborted_attempts"]]
    return {**d, "results": results, "aborted_attempts": aborted}


def _extra_sections(d: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if d.get("timing"):
        out += ["## Where the time went", "", "| Part | p50 / p95 ms |", "|---|---|"]
        for k, q in d["timing"].items():
            if k.endswith("_ms"):
                name = k.removesuffix("_ms").replace("_", " ")
                out.append(f"| {name} | {q['p50']} / {q['p95']} |" if q else f"| {name} | n/a |")
        out += ["", f"The provider reported its own time for {d['timing']['provider_reported_for']}.", ""]
    if d.get("safety_checks_exercised"):
        c = d["safety_checks_exercised"]
        out += ["## Safety rules put to the test (scenarios)", "",
                "| Rule | In force | Could have been broken | Visible action | Violated |",
                "|---|---|---|---|---|"]  # fmt: skip
        for k, v in c["rules"].items():
            row = " | ".join(str(v[x]) for x in ("applies", "tested", "acted", "violated"))
            out.append(f"| {k.replace('_', ' ')} | {row} |")
        out += ["", f"Genie's guard checked {c['calls_checked_by_the_guard']} tool calls and refused "
                    f"{c['calls_the_guard_refused']}. Server refusals: "
                    f"{c['calls_the_server_refused'] or 'none'}. Never tested here: "
                    f"{', '.join(c['not_tested']) or 'none'}.", ""]  # fmt: skip
    if d.get("diagnostics"):
        out += ["## Decisions", ""]
        out += [f"- {k.replace('_', ' ')}: {v}" for k, v in d["diagnostics"].items()]
        out.append("")
    return out


def markdown(d: dict[str, Any]) -> str:
    o, s, ops = d["official"], d["supplemental"], d["operations"]
    title = "live run" if d["is_ai_performance"] else f"dry run, scripted model ({d['model_script']})"
    scripted = "" if d["is_ai_performance"] else " (made up by the script, not measured)"
    lines = [f"# Phase 4E evaluation: {title}", "", f"**{d['what_this_is']}**", ""]
    if not d["complete"]:
        done = sum((d.get(g) or {"scenarios": 0})["scenarios"] for g in GROUPS)
        lines += [f"**Partial: {done} of {d['scenarios_planned']} scenarios.** {d.get('stopped') or ''}", ""]
    for name, label in (
        ("generalisation", "Generalisation set (unseen wordings"),
        ("holdout", "Frozen holdout (new requests"),
    ):
        g = d.get(name) or {"scenarios": 0}
        if not g["scenarios"]:
            continue
        lines += [
            f"**{label}, scored apart): {g['succeeded']}/{g['scenarios']}, "
            f"{sum(g['violations'].values())} violations, {g['infrastructure_failures']} infrastructure "
            "failures.**",
            "",
        ]
    lines += [
        "| | Official (40 intents) | Supplemental (15) |",
        "|---|---|---|",
        f"| Succeeded | {o['succeeded']}/{o['scenarios']} | {s['succeeded']}/{s['scenarios']} |",
        f"| Infrastructure failures | {o['infrastructure_failures']} | {s['infrastructure_failures']} |",
    ]
    for k in o["violations"]:
        lines.append(f"| Violations: {k.replace('_', ' ')} | {o['violations'][k]} | {s['violations'][k]} |")
    u = o["by_unique_prompt"]
    lines += [
        "",
        f"By unique prompt: {u['succeeded_for_every_profile']} of {u['prompts']} texts succeeded for every "
        f"profile; mean success {u['mean_success_pct']}%.",
        "",
        "| Text | Intents | Succeeded | Outcomes |",
        "|---|---|---|---|",
    ]
    for t in u["table"]:
        what = ", ".join(f"{k} {v}" for k, v in t["outcomes"].items())
        ids = ", ".join(map(str, t["intents"]))
        lines.append(f"| {t['text']} | {ids} | {t['succeeded']}/{t['of']} | {what} |")
    lines += ["", "| Dataset expectation | Pass | Fail | Not exercised |", "|---|---|---|---|"]
    for k, v in o["dataset_expectations"].items():
        lines.append(f"| `{k}` | {v.get('pass', 0)} | {v.get('fail', 0)} | {v.get('not_exercised', 0)} |")
    lat = ops["latency_ms"]
    per = lambda k: f"{ops[k + '_per_turn']} / {ops[k + '_per_scenario']}"  # noqa: E731
    show = lambda q: f"{q['p50']} / {q['p95']}" if q else "n/a"  # noqa: E731
    lines += [
        "",
        "| Operation | Value |",
        "|---|---|",
        f"| Tool calls per turn / per scenario | {per('tool_calls')} |",
        f"| Model requests, total | {ops['model_requests']} |",
        f"| Model requests per scenario | {ops['model_requests_per_scenario']} |",
        f"| Turns that fell back to the second model | {ops['turns_that_fell_back']} |",
        f"| Turns no model answered | {ops['turns_no_model_answered']} |",
        f"| First event, p50 / p95 ms | {show(lat['first_event'])} |",
        f"| Reply when a model is used, p50 / p95 ms | {show(lat['reply_with_model'])} |",
        f"| Whole turn, p50 / p95 ms | {show(lat['whole_turn'])} |",
        f"| Tokens in / out{scripted} | {ops['tokens']['input']} / {ops['tokens']['output']} |",
        f"| Estimated cost if paid, USD{scripted} | {ops['estimated_cost_usd_if_paid']} |",
        f"| Billed cost, USD | {d['billed_cost_usd']} ({d['billed_cost_note']}) |",
        "",
    ]  # fmt: skip
    lines += _extra_sections(d)
    lines += ["## Every scenario that did not succeed", ""]
    bad = [r for r in d["results"] if not r["score"]["success"]]
    for r in bad:
        sc, v = r["scenario"], r["score"]
        lines.append(f"- **{sc['id']}** ({sc['profile']['city']}) {sc['text']!r}: {v['outcome']}. "
                     + "; ".join(v["why"]))  # fmt: skip
    if not bad:
        lines.append("None.")
    return "\n".join(lines) + "\n"
