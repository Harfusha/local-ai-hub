import { validateBinding } from "./core.js"
import { createHash } from "node:crypto"

const GOAL_STATE_KEY = "_opencode_goal"

function transport(options) {
  if (!options || typeof options !== "object" || Object.hasOwn(options, "token")) throw new Error("Hub token option was removed")
  const { baseURL, actor = "opencode-local", fetchImpl = fetch, timeoutMs = 15000, signal } = options
  let endpoint
  try { endpoint = new URL(baseURL) } catch { throw new Error("Agent OS URL must be a loopback HTTP origin with an explicit port") }
  if (endpoint.protocol !== "http:" || endpoint.hostname !== "127.0.0.1" || !endpoint.port ||
      endpoint.username || endpoint.password || endpoint.pathname !== "/" || endpoint.search || endpoint.hash) {
    throw new Error("Agent OS URL must be a loopback HTTP origin with an explicit port")
  }
  if (typeof actor !== "string" || !/^[A-Za-z0-9_.-]{1,128}$/.test(actor)) throw new Error("invalid Hub agent identity")
  if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60000) throw new Error("invalid timeout")
  const headers = { "Content-Type": "application/json", "X-LocalAI-Agent": actor }
  async function request(path, payload, mutating, requestId) {
    let reader
    try {
      const response = await fetchImpl(`${endpoint.origin}${path}`, {
        method: "POST", headers: requestId ? { ...headers, "X-LocalAI-Request-ID": requestId } : headers, redirect: "error",
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs),
        body: JSON.stringify(payload),
      })
      if (!response.ok) return { success: false, status_code: response.status, outcome_unknown: mutating && response.status >= 500, error: "HTTP error" }
      reader = response.body?.getReader()
      if (!reader) throw new Error("missing body")
      const chunks = []
      let size = 0
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        size += value.byteLength
        if (size > 65536) { await reader.cancel(); throw new Error("body too large") }
        chunks.push(value)
      }
      const bytes = new Uint8Array(size)
      let offset = 0
      for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
      const result = JSON.parse(new TextDecoder().decode(bytes))
      if (!result || typeof result !== "object" || Array.isArray(result)) throw new Error("invalid result")
      return result
    } catch {
      return { success: false, outcome_unknown: mutating, error: "Agent OS request was not confirmed" }
    } finally {
      reader?.releaseLock()
    }
  }
  return { request, actor }
}

export async function runProjectCommand(state, sessionId, alias, requestId, options) {
  validateBinding(state)
  if (!/^[a-f0-9]{32}$/.test(requestId)) throw new Error("invalid request ID")
  const client = transport({ ...options, timeoutMs: 60000 })
  return client.request("/api/agent-state/verification", {
    action: "project_command", root: state.root, task_id: state.taskId, session_id: sessionId, alias,
  }, true, requestId)
}

export function validateTransportOptions(options) {
  transport(options)
}

async function readBoundTask(state, sessionId, options, statuses) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const { request, actor } = transport(options)
  const result = await request("/api/agent-state/tasks", {action: "get", root: state.root, task_id: state.taskId}, false)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || !statuses.includes(task?.status) ||
      task?.owner !== actor || task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 ||
      task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return {success: false, error: "existing task binding could not be verified"}
  }
  return result
}

/** Verify an existing task before it can be attached to a session. */
export async function getBoundTask(state, sessionId, options) {
  return readBoundTask(state, sessionId, options, ["planned", "active", "verifying"])
}

/** Reconcile a completed task only with its exact binding and fresh receipts. */
export async function getCompletedTask(state, sessionId, options) {
  const result = await readBoundTask(state, sessionId, options, ["completed"])
  if (result?.success !== true) return result
  const { request } = transport(options)
  const check = await request("/api/agent-state/verification", {action: "completion", root: state.root, task_id: state.taskId}, false)
  const verification = check?.completion
  if (check?.success !== true || verification?.task_id !== state.taskId || verification.complete !== true ||
      !Array.isArray(verification.satisfied_criteria) || !Array.isArray(verification.unsatisfied_criteria) ||
      !Array.isArray(verification.stale_criteria) || verification.unsatisfied_criteria.length || verification.stale_criteria.length ||
      !state.criteria.every(item => verification.satisfied_criteria.includes(item))) {
    return {success: false, error: "completed task verification unavailable or stale"}
  }
  return result
}

/** Reconcile only the exact task/session cancellation binding. */
export async function getCancelledTask(state, sessionId, options) {
  return readBoundTask(state, sessionId, options, ["cancelled"])
}

function storedGoalState(state) {
  const copy = { ...state }
  delete copy._hubRevision
  return copy
}

function hasGoalTaskBinding(task, taskId, root, sessionId, actor) {
  return task?.task_id === taskId && task?.owner === actor && task?.repo_root === root &&
    task?.context?.session_id === sessionId && task?.checkpoint?.state_data?._agent_task_scope?.version === 2 &&
    task?.checkpoint?.state_data?._agent_task_scope?.repo_root === root &&
    typeof task?.contract?.goal === "string" && Array.isArray(task?.contract?.acceptance_criteria)
}

function validGoalStateRecord(record, task) {
  const state = record?.state
  return record?.version === 1 && Number.isSafeInteger(record.revision) && record.revision >= 0 &&
    state && typeof state === "object" && !Array.isArray(state) && state.taskId === task.task_id &&
    state.root === task.repo_root && state.goal === task.contract.goal &&
    Array.isArray(state.criteria) && state.criteria.length === task.contract.acceptance_criteria.length &&
    state.criteria.every((item, index) => item === task.contract.acceptance_criteria[index])
}

/** Load the OpenCode recovery state from its session-derived Agent OS task. */
export async function getGoalStateForSession(sessionId, root, options) {
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  if (typeof root !== "string" || !root || root !== root.trim() || root.includes("\0")) throw new Error("repository root is required")
  const taskId = `goal-${createHash("sha256").update(sessionId, "utf8").digest("hex")}`
  const { request, actor } = transport(options)
  const result = await request("/api/agent-state/tasks", { action: "get", root, task_id: taskId }, false)
  if (result?.status_code === 404) return { success: false, not_found: true }
  const task = result?.task
  if (result?.success !== true || !hasGoalTaskBinding(task, taskId, root, sessionId, actor)) {
    return { success: false, error: "Agent OS goal task binding could not be verified" }
  }
  const record = task.checkpoint.state_data?.[GOAL_STATE_KEY]
  if (record === undefined && task.status === "planned") {
    return {
      success: true,
      checkpoint_missing: true,
      state: {
        taskId,
        root,
        goal: task.contract.goal,
        criteria: [...task.contract.acceptance_criteria],
        maxTurns: 20,
        turns: 0,
        status: "BLOCKED",
        reason: "task checkpoint is missing; verify the task binding before resuming",
        observations: [],
        eventIds: [],
        epoch: "recovery-required",
        bindingUnverified: true,
        _hubRevision: 0,
      },
    }
  }
  if (!validGoalStateRecord(record, task)) return { success: false, error: "Agent OS goal recovery checkpoint is unavailable" }
  return { success: true, state: { ...record.state, _hubRevision: record.revision } }
}

/** Persist goal state through the existing task-bound checkpoint CAS. */
export async function saveGoalState(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const { request, actor } = transport(options)
  const loaded = await request("/api/agent-state/tasks", { action: "get", root: state.root, task_id: state.taskId }, false)
  if (loaded?.status_code === 404) return { success: false, not_found: true }
  const task = loaded?.task
  if (loaded?.success !== true || !hasGoalTaskBinding(task, state.taskId, state.root, sessionId, actor) ||
      task.contract.goal !== state.goal || task.contract.acceptance_criteria.length !== state.criteria.length ||
      !state.criteria.every((item, index) => item === task.contract.acceptance_criteria[index])) {
    return { success: false, error: "Agent OS goal task binding changed" }
  }
  if (typeof task.updated_at !== "number" || !Number.isFinite(task.updated_at) || task.updated_at < 0) {
    return { success: false, error: "Agent OS goal task revision is unavailable" }
  }
  const stateData = task.checkpoint.state_data ?? {}
  const currentRecord = stateData[GOAL_STATE_KEY]
  const revision = state._hubRevision ?? 0
  if (currentRecord === undefined ? revision !== 0 : !validGoalStateRecord(currentRecord, task) || currentRecord.revision !== revision) {
    return { success: false, conflict: true, error: "Agent OS goal checkpoint changed; reload before writing" }
  }
  const nextRevision = revision + 1
  const nextState = storedGoalState(state)
  const checkpoint = {
    phase: task.checkpoint.phase ?? "",
    next_action: task.checkpoint.next_action ?? "",
    affected_paths: task.checkpoint.affected_paths ?? [],
    evidence_ids: task.checkpoint.evidence_ids ?? [],
    blockers: task.checkpoint.blockers ?? [],
    state_data: { ...stateData, [GOAL_STATE_KEY]: { version: 1, revision: nextRevision, state: nextState } },
  }
  const requestId = createHash("sha256").update(JSON.stringify([state.taskId, sessionId, revision, nextState]), "utf8").digest("hex").slice(0, 32)
  const saved = await request("/api/agent-state/tasks", {
    action: "checkpoint", root: state.root, task_id: state.taskId, checkpoint,
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_root: state.root,
    expected_criteria: state.criteria, expected_revision: task.updated_at,
    idempotency_key: `opencode-goal-${requestId}`,
  }, true, requestId)
  if (saved?.status_code === 409) return { success: false, conflict: true, error: "Agent OS goal checkpoint changed; reload before writing" }
  if (saved?.success !== true || !validGoalStateRecord(saved?.task?.checkpoint?.state_data?.[GOAL_STATE_KEY], saved.task) ||
      saved.task.checkpoint.state_data[GOAL_STATE_KEY].revision !== nextRevision) {
    return { success: false, outcome_unknown: saved?.outcome_unknown === true, error: "Agent OS goal checkpoint was not confirmed" }
  }
  return { success: true, revision: nextRevision }
}

/** Create a task only after the caller has durably recorded its intent. */
export async function createTask(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const { request, actor } = transport(options)
  const result = await request("/api/agent-state/tasks", {
    action: "create", root: state.root, task_id: state.taskId,
    idempotency_key: `create-${state.taskId}`, context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
  }, true)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || task?.status !== "planned" || task?.owner !== actor ||
      task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 ||
      task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS creation outcome is not confirmed" }
  }
  return result
}

/** Cancel only the owner task whose goal, session, root, and criteria still match. */
export async function cancelTask(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) {
    throw new Error("session ID is required")
  }
  const { request, actor } = transport(options)
  const requestId = createHash("sha256").update(`${state.taskId}\0${sessionId}`, "utf8").digest("hex").slice(0, 32)
  const idempotencyKey = `goal-cancel-${requestId}`
  const result = await request("/api/agent-state/tasks", {
    action: "transition", root: state.root, task_id: state.taskId, status: "cancelled",
    reason: "cancelled by OpenCode goal command", idempotency_key: idempotencyKey,
<<<<<<< HEAD
<<<<<<< HEAD
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_root: state.root,
    expected_criteria: state.criteria,
=======
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_criteria: state.criteria,
>>>>>>> origin/feat/native-desktop-hub
=======
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_criteria: state.criteria,
>>>>>>> codex/pr9-v4-completion
  }, true, requestId)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || task?.status !== "cancelled" ||
      task?.owner !== actor || task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      task?.repo_root !== state.root || task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 ||
      task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: result?.outcome_unknown === true, error: "Agent OS cancellation outcome is not confirmed" }
  }
  return result
}

/** Send a completion request only to the explicitly configured loopback Hub. */
export async function completeTask(state, options) {
  validateBinding(state)
  const { signal, sessionId, canCommit = async () => true, onMutationStart = async () => true } = options
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const { request, actor } = transport(options)
  const check = await request("/api/agent-state/verification", { action: "completion", root: state.root, task_id: state.taskId }, false)
  const verification = check?.completion
  if (check?.success !== true || verification?.task_id !== state.taskId || typeof verification.complete !== "boolean" ||
      !Array.isArray(verification.satisfied_criteria) || !Array.isArray(verification.unsatisfied_criteria) || !Array.isArray(verification.stale_criteria)) {
    return { success: false, outcome_unknown: false, verification_unavailable: true, error: "Agent OS verification unavailable or invalid" }
  }
  if (verification.complete !== true || verification.unsatisfied_criteria.length || verification.stale_criteria.length ||
      !state.criteria.every((item) => verification.satisfied_criteria.includes(item))) {
    return { success: false, outcome_unknown: false, error: "Agent OS verification incomplete" }
  }
  if (signal?.aborted || await canCommit() !== true || signal?.aborted) {
    return { success: false, outcome_unknown: false, verification_unavailable: true, error: "Goal was interrupted before completion" }
  }
  if (await onMutationStart() !== true || signal?.aborted) {
    return { success: false, outcome_unknown: false, verification_unavailable: true, error: "Goal completion intent was not recorded" }
  }
  const requestId = createHash("sha256").update(`${state.taskId}\0${sessionId}`, "utf8").digest("hex").slice(0, 32)
  const completed = await request("/api/agent-state/tasks", {
    action: "complete", root: state.root, task_id: state.taskId,
    expected_criteria: state.criteria, expected_root: state.root,
    expected_binding: { goal: state.goal, session_id: sessionId },
    idempotency_key: `opencode-goal-complete-${requestId}`,
  }, true, requestId)
  const task = completed?.task
  const actual = task?.contract?.acceptance_criteria
  if (completed?.success !== true || task?.task_id !== state.taskId || task?.status !== "completed" || task?.owner !== actor ||
      task?.contract?.goal !== state.goal || task?.context?.session_id !== sessionId ||
      task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 || task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS completion outcome is not confirmed" }
  }
  return completed
}
