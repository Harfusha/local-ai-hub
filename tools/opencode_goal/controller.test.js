import assert from "node:assert/strict"
import test from "node:test"

import { makeGoalController } from "./index.js"
import { createGoal } from "./core.js"
import { saveGoalState } from "./transport.js"
import terminal from "./tui.js"
import { GoalStatus } from "./rpc.js"

test("goal status shows only a known session and releases its subscription", () => {
  const notices = []
  let receive
  const stop = () => { receive = undefined }
  const cleanup = terminal.setup({
    client: { rpc(definition) {
      assert.equal(definition, GoalStatus)
      return { events: { on(name, callback) {
        assert.equal(name, "status")
        receive = callback
        return stop
      } } }
    } },
    data: { session: { get: (id) => id === "known" ? { id } : undefined } },
    ui: { toast: { show: (notice) => notices.push(notice) } },
  })
  receive({ data: { sessionID: "other", status: "BLOCKED" } })
  receive({ data: { sessionID: "known", status: "CONTINUE", turns: 0, maxTurns: 3 } })
  assert.deepEqual(notices, [
    { sessionID: "known", title: "Local AI Hub", message: "CONTINUE · 0/3", variant: "info" },
  ])
  cleanup()
  assert.equal(receive, undefined)
})

function taskScope(repoRoot) {
  return { version: 4, repo_root: repoRoot, project_id: "fixture-project", worktree_id: "fixture-worktree", snapshot_id: "fixture-snapshot" }
}

function fixture(
  cancelTaskImpl = async () => ({ success: true, task: { task_id: "task-1", status: "cancelled" } }),
  getCancelledTaskImpl = async () => ({ success: false }),
  interruptSession = async () => ({ interrupted: true }),
  getCompletedTaskImpl = async () => ({ success: false }),
  getBoundTaskImpl = async () => ({ success: false }),
  sessionContext = async () => [],
  sessionGet = async ({ sessionID }) => ({ id: sessionID, location: { directory: "C:\\workspace" } }),
  sessionPrompt = async ({ sessionID, id, text }) => ({ id, sessionID, type: "user", payload: { text } }),
  controllerFactory = makeGoalController,
) {
  const values = new Map()
  const ctx = {
    storage: {
      get: async (key) => values.get(key),
      set: async (key, value) => { values.set(key, value) },
    },
    session: {
      get: sessionGet,
      prompt: sessionPrompt,
      context: sessionContext,
    },
  }
  const calls = []
  const controller = controllerFactory(ctx, {
    resolveRoot: async (directory) => directory,
    createTaskImpl: async () => ({ success: true }),
    getBoundTaskImpl,
    getCancelledTaskImpl,
    getCompletedTaskImpl,
    interruptSession,
    cancelTaskImpl: async (state, sessionId, options) => {
      calls.push({ state, sessionId, options })
      return cancelTaskImpl(state, sessionId, options)
    },
  })
  return { controller, calls, values }
}

test("/goal cancel cancels the exact Agent OS task and stores a terminal state", async () => {
  const { controller, calls } = fixture(async (state, sessionId) => ({
    success: true,
    task: {
      task_id: state.taskId,
      status: "cancelled",
      owner: "opencode-local",
      repo_root: state.root,
      context: { session_id: sessionId },
      contract: { goal: state.goal, acceptance_criteria: state.criteria },
      checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
    },
  }))
  await controller.start("session-1", { goal: "stop this goal", criteria: ["done"], verified_execution: { version: 1, units: { done: { evidence_type: "test" } } } })

  const cancelled = await controller.cancel("session-1")

  assert.equal(calls.length, 1)
  assert.equal(calls[0].state.taskId.startsWith("goal-"), true)
  assert.equal(calls[0].sessionId, "session-1")
  assert.equal(cancelled.status, "CANCELLED")
  assert.equal((await controller.status("session-1")).status, "CANCELLED")
})

test("unknown Hub cancellation stays blocked and cannot be resumed", async () => {
  const { controller } = fixture(async () => ({ success: false, outcome_unknown: true }))
  await controller.start("session-2", { goal: "stop only after confirmation", criteria: ["done"], verified_execution: { version: 1, units: { done: { evidence_type: "test" } } } })

  const blocked = await controller.cancel("session-2")
  const resumed = await controller.resume("session-2")

  assert.equal(blocked.status, "BLOCKED")
  assert.equal(blocked.outcomeUnknown, true)
  assert.equal(resumed.status, "BLOCKED")
})

test("resume reconciles a cancellation committed before its response was lost", async () => {
  const { controller } = fixture(
    async () => ({ success: false, outcome_unknown: true }),
    async (state, sessionId) => ({
      success: true,
      task: {
        task_id: state.taskId,
        status: "cancelled",
        owner: "opencode-local",
        repo_root: state.root,
        context: { session_id: sessionId },
        contract: { goal: state.goal, acceptance_criteria: state.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
      },
    }),
  )
  await controller.start("session-3", { goal: "reconcile lost cancellation response", criteria: ["done"], verified_execution: { version: 1, units: { done: { evidence_type: "test" } } } })

  assert.equal((await controller.cancel("session-3")).status, "BLOCKED")
  assert.equal((await controller.resume("session-3")).status, "CANCELLED")
  assert.equal((await controller.resume("session-3")).status, "CANCELLED")
})

test("resume rejects cancellation verified for a different task binding", async () => {
  const { controller } = fixture(
    async () => ({ success: false, outcome_unknown: true }),
    async (state, sessionId) => ({
      success: true,
      task: {
        task_id: "another-task",
        status: "cancelled",
        owner: "opencode-local",
        repo_root: state.root,
        context: { session_id: sessionId },
        contract: { goal: state.goal, acceptance_criteria: state.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
      },
    }),
  )
  await controller.start("session-foreign-cancel", { goal: "keep this task bound", criteria: ["done"], verified_execution: { version: 1, units: { done: { evidence_type: "test" } } } })
  assert.equal((await controller.cancel("session-foreign-cancel")).status, "BLOCKED")

  const resumed = await controller.resume("session-foreign-cancel")

  assert.equal(resumed.status, "BLOCKED")
  assert.equal(resumed.outcomeUnknown, true)
})
test("a late unconfirmed pause cannot overwrite a confirmed cancellation", async () => {
  let pauseStarted
  let finishPause
  const started = new Promise((resolve) => { pauseStarted = resolve })
  const pauseInterrupt = new Promise((resolve) => { finishPause = resolve })
  let interruptCount = 0
  const boundCancel = async (state, sessionId) => ({
    success: true,
    task: {
      task_id: state.taskId,
      status: "cancelled",
      owner: "opencode-local",
      repo_root: state.root,
      context: { session_id: sessionId },
      contract: { goal: state.goal, acceptance_criteria: state.criteria },
      checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
    },
  })
  const { controller } = fixture(boundCancel, async () => ({ success: false }), async () => {
    interruptCount += 1
    if (interruptCount === 1) { pauseStarted(); return pauseInterrupt }
    return { interrupted: true }
  })
  await controller.start("session-4", { goal: "cancel wins over late pause", criteria: ["done"], verified_execution: { version: 1, units: { done: { evidence_type: "test" } } } })

  const paused = controller.pause("session-4")
  await started
  assert.equal((await controller.cancel("session-4")).status, "CANCELLED")
  finishPause({ interrupted: false })
  assert.equal((await paused).status, "CANCELLED")
  assert.equal((await controller.status("session-4")).status, "CANCELLED")
})

test("resume rejects a different task after a lost task creation response", async () => {
  const boundTask = async (state, sessionId) => ({
    success: true,
    task: {
      task_id: "another-task",
      status: "planned",
      owner: "opencode-local",
      repo_root: state.root,
      context: { session_id: sessionId },
      contract: { goal: state.goal, acceptance_criteria: state.criteria },
      checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
    },
  })
  const { controller, values } = fixture(undefined, undefined, undefined, undefined, boundTask)
  const state = createGoal({
    goal: "recover task creation",
    taskId: "task-create-recovery",
    root: "C:\\workspace",
    criteria: ["verified"],
  })
  values.set("goal:session-6", {
    ...state,
    status: "BLOCKED",
    outcomeUnknown: true,
    pendingOperation: "task_create",
  })

  const resumed = await controller.resume("session-6")

  assert.equal(resumed.status, "BLOCKED")
  assert.equal(resumed.outcomeUnknown, true)
})
test("resume reconciles a lost completion response only with the exact completed binding", async () => {
  let checked = 0
  const completedTask = async (state, sessionId) => {
    checked += 1
    return {
      success: true,
      task: {
        task_id: state.taskId,
        status: "completed",
        owner: "opencode-local",
        repo_root: state.root,
        context: { session_id: sessionId },
        contract: { goal: state.goal, acceptance_criteria: state.criteria },
        checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
      },
    }
  }
  const { controller, values } = fixture(undefined, undefined, undefined, completedTask)
  const state = createGoal({
    goal: "recover completed task",
    taskId: "task-completed-recovery",
    root: "C:\\workspace",
    criteria: ["verified"],
  })
  values.set("goal:session-5", {
    ...state,
    status: "BLOCKED",
    outcomeUnknown: true,
    pendingOperation: "task_complete",
    pendingEventId: "event-complete-1",
  })

  const recovered = await controller.resume("session-5")

  assert.equal(checked, 1)
  assert.equal(recovered.status, "DONE")
  assert.equal(recovered.pendingOperation, undefined)
  assert.equal(recovered.outcomeUnknown, undefined)
})

test("resume keeps uncertain prompt admission blocked when its task binding is stale", async () => {
  const promptText = "Continue the goal: recover prompt\nTask ID: task-prompt\nAcceptance criteria:\n- verified\nUse goal_verify with a configured verification alias to obtain authentic Agent OS receipts; do not claim completion without evidence."
  const promptId = "msg_0123456789abcdef0123456789abcdef"
  const { controller, values } = fixture(
    undefined,
    undefined,
    undefined,
    undefined,
    async () => ({ success: true, task: { task_id: "different-task" } }),
    async () => [{ id: promptId, type: "user", text: promptText },
      { id: "assistant-1", type: "assistant" }, { id: "idle-1", type: "idle", outcome: "succeeded" }],
    async ({ sessionID }) => ({ id: sessionID, location: { directory: "C:\\workspace" },
      outcome: "succeeded", time: { busy: 1, idle: 2 } }),
  )
  const state = createGoal({
    goal: "recover prompt",
    taskId: "task-prompt",
    root: "C:\\workspace",
    criteria: ["verified"],
  })
  values.set("goal:session-prompt", {
    ...state,
    status: "BLOCKED",
    outcomeUnknown: true,
    pendingOperation: "prompt_admission",
    pendingPromptId: promptId,
  })

  const recovered = await controller.resume("session-prompt")

  assert.equal(recovered.status, "BLOCKED")
  assert.equal(recovered.outcomeUnknown, true)
  assert.equal(recovered.pendingOperation, "prompt_admission")
})

test("start does not admit a prompt for a different task binding", async () => {
  const { controller } = fixture(
    undefined,
    undefined,
    undefined,
    undefined,
    async () => ({ success: true, task: { task_id: "different-task" } }),
  )

  const started = await controller.start("session-start-binding", {
    goal: "start bound goal",
    taskId: "task-expected",
    criteria: ["verified"],
  })

  assert.equal(started.status, "BLOCKED")
  assert.equal(started.bindingUnverified, true)
})

test("resume does not clear an unverified binding for a different task", async () => {
  const { controller, values } = fixture(
    undefined,
    undefined,
    undefined,
    undefined,
    async () => ({ success: true, task: { task_id: "different-task" } }),
  )
  const state = createGoal({
    goal: "resume bound goal",
    taskId: "task-expected",
    root: "C:\\workspace",
    criteria: ["verified"],
  })
  values.set("goal:session-resume-binding", {
    ...state,
    status: "BLOCKED",
    bindingUnverified: true,
  })

  const resumed = await controller.resume("session-resume-binding")

  assert.equal(resumed.status, "BLOCKED")
  assert.equal(resumed.bindingUnverified, true)
})

const boundTask = async (state, sessionId) => ({
  success: true,
  task: {
    task_id: state.taskId,
    status: "active",
    owner: "opencode-local",
    repo_root: state.root,
    context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
    checkpoint: { state_data: { _agent_task_scope: taskScope(state.root) } },
  },
})

test("a lost prompt response and replayed idle recover exactly one completed turn after reconnect", async () => {
  const sessionID = "session-recovered-turn"
  const prompts = []
  const idle = { id: "idle-recovered", type: "idle", outcome: "succeeded" }
  const connect = () => fixture(
    undefined, undefined, undefined, undefined, boundTask,
    async () => [{ id: prompts[0].id, type: "user", text: prompts[0].text }, idle],
    async () => ({ id: sessionID, location: { directory: "C:\\workspace" },
      outcome: "succeeded", time: { busy: 1, idle: 2 } }),
    async ({ id, text }) => {
      prompts.push({ id, text })
      if (prompts.length === 1) throw new Error("prompt response lost")
      return { id, sessionID, type: "user", payload: { text } }
    },
  )
  const first = connect()
  await assert.rejects(first.controller.start(sessionID, {
    goal: "recover confirmed turn", taskId: "task-recovered-turn", criteria: ["verified"],
  }), /prompt response lost/)
  const pending = await first.controller.status(sessionID)
  assert.equal(pending.pendingPromptId, prompts[0].id)
  const { controller, values } = connect()
  values.set(`goal:${sessionID}`, structuredClone(pending))
  const replay = { type: "session.idle", id: idle.id, data: { sessionID } }
  await controller.settle(replay)
  assert.deepEqual(await controller.status(sessionID), pending)
  const paused = await controller.resume(sessionID)
  assert.equal(paused.status, "PAUSED")
  assert.equal(paused.turns, 1)
  assert.deepEqual(paused.eventIds, [idle.id])
  assert.equal(prompts.length, 1)
  await controller.resume(sessionID)
  await controller.settle(replay)
  assert.equal(prompts.length, 2)
  assert.notEqual(prompts[1].id, prompts[0].id)
  assert.equal((await controller.status(sessionID)).turns, 1)
})

test("separate goal module instances use the same prompt ID for the same goal turn", async () => {
  const [{ makeGoalController: firstFactory }, { makeGoalController: secondFactory }] = await Promise.all([
    import("./index.js?instance=first"),
    import("./index.js?instance=second"),
  ])
  const promptIds = []
  const capturePrompt = async ({ sessionID, id, text }) => {
    promptIds.push(id)
    return { id, sessionID, type: "user", payload: { text } }
  }
  const first = fixture(undefined, undefined, undefined, undefined, boundTask, undefined, undefined, capturePrompt, firstFactory)
  const second = fixture(undefined, undefined, undefined, undefined, boundTask, undefined, undefined, capturePrompt, secondFactory)
  const spec = {
    goal: "deduplicate same logical prompt",
    taskId: "task-prompt-idempotency",
    criteria: ["same goal turn"],
  }

  await Promise.all([
    first.controller.start("session-prompt-idempotency", spec),
    second.controller.start("session-prompt-idempotency", spec),
  ])

  assert.equal(promptIds.length, 2)
  assert.match(promptIds[0], /^msg_[a-f0-9]{32}$/)
  assert.equal(promptIds[1], promptIds[0])

  const key = "goal:session-prompt-idempotency"
  second.values.set(key, {
    ...second.values.get(key),
    status: "PAUSED",
    turns: 1,
    eventIds: ["event-next-turn"],
  })
  await second.controller.resume("session-prompt-idempotency")

  assert.equal(promptIds.length, 3)
  assert.notEqual(promptIds[2], promptIds[0])
})

test("a separate controller recovers goal state from the Hub task checkpoint", async () => {
  let task
  let checkpointWrites = 0
  const fetchImpl = async (_url, init) => {
    const payload = JSON.parse(init.body)
    const actor = init.headers["X-LocalAI-Agent"]
    if (payload.action === "get") {
      return task
        ? new Response(JSON.stringify({ success: true, task }), { status: 200 })
        : new Response(JSON.stringify({ success: false, error: "task not found" }), { status: 404 })
    }
    if (payload.action === "create") {
      task = {
        task_id: payload.task_id,
        status: "planned",
        checkpoint_revision: "0".repeat(64),
        owner: actor,
        repo_root: payload.root,
        context: payload.context,
        contract: payload.contract,
        checkpoint: {
          phase: "",
          next_action: "",
          affected_paths: [],
          evidence_ids: [],
          blockers: [],
          state_data: {
            _agent_task_scope: taskScope(payload.root),
            ...(payload.checkpoint?.state_data ?? {}),
          },
        },
      }
      return new Response(JSON.stringify({ success: true, task }), { status: 200 })
    }
    if (payload.action === "claim") {
      return new Response(JSON.stringify({ success: true, attempt_fence: {
        resource: "agent-state",
        work_id: task.task_id,
        attempt_id: "a".repeat(32),
        owner_id: actor + ":" + payload.client_instance_id,
        fencing_token: 1,
        expires_at: 9_999_999_999,
        scope_id: "project:" + payload.session_id,
      } }))
    }
    if (payload.action === "checkpoint") {
      if (payload.expected_root !== task.repo_root || payload.expected_binding?.goal !== task.contract.goal ||
          payload.expected_binding?.session_id !== task.context.session_id ||
          JSON.stringify(payload.expected_criteria) !== JSON.stringify(task.contract.acceptance_criteria) ||
          payload.expected_revision !== task.checkpoint_revision) {
        return new Response(JSON.stringify({ success: false, error: "task binding changed" }), { status: 409 })
      }
      task.checkpoint = payload.checkpoint
      checkpointWrites += 1
      task.checkpoint_revision = checkpointWrites.toString(16).padStart(64, "0")
      return new Response(JSON.stringify({ success: true, task }), { status: 200 })
    }
    return new Response(JSON.stringify({ success: false, error: "unsupported action" }), { status: 400 })
  }
  const makeController = () => {
    const values = new Map()
    const ctx = {
      storage: {
        get: async (key) => values.get(key),
        set: async (key, value) => { values.set(key, value) },
      },
      session: {
        get: async ({ sessionID }) => ({ id: sessionID, location: { directory: "C:\\workspace" } }),
        prompt: async ({ sessionID, id, text }) => ({ id, sessionID, type: "user", payload: { text } }),
        context: async () => [],
      },
    }
    return makeGoalController(ctx, {
      resolveRoot: async (directory) => directory,
      transport: { baseURL: "http://127.0.0.1:28894", fetchImpl },
    })
  }
  const first = makeController()
  const second = makeController()
  const sessionId = "session-checkpoint-recovery"

  await first.start(sessionId, { goal: "recover from Hub", criteria: ["state survives process restart"],
    verified_execution: { version: 1, units: { "state survives process restart": { evidence_type: "test" } } } })
  const recovered = await second.status(sessionId)

  assert.equal(recovered.goal, "recover from Hub")
  assert.equal(recovered.status, "CONTINUE")
  assert.equal(task.checkpoint.state_data._opencode_goal.state.goal, "recover from Hub")
  assert.ok(checkpointWrites > 0)

  const transport = { baseURL: "http://127.0.0.1:28894", fetchImpl }
  const updated = await saveGoalState({ ...recovered, reason: "fresh write" }, sessionId, transport)
  const stale = await saveGoalState({ ...recovered, reason: "stale write" }, sessionId, transport)
  assert.equal(updated.success, true)
  assert.equal(stale.conflict, true)
  assert.equal(task.checkpoint.state_data._opencode_goal.state.reason, "fresh write")
})
