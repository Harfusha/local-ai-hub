import test from "node:test"
import assert from "node:assert/strict"
import { copyFileSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs"
import http from "node:http"
import os from "node:os"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { resolveManagedPipeServer } from "../../tools/opencode_goal/index.js"
import { openMcp } from "../../plugins/opencode/local-ai-hub/index.js"

test("managed goal plugin resolves the session-provided pipe port and staged adapter", async (t) => {
  const root = mkdtempSync(path.join(os.tmpdir(), "opencode-goal-pipe-"))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  mkdirSync(path.join(root, "tools", "opencode_goal"), { recursive: true })
  mkdirSync(path.join(root, "tools"), { recursive: true })
  const bin = path.join(root, "bin")
  mkdirSync(bin)
  writeFileSync(path.join(bin, process.platform === "win32" ? "node.exe" : "node"), "not the runtime")
  const adapter = path.join(root, "tools", "opencode_pipe_mcp.cjs")
  copyFileSync(new URL("../../tools/opencode_pipe_mcp.cjs", import.meta.url), adapter)
  const observed = []
  const bridge = http.createServer((request, response) => {
    const chunks = []
    request.on("data", chunk => chunks.push(chunk))
    request.on("end", () => {
      const message = JSON.parse(Buffer.concat(chunks).toString("utf8"))
      observed.push({ method: request.method, path: request.url, message })
      const result = message.method === "initialize"
        ? { protocolVersion: message.params.protocolVersion }
        : message.method === "tools/list" ? { tools: [{ name: "local_ai_goal" }] }
          : { structuredContent: { success: true } }
      const body = JSON.stringify({ jsonrpc: "2.0", id: message.id, result })
      response.writeHead(200, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) })
      response.end(body)
    })
  })
  await new Promise(resolve => bridge.listen(0, "127.0.0.1", resolve))
  t.after(() => new Promise(resolve => bridge.close(() => resolve())))
  const moduleURL = pathToFileURL(path.join(root, "tools", "opencode_goal", "index.js")).href

  const server = resolveManagedPipeServer({
    moduleURL,
    environment: { LOCAL_AI_PIPE_PORT: String(bridge.address().port), PATH: bin },
  })

  assert.deepEqual(server, {
    command: [process.execPath, adapter, String(bridge.address().port)],
    cwd: root,
    environment: {},
  })
  assert.equal(resolveManagedPipeServer({ environment: {}, moduleURL }), null)
  const runtimeServer = {
    ...server,
    command: [path.join(root, "opencode.exe"), ...server.command.slice(1)],
  }
  const mcp = openMcp(runtimeServer)
  try {
    const initialized = await mcp.request("initialize", {
      protocolVersion: "2025-11-25", capabilities: {},
      clientInfo: { name: "goal-test", version: "1" },
    })
    mcp.notify("notifications/initialized")
    const catalog = await mcp.request("tools/list", {})
    const probe = await mcp.request("tools/call", { name: "probe", arguments: {} })
    assert.equal(initialized.protocolVersion, "2025-11-25")
    assert.equal(catalog.tools[0].name, "local_ai_goal")
    assert.equal(probe.structuredContent.success, true)
    assert.deepEqual(observed.map(item => [item.method, item.path, item.message.method]), [
      ["POST", "/api/opencode/mcp", "initialize"],
      ["POST", "/api/opencode/mcp", "tools/list"],
      ["POST", "/api/opencode/mcp", "tools/call"],
    ])
  } finally {
    await mcp.stop()
    await new Promise((resolve, reject) => bridge.close(error => error ? reject(error) : resolve()))
  }
})

test("managed goal plugin rejects invalid session pipe ports", () => {
  for (const port of ["0", "65536", "https://127.0.0.1", "01"]) {
    assert.throws(() => resolveManagedPipeServer({
      environment: { LOCAL_AI_PIPE_PORT: port },
      moduleURL: import.meta.url,
    }), /managed pipe port is invalid/)
  }
})
