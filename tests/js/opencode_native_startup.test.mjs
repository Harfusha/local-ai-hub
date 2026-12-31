import assert from "node:assert/strict"
import test from "node:test"
import { setImmediate as nextTurn } from "node:timers/promises"
import { nativeMcpStartup } from "../../plugins/opencode/local-ai-hub/index.js"

function fixture(list) {
  let send
  let reloads = 0
  const ctx = {
    mcp: { list },
    tool: { reload: async () => { reloads++ } },
    event: {
      subscribe({ signal }) {
        const queue = []
        let wake
        send = event => {
          queue.push(event)
          wake?.()
        }
        return {
          [Symbol.asyncIterator]() { return this },
          async next() {
            while (!signal.aborted && !queue.length) {
              await new Promise(resolve => {
                wake = resolve
                signal.addEventListener("abort", resolve, { once: true })
              })
              wake = undefined
            }
            return signal.aborted ? { done: true } : { done: false, value: queue.shift() }
          },
        }
      },
    },
  }
  return { ctx, emit: event => send(event), reloads: () => reloads }
}

function status(value) {
  return { data: [{ name: "local-ai-hub", status: { status: value } }] }
}

test("concurrent prompts share startup; unrelated events do not unblock it", async () => {
  let current = "pending"
  let calls = 0
  const f = fixture(async () => { calls++; return status(current) })
  const startup = nativeMcpStartup(f.ctx, 1000)
  const first = startup.prompt()
  assert.equal(startup.prompt(), first)
  let settled = false
  first.then(() => { settled = true })
  await nextTurn()
  f.emit({ type: "mcp.status.changed", data: { server: "other" } })
  await nextTurn()
  assert.equal(settled, false)
  assert.equal(calls, 1)
  current = "failed"
  f.emit({ type: "mcp.status.changed", data: { server: "local-ai-hub" } })
  await first
  assert.equal(settled, true)
  startup.dispose()
})

test("connected waits for the Hub catalog without reloading MCP", { timeout: 1000 }, async () => {
  const f = fixture(async () => status("connected"))
  const startup = nativeMcpStartup(f.ctx, 5000)
  let settled = false
  const prompt = startup.prompt().then(() => { settled = true })
  startup.catalog({ list: () => [{ id: "other_local_ai_repo" }] })
  await nextTurn()
  assert.equal(settled, false)
  startup.catalog({ list: () => [{ id: "local-ai-hub_local_ai_repo" }] })
  await prompt
  assert.equal(f.reloads(), 0)
})

test("warm catalog skips discovery", async () => {
  let calls = 0
  const f = fixture(async () => { calls++; return status("connected") })
  const startup = nativeMcpStartup(f.ctx)
  startup.catalog({ list: () => [{ id: "local-ai-hub_local_ai_repo" }] })
  await startup.prompt()
  assert.equal(calls, 0)
})

test("hung discovery is bounded by the startup timeout", { timeout: 1000 }, async () => {
  const f = fixture(() => new Promise(() => {}))
  const startup = nativeMcpStartup(f.ctx, 25)
  await startup.prompt()
  startup.dispose()
})

test("dispose cancels a pending startup", { timeout: 1000 }, async () => {
  const f = fixture(() => new Promise(() => {}))
  const startup = nativeMcpStartup(f.ctx, 10000)
  const waiting = startup.prompt()
  startup.dispose()
  await waiting
  assert.equal(f.reloads(), 0)
})

test("discovery rejection does not reject the prompt hook", async () => {
  const f = fixture(async () => { throw new Error("discovery unavailable") })
  const startup = nativeMcpStartup(f.ctx, 1000)
  await assert.doesNotReject(startup.prompt())
  startup.dispose()
})
