import test from "node:test"
import assert from "node:assert/strict"
import { completeTask, createTask, getBoundTask, runProjectCommand } from "../../tools/opencode_goal/transport.js"

const state = {
  goal: "Run configured validation",
  taskId: "task-opencode-transport",
  root: "C:\\repo",
  criteria: ["test"],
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
    context: { session_id: sessionID },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: state.root } } },
  }
}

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
  const { checkpointTask } = await import("../../tools/opencode_goal/transport.js?checkpoint-test")
  assert.equal(typeof checkpointTask, "function")

  const sessionID = "ses-opencode-checkpoint"
  const current = {
    ...task("active", sessionID),
    checkpoint_revision: "e".repeat(64),
    checkpoint: {
      phase: "implementation",
      next_action: "continue",
      affected_paths: ["src/main.py"],
      evidence_ids: ["evidence-current"],
      blockers: [],
      state_data: { _agent_task_scope: { version: 2, repo_root: state.root }, operator_note: "preserve me" },
    },
  }
  const fence = {
    resource: "C:\\state\\agent_state.db",
    work_id: state.taskId,
    attempt_id: "f".repeat(32),
    owner_id: "opencode-local:client-instance",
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

  const result = await checkpointTask(state, sessionID, {
    baseURL: "http://127.0.0.1:11435", fetchImpl,
    checkpointState: { status: "CONTINUE", turns: 2, maxTurns: 4, epoch: "epoch-2", reason: "more work", eventIds: ["event-2"] },
  })

  assert.equal(result.success, true)
  const saved = calls.find((payload) => payload.action === "checkpoint")
  assert.equal(saved.expected_revision, "e".repeat(64))
  assert.equal(saved.session_id, sessionID)
  assert.deepEqual(saved.expected_binding, { goal: state.goal, session_id: sessionID })
  assert.equal(saved.expected_root, state.root)
  assert.deepEqual(saved.expected_criteria, state.criteria)
  assert.deepEqual(saved.attempt_fence, fence)
  assert.equal(saved.checkpoint.phase, "implementation")
  assert.deepEqual(saved.checkpoint.affected_paths, ["src/main.py"])
  assert.equal(saved.checkpoint.state_data.operator_note, "preserve me")
  assert.deepEqual(saved.checkpoint.state_data._opencode_goal, {
    version: 1, status: "CONTINUE", turns: 2, max_turns: 4, epoch: "epoch-2",
    reason: "more work", event_ids: ["event-2"],
  })
  assert.equal(Object.hasOwn(saved.checkpoint.state_data._opencode_goal, "goal"), false)
  assert.equal(Object.hasOwn(saved.checkpoint.state_data._opencode_goal, "prompt"), false)
})

test("goal transport adopts a renewed fence from an error response without exposing it", async () => {
  const { checkpointTask } = await import("../../tools/opencode_goal/transport.js?renewal-test")
  const sessionID = "ses-opencode-renewal"
  const originalNow = Date.now
  let now = 1_100
  Date.now = () => now * 1000
  let current = {
    ...task("active", sessionID),
    checkpoint_revision: "a".repeat(64),
    checkpoint: {
      phase: "implementation", next_action: "continue", affected_paths: [],
      evidence_ids: [], blockers: [],
      state_data: { _agent_task_scope: { version: 2, repo_root: state.root } },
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
      current = { ...current, checkpoint_revision: "b".repeat(64), checkpoint: payload.checkpoint }
      return new Response(JSON.stringify({
        success: true, task: current,
        attempt_fence: { ...payload.attempt_fence, expires_at: now + 300 },
      }))
    }
    throw new Error(`unexpected action: ${payload.action}`)
  }
  const options = { baseURL: "http://127.0.0.1:11435", fetchImpl }
  const snapshot = turns => ({
    status: "CONTINUE", turns, maxTurns: 4, epoch: "epoch-renewal", reason: "continue", eventIds: [],
  })

  try {
    const first = await checkpointTask(state, sessionID, { ...options, checkpointState: snapshot(1) })
    assert.equal(first.success, false)
    assert.equal(Object.hasOwn(first, "attempt_fence"), false)
    now = 1_301
    const second = await checkpointTask(state, sessionID, { ...options, checkpointState: snapshot(2) })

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
    { arguments: { action: "get", root: state.root, task_id: state.taskId, session_id: sessionID }, sessionID },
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
      session_id: sessionID, alias: "test", request_id: requestID, attempt_fence: calls[1].arguments.attempt_fence,
    },
    sessionID,
  })
  assert.equal(calls[1].arguments.attempt_fence.fencing_token, 1)
})
