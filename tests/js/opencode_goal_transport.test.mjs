import test from "node:test"
import assert from "node:assert/strict"
import { completeTask, createTask, getBoundTask, getCompletedTask, runProjectCommand } from "../../tools/opencode_goal/transport.js"

const state = {
  goal: "Run configured validation",
  taskId: "task-opencode-transport",
  root: "C:\\repo",
  criteria: ["test"],
  verified_execution: { version: 1, units: { test: { evidence_type: "test" } } },
  maxTurns: 4,
  turns: 0,
  status: "CONTINUE",
  reason: "goal created",
  observations: [],
  eventIds: [],
  epoch: "epoch-1",
}

function task(status, sessionID) {
  return {
    task_id: state.taskId,
    status,
    owner: "opencode-local",
    repo_root: state.root,
    context: { session_id: sessionID },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
  }
}

function taskScope(repoRoot) {
  return { version: 4, repo_root: repoRoot, project_id: "fixture-project", worktree_id: "fixture-worktree", snapshot_id: "fixture-snapshot" }
}

test("goal transport rejects missing criterion evidence types before contacting the Hub", async () => {
  const { verified_execution, ...untyped } = state
  let calls = 0
  const options = { baseURL: "http://127.0.0.1:11435", fetchImpl: async () => { calls++ } }
  for (const input of [untyped, { ...untyped, verified_execution: { ...verified_execution, units: {} } }]) {
    await assert.rejects(createTask(input, "ses-opencode-no-evidence", options), /explicit evidence_type/)
  }
  assert.equal(calls, 0)
})

test("goal transport claims and sends one session fence for verification and completion", async () => {
  const sessionID = "ses-opencode-transport"
  const fence = {
    resource: "C:\\state\\agent_state.db",
    work_id: state.taskId,
    attempt_id: "a".repeat(32),
    owner_id: "",
    fencing_token: 1,
    expires_at: 9999999999,
    scope_id: `project:${sessionID}`,
  }
  const calls = []
  let claimedFence
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    calls.push(payload)
    if (payload.action === "create") return new Response(JSON.stringify({ success: true, task: task("planned", sessionID) }))
    if (payload.action === "claim") {
      claimedFence = { ...fence, owner_id: `opencode-local:${payload.client_instance_id}` }
      return new Response(JSON.stringify({ success: true, task: task("planned", sessionID), attempt_fence: claimedFence }))
    }
    if (payload.action === "project_command") return new Response(JSON.stringify({ success: true, verification_receipt: { task_id: state.taskId } }))
    if (payload.action === "completion") return new Response(JSON.stringify({
      success: true,
      completion: { task_id: state.taskId, complete: true, satisfied_criteria: ["test"], unsatisfied_criteria: [], stale_criteria: [] },
    }))
    if (payload.action === "complete") return new Response(JSON.stringify({ success: true, task: task("completed", sessionID) }))
    throw new Error(`unexpected action: ${payload.action}`)
  }
  const options = { baseURL: "http://127.0.0.1:11435", fetchImpl }

  const created = await createTask(state, sessionID, options)
  assert.equal(created.success, true)
  assert.deepEqual(calls[0].contract.slo_profile, { verified_execution: state.verified_execution })
  assert.equal(Object.hasOwn(created, "attempt_fence"), false)
  const claim = calls.find((payload) => payload.action === "claim")
  assert.equal(claim.owner, "opencode-local")
  assert.equal(claim.session_id, sessionID)
  assert.match(claim.client_instance_id, /^[a-f0-9]{32}$/)

  const verified = await runProjectCommand(state, sessionID, "test", "b".repeat(32), options)
  assert.equal(verified.success, true)
  assert.deepEqual(calls.find((payload) => payload.action === "project_command").attempt_fence, claimedFence)

  const completed = await completeTask(state, { ...options, sessionId: sessionID })
  assert.equal(completed.success, true)
  assert.deepEqual(calls.find((payload) => payload.action === "complete").attempt_fence, claimedFence)
})

test("goal resume reacquires a fenced task before returning its binding", async () => {
  const { getBoundTask } = await import("../../tools/opencode_goal/transport.js?resume-test")
  const sessionID = "ses-opencode-resume"
  const calls = []
  const fence = {
    resource: "C:\\state\\agent_state.db",
    work_id: state.taskId,
    attempt_id: "c".repeat(32),
    fencing_token: 2,
    expires_at: 9999999999,
    scope_id: `project:${sessionID}`,
  }
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    calls.push(payload)
    if (payload.action === "get") return new Response(JSON.stringify({ success: true, task: task("active", sessionID) }))
    if (payload.action === "claim") return new Response(JSON.stringify({
      success: true,
      task: task("active", sessionID),
      attempt_fence: { ...fence, owner_id: `opencode-local:${payload.client_instance_id}` },
    }))
    throw new Error(`unexpected action: ${payload.action}`)
  }

  const resumed = await getBoundTask(state, sessionID, { baseURL: "http://127.0.0.1:11435", fetchImpl })
  assert.equal(resumed.success, true)
  assert.deepEqual(calls.map((payload) => payload.action), ["get", "claim"])
  assert.equal(calls[1].session_id, sessionID)
  assert.match(calls[1].client_instance_id, /^[a-f0-9]{32}$/)
  assert.equal(Object.hasOwn(resumed, "attempt_fence"), false)
})

test("goal verification reacquires an expired task fence before command execution", async () => {
  const { createTask: createFreshTask, runProjectCommand: runFreshProjectCommand } = await import("../../tools/opencode_goal/transport.js?expired-test")
  const sessionID = "ses-opencode-expired"
  const calls = []
  let claimCount = 0
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    calls.push(payload)
    if (payload.action === "create") return new Response(JSON.stringify({ success: true, task: task("planned", sessionID) }))
    if (payload.action === "claim") {
      claimCount += 1
      return new Response(JSON.stringify({
        success: true,
        task: task("planned", sessionID),
        attempt_fence: {
          resource: "C:\\state\\agent_state.db",
          work_id: state.taskId,
          attempt_id: String(claimCount).repeat(32),
          owner_id: `opencode-local:${payload.client_instance_id}`,
          fencing_token: claimCount,
          expires_at: claimCount === 1 ? 0 : 9999999999,
          scope_id: `project:${sessionID}`,
        },
      }))
    }
    if (payload.action === "project_command") return new Response(JSON.stringify({ success: true }))
    throw new Error(`unexpected action: ${payload.action}`)
  }
  const options = { baseURL: "http://127.0.0.1:11435", fetchImpl }

  assert.equal((await createFreshTask(state, sessionID, options)).success, true)
  const result = await runFreshProjectCommand(state, sessionID, "test", "d".repeat(32), options)
  assert.equal(result.success, true)
  assert.equal(claimCount, 2)
  assert.equal(calls.find((payload) => payload.action === "project_command").attempt_fence.fencing_token, 2)
})

test("goal checkpoint uses the bound task revision and attempt fence without storing prompts", async () => {
  const { saveGoalState } = await import("../../tools/opencode_goal/transport.js?checkpoint-test")

  const sessionID = "ses-opencode-checkpoint"
  const current = {
    ...task("active", sessionID),
    checkpoint_revision: "a".repeat(64),
    checkpoint: {
      phase: "implementation",
      next_action: "continue",
      affected_paths: ["src/main.py"],
      evidence_ids: ["evidence-current"],
      blockers: [],
      state_data: { _agent_task_scope: taskScope(state.root), operator_note: "preserve me" },
    },
  }
  const fence = {
    resource: "C:\\state\\agent_state.db",
    work_id: state.taskId,
    attempt_id: "f".repeat(32),
    owner_id: `opencode-local:${"c".repeat(32)}`,
    fencing_token: 7,
    expires_at: 9999999999,
    scope_id: `project:${sessionID}`,
  }
  const calls = []
  let savedTask
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    calls.push(payload)
    if (payload.action === "get") return new Response(JSON.stringify({ success: true, task: current }))
    if (payload.action === "claim") return new Response(JSON.stringify({ success: true, task: current, attempt_fence: fence }))
    if (payload.action === "checkpoint") {
      savedTask = { ...current, checkpoint: payload.checkpoint }
      return new Response(JSON.stringify({ success: true, task: savedTask }))
    }
    throw new Error(`unexpected action: ${payload.action}`)
  }

  const checkpointed = { ...state, turns: 2, epoch: "epoch-2", reason: "more work", eventIds: ["event-2"] }
  const result = await saveGoalState(checkpointed, sessionID, {
    baseURL: "http://127.0.0.1:11435", fetchImpl, clientInstanceID: "c".repeat(32),
  })

  assert.equal(result.success, true)
  const saved = calls.find((payload) => payload.action === "checkpoint")
  assert.equal(saved.expected_revision, current.checkpoint_revision)
  assert.equal(saved.session_id, sessionID)
  assert.deepEqual(saved.expected_binding, { goal: state.goal, session_id: sessionID })
  assert.equal(saved.expected_root, state.root)
  assert.deepEqual(saved.expected_criteria, state.criteria)
  assert.deepEqual(saved.attempt_fence, fence)
  assert.equal(saved.checkpoint.phase, "implementation")
  assert.deepEqual(saved.checkpoint.affected_paths, ["src/main.py"])
  assert.equal(saved.checkpoint.state_data.operator_note, "preserve me")
  assert.deepEqual(saved.checkpoint.state_data._opencode_goal, { version: 1, revision: 1, state: checkpointed })
  assert.equal(Object.hasOwn(saved.checkpoint.state_data._opencode_goal.state, "prompt"), false)
})

test("goal transport adopts a renewed fence from an error response without exposing it", async () => {
  const { saveGoalState } = await import("../../tools/opencode_goal/transport.js?renewal-test")
  const sessionID = "ses-opencode-renewal"
  const originalNow = Date.now
  let now = 1_100
  Date.now = () => now * 1000
  let current = {
    ...task("active", sessionID),
    checkpoint_revision: "b".repeat(64),
    checkpoint: {
      phase: "implementation", next_action: "continue", affected_paths: [],
      evidence_ids: [], blockers: [],
      state_data: { _agent_task_scope: taskScope(state.root) },
    },
  }
  const calls = []
  let claims = 0
  let checkpoints = 0
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    calls.push(payload)
    if (payload.action === "get") return new Response(JSON.stringify({ success: true, task: current }))
    if (payload.action === "claim") {
      claims += 1
      if (claims > 1) return new Response(JSON.stringify({
        success: false, error_code: "task_attempt_already_active", mutation_applied: false,
      }), { status: 409 })
      return new Response(JSON.stringify({
        success: true, task: current,
        attempt_fence: {
          resource: "C:\\state\\agent_state.db", work_id: state.taskId,
          attempt_id: "1".repeat(32), owner_id: `opencode-local:${payload.client_instance_id}`,
          fencing_token: 1, expires_at: 1_300, scope_id: `project:${sessionID}`,
        },
      }))
    }
    if (payload.action === "checkpoint") {
      checkpoints += 1
      if (checkpoints === 1) {
        return new Response(JSON.stringify({
          success: false, mutation_applied: false,
          attempt_fence: { ...payload.attempt_fence, expires_at: now + 300 },
        }), { status: 409 })
      }
      current = { ...current, checkpoint_revision: "c".repeat(64), checkpoint: payload.checkpoint }
      return new Response(JSON.stringify({
        success: true, task: current,
        attempt_fence: { ...payload.attempt_fence, expires_at: now + 300 },
      }))
    }
    throw new Error(`unexpected action: ${payload.action}`)
  }
  const options = { baseURL: "http://127.0.0.1:11435", fetchImpl }
  const snapshot = turns => ({
    ...state, turns, epoch: "epoch-renewal", reason: "continue",
  })

  try {
    const first = await saveGoalState(snapshot(1), sessionID, options)
    assert.equal(first.success, false)
    assert.equal(Object.hasOwn(first, "attempt_fence"), false)
    now = 1_301
    const second = await saveGoalState(snapshot(2), sessionID, options)

    assert.equal(second.success, true)
    assert.equal(Object.hasOwn(second, "attempt_fence"), false)
    assert.equal(claims, 1)
    const checkpoints = calls.filter(payload => payload.action === "checkpoint")
    assert.equal(checkpoints.length, 2)
    assert.equal(checkpoints[1].attempt_fence.expires_at, 1_400)
  } finally {
    Date.now = originalNow
  }
})

test("managed goal transport uses task MCP and the same client instance fence", async () => {
  const sessionID = "ses-managed-goal-pipe"
  const clientInstanceID = "c".repeat(32)
  const calls = []
  const goalMcpCall = async (goalArgs, receivedSessionID) => {
    calls.push({ arguments: goalArgs, sessionID: receivedSessionID })
    if (goalArgs.action === "get") return { structuredContent: { success: true, task: task("active", sessionID) } }
    if (goalArgs.action === "claim") return { structuredContent: {
      success: true,
      attempt_fence: {
        resource: "C:\\state\\agent_state.db", work_id: state.taskId,
        attempt_id: "d".repeat(32), owner_id: `opencode-local:${clientInstanceID}`,
        fencing_token: 1, expires_at: 9_999_999_999, scope_id: `project:${sessionID}`,
      },
    } }
    throw new Error(`unexpected action: ${goalArgs.action}`)
  }

  const result = await getBoundTask(state, sessionID, { actor: "opencode-local", clientInstanceID, goalMcpCall })

  assert.equal(result.success, true)
  assert.deepEqual(calls, [
    { arguments: { action: "get", root: state.root, task_id: state.taskId }, sessionID },
    { arguments: { action: "claim", root: state.root, task_id: state.taskId }, sessionID },
  ])
})

test("managed project verification sends request ID inside the bounded MCP call", async () => {
  const sessionID = "ses-managed-project-command"
  const clientInstanceID = "e".repeat(32)
  const calls = []
  const goalMcpCall = async (goalArgs, receivedSessionID) => {
    calls.push({ arguments: goalArgs, sessionID: receivedSessionID })
    if (goalArgs.action === "claim") return { structuredContent: {
      success: true,
      attempt_fence: {
        resource: "C:\\state\\agent_state.db", work_id: state.taskId,
        attempt_id: "f".repeat(32), owner_id: `opencode-local:${clientInstanceID}`,
        fencing_token: 1, expires_at: 9_999_999_999, scope_id: `project:${sessionID}`,
      },
    } }
    if (goalArgs.action === "project_command") return { structuredContent: { success: true, settled: true } }
    throw new Error(`unexpected action: ${goalArgs.action}`)
  }
  const requestID = "a".repeat(32)

  const result = await runProjectCommand(state, sessionID, "test", requestID, {
    actor: "opencode-local", clientInstanceID, goalMcpCall,
  })

  assert.equal(result.success, true)
  assert.deepEqual(calls[1], {
    arguments: {
      action: "project_command", root: state.root, task_id: state.taskId,
      alias: "test", request_id: requestID, attempt_fence: calls[1].arguments.attempt_fence,
    },
    sessionID,
  })
  assert.equal(calls[1].arguments.attempt_fence.fencing_token, 1)
})

test("managed completion recovery verifies receipts using the exact session", async () => {
  const sessionID = "ses-managed-completion-recovery"
  const calls = []
  const result = await getCompletedTask(state, sessionID, {
    goalMcpCall: async (arguments_, receivedSessionID) => {
      calls.push({ arguments: arguments_, sessionID: receivedSessionID })
      const structuredContent = arguments_.action === "get"
        ? { success: true, task: task("completed", sessionID) }
        : { success: true, completion: {
          task_id: state.taskId, complete: true, satisfied_criteria: state.criteria,
          unsatisfied_criteria: [], stale_criteria: [],
        } }
      return { structuredContent }
    },
  })
  assert.equal(result.success, true)
  assert.deepEqual(calls, ["get", "completion"].map(action => ({
    arguments: { action, root: state.root, task_id: state.taskId }, sessionID,
  })))
})

test("managed verification adopts the matching renewed fence and refuses another client", async () => {
  const sessionID = "ses-managed-renewed-fence"
  const clientInstanceID = "1".repeat(32)
  const requestId = "2".repeat(32)
  const fence = {
    resource: "project-owned-fence",
    work_id: state.taskId,
    attempt_id: "3".repeat(32),
    owner_id: `opencode-local:${clientInstanceID}`,
    fencing_token: 4,
    expires_at: 9_999_999_999,
    scope_id: `project:${sessionID}`,
  }
  const renewed = { ...fence, expires_at: fence.expires_at + 1 }
  const calls = []
  const options = {
    clientInstanceID,
    goalMcpCall: async (arguments_, receivedSessionID) => {
      assert.equal(receivedSessionID, sessionID)
      calls.push(arguments_)
      if (arguments_.action === "claim") return { structuredContent: { success: true, attempt_fence: fence } }
      return calls.length === 2
        ? { structuredContent: { success: false, status_code: 409, attempt_fence: renewed } }
        : { structuredContent: { success: true, receipt: "configured-test" } }
    },
  }

  const conflict = await runProjectCommand(state, sessionID, "test", requestId, options)
  assert.deepEqual(conflict, { success: false, status_code: 409 })
  const verified = await runProjectCommand(state, sessionID, "test", requestId, options)
  assert.equal(verified.success, true)
  assert.deepEqual(calls.map(call => call.action), ["claim", "project_command", "project_command"])
  assert.deepEqual(calls.slice(1).map(call => call.request_id), [requestId, requestId])
  assert.deepEqual(calls.slice(1).map(call => call.attempt_fence), [fence, renewed])

  const foreign = await runProjectCommand(state, sessionID, "test", requestId, {
    ...options, clientInstanceID: "4".repeat(32),
  })
  assert.equal(foreign.success, false)
  assert.equal(foreign.verification_unavailable, true)
  assert.equal(calls.at(-1).action, "claim")
  assert.equal(calls.length, 4)
})
