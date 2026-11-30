"use strict"

const http = require("node:http")
const { StringDecoder } = require("node:string_decoder")

const MAX_LINE = 65536
const MAX_RESPONSE = 65536
const MAX_PENDING = 8
const REQUEST_TIMEOUT_MS = 15000
const METHODS = new Set(["initialize", "ping", "tools/list", "tools/call"])

function validateBridgePort(value) {
  if (typeof value === "boolean") throw new Error("invalid managed bridge port")
  const port = typeof value === "number" ? value : Number(value)
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("invalid managed bridge port")
  return port
}

function forwardMcpMessage(port, message, signal) {
  const bridgePort = validateBridgePort(port)
  if (!message || typeof message !== "object" || Array.isArray(message) ||
      message.jsonrpc !== "2.0" || !METHODS.has(message.method) ||
      (typeof message.id !== "string" && !Number.isSafeInteger(message.id))) {
    return Promise.reject(new Error("invalid managed MCP request"))
  }
  if (signal?.aborted) return Promise.reject(new Error("managed MCP request cancelled; outcome may be unknown"))
  const body = Buffer.from(JSON.stringify(message), "utf8")
  if (body.length > MAX_LINE) return Promise.reject(new Error("managed MCP request exceeds limit"))
  return new Promise((resolve, reject) => {
    let settled = false
    const cleanup = () => signal?.removeEventListener("abort", cancel)
    const finish = (callback, value) => {
      if (settled) return
      settled = true
      cleanup()
      callback(value)
    }
    const request = http.request({
      host: "127.0.0.1", port: bridgePort, method: "POST", path: "/api/opencode/mcp",
      headers: { "Content-Type": "application/json", "Content-Length": body.length, Connection: "close" },
      timeout: REQUEST_TIMEOUT_MS,
    }, response => {
      const chunks = []
      let size = 0
      response.on("error", error => finish(reject, error))
      response.on("data", chunk => {
        size += chunk.length
        if (size > MAX_RESPONSE) request.destroy(new Error("managed MCP response exceeds limit"))
        else chunks.push(chunk)
      })
      response.on("end", () => {
        if (response.statusCode !== 200 ||
            response.headers["content-type"]?.split(";", 1)[0].trim().toLowerCase() !== "application/json") {
          return finish(reject, new Error("managed MCP bridge returned an invalid response"))
        }
        try {
          const result = JSON.parse(Buffer.concat(chunks).toString("utf8"))
          if (!result || result.jsonrpc !== "2.0" || result.id !== message.id) throw new Error("invalid MCP response")
          finish(resolve, result)
        } catch { finish(reject, new Error("managed MCP bridge returned invalid JSON-RPC")) }
      })
    })
    const cancel = () => request.destroy(new Error("managed MCP request cancelled; outcome may be unknown"))
    request.on("timeout", () => request.destroy(new Error("managed MCP request timed out")))
    request.on("error", error => finish(reject, error))
    signal?.addEventListener("abort", cancel, { once: true })
    if (signal?.aborted) { cancel(); return }
    request.end(body)
  })
}

function runCli(port = process.argv[2]) {
  const bridgePort = validateBridgePort(port)
  const decoder = new StringDecoder("utf8")
  const pending = new Set()
  let buffer = ""
  let closing = false

  function write(value) {
    const wire = JSON.stringify(value) + "\n"
    if (Buffer.byteLength(wire, "utf8") > MAX_LINE) return process.exit(1)
    process.stdout.write(wire)
  }
  function maybeClose() { if (closing && pending.size === 0) process.exit(0) }
  async function handle(message) {
    const hasId = message && (typeof message.id === "string" || Number.isSafeInteger(message.id))
    if (!hasId) {
      if (message?.jsonrpc === "2.0" && ["notifications/initialized", "notifications/cancelled"].includes(message.method)) return
      return
    }
    if (pending.has(message.id) || pending.size >= MAX_PENDING) {
      write({ jsonrpc: "2.0", id: message.id, error: { code: -32600, message: "Invalid or busy MCP request" } })
      return
    }
    if (!message || message.jsonrpc !== "2.0" || !METHODS.has(message.method)) {
      write({ jsonrpc: "2.0", id: message.id, error: { code: -32601, message: "Method not found" } })
      return
    }
    pending.add(message.id)
    try { write(await forwardMcpMessage(bridgePort, message)) }
    catch (error) {
      const detail = `${error?.name ?? "Error"}: ${error?.message ?? "unknown error"}`
        .replace(/[\r\n\x00-\x1f\x7f]/g, " ").slice(0, 512)
      process.stderr.write(`Managed MCP request failed: ${detail}\n`)
      write({ jsonrpc: "2.0", id: message.id, error: { code: -32603, message: `Managed MCP request failed: ${detail}` } })
    }
    finally { pending.delete(message.id); maybeClose() }
  }
  function consume(chunk) {
    buffer += decoder.write(chunk)
    if (Buffer.byteLength(buffer, "utf8") > MAX_LINE) return process.exit(1)
    for (;;) {
      const end = buffer.indexOf("\n")
      if (end < 0) break
      const line = buffer.slice(0, end)
      buffer = buffer.slice(end + 1)
      if (!line.trim()) continue
      let message
      try { message = JSON.parse(line) }
      catch { write({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "Parse error" } }); continue }
      if (Array.isArray(message)) {
        write({ jsonrpc: "2.0", id: null, error: { code: -32600, message: "Batch requests are not supported" } })
        continue
      }
      void handle(message)
    }
  }
  process.stdin.on("data", consume)
  process.stdin.on("end", () => { closing = true; maybeClose() })
}

if (require.main === module) runCli()

module.exports = { forwardMcpMessage, runCli, validateBridgePort }
