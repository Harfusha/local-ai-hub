import assert from "node:assert/strict"
import { createRequire } from "node:module"
import http from "node:http"
import net from "node:net"
import test from "node:test"

const require = createRequire(import.meta.url)
const { createBridge, validatePipeName } = require("../../tools/opencode_pipe_client.cjs")

test("validates the session pipe path in supported local namespaces", () => {
  const session = "0123456789abcdef0123456789abcdef"

  assert.equal(validatePipeName(`\\\\.\\pipe\\lah-opencode-${session}`), `\\\\.\\pipe\\lah-opencode-${session}`)
  assert.equal(validatePipeName(`\\\\.\\pipe\\LOCAL\\lah-opencode-${session}`), `\\\\.\\pipe\\LOCAL\\lah-opencode-${session}`)
  assert.throws(() => validatePipeName(`\\\\.\\pipe\\OTHER\\lah-opencode-${session}`), /invalid local pipe name/)
  assert.throws(() => validatePipeName(`\\\\.\\pipe\\lah-opencode-${session.toUpperCase()}`), /invalid local pipe name/)
})

test("bridge preserves HTTP responses after a client half-closes its request", async () => {
  const pipe = net.createServer(socket => {
    let buffer = Buffer.alloc(0)
    let replied = false
    socket.on("data", data => {
      buffer = Buffer.concat([buffer, data])
      if (replied || buffer.length < 32) return
      const request = buffer.subarray(32)
      const headerEnd = request.indexOf("\r\n\r\n")
      if (headerEnd < 0) return
      const expected = Number(/\r\ncontent-length:\s*(\d+)/i.exec(request.subarray(0, headerEnd).toString())?.[1] ?? 0)
      if (request.length < headerEnd + 4 + expected) return
      replied = true
      const response = Buffer.from("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
      const frame = Buffer.alloc(4 + response.length)
      frame.writeUInt32BE(response.length, 0)
      response.copy(frame, 4)
      const terminator = Buffer.alloc(4)
      socket.write(Buffer.concat([frame, terminator]))
    })
  })
  await new Promise(resolve => pipe.listen(0, "127.0.0.1", resolve))
  const bridge = createBridge({ secret: Buffer.alloc(32, 1), connectPipe: () => net.connect(pipe.address().port, "127.0.0.1") })
  await new Promise(resolve => bridge.listen(0, "127.0.0.1", resolve))
  try {
    const response = await new Promise((resolve, reject) => {
      const request = http.request({
        host: "127.0.0.1", port: bridge.address().port, method: "POST", path: "/api/opencode/mcp",
        headers: { "Content-Type": "application/json", "Content-Length": 2, Connection: "close" },
      })
      request.on("response", incoming => {
        const chunks = []
        incoming.on("data", chunk => chunks.push(chunk))
        incoming.on("end", () => resolve({ status: incoming.statusCode, body: Buffer.concat(chunks).toString() }))
      })
      request.on("error", reject)
      request.end("{}")
    })
    assert.deepEqual(response, { status: 200, body: "ok" })
  } finally {
    await new Promise(resolve => bridge.close(resolve))
    await new Promise(resolve => pipe.close(resolve))
  }
})
