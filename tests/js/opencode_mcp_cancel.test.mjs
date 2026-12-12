import test from "node:test"
import assert from "node:assert/strict"
import { EventEmitter } from "node:events"
import { PassThrough, Writable } from "node:stream"
import childProcess from "node:child_process"
import { syncBuiltinESMExports } from "node:module"

async function createFakeMcpWorker() {
  const { openMcp } = await import("../../tools/opencode_mcp/index.js")
  const writes = []
  let worker
  const originalSpawn = childProcess.spawn
  childProcess.spawn = () => {
    worker = new EventEmitter()
    worker.kills = 0
    worker.stdin = new Writable({ write(chunk, _encoding, callback) {
      writes.push(...chunk.toString().trim().split("\n").map(line => JSON.parse(line)))
      callback()
    } })
    worker.stdout = new PassThrough()
    worker.stderr = new PassThrough()
    worker.kill = () => { worker.kills++; return true }
    return worker
  }
  syncBuiltinESMExports()
  let mcp
  try {
    mcp = openMcp({ command: [process.execPath, "-m", "local_ai_hub.mcp_server"], cwd: process.cwd(), environment: {} })
  } finally {
    childProcess.spawn = originalSpawn
    syncBuiltinESMExports()
  }
  return { mcp, worker, writes }
}

test("cancelling one MCP call preserves the worker and other pending calls", async () => {
  const { mcp, worker, writes } = await createFakeMcpWorker()
  try {
    const abort = new AbortController()
    const cancelled = mcp.request("tools/call", { name: "first", arguments: {} }, abort.signal)
    const survivor = mcp.request("tools/call", { name: "second", arguments: {} })
    const survivorSettled = survivor.then(value => ({ value }), error => ({ error }))
    const [first, second] = writes
    abort.abort()

    await assert.rejects(cancelled, /cancelled; outcome may be unknown/)
    const cancellation = writes.find(message => message.method === "notifications/cancelled")
    assert.ok(cancellation, "sends the MCP cancellation notification")
    assert.equal(cancellation.params.requestId, first.id)
    assert.equal(worker.kills, 0, "keeps the worker alive while another call is pending")

    worker.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", id: second.id, result: { ok: true } })}\n`)
    assert.deepEqual(await survivorSettled, { value: { ok: true } })
  } finally {
    mcp.stop()
  }
})

test("timing out one MCP call preserves the worker and other pending calls", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] })
  const { mcp, worker, writes } = await createFakeMcpWorker()
  try {
    const firstCall = mcp.request("tools/call", { name: "first", arguments: {} })
    await t.mock.timers.tick(1)
    const secondCall = mcp.request("tools/call", { name: "second", arguments: {} })
    const secondSettled = secondCall.then(value => ({ value }), error => ({ error }))
    const [first, second] = writes

    await t.mock.timers.tick(59999)
    await assert.rejects(firstCall, /timed out; outcome may be unknown/)
    const cancellation = writes.find(message => message.method === "notifications/cancelled")
    assert.ok(cancellation, "sends the MCP cancellation notification")
    assert.equal(cancellation.params.requestId, first.id)
    assert.equal(worker.kills, 0, "keeps the worker alive while another call is pending")

    worker.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", id: second.id, result: { ok: true } })}\n`)
    assert.deepEqual(await secondSettled, { value: { ok: true } })
  } finally {
    mcp.stop()
  }
})
