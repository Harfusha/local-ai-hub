import { spawn } from "node:child_process"
import { StringDecoder } from "node:string_decoder"
import net from "node:net"
import path from "node:path"

const MAX_LINE = 4 * 1024 * 1024
const MAX_PENDING = 16
const MAX_TOOLS = 256
const REQUEST_TIMEOUT_MS = 60000
const HOOK_TIMEOUT_MS = 4000
const MAX_HOOK_OUTPUT = 65536
const MAX_STATIC_HOOKS = 4
<<<<<<< HEAD
<<<<<<< HEAD
const MAX_HUB_ROUTE_BODY = 8 * 1024 * 1024
=======
>>>>>>> origin/feat/git-change-intelligence
=======
const MAX_HUB_ROUTE_BODY = 8 * 1024 * 1024
>>>>>>> codex/pr9-v4-completion
const MAX_PIPE_FRAME = 65536
const MAX_MCP_PIPE_RESPONSE = 65536
const MAX_MCP_PIPE_WIRE = MAX_MCP_PIPE_RESPONSE + 16384
const MAX_PIPE_CONNECT_ATTEMPTS = 40
const MCP_STATUS_TOOL = "local_ai_status"
<<<<<<< HEAD
<<<<<<< HEAD
const MCP_REPO_TOOL = "local_ai_repo"
const MCP_GOAL_TASK_TOOL = "local_ai_goal_task"
=======
>>>>>>> origin/feat/git-change-intelligence
=======
const MCP_REPO_TOOL = "local_ai_repo"
const MCP_GOAL_TASK_TOOL = "local_ai_goal_task"
>>>>>>> codex/pr9-v4-completion
const OPENCODE_EDIT_TOOLS = new Set(["edit", "write", "apply_patch", "edit_file", "write_file", "replace"])
const CORE_HUB_TOOLS = new Set([
  "local_ai_status",
  "local_ai_repo",
  "local_ai_task",
  "local_ai_coord",
  "local_ai_artifact",
  "local_ai_rag",
])
const OPTIONAL_HUB_TOOLS = new Set(["local_ai_work"])

export function selectHubTools(catalogTools) {
  if (!Array.isArray(catalogTools)) throw new Error("invalid Local AI Hub MCP catalog")
  const names = new Set(catalogTools.map(tool => tool?.name))
  if ([...CORE_HUB_TOOLS].some(name => !names.has(name))) {
    throw new Error("Local AI Hub MCP catalog is missing a core tool")
  }
  return catalogTools.filter(tool => CORE_HUB_TOOLS.has(tool?.name) || OPTIONAL_HUB_TOOLS.has(tool?.name))
}

export function usesNativeMcp(server) {
  return server?.nativeMcp === true
}

export function usesManagedMcpPipe(server) {
  return server?.transport === "managed_pipe"
}

<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
export function openCodeSessionMeta(context) {
  const sessionID = context?.sessionID
  if (sessionID === undefined) return {}
  if (typeof sessionID !== "string" || !sessionID || sessionID !== sessionID.trim() || sessionID.includes("\0") || sessionID.length > 128) {
    throw new Error("invalid OpenCode session ID")
  }
  return { _meta: { "ai.opencode/sessionID": sessionID } }
}

<<<<<<< HEAD
<<<<<<< HEAD
export async function routeHubModelRequest(event, root, configuredHubURL) {
  if (event?.model?.providerID !== "local-ai-hub") return false
  const modelID = event.model.id
  if (typeof modelID !== "string" || !modelID || modelID.length > 256) {
    throw new Error("Local AI Hub request model is invalid")
  }
=======
export async function routeHubAutoModelRequest(event, root, configuredHubURL) {
  if (event?.model?.providerID !== "local-ai-hub" || event.model.id !== "auto") return false
>>>>>>> origin/feat/native-desktop-hub
=======
export async function routeHubAutoModelRequest(event, root, configuredHubURL) {
  if (event?.model?.providerID !== "local-ai-hub" || event.model.id !== "auto") return false
>>>>>>> codex/pr9-v4-completion
  let hub
  try { hub = new URL(configuredHubURL) } catch { throw new Error("invalid Local AI Hub route URL") }
  if (hub.protocol !== "http:" || hub.hostname !== "127.0.0.1" || !hub.port ||
      hub.username || hub.password || hub.pathname !== "/" || hub.search || hub.hash) {
    throw new Error("Local AI Hub route URL must be an IPv4 loopback origin with an explicit port")
  }
  if (typeof root !== "string" || !path.isAbsolute(root) || root.includes("\0") || Buffer.byteLength(root, "utf8") > 4096) {
<<<<<<< HEAD
<<<<<<< HEAD
    throw new Error("OpenCode project root is unavailable for Hub routing")
=======
    throw new Error("OpenCode project root is unavailable for Hub auto routing")
>>>>>>> origin/feat/native-desktop-hub
=======
    throw new Error("OpenCode project root is unavailable for Hub auto routing")
>>>>>>> codex/pr9-v4-completion
  }
  const request = event.request
  const url = new URL(request?.url ?? "")
  const expectedURL = new URL("/api/chat/completions", hub.origin)
  if (request?.method !== "POST" || url.href !== expectedURL.href) {
<<<<<<< HEAD
<<<<<<< HEAD
    throw new Error("Local AI Hub route endpoint did not match the configured provider")
  }
  const contentType = request.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase()
  if (contentType !== "application/json") throw new Error("Local AI Hub route requires a JSON request")
  const reader = request.clone().body?.getReader()
  if (!reader) throw new Error("Local AI Hub route request body is unavailable")
=======
=======
>>>>>>> codex/pr9-v4-completion
    throw new Error("Local AI Hub auto route endpoint did not match the configured provider")
  }
  const contentType = request.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase()
  if (contentType !== "application/json") throw new Error("Local AI Hub auto route requires a JSON request")
  const reader = request.clone().body?.getReader()
  if (!reader) throw new Error("Local AI Hub auto route request body is unavailable")
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
  const chunks = []
  let size = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > MAX_HUB_ROUTE_BODY) {
        await reader.cancel()
<<<<<<< HEAD
<<<<<<< HEAD
        throw new Error("Local AI Hub route request exceeds the size limit")
=======
        throw new Error("Local AI Hub auto route request exceeds the size limit")
>>>>>>> origin/feat/native-desktop-hub
=======
        throw new Error("Local AI Hub auto route request exceeds the size limit")
>>>>>>> codex/pr9-v4-completion
      }
      chunks.push(value)
    }
  } finally {
    reader.releaseLock()
  }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
  let payload
  try { payload = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)) }
<<<<<<< HEAD
<<<<<<< HEAD
  catch { throw new Error("Local AI Hub route request is not valid JSON") }
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || payload.model !== modelID) {
    throw new Error("Local AI Hub route model did not match the selected OpenCode model")
  }
  if (payload.root !== undefined && payload.root !== root) {
    throw new Error("Local AI Hub route request contains a different repository root")
=======
=======
>>>>>>> codex/pr9-v4-completion
  catch { throw new Error("Local AI Hub auto route request is not valid JSON") }
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || payload.model !== "auto") {
    throw new Error("Local AI Hub auto route model did not match the selected OpenCode model")
  }
  if (payload.root !== undefined && payload.root !== root) {
    throw new Error("Local AI Hub auto route request contains a different repository root")
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
  }
  if (payload.root === root) return false
  payload.root = root
  const headers = new Headers(request.headers)
  headers.delete("content-length")
  event.request = new Request(request, { headers, body: JSON.stringify(payload) })
  return true
}

<<<<<<< HEAD
export function selectManagedHubTools(catalogTools) {
  if (!Array.isArray(catalogTools) || catalogTools.length !== 3 ||
      catalogTools[0]?.name !== MCP_STATUS_TOOL || catalogTools[1]?.name !== MCP_REPO_TOOL ||
      catalogTools[2]?.name !== MCP_GOAL_TASK_TOOL) {
=======
export function selectManagedHubTools(catalogTools) {
  if (!Array.isArray(catalogTools) || catalogTools.length !== 1 || catalogTools[0]?.name !== MCP_STATUS_TOOL) {
>>>>>>> origin/feat/git-change-intelligence
=======
export function selectManagedHubTools(catalogTools) {
  if (!Array.isArray(catalogTools) || catalogTools.length !== 3 ||
      catalogTools[0]?.name !== MCP_STATUS_TOOL || catalogTools[1]?.name !== MCP_REPO_TOOL ||
      catalogTools[2]?.name !== MCP_GOAL_TASK_TOOL) {
>>>>>>> codex/pr9-v4-completion
    throw new Error("managed MCP pipe exposed an unexpected tool catalog")
  }
  return catalogTools
}

function parseMcpHttpResponse(raw, expectedId) {
  const separator = raw.indexOf(Buffer.from("\r\n\r\n"))
  if (separator < 0 || separator > 16384) throw new Error("invalid managed MCP response headers")
  const lines = raw.subarray(0, separator).toString("ascii").split("\r\n")
  const match = /^HTTP\/1\.1 (200|204) [^\r\n]+$/.exec(lines[0] ?? "")
  if (!match) throw new Error("managed MCP bridge returned an unexpected HTTP status")
  const headers = new Map()
  for (const line of lines.slice(1)) {
    const colon = line.indexOf(":")
    if (colon <= 0) throw new Error("invalid managed MCP response header")
    const name = line.slice(0, colon).trim().toLowerCase()
    const value = line.slice(colon + 1).trim()
    if (headers.has(name) || /[\r\n\0]/.test(value)) throw new Error("ambiguous managed MCP response header")
    headers.set(name, value)
  }
  if (headers.has("transfer-encoding")) throw new Error("chunked managed MCP response is not supported")
  const lengthText = headers.get("content-length")
  if (!lengthText || !/^\d{1,8}$/.test(lengthText)) throw new Error("invalid managed MCP response length")
  const length = Number(lengthText)
  const body = raw.subarray(separator + 4)
  if (length !== body.length || length > MAX_MCP_PIPE_RESPONSE) throw new Error("managed MCP response length mismatch")
  if (match[1] === "204") {
    if (length !== 0 || expectedId !== undefined) throw new Error("invalid managed MCP notification response")
    return undefined
  }
  if (headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase() !== "application/json") {
    throw new Error("managed MCP response content type is not allowed")
  }
  let message
  try { message = JSON.parse(body.toString("utf8")) } catch { throw new Error("invalid managed MCP JSON-RPC response") }
  if (!message || message.jsonrpc !== "2.0" || message.id !== expectedId || (!("result" in message) && !message.error)) {
    throw new Error("managed MCP response did not match its request")
  }
  if (message.error) throw new Error(typeof message.error.message === "string" ? message.error.message : "managed MCP request failed")
  return message.result
}

export function openManagedMcpPipe(server, { connectPipe = name => net.connect(name) } = {}) {
  const environment = server?.environment
  const pipeName = environment?.LOCAL_AI_PIPE_NAME
  const secret = environment?.LOCAL_AI_PIPE_SECRET
  if (!usesManagedMcpPipe(server) || !environment || Array.isArray(environment) ||
      typeof pipeName !== "string" || !/^\\\\\.\\pipe\\lah-opencode-[a-f0-9]{32}$/.test(pipeName) ||
      typeof secret !== "string" || !/^[a-f0-9]{64}$/.test(secret) || typeof connectPipe !== "function") {
    throw new Error("invalid managed MCP pipe configuration")
  }
  let closed = false
  let nextId = 0
  const sockets = new Set()
  const activeTransactions = new Set()

  function transact(method, params, signal, notification = false) {
    if (closed) return Promise.reject(new Error("managed MCP pipe is unavailable"))
    if (signal?.aborted) return Promise.reject(new Error("MCP request cancelled"))
    const id = notification ? undefined : ++nextId
    const message = { jsonrpc: "2.0", method }
    if (id !== undefined) message.id = id
    if (params !== undefined) message.params = params
    const body = Buffer.from(JSON.stringify(message), "utf8")
    if (!body.length || body.length > 65536) return Promise.reject(new Error("managed MCP request exceeds limit"))
    const request = Buffer.from(
      `POST /mcp HTTP/1.1\r\nHost: local-ai-hub\r\nContent-Type: application/json\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n`,
      "ascii",
    )
    return new Promise((resolve, reject) => {
      let settled = false
      let timer
      let retryTimer
      let frameBuffer = Buffer.alloc(0)
      let responseChunks = []
      let responseBytes = 0
      let terminal = false
      let ackPending = false
      let acknowledged = false
      let requestSent = false
      let connectAttempts = 0
      let socket
      let stopTransaction
      const finish = (error, value) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        clearTimeout(retryTimer)
        signal?.removeEventListener("abort", abort)
        activeTransactions.delete(stopTransaction)
        if (socket) sockets.delete(socket)
        if (error) reject(error)
        else resolve(value)
      }
      const fail = error => {
        if (socket && !socket.destroyed) socket.destroy()
        finish(error instanceof Error ? error : new Error("managed MCP pipe failed"))
      }
      stopTransaction = () => fail(new Error("managed MCP pipe stopped"))
      activeTransactions.add(stopTransaction)
      const retryableConnectError = error => ["ENOENT", "EBUSY", "ERR_PIPE_BUSY", "EAGAIN", "ECONNREFUSED", "EINTR"].includes(error?.code)
      const retryConnect = (candidate, error) => {
        if (candidate) sockets.delete(candidate)
        if (socket === candidate) socket = undefined
        if (candidate && !candidate.destroyed) candidate.destroy()
        if (settled) return
        if (requestSent || closed || signal?.aborted || !retryableConnectError(error) || connectAttempts >= MAX_PIPE_CONNECT_ATTEMPTS) {
          finish(new Error(`managed MCP pipe connection failed before request send: ${error?.code || "unknown"}`))
          return
        }
        retryTimer = setTimeout(openSocket, Math.min(25 * connectAttempts, 250))
      }
      const abort = () => fail(new Error("MCP request cancelled; outcome may be unknown"))
      timer = setTimeout(() => fail(new Error("managed MCP request timed out; outcome may be unknown")), REQUEST_TIMEOUT_MS)
      signal?.addEventListener("abort", abort, { once: true })
      const openSocket = () => {
        if (settled || closed || signal?.aborted) return
        connectAttempts += 1
        let candidate
        try { candidate = connectPipe(pipeName) } catch (error) { retryConnect(undefined, error); return }
        if (!candidate || typeof candidate.on !== "function" || typeof candidate.write !== "function") {
          finish(new Error("managed MCP pipe connection is invalid"))
          return
        }
        socket = candidate
        sockets.add(candidate)
        candidate.on("connect", () => {
          if (settled || socket !== candidate) return
          requestSent = true
          try {
            candidate.write(Buffer.concat([Buffer.from(secret, "hex"), request, body]))
          } catch { fail(new Error("managed MCP request could not be sent")) }
        })
        candidate.on("data", chunk => {
          if (settled || socket !== candidate) return
          if (terminal || frameBuffer.length + chunk.length > MAX_MCP_PIPE_WIRE + 8) {
            return fail(new Error("managed MCP frame buffer exceeds limit"))
          }
          frameBuffer = Buffer.concat([frameBuffer, chunk])
          while (!terminal && frameBuffer.length >= 4) {
            const frameLength = frameBuffer.readUInt32BE(0)
            if (frameLength > MAX_PIPE_FRAME || responseBytes + frameLength > MAX_MCP_PIPE_WIRE) {
              return fail(new Error("managed MCP response exceeds limit"))
            }
            if (frameBuffer.length < frameLength + 4) return
            const frame = frameBuffer.subarray(4, frameLength + 4)
            frameBuffer = frameBuffer.subarray(frameLength + 4)
            if (frameLength === 0) {
              if (frameBuffer.length) return fail(new Error("unexpected data after managed MCP terminal frame"))
              terminal = true
              ackPending = true
              candidate.write(Buffer.from([6]), error => {
                if (error) return fail(new Error("managed MCP response acknowledgement failed"))
                ackPending = false
                acknowledged = true
                try { finish(null, parseMcpHttpResponse(Buffer.concat(responseChunks, responseBytes), id)) }
                catch (parseError) { fail(parseError) }
                candidate.end()
              })
              return
            }
            responseBytes += frameLength
            responseChunks.push(frame)
          }
        })
        candidate.on("error", error => {
          if (settled || socket !== candidate) return
          if (ackPending && !closed && !signal?.aborted) return
          if (!requestSent) retryConnect(candidate, error)
          else fail(new Error("managed MCP pipe transport failed after request send; outcome may be unknown"))
        })
        candidate.on("end", () => {
          if (settled || socket !== candidate) return
          if (!terminal || !acknowledged) fail(new Error("managed MCP pipe ended before acknowledgement"))
        })
        candidate.on("close", () => {
          if (settled || socket !== candidate) return
          if (ackPending && !closed && !signal?.aborted) return
          if (!terminal || !acknowledged) fail(new Error("managed MCP pipe closed before completion"))
          else finish(null)
        })
      }
      openSocket()
    })
  }
  return {
    request: (method, params, signal) => transact(method, params, signal),
    notify: (method, params) => { void transact(method, params, undefined, true).catch(() => {}) },
    stop: () => {
      if (closed) return
      closed = true
      for (const cancel of activeTransactions) cancel()
      activeTransactions.clear()
      for (const socket of sockets) socket.destroy()
      sockets.clear()
    },
  }
}

export function opencodeEditedPath(tool, input) {
  if (typeof tool !== "string" || !OPENCODE_EDIT_TOOLS.has(tool.toLowerCase()) || !input || typeof input !== "object") return null
  const file = input.file_path ?? input.filePath ?? input.path ?? input.target
  return typeof file === "string" && path.isAbsolute(file) && Buffer.byteLength(file, "utf8") <= 4096 ? file : null
}

export function opencodePermissionCommand(event) {
  if (event?.action !== "shell" || !Array.isArray(event.resources) || event.resources.length < 1 || event.resources.length > 16) return null
  if (event.resources.some(value => typeof value !== "string" || !value.trim() || Buffer.byteLength(value, "utf8") > 4096)) return null
  const command = event.resources.join("\n")
  return Buffer.byteLength(command, "utf8") <= 4096 ? command : null
}

export function opencodePreToolTarget(tool, input) {
  if (typeof tool !== "string" || !input || typeof input !== "object") return null
  const toolLower = tool.toLowerCase()
  if (toolLower === "bash" || toolLower === "shell") {
    const cmd = input.command ?? input.cmd ?? input.CommandLine
    return typeof cmd === "string" && cmd.trim() && Buffer.byteLength(cmd, "utf8") <= 4096 ? { type: "command", target: cmd } : null
  }
  if (OPENCODE_EDIT_TOOLS.has(toolLower)) {
    const file = input.file_path ?? input.filePath ?? input.path ?? input.target
    return typeof file === "string" && path.isAbsolute(file) && Buffer.byteLength(file, "utf8") <= 4096 ? { type: "file", target: file } : null
  }
  return null
}

function runOpenCodePostEditCheck(server, root, event, active) {
  const file = opencodeEditedPath(event?.tool, event?.input)
  if (!file || typeof root !== "string" || !path.isAbsolute(root) || active.count >= MAX_STATIC_HOOKS) return Promise.resolve(null)
  active.count += 1
  return new Promise(resolve => {
    let settled = false
    let output = ""
    let timer = null
    const finish = value => {
      if (settled) return
      settled = true
      if (timer !== null) clearTimeout(timer)
      active.count = Math.max(0, active.count - 1)
      resolve(value)
    }
    let child
    try {
      child = spawn(server.command[0], ["-m", "local_ai_hub.repo_plan.host_hooks", "--root", root,
        "--host", "opencode", "--event", "PostToolUse"], {
        cwd: server.cwd,
        env: { ...process.env, ...server.environment, LOCAL_AI_AGENT: "opencode", LOCAL_AI_AGENT_PROFILE: "opencode" },
        stdio: ["pipe", "pipe", "ignore"],
        windowsHide: true,
      })
    } catch { finish(null); return }
    timer = setTimeout(() => {
      child.kill()
      finish(null)
    }, HOOK_TIMEOUT_MS)
    child.stdout.on("data", chunk => {
      output += chunk.toString("utf8")
      if (Buffer.byteLength(output, "utf8") > MAX_HOOK_OUTPUT) {
        child.kill()
        finish(null)
      }
    })
    child.stdout.on("error", () => finish(null))
    child.on("error", () => finish(null))
    child.on("close", code => {
      if (code !== 0) return finish(null)
      try {
        const result = JSON.parse(output)
        finish(typeof result?.additionalContext === "string" ? result.additionalContext.slice(0, 1600) : null)
      } catch { finish(null) }
    })
    child.stdin.on("error", () => finish(null))
    try {
      child.stdin.end(JSON.stringify({
        hook_event_name: "PostToolUse",
        session_id: typeof event.sessionID === "string" ? event.sessionID.slice(0, 200) : "",
        cwd: root,
        tool_name: event.tool,
        tool_input: { file_path: file },
      }))
    } catch {
      child.kill()
      finish(null)
    }
  })
}

function runOpenCodePermissionCheck(server, root, event, active) {
  if (typeof root !== "string" || !path.isAbsolute(root) || active.count >= MAX_STATIC_HOOKS) return Promise.resolve(null)
  const command = opencodePermissionCommand(event)
  if (!command) return Promise.resolve(null)
  active.count += 1
  return new Promise(resolve => {
    let settled = false
    let output = ""
    let timer = null
    const finish = value => {
      if (settled) return
      settled = true
      if (timer !== null) clearTimeout(timer)
      active.count = Math.max(0, active.count - 1)
      resolve(value)
    }
    let child
    try {
      child = spawn(server.command[0], ["-m", "local_ai_hub.repo_plan.host_hooks", "--root", root,
        "--host", "opencode", "--event", "PermissionRequest"], {
        cwd: server.cwd,
        env: { ...process.env, ...server.environment, LOCAL_AI_AGENT: "opencode", LOCAL_AI_AGENT_PROFILE: "opencode" },
        stdio: ["pipe", "pipe", "ignore"],
        windowsHide: true,
      })
    } catch { finish(null); return }
    timer = setTimeout(() => { child.kill(); finish(null) }, HOOK_TIMEOUT_MS)
    child.stdout.on("data", chunk => {
      output += chunk.toString("utf8")
      if (Buffer.byteLength(output, "utf8") > MAX_HOOK_OUTPUT) { child.kill(); finish(null) }
    })
    child.stdout.on("error", () => finish(null))
    child.on("error", () => finish(null))
    child.on("close", code => {
      if (code !== 0) return finish(null)
      try {
        const result = JSON.parse(output)
        finish(result?.decision === "deny" && typeof result.reason === "string" ? result.reason.slice(0, 1600) : null)
      } catch { finish(null) }
    })
    child.stdin.on("error", () => finish(null))
    try {
      child.stdin.end(JSON.stringify({
        hook_event_name: "PermissionRequest",
        session_id: typeof event.sessionID === "string" ? event.sessionID.slice(0, 200) : "",
        cwd: root,
        tool_name: "Bash",
        tool_input: { command },
      }))
    } catch { child.kill(); finish(null) }
  })
}

function runOpenCodeProactiveContext(server, root, sessionID, active) {
  if (typeof root !== "string" || !path.isAbsolute(root) || active.count >= MAX_STATIC_HOOKS) return Promise.resolve(null)
  active.count += 1
  return new Promise(resolve => {
    let settled = false
    let output = ""
    let timer = null
    const finish = value => {
      if (settled) return
      settled = true
      if (timer !== null) clearTimeout(timer)
      active.count = Math.max(0, active.count - 1)
      resolve(value)
    }
    let child
    try {
      child = spawn(server.command[0], ["-m", "local_ai_hub.repo_plan.host_hooks", "--root", root,
        "--host", "opencode", "--event", "UserPromptSubmit"], {
        cwd: server.cwd,
        env: { ...process.env, ...server.environment, LOCAL_AI_AGENT: "opencode", LOCAL_AI_AGENT_PROFILE: "opencode" },
        stdio: ["pipe", "pipe", "ignore"],
        windowsHide: true,
      })
    } catch { finish(null); return }
    timer = setTimeout(() => { child.kill(); finish(null) }, HOOK_TIMEOUT_MS)
    child.stdout.on("data", chunk => {
      output += chunk.toString("utf8")
      if (Buffer.byteLength(output, "utf8") > MAX_HOOK_OUTPUT) { child.kill(); finish(null) }
    })
    child.stdout.on("error", () => finish(null))
    child.on("error", () => finish(null))
    child.on("close", code => {
      if (code !== 0) return finish(null)
      try {
        const result = JSON.parse(output)
        finish(typeof result?.additionalContext === "string" ? result.additionalContext.slice(0, 3200) : null)
      } catch { finish(null) }
    })
    child.stdin.on("error", () => finish(null))
    try {
      child.stdin.end(JSON.stringify({
        hook_event_name: "UserPromptSubmit",
        session_id: typeof sessionID === "string" ? sessionID.slice(0, 200) : "",
        cwd: root,
      }))
    } catch { child.kill(); finish(null) }
  })
}

function runOpenCodePreToolCheck(server, root, event, active) {
  if (typeof root !== "string" || !path.isAbsolute(root) || active.count >= MAX_STATIC_HOOKS) return Promise.resolve(null)
  const target = opencodePreToolTarget(event?.tool, event?.input)
  if (!target) return Promise.resolve(null)
  active.count += 1
  return new Promise(resolve => {
    let settled = false
    let output = ""
    let timer = null
    const finish = value => {
      if (settled) return
      settled = true
      if (timer !== null) clearTimeout(timer)
      active.count = Math.max(0, active.count - 1)
      resolve(value)
    }
    let child
    try {
      child = spawn(server.command[0], ["-m", "local_ai_hub.repo_plan.host_hooks", "--root", root,
        "--host", "opencode", "--event", "PreToolUse"], {
        cwd: server.cwd,
        env: { ...process.env, ...server.environment, LOCAL_AI_AGENT: "opencode", LOCAL_AI_AGENT_PROFILE: "opencode" },
        stdio: ["pipe", "pipe", "ignore"],
        windowsHide: true,
      })
    } catch { finish(null); return }
    timer = setTimeout(() => { child.kill(); finish(null) }, HOOK_TIMEOUT_MS)
    child.stdout.on("data", chunk => {
      output += chunk.toString("utf8")
      if (Buffer.byteLength(output, "utf8") > MAX_HOOK_OUTPUT) { child.kill(); finish(null) }
    })
    child.stdout.on("error", () => finish(null))
    child.on("error", () => finish(null))
    child.on("close", code => {
      if (code !== 0) return finish(null)
      try {
        const result = JSON.parse(output)
        finish(result?.decision === "deny" && typeof result.reason === "string" ? result.reason.slice(0, 1600) : null)
      } catch { finish(null) }
    })
    child.stdin.on("error", () => finish(null))
    try {
      child.stdin.end(JSON.stringify({
        hook_event_name: "PreToolUse",
        session_id: typeof event.sessionID === "string" ? event.sessionID.slice(0, 200) : "",
        cwd: root,
        tool_name: event.tool,
        tool_input: event.input,
      }))
    } catch { child.kill(); finish(null) }
  })
}

export function appendPostEditContext(event, context) {
  if (!context || !event?.result || !Array.isArray(event.result.content)) return false
  event.result = {
    ...event.result,
    content: [...event.result.content, { type: "text", text: `Local AI Hub static check: ${context}` }],
  }
  return true
}

export function appendProactivePlanContext(event, planContext) {
  if (!planContext || !Array.isArray(event?.system)) return false
  if (event.system.some(part => typeof part?.text === "string" && part.text.includes("Local AI Hub Proactive Context:"))) return false
  event.system.push({
    type: "text",
    text: planContext,
  })
  return true
}

export function appendHubContextGuidance(event) {
  if (!Array.isArray(event?.system) || !event.tools || typeof event.tools !== "object") return false
  const names = Object.keys(event.tools)
  const hasHubTool = names.some(name => name.toLowerCase().includes("local_ai_"))
  const hasCodeMode = names.some(name => name.toLowerCase() === "execute")
  if (!hasHubTool && !hasCodeMode) return false
  if (event.system.some(part => typeof part?.text === "string" && part.text.includes("Local AI Hub guidance:"))) return false
  const guidance = hasCodeMode
    ? "Local AI Hub guidance: use Code Mode for Hub actions. Discover the tool catalog with top-level `await search({query: \"local_ai_repo\"})`; this helper is not under `tools`, so never call `tools.search`. Then call the Hub tool directly, for example `const result = await tools[\"local-ai-hub\"].local_ai_repo({action: \"search\", root: \"<absolute repository root>\", query: \"<specific question>\"}); const payload = result.structuredContent ?? result; return {request_id: payload.request_id, first_result_path: payload.results?.[0]?.path}`. Do not treat catalog discovery as repository search or depend on a guessed discovery-result shape. Do not stringify full Hub tool results. Use the exact `tools[\"local-ai-hub\"]` namespace; do not guess underscore namespaces or use `list_mcp_resources` to find tools. Use eligible Hub tools for typed Laya advice on bounded routing, context, or retrieval. Treat Laya output as advisory; it never grants access or overrides host permissions and deterministic validation."
    : "Local AI Hub guidance: use available Hub tools for indexed repository evidence and eligible typed Laya advice on bounded routing, context, or retrieval. Prioritize local-ai MCP tools (local_ai_repo) over broad shell execution for repository discovery. For code inspection, use local_ai_artifact bounded slices. Mint authentic receipts with local_ai_coord before claiming completion. Treat Laya output as advisory; it never grants access or overrides host permissions and deterministic validation."
  event.system.push({
    type: "text",
    text: `${guidance} Git Change Intelligence: for review and commit preparation, use advertised GCI actions such as git_status, git_diff and split_changes against the exact repository root. Reuse compact summary or delta context before reopening a full diff. For uninstrumented changes, keep authorship unknown. Mutations require exact scope, preview, explicit approval and current exact-tree verification; never stage or publish implicitly, and publication never pushes.`,
  })
  return true
}

function appendManagedHubContextGuidance(event) {
  if (!Array.isArray(event?.system) || !event.tools || typeof event.tools !== "object" ||
      !Object.hasOwn(event.tools, MCP_STATUS_TOOL) || !Object.hasOwn(event.tools, MCP_REPO_TOOL) ||
      event.system.some(part => typeof part?.text === "string" && part.text.includes("Managed Local AI Hub guidance:"))) return false
  const lifecycleAvailable = Object.hasOwn(event.tools, MCP_GOAL_TASK_TOOL)
  event.system.push({
    type: "text",
    text: lifecycleAvailable
      ? "Managed Local AI Hub guidance: `local_ai_status` reads brief readiness; `local_ai_repo` supports only read-only `git_status`; `local_ai_goal_task` manages tasks bound to this OpenCode session and fixed project. Its `verify` action runs only a Hub-configured command alias and records authentic receipts. Completion remains receipt-gated by Hub; do not claim success until Hub confirms it."
      : "Managed Local AI Hub guidance: available tools are `local_ai_status` for brief readiness and `local_ai_repo` with only read-only `git_status`. Task lifecycle and receipts are unavailable in this managed MCP transport; do not claim those actions.",
  })
  return true
}

export function makeOpenCodeContextHook(ctx, serverConfig) {
  const managedMcpPipe = usesManagedMcpPipe(serverConfig)
  const activeContextHooks = { count: 0 }
  return async event => {
    if (managedMcpPipe) {
      appendManagedHubContextGuidance(event)
      return
    }
    appendHubContextGuidance(event)
    const root = ctx.location?.project?.canonical
    if (typeof root !== "string") return
    const proactive = await runOpenCodeProactiveContext(serverConfig, root, event?.sessionID, activeContextHooks)
    if (proactive) appendProactivePlanContext(event, proactive)
  }
}

export function openMcp(server) {
  if (!server || !Array.isArray(server.command) || server.command.length !== 3 ||
      typeof server.command[0] !== "string" || !path.isAbsolute(server.command[0]) ||
      server.command[1] !== "-m" || server.command[2] !== "local_ai_hub.mcp_server" ||
      typeof server.cwd !== "string" || !path.isAbsolute(server.cwd) ||
      !server.environment || typeof server.environment !== "object" || Array.isArray(server.environment) ||
      Object.entries(server.environment).some(([k, v]) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(k) || typeof v !== "string" || v.includes("\0"))) {
    throw new Error("invalid local MCP adapter configuration")
  }
  const child = spawn(server.command[0], server.command.slice(1), {
    cwd: server.cwd, env: { ...process.env, ...server.environment }, stdio: ["pipe", "pipe", "pipe"], windowsHide: true,
  })
  child.stderr.resume()
  const decoder = new StringDecoder("utf8")
  const pending = new Map()
  let buffer = ""
  let nextId = 0
  let closed = false
  function stop(reason = "MCP adapter stopped") {
    if (closed) return
    closed = true
    for (const item of pending.values()) item.reject(new Error(reason))
    pending.clear()
    child.stdin.destroy()
    child.stdout.destroy()
    child.stderr.destroy()
    child.kill()
  }
  function consume(chunk) {
    buffer += decoder.write(chunk)
    if (Buffer.byteLength(buffer, "utf8") > MAX_LINE) return stop("MCP response exceeds limit")
    for (;;) {
      const end = buffer.indexOf("\n")
      if (end < 0) break
      const line = buffer.slice(0, end)
      buffer = buffer.slice(end + 1)
      if (!line.trim()) continue
      let message
      try { message = JSON.parse(line) } catch { return stop("invalid MCP response") }
      if (!message || typeof message !== "object" || Array.isArray(message) || message.jsonrpc !== "2.0") return stop("invalid MCP response")
      const item = pending.get(message.id)
      if (!item) continue
      pending.delete(message.id)
      if (message.error !== undefined) item.reject(new Error("MCP request failed"))
      else if (!("result" in message)) item.reject(new Error("invalid MCP response"))
      else item.resolve(message.result)
    }
  }
  child.stdout.on("data", consume)
  child.stdout.on("error", () => stop("MCP output failed"))
  child.stdin.on("error", () => stop("MCP input failed"))
  child.on("error", () => stop("MCP process failed"))
  child.on("exit", () => stop("MCP process exited"))
  function notify(method, params) {
    if (closed) throw new Error("MCP adapter is unavailable")
    child.stdin.write(JSON.stringify({ jsonrpc: "2.0", method, ...(params === undefined ? {} : { params }) }) + "\n")
  }
  function request(method, params, signal) {
    if (closed || pending.size >= MAX_PENDING) return Promise.reject(new Error("MCP adapter is unavailable or busy"))
    if (signal?.aborted) return Promise.reject(new Error("MCP request cancelled"))
    return new Promise((resolve, reject) => {
      const id = ++nextId
      const finish = callback => value => {
        clearTimeout(timer)
        signal?.removeEventListener("abort", cancel)
        callback(value)
      }
      const cancel = () => { pending.delete(id); finish(reject)(new Error("MCP request cancelled; outcome may be unknown")); stop("MCP request outcome unknown") }
      const timer = setTimeout(() => { pending.delete(id); finish(reject)(new Error("MCP request timed out; outcome may be unknown")); stop("MCP request outcome unknown") }, REQUEST_TIMEOUT_MS)
      pending.set(id, { resolve: finish(resolve), reject: finish(reject) })
      signal?.addEventListener("abort", cancel, { once: true })
      try {
        const wire = JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n"
        if (Buffer.byteLength(wire, "utf8") > MAX_LINE) throw new Error("request too large")
        child.stdin.write(wire)
      }
      catch { pending.delete(id); finish(reject)(new Error("MCP request could not be sent")) }
    })
  }
  return { request, notify, stop }
}

export default {
  id: "local-ai-hub.mcp",
  async setup(ctx) {
    const storedConfig = await ctx.storage?.get?.("local-ai-hub:server-config")
    const serverConfig = storedConfig ?? ctx.options?.server
    if (!serverConfig) {
      throw new Error("local-ai-hub: server config missing; please configure the local-ai-hub server in OpenCode")
    }

    let mcp = null
    let tools = []
    try {
      if (!usesNativeMcp(serverConfig)) {
        const managedMcpPipe = usesManagedMcpPipe(serverConfig)
        mcp = managedMcpPipe ? openManagedMcpPipe(serverConfig) : openMcp(serverConfig)
        let initialized = false
        let lastErr = null
        for (let attempt = 0; attempt < 3; attempt++) {
          try {
            await mcp.request("initialize", {
              protocolVersion: "2025-03-26",
              capabilities: {},
              clientInfo: { name: "local-ai-hub-opencode", version: "5.0" },
            })
            mcp.notify("notifications/initialized")
            initialized = true
            break
          } catch (err) {
            lastErr = err
            if (attempt < 2) await new Promise(r => setTimeout(r, 1000 * (attempt + 1)))
          }
        }
        if (!initialized) throw lastErr ?? new Error("MCP initialization timed out")

        const catalog = await mcp.request("tools/list", {})
        if (!catalog || !Array.isArray(catalog.tools) || catalog.tools.length > MAX_TOOLS) throw new Error("invalid MCP tool catalog")
        const names = new Set()
        for (const tool of catalog.tools) {
          if (!tool || typeof tool.name !== "string" || !/^[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(tool.name) || names.has(tool.name) ||
              typeof tool.description !== "string" || !tool.inputSchema || typeof tool.inputSchema !== "object" || Array.isArray(tool.inputSchema)) {
            throw new Error("invalid MCP tool definition")
          }
          names.add(tool.name)
        }
        tools = managedMcpPipe ? selectManagedHubTools(catalog.tools) : selectHubTools(catalog.tools)
      }

      let postEditRegistration = null
      let preToolRegistration = null
      let permissionRegistration = null
      let contextRegistration = null
<<<<<<< HEAD
<<<<<<< HEAD
      let routeRegistration = null
      if (typeof ctx.session?.hook === "function") {
=======
      if (!usesManagedMcpPipe(serverConfig) && typeof ctx.session?.hook === "function") {
        const activeContextHooks = { count: 0 }
>>>>>>> origin/feat/git-change-intelligence
=======
      let routeRegistration = null
      if (typeof ctx.session?.hook === "function") {
>>>>>>> codex/pr9-v4-completion
        try {
          contextRegistration = await ctx.session.hook("context", makeOpenCodeContextHook(ctx, serverConfig))
        } catch (error) {
          console.error("Local AI Hub OpenCode context hook registration failed", error)
        }
      }
<<<<<<< HEAD
<<<<<<< HEAD
      if (ctx.options?.hubURL !== undefined) {
        if (typeof ctx.session?.hook !== "function") throw new Error("OpenCode HTTP request hooks are unavailable")
        routeRegistration = await ctx.session.hook("http.request", async event => {
<<<<<<< HEAD
          await routeHubModelRequest(event, ctx.location?.project?.canonical, ctx.options.hubURL)
=======
          await routeHubAutoModelRequest(event, ctx.location?.project?.canonical, ctx.options.hubURL)
>>>>>>> origin/feat/native-desktop-hub
        }, { providerID: "local-ai-hub" })
      }
=======
>>>>>>> origin/feat/git-change-intelligence
=======
      if (ctx.options?.hubURL !== undefined) {
        if (typeof ctx.session?.hook !== "function") throw new Error("OpenCode HTTP request hooks are unavailable")
        routeRegistration = await ctx.session.hook("http.request", async event => {
          await routeHubAutoModelRequest(event, ctx.location?.project?.canonical, ctx.options.hubURL)
        }, { providerID: "local-ai-hub" })
      }
>>>>>>> codex/pr9-v4-completion
      if (!usesManagedMcpPipe(serverConfig) && typeof ctx.tool?.hook === "function") {
        const activeStaticHooks = { count: 0 }
        const activePreToolHooks = { count: 0 }
        try {
          preToolRegistration = await ctx.tool.hook("execute.before", async event => {
            const root = ctx.location?.project?.canonical
            if (typeof root !== "string") return
            const reason = await runOpenCodePreToolCheck(serverConfig, root, event, activePreToolHooks)
            if (reason) {
              throw new Error(`[Local AI Hub Policy] ${reason}`)
            }
          })
        } catch (error) {
          console.error("Local AI Hub OpenCode pre-tool hook registration failed", error)
        }
        try {
          postEditRegistration = await ctx.tool.hook("execute.after", async event => {
            if (event?.status !== "completed") return
            const root = ctx.location?.project?.canonical
            if (typeof root !== "string") return
            const context = await runOpenCodePostEditCheck(serverConfig, root, event, activeStaticHooks)
            appendPostEditContext(event, context)
          })
        } catch (error) {
          console.error("Local AI Hub OpenCode post-edit hook registration failed", error)
        }
      }
      if (!usesManagedMcpPipe(serverConfig) && typeof ctx.permission?.hook === "function") {
        const activePermissionHooks = { count: 0 }
        try {
          permissionRegistration = await ctx.permission.hook("evaluate", async event => {
            const root = ctx.location?.project?.canonical
            if (typeof root !== "string") return
            const reason = await runOpenCodePermissionCheck(serverConfig, root, event, activePermissionHooks)
            if (reason) {
              event.effect = "deny"
              event.message = reason
            }
          })
        } catch (error) {
          console.error("Local AI Hub OpenCode permission hook registration failed", error)
        }
      }

      if (typeof ctx.tool?.transform === "function") {
        await ctx.tool.transform(editor => {
          for (const tool of tools) {
            editor.add({
              name: tool.name,
              description: tool.description,
              input: tool.inputSchema,
              options: { codemode: false },
              execute: async (args, context) => ({
                content: JSON.stringify(await mcp.request("tools/call", {
                  name: tool.name, arguments: args, ...openCodeSessionMeta(context),
                }, context?.signal))
              }),
            })
          }
        })
      } else if (typeof ctx.tool?.register === "function") {
        for (const tool of tools) {
          ctx.tool.register({
            name: tool.name,
            description: tool.description,
            parameters: tool.inputSchema,
            execute: async (args, context) => ({
              content: JSON.stringify(await mcp.request("tools/call", {
                name: tool.name, arguments: args, ...openCodeSessionMeta(context),
              }, context?.signal))
            }),
          })
        }
      }
      return async () => {
        try { await postEditRegistration?.dispose?.() } catch {}
        try { await preToolRegistration?.dispose?.() } catch {}
        try { await permissionRegistration?.dispose?.() } catch {}
        try { await contextRegistration?.dispose?.() } catch {}
        try { await routeRegistration?.dispose?.() } catch {}
        mcp?.stop()
      }
    } catch (error) {
      mcp?.stop()
      throw error
    }
  },
}
