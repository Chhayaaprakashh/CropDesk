"""Summarise Nexus usage logs (JSON lines written by UsageLog) as Markdown.

  python scripts/usage_summary.py baseline=var/usage_baseline.jsonl optimized=var/usage_optimized.jsonl

One label=path per run. With two or more runs, a comparison of the first two is added.
Writes evidence/model_comparison/usage_summary.md (change with --out)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.usage_log import read_usage_file, summarize  # noqa: E402

COLS = ["stage", "model", "calls", "failures", "retries", "input_tokens", "output_tokens",
        "input_chars", "avg_latency_ms", "max_latency_ms"]


def _table(rows: list[dict]) -> str:
    if not rows:
        return "_no records_"
    lines = ["| " + " | ".join(COLS) + " |", "|" + "---|" * len(COLS)]
    lines += ["| " + " | ".join(str(r[c]) for c in COLS) + " |" for r in rows]
    return "\n".join(lines)


def _totals(rows: list[dict]) -> dict:
    calls = sum(r["calls"] for r in rows)
    return {
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "total_tokens": sum(r["input_tokens"] + r["output_tokens"] for r in rows),
        "failures": sum(r["failures"] for r in rows),
        "retries": sum(r["retries"] for r in rows),
        "avg_latency_ms": round(sum(r["avg_latency_ms"] * r["calls"] for r in rows) / calls) if calls else 0,
    }


def _pct(new: float, old: float) -> str:
    return "n/a" if not old else f"{(new - old) / old * 100:+.1f}%"


def _compare(a: tuple[str, dict], b: tuple[str, dict]) -> str:
    (la, ta), (lb, tb) = a, b
    lines = [f"| metric | {la} | {lb} | change |", "|---|---|---|---|"]
    for key, name in [("total_tokens", "total tokens"), ("input_tokens", "input tokens"),
                      ("output_tokens", "output tokens"), ("avg_latency_ms", "avg latency (ms)"),
                      ("failures", "failed attempts"), ("retries", "retries")]:
        lines.append(f"| {name} | {ta[key]} | {tb[key]} | {_pct(tb[key], ta[key])} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("runs", nargs="+", help="label=path.jsonl (first = baseline, second = optimized)")
    ap.add_argument("--out", default="evidence/model_comparison/usage_summary.md")
    args = ap.parse_args(argv)
    sections, totals = ["# Nexus usage summary", "", "Failed attempts record 0 tokens.", ""], []
    for item in args.runs:
        label, _, path = item.partition("=")
        if not path:
            label, path = Path(item).stem, item
        try:
            rows = summarize(read_usage_file(path))
        except (OSError, ValueError, TypeError) as e:
            print(f"Cannot read {path}: {e}")
            return 1
        totals.append((label, _totals(rows)))
        sections += [f"## {label}", "", _table(rows), ""]
    if len(totals) >= 2:
        sections += ["## Comparison", "", _compare(totals[0], totals[1]), ""]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(sections), encoding="utf-8")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())