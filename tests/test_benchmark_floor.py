"""Keep the development benchmark from getting worse without anyone noticing."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_runner():
    spec = importlib.util.spec_from_file_location("bench_run", ROOT / "bench" / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_development_set_floor():
    runner = load_runner()
    result = runner.run("dev")
    s = runner.summarize(result)
    assert s["cases"] >= 50
    assert s["errors"] == 0
    assert s["caught"] / s["labels"] >= 0.95
    assert s["controls_clean"] == s["controls"]
