import assert from "node:assert/strict"
import test from "node:test"

import { createGoal } from "./core.js"
import { cancelTask, completeTask, createTask, getCompletedTask } from "./transport.js"

test("task creation rejects a response without the v2 task-scope binding", async () => {
  const root = "C:\\workspace"
  const state = createGoal({
    goal: "verify task binding",
    taskId: "task-opencode-1",
    root,
    criteria: ["verified"],
  })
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

test("task creation accepts the confirmed v2 task-scope binding", async () => {
  const root = "C:\\workspace"
  const state = createGoal({
    goal: "verify task binding",
    taskId: "task-opencode-2",
    root,
    criteria: ["verified"],
  })
  const task = {
    task_id: state.taskId,
    status: "planned",
    owner: "opencode-local",
    context: { session_id: "session-2" },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: root } } },
  }

  const result = await createTask(state, "session-2", {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async () => new Response(JSON.stringify({ success: true, task }), { status: 200 }),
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
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: root } } },
  }

  const result = await cancelTask(state, sessionId, {
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      request = { url, init, payload: JSON.parse(init.body) }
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
<<<<<<< HEAD
<<<<<<< HEAD
  assert.equal(request.payload.expected_root, root)
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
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
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: root } } },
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
  assert.deepEqual(requests[0].payload, { action: "get", root, task_id: state.taskId })
  assert.deepEqual(requests[1].payload, { action: "completion", root, task_id: state.taskId })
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
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: root } } },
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
    checkpoint: { state_data: { _agent_task_scope: { version: 2, repo_root: root } } },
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

  const result = await completeTask(state, {
    sessionId,
    baseURL: "http://127.0.0.1:28894",
    fetchImpl: async (url, init) => {
      requests.push({ url, payload: JSON.parse(init.body) })
      return new Response(JSON.stringify(responses.shift()), { status: 200 })
    },
  })

  assert.equal(result.success, true)
  assert.equal(requests.length, 2)
  assert.deepEqual(requests[0].payload, { action: "completion", root, task_id: state.taskId })
<<<<<<< HEAD
<<<<<<< HEAD
  assert.match(requests[1].payload.idempotency_key, /^opencode-goal-complete-[a-f0-9]{32}$/)
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
  assert.deepEqual(requests[1].payload, {
    action: "complete",
    root,
    task_id: state.taskId,
    expected_criteria: state.criteria,
    expected_binding: { goal: state.goal, session_id: sessionId },
<<<<<<< HEAD
<<<<<<< HEAD
    expected_root: root,
    idempotency_key: requests[1].payload.idempotency_key,
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
  })
})
