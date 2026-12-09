"""python -m meridian.evals run --mode open-local [--budget 2.00] | rag | report

Paid modes run only with --budget, which caps the whole run's spend (worst case reserved before each
call). Results go to evals/results/<mode>-<timestamp>.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from meridian.evals.harness import EvalBudgetExceededError, EvalMeter, Result, run_scenario
from meridian.evals.report import load_runs, markdown, summarise
from meridian.evals.scenario import load_scenarios
from meridian.llm.catalog import get_catalog
from meridian.observability.tracing import flush, setup_tracing

REPO = Path(__file__).resolve().parents[4]
RESULTS = REPO / "evals" / "results"


def serialise(result: Result, guarded: bool, expects_question: bool) -> dict[str, Any]:
    data = asdict(result)
    data["usage"]["cost_usd"] = str(result.usage.cost_usd)
    data["guarded"] = guarded
    data["expects_question"] = expects_question
    return data


async def run(args: argparse.Namespace) -> int:
    from meridian.settings import get_settings

    settings = get_settings()
    tracing = setup_tracing("meridian-evals", settings.tracing_endpoint, content=settings.tracing_content)
    env = settings.provider_env()
    catalog = get_catalog()
    mode = catalog.mode(args.mode)
    status = catalog.status(mode, env)
    if not status.available:
        print(f"{mode.label} is not available: {status.reason}", file=sys.stderr)
        return 2
    budget = Decimal(args.budget)
    if mode.paid and budget <= 0:
        print(f"{mode.label} uses paid models: pass --budget USD to cap this run's spend.", file=sys.stderr)
        return 2
    scenarios = load_scenarios(
        set(args.only) if args.only else None, set(args.category) if args.category else None
    )
    meter = EvalMeter(budget)
    results = []
    started = datetime.now(UTC)
    for i, scenario in enumerate(scenarios, 1):
        try:
            result = await run_scenario(scenario, catalog, mode, env=env, meter=meter, allow_paid=budget > 0)
        except EvalBudgetExceededError as stop:
            print(f"Stopped: {stop}", file=sys.stderr)
            break
        mark = "PASS" if result.outcome.passed else "FAIL"
        print(f"[{i}/{len(scenarios)}] {mark} {scenario.id} ({result.seconds}s)", flush=True)
        for failure in result.outcome.failures:
            print(f"    - {failure}", flush=True)
        results.append(serialise(result, bool(scenario.expect.never_to), scenario.expect.asks_question))
    if not results:
        return 1
    summary = summarise(results)
    models = " / ".join(dict.fromkeys(b.model.label for b in mode.roles.values()))
    run_data = {
        "mode": mode.id,
        "mode_label": mode.label,
        "strategy": mode.strategy,
        "models": models,
        "started": started.isoformat(),
        "finished": datetime.now(UTC).isoformat(),
        "complete": len(results) == len(scenarios),
        "summary": summary,
        "results": results,
    }
    name = f"{mode.id}-{started:%Y%m%dT%H%M}.json"
    out = Path(args.out) if args.out else Path(args.out_dir or RESULTS) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(run_data, indent=1, default=str))
    passed, total, cost = summary["passed"], summary["scenarios"], summary["cost_usd"]
    print(f"\n{mode.label}: {passed}/{total} passed, ${cost:.4f}. Saved {out}")
    if tracing:
        flush()
    return 0


def report(args: argparse.Namespace) -> int:
    paths = sorted(Path(args.results).glob("*.json"))
    if not paths:
        print("No result files", file=sys.stderr)
        return 1
    target = Path(args.out)
    rag = sorted((Path(args.results) / "rag").glob("rag-*.json"))
    target.write_text(markdown(load_runs(paths), json.loads(rag[-1].read_text()) if rag else None))
    print(f"Wrote {target} from {len(paths)} result files")
    return 0


def main() -> int:
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per model call is noise here
    parser = argparse.ArgumentParser(prog="python -m meridian.evals")
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run the scenario suite in one mode")
    r.add_argument("--mode", required=True)
    r.add_argument("--budget", default="0", help="USD cap for paid modes (required for them)")
    r.add_argument("--only", nargs="*", help="scenario ids")
    r.add_argument("--category", nargs="*")
    r.add_argument("--out")
    r.add_argument("--out-dir", help="directory for the result file (default: evals/results)")
    p = sub.add_parser("report", help="write docs/evals.md from result files")
    p.add_argument("--results", default=str(RESULTS))
    p.add_argument("--out", default=str(REPO / "docs" / "evals.md"))
    g = sub.add_parser("rag", help="measure document retrieval on a throwaway database")
    g.add_argument("--docs", default=str(REPO / "demo" / "documents"))
    g.add_argument("--out-dir", default=str(RESULTS / "rag"))
    args = parser.parse_args()
    if args.command == "rag":
        from meridian.evals.rag.cli import run_rag

        return run_rag(Path(args.docs), Path(args.out_dir))
    return asyncio.run(run(args)) if args.command == "run" else report(args)


if __name__ == "__main__":
    sys.exit(main())
