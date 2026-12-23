"""Measure the precheck on the 8 SCRUM-28 test transcripts and write a Markdown report.

Does it find the right call type and the exact product set per call? Makes REAL, paid LLM
calls when run with a real provider (AC14), so run it only after approval:

    LLM_PROVIDER=gemini .venv/Scripts/python scripts/precheck_report.py

The report holds IDs, counts and flags only, never transcript text or raw LLM output (AC15).
The one exception: the flag of a removed product may hold the LLM's short mention (spec decision).
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # `python scripts/x.py` puts scripts/ first

from app.agents.errors import AgentOutputError
from app.agents.precheck import Precheck, PrecheckResult
from app.agents.precheck.backfill import BACKFILL_CALLER
from app.agents.precheck.rules import CALL_TYPES, AgentRules
from app.agents.tool_loop import LoopUsage
from app.agents.transcript import Transcript
from app.config import Settings
from app.llm.errors import LLMError
from app.llm.factory import build_llm_client
from app.tools.ota_data import load_fixture

CALL_IDS = tuple(f"T{i:02d}" for i in range(1, 9))
DEFAULT_DATA = Path("../scrum-28-test/data")


@dataclass(frozen=True)
class CallScore:
    call_type_ok: bool
    products_ok: bool
    both_ok: bool


def score_call(
    result: PrecheckResult | None, expected_call_type: str, expected_products: Sequence[str]
) -> CallScore:
    """None (rejected or failed precheck) counts as all false. Products compare as sets of non-null IDs."""
    if result is None:
        return CallScore(False, False, False)
    call_type_ok = result.call_type == expected_call_type
    got = {p.product_id for p in result.products if p.product_id is not None}
    products_ok = got == set(expected_products)
    return CallScore(call_type_ok, products_ok, call_type_ok and products_ok)


@dataclass(frozen=True)
class Row:
    call_id: str
    expected_call_type: str
    expected_products: tuple[str, ...]
    result: PrecheckResult | None
    error: str | None  # exception class name only
    usage: LoopUsage | None = None  # also set when the answer was rejected (AC14)

    @property
    def score(self) -> CallScore:
        return score_call(self.result, self.expected_call_type, self.expected_products)


def check_answer_key(key: dict, call_ids: Sequence[str]) -> list[str]:
    """Problems in the answer key, so a bad label fails before any paid call (AC14)."""
    problems = []
    for cid in call_ids:
        entry = key.get(cid)
        if not isinstance(entry, dict):
            problems.append(f"{cid}: no entry")
            continue
        if not isinstance(entry.get("expected_call_type"), str):
            problems.append(f"{cid}: expected_call_type must be a string")
        products = entry.get("expected_products")
        if not (isinstance(products, list) and all(isinstance(p, str) for p in products)):
            problems.append(f"{cid}: expected_products must be a list of strings")
    return problems


def _ids(result: PrecheckResult | None) -> str:
    if result is None:
        return "-"
    return ", ".join(sorted({p.product_id for p in result.products if p.product_id})) or "-"


def render_report(rows: Sequence[Row], meta: dict[str, str]) -> str:
    lines = [f"# Precheck report on the SCRUM-28 transcripts ({meta['run_date']})", ""]
    lines += [f"- {key}: {value}" for key, value in meta.items() if key != "run_date"]
    lines += ["", "## Per call", ""]
    lines += [
        "| call | expected call type | got call type | expected products | got products | call type ok "
        "| products ok | both ok | LLM-round records | backfill records | requests | input tokens "
        "| output tokens | flags | error |",
        "|" + "---|" * 15,
    ]
    for row in rows:
        r, s, u = row.result, row.score, row.usage
        records = r.tool_calls if r else ()
        backfill_n = sum(1 for t in records if t.caller == BACKFILL_CALLER)
        lines.append(
            f"| {row.call_id} | {row.expected_call_type} | {(r.call_type if r else None) or '-'} "
            f"| {', '.join(sorted(row.expected_products))} | {_ids(r)} "
            f"| {s.call_type_ok} | {s.products_ok} | {s.both_ok} "
            f"| {len(records) - backfill_n} | {backfill_n} "
            f"| {u.requests if u else '-'} | {u.input_tokens if u else '-'} "
            f"| {u.output_tokens if u else '-'} | {len(r.flags) if r else '-'} | {row.error or ''} |"
        )
    scores = [row.score for row in rows]
    n = len(rows)
    usages = [row.usage for row in rows if row.usage]
    lines += [
        "", "## Totals", "",
        "| measure | value |", "|---|---|",
        f"| call type | {sum(s.call_type_ok for s in scores)}/{n} |",
        f"| product set | {sum(s.products_ok for s in scores)}/{n} |",
        f"| both | {sum(s.both_ok for s in scores)}/{n} |",
        f"| total tokens | {sum(u.input_tokens + u.output_tokens for u in usages)} |",
        f"| total requests | {sum(u.requests for u in usages)} |",
        "", "## Flags", "",
    ]
    for row in rows:
        flags = row.result.flags if row.result else ()
        lines.append(f"- {row.call_id}: " + ("; ".join(flags) if flags else "none"))
    return "\n".join(lines) + "\n"


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Precheck report on the SCRUM-28 transcripts (paid LLM calls).")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="folder with transcripts/ and answer_key.json")
    parser.add_argument("--out", type=Path, default=None, help="default: docs/reports/<today>-precheck-scrum28.md")
    return parser.parse_args(argv)


async def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    today = date.today().isoformat()
    out = args.out or Path("docs/reports") / f"{today}-precheck-scrum28.md"

    # Check every input before the first LLM call.
    key_path = args.data / "answer_key.json"
    paths = {cid: args.data / "transcripts" / f"{cid}.json" for cid in CALL_IDS}
    missing = [str(p) for p in (key_path, *paths.values()) if not p.is_file()]
    if missing:
        print("Missing input files: " + ", ".join(missing), file=sys.stderr)
        return 1
    key = json.loads(key_path.read_text(encoding="utf-8"))["calls"]
    problems = check_answer_key(key, CALL_IDS)
    if problems:
        print("Answer key problems: " + "; ".join(problems), file=sys.stderr)
        return 1

    # Parse every transcript now, so a malformed file fails before any paid call.
    inputs: dict[str, tuple[Transcript, date]] = {}
    for cid in CALL_IDS:
        data = json.loads(paths[cid].read_text(encoding="utf-8"))
        try:
            inputs[cid] = (Transcript.model_validate(data), date.fromisoformat(data["call_date"]))
        except (ValueError, KeyError, TypeError) as exc:
            print(f"Invalid transcript {paths[cid]}: {type(exc).__name__}", file=sys.stderr)
            return 1

    settings = Settings()
    # The report measures the precheck only, so no specialist agent is selected.
    rules = AgentRules(rules_version="none", agents_by_call_type=dict.fromkeys(CALL_TYPES, ()))
    precheck = Precheck(
        build_llm_client(settings), load_fixture(), rules, max_tool_rounds=settings.precheck_max_tool_rounds
    )

    rows: list[Row] = []
    for cid in CALL_IDS:  # sequential: free-tier rate limits
        transcript, call_date = inputs[cid]
        result: PrecheckResult | None = None
        error: str | None = None
        usage: LoopUsage | None = None
        try:
            result = await precheck.run(
                transcript,
                call_date=call_date,
                correlation_id=f"report-{cid}",
            )
            usage = result.usage
        except (AgentOutputError, LLMError) as exc:
            error = type(exc).__name__
            usage = getattr(exc, "usage", None)  # a rejected answer still cost tokens
        rows.append(
            Row(cid, key[cid]["expected_call_type"], tuple(key[cid]["expected_products"]), result, error, usage)
        )
        print(f"{cid}: {'ok' if result else error}")

    first = next((r.result for r in rows if r.result), None)
    meta = {
        "run_date": today,
        "model": f"{settings.llm_provider} / {settings.llm_model}",
        "prompt_version": precheck.prompt_version,
        "catalog_version": first.catalog_version if first else "unknown (no successful call)",
        "rules_version": first.rules_version if first else "unknown (no successful call)",
        "precheck_max_tool_rounds": str(precheck.max_tool_rounds),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_report(rows, meta), encoding="utf-8")
    print(f"Report written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
