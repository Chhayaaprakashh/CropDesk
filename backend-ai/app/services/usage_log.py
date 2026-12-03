"""Usage log: one JSON line per Nexus call (tokens, latency, model, stage).

This is the evidence for the baseline vs optimized comparison. It never stores prompts, user text,
images, audio or model output; only counts, names and timings.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class UsageRecord:
    ts: str
    case_id: str | None
    correlation_id: str | None
    stage: str
    method: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    attempt: int
    success: bool
    error_code: str | None = None
    input_chars: int | None = None  # text-to-speech is billed by characters, not tokens


class UsageLog:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else None
        self.records: list[UsageRecord] = []
        self._lock = threading.Lock()

    def record(self, **fields) -> UsageRecord:
        rec = UsageRecord(ts=datetime.now(timezone.utc).isoformat(timespec="milliseconds"), **fields)
        with self._lock:
            self.records.append(rec)
            if self.path:
                try:  # losing a log line must never break a farmer's request
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    with self.path.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
                except OSError:
                    pass
        return rec

    def summary(self) -> list[dict]:
        return summarize(self.records)


def read_usage_file(path: Path | str) -> list[UsageRecord]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [UsageRecord(**json.loads(line)) for line in lines if line.strip()]


def summarize(records: list[UsageRecord]) -> list[dict]:
    """Totals per (stage, model): calls, failures, retries, tokens and latency."""
    groups: dict[tuple[str, str], list[UsageRecord]] = {}
    for r in records:
        groups.setdefault((r.stage, r.model), []).append(r)
    out = []
    for (stage, model), rs in sorted(groups.items()):
        out.append({
            "stage": stage, "model": model, "calls": len(rs),
            "failures": sum(1 for r in rs if not r.success),
            "retries": sum(1 for r in rs if r.attempt > 1),
            "input_tokens": sum(r.input_tokens for r in rs),
            "output_tokens": sum(r.output_tokens for r in rs),
            "input_chars": sum(r.input_chars or 0 for r in rs),
            "avg_latency_ms": round(sum(r.latency_ms for r in rs) / len(rs)),
            "max_latency_ms": max(r.latency_ms for r in rs),
        })
    return out