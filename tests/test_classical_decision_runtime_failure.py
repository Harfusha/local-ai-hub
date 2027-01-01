from types import SimpleNamespace

import pytest

from local_ai_hub.app_laya_runtime import _classical_decision_result
from local_ai_hub import decision_artifacts
from local_ai_hub.laya_decisions import DecisionCategory, DecisionMode, DecisionRequest


@pytest.mark.parametrize("failure", ["exception", "illegal", "missing"])
def test_invalid_classical_prediction_uses_only_legal_fallback(tmp_path, monkeypatch, failure):
    class Model:
        def predict(self, features, options):
            if failure == "exception":
                raise ValueError("invalid feature")
            return SimpleNamespace(suggestion="forbidden" if failure == "illegal" else None,
                                   reason="invalid")

    monkeypatch.setattr(decision_artifacts, "resolve_active_decision", lambda *a, **k: (Model(), 7))
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    request = DecisionRequest(
        decision_id="decision-test", mode=DecisionMode.ADVISORY, category=DecisionCategory.CONTEXT_BUDGET,
        repository_id="repo-test", task_id=None, session_id=None,
        evidence_ids=("evidence-test",), options=("compact", "standard"),
    )
    result, revision = _classical_decision_result(app, request, {}, "compact")
    assert result.suggestion == "compact"
    assert result.reason_codes == ("INVALID_OUTPUT",)
    assert revision == 7
    result, _ = _classical_decision_result(app, request, {}, "forbidden")
    assert result.suggestion is None
    assert result.status == "abstain"
