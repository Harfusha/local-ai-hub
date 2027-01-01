import assert from "node:assert/strict"
import { EventEmitter } from "node:events"
import path from "node:path"
import test from "node:test"
import plugin, { appendHubContextGuidance, makeOpenCodeContextHook, openCodeSessionMeta, initializeMcpClient, openManagedMcpPipe, openMcp, opencodeEditedPath, opencodeMcpCallParams, routeHubAutoModelRequest, routeHubModelRequest, selectHubTools, selectManagedHubTools, usesManagedMcpPipe, usesNativeMcp } from "./index.js"

const coreTools = ["local_ai_status", "local_ai_repo", "local_ai_task", "local_ai_coord", "local_ai_artifact", "local_ai_rag"]
const tool = name => ({ name, description: name, inputSchema: { type: "object" } })
const repositoryRoot = path.resolve("repo")
const editedFile = path.join(repositoryRoot, "file.py")

test("OpenCode preserves every nonempty advertised Hub subset without inventing a required tool", () => {
  const full = [...coreTools, "local_ai_work"].map(tool)
  for (let mask = 1; mask < 1 << full.length; mask++) {
    const expected = full.filter((_item, index) => mask & (1 << index)).reverse()
    assert.deepEqual(selectHubTools([tool("unrelated"), ...expected]), expected)
  }
  assert.throws(() => selectHubTools(null), /invalid Local AI Hub MCP catalog/)
  assert.throws(() => selectHubTools([]), /advertised no supported tools/)
  assert.throws(() => selectHubTools([tool("unrelated")]), /advertised no supported tools/)
})

test("OpenCode stdio setup registers only a lean wire catalog and does not request another tool", async t => {
  const { default: childProcess } = await import("node:child_process")
  const { syncBuiltinESMExports } = await import("node:module")
  const methods = [], registered = [], hooks = {}
  const catalog = [{ ...tool("local_ai_repo"), inputSchema: {
    type: "object", properties: { action: { enum: ["git_status"] } },
  } }, tool("local_ai_artifact"), tool("unrelated")]
  const pipe = () => Object.assign(new EventEmitter(), { resume() {}, destroy() {} })
  const child = Object.assign(new EventEmitter(), { stdin: pipe(), stdout: pipe(), stderr: pipe(), kill() {} })
  child.stdin.write = frame => {
    const { method, id } = JSON.parse(frame)
    methods.push(method)
    if (method === "notifications/initialized") return true
    const result = method === "initialize" ? { protocolVersion: "2025-03-26" } : { tools: catalog }
    queueMicrotask(() => child.stdout.emit("data", Buffer.from(JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n")))
    return true
  }
  const spawn = t.mock.method(childProcess, "spawn", () => child)
  syncBuiltinESMExports()
  let dispose
  try {
    dispose = await plugin.setup({
      options: { server: { command: [process.execPath, "-m", "local_ai_hub.mcp_server"], cwd: repositoryRoot, environment: {} } },
      session: { hook: async (name, fn) => { hooks[name] = fn } },
      tool: { register: row => registered.push(row) },
    })
    assert.deepEqual(registered.map(row => row.name), ["local_ai_repo", "local_ai_artifact"])
    const event = { system: [], tools: Object.fromEntries(registered.map(row => [row.name, { name: row.name, inputSchema: row.parameters }])) }
    await hooks.context(event)
    assert.equal(event.system.length, 1)
    assert.match(event.system[0].text, /\(git_status\)/)
    assert.doesNotMatch(event.system[0].text, /local_ai_(rag|work|task|coord|artifact)|search|code_index|receipt/)
    assert.equal(spawn.mock.callCount(), 1)
    assert.deepEqual(methods, ["initialize", "notifications/initialized", "tools/list"])
  } finally {
    try { await dispose?.() } finally { spawn.mock.restore(); syncBuiltinESMExports() }
  }
})

test("OpenCode extension leaves Hub tool transport to the native MCP client when configured", () => {
  assert.equal(usesNativeMcp({ nativeMcp: true }), true)
  assert.equal(usesNativeMcp({ nativeMcp: false }), false)
  assert.equal(usesNativeMcp({}), false)
})

test("stdio MCP tool cancellation preserves the worker and sibling request", async () => {
  class Stream extends EventEmitter {
    writes = []
    write(data) { this.writes.push(String(data)); return true }
    resume() {}
    destroy() {}
  }
  class Child extends EventEmitter {
    stdin = new Stream()
    stdout = new Stream()
    stderr = new Stream()
    killed = false
    kill() { this.killed = true }
  }
  const child = new Child()
  const mcp = openMcp({
    command: [process.execPath, "-m", "local_ai_hub.mcp_server"],
    cwd: path.resolve("repo"),
    environment: {},
  }, { spawnProcess: () => child })
  const controller = new AbortController()
  const cancelled = mcp.request("tools/call", { name: "slow" }, controller.signal)
  const sibling = mcp.request("tools/call", { name: "sibling" })
  const [cancelledCall, siblingCall] = child.stdin.writes.slice(0, 2).map(line => JSON.parse(line))

  controller.abort()
  await assert.rejects(cancelled, /MCP request cancelled; outcome may be unknown/)
  const cancellation = JSON.parse(child.stdin.writes[2])
  assert.equal(cancellation.method, "notifications/cancelled")
  assert.deepEqual(cancellation.params, { requestId: cancelledCall.id })
  assert.equal(child.killed, false)

  child.stdout.emit("data", Buffer.from(JSON.stringify({ jsonrpc: "2.0", id: siblingCall.id, result: { ok: true } }) + "\n"))
  assert.deepEqual(await sibling, { ok: true })
  assert.equal(child.killed, false)
  mcp.stop()
})

test("OpenCode supplies the configured output limit only when the wire request omits one", async () => {
  const endpoint = "http://127.0.0.1:11435/api/chat/completions"
  const request = body => new Request(endpoint, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  })
  const event = body => ({ model: { id: "auto", providerID: "local-ai-hub" }, request: request(body) })
  const missing = event({ model: "auto", messages: [] })
  const controller = new AbortController()
  missing.request = new Request(endpoint, {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: "auto", messages: [] }), signal: controller.signal,
  })
  assert.equal(await routeHubModelRequest(missing, undefined, "http://127.0.0.1:11435", 2048), true)
  assert.equal(missing.request.signal.aborted, false)
  assert.deepEqual(await missing.request.json(), { model: "auto", messages: [], max_completion_tokens: 2048 })
  controller.abort()
  assert.equal(missing.request.signal.aborted, true)
  const unavailable = event({ model: "auto", messages: [] })
  assert.equal(await routeHubModelRequest(unavailable, undefined, "http://127.0.0.1:11435"), false)
  assert.deepEqual(await unavailable.request.json(), { model: "auto", messages: [] })
  for (const key of ["max_tokens", "max_completion_tokens"]) {
    const explicit = event({ model: "auto", [key]: 321 })
    assert.equal(await routeHubModelRequest(explicit, undefined, "http://127.0.0.1:11435", 2048), false)
    assert.equal((await explicit.request.json())[key], 321)
  }
  for (const invalid of [0, -1, 1.5, true, "2048", 32769, null]) {
    await assert.rejects(routeHubModelRequest(event({ model: "auto" }), undefined, "http://127.0.0.1:11435", invalid), /invalid output token limit/)
  }
  const otherEndpoint = event({ model: "auto" })
  otherEndpoint.request = new Request("http://127.0.0.1:11435/v1/chat/completions", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "auto" }),
  })
  await assert.rejects(routeHubModelRequest(otherEndpoint, undefined, "http://127.0.0.1:11435", 2048), /endpoint did not match/)
  assert.deepEqual(await otherEndpoint.request.json(), { model: "auto" })
})

test("OpenCode adds the canonical root to explicit and auto Hub model requests", async () => {
  const explicitRequest = new Request("http://127.0.0.1:11435/api/chat/completions", {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: "gemma4:12b-128k", messages: [] }),
  })
  const explicitEvent = { model: { id: "gemma4:12b-128k", providerID: "local-ai-hub" }, request: explicitRequest }
  assert.equal(await routeHubModelRequest(explicitEvent, repositoryRoot, "http://127.0.0.1:11435"), true)
  assert.deepEqual(await explicitEvent.request.json(), { model: "gemma4:12b-128k", messages: [], root: repositoryRoot })
  const request = new Request("http://127.0.0.1:11435/api/chat/completions", {
    method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ model: "auto", messages: [] }),
  })
  const event = { model: { id: "auto", providerID: "local-ai-hub" }, request }
  assert.equal(await routeHubAutoModelRequest(event, repositoryRoot, "http://127.0.0.1:11435"), true)
  assert.deepEqual(await event.request.json(), { model: "auto", messages: [], root: repositoryRoot })
  assert.equal(await routeHubAutoModelRequest({ model: { id: "gemma4:12b", providerID: "local-ai-hub" }, request }, repositoryRoot, "http://127.0.0.1:11435"), false)
})

test("Explicit Basalt long output survives the HTTP hook without widening auto/native", async () => {
  const origin = "http://127.0.0.1:11435"
  const event = id => ({ model: { id, providerID: "local-ai-hub" }, request: new Request(origin + "/api/chat/completions", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: id, messages: [] }),
  }) })
  const basalt = event("basalt:qwen4-35b-a3b-stq3")
  assert.equal(await routeHubModelRequest(basalt, repositoryRoot, origin, 65536), true)
  assert.equal((await basalt.request.json()).max_completion_tokens, 65536)
  for (const id of ["auto", "minicpm5:15b-a2.5b-q4-k-m"]) {
    await assert.rejects(routeHubModelRequest(event(id), repositoryRoot, origin, 65536), /invalid output token limit/)
  }
})

test("OpenCode rejects conflicting roots, non-JSON requests, and mismatched models", async () => {
  const request = (body, contentType = "application/json") => new Request("http://127.0.0.1:11435/api/chat/completions", {
    method: "POST", headers: { "content-type": contentType }, body,
  })
  const event = body => ({ model: { id: "auto", providerID: "local-ai-hub" }, request: body })
  await assert.rejects(routeHubModelRequest(event(request(JSON.stringify({ model: "auto", root: path.resolve("other") }))), repositoryRoot, "http://127.0.0.1:11435"), /different repository root/)
  await assert.rejects(routeHubModelRequest(event(request("{}", "application/jsonp")), repositoryRoot, "http://127.0.0.1:11435"), /requires a JSON request/)
  await assert.rejects(routeHubAutoModelRequest(event(request("{}", "text/plain")), repositoryRoot, "http://127.0.0.1:11435"), /requires a JSON request/)
  await assert.rejects(routeHubAutoModelRequest(
    event(new Request("http://127.0.0.1:11435/v1/chat/completions", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "auto" }) })),
    repositoryRoot, "http://127.0.0.1:11435",
  ), /endpoint did not match/)
  await assert.rejects(routeHubAutoModelRequest(
    event(request(JSON.stringify({ model: "auto", padding: "x".repeat(8 * 1024 * 1024) }))),
    repositoryRoot, "http://127.0.0.1:11435",
  ), /exceeds the size limit/)
  await assert.rejects(routeHubAutoModelRequest(event(request(JSON.stringify({ model: "auto" }))), repositoryRoot, "http://localhost:11435"), /IPv4 loopback origin/)
  await assert.rejects(routeHubModelRequest({ model: { id: "gemma4:12b-128k", providerID: "local-ai-hub" }, request: request(JSON.stringify({ model: "auto" })) }, repositoryRoot, "http://127.0.0.1:11435"), /model did not match/)
})

test("OpenCode scopes the routing hook to its Hub provider and disposes it", async () => {
  const registrations = []
  const disposed = []
  const cleanup = await plugin.setup({
    options: { server: { nativeMcp: true }, hubURL: "http://127.0.0.1:11435", modelEndpoint: "http://127.0.0.1:11435/api/chat/completions" },
    model: { transform: async callback => {
      callback({ list: providerID => providerID === "local-ai-hub" ? [
        { id: "auto", providerID: "local-ai-hub", limit: { output: 512 } },
        { id: "basalt:long", providerID: "local-ai-hub", limit: { context: 262144, output: 65536 } },
        { id: "basalt:unverified", providerID: "local-ai-hub", limit: { context: 32768, output: 65536 } },
        { id: "invalid", providerID: "local-ai-hub", limit: { output: 0 } },
        { id: "missing", providerID: "local-ai-hub", limit: {} },
      ] : [] })
      return { dispose: async () => disposed.push("model.transform") }
    } },
    storage: { get: async () => undefined },
    location: { project: { canonical: repositoryRoot } },
    session: { hook: async (...args) => {
      registrations.push(args)
      return { dispose: async () => disposed.push(args[0]) }
    } },
  })
  const route = registrations.find(([name]) => name === "http.request")
  assert.ok(route)
  assert.deepEqual(route[2], { providerID: "local-ai-hub" })
  const event = {
    model: { id: "auto", providerID: "local-ai-hub" },
    request: new Request("http://127.0.0.1:11435/api/chat/completions", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "auto", messages: [] }),
    }),
  }
  await route[1](event)
  assert.deepEqual(await event.request.json(), { model: "auto", messages: [], max_completion_tokens: 512, root: repositoryRoot })
  const longEvent = {
    model: { id: "basalt:long", providerID: "local-ai-hub" },
    request: new Request("http://127.0.0.1:11435/api/chat/completions", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "basalt:long", messages: [] }),
    }),
  }
  await route[1](longEvent)
  assert.equal((await longEvent.request.json()).max_completion_tokens, 65536)
  for (const id of ["invalid", "missing", "unlisted", "basalt:unverified"]) {
    const unavailable = {
      model: { id, providerID: "local-ai-hub" },
      request: new Request("http://127.0.0.1:11435/api/chat/completions", {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: id }),
      }),
    }
    await route[1](unavailable)
    assert.deepEqual(await unavailable.request.json(), { model: id, root: repositoryRoot })
  }
  await cleanup()
  assert.ok(disposed.includes("http.request"))
  assert.ok(disposed.includes("model.transform"))

  const managedRegistrations = []
  const managedCleanup = await plugin.setup({
    options: { server: { nativeMcp: true }, modelEndpoint: "http://127.0.0.1:25000/api/chat/completions" },
    model: { transform: async callback => {
      callback({ list: () => [{ id: "managed", limit: { output: 1024 } }] })
      return { dispose: async () => {} }
    } },
    storage: { get: async () => undefined },
    session: { hook: async (...args) => { managedRegistrations.push(args); return { dispose: async () => {} } } },
  })
  const managedRoute = managedRegistrations.find(([name]) => name === "http.request")
  const managedEvent = {
    model: { id: "managed", providerID: "local-ai-hub" },
    request: new Request("http://127.0.0.1:25000/api/chat/completions", {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "managed" }),
    }),
  }
  await managedRoute[1](managedEvent)
  assert.deepEqual(await managedEvent.request.json(), { model: "managed", max_completion_tokens: 1024 })
  await managedCleanup()
})

test("managed MCP exposes only status, fixed-scope repository status, and task lifecycle", () => {
  const managed = [tool("local_ai_status"), tool("local_ai_repo"), tool("local_ai_goal_task")]
  assert.deepEqual(selectManagedHubTools(managed), managed)
  assert.throws(() => selectManagedHubTools([...managed, tool("local_ai_task")]), /unexpected tool catalog/)
  assert.throws(() => selectManagedHubTools(managed.slice(0, 2)), /unexpected tool catalog/)
})

test("managed MCP tool calls carry validated host session and client identity outside arguments", () => {
  const metadata = openCodeSessionMeta({ sessionID: "ses_opencode_123" })
  assert.equal(metadata._meta["ai.opencode/sessionID"], "ses_opencode_123")
  assert.match(metadata._meta["ai.opencode/clientInstanceID"], /^[a-f0-9]{32}$/)
  assert.deepEqual(openCodeSessionMeta({}), {})
  assert.throws(() => openCodeSessionMeta({ sessionID: "  " }), /invalid OpenCode session ID/)
  const params = opencodeMcpCallParams("local_ai_coord", { action: "task_checkpoint" }, { sessionID: "ses_123" })
  assert.equal(params.name, "local_ai_coord")
  assert.deepEqual(params.arguments, { action: "task_checkpoint" })
  assert.equal(params._meta["ai.opencode/sessionID"], "ses_123")
  assert.match(params._meta["ai.opencode/clientInstanceID"], /^[a-f0-9]{32}$/)
})

test("managed OpenCode context hook gives accurate static guidance without project or network access", async () => {
  const ctx = Object.defineProperty({}, "location", { get() { throw new Error("managed context must not inspect project") } })
  const event = { system: [], tools: { local_ai_status: {}, local_ai_repo: {}, local_ai_goal_task: {} } }
  await makeOpenCodeContextHook(ctx, { transport: "managed_pipe" })(event)
  assert.match(event.system.at(-1).text, /local_ai_status/)
  assert.match(event.system.at(-1).text, /local_ai_repo.*git_status/)
  assert.match(event.system.at(-1).text, /local_ai_goal_task.*tasks bound to this OpenCode session/)
  assert.match(event.system.at(-1).text, /project_command.*Hub-configured command alias.*authentic receipts/)
  assert.match(event.system.at(-1).text, /Completion remains receipt-gated/)
  assert.equal(event.system.some(part => part.text.includes("Laya")), false)
})


test("managed context guidance follows the current tools across reused system arrays", async () => {
  const foreign = { type: "text", text: "Host note mentioning Managed Local AI Hub guidance: retained." }
  const opaque = { type: "text", get text() { throw new Error("never inspect unrelated system text") } }
  const messages = [{ role: "assistant", tool_calls: [{ id: "call_1", function: { name: "read", arguments: "{}" } }] },
    { role: "tool", tool_call_id: "call_1", content: "exact source" }]
  const tools = { local_ai_status: {}, local_ai_repo: {}, local_ai_goal_task: {} }
  const event = { system: [foreign, opaque], tools, messages }
  const hook = makeOpenCodeContextHook({}, { transport: "managed_pipe" })
  const beforeMessages = JSON.stringify(messages), beforeTools = JSON.stringify(tools)

  await hook(event)
  assert.equal(event.system.length, 3)
  const first = event.system[2]
  assert.match(first.text, /local_ai_goal_task.*project_command/)
  await hook(event)
  assert.equal(event.system[2], first)
  assert.equal(JSON.stringify(event.tools), beforeTools)
  assert.equal(JSON.stringify(event.messages), beforeMessages)

  event.tools = { local_ai_status: {}, local_ai_repo: {} }
  await hook(event)
  assert.equal(event.system.length, 3)
  assert.match(event.system[2].text, /Task lifecycle and receipts are unavailable/)
  assert.doesNotMatch(event.system[2].text, /project_command/)
  event.tools = tools
  await hook(event)
  assert.match(event.system[2].text, /project_command/)
  event.tools = { local_ai_repo: {} }
  await hook(event)
  assert.deepEqual(event.system, [foreign, opaque])
  assert.equal(event.messages, messages)
  assert.equal(JSON.stringify(event.messages), beforeMessages)
})

test("managed guidance never edits or removes a host-replaced fragment", async () => {
  const hook = makeOpenCodeContextHook({}, { transport: "managed_pipe" })
  const tools = { local_ai_status: {}, local_ai_repo: {}, local_ai_goal_task: {} }
  const event = { system: [], tools }
  await hook(event)
  const hostPart = event.system[0]
  hostPart.text = "Host replaced this text, including Managed Local AI Hub guidance:"
  event.tools = {}
  await hook(event)
  assert.deepEqual(event.system, [hostPart])
  event.tools = tools
  await hook(event)
  assert.equal(event.system.length, 2)
  assert.equal(event.system[0], hostPart)
  assert.match(event.system[1].text, /project_command/)
  event.tools = undefined
  await hook(event)
  assert.deepEqual(event.system, [hostPart])
})

test("managed guidance requires the advertised core and recognizes only the exact lifecycle tool", async () => {
  const hook = makeOpenCodeContextHook({}, { transport: "managed_pipe" })
  for (const tools of [
    { local_ai_status: null, local_ai_repo: {} },
    { local_ai_status: {}, local_ai_repo: { name: "unrelated" } },
    Object.create({ local_ai_status: {}, local_ai_repo: {} }),
  ]) {
    const event = { system: [], tools }
    await hook(event)
    assert.deepEqual(event.system, [])
  }
  const event = { system: [], tools: {
    local_ai_status: {}, local_ai_repo: {}, local_ai_goal_task: { name: "unrelated" },
  } }
  await hook(event)
  assert.equal(event.system.length, 1)
  assert.match(event.system[0].text, /Task lifecycle and receipts are unavailable/)
  assert.doesNotMatch(event.system[0].text, /project_command/)
})

test("managed MCP pipe retries pre-connect pipe races, then completes one authenticated request", async () => {
  const secret = "ab".repeat(32)
  const server = {
    transport: "managed_pipe",
    environment: {
      LOCAL_AI_PIPE_NAME: String.raw`\\.\pipe\lah-opencode-${"a".repeat(32)}`,
      LOCAL_AI_PIPE_SECRET: secret,
    },
  }
  assert.equal(usesManagedMcpPipe(server), true)
  let connections = 0
  let requestWrites = 0
  class PipeSocket extends EventEmitter {
    destroyed = false
    write(data, callback) {
      if (data.length === 1 && data[0] === 6) {
        callback?.()
        return true
      }
      requestWrites += 1
      const body = Buffer.from(JSON.stringify({ jsonrpc: "2.0", id: 1, result: { protocolVersion: "2025-03-26" } }))
      const response = Buffer.from(`HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\n\r\n`)
      const payload = Buffer.concat([response, body])
      const frame = Buffer.alloc(payload.length + 4)
      frame.writeUInt32BE(payload.length, 0)
      payload.copy(frame, 4)
      queueMicrotask(() => this.emit("data", Buffer.concat([frame, Buffer.alloc(4)])))
      return true
    }
    end() { queueMicrotask(() => this.emit("close")) }
    destroy() { this.destroyed = true; queueMicrotask(() => this.emit("close")) }
  }
  const pipe = openManagedMcpPipe(server, {
    connectPipe: () => {
      connections += 1
      const socket = new PipeSocket()
      if (connections === 1) queueMicrotask(() => socket.emit("error", Object.assign(new Error("pipe instance not ready"), { code: "ENOENT" })))
      else queueMicrotask(() => socket.emit("connect"))
      return socket
    },
  })
  assert.deepEqual(await pipe.request("initialize", { protocolVersion: "2025-03-26" }), { protocolVersion: "2025-03-26" })
  assert.equal(connections, 2)
  assert.equal(requestWrites, 1)
  pipe.stop()
})

test("managed discovery waits for the exact initialized notification acknowledgement", async () => {
  const server = {
    transport: "managed_pipe",
    environment: {
      LOCAL_AI_PIPE_NAME: String.raw`\\.\pipe\lah-opencode-${"d".repeat(32)}`,
      LOCAL_AI_PIPE_SECRET: "ab".repeat(32),
    },
  }
  for (const failAck of [false, true]) {
    const methods = []
    let ack
    let ackReady
    const notificationPending = new Promise(resolve => { ackReady = resolve })
    class PipeSocket extends EventEmitter {
      destroyed = false
      method = ""
      write(data, callback) {
        if (data.length === 1 && data[0] === 6) {
          if (this.method === "notifications/initialized") {
            ack = callback
            ackReady()
          } else callback?.()
          return true
        }
        const wire = data.subarray(32)
        const message = JSON.parse(wire.subarray(wire.indexOf("\r\n\r\n") + 4).toString("utf8"))
        this.method = message.method
        methods.push(message.method)
        let response
        if (message.method === "notifications/initialized") {
          assert.equal(Object.hasOwn(message, "id"), false)
          response = Buffer.from("HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n")
        } else {
          const result = message.method === "initialize" ? { protocolVersion: "2025-03-26" } : { tools: [] }
          const body = Buffer.from(JSON.stringify({ jsonrpc: "2.0", id: message.id, result }))
          response = Buffer.concat([Buffer.from(`HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\n\r\n`), body])
        }
        const frame = Buffer.alloc(response.length + 4)
        frame.writeUInt32BE(response.length, 0)
        response.copy(frame, 4)
        queueMicrotask(() => this.emit("data", Buffer.concat([frame, Buffer.alloc(4)])))
        return true
      }
      end() { queueMicrotask(() => this.emit("close")) }
      destroy() { this.destroyed = true; queueMicrotask(() => this.emit("close")) }
    }
    const pipe = openManagedMcpPipe(server, { connectPipe: () => {
      const socket = new PipeSocket()
      queueMicrotask(() => socket.emit("connect"))
      return socket
    } })
    try {
      const discovery = initializeMcpClient(pipe, { name: "synthetic", version: "1" })
        .then(() => pipe.request("tools/list", {}))
      // Register rejection early even if the notification fails synchronously.
      const outcome = discovery.then(value => ({ value }), error => ({ error }))
      await notificationPending
      await new Promise(resolve => setImmediate(resolve))
      assert.deepEqual(methods, ["initialize", "notifications/initialized"])
      ack(failAck ? new Error("synthetic acknowledgement failure") : undefined)
      const result = await outcome
      if (failAck) {
        assert.match(result.error?.message, /response acknowledgement failed/)
        assert.deepEqual(methods, ["initialize", "notifications/initialized"])
      } else {
        assert.deepEqual(result.value, { tools: [] })
        assert.deepEqual(methods, ["initialize", "notifications/initialized", "tools/list"])
      }
    } finally { pipe.stop() }
  }
})

test("MCP discovery does not replay a failed initialize or negotiate a different version", async () => {
  for (const outcome of [new Error("synthetic initialize timeout"), { protocolVersion: "wrong" }]) {
    const calls = []
    const mcp = {
      async request(method) { calls.push(method); if (outcome instanceof Error) throw outcome; return outcome },
      notify(method) { calls.push(method) },
    }
    await assert.rejects(initializeMcpClient(mcp, { name: "synthetic", version: "1" }),
      outcome instanceof Error ? /initialize timeout/ : /protocol negotiation failed/)
    assert.deepEqual(calls, ["initialize"])
  }
})

test("MCP discovery keeps stdio notification order and client metadata", async () => {
  const calls = []
  const info = { name: "synthetic", version: "1" }
  const mcp = {
    async request(method, params) { calls.push([method, params]); return { protocolVersion: "2025-03-26" } },
    notify(method) { calls.push([method]) },
  }
  await initializeMcpClient(mcp, info)
  assert.deepEqual(calls, [["initialize", { protocolVersion: "2025-03-26", capabilities: {}, clientInfo: info }], ["notifications/initialized"]])
})

test("managed MCP pipe never retries after request bytes may have been sent", async () => {
  const server = {
    transport: "managed_pipe",
    environment: {
      LOCAL_AI_PIPE_NAME: String.raw`\\.\pipe\lah-opencode-${"b".repeat(32)}`,
      LOCAL_AI_PIPE_SECRET: "cd".repeat(32),
    },
  }
  let connections = 0
  class PipeSocket extends EventEmitter {
    destroyed = false
    write(data) {
      if (!(data.length === 1 && data[0] === 6)) {
        queueMicrotask(() => this.emit("error", new Error("connection lost after send")))
      }
      return true
    }
    destroy() { this.destroyed = true; queueMicrotask(() => this.emit("close")) }
  }
  const pipe = openManagedMcpPipe(server, {
    connectPipe: () => {
      connections += 1
      const socket = new PipeSocket()
      queueMicrotask(() => socket.emit("connect"))
      return socket
    },
  })
  await assert.rejects(pipe.request("initialize", {}), /after request send; outcome may be unknown/)
  assert.equal(connections, 1)
})

test("managed MCP pipe stop aborts pending acknowledgement and cleans up", async () => {
  const server = {
    transport: "managed_pipe",
    environment: {
      LOCAL_AI_PIPE_NAME: String.raw`\\.\pipe\lah-opencode-${"c".repeat(32)}`,
      LOCAL_AI_PIPE_SECRET: "ef".repeat(32),
    },
  }
  let socket
  class PipeSocket extends EventEmitter {
    destroyed = false
    write(data, callback) {
      if (data.length === 1 && data[0] === 6) {
        queueMicrotask(() => this.emit("ack-pending"))
        return true
      }
      const body = Buffer.from(JSON.stringify({ jsonrpc: "2.0", id: 1, result: {} }))
      const response = Buffer.from(`HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\n\r\n`)
      const payload = Buffer.concat([response, body])
      const frame = Buffer.alloc(payload.length + 4)
      frame.writeUInt32BE(payload.length, 0)
      payload.copy(frame, 4)
      queueMicrotask(() => this.emit("data", Buffer.concat([frame, Buffer.alloc(4)])))
      return true
    }
    destroy() { this.destroyed = true; queueMicrotask(() => this.emit("close")) }
  }
  const pipe = openManagedMcpPipe(server, {
    connectPipe: () => {
      socket = new PipeSocket()
      queueMicrotask(() => socket.emit("connect"))
      return socket
    },
  })
  const pending = pipe.request("initialize", {})
  await new Promise(resolve => socket.once("ack-pending", resolve))
  pipe.stop()
  await assert.rejects(pending, /managed MCP pipe stopped/)
})

test("OpenCode static hook accepts only bounded absolute edit paths", () => {
  assert.equal(opencodeEditedPath("edit", { filePath: editedFile, newString: "secret" }), editedFile)
  assert.equal(opencodeEditedPath("read", { filePath: editedFile }), null)
  assert.equal(opencodeEditedPath("edit", { filePath: "relative.py" }), null)
  assert.equal(opencodeEditedPath("edit", { filePath: path.join(repositoryRoot, "a".repeat(4100)) }), null)
})

const repoSchema = actions => ({ inputSchema: { type: "object", properties: { action: { enum: actions } } } })

test("OpenCode recommends only direct exact advertised repository actions, not mandatory receipts", () => {
  const unrelated = { type: "text", get text() { throw new Error("never inspect unrelated system text") } }
  const event = { system: [unrelated], tools: { local_ai_repo: repoSchema(["code_index", "git_status"]) } }
  assert.equal(appendHubContextGuidance(event), true)
  assert.match(event.system[1].text, /code_index, git_status/)
  assert.doesNotMatch(event.system[1].text, /search|context,|Laya|receipt|local_ai_(coord|artifact)/i)
  assert.equal(appendHubContextGuidance(event), false)
  event.tools = { local_ai_repo: repoSchema(["search"]) }
  assert.equal(appendHubContextGuidance(event), true)
  assert.equal(event.system.length, 2)
  assert.match(event.system[1].text, /\(search\)/)
  assert.doesNotMatch(event.system[1].text, /code_index|git_status/)
  event.tools = { local_ai_status: {} }
  assert.equal(appendHubContextGuidance(event), true)
  assert.deepEqual(event.system, [unrelated])
  event.tools = { local_ai_repo: repoSchema(["context"]) }
  assert.equal(appendHubContextGuidance(event), true)
  event.system[1].text = "host replaced this fragment"
  event.tools = {}
  assert.equal(appendHubContextGuidance(event), false)
  assert.equal(event.system[1].text, "host replaced this fragment")
})

test("OpenCode does not infer a Hub from unrelated execute or names containing a substring", () => {
  for (const tools of [
    { execute: {} }, { abc_local_ai_repo: {} }, { local_ai_repo: null },
    { local_ai_repo: { name: "unrelated" } }, Object.create({ local_ai_repo: {} }),
    { local_ai_repo: repoSchema([]) }, { local_ai_repo: repoSchema(["unrelated"]) },
  ]) assert.equal(appendHubContextGuidance({ system: [], tools }), false)
  const event = { system: [], tools: { local_ai_repo: {} } }
  assert.equal(appendHubContextGuidance(event), true)
  assert.match(event.system[0].text, /only when its current schema offers a fitting read/)
  assert.doesNotMatch(event.system[0].text, /\b(search|code_index|git_status)\b/)
})

test("configured native OpenCode Code Mode suggests conditional discovery, never assumes connection", () => {
  const event = { system: [], tools: { execute: {} } }
  assert.equal(appendHubContextGuidance(event, {nativeMcp: true}), false)
  const server = {nativeMcp: true, command: [process.execPath, "-m", "local_ai_hub.mcp_server"]}
  assert.equal(appendHubContextGuidance(event, server), true)
  assert.match(event.system[0].text, /top-level `await search\(/)
  assert.match(event.system[0].text, /only if discovered/i)
  assert.doesNotMatch(event.system[0].text, /tools\["local-ai-hub"\]|local_ai_coord|receipt/)
  assert.equal(appendHubContextGuidance(event, server), false)
  assert.equal(appendHubContextGuidance(event, {nativeMcp: false}), true)
  assert.deepEqual(event.system, [])
})

test("ordinary context assembly never launches a per-turn process or inspects a prompt", async () => {
  const never = () => { throw new Error("context must not need project, process, or user content") }
  const server = Object.defineProperty({}, "command", { get: never })
  const ctx = Object.defineProperty({}, "location", { get: never })
  const event = Object.defineProperty({ system: [], tools: { local_ai_repo: {} } }, "messages", { get: never })
  const hook = makeOpenCodeContextHook(ctx, server)
  await hook(event); await hook(event)
  assert.equal(event.system.length, 1)
  assert.match(event.system[0].text, /Local AI Hub guidance:/)
})

test("only effective pre-edit callback remains; shell permission and contents stay with host", async () => {
  const hooks = new Map(), disposed = []
  const register = prefix => async (name, fn) => {
    hooks.set(prefix + name, fn)
    return { dispose() { disposed.push(prefix + name) } }
  }
  const server = { nativeMcp: true }
  const cleanup = await plugin.setup({
    options: { server }, location: { project: { canonical: repositoryRoot } },
    session: { hook: register("session.") }, tool: { hook: register("tool.") },
    permission: { hook: register("permission.") },
  })
  assert.deepEqual([...hooks.keys()].sort(), ["session.context", "tool.execute.before"])
  await hooks.get("tool.execute.before")({
    tool: "shell", get input() { throw new Error("shell commands are not hook telemetry") }
  })
  await cleanup()
  assert.deepEqual([...disposed].sort(), ["session.context", "tool.execute.before"])
})
