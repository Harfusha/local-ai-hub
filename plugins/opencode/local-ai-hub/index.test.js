import assert from "node:assert/strict"
import test from "node:test"
import plugin, { appendHubContextGuidance, appendPostEditContext, opencodeEditedPath, opencodeMcpCallParams, opencodePermissionCommand, routeHubAutoModelRequest, selectHubTools, usesNativeMcp } from "./index.js"

const coreTools = ["local_ai_status", "local_ai_repo", "local_ai_task", "local_ai_coord", "local_ai_artifact", "local_ai_rag"]
const tool = name => ({ name, description: name, inputSchema: { type: "object" } })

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

test("OpenCode forwards session identity as MCP metadata, outside tool arguments", () => {
  const params = opencodeMcpCallParams("local_ai_coord", { action: "task_checkpoint" }, { sessionID: "ses_123" })
  assert.equal(params.name, "local_ai_coord")
  assert.deepEqual(params.arguments, { action: "task_checkpoint" })
  assert.equal(params._meta["ai.opencode/sessionID"], "ses_123")
  assert.match(params._meta["ai.opencode/clientInstanceID"], /^[a-f0-9]{32}$/)
})

test("OpenCode adds canonical root only to the configured Hub auto-model request", async () => {
  const request = new Request("http://127.0.0.1:11435/api/chat/completions", {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ model: "auto", messages: [] }),
  })
  const event = { model: { id: "auto", providerID: "local-ai-hub" }, request }
  assert.equal(await routeHubAutoModelRequest(event, "C:\\repo", "http://127.0.0.1:11435"), true)
  assert.deepEqual(await event.request.json(), { model: "auto", messages: [], root: "C:\\repo" })
  const explicit = { model: { id: "gemma4:12b", providerID: "local-ai-hub" }, request }
  assert.equal(await routeHubAutoModelRequest(explicit, "C:\\repo", "http://127.0.0.1:11435"), false)
})

test("OpenCode blocks Hub auto routing when the request carries a different root", async () => {
  const event = {
    model: { id: "auto", providerID: "local-ai-hub" },
    request: new Request("http://127.0.0.1:11435/api/chat/completions", {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ model: "auto", root: "C:\\other", messages: [] }),
    }),
  }
  await assert.rejects(routeHubAutoModelRequest(event, "C:\\repo", "http://127.0.0.1:11435"), /different repository root/)
})

test("OpenCode Hub auto routing rejects untrusted origins and oversized or invalid requests", async () => {
  const route = request => ({ model: { id: "auto", providerID: "local-ai-hub" }, request })
  const body = JSON.stringify({ model: "auto", messages: [] })
  await assert.rejects(routeHubAutoModelRequest(
    route(new Request("http://127.0.0.1:11435/api/chat/completions", { method: "POST", headers: { "content-type": "application/json" }, body })),
    "C:\\repo", "http://localhost:11435",
  ), /IPv4 loopback origin/)
  await assert.rejects(routeHubAutoModelRequest(
    route(new Request("http://127.0.0.1:11435/v1/chat/completions", { method: "POST", headers: { "content-type": "application/json" }, body })),
    "C:\\repo", "http://127.0.0.1:11435",
  ), /endpoint did not match/)
  await assert.rejects(routeHubAutoModelRequest(
    route(new Request("http://127.0.0.1:11435/api/chat/completions", { method: "POST", headers: { "content-type": "text/plain" }, body })),
    "C:\\repo", "http://127.0.0.1:11435",
  ), /requires a JSON request/)
  await assert.rejects(routeHubAutoModelRequest(
    route(new Request("http://127.0.0.1:11435/api/chat/completions", { method: "POST", headers: { "content-type": "application/jsonp" }, body })),
    "C:\\repo", "http://127.0.0.1:11435",
  ), /requires a JSON request/)
  const oversized = JSON.stringify({ model: "auto", messages: [], padding: "x".repeat(8 * 1024 * 1024) })
  await assert.rejects(routeHubAutoModelRequest(
    route(new Request("http://127.0.0.1:11435/api/chat/completions", { method: "POST", headers: { "content-type": "application/json" }, body: oversized })),
    "C:\\repo", "http://127.0.0.1:11435",
  ), /exceeds the size limit/)
})

test("OpenCode registers Hub routing only for the managed provider and disposes it", async () => {
  const registrations = []
  const disposed = []
  const cleanup = await plugin.setup({
    options: { server: { nativeMcp: true }, hubURL: "http://127.0.0.1:11435" },
    storage: { get: async () => undefined },
    location: { project: { canonical: "C:\\repo" } },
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
  assert.equal((await event.request.json()).root, "C:\\repo")
  await cleanup()
  assert.ok(disposed.includes("http.request"))
})

test("OpenCode static hook accepts only bounded absolute edit paths", () => {
  assert.equal(opencodeEditedPath("edit", { filePath: "C:\\repo\\file.py", newString: "secret" }), "C:\\repo\\file.py")
  assert.equal(opencodeEditedPath("read", { filePath: "C:\\repo\\file.py" }), null)
  assert.equal(opencodeEditedPath("edit", { filePath: "relative.py" }), null)
  assert.equal(opencodeEditedPath("edit", { filePath: `C:\\repo\\${"a".repeat(4100)}` }), null)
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
