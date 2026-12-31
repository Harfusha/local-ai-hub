import test from "node:test"
import assert from "node:assert/strict"
import { createHash } from "node:crypto"
import { EventEmitter } from "node:events"
import { realpath } from "node:fs/promises"
import net from "node:net"
import path from "node:path"
import { fileURLToPath } from "node:url"
import goalPlugin, { resolveManagedPipeServer } from "../../tools/opencode_goal/index.js"

const environment = {
  LOCAL_AI_PIPE_NAME: "\\\\.\\pipe\\lah-opencode-" + "a".repeat(32),
  LOCAL_AI_PIPE_SECRET: "b".repeat(64),
}
const server = { transport: "managed_pipe", environment }

function stubNativePipe(t, toolName = "local_ai_goal_task",
  goalReply = () => ({ success: false, status_code: 404 }), notificationAck = null) {
  const calls = []
  t.mock.method(net, "connect", name => {
    assert.equal(name, environment.LOCAL_AI_PIPE_NAME)
    const socket = new EventEmitter()
    let replied = false
    let method
    socket.write = (bytes, acknowledge) => {
      if (replied) {
        assert.deepEqual(bytes, Buffer.from([6]))
        if (method === "notifications/initialized" && notificationAck) notificationAck(acknowledge)
        else queueMicrotask(acknowledge)
        return true
      }
      replied = true
      assert.equal(bytes.subarray(0, 32).toString("hex"), environment.LOCAL_AI_PIPE_SECRET)
      const separator = bytes.indexOf("\r\n\r\n", 32)
      assert.match(bytes.subarray(32, separator).toString("ascii"), /^POST \/mcp HTTP\/1\.1\r\n/)
      const message = JSON.parse(bytes.subarray(separator + 4).toString("utf8"))
      calls.push(message)
      method = message.method
      let response
      if (message.method === "notifications/initialized") {
        response = Buffer.from("HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
      } else {
        const result = message.method === "initialize" ? { protocolVersion: "2025-03-26" }
          : message.method === "tools/list" ? { tools: [{ name: toolName }] }
            : { structuredContent: goalReply(message.params) }
        const body = JSON.stringify({ jsonrpc: "2.0", id: message.id, result })
        response = Buffer.from(
          `HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${Buffer.byteLength(body)}\r\n\r\n${body}`
        )
      }
      const length = Buffer.alloc(4)
      length.writeUInt32BE(response.length)
      queueMicrotask(() => socket.emit("data", Buffer.concat([length, response, Buffer.alloc(4)])))
      return true
    }
    socket.end = () => {}
    socket.destroy = () => {}
    queueMicrotask(() => socket.emit("connect"))
    return socket
  })
  return calls
}

async function managedContext() {
  const workspaceRoot = await realpath(path.dirname(fileURLToPath(import.meta.url)))
  const repositoryRoot = path.resolve(workspaceRoot, "../..")
  let directory = workspaceRoot
  const commands = new Map()
  const events = []
  const ctx = {
    rpc: { register: async channel => {
      assert.equal(channel.id, "local-ai-hub.goal")
      return { events: { emit: async (name, payload) => events.push({ name, payload }) } }
    } },
    options: { server, workspaceRoot, repositoryRoot },
    session: { get: async () => ({ location: { directory } }) },
    client: { session: { interrupt: async () => ({ interrupted: true }) } },
    storage: { get: async () => undefined, set: async () => {} },
    command: { transform: async fn => fn({ add: value => commands.set(value.name, value) }) },
    tool: { transform: async fn => fn({ add: () => {} }) },
    event: { subscribe: ({ signal }) => (async function* () {
      await new Promise(resolve => signal.addEventListener("abort", resolve, { once: true }))
    })() },
  }
  return { ctx, commands, events, repositoryRoot, moveSession: value => { directory = value } }
}

test("managed goal setup uses the canonical named pipe and exact workspace binding", async t => {
  const calls = stubNativePipe(t)
  const { ctx, commands, events, repositoryRoot, moveSession } = await managedContext()
  const stop = await goalPlugin.setup(ctx)
  t.after(stop)

  const sessionID = "ses-managed-goal-status"
  const status = () => commands.get("goal").execute({ sessionID, prompt: { text: "/goal status" } })
  await status()
  assert.deepEqual(events, [{ name: "status", payload: { sessionID, status: "NO_GOAL" } }])

  assert.equal(calls.find(call => call.method === "initialize").params.protocolVersion, "2025-03-26")
  assert.equal(calls.some(call => call.method === "tools/list"), true)
  const request = calls.find(call => call.method === "tools/call").params
  assert.equal(request.name, "local_ai_goal_task")
  assert.equal(request.arguments.action, "get")
  assert.equal(request.arguments.root, repositoryRoot)
  assert.equal(Object.hasOwn(request.arguments, "session_id"), false)
  assert.deepEqual(Object.keys(request._meta).sort(), ["ai.opencode/clientInstanceID", "ai.opencode/sessionID"])
  assert.equal(request._meta["ai.opencode/sessionID"], sessionID)
  assert.match(request._meta["ai.opencode/clientInstanceID"], /^[a-f0-9]{32}$/)

  moveSession(repositoryRoot)
  await assert.rejects(status, /session directory does not match the managed workspace/)
  assert.equal(events.length, 1)
  assert.equal(calls.filter(call => call.method === "tools/call").length, 1)
})

test("managed goal pause persists the exact fenced Agent OS checkpoint", async t => {
  const { ctx, commands, repositoryRoot } = await managedContext()
  const sessionID = "ses-managed-goal-pause"
  const taskId = `goal-${createHash("sha256").update(sessionID).digest("hex")}`
  const goal = "Verify the project"
  const criteria = ["configured test"]
  const state = { taskId, root: repositoryRoot, goal, criteria, status: "CONTINUE",
    turns: 0, maxTurns: 4, epoch: "running" }
  let task = {
    task_id: taskId, repo_root: repositoryRoot, owner: "opencode-local", status: "active", checkpoint_revision: "a".repeat(64),
    context: { session_id: sessionID },
    contract: { goal, acceptance_criteria: criteria },
    checkpoint: { state_data: {
      _agent_task_scope: { version: 4, repo_root: repositoryRoot, project_id: "fixture",
        worktree_id: "fixture-worktree", snapshot_id: "fixture-snapshot" },
      _opencode_goal: { version: 1, revision: 1, state },
    } },
  }
  let fence
  const calls = stubNativePipe(t, "local_ai_goal_task", request => {
    const { arguments: args, _meta } = request
    assert.equal(_meta["ai.opencode/sessionID"], sessionID)
    assert.equal(args.root, repositoryRoot)
    if (args.action === "claim") {
      fence = { resource: "fixture-task", work_id: taskId, attempt_id: "c".repeat(32),
        owner_id: `opencode-local:${_meta["ai.opencode/clientInstanceID"]}`,
        fencing_token: 7, expires_at: 9_999_999_999, scope_id: `project:${sessionID}` }
      return { success: true, attempt_fence: fence }
    }
    if (args.action === "checkpoint") {
      assert.equal(args.expected_revision, task.checkpoint_revision)
      assert.deepEqual(args.expected_binding, { goal, session_id: sessionID })
      assert.deepEqual(args.expected_criteria, criteria)
      assert.equal(args.expected_root, repositoryRoot)
      assert.deepEqual(args.attempt_fence, fence)
      assert.match(args.idempotency_key, /^opencode-goal-[a-f0-9]{32}$/)
      assert.equal(Object.hasOwn(args, "session_id"), false)
      task = { ...task, checkpoint: args.checkpoint }
    } else {
      assert.equal(args.action, "get")
    }
    return { success: true, task }
  })
  const stop = await goalPlugin.setup(ctx)
  t.after(stop)

  await commands.get("goal").execute({ sessionID, prompt: { text: "/goal pause" } })
  assert.equal(task.checkpoint.state_data._opencode_goal.revision, 2)
  assert.equal(task.checkpoint.state_data._opencode_goal.state.status, "PAUSED")
  assert.equal(calls.filter(call => call.params?.arguments?.action === "checkpoint").length, 1)
})

test("managed goal setup waits for the initialized receipt and rejects failed acknowledgement", async t => {
  let acknowledge
  let notifyReady
  const notificationPending = new Promise(resolve => { notifyReady = resolve })
  const calls = stubNativePipe(t, "local_ai_goal_task", undefined, callback => {
    acknowledge = callback
    notifyReady()
  })
  const { ctx, commands } = await managedContext()
  const setup = goalPlugin.setup(ctx)
  const outcome = setup.then(stop => ({ stop }), error => ({ error }))
  await notificationPending
  await new Promise(resolve => setImmediate(resolve))
  try {
    assert.deepEqual(calls.map(call => call.method), ["initialize", "notifications/initialized"])
    assert.equal(commands.size, 0)
  } finally {
    acknowledge(new Error("synthetic acknowledgement failure"))
  }
  const result = await outcome
  if (result.stop) result.stop()
  assert.match(result.error?.message, /response acknowledgement failed/)
  assert.equal(commands.size, 0)
  assert.deepEqual(calls.map(call => call.method), ["initialize", "notifications/initialized"])
})

test("managed goal setup rejects an obsolete tool catalog", async t => {
  stubNativePipe(t, "local_ai_goal")
  const { ctx } = await managedContext()
  await assert.rejects(goalPlugin.setup(ctx), /managed goal MCP tool is unavailable/)
})

test("managed goal resolves native credentials and ignores the obsolete loopback port", () => {
  assert.deepEqual(resolveManagedPipeServer({ environment }), server)
  assert.equal(resolveManagedPipeServer({ environment: { LOCAL_AI_PIPE_PORT: "11436" } }), null)
})

test("managed goal setup rejects an invalid explicit server before using a configured Hub URL", async () => {
  const { ctx } = await managedContext()
  ctx.options = { ...ctx.options, server: false, hubURL: "http://127.0.0.1:11435" }
  await assert.rejects(goalPlugin.setup(ctx), /invalid managed MCP pipe configuration/)
})
