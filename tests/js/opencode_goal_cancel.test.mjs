import test from "node:test"
import assert from "node:assert/strict"
import { makeGoalController } from "../../tools/opencode_goal/index.js"

function taskScope(repoRoot) {
  return { version: 4, repo_root: repoRoot, project_id: "fixture-project", worktree_id: "fixture-worktree", snapshot_id: "fixture-snapshot" }
}

function fixture(interruptSession, controllerOptions = {}) {
  const state = {
    goal: "check cancellation",
    taskId: "task-1",
    root: "C:\\repo",
    criteria: ["task remains receipt gated"],
    maxTurns: 4,
    turns: 0,
    status: "CONTINUE",
    reason: "goal created",
    observations: [],
    eventIds: [],
    epoch: "epoch-1",
  }
  const values = new Map([["goal:session-1", state]])
  const checkpointCalls = []
  const promptCalls = []
  const ctx = {
    storage: {
      get: async (key) => values.get(key),
      set: async (key, value) => values.set(key, value),
    },
    session: {
      get: async () => ({ location: { directory: state.root } }),
      prompt: async (payload) => {
        promptCalls.push(payload.text)
        return { id: payload.id, sessionID: payload.sessionID, type: "user", payload: { text: payload.text } }
      },
    },
  }
  return { state, values, checkpointCalls, promptCalls, controller: makeGoalController(ctx, {
    resolveRoot: async (root) => root,
    transport: { baseURL: "http://127.0.0.1:28894", fetchImpl: async () => { throw new Error("unexpected goal transport") } },
    getGoalStateImpl: async () => ({ success: false, not_found: true }),
    saveGoalStateImpl: async (checkpointState, sessionID) => {
      checkpointCalls.push({ sessionID, checkpointState })
      return { success: true, revision: checkpointCalls.length }
    },
    interruptSession,
    ...controllerOptions,
  }) }
}

test("goal cancel interrupts OpenCode, then records exact Agent OS task cancellation", async () => {
  const calls = []
  const { state, controller } = fixture(async (sessionID) => {
    calls.push(`interrupt:${sessionID}`)
    return { data: { interrupted: true } }
  }, {
    cancelTaskImpl: async (current, sessionID) => {
      calls.push(`cancel:${sessionID}`)
      return {
        success: true,
        task: {
          task_id: current.taskId,
          status: "cancelled",
          owner: "opencode-local",
          repo_root: current.root,
          context: { session_id: sessionID },
          contract: { goal: current.goal, acceptance_criteria: current.criteria },
          checkpoint: { state_data: { _agent_task_scope: taskScope(current.root) } },
        },
      }
    },
  })

  const result = await controller.cancel("session-1")

  assert.deepEqual(calls, ["interrupt:session-1", "cancel:session-1"])
  assert.equal(result.status, "CANCELLED")
  assert.match(result.reason, /Agent OS task cancelled/i)
})

test("goal start checkpoints its bound task before admitting the first prompt", async () => {
  const order = []
  const { values, controller, promptCalls } = fixture(undefined, {
    createTaskImpl: async () => { order.push("task-create"); return { success: true } },
    saveGoalStateImpl: async (checkpointState, sessionID) => {
      if (checkpointState.pendingOperation === "task_create") return { success: false, not_found: true }
      order.push({ sessionID, status: checkpointState.status, pending: checkpointState.pendingOperation, prompts: promptCalls.length })
      return { success: true, revision: order.length }
    },
  })
  values.delete("goal:session-1")

  const result = await controller.start("session-1", { goal: "Run validation", criteria: ["tests pass"],
    verified_execution: { version: 1, units: { "tests pass": { evidence_type: "test" } } } })

  assert.deepEqual(order, [
    "task-create",
    { sessionID: "session-1", status: "CONTINUE", pending: undefined, prompts: 0 },
    { sessionID: "session-1", status: "BLOCKED", pending: "prompt_admission", prompts: 0 },
    { sessionID: "session-1", status: "CONTINUE", pending: undefined, prompts: 1 },
  ])
  assert.equal(promptCalls.length, 1)
  assert.equal(result.status, "CONTINUE")
})

test("goal cancel blocks when OpenCode cannot confirm interruption", async () => {
  const { controller } = fixture(async () => ({ data: { interrupted: false } }))

  const result = await controller.cancel("session-1")

  assert.equal(result.status, "BLOCKED")
  assert.equal(result.outcomeUnknown, true)
})

test("goal pause interrupts an active OpenCode session before pausing", async () => {
  const calls = []
  const { controller, checkpointCalls } = fixture(async (sessionID) => {
    calls.push(sessionID)
    return { data: { interrupted: true } }
  })

  const result = await controller.pause("session-1")

  assert.deepEqual(calls, ["session-1"])
  assert.equal(result.status, "PAUSED")
  assert.equal(checkpointCalls[0].sessionID, "session-1")
  assert.equal(checkpointCalls[0].checkpointState.status, "PAUSED")
})

test("goal pause blocks when its Hub checkpoint outcome is unknown", async () => {
  let authoritative
  let proposed
  let saves = 0
  const getGoalStateImpl = async () => ({ success: true, state: authoritative })
  const saveGoalStateImpl = async (state) => {
    proposed = state
    saves++
    return { success: false, outcome_unknown: true }
  }
  const fixtureOptions = { getGoalStateImpl, saveGoalStateImpl }
  const { controller, state, values } = fixture(async () => ({ data: { interrupted: true } }), fixtureOptions)
  authoritative = { ...state, _hubRevision: 7 }

  const result = await controller.pause("session-1")
  assert.equal(result.status, "BLOCKED")
  assert.equal(result.outcomeUnknown, true)
  assert.equal(result.pendingOperation, "task_checkpoint")
  assert.equal(result._hubRevision, 7)
  const restarted = fixture(undefined, fixtureOptions)
  restarted.values.set("goal:session-1", values.get("goal:session-1"))
  assert.equal((await restarted.controller.status("session-1")).status, "BLOCKED")
  assert.equal((await restarted.controller.resume("session-1")).status, "BLOCKED")
  assert.equal(saves, 1)
  authoritative = { ...proposed, _hubRevision: 8 }
  assert.equal((await restarted.controller.status("session-1")).status, "PAUSED")
})

test("goal pause blocks when OpenCode cannot confirm interruption", async () => {
  const { controller } = fixture(async () => ({ data: { interrupted: false } }))

  const result = await controller.pause("session-1")

  assert.equal(result.status, "BLOCKED")
  assert.equal(result.outcomeUnknown, true)
})

test("goal pause does not interrupt a terminal session", async () => {
  const calls = []
  const { state, controller } = fixture(async (sessionID) => {
    calls.push(sessionID)
    return { data: { interrupted: true } }
  })
  state.status = "DONE"

  const result = await controller.pause("session-1")

  assert.deepEqual(calls, [])
  assert.equal(result.status, "DONE")
})

test("goal verification retries an unknown request with the same idempotency key", async () => {
  const calls = []
  const { controller, values } = fixture(undefined, {
    getBoundTaskImpl: async () => ({ success: true }),
    runProjectCommandImpl: async (_state, sessionID, alias, requestId) => {
      calls.push({ sessionID, alias, requestId })
      return calls.length === 1
        ? { success: false, outcome_unknown: true }
        : { success: true, receipt: { passed: true } }
    },
  })

  const first = await controller.verifyProject("session-1", "pytest")
  const second = await controller.verifyProject("session-1", "pytest")

  assert.equal(first.outcome_unknown, true)
  assert.equal(second.success, true)
  assert.equal(calls.length, 2)
  assert.equal(calls[0].requestId, calls[1].requestId)
  assert.deepEqual(calls[1], { ...calls[0], alias: "pytest" })
  assert.equal(values.get("goal:session-1").verification.status, "settled")
})

test("goal resume reconciles a pending verification without repeating its command", async () => {
  const calls = []
  const { state, values, controller } = fixture(undefined, {
    getBoundTaskImpl: async () => ({ success: true }),
    runProjectCommandImpl: async (_state, sessionID, alias, requestId) => {
      calls.push({ sessionID, alias, requestId })
      return { success: true, receipt: { passed: true } }
    },
  })
  state.status = "BLOCKED"
  state.outcomeUnknown = true
  state.reason = "verification outcome is unknown"
  state.epoch = "epoch-after-interruption"
  state.verification = {
    status: "pending", requestId: "a".repeat(32), alias: "pytest", root: state.root,
    taskId: state.taskId, sessionId: "session-1", epoch: "epoch-before-interruption",
  }

  const result = await controller.resume("session-1")

  assert.equal(calls.length, 1)
  assert.equal(calls[0].requestId, "a".repeat(32))
  assert.equal(result.status, "PAUSED")
  assert.equal(result.outcomeUnknown, undefined)
  assert.equal(values.get("goal:session-1").verification.status, "settled")
})

test("goal resume does not reconcile completion from a different session binding", async () => {
  const { state, values, controller } = fixture(undefined, {
    getCompletedTaskImpl: async () => ({
      success: true,
      task: {
        task_id: state.taskId,
        status: "completed",
        owner: "opencode-local",
        repo_root: state.root,
        context: { session_id: "another-session" },
        contract: { goal: state.goal, acceptance_criteria: state.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
      },
    }),
  })
  values.set("goal:session-1", {
    ...state,
    status: "BLOCKED",
    outcomeUnknown: true,
    pendingOperation: "task_complete",
    pendingEventId: "event-complete-1",
  })

  const result = await controller.resume("session-1")

  assert.equal(result.status, "BLOCKED")
  assert.equal(result.outcomeUnknown, true)
  assert.equal(result.pendingOperation, "task_complete")
})

test("goal resume reconciles completion only from the exact completed task binding", async () => {
  const { state, values, controller } = fixture(undefined, {
    getCompletedTaskImpl: async () => ({
      success: true,
      task: {
        task_id: state.taskId,
        status: "completed",
        owner: "opencode-local",
        repo_root: state.root,
        context: { session_id: "session-1" },
        contract: { goal: state.goal, acceptance_criteria: state.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
      },
    }),
  })
  values.set("goal:session-1", {
    ...state,
    status: "BLOCKED",
    outcomeUnknown: true,
    pendingOperation: "task_complete",
    pendingEventId: "event-complete-1",
  })

  const result = await controller.resume("session-1")

  assert.equal(result.status, "DONE")
  assert.equal(result.pendingOperation, undefined)
  assert.equal(result.outcomeUnknown, undefined)
})


test("goal completion reaches DONE only after exact Agent OS confirmation", async () => {
  const { state, values, controller } = fixture(undefined, {
    getBoundTaskImpl: async (current, sessionID) => ({
      success: true,
      task: {
        task_id: current.taskId,
        status: "active",
        owner: "opencode-local",
        repo_root: current.root,
        context: { session_id: sessionID },
        contract: { goal: current.goal, acceptance_criteria: current.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(current.root) } },
      },
    }),
    completeTaskImpl: async (current, options) => ({
      success: true,
      task: {
        task_id: current.taskId,
        status: "completed",
        owner: "opencode-local",
        repo_root: current.root,
        context: { session_id: options.sessionId },
        contract: { goal: current.goal, acceptance_criteria: current.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(current.root) } },
      },
    }),
  })

  await controller.settle({
    id: "event-complete-1",
    type: "session.execution.succeeded",
    data: { sessionID: "session-1" },
  })

  assert.equal(values.get("goal:session-1").status, "DONE")
})

test("goal stays blocked when Agent OS completion verification is unavailable", async () => {
  const { values, controller } = fixture(undefined, {
    getBoundTaskImpl: async () => ({ success: true, task: { checkpoint: {} } }),
    completeTaskImpl: async () => ({ success: false, verification_unavailable: true }),
  })

  await controller.settle({
    id: "event-complete-2",
    type: "session.execution.succeeded",
    data: { sessionID: "session-1" },
  })

  assert.equal(values.get("goal:session-1").status, "BLOCKED")
})
