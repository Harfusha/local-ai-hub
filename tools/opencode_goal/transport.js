import { validateBinding } from "./core.js"
import { createHash, randomUUID } from "node:crypto"

const defaultClientInstanceID = randomUUID().replaceAll("-", "")
const taskAttemptFences = new Map()

function attemptFenceKey(origin, actor, state, sessionId) {
  return JSON.stringify([origin, actor, state.taskId, sessionId])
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
  const state = { taskId: payload.task_id }
  if (previous && validAttemptFence(result?.attempt_fence, state, sessionId, client.actor, client.clientInstanceID) &&
      ["resource", "work_id", "attempt_id", "owner_id", "fencing_token", "scope_id"]
        .every((key) => result.attempt_fence[key] === previous[key]) &&
      result.attempt_fence.expires_at > previous.expires_at) {
    const key = attemptFenceKey(client.origin, client.actor, state, sessionId)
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
  const key = attemptFenceKey(client.origin, client.actor, state, sessionId)
  const cached = taskAttemptFences.get(key)
  if (cached && cached.expires_at > Date.now() / 1000) return { success: true, attempt_fence: cached }
  if (cached) taskAttemptFences.delete(key)
  const result = await client.request("/api/agent-state/tasks", {
    action: "claim", root: state.root, task_id: state.taskId, owner: client.actor,
    session_id: sessionId, client_instance_id: client.clientInstanceID,
  }, true)
  if (result?.success !== true || !validAttemptFence(result.attempt_fence, state, sessionId, client.actor, client.clientInstanceID)) return result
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
    if (typeof actor !== "string" || !/^[A-Za-z0-9_.-]{1,128}$/.test(actor)) throw new Error("invalid Hub agent identity")
    if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 60000) throw new Error("invalid timeout")
    async function request(route, payload, mutating) {
      if (!["/api/agent-state/tasks", "/api/agent-state/verification"].includes(route) ||
          typeof payload?.action !== "string" || !sessionId) {
        return { success: false, outcome_unknown: false, error: "managed goal operation is not bound" }
      }
      const goalArgs = { ...payload }
      delete goalArgs.context
      if (goalArgs.action === "claim") {
        delete goalArgs.session_id
        delete goalArgs.owner
        delete goalArgs.client_instance_id
      }
      try {
        const result = await options.goalMcpCall(goalArgs, sessionId, { signal })
        if (!result || typeof result !== "object" || result.isError === true ||
            !result.structuredContent || typeof result.structuredContent !== "object") {
          return { success: false, outcome_unknown: mutating, error: "managed goal operation was not confirmed" }
        }
        return result.structuredContent
      } catch {
        return { success: false, outcome_unknown: mutating, error: "managed goal operation was not confirmed" }
      }
    }
    return { request, actor, origin: "managed-pipe", sessionId, clientInstanceID }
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
    try {
      const response = await fetchImpl(`${endpoint.origin}${path}`, {
        method: "POST", headers: requestId ? { ...headers, "X-LocalAI-Request-ID": requestId } : headers, redirect: "error",
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs),
        body: JSON.stringify(payload),
      })
      const responseOk = response.ok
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
      const adopted = adoptRenewedAttemptFence({ actor, origin: endpoint.origin, clientInstanceID }, payload, result)
      if (!responseOk) return { success: false, outcome_unknown: mutating, error: "Agent OS request was not confirmed" }
      return adopted
    } catch {
      return { success: false, outcome_unknown: mutating, error: "Agent OS request was not confirmed" }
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
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  const fence = claimed.attempt_fence
  return client.request("/api/agent-state/verification", {
    action: "project_command", root: state.root, task_id: state.taskId, session_id: sessionId, alias,
    request_id: requestId, attempt_fence: fence,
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
      task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 ||
      task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return {success: false, error: "existing task binding could not be verified"}
  }
  if (!statuses.includes("completed")) {
    const claimed = await claimTaskAttemptFence(client, state, sessionId)
    if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  }
  return result
}

/** Verify an existing task before it can be attached to a session. */
export async function getBoundTask(state, sessionId, options) {
  return readBoundTask(state, sessionId, options, ["planned", "active", "verifying"])
}

/** Persist bounded goal state through the session-bound, revisioned task API. */
export async function checkpointTask(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const snapshot = options?.checkpointState
  const allowedStatuses = new Set(["CONTINUE", "PAUSED", "BLOCKED", "FAILED"])
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot) ||
      !allowedStatuses.has(snapshot.status) || !Number.isInteger(snapshot.turns) || snapshot.turns < 0 ||
      !Number.isInteger(snapshot.maxTurns) || snapshot.maxTurns < 1 || snapshot.maxTurns > 100 ||
      typeof snapshot.epoch !== "string" || !snapshot.epoch || snapshot.epoch.length > 128 ||
      typeof snapshot.reason !== "string" || !Array.isArray(snapshot.eventIds) ||
      snapshot.eventIds.some((id) => typeof id !== "string" || !id || id.length > 256)) {
    return { success: false, outcome_unknown: false, error: "goal checkpoint state is invalid" }
  }
  const goalState = {
    version: 1,
    status: snapshot.status,
    turns: snapshot.turns,
    max_turns: snapshot.maxTurns,
    epoch: snapshot.epoch,
    reason: snapshot.reason.slice(0, 512),
    event_ids: snapshot.eventIds.slice(-128),
  }
  const binding = await readBoundTask(state, sessionId, options, ["planned", "active", "verifying"])
  if (binding?.success !== true || options?.signal?.aborted) return binding
  const client = transport(options, sessionId)
  const { request, actor, origin } = client
  const task = binding.task
  const revision = task?.checkpoint_revision
  if (typeof revision !== "string" || !/^[a-f0-9]{64}$/.test(revision)) {
    return { success: false, outcome_unknown: false, error: "task checkpoint revision is unavailable" }
  }
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  const current = task.checkpoint
  const stateData = current?.state_data
  if (!current || typeof current !== "object" || Array.isArray(current) ||
      !stateData || typeof stateData !== "object" || Array.isArray(stateData)) {
    return { success: false, outcome_unknown: false, error: "task checkpoint is invalid" }
  }
  const checkpoint = { ...current, state_data: { ...stateData, _opencode_goal: goalState } }
  const digest = createHash("sha256").update(JSON.stringify([state.taskId, sessionId, goalState])).digest("hex").slice(0, 32)
  const result = await request("/api/agent-state/tasks", {
    action: "checkpoint", root: state.root, task_id: state.taskId, session_id: sessionId,
    expected_revision: revision, idempotency_key: `opencode_goal_checkpoint_${digest}`,
    expected_binding: { goal: state.goal, session_id: sessionId },
    expected_root: state.root, expected_criteria: state.criteria,
    attempt_fence: claimed.attempt_fence, checkpoint,
  }, true)
  const saved = result?.task
  const savedGoal = saved?.checkpoint?.state_data?._opencode_goal
  if (result?.success !== true || saved?.task_id !== state.taskId || saved?.owner !== actor ||
      saved?.context?.session_id !== sessionId || saved?.contract?.goal !== state.goal ||
      !Array.isArray(saved?.contract?.acceptance_criteria) || saved.contract.acceptance_criteria.length !== state.criteria.length ||
      !saved.contract.acceptance_criteria.every((item, index) => item === state.criteria[index]) ||
      saved?.checkpoint?.state_data?._agent_task_scope?.version !== 2 ||
      saved.checkpoint.state_data._agent_task_scope.repo_root !== state.root ||
      !goalState || Object.entries(goalState).some(([key, value]) => JSON.stringify(savedGoal?.[key]) !== JSON.stringify(value))) {
    return { success: false, outcome_unknown: result?.outcome_unknown === true, error: "Agent OS checkpoint outcome is not confirmed" }
  }
  return result
}

/** Reconcile a completed task only with its exact binding and fresh receipts. */
export async function getCompletedTask(state, sessionId, options) {
  const result = await readBoundTask(state, sessionId, options, ["completed"])
  if (result?.success !== true) return result
  const { request } = transport(options, sessionId)
  const check = await request("/api/agent-state/verification", {action: "completion", root: state.root, task_id: state.taskId, session_id: sessionId}, false)
  const verification = check?.completion
  if (check?.success !== true || verification?.task_id !== state.taskId || verification.complete !== true ||
      !Array.isArray(verification.satisfied_criteria) || !Array.isArray(verification.unsatisfied_criteria) ||
      !Array.isArray(verification.stale_criteria) || verification.unsatisfied_criteria.length || verification.stale_criteria.length ||
      !state.criteria.every(item => verification.satisfied_criteria.includes(item))) {
    return {success: false, error: "completed task verification unavailable or stale"}
  }
  return result
}

/** Create a task only after the caller has durably recorded its intent. */
export async function createTask(state, sessionId, options) {
  validateBinding(state)
  if (typeof sessionId !== "string" || !sessionId || sessionId !== sessionId.trim() || sessionId.includes("\0")) throw new Error("session ID is required")
  const client = transport(options, sessionId)
  const { request, actor } = client
  const result = await request("/api/agent-state/tasks", {
    action: "create", root: state.root, task_id: state.taskId,
    idempotency_key: `create-${state.taskId}`, context: { session_id: sessionId },
    contract: { goal: state.goal, acceptance_criteria: state.criteria },
  }, true)
  const task = result?.task
  const actual = task?.contract?.acceptance_criteria
  if (result?.success !== true || task?.task_id !== state.taskId || task?.status !== "planned" || task?.owner !== actor ||
      task?.context?.session_id !== sessionId || task?.contract?.goal !== state.goal ||
      task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS creation outcome is not confirmed" }
  }
  const claimed = await claimTaskAttemptFence(client, state, sessionId)
  if (claimed?.success !== true) return { success: false, outcome_unknown: claimed?.outcome_unknown === true, error: "task session fence is unavailable" }
  return result
}

/** Send a completion request only to the explicitly configured loopback Hub. */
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
  const fence = claimed.attempt_fence
  const completed = await request("/api/agent-state/tasks", { action: "complete", root: state.root, task_id: state.taskId, expected_criteria: state.criteria, expected_binding: {goal: state.goal, session_id: sessionId}, attempt_fence: fence }, true)
  const task = completed?.task
  const actual = task?.contract?.acceptance_criteria
  if (completed?.success !== true || task?.task_id !== state.taskId || task?.status !== "completed" || task?.owner !== actor ||
      task?.contract?.goal !== state.goal || task?.context?.session_id !== sessionId ||
      task?.checkpoint?.state_data?._agent_task_scope?.version !== 2 || task?.checkpoint?.state_data?._agent_task_scope?.repo_root !== state.root ||
      !Array.isArray(actual) || actual.length !== state.criteria.length || !actual.every((item, i) => item === state.criteria[i])) {
    return { success: false, outcome_unknown: true, error: "Agent OS completion outcome is not confirmed" }
  }
  taskAttemptFences.delete(attemptFenceKey(client.origin, actor, state, sessionId))
  return completed
}
