import time
from types import SimpleNamespace

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope


def test_security_inventory_respects_request_budget(tmp_path):
    deadlines = []

    def inventory(root, **kwargs):
        deadlines.append(kwargs["deadline"])
        return [], {"complete": False, "reasons": ["time_limit"]}

    engine = SimpleNamespace(_root=lambda _: str(tmp_path),
                             repo_tools=SimpleNamespace(security_inventory=inventory))
    before = time.monotonic()
    with deadline_scope(MonotonicDeadline(0.5)):
        result = DeterministicEngine.security_audit(engine, str(tmp_path))
    assert before < deadlines[0] <= before + 0.6
    assert result["scan_complete"] is False and result["is_clean"] is False


def test_expired_security_request_does_not_inventory(tmp_path):
    def unexpected(*args, **kwargs):
        raise AssertionError("expired request started inventory")

    engine = SimpleNamespace(_root=lambda _: str(tmp_path),
                             repo_tools=SimpleNamespace(security_inventory=unexpected))
    with deadline_scope(MonotonicDeadline(0)):
        result = DeterministicEngine.security_audit(engine, str(tmp_path))
    assert result["scan_complete"] is False and result["is_clean"] is False
    assert result["inventory_incomplete_reasons"] == ["time_limit"]
