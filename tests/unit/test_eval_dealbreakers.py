from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


def test_dealbreaker_eval_benchmark_meets_quality_gate() -> None:
    script_path = Path("scripts/eval_dealbreakers.py").resolve()
    spec = importlib.util.spec_from_file_location("eval_dealbreakers", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)

    summary = mod.evaluate_suite()
    assert summary["total_cases"] >= 30
    assert summary["f1"] >= 0.95
    assert summary["false_positive_rate"] == 0.0
    assert summary["failures"] == []
