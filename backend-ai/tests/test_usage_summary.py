import importlib.util
from pathlib import Path

from app.services.usage_log import UsageLog


def _load():
    p = Path(__file__).resolve().parents[1] / "scripts" / "usage_summary.py"
    spec = importlib.util.spec_from_file_location("usage_summary", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _log(path, tokens):
    UsageLog(path).record(case_id=None, correlation_id=None, stage="vision", method="analyze_image", attempt=1,
                          model="m", input_tokens=tokens, output_tokens=50, latency_ms=900, success=True)


def test_summary_compares_two_runs(tmp_path):
    _log(tmp_path / "a.jsonl", 1000)
    _log(tmp_path / "b.jsonl", 600)
    out = tmp_path / "out.md"
    code = _load().main([f"baseline={tmp_path / 'a.jsonl'}", f"optimized={tmp_path / 'b.jsonl'}", "--out", str(out)])
    text = out.read_text(encoding="utf-8")
    assert code == 0 and "baseline" in text and "optimized" in text and "-38.1%" in text


def test_missing_file_returns_error(tmp_path):
    assert _load().main([str(tmp_path / "nope.jsonl"), "--out", str(tmp_path / "o.md")]) == 1