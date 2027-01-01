import json
from itertools import count
from types import SimpleNamespace

import pytest

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training import select_decision_candidate as selection
from tools.model_training.train_decision_classical import _canonical
from tools.model_training.train_decision_tfidf import train


def test_selection_measures_and_gates_feature_extraction(tmp_path, monkeypatch):
    manifest = _synthetic_manifest(tmp_path, include_text=True)
    artifact, report = train(manifest, "context_budget")
    model_path, report_path = tmp_path / "model.json", tmp_path / "report.json"
    model_path.write_bytes(_canonical(artifact))
    report_path.write_text(json.dumps(report), encoding="utf-8")
    ticks = count(0, 1_000_000)
    monkeypatch.setattr(selection, "time", SimpleNamespace(perf_counter_ns=lambda: next(ticks)))
    limits = {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1}
    candidates = [{"artifact": model_path, "training": report_path}]
    result = selection.select(manifest, "context_budget", candidates, limits)
    metrics = result["results"][0]["metrics"]
    assert metrics["p95_predict_ms"] == 1
    assert metrics["p50_decision_path_ms"] == 2
    assert metrics["p95_decision_path_ms"] == 2
    rejected = selection.select(manifest, "context_budget", candidates,
                                {**limits, "max_p95_decision_path_ms": 1.5})
    assert rejected["selected_index"] is None
    for invalid in (False, float("nan"), 0):
        with pytest.raises(ValueError, match="max_p95_decision_path_ms"):
            selection.select(manifest, "context_budget", candidates,
                             {**limits, "max_p95_decision_path_ms": invalid})
