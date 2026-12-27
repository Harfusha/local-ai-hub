"use strict"

// Experimental AppContainer-local relay. The host pipe listener and the Hub
// router remain authoritative; this module does not provide isolation alone.
const net = require("node:net")
const fs = require("node:fs")

const MAX_REQUEST = 4 * 1024 * 1024 + 65536
const MAX_RESPONSE = 64 * 1024 * 1024
const MAX_FRAME = 65536
const MAX_PIPE_CONNECT_ATTEMPTS = 40

function validatePipeName(name) {
  if (typeof name !== "string" || !/^\\\\\.\\pipe\\(?:LOCAL\\)?lah-opencode-[a-f0-9]{32}$/.test(name)) throw new Error("invalid local pipe name")
  return name
}

function createBridge({ secret, connectPipe, timeoutMs = 120000 }) {
  if (!Buffer.isBuffer(secret) || secret.length !== 32 || typeof connectPipe !== "function") throw new Error("invalid bridge configuration")
  if (!Number.isInteger(timeoutMs) || timeoutMs < 100 || timeoutMs > 300000) throw new Error("invalid bridge timeout")
  const key = Buffer.from(secret)
  const queue = []
  let active = false
  function next() {
    if (active) return
    while (queue.length) {
      const item = queue.shift()
      clearTimeout(item.timer)
      item.client.removeListener("close", item.closed)
      item.client.pause()
      item.client.removeListener("data", item.data)
      item.client.removeListener("end", item.ended)
      if (item.client.destroyed) continue
      if (item.bytes) item.client.unshift(Buffer.concat(item.chunks, item.bytes))
      active = true
      start(item.client, () => { active = false; next() })
      return
    }
  }
  const server = net.createServer({ allowHalfOpen: true }, (client) => {
    client.pause()
    const item = { client, chunks: [], bytes: 0 }
    item.closed = () => { const i = queue.indexOf(item); if (i !== -1) queue.splice(i, 1); clearTimeout(item.timer) }
    item.data = (data) => {
      item.bytes += data.length
      if (item.bytes > MAX_REQUEST) return client.destroy()
      item.chunks.push(data)
    }
    item.ended = () => client.destroy()
    item.timer = setTimeout(() => client.destroy(), timeoutMs)
    item.timer.unref()
    client.on("error", () => {})
    client.once("close", item.closed)
    client.on("data", item.data)
    client.once("end", item.ended)
    queue.push(item)
    next()
    if (queue.includes(item)) client.resume()
  })
  function start(client, release) {
    let pipe
    let connected = false
    let stopping = false
    let released = false
    let terminal = false
    let acknowledged = false
    let pending = Buffer.alloc(0)
    let requestBytes = 0
    let responseBytes = 0
    let paused = false
    let retryTimer
    let connectAttempts = 0
    const timer = setTimeout(() => fail(), timeoutMs)
    timer.unref()
    function finish() {
      if (released) return
      released = true
      clearTimeout(timer)
      clearTimeout(retryTimer)
      release()
    }
    function fail() {
      if (stopping || released) return
      stopping = true
      clearTimeout(timer)
      clearTimeout(retryTimer)
      client.destroy()
      if (pipe) pipe.destroy()
      else finish()
    }
    function parse() {
      while (!stopping && !terminal && !paused && pending.length >= 4) {
        const length = pending.readUInt32BE(0)
        if (length > MAX_FRAME || responseBytes + length > MAX_RESPONSE) return fail()
        if (pending.length < 4 + length) return
        const data = pending.subarray(4, 4 + length)
        pending = pending.subarray(4 + length)
        if (length === 0) {
          if (pending.length !== 0) return fail()
          terminal = true
          const owner = pipe
          try {
            owner.write(Buffer.from([6]), error => {
              if (stopping || released || pipe !== owner) return
              if (error) return fail()
              acknowledged = true
              owner.end()
            })
          } catch { return fail() }
          client.end()
          return
        }
        responseBytes += length
        if (!client.write(data)) {
          paused = true
          pipe.pause()
        }
      }
    }
    // The host recreates its sole pipe instance after each transaction. An
    // absent/busy instance is retryable only before any nonce or request could
    // have been sent. A connected transaction is never automatically replayed.
    function retryConnect(candidate, error) {
      if (stopping || released) return
      const retryable = ["ENOENT", "EBUSY", "ERR_PIPE_BUSY", "EAGAIN", "ECONNREFUSED", "EINTR"].includes(error?.code)
      if (connected || !retryable || connectAttempts >= MAX_PIPE_CONNECT_ATTEMPTS) return fail()
      if (pipe === candidate) pipe = undefined
      if (candidate && !candidate.destroyed) candidate.destroy()
      retryTimer = setTimeout(openPipe, Math.min(25 * connectAttempts, 250))
    }
    function openPipe() {
      if (stopping || released || client.destroyed) return fail()
      connectAttempts += 1
      let candidate
      try { candidate = connectPipe() } catch (error) { retryConnect(undefined, error); return }
      if (!candidate || typeof candidate.on !== "function" || typeof candidate.write !== "function" || typeof candidate.destroy !== "function") {
        return fail()
      }
      pipe = candidate
      const current = () => pipe === candidate && !stopping && !released
      candidate.on("connect", () => {
        if (!current()) return
        connected = true
        try { if (candidate.write(key)) client.resume() } catch { fail() }
      })
      candidate.on("drain", () => { if (current() && connected) client.resume() })
      candidate.on("data", (data) => {
        if (!current()) return
        if (!connected || terminal || pending.length + data.length > 262144) return fail()
        pending = Buffer.concat([pending, data])
        parse()
      })
      candidate.on("error", error => {
        if (!current()) return
        if (!connected) { retryConnect(candidate, error); return }
        if (!terminal || !acknowledged) fail()
      })
      candidate.on("end", () => { if (current() && (!terminal || !acknowledged)) fail() })
      candidate.on("close", () => {
        if (pipe !== candidate || released) return
        if (!terminal || !acknowledged) fail()
        finish()
      })
    }
    client.on("error", fail)
    client.on("close", () => { if (!terminal) fail() })
    client.on("end", () => { if (!terminal) fail() })
    client.on("drain", () => { paused = false; parse(); if (!stopping && !terminal && !paused) pipe?.resume() })
    client.on("data", (data) => {
      if (!connected || stopping || released) return fail()
      requestBytes += data.length
      if (requestBytes > MAX_REQUEST) return fail()
      try { if (!pipe.write(data)) client.pause() } catch { fail() }
    })
    openPipe()
  }
  server.maxConnections = 16
  return server
}

function runCli() {
  const name = validatePipeName(process.env.LOCAL_AI_PIPE_NAME)
  const encoded = process.env.LOCAL_AI_PIPE_SECRET
  if (typeof encoded !== "string" || !/^[a-f0-9]{64}$/.test(encoded)) throw new Error("invalid bridge secret")
  delete process.env.LOCAL_AI_PIPE_SECRET
  const portFile = process.env.LOCAL_AI_PIPE_PORT_FILE
  delete process.env.LOCAL_AI_PIPE_PORT_FILE
  const server = createBridge({ secret: Buffer.from(encoded, "hex"), connectPipe: () => net.connect(name) })
  server.listen(0, "127.0.0.1", () => {
    const port = server.address().port
    if (portFile) fs.writeFileSync(portFile, String(port), { encoding: "ascii", flag: "wx" })
    process.stdout.write(JSON.stringify({ port }) + "\n")
  })
}

if (require.main === module) runCli()

module.exports = { createBridge, validatePipeName, runCli }
