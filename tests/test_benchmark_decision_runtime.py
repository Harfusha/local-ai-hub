from types import SimpleNamespace

from tools.model_training import benchmark_decision_runtime as runtime


def test_memory_measurements_are_outside_cold_and_warm_predictions(monkeypatch, tmp_path):
    events = []

    def memory():
        events.append("memory")
        return {"rss_bytes": len(events), "lifetime_peak_bytes": None, "peak_source": None}

    class Model:
        def predict(self, features, options):
            events.append("predict")
            return SimpleNamespace(suggestion=None)

    monkeypatch.setattr(runtime, "_process_memory", memory)
    monkeypatch.setattr(runtime, "clear_decision_model_cache", lambda: events.append("clear"))
    monkeypatch.setattr(runtime, "resolve_active_decision", lambda *a, **k: (Model(), 7))
    result = runtime.benchmark(tmp_path, "context_budget", "v1",
                               [{"features": {}, "legal_options": ["compact"]}], 2)
    assert events == ["clear", "memory", "predict", "memory", "predict", "predict", "memory"]
    assert result["revision"] == 7
    assert result["abstentions_including_cold"] == 3
    assert result["process_memory"]["before_cold"]["rss_bytes"] == 2
    assert result["process_memory"]["after_cold"]["rss_bytes"] == 4
    assert result["process_memory"]["after_warm"]["rss_bytes"] == 7
    assert result["process_memory"]["scope"] == "whole_process_lifetime_peak_not_model_exclusive"


def test_process_memory_reports_unavailable_or_nonnegative_values():
    memory = runtime._process_memory()
    for key in ("rss_bytes", "lifetime_peak_bytes"):
        assert memory[key] is None or memory[key] >= 0
    assert (memory["lifetime_peak_bytes"] is None) == (memory["peak_source"] is None)
