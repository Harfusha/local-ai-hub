import assert from "node:assert/strict"
import { createRequire } from "node:module"
import { EventEmitter } from "node:events"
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
        host: "127.0.0.1", port: bridge.address().port, method: "POST", path: "/mcp",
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

function syntheticRelay(t, outcomes, timeoutMs = 1000) {
  let accept
  let connections = 0
  let nonceWrites = 0
  let requestWrites = 0
  let acknowledgements = 0
  let stalePipe
  let releaseSlow
  let slowReadyResolve
  const slowReady = new Promise(resolve => { slowReadyResolve = resolve })
  const secret = Buffer.alloc(32, 7)
  const request = Buffer.from("POST /api/chat/completions HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}")
  const response = Buffer.from("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
  const frame = Buffer.alloc(response.length + 4)
  frame.writeUInt32BE(response.length, 0)
  response.copy(frame, 4)
  const wire = Buffer.concat([frame, Buffer.alloc(4)])
  t.mock.method(net, "createServer", (_options, onClient) => {
    accept = onClient
    return {}
  })
  class Client extends EventEmitter {
    destroyed = false
    paused = false
    scheduled = false
    pending = Buffer.from(request)
    response = []
    pause() { this.paused = true }
    resume() {
      this.paused = false
      if (this.scheduled || this.destroyed || !this.pending.length) return
      this.scheduled = true
      queueMicrotask(() => {
        this.scheduled = false
        if (this.paused || this.destroyed || !this.pending.length) return
        const data = this.pending
        this.pending = Buffer.alloc(0)
        this.emit("data", data)
      })
    }
    unshift(data) { this.pending = Buffer.concat([data, this.pending]) }
    write(data) { this.response.push(Buffer.from(data)); return true }
    end() { this.emit("complete", Buffer.concat(this.response)); queueMicrotask(() => this.emit("close")) }
    destroy() {
      if (this.destroyed) return
      this.destroyed = true
      queueMicrotask(() => this.emit("close"))
    }
  }
  class Pipe extends EventEmitter {
    destroyed = false
    nonce = false
    constructor(mode) { super(); this.mode = mode }
    write(data, callback) {
      if (!this.nonce) {
        this.nonce = true
        nonceWrites += 1
        assert.deepEqual(data, secret)
      } else if (data.length === 1 && data[0] === 6) {
        acknowledgements += 1
        queueMicrotask(() => callback?.())
      } else {
        requestWrites += 1
        assert.deepEqual(data, request)
        if (this.mode === "post-send-loss") {
          queueMicrotask(() => this.emit("error", Object.assign(new Error("synthetic transport loss"), { code: "EBUSY" })))
        } else if (this.mode === "slow-ok") {
          releaseSlow = () => this.emit("data", wire)
          slowReadyResolve()
        } else {
          queueMicrotask(() => this.emit("data", wire))
        }
      }
      return true
    }
    pause() {}
    resume() {}
    end() { queueMicrotask(() => this.emit("close")) }
    destroy() {
      if (this.destroyed) return
      this.destroyed = true
      if (this.mode === "busy-stale") stalePipe = this
      else queueMicrotask(() => this.emit("close"))
    }
  }
  createBridge({ secret, timeoutMs, connectPipe: () => {
    const mode = outcomes[connections++] ?? "busy"
    if (mode === "sync-absent") throw Object.assign(new Error("synthetic absent instance"), { code: "ENOENT" })
    const pipe = new Pipe(mode)
    if (["busy", "busy-stale", "unknown"].includes(mode)) {
      queueMicrotask(() => pipe.emit("error", Object.assign(new Error("synthetic connect failure"), {
        code: mode === "unknown" ? "EACCES" : "EBUSY",
      })))
    } else queueMicrotask(() => pipe.emit("connect"))
    return pipe
  } })
  function submit() {
    const client = new Client()
    const result = new Promise(resolve => {
      client.once("complete", data => resolve({ data }))
      client.once("close", () => resolve({ failed: true }))
    })
    accept(client)
    return { client, result }
  }
  return {
    submit, response, slowReady,
    closeStale: () => stalePipe.emit("close"),
    releaseSlow: () => releaseSlow(),
    counts: () => ({ connections, nonceWrites, requestWrites, acknowledgements }),
  }
}

test("relay retries only pre-send pipe instance races and forwards exactly once", async t => {
  const relay = syntheticRelay(t, ["sync-absent", "busy", "ok"])
  const sent = relay.submit()
  assert.deepEqual(await sent.result, { data: relay.response })
  assert.deepEqual(relay.counts(), { connections: 3, nonceWrites: 1, requestWrites: 1, acknowledgements: 1 })
})

test("relay never repeats a connected request and preserves the next client", async t => {
  const relay = syntheticRelay(t, ["post-send-loss", "ok"])
  const first = relay.submit()
  const second = relay.submit()
  assert.deepEqual(await first.result, { failed: true })
  assert.deepEqual(await second.result, { data: relay.response })
  assert.deepEqual(relay.counts(), { connections: 2, nonceWrites: 2, requestWrites: 2, acknowledgements: 1 })
})

test("a stale pre-connect socket cannot release an active successor", async t => {
  const relay = syntheticRelay(t, ["busy-stale", "slow-ok", "ok"])
  const first = relay.submit()
  const second = relay.submit()
  await Promise.race([relay.slowReady, first.result.then(() => { throw new Error("first relay ended before retry") })])
  relay.closeStale()
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(relay.counts(), { connections: 2, nonceWrites: 1, requestWrites: 1, acknowledgements: 0 })
  relay.releaseSlow()
  assert.deepEqual(await first.result, { data: relay.response })
  assert.deepEqual(await second.result, { data: relay.response })
  assert.deepEqual(relay.counts(), { connections: 3, nonceWrites: 2, requestWrites: 2, acknowledgements: 2 })
})

test("relay cancellation stops a pending pre-send retry without releasing a foreign client", async t => {
  const relay = syntheticRelay(t, ["busy", "ok"])
  const first = relay.submit()
  await new Promise(resolve => setImmediate(resolve))
  first.client.destroy()
  const second = relay.submit()
  assert.deepEqual(await first.result, { failed: true })
  assert.deepEqual(await second.result, { data: relay.response })
  await new Promise(resolve => setTimeout(resolve, 50))
  assert.deepEqual(relay.counts(), { connections: 2, nonceWrites: 1, requestWrites: 1, acknowledgements: 1 })
})

test("relay unknown connection error is not retried and busy retry stays bounded", async t => {
  const rejected = syntheticRelay(t, ["unknown"])
  assert.deepEqual(await rejected.submit().result, { failed: true })
  assert.deepEqual(rejected.counts(), { connections: 1, nonceWrites: 0, requestWrites: 0, acknowledgements: 0 })
  const busy = syntheticRelay(t, [], 100)
  assert.deepEqual(await busy.submit().result, { failed: true })
  const count = busy.counts()
  assert.ok(count.connections > 1 && count.connections < 40)
  assert.equal(count.nonceWrites, 0)
  assert.equal(count.requestWrites, 0)
  await new Promise(resolve => setTimeout(resolve, 50))
  assert.deepEqual(busy.counts(), count)
})
