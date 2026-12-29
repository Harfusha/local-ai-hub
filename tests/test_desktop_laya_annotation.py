from types import SimpleNamespace

import pytest

from tools.desktop_dispatch_laya import dispatch_laya


def test_annotation_requires_confirmation_and_preserves_evidence(tmp_path):
    calls = []
    client = SimpleNamespace(
        _online=lambda **_: True,
        post=lambda *args, **kwargs: calls.append((args, kwargs)) or {"success": True},
        close=lambda: calls.append("closed"),
    )
    control = SimpleNamespace(_client=lambda: client)
    args = {"root": str(tmp_path), "action": "annotate_language", "candidate_id": "candidate-1",
            "language": "cs", "evidence_ids": ["ev-2", "ev-1"]}
    with pytest.raises(ValueError):
        dispatch_laya(control, args)
    assert calls == []
    result = dispatch_laya(control, {**args, "confirmed": True})
    assert result["desktop_laya_action"] == "annotate_language"
    assert calls[0][0][0] == "/api/agent-state/tasks"
    assert calls[0][0][1]["laya_operation"] == {
        "action": "annotate_language", "candidate_id": "candidate-1",
        "language": "cs", "evidence_ids": ["ev-2", "ev-1"],
    }
    assert calls[1] == "closed"


@pytest.mark.parametrize("language", ["und", "und-us", "mul", "zxx", "CS", "", "c"])
def test_annotation_rejects_nonexplicit_languages_without_dispatch(tmp_path, language):
    control = SimpleNamespace(_client=lambda: pytest.fail("must not dispatch"))
    with pytest.raises(ValueError):
        dispatch_laya(control, {"root": str(tmp_path), "action": "annotate_language", "candidate_id": "c",
                               "language": language, "evidence_ids": ["ev"], "confirmed": True})
