"""Exercise the actual goal transport, HTTP handler and persistent task store."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

from local_ai_hub import opencode_pipe_broker
from tests.test_agent_task_query import live_api as live_api
from tests.test_opencode_pipe_dispatch import GOAL_BINDING, _managed_goal_call


@pytest.fixture(autouse=True)
def _isolate_hardware(monkeypatch):
    monkeypatch.setattr("local_ai_hub.hardware.detect_hardware", lambda *_: {"profile": "balanced"})


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for OpenCode transport")
def test_goal_checkpoint_round_trip(live_api, tmp_path):
    app, _ = live_api
    script = r"""
import assert from "node:assert/strict"
import { createHash } from "node:crypto"
import { createGoal } from "./core.js"
import { createTask, getGoalStateForSession, saveGoalState } from "./transport.js"

const [root, baseURL] = process.argv.slice(1)
const session = "ses_goal_cas"
const taskId = "goal-" + createHash("sha256").update(session).digest("hex")
const state = {
  ...createGoal({ goal: "Keep progress", criteria: ["verified"], root, taskId }),
  verified_execution: { version: 1, units: { verified: { evidence_type: "test" } } },
}
const options = { baseURL }
const created = await createTask(state, session, options)
assert.equal(created.success, true, JSON.stringify(created))
assert.deepEqual(await saveGoalState(state, session, options), { success: true, revision: 1 })
const loaded = await getGoalStateForSession(session, root, options)
assert.deepEqual(loaded, { success: true, state: { ...state, _hubRevision: 1 } })
loaded.state.turns = 1
assert.deepEqual(await saveGoalState(loaded.state, session, options), { success: true, revision: 2 })
assert.equal((await saveGoalState(state, session, options)).conflict, true)
assert.equal((await getGoalStateForSession(session, root, options)).state.turns, 1)
"""
    subprocess.run(
        ["node", "--input-type=module", "-e", script, str(tmp_path / "project"),
         f"http://127.0.0.1:{app.config['server']['port']}"],
        cwd=Path(__file__).resolve().parents[1] / "tools" / "opencode_goal",
        check=True, timeout=40,
    )


@pytest.mark.skipif(not shutil.which("node"), reason="Node required for OpenCode transport")
def test_goal_project_test_records_receipt_and_completes(live_api, tmp_path):
    app, _ = live_api
    root = tmp_path / "project"
    (root / ".local-ai.toml").write_text(
        '[commands.test]\nargv = ["python", "-B", "-m", "unittest", "test_goal.py"]\n'
        '[verification_rules]\ntest = ["test"]\n',
        encoding="utf-8",
    )
    (root / "test_goal.py").write_text(
        "import unittest\n\nclass GoalTest(unittest.TestCase):\n"
        "    def test_goal(self):\n        self.assertEqual(2 + 3, 5)\n",
        encoding="utf-8",
    )
    script = r"""
import assert from "node:assert/strict"
import { createHash } from "node:crypto"
import { createGoal } from "./core.js"
import { createTask, saveGoalState, runProjectCommand, completeTask, getGoalStateForSession } from "./transport.js"

const [root, baseURL] = process.argv.slice(1)
const session = "ses_goal_project_test"
const taskId = "goal-" + createHash("sha256").update(session).digest("hex")
const state = {
  ...createGoal({ goal: "Verify project test", criteria: ["test"], root, taskId }),
  verified_execution: { version: 1, units: { test: { evidence_type: "test" } } },
}
const options = { baseURL, sessionId: session }
const created = await createTask(state, session, options)
assert.equal(created.success, true, JSON.stringify(created))
assert.deepEqual(await saveGoalState(state, session, options), { success: true, revision: 1 })
const result = await runProjectCommand(state, session, "test", "0123456789abcdef0123456789abcdef", options)
assert.equal(result.success, true, result.error)
assert.equal(result.exit_code, 0)
const receipt = result.verification_receipt
assert.ok(receipt, "Successful project command must have a verification receipt")
assert.equal(receipt.task_id, taskId)
assert.equal(receipt.criterion, "test")
assert.equal(receipt.evidence_type, "test")
assert.equal(receipt.passed, true)
assert.ok(receipt.receipt_id)
assert.ok(receipt.evidence_id)
const completed = await completeTask(state, {
  ...options,
  onMutationStart: async () => {
    const intent = { ...state, _hubRevision: 1, status: "BLOCKED", outcomeUnknown: true,
      pendingOperation: "task_complete", pendingEventId: "successful-turn" }
    assert.deepEqual(await saveGoalState(intent, session, options), { success: true, revision: 2 })
    return true
  },
})
assert.equal(completed.success, true, completed.error)
assert.equal(completed.task.status, "completed")
assert.equal(completed.task.task_id, taskId)
assert.equal(completed.task.verification_receipts.test, receipt.receipt_id)
const recovered = await getGoalStateForSession(session, root, { baseURL })
assert.equal(recovered.success, true, recovered.error)
assert.equal(recovered.state.status, "DONE")
assert.equal(recovered.state.turns, 1)
assert.equal(recovered.state._hubRevision, 2)
assert.deepEqual(recovered.state.eventIds, ["successful-turn"])
assert.equal(recovered.state.pendingOperation, undefined)
assert.deepEqual(await getGoalStateForSession(session, root, { baseURL }), recovered)
"""
    subprocess.run(
        ["node", "--input-type=module", "-e", script, str(root),
         f"http://127.0.0.1:{app.config['server']['port']}"],
        cwd=Path(__file__).resolve().parents[1] / "tools" / "opencode_goal",
        check=True, timeout=60,
    )


@pytest.mark.skipif(os.name != "nt", reason="Managed broker requires a Windows repository path")
def test_managed_goal_checkpoint_rejects_stale_digest(live_api, tmp_path):
    app, _ = live_api
    root = str(tmp_path / "project")
    listener = opencode_pipe_broker.WindowsOpenCodePipeListener(
        session_id="a" * 32, appcontainer_sid="S-1-15-2-42", windows_session_id=1,
        secret=b"s" * 32, hub_port=app.config["server"]["port"], hub_api_token=None,
        repository_root=root,
    )

    def call(action, **fields):
        response = _managed_goal_call(action, listener.mcp_goal_task_handler, root=root, fields=fields)
        return response["result"]["structuredContent"]

    contract = {
        "goal": GOAL_BINDING["expected_binding"]["goal"],
        "acceptance_criteria": GOAL_BINDING["expected_criteria"],
        "slo_profile": {"verified_execution": {"version": 1, "units": {
            "pytest-critical": {"evidence_type": "test"},
        }}},
    }
    created = call("create", contract=contract, idempotency_key="create-cas")
    assert created["success"], created
    claimed = call("claim")
    assert claimed["success"], claimed
    task = call("get")["task"]
    fields = {**GOAL_BINDING, "expected_root": root, "attempt_fence": claimed["attempt_fence"],
              "expected_revision": task["checkpoint_revision"]}
    saved = call("checkpoint", checkpoint={"phase": "kept"}, **fields)
    assert saved["success"], saved
    assert call("get")["task"]["checkpoint_revision"] != task["checkpoint_revision"]
    fields.update(attempt_fence=saved["attempt_fence"], idempotency_key="stale-cas")
    stale = call("checkpoint", checkpoint={"phase": "stale"}, **fields)
    assert stale["status_code"] == 409, stale
    assert call("get")["task"]["checkpoint"]["phase"] == "kept"
