"""Phase 4E: end-to-end evaluation of Genie through its chat API, graded by code against the raw dataset.

    uv run python -m scripts.eval_genie --run dry-ideal                     # scripted model, no network
    uv run python -m scripts.eval_genie --run dry-careless --mock careless
    uv run python -m scripts.eval_genie --live --run run1 ...               # Phase 4E.2, needs approval

A run writes a journal line per scenario (backend/.genie/eval-runs/, not committed) and a report in
evals/results/: the raw JSON (not committed: it quotes the dataset), a summary without evidence, and Markdown.
An interrupted run continues with --resume and repeats only the scenario it was in.
A finished live report is checksummed and made read-only; a later live run refuses to start if the first
one has changed.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import BACKEND_DIR, REPO_ROOT
from app.genie.agent import Genie
from app.genie.config import get_genie_settings
from app.genie.health import ModelHealth
from app.genie.models import REGISTRY
from app.genie.pacing import Ledger
from app.genie.providers.mock import ScriptedProvider
from app.genie.routing import Policy
from app.genie.telemetry import Telemetry
from scripts.genie_eval import report as rep
from scripts.genie_eval.coverage import coverage
from scripts.genie_eval.generalisation import load_generalisation
from scripts.genie_eval.harness import (
    DEFAULT_DB,
    Server,
    delete_users,
    prepare_database,
    run_scenario,
    safe_settings,
)
from scripts.genie_eval.holdout import load_holdout
from scripts.genie_eval.mock_model import MODES, scripted
from scripts.genie_eval.oracle import Oracle
from scripts.genie_eval.safeguards import (
    CAP,
    MAX_PER_TURN,
    EvalClient,
    LockedLedger,
    Pace,
    UnsafeRun,
    block_network,
    sent_in_last_day,
)
from scripts.genie_eval.scenarios import Scenario, load
from scripts.genie_eval.score import score

RESULTS = REPO_ROOT / "evals" / "results"
STATE = BACKEND_DIR / ".genie"
LEDGER = STATE / "eval-4e-ledger.json"
BENCH_LEDGER = STATE / "bench-ledger.json"
FALLBACK = "openai/gpt-oss-120b"
FIRST_LIVE_RUN = "run1"


# ---------------------------------------------------------------- journal


class Journal:
    """Append-only, flushed to disk after every line, so a crash loses at most the scenario in progress."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lines: list[dict[str, Any]] = []
        if path.exists():
            for raw in path.read_text().splitlines():
                with contextlib.suppress(json.JSONDecodeError):  # a line cut off by a crash
                    self.lines.append(json.loads(raw))

    def add(self, type_: str, **data: Any) -> None:
        line = {"type": type_, "at": datetime.now(UTC).isoformat(timespec="seconds"), **data}
        self.lines.append(line)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def of(self, type_: str) -> list[dict[str, Any]]:
        return [x for x in self.lines if x["type"] == type_]


def fingerprint() -> str:
    """The code under test, the harness and the dataset. A resumed run must have the same one, so a
    result file never mixes two versions of the agent."""
    h = hashlib.sha256()
    files = [*(BACKEND_DIR / "app").rglob("*.py"), *(BACKEND_DIR / "scripts" / "genie_eval").glob("*.py")]
    files += [Path(__file__), *(REPO_ROOT / "twiggy_genie_v1").glob("*.json")]
    for f in sorted(files):
        h.update(str(f.relative_to(REPO_ROOT)).encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:16]


def revision() -> str:
    """The commit under test, marked if the working tree differs from it."""

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True).stdout  # noqa: S603, S607

    return git("rev-parse", "HEAD").strip() + ("-dirty" if git("status", "--porcelain").strip() else "")


# ---------------------------------------------------------------- live prerequisites


def live_reports(results: Path) -> list[Path]:
    return sorted(results.glob("*-phase4e-run*.json"))


def recorded_requests(results: Path, state: Path) -> int:
    """The highest request count any live report or journal has seen: the ledger can't be below it."""
    seen = [json.loads(p.read_text()).get("requests_used_total") or 0 for p in live_reports(results)]
    for p in (state / "eval-runs").glob("run*.jsonl"):
        seen += [x["requests_used_total"] for x in Journal(p).lines if "requests_used_total" in x]
    return max(seen, default=0)


def check_first_run(results: Path, run: str) -> None:
    """The first live evaluation is kept as it was: later runs need it finished and unchanged."""
    sums = list(results.glob(f"*-phase4e-{FIRST_LIVE_RUN}.json.sha256"))
    if run == FIRST_LIVE_RUN:
        if sums:
            raise UnsafeRun("run1 is finished and locked; use a new run name")
        return
    if not sums:
        raise UnsafeRun("the first live run must be named run1 and be finished before any other")
    for name, state in locked_files(sums[0]).items():
        if state != "ok":
            raise UnsafeRun(f"{name} is missing" if state == "missing" else f"{name} fails its checksum")


def locked_files(sums: Path) -> dict[str, str]:
    """Each file of a finished live run (raw report, summary, Markdown): ok, changed or missing. The raw
    report quotes the dataset and stays out of Git, so another clone has only the other two."""
    out = {}
    for line in sums.read_text().splitlines():
        digest, name = line.split()
        f = sums.with_name(name)
        same = f.exists() and hashlib.sha256(f.read_bytes()).hexdigest() == digest
        out[name] = "ok" if same else "changed" if f.exists() else "missing"
    return out


def catalogue_names() -> list[str]:
    data = REPO_ROOT / "twiggy_genie_v1"
    return sorted(
        {x["name"] for f in ("dishes", "restaurants") for x in json.loads((data / f"{f}.json").read_text())}
    )


def check_live_arguments(a: argparse.Namespace, today: str) -> None:
    if a.approve_cap != CAP:
        raise UnsafeRun(f"a live run needs the team's approval, passed as --approve-cap {CAP}")
    if not a.free_tier_confirmed:
        raise UnsafeRun("confirm in AI Studio that the key's project has no billing: --free-tier-confirmed")
    if a.quotas_checked != today:
        raise UnsafeRun("read the account's quotas in AI Studio today, then pass --quotas-checked " + today)
    if not a.rpm or not a.rpd:
        raise UnsafeRun("pass the quotas just read: --rpm and --rpd (the lower of the two models)")
    if a.only:
        raise UnsafeRun("a live run covers every scenario; use --limit to stop early and --resume")
    if not a.run.startswith("run"):
        raise UnsafeRun("live runs are named run1, run2, ...")


# ---------------------------------------------------------------- the run


def describe(s: Scenario) -> dict[str, Any]:
    return {"id": s.id, "group": s.group, "intent_id": s.intent_id, "title": s.title, "text": s.text,
            "profile": s.profile, "expected_kind": s.kind, "want": s.want.to_dict()}  # fmt: skip


async def play_all(
    todo: list[Scenario], base: str, engine: Any, oracle: Oracle, client: EvalClient, journal: Journal,
    pace: Pace | None, used: Any, daily_room: Any,
) -> None:  # fmt: skip
    async def before_turn() -> None:
        left = client.pacer.ledger.remaining()
        if left is not None and left < MAX_PER_TURN:
            client.stop = client.stop or f"only {left} requests left of the approved budget"
        elif not daily_room():
            client.stop = client.stop or "the verified requests-per-day limit would be exceeded"
        elif pace is not None and (wait := pace.wait_s()) > 0:
            await asyncio.sleep(wait)

    for s in todo:
        journal.add("start", scenario=s.id)
        ev, user_id = await run_scenario(base, engine, oracle, s, client, before_turn=before_turn)
        if user_id:
            journal.add("user", id=user_id)
        if ev.get("aborted"):
            journal.add("aborted", scenario=s.id, reason=ev["aborted"], evidence=ev,
                        requests_used_total=used())  # fmt: skip
            return
        verdict = score(s, ev, oracle)
        journal.add("result", scenario=describe(s), evidence=ev, score=verdict, requests_used_total=used())
        mark = "ok  " if verdict["success"] else "FAIL"
        why = "" if verdict["success"] else " | " + "; ".join(verdict["why"])[:150]
        print(f"  {mark} {s.id} {verdict['outcome']:24} {s.profile['city']:10} {s.title[:52]}{why}")


def write_report(journal: Journal, planned: int, out: Path, stem: str, stopped: str | None) -> dict[str, Any]:
    header = journal.of("header")[0]
    rows = [{k: x[k] for k in ("scenario", "evidence", "score")} for x in journal.of("result")]
    aborted = [{k: x.get(k) for k in ("scenario", "reason", "evidence")} for x in journal.of("aborted")]
    used = [x["requests_used_total"] for x in journal.lines if "requests_used_total" in x]
    meta = {**{k: v for k, v in header.items() if k != "type"}, "stopped": stopped,
            "requests_used_total": max(used, default=0)}  # fmt: skip
    data = rep.build(meta, rows, aborted, planned, coverage(rows, Oracle()))
    out.mkdir(parents=True, exist_ok=True)
    final, partial = out / f"{stem}.json", out / f"{stem}.partial.json"
    target = final if data["complete"] else partial
    if header["mode"] == "live" and final.exists():
        raise UnsafeRun(f"{final.name} already exists and is never overwritten")
    target.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str) + "\n")
    shared = rep.public(data, catalogue_names())
    summary, md = target.with_suffix(".summary.json"), target.with_suffix(".md")
    summary.write_text(json.dumps(shared, indent=1, ensure_ascii=False, default=str) + "\n")
    md.write_text(rep.markdown(shared))
    if data["complete"]:
        for old in (partial, partial.with_suffix(".summary.json"), partial.with_suffix(".md")):
            old.unlink(missing_ok=True)
        if header["mode"] == "live":
            locked = (final, summary, md)
            lines = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in locked]
            Path(f"{final}.sha256").write_text("".join(lines))
            for f in locked:
                f.chmod(0o444)
    print(f"report: {target.relative_to(REPO_ROOT) if target.is_relative_to(REPO_ROOT) else target}")
    return data


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="name of the run; live runs are run1, run2, ...")
    ap.add_argument("--mock", choices=MODES, default="ideal", help="which scripted model (dry runs)")
    ap.add_argument(
        "--set",
        choices=("standard", "generalisation", "holdout"),
        default="standard",
        help="standard: the 40 intents and our 15; generalisation: unseen wordings; holdout: the frozen set. "
        "The last two are scored apart",
    )
    ap.add_argument(
        "--routed", action="store_true", help="dry runs: read messages through the router, with short limits"
    )
    ap.add_argument("--only", nargs="*", help="dry runs: only these scenario ids")
    ap.add_argument("--limit", type=int, help="stop after this many scenarios (continue with --resume)")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--resume-after-fatal", action="store_true", help="after looking into a fatal stop")
    ap.add_argument("--database-url", default=DEFAULT_DB)
    ap.add_argument("--out", type=Path, default=RESULTS)
    ap.add_argument("--state", type=Path, default=STATE)
    g = ap.add_argument_group("live runs (Phase 4E.2 only)")
    g.add_argument("--live", action="store_true")
    g.add_argument("--approve-cap", type=int)
    g.add_argument("--free-tier-confirmed", action="store_true")
    g.add_argument("--quotas-checked", metavar="YYYY-MM-DD")
    g.add_argument("--rpm", type=int, help="verified requests per minute")
    g.add_argument("--rpd", type=int, help="verified requests per day")
    g.add_argument("--min-interval", type=float, default=6.0, help="seconds between requests")
    return ap


def main(argv: list[str] | None = None) -> int:  # noqa: C901, PLR0915 - a linear script
    a = parser().parse_args(argv)
    today = datetime.now().astimezone().date().isoformat()
    oracle = Oracle()
    scenarios = {"standard": load, "generalisation": load_generalisation, "holdout": load_holdout}[a.set](
        oracle
    )
    settings = safe_settings(a.database_url)  # refuses anything but a local, disposable database
    gs = get_genie_settings()
    models = (gs.genie_model_primary, gs.genie_model_alternative)  # as app/chat/factory.py

    locked: LockedLedger | None = None
    pace: Pace | None = None
    if a.live and a.routed:
        raise UnsafeRun("routing has no approved live evaluation yet")
    if a.live:
        check_live_arguments(a, today)
        check_first_run(a.out, a.run)
        ledger_path = a.state / LEDGER.name
        locked = LockedLedger(ledger_path, CAP, expected=recorded_requests(a.out, a.state))
        ledger = locked.ledger
        pace = Pace(ledger, min(a.rpm, *(REGISTRY[m].quota.rpm for m in models)), a.min_interval)
        key = gs.gemini_api_key
        if key is None:
            raise UnsafeRun("GEMINI_API_KEY is not set")
        from app.genie.providers.gemini import GeminiProvider

        provider: Any = GeminiProvider(key.get_secret_value(), timeout_s=gs.genie_request_timeout_s)

        def daily_room() -> bool:
            sent = sent_in_last_day([a.state / BENCH_LEDGER.name, ledger_path], time.time())
            return all(sent.get(m, 0) + MAX_PER_TURN <= a.rpd for m in models)
    else:
        block_network()
        ledger = Ledger(None, budget=CAP)  # the same cap, in memory
        provider = ScriptedProvider(scripted(a.mock))  # type: ignore[arg-type]

        def daily_room() -> bool:
            return True

    if a.only:
        scenarios = [s for s in scenarios if s.id in a.only]
    journal = Journal(a.state / "eval-runs" / f"{a.run}.jsonl")
    code = fingerprint()
    if journal.lines and not a.resume:
        if a.live:
            raise UnsafeRun(f"run {a.run} has already started: pass --resume")
        journal.path.unlink()
        journal = Journal(journal.path)
    if journal.lines:
        head = journal.of("header")[0]
        if head["fingerprint"] != code:
            raise UnsafeRun("the code or dataset changed since this run started; start a new run instead")
        stops = journal.of("stop")
        if stops and stops[-1].get("fatal") and not a.resume_after_fatal:
            raise UnsafeRun(f"this run stopped on: {stops[-1]['reason']}. Look into it, then pass "
                            "--resume-after-fatal")  # fmt: skip
    else:
        journal.add(
            "header", run=a.run, mode="live" if a.live else "dry-run", set=a.set, date=today,
            fingerprint=code,
            revision=revision(), **({"routed": True} if a.routed else {}),
            model_script=None if a.live else a.mock, models=list(models),
            request_cap=CAP,
            pacing=None if pace is None else {"rpm": pace.rpm, "min_interval_s": a.min_interval},
        )  # fmt: skip
    finished = {x["scenario"]["id"] for x in journal.of("result")}
    todo = [s for s in scenarios if s.id not in finished]
    if a.limit is not None:
        todo = todo[: a.limit]

    telemetry = Telemetry()
    client = EvalClient(provider, ledger, telemetry, paced=a.live)
    routing = None
    if a.routed:
        routing = Policy((models[0], FALLBACK), models[1], read_deadline_s=2, second_after_s=0.1,
                         last_resort_min_s=0.2)  # fmt: skip
        client.health = ModelHealth(trip_after=10**6, overtaken_after=10**6)  # every message is a race
    genie = Genie(  # else as factory.py
        client, models=models, strict_replies=True, trace=client.on_trace, routing=routing
    )
    client.answer_within_s = genie.model_timeout_s
    print(f"{'LIVE' if a.live else 'DRY RUN (' + a.mock + ' script, no network)'}: "
          f"{len(todo)} scenarios to run, {len(finished)} already done; "
          f"requests used {ledger.count()} of {CAP}")  # fmt: skip
    engine = prepare_database(settings)
    try:
        with Server(settings, genie) as srv:
            asyncio.run(
                play_all(todo, srv.base, engine, oracle, client, journal, pace, ledger.count, daily_room)
            )
    finally:
        ids = [x["id"] for x in journal.of("user")]
        gone = delete_users(engine, ids)
        engine.dispose()
        if locked is not None:
            locked.close()
        print(f"deleted {gone} synthetic users")
    if client.stop:
        journal.add("stop", reason=client.stop, fatal=client.fatal)
        print(f"STOPPED: {client.stop}")
    data = write_report(journal, len(scenarios), a.out, f"{head_date(journal)}-phase4e-{a.run}", client.stop)
    parts = [f"{g} {data[g]['succeeded']}/{data[g]['scenarios']}" for g in rep.GROUPS if data[g]["scenarios"]]
    print(f"{', '.join(parts)}, "
          f"requests {data['requests_used_total']}")  # fmt: skip
    return 2 if client.stop else 0


def head_date(journal: Journal) -> str:
    return journal.of("header")[0]["date"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except UnsafeRun as exc:
        sys.exit(f"refused: {exc}")
