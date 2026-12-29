import assert from "node:assert/strict"
import test from "node:test"

import { createHash } from "node:crypto"
import { createGoal } from "./core.js"
import { cancelTask, completeTask, createTask, getCompletedTask, getGoalStateForSession, saveGoalState } from "./transport.js"

test("terminal recovery reads fresh verification without claiming or writing", async () => {
  const session = "ses_terminal"
  const root = "/project"
  const taskId = "goal-" + createHash("sha256").update(session).digest("hex")
  const state = {
    ...createGoal({ goal: "Verify", root, taskId, criteria: ["test"] }),
    status: "BLOCKED", pendingOperation: "task_complete", outcomeUnknown: true, pendingEventId: "turn",
  }
  const task = {
    task_id: taskId, owner: "opencode-local", repo_root: root, status: "completed",
    context: { session_id: session }, contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root), _opencode_goal: { version: 1, revision: 4, state } } },
  }
  const actions = []
  const completion = { task_id: taskId, complete: true, satisfied_criteria: ["test"], unsatisfied_criteria: [], stale_criteria: ["test"] }
  const load = () => getGoalStateForSession(session, root, { goalMcpCall: async ({ action }) => {
    actions.push(action)
    return { structuredContent: action === "get" ? { success: true, task } : { success: true, completion } }
  } })
  assert.equal((await load()).state.status, "BLOCKED")
  completion.stale_criteria = []
  const result = await load()
  assert.equal(result.state.status, "DONE")
  assert.equal(result.state.turns, 1)
  assert.deepEqual(await load(), result)
  task.status = "cancelled"
  assert.equal((await load()).state.status, "CANCELLED")
  assert.deepEqual(actions, ["get", "completion", "get", "completion", "get", "completion", "get"])
})

function taskScope(repoRoot) {
  return { version: 4, repo_root: repoRoot, project_id: "fixture-project", worktree_id: "fixture-worktree", snapshot_id: "fixture-snapshot" }
}

function confirmedFence({ task_id, session_id, client_instance_id }) {
  return {
    resource: "project-owned-fence",
    work_id: task_id,
    attempt_id: "a".repeat(32),
    owner_id: `opencode-local:${client_instance_id}`,
    fencing_token: 1,
    expires_at: 9_999_999_999,
    scope_id: `project:${session_id}`,
  }
}

test("checkpoint accepts only a confirmed write for the submitted state and session", async () => {
  const root = "C:\\workspace"
  const sessionId = "checkpoint-session"
  const clientInstanceID = "e".repeat(32)
  const state = createGoal({ goal: "Keep progress", taskId: "checkpoint-task", root, criteria: ["verified"] })
  const task = {
    task_id: state.taskId, owner: "opencode-local", repo_root: root, context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint_revision: "0".repeat(64), checkpoint: { state_data: {
      _agent_task_scope: taskScope(root), _verified_execution_critic_review: { findings: [] },
    } },
  }
  async function save(change) {
    return saveGoalState(state, sessionId, {
      clientInstanceID,
      goalMcpCall: async payload => {
        if (payload.action === "get") return { structuredContent: { success: true, task } }
        if (payload.action === "claim") return { structuredContent: { success: true, attempt_fence: confirmedFence({
          task_id: state.taskId, session_id: sessionId, client_instance_id: clientInstanceID,
        }) } }
        assert.equal(Object.hasOwn(payload.checkpoint.state_data, "_verified_execution_critic_review"), false)
        const saved = { ...task, checkpoint_revision: "1".repeat(64), checkpoint: structuredClone(payload.checkpoint) }
        return { structuredContent: change(saved) }
      },
    })
  }
  assert.deepEqual(await save(task => ({ success: true, task })), { success: true, revision: 1 })
  const conflict = await save(() => ({ success: false, status_code: 409, mutation_applied: false }))
  assert.equal(conflict.conflict, true)
  for (const change of [
    () => ({ success: false, status_code: 409, outcome_unknown: true }),
    saved => ({ success: true, task: { ...saved, context: { session_id: "other" } } }),
    saved => ({ success: true, task: { ...saved, owner: "other" } }),
    saved => {
      saved.checkpoint.state_data._opencode_goal.state.turns++
      return { success: true, task: saved }
    },
  ]) {
    const result = await save(change)
    assert.equal(result.outcome_unknown, true)
    assert.equal(result.success, false)
    assert.equal(result.conflict, undefined)
  }
})

test("task creation rejects a response without the v4 task-scope binding", async () => {
  const root = "C:\\workspace"
  const state = { ...createGoal({
    goal: "verify task binding",
    taskId: "task-opencode-1",
    root,
    criteria: ["verified"],
  }), verified_execution: { version: 1, units: { verified: { evidence_type: "test" } } } }
  const task = {
    task_id: state.taskId,
    status: "planned",
    owner: "opencode-local",
    context: { session_id: "session-1" },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: { version: 1, repo_root: root } } },
  }

  const result = await createTask(state, "session-1", {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async () => new Response(JSON.stringify({ success: true, task }), { status: 200 }),
  })

  assert.equal(result.success, false)
  assert.equal(result.outcome_unknown, true)
  assert.equal(result.error, "Agent OS creation outcome is not confirmed")
})

test("task creation accepts the confirmed v4 task-scope binding", async () => {
  const root = "C:\\workspace"
  const state = { ...createGoal({
    goal: "verify task binding",
    taskId: "task-opencode-2",
    root,
    criteria: ["verified"],
  }), verified_execution: { version: 1, units: { verified: { evidence_type: "test" } } } }
  const task = {
    task_id: state.taskId,
    status: "planned",
    owner: "opencode-local",
    repo_root: root,
    context: { session_id: "session-2" },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root) } },
  }

  const result = await createTask(state, "session-2", {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (_url, init) => {
      const payload = JSON.parse(init.body)
      const result = payload.action === "claim"
        ? { success: true, attempt_fence: confirmedFence(payload) }
        : { success: true, task }
      return new Response(JSON.stringify(result), { status: 200 })
    },
  })

  assert.equal(result.success, true)
  assert.equal(result.task.task_id, state.taskId)
})

test("task cancellation sends the exact binding and accepts only its confirmed terminal state", async () => {
  const root = "C:\\workspace"
  const sessionId = "cancel-session"
  const state = createGoal({
    goal: "cancel bound task",
    taskId: "task-cancel-1",
    root,
    criteria: ["verified", "scoped"],
  })
  let request
  const task = {
    task_id: state.taskId,
    status: "cancelled",
    owner: "opencode-local",
    repo_root: root,
    context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root) } },
  }

  const result = await cancelTask(state, sessionId, {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      const payload = JSON.parse(init.body)
      if (payload.action === "claim") {
        return new Response(JSON.stringify({ success: true, attempt_fence: confirmedFence(payload) }), { status: 200 })
      }
      request = { url, init, payload }
      return new Response(JSON.stringify({ success: true, task }), { status: 200 })
    },
  })

  assert.equal(result.success, true)
  assert.equal(request.url, "http://127.0.0.1:28894/api/agent-state/tasks")
  assert.equal(request.payload.action, "transition")
  assert.equal(request.payload.status, "cancelled")
  assert.equal(request.payload.root, root)
  assert.equal(request.payload.task_id, state.taskId)
  assert.deepEqual(request.payload.expected_binding, { goal: state.goal, session_id: sessionId })
  assert.equal(request.payload.expected_root, root)
  assert.deepEqual(request.payload.expected_criteria, state.criteria)
  assert.equal(request.payload.idempotency_key.length, "goal-cancel-".length + 32)
  assert.equal(request.init.headers["X-LocalAI-Request-ID"].length, 32)
})

test("completed-task recovery requires fresh receipts for the exact task binding", async () => {
  const root = "C:\\workspace"
  const sessionId = "completed-session"
  const state = createGoal({
    goal: "recover completed task",
    taskId: "task-completed-1",
    root,
    criteria: ["tests passed", "receipt bound"],
  })
  const task = {
    task_id: state.taskId,
    status: "completed",
    owner: "opencode-local",
    repo_root: root,
    context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root) } },
  }
  const requests = []
  const responses = [
    { success: true, task },
    {
      success: true,
      completion: {
        task_id: state.taskId,
        complete: true,
        satisfied_criteria: state.criteria,
        unsatisfied_criteria: [],
        stale_criteria: [],
      },
    },
  ]

  const result = await getCompletedTask(state, sessionId, {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      requests.push({ url, payload: JSON.parse(init.body) })
      return new Response(JSON.stringify(responses.shift()), { status: 200 })
    },
  })

  assert.equal(result.success, true)
  assert.equal(requests.length, 2)
  assert.equal(requests[0].payload.action, "get")
  assert.deepEqual(requests[0].payload, { action: "get", root, task_id: state.taskId, session_id: sessionId })
  assert.deepEqual(requests[1].payload, { action: "completion", root, task_id: state.taskId, session_id: sessionId })
})

test("completed-task recovery rejects another session before checking receipts", async () => {
  const root = "C:\\workspace"
  const state = createGoal({
    goal: "reject another session",
    taskId: "task-completed-other-session",
    root,
    criteria: ["tests passed"],
  })
  let requestCount = 0
  const task = {
    task_id: state.taskId,
    status: "completed",
    owner: "opencode-local",
    repo_root: root,
    context: { session_id: "different-session" },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root) } },
  }

  const result = await getCompletedTask(state, "requested-session", {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async () => {
      requestCount += 1
      return new Response(JSON.stringify({ success: true, task }), { status: 200 })
    },
  })

  assert.equal(result.success, false)
  assert.equal(result.error, "existing task binding could not be verified")
  assert.equal(requestCount, 1)
})

test("stale completion receipts block task mutation", async () => {
  const root = "C:\\workspace"
  const sessionId = "stale-receipt-session"
  const state = createGoal({
    goal: "reject stale completion",
    taskId: "task-stale-receipt",
    root,
    criteria: ["tests passed"],
  })
  const requests = []
  let mutationStarts = 0

  const result = await completeTask(state, {
    sessionId,
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      requests.push({ url, payload: JSON.parse(init.body) })
      return new Response(JSON.stringify({
        success: true,
        completion: {
          task_id: state.taskId,
          complete: true,
          satisfied_criteria: state.criteria,
          unsatisfied_criteria: [],
          stale_criteria: ["tests passed"],
        },
      }), { status: 200 })
    },
    onMutationStart: async () => { mutationStarts += 1; return true },
  })

  assert.equal(result.success, false)
  assert.equal(result.error, "Agent OS verification incomplete")
  assert.equal(requests.length, 1)
  assert.equal(requests[0].url, "http://127.0.0.1:28894/api/agent-state/verification")
  assert.equal(mutationStarts, 0)
})

test("task completion sends the session binding only after fresh receipt validation", async () => {
  const root = "C:\\workspace"
  const sessionId = "complete-session"
  const state = createGoal({
    goal: "complete only after verification",
    taskId: "task-complete-1",
    root,
    criteria: ["tests passed"],
  })
  const task = {
    task_id: state.taskId,
    status: "completed",
    owner: "opencode-local",
    context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(root) } },
  }
  const requests = []
  const responses = [
    {
      success: true,
      completion: {
        task_id: state.taskId,
        complete: true,
        satisfied_criteria: state.criteria,
        unsatisfied_criteria: [],
        stale_criteria: [],
      },
    },
    { success: true, task },
  ]

  const clientInstanceID = "c".repeat(32)
  const fence = {
    resource: "agent-state", work_id: state.taskId, attempt_id: "a".repeat(32),
    owner_id: "opencode-local:" + clientInstanceID, fencing_token: 1,
    expires_at: 9_999_999_999, scope_id: "project:" + sessionId,
  }
  const result = await completeTask(state, {
    sessionId, clientInstanceID,
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      const payload = JSON.parse(init.body)
      requests.push({ url, payload })
      const response = payload.action === "claim" ? { success: true, attempt_fence: fence } : responses.shift()
      return new Response(JSON.stringify(response), { status: 200 })
    },
  })

  assert.equal(result.success, true)
  assert.equal(requests.length, 3)
  assert.deepEqual(requests[0].payload, { action: "completion", root, task_id: state.taskId, session_id: sessionId })
  assert.deepEqual(requests[1].payload, {
    action: "claim", root, task_id: state.taskId, owner: "opencode-local", session_id: sessionId, client_instance_id: clientInstanceID,
  })
  assert.match(requests[2].payload.idempotency_key, /^opencode-goal-complete-[a-f0-9]{32}$/)
  assert.deepEqual(requests[2].payload, {
    action: "complete",
    root,
    task_id: state.taskId,
    expected_criteria: state.criteria,
    expected_binding: { goal: state.goal, session_id: sessionId },
    expected_root: root,
    attempt_fence: fence,
    idempotency_key: requests[2].payload.idempotency_key,
  })
})
