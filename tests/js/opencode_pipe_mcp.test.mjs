import assert from "node:assert/strict"
import test from "node:test"
import http from "node:http"
import { spawn } from "node:child_process"
import { fileURLToPath } from "node:url"
import { forwardMcpMessage, validateBridgePort } from "../../tools/opencode_pipe_mcp.cjs"

const adapterPath = fileURLToPath(new URL("../../tools/opencode_pipe_mcp.cjs", import.meta.url))

test("managed MCP adapter accepts only a numeric loopback bridge port", () => {
  assert.equal(validateBridgePort("1234"), 1234)
  for (const value of [0, 65536, "https://example.invalid", "", true]) {
    assert.throws(() => validateBridgePort(value), /bridge port/)
  }
})

test("managed MCP adapter sends only its fixed JSON-RPC route to loopback", async () => {
  let observed
  const server = http.createServer((request, response) => {
    const chunks = []
    request.on("data", chunk => chunks.push(chunk))
    request.on("end", () => {
      observed = {
        method: request.method,
        path: request.url,
        host: request.headers.host,
        contentType: request.headers["content-type"],
        body: JSON.parse(Buffer.concat(chunks).toString("utf8")),
      }
      const body = '{"jsonrpc":"2.0","id":7,"result":{"tools":[]}}'
      response.writeHead(200, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) })
      response.end(body)
    })
  })
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve))
  try {
    const message = { jsonrpc: "2.0", id: 7, method: "tools/list", params: {} }
    const result = await forwardMcpMessage(server.address().port, message)
    assert.deepEqual(result, { jsonrpc: "2.0", id: 7, result: { tools: [] } })
    assert.deepEqual(observed, {
      method: "POST",
      path: "/api/opencode/mcp",
      host: `127.0.0.1:${server.address().port}`,
      contentType: "application/json",
      body: message,
    })
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  }
})

test("managed MCP adapter rejects unadvertised methods before transport", async () => {
  await assert.rejects(
    forwardMcpMessage(11435, { jsonrpc: "2.0", id: 1, method: "resources/read", params: {} }),
    /invalid managed MCP request/,
  )
})

test("managed MCP adapter forwards the legacy ping control request", async () => {
  const server = http.createServer((request, response) => {
    const chunks = []
    request.on("data", chunk => chunks.push(chunk))
    request.on("end", () => {
      const message = JSON.parse(Buffer.concat(chunks).toString("utf8"))
      assert.equal(message.method, "ping")
      const body = JSON.stringify({ jsonrpc: "2.0", id: message.id, result: {} })
      response.writeHead(200, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(body) })
      response.end(body)
    })
  })
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve))
  try {
    const message = { jsonrpc: "2.0", id: 8, method: "ping", params: {} }
    assert.deepEqual(await forwardMcpMessage(server.address().port, message), {
      jsonrpc: "2.0", id: 8, result: {},
    })
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  }
})

test("managed MCP sidecar reports bounded transport failures on stderr", async () => {
  const server = http.createServer((_request, response) => {
    response.writeHead(502, { "Content-Type": "text/plain" })
    response.end("bridge unavailable")
  })
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve))
  const child = spawn(process.execPath, [adapterPath, String(server.address().port)], {
    stdio: ["pipe", "pipe", "pipe"],
  })
  const stdout = []
  const stderr = []
  child.stdout.on("data", chunk => stdout.push(chunk))
  child.stderr.on("data", chunk => stderr.push(chunk))
  try {
    child.stdin.end(JSON.stringify({ jsonrpc: "2.0", id: 9, method: "tools/list", params: {} }) + "\n")
    const exitCode = await new Promise((resolve, reject) => {
      child.once("error", reject)
      child.once("close", resolve)
    })
    assert.equal(exitCode, 0)
    assert.deepEqual(JSON.parse(Buffer.concat(stdout).toString("utf8")), {
      jsonrpc: "2.0", id: 9,
      error: { code: -32603, message: "Managed MCP request failed: Error: managed MCP bridge returned an invalid response" },
    })
    assert.match(Buffer.concat(stderr).toString("utf8"), /managed MCP bridge returned an invalid response/)
  } finally {
    child.kill()
    await new Promise(resolve => server.close(resolve))
  }
})
