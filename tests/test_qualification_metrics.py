from local_ai_hub.qualification_metrics import optional_metrics
from tools.model_training.qualification import _metrics


def test_optional_metrics_match_training_evaluation():
    cases = [{"expected": "yes", "prediction": "yes", "confidence": .8, "latency_ms": 1},
             {"expected": "yes", "prediction": "no", "confidence": .8, "latency_ms": 3}]
    metrics = _metrics(dict(enumerate(cases)))
    assert optional_metrics(cases) == {key: metrics[key] for key in ("ece_10", "p50_latency_ms", "p95_latency_ms")}
    cases[1].pop("latency_ms")
    assert "p95_latency_ms" not in _metrics(dict(enumerate(cases)))
    assert "p95_latency_ms" not in optional_metrics(cases)
