"""Exercise the executable native bridge, not only individual dispatch branches."""

import json
import subprocess
import sys
import copy
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tools import desktop


def test_native_bridge_subprocess_accepts_the_progress_capable_entrypoint():
    completed = subprocess.run(
        [sys.executable, "-m", "tools.desktop", "--bridge"],
        cwd=Path(__file__).resolve().parents[1],
        input=json.dumps({"op": "operator_catalog", "args": {}}),
        text=True, capture_output=True, timeout=30, check=True,
    )
    envelope = json.loads(completed.stdout)
    assert envelope["ok"] is True, envelope
    assert envelope["result"]["operations"]


def test_native_bridge_forwards_transfer_progress_to_the_canonical_dispatcher():
    control = MagicMock()
    progress = MagicMock()
    args = {"confirmed": True, "file": "archive.zip"}
    with patch.object(desktop, "transfer", return_value={"success": True}) as transfer:
        assert desktop.dispatch(control, {"op": "bundle_export", "args": args}, progress)["success"]
    transfer.assert_called_once_with(control, "bundle_export", args, progress)


def test_native_update_status_uses_the_real_http_client_namespace():
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value._http_port = 8123
    control._client.return_value.agent = "desktop-test"
    with patch("tools.desktop_dispatch.http.client.HTTPConnection") as connection:
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"success":true,"check":{"status":"current"}}'
        result = desktop.dispatch(control, {"op": "update_status", "args": {}})
    assert result["check"]["status"] == "current"
    assert connection.call_args.args == ("127.0.0.1", 8123)
    call = connection.return_value.request.call_args
    assert call.args[:3] == ("GET", "/api/updates", None)
    assert call.args[3]["X-LocalAI-Client"] == "desktop"
    connection.return_value.close.assert_called_once()
    control._client.return_value.close.assert_called_once()


def test_native_nested_creation_preserves_the_reviewed_contract_and_session_binding(tmp_path):
    contract = {
        "goal": "Ship verified work", "description": "Exact native contract",
        "acceptance_criteria": ["Review source\nincluding edge cases", "Tests pass"],
        "scope": "task", "risk_profile": "high", "non_goals": ["Other repositories"],
        "constraints": ["Stay local"], "slo_profile": {"latency_ms": 100, "verified_execution": {
            "version": 1, "units": {
                "Review source\nincluding edge cases": {"evidence_type": "source_review"},
                "Tests pass": {"evidence_type": "test", "depends_on": ["Review source\nincluding edge cases"]},
            },
        }},
    }
    original = copy.deepcopy(contract)
    receipt = {"success": True, "task": {"task_id": "task-native", "status": "planned",
        "context": {"session_id": "session-for-plan-binding"}}}
    with patch.object(desktop, "checked_post", return_value=receipt) as post:
        assert desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
            "root": str(tmp_path), "contract": contract,
            "context": {"session_id": "session-for-plan-binding"}, "confirmed": True,
        }}) == receipt
    payload = post.call_args.args[2]
    assert payload["contract"] == original
    assert payload["context"] == {"session_id": "session-for-plan-binding"}
    assert contract == original


def test_typed_native_creation_builds_the_same_contract_as_the_command_form(tmp_path):
    contract = {"goal": "Verify work", "acceptance_criteria": ["test: The tests pass"],
                "slo_profile": {"latency_ms": 100}, "scope": "repository", "risk_profile": "normal"}
    original = copy.deepcopy(contract)
    receipt = {"success": True, "task": {"task_id": "task-native", "status": "planned"}}
    with patch.object(desktop, "checked_post", return_value=receipt) as post:
        desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
            "root": str(tmp_path), "contract": contract, "context": {}, "confirmed": True,
        }})
    payload = post.call_args.args[2]
    assert payload["contract"]["acceptance_criteria"] == ["The tests pass"]
    assert payload["contract"]["slo_profile"] == {"latency_ms": 100, "verified_execution": {
        "version": 1, "units": {"The tests pass": {"evidence_type": "test"}},
    }}
    assert contract == original


@pytest.mark.parametrize("contract", [
    {"goal": "No evidence", "acceptance_criteria": ["Untyped"]},
    {"goal": "Unknown evidence", "acceptance_criteria": ["other: Invalid"]},
    {"goal": "No exact units", "acceptance_criteria": ["Criterion"],
     "slo_profile": {"verified_execution": {"version": 1, "units": {}}}},
])
def test_native_creation_rejects_unverifiable_contract_before_transport(tmp_path, contract):
    with patch.object(desktop, "checked_post") as post, pytest.raises(ValueError):
        desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
            "root": str(tmp_path), "contract": contract, "confirmed": True,
        }})
    post.assert_not_called()


def test_creation_still_requires_a_persisted_task_receipt(tmp_path):
    with patch.object(desktop, "checked_post", return_value={"success": True}), pytest.raises(RuntimeError, match="not confirmed"):
        desktop.dispatch(MagicMock(), {"op": "task_create", "args": {
            "root": str(tmp_path), "goal": "Verify", "criteria": "test: Tests pass", "confirmed": True,
        }})
