import assert from "node:assert/strict"
import { EventEmitter } from "node:events"
import path from "node:path"
import test from "node:test"
import plugin, { appendHubContextGuidance, appendPostEditContext, appendProactivePlanContext, makeOpenCodeContextHook, openCodeSessionMeta, openManagedMcpPipe, openMcp, opencodeEditedPath, opencodeMcpCallParams, opencodePermissionCommand, opencodePreToolTarget, routeHubAutoModelRequest, routeHubModelRequest, selectHubTools, selectManagedHubTools, usesManagedMcpPipe, usesNativeMcp } from "./index.js"

const coreTools = ["local_ai_status", "local_ai_repo", "local_ai_task", "local_ai_coord", "local_ai_artifact", "local_ai_rag"]
const tool = name => ({ name, description: name, inputSchema: { type: "object" } })
const repositoryRoot = path.resolve("repo")
const editedFile = path.join(repositoryRoot, "file.py")

test("OpenCode exposes local work only when the live Hub schema advertises it", () => {
  const coreCatalog = coreTools.map(tool)
  const fullCatalog = [...coreCatalog, tool("local_ai_work")]
  assert.deepEqual(selectHubTools(coreCatalog).map(item => item.name), coreTools)
  assert.deepEqual(selectHubTools(fullCatalog).map(item => item.name), [...coreTools, "local_ai_work"])
  assert.throws(() => selectHubTools(coreCatalog.slice(1)), /missing a core tool/)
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

test("OpenCode static findings append as tool context only", () => {
  const event = { result: { content: [{ type: "text", text: "updated" }], metadata: { preserved: true } } }
  assert.equal(appendPostEditContext(event, "syntax error"), true)
  assert.equal(event.result.content.at(-1).text, "Local AI Hub static check: syntax error")
  assert.deepEqual(event.result.metadata, { preserved: true })
  assert.equal(appendPostEditContext({ result: { output: "updated" } }, "warning"), false)
})

test("OpenCode permission command checks every bounded shell resource", () => {
  assert.equal(opencodePermissionCommand({ action: "shell", resources: ["git status", "python -m pytest -q"] }), "git status\npython -m pytest -q")
  assert.equal(opencodePermissionCommand({ action: "shell", resources: ["git status", "x".repeat(4100)] }), null)
  assert.equal(opencodePermissionCommand({ action: "edit", resources: ["file.py"] }), null)
})

test("OpenCode adds Laya guidance only when Hub tools are available", () => {
  const event = { system: [{ type: "text", text: "existing system" }], tools: { local_ai_repo: {} } }
  assert.equal(appendHubContextGuidance(event), true)
  assert.match(event.system.at(-1).text, /Laya output as advisory/)
  assert.match(event.system.at(-1).text, /host permissions/)
  assert.equal(appendHubContextGuidance(event), false)
  assert.equal(appendHubContextGuidance({ system: [], tools: { read: {} } }), false)
})

test("OpenCode explains Hub Code Mode namespace when native MCP is compressed", () => {
  const event = { system: [{ type: "text", text: "existing system" }], tools: { execute: { description: "Execute code" } } }
  assert.equal(appendHubContextGuidance(event), true)
  assert.match(event.system.at(-1).text, /await search\(/)
  assert.match(event.system.at(-1).text, /top-level `await search/)
  assert.match(event.system.at(-1).text, /never call `tools\.search`/)
  assert.match(event.system.at(-1).text, /tools\["local-ai-hub"\]\.local_ai_repo/)
  assert.match(event.system.at(-1).text, /structuredContent/)
  assert.match(event.system.at(-1).text, /first_result_path/)
  assert.match(event.system.at(-1).text, /Do not stringify full Hub tool results/)
  assert.match(event.system.at(-1).text, /action: ["']search["']/)
  assert.match(event.system.at(-1).text, /do not guess underscore namespaces or use .*list_mcp_resources/i)
})

test("OpenCode proactive plan context injects active project context into system", () => {
  const event = { system: [{ type: "text", text: "base system" }] }
  assert.equal(appendProactivePlanContext(event, "Local AI Hub Proactive Context: active plan"), true)
  assert.equal(event.system.length, 2)
  assert.equal(event.system.at(-1).text, "Local AI Hub Proactive Context: active plan")
  assert.equal(appendProactivePlanContext(event, "Local AI Hub Proactive Context: active plan"), false)
  assert.equal(appendProactivePlanContext(null, "plan"), false)
  assert.equal(appendProactivePlanContext(event, ""), false)
})

test("OpenCode pre-tool target extracts shell command and bounded edit file paths", () => {
  assert.deepEqual(opencodePreToolTarget("bash", { command: "python -m pytest -q" }), { type: "command", target: "python -m pytest -q" })
  assert.deepEqual(opencodePreToolTarget("shell", { cmd: "git status" }), { type: "command", target: "git status" })
  assert.deepEqual(opencodePreToolTarget("edit", { filePath: editedFile }), { type: "file", target: editedFile })
  assert.equal(opencodePreToolTarget("edit", { filePath: "relative.py" }), null)
  assert.equal(opencodePreToolTarget("read", { filePath: editedFile }), null)
  assert.equal(opencodePreToolTarget("bash", { command: "" }), null)
  assert.equal(opencodePreToolTarget("bash", { command: "a".repeat(5000) }), null)
})
