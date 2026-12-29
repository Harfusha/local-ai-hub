import { hasCurrentTaskScope, requireVerifiedExecution, settleGoal, validateBinding } from "./core.js"
import { createHash, randomUUID } from "node:crypto"
import { isDeepStrictEqual } from "node:util"

const GOAL_STATE_KEY = "_opencode_goal"
const defaultClientInstanceID = randomUUID().replaceAll("-", "")
const taskAttemptFences = new Map()

function attemptFenceKey(client, state, sessionId) {
  return JSON.stringify([client.origin, client.actor, client.clientInstanceID, state.root, state.taskId, sessionId])
}

function validAttemptFence(fence, state, sessionId, actor, clientInstanceID) {
  return fence && typeof fence === "object" && !Array.isArray(fence) &&
    typeof fence.resource === "string" && fence.resource.length > 0 &&
    fence.work_id === state.taskId && /^[a-f0-9]{32}$/.test(fence.attempt_id) &&
    typeof fence.owner_id === "string" && fence.owner_id === `${actor}:${clientInstanceID}` &&
    Number.isInteger(fence.fencing_token) && fence.fencing_token > 0 &&
    Number.isFinite(fence.expires_at) && fence.scope_id === `project:${sessionId}`
}

function adoptRenewedAttemptFence(client, payload, result) {
  const previous = payload.attempt_fence
  const sessionId = payload.session_id || payload.expected_binding?.session_id
  const state = { taskId: payload.task_id, root: payload.root }
  if (previous && validAttemptFence(result?.attempt_fence, state, sessionId, client.actor, client.clientInstanceID) &&
      ["resource", "work_id", "attempt_id", "owner_id", "fencing_token", "scope_id"]
        .every((key) => result.attempt_fence[key] === previous[key]) &&
      result.attempt_fence.expires_at > previous.expires_at) {
    const key = attemptFenceKey(client, state, sessionId)
    const cached = taskAttemptFences.get(key)
    const sameAttempt = cached && ["resource", "work_id", "attempt_id", "owner_id", "fencing_token", "scope_id"]
      .every((field) => cached[field] === previous[field])
    if (!cached || (sameAttempt && cached.expires_at <= result.attempt_fence.expires_at)) {
      taskAttemptFences.set(key, result.attempt_fence)
    }
  }
  if (previous && result && typeof result === "object") delete result.attempt_fence
  return result
}

async function claimTaskAttemptFence(client, state, sessionId) {
  const key = attemptFenceKey(client, state, sessionId)
  const cached = taskAttemptFences.get(key)
  if (cached && cached.expires_at > Date.now() / 1000) return { success: true, attempt_fence: cached }
  if (cached) taskAttemptFences.delete(key)
  const result = await client.request("/api/agent-state/tasks", {
    action: "claim", root: state.root, task_id: state.taskId, owner: client.actor,
    session_id: sessionId, client_instance_id: client.clientInstanceID,
  }, true)
  if (result?.success !== true) return result
  if (!validAttemptFence(result.attempt_fence, state, sessionId, client.actor, client.clientInstanceID)) {
    return { success: false, error: "task session fence could not be verified" }
  }
  if (taskAttemptFences.size >= 256) taskAttemptFences.delete(taskAttemptFences.keys().next().value)
  taskAttemptFences.set(key, result.attempt_fence)
  return result
}

function transport(options, sessionId = options?.sessionId) {
  if (!options || typeof options !== "object" || Object.hasOwn(options, "token")) throw new Error("Hub token option was removed")
  const { baseURL, actor = "opencode-local", fetchImpl = fetch, timeoutMs = 15000, signal,
    clientInstanceID = defaultClientInstanceID } = options
  if (typeof clientInstanceID !== "string" || !/^[a-f0-9]{32}$/.test(clientInstanceID)) throw new Error("invalid OpenCode client instance ID")
  if (typeof options.goalMcpCall === "function") {
    if (actor !== "opencode-local") throw new Error("invalid managed Hub agent identity")
    if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60000) throw new Error("invalid timeout")
    const origin = options.managedPipeName ?? "managed-pipe"
    async function request(route, payload, mutating) {
      if (!["/api/agent-state/tasks", "/api/agent-state/verification"].includes(route) ||
          typeof payload?.action !== "string" || !sessionId) {
        return { success: false, outcome_unknown: false, error: "managed goal operation is not bound" }
      }
      const {
        context: _context, session_id: _sessionId, owner: _owner, client_instance_id: _clientInstanceId, ...goalArgs
      } = payload
      try {
        const result = await options.goalMcpCall(goalArgs, sessionId, { signal })
        if (!result || typeof result !== "object" || result.isError === true ||
            !result.structuredContent || typeof result.structuredContent !== "object" ||
            Array.isArray(result.structuredContent) || typeof result.structuredContent.success !== "boolean") {
          return { success: false, outcome_unknown: mutating, error: "managed goal operation was not confirmed" }
        }
        return adoptRenewedAttemptFence({ actor, origin, clientInstanceID }, payload, result.structuredContent)
      } catch {
        return { success: false, outcome_unknown: mutating, error: "managed goal operation was not confirmed" }
      }
    }
    return { request, actor, origin, sessionId, clientInstanceID }
  }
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
    let httpError
    try {
      const response = await fetchImpl(`${endpoint.origin}${path}`, {
        method: "POST", headers: requestId ? { ...headers, "X-LocalAI-Request-ID": requestId } : headers, redirect: "error",
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs),
        body: JSON.stringify(payload),
      })
      if (!response.ok) {
        httpError = { success: false, status_code: response.status,
          outcome_unknown: mutating && response.status >= 500, error: "HTTP error" }
        if (response.status !== 409 || !payload.attempt_fence) return httpError
      }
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
      const fenceContext = { actor, origin: endpoint.origin, clientInstanceID }
      if (httpError) {
        if (result.success === false) adoptRenewedAttemptFence(fenceContext, payload, result)
        if (result.outcome_unknown === true) httpError.outcome_unknown = true
        return httpError
      }
      return adoptRenewedAttemptFence(fenceContext, payload, result)
    } catch {
      return httpError ?? { success: false, outcome_unknown: mutating, error: "Agent OS request was not confirmed" }
    } finally {
      reader?.releaseLock()
    }
  }
  return { request, actor, origin: endpoint.origin, sessionId, clientInstanceID }
}

export async function runProjectCommand(state, sessionId, alias, requestId, options) {
  validateBinding(state)
  if (!/^[a-f0-9]{32}$/.test(requestId)) throw new Error("invalid request ID")
  const client = transport({ ...options, timeoutMs: 60000 }, sessionId)
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, verification_unavailable: true, error: "task session fence is unavailable" }
  return client.request("/api/agent-state/verification", {
    action: "project_command", root: state.root, task_id: state.taskId, session_id: sessionId, alias,
    ...(typeof options.goalMcpCall === "function" ? { request_id: requestId } : {}),
    attempt_fence: claimed.attempt_fence,
  }, true, requestId)
}

export function validateTransportOptions(options) {
  if (typeof options?.goalMcpCall === "function") {
    transport(options, "validate-only")
    return
  }
  transport(options)
}

async function readBoundTask(state, sessionId, options, statuses) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const client = transport(options, sessionId)
  const { request, actor } = client
  const result = await request("/api/agent-state/tasks", {action: "get", root: state.root, task_id: state.taskId, session_id: sessionId}, false)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || !statuses.includes(task?.status) ||
      task?.owner !== actor || task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      !hasCurrentTaskScope(task, state.root) ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return {success: false, error: "existing task binding could not be verified"}
  }
  if (!["completed", "cancelled"].includes(task.status)) {
    const claimed = await claimTaskAttemptFence(client, state, sessionId)
    if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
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
  return verifyCompletedTask(result, state, sessionId, transport(options, sessionId))
}

async function verifyCompletedTask(result, state, sessionId, { request }) {
  const check = await request("/api/agent-state/verification", {
    action: "completion", root: state.root, task_id: state.taskId, session_id: sessionId,
  }, false)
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
    task?.context?.session_id === sessionId && hasCurrentTaskScope(task, root) &&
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
  const client = transport(options, sessionId)
  const { request, actor } = client
  const result = await request("/api/agent-state/tasks", { action: "get", root, task_id: taskId, session_id: sessionId }, false)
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
  const state = { ...record.state, _hubRevision: record.revision }
  // The terminal task owns the result. Its last checkpoint is the intent
  // written before completion, and cannot be advanced by another claim.
  if (task.status === "completed" || task.status === "cancelled") {
    const { outcomeUnknown, pendingOperation, pendingEventId, ...confirmed } = state
    if (task.status === "cancelled") {
      return { success: true, state: { ...confirmed, status: "CANCELLED", reason: "Agent OS task cancelled" } }
    }
    const checked = await verifyCompletedTask(result, state, sessionId, client)
    if (!checked.success) return { success: true, state: { ...state, status: "BLOCKED", reason: checked.error, outcomeUnknown: true } }
    if (pendingOperation === "task_complete" && outcomeUnknown === true && state.status === "BLOCKED" &&
        Array.isArray(state.eventIds) && Number.isSafeInteger(state.turns) && state.turns >= 0) {
      const settled = settleGoal({ ...confirmed, status: "CONTINUE" }, {
        id: pendingEventId, type: "succeeded", verification: checked,
      })
      if (settled.status === "DONE") return { success: true, state: settled }
    }
    if (state.status !== "DONE") return { success: false, error: "completed task has no matching goal completion intent" }
  }
  return { success: true, state }
}

/** Persist goal state through the existing task-bound checkpoint CAS. */
export async function saveGoalState(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const client = transport(options, sessionId)
  const { request, actor } = client
  const loaded = await request("/api/agent-state/tasks", { action: "get", root: state.root, task_id: state.taskId, session_id: sessionId }, false)
  if (loaded?.status_code === 404) return { success: false, not_found: true }
  const task = loaded?.task
  if (loaded?.success !== true || !hasGoalTaskBinding(task, state.taskId, state.root, sessionId, actor) ||
      task.contract.goal !== state.goal || task.contract.acceptance_criteria.length !== state.criteria.length ||
      !state.criteria.every((item, index) => item === task.contract.acceptance_criteria[index])) {
    return { success: false, error: "Agent OS goal task binding changed" }
  }
  if (task.status === "completed" || task.status === "cancelled") {
    return { success: false, error: "terminal goal checkpoint cannot be changed" }
  }
  if (typeof task.checkpoint_revision !== "string" || !/^[a-f0-9]{64}$/.test(task.checkpoint_revision)) {
    return { success: false, error: "Agent OS goal task revision is unavailable" }
  }
  // TaskStore preserves this field and rejects even unchanged client submissions.
  const { _verified_execution_critic_review: _criticReview, ...stateData } = task.checkpoint.state_data ?? {}
  const currentRecord = stateData[GOAL_STATE_KEY]
  const revision = state._hubRevision ?? 0
  if (currentRecord === undefined ? revision !== 0 : !validGoalStateRecord(currentRecord, task) || currentRecord.revision !== revision) {
    return { success: false, conflict: true, error: "Agent OS goal checkpoint changed; reload before writing" }
  }
  const nextRevision = revision + 1
  const nextState = JSON.parse(JSON.stringify(storedGoalState(state)))
  const checkpoint = {
    phase: task.checkpoint.phase ?? "",
    next_action: task.checkpoint.next_action ?? "",
    affected_paths: task.checkpoint.affected_paths ?? [],
    evidence_ids: task.checkpoint.evidence_ids ?? [],
    blockers: task.checkpoint.blockers ?? [],
    state_data: { ...stateData, [GOAL_STATE_KEY]: { version: 1, revision: nextRevision, state: nextState } },
  }
  const requestId = createHash("sha256").update(JSON.stringify([state.taskId, sessionId, revision, nextState]), "utf8").digest("hex").slice(0, 32)
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  const saved = await request("/api/agent-state/tasks", {
    action: "checkpoint", root: state.root, task_id: state.taskId, session_id: sessionId, checkpoint,
    attempt_fence: claimed.attempt_fence,
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_root: state.root,
    expected_criteria: state.criteria, expected_revision: task.checkpoint_revision,
    idempotency_key: `opencode-goal-${requestId}`,
  }, true, requestId)
  if (saved?.status_code === 409 && saved.outcome_unknown !== true) {
    return { success: false, conflict: true, error: "Agent OS goal checkpoint changed; reload before writing" }
  }
  const confirmed = saved?.task
  const record = confirmed?.checkpoint?.state_data?.[GOAL_STATE_KEY]
  if (saved?.success !== true || saved.outcome_unknown === true ||
      !hasGoalTaskBinding(confirmed, state.taskId, state.root, sessionId, actor) ||
      !validGoalStateRecord(record, confirmed) ||
      record.revision !== nextRevision || !isDeepStrictEqual(record.state, nextState)) {
    return { success: false, outcome_unknown: saved?.success === true || saved?.outcome_unknown === true,
      error: "Agent OS goal checkpoint was not confirmed" }
  }
  return { success: true, revision: nextRevision }
}

/** Create a task only after the caller has durably recorded its intent. */
export async function createTask(state, sessionId, options) {
  validateBinding(state)
  const execution = requireVerifiedExecution(state.criteria, state.verified_execution)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const client = transport(options, sessionId)
  const { request, actor } = client
  const result = await request("/api/agent-state/tasks", {
    action: "create", root: state.root, task_id: state.taskId, session_id: sessionId,
    idempotency_key: `create-${state.taskId}`, context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria, slo_profile: { verified_execution: execution } },
  }, true)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || task?.status !== "planned" || task?.owner !== actor ||
      task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      !hasCurrentTaskScope(task, state.root) ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS creation outcome is not confirmed" }
  }
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: true, error: "task created but session fence could not be confirmed" }
  return result
}

/** Cancel only the owner task whose goal, session, root, and criteria still match. */
export async function cancelTask(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) {
    throw new Error("session ID is required")
  }
  const client = transport(options, sessionId)
  const { request, actor } = client
  const requestId = createHash("sha256").update(`${state.taskId}\0${sessionId}`, "utf8").digest("hex").slice(0, 32)
  const idempotencyKey = `goal-cancel-${requestId}`
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  const result = await request("/api/agent-state/tasks", {
    action: "transition", root: state.root, task_id: state.taskId, session_id: sessionId, status: "cancelled",
    attempt_fence: claimed.attempt_fence,
    reason: "cancelled by OpenCode goal command", idempotency_key: idempotencyKey,
    expected_binding: { goal: state.goal, session_id: sessionId }, expected_root: state.root,
    expected_criteria: state.criteria,
  }, true, requestId)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || task?.status !== "cancelled" ||
      task?.owner !== actor || task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      task?.repo_root !== state.root || !hasCurrentTaskScope(task, state.root) ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: result?.outcome_unknown === true, error: "Agent OS cancellation outcome is not confirmed" }
  }
  return result
}

/** Complete the bound task after the Hub confirms its receipts. */
export async function completeTask(state, options) {
  validateBinding(state)
  const { signal, sessionId, canCommit = async () => true, onMutationStart = async () => true } = options
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const client = transport(options, sessionId)
  const { request, actor } = client
  const check = await request("/api/agent-state/verification", { action: "completion", root: state.root, task_id: state.taskId, session_id: sessionId }, false)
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
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, verification_unavailable: true, error: "task session fence is unavailable" }
  const requestId = createHash("sha256").update(`${state.taskId}\0${sessionId}`, "utf8").digest("hex").slice(0, 32)
  const completed = await request("/api/agent-state/tasks", {
    action: "complete", root: state.root, task_id: state.taskId,
    expected_criteria: state.criteria, expected_root: state.root,
    expected_binding: { goal: state.goal, session_id: sessionId }, attempt_fence: claimed.attempt_fence,
    idempotency_key: `opencode-goal-complete-${requestId}`,
  }, true, requestId)
  const task = completed?.task
  const actual = task?.contract?.acceptance_criteria
  if (completed?.success !== true || task?.task_id !== state.taskId || task?.status !== "completed" || task?.owner !== actor ||
      task?.contract?.goal !== state.goal || task?.context?.session_id !== sessionId ||
      !hasCurrentTaskScope(task, state.root) ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS completion outcome is not confirmed" }
  }
  taskAttemptFences.delete(attemptFenceKey(client, state, sessionId))
  return completed
}
