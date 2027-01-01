import { randomUUID } from "node:crypto"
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
const MAX_HUB_ROUTE_BODY = 8 * 1024 * 1024
const MAX_PIPE_FRAME = 65536
const MAX_MCP_PIPE_RESPONSE = 65536
const MAX_MCP_PIPE_WIRE = MAX_MCP_PIPE_RESPONSE + 16384
const MAX_PIPE_CONNECT_ATTEMPTS = 40
const OPENCODE_CLIENT_INSTANCE_ID = randomUUID().replaceAll("-", "")
export const opencodeClientInstanceID = OPENCODE_CLIENT_INSTANCE_ID
const MCP_STATUS_TOOL = "local_ai_status"
const MCP_REPO_TOOL = "local_ai_repo"
const MCP_GOAL_TASK_TOOL = "local_ai_goal_task"
const OPENCODE_EDIT_TOOLS = new Set(["edit", "write", "apply_patch", "edit_file", "write_file", "replace"])
const HUB_TOOL_NAMES = new Set([
  "local_ai_status",
  "local_ai_repo",
  "local_ai_task",
  "local_ai_coord",
  "local_ai_artifact",
  "local_ai_rag",
  "local_ai_work",
])

export function selectHubTools(catalogTools) {
  if (!Array.isArray(catalogTools)) throw new Error("invalid Local AI Hub MCP catalog")
  // The ordinary Hub intentionally omits tools disabled on this installation.
  // An absent tool, including status, is not a failed MCP handshake.
  const selected = catalogTools.filter(tool => HUB_TOOL_NAMES.has(tool?.name))
  if (!selected.length) throw new Error("Local AI Hub MCP catalog advertised no supported tools")
  return selected
}

export function usesNativeMcp(server) {
  return server?.nativeMcp === true
}

export function usesManagedMcpPipe(server) {
  return server?.transport === "managed_pipe"
}

export function openCodeSessionMeta(context) {
  const sessionID = context?.sessionID
  if (sessionID === undefined) return {}
  if (typeof sessionID !== "string" || !sessionID || sessionID !== sessionID.trim() || sessionID.includes("\0") || sessionID.length > 128) {
    throw new Error("invalid OpenCode session ID")
  }
  return { _meta: {
    "ai.opencode/sessionID": sessionID,
    "ai.opencode/clientInstanceID": OPENCODE_CLIENT_INSTANCE_ID,
  } }
}

export function opencodeMcpCallParams(name, args, context) {
  return { name, arguments: args, ...openCodeSessionMeta(context) }
}

export function validateHubOutputLimit(outputTokens, modelID) {
  // Only an explicit Basalt model may advertise the long native output range;
  // Hub still verifies its exact installed route before any actual dispatch.
  const maximum = typeof modelID === "string" && modelID.startsWith("basalt:") ? 65536 : 32768
  if (!Number.isSafeInteger(outputTokens) || outputTokens < 1 || outputTokens > maximum) {
    throw new Error("invalid output token limit")
  }
  return outputTokens
}

export async function routeHubModelRequest(event, root, configuredHubURL, outputTokens) {
  if (event?.model?.providerID !== "local-ai-hub") return false
  const modelID = event.model.id
  if (typeof modelID !== "string" || !modelID || modelID.length > 256) {
    throw new Error("Local AI Hub request model is invalid")
  }
  let hub
  try { hub = new URL(configuredHubURL) } catch { throw new Error("invalid Local AI Hub route URL") }
  if (hub.protocol !== "http:" || hub.hostname !== "127.0.0.1" || !hub.port ||
      hub.username || hub.password || hub.pathname !== "/" || hub.search || hub.hash) {
    throw new Error("Local AI Hub route URL must be an IPv4 loopback origin with an explicit port")
  }
  if (root !== undefined && (typeof root !== "string" || !path.isAbsolute(root) || root.includes("\0") || Buffer.byteLength(root, "utf8") > 4096)) {
    throw new Error("OpenCode project root is unavailable for Hub routing")
  }
  if (outputTokens !== undefined) validateHubOutputLimit(outputTokens, modelID)
  const request = event.request
  const url = new URL(request?.url ?? "")
  const expectedURL = new URL("/api/chat/completions", hub.origin)
  if (request?.method !== "POST" || url.href !== expectedURL.href) {
    throw new Error("Local AI Hub route endpoint did not match the configured provider")
  }
  const contentType = request.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase()
  if (contentType !== "application/json") throw new Error("Local AI Hub route requires a JSON request")
  const reader = request.clone().body?.getReader()
  if (!reader) throw new Error("Local AI Hub route request body is unavailable")
  const chunks = []
  let size = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > MAX_HUB_ROUTE_BODY) {
        await Promise.allSettled([reader.cancel(), request.body?.cancel()])
        throw new Error("Local AI Hub route request exceeds the size limit")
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
  catch { throw new Error("Local AI Hub route request is not valid JSON") }
  if (!payload || typeof payload !== "object" || Array.isArray(payload) || payload.model !== modelID) {
    throw new Error("Local AI Hub route model did not match the selected OpenCode model")
  }
  if (root !== undefined && payload.root !== undefined && payload.root !== root) {
    throw new Error("Local AI Hub route request contains a different repository root")
  }
  let changed = false
  if (root !== undefined && payload.root !== root) {
    payload.root = root
    changed = true
  }
  if (outputTokens !== undefined && !Object.hasOwn(payload, "max_tokens") && !Object.hasOwn(payload, "max_completion_tokens")) {
    payload.max_completion_tokens = outputTokens
    changed = true
  }
  if (!changed) return false
  const headers = new Headers(request.headers)
  headers.delete("content-length")
  event.request = new Request(request, { headers, body: JSON.stringify(payload), signal: request.signal })
  return true
}

export async function routeHubAutoModelRequest(event, root, configuredHubURL) {
  if (event?.model?.providerID !== "local-ai-hub" || event.model.id !== "auto") return false
  return routeHubModelRequest(event, root, configuredHubURL)
}

export function selectManagedHubTools(catalogTools) {
  if (!Array.isArray(catalogTools) || catalogTools.length !== 3 ||
      catalogTools[0]?.name !== MCP_STATUS_TOOL || catalogTools[1]?.name !== MCP_REPO_TOOL ||
      catalogTools[2]?.name !== MCP_GOAL_TASK_TOOL) {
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
    notify: (method, params) => transact(method, params, undefined, true),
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

// Discovery must not start until the initialization notification is delivered.
// A managed notification has a separate transport receipt; stdio queues it in
// order on the same stream. Never replay an initialize whose outcome is unknown.
export async function initializeMcpClient(mcp, clientInfo) {
  const initialized = await mcp.request("initialize", {
    protocolVersion: "2025-03-26",
    capabilities: {},
    clientInfo,
  })
  if (initialized?.protocolVersion !== "2025-03-26") throw new Error("MCP protocol negotiation failed")
  await mcp.notify("notifications/initialized")
}

export function opencodeEditedPath(tool, input) {
  if (typeof tool !== "string" || !OPENCODE_EDIT_TOOLS.has(tool.toLowerCase()) || !input || typeof input !== "object") return null
  const file = input.file_path ?? input.filePath ?? input.path ?? input.target
  return typeof file === "string" && path.isAbsolute(file) && Buffer.byteLength(file, "utf8") <= 4096 ? file : null
}

function runOpenCodePreToolCheck(server, root, event, active) {
  if (typeof root !== "string" || !path.isAbsolute(root) || active.count >= MAX_STATIC_HOOKS) return Promise.resolve(null)
  // The canonical handler only acts on edit paths. Other tools, including
  // shell, stay with the host without inspecting their input or forking.
  if (typeof event?.tool !== "string" || !OPENCODE_EDIT_TOOLS.has(event.tool.toLowerCase())) return Promise.resolve(null)
  const file = opencodeEditedPath(event.tool, event.input)
  if (!file) return Promise.resolve(null)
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
        tool_input: { file_path: file },
      }))
    } catch { child.kill(); finish(null) }
  })
}

// Only fragments this plugin actually created belong to it. Do not search
// prompts, message history, or another plugin's system prose for a marker.
const ownedRepoGuidance = new WeakMap()
const ownedManagedGuidance = new WeakMap()

function confirmedRepoReads(tool) {
  // Native MCP wire schema is authoritative. Opaque native-host tools must
  // not be treated as evidence that any particular action is available.
  const schema = tool.inputSchema
  if (!schema || schema.type !== "object" || !schema.properties) return null
  const actions = schema.properties.action?.enum
  if (!Array.isArray(actions) || actions.length > 256 || !actions.every(v => typeof v === "string")) return null
  const reads = ["search", "code_index", "context", "git_status"].filter(v => actions.includes(v))
  // The concrete recipe needs all three advertised argument fields, not just
  // a tool name or an opaque action enum.
  const { root, query, limit } = schema.properties
  if (actions.includes("knowledge_query") && root?.type === "string" && query?.type === "string" &&
      limit?.type === "integer" && Number.isInteger(limit.minimum) && Number.isInteger(limit.maximum) &&
      limit.minimum <= 8 && limit.maximum >= 8) reads.push("knowledge_query")
  return reads
}

function configuredNativeHub(server) {
  if (!usesNativeMcp(server)) return false
  const argv = server.command
  return Array.isArray(argv) && argv.length === 3 && typeof argv[0] === "string" && path.isAbsolute(argv[0])
    && argv[1] === "-m" && argv[2] === "local_ai_hub.mcp_server"
}

function advertisedTool(catalog, name) {
  if (!catalog || typeof catalog !== "object" || Array.isArray(catalog) || !Object.hasOwn(catalog, name)) return null
  const item = catalog[name]
  if (!item || typeof item !== "object" || Array.isArray(item)) return null
  return Object.hasOwn(item, "name") && item.name !== name ? null : item
}

function updateOwnedContextGuidance(system, text, ownership) {
  // A host can retain or replace system parts across context assembly calls.
  // Never identify guidance from arbitrary text or alter a foreign part.
  const i = system.findIndex(part => ownership.has(part)
    && part.type === "text" && part.text === ownership.get(part))
  if (i !== -1) {
    const old = system[i]
    if (ownership.get(old) === text) return false
    if (!text) { system.splice(i, 1); return true }
    const next = { type: "text", text }
    ownership.set(next, text)
    system[i] = next
    return true
  }
  if (!text) return false
  const part = { type: "text", text }
  ownership.set(part, text)
  system.push(part)
  return true
}

export function appendHubContextGuidance(event, server) {
  if (!Array.isArray(event?.system)) return false
  const catalog = event.tools
  const repo = advertisedTool(catalog, "local_ai_repo")
  let text = ""
  if (repo) {
    const reads = confirmedRepoReads(repo)
    if (reads === null) {
      text = "Local AI Hub guidance: If fresh repository evidence is missing, use local_ai_repo only when its current schema offers a fitting read. Otherwise use bounded native reads."
    } else if (reads.length) {
      text = "Local AI Hub guidance: Reuse sufficient evidence."
      const ordinary = reads.filter(read => read !== "knowledge_query")
      if (ordinary.length) {
        text += " For an unanswered repository question, choose one fitting advertised read from local_ai_repo (" + ordinary.join(", ") + ")."
      }
      if (reads.includes("knowledge_query")) {
        text += ' Business rules: if available, use local_ai_repo(action="knowledge_query",root=<authorized absolute root>,query="business logic",limit=8); check freshness/review.'
      }
      text += " If unavailable, continue with bounded native reads."
    }
  } else if (advertisedTool(catalog, "execute") && configuredNativeHub(server)) {
    // Configured is not connected. A generic execute tool alone must not
    // imply that a Hub namespace or any particular action exists.
    text = 'Local AI Hub guidance: Only if you need repository evidence and this is OpenCode Code Mode, check its catalog once with top-level `await search({query: "local_ai_repo"})`. Use the configured Hub only if discovered, following the returned name and schema. Otherwise use bounded native reads.'
  }
  return updateOwnedContextGuidance(event.system, text, ownedRepoGuidance)
}

function appendManagedHubContextGuidance(event) {
  if (!Array.isArray(event?.system)) return false
  const catalog = event.tools
  let text = ""
  if (advertisedTool(catalog, MCP_STATUS_TOOL) && advertisedTool(catalog, MCP_REPO_TOOL)) {
    const lifecycleAvailable = advertisedTool(catalog, MCP_GOAL_TASK_TOOL)
    text = lifecycleAvailable
      ? "Managed Local AI Hub guidance: `local_ai_status` reads brief readiness; `local_ai_repo` supports only read-only `git_status`; `local_ai_goal_task` manages tasks bound to this OpenCode session and fixed project. Its `project_command` action runs only a Hub-configured command alias and records authentic receipts. Completion remains receipt-gated by Hub; do not claim success until Hub confirms it."
      : "Managed Local AI Hub guidance: available tools are `local_ai_status` for brief readiness and `local_ai_repo` with only read-only `git_status`. Task lifecycle and receipts are unavailable in this managed MCP transport; do not claim those actions."
  }
  return updateOwnedContextGuidance(event.system, text, ownedManagedGuidance)
}

// Native MCP starts after plugin setup. Wait at the first prompt, before
// OpenCode snapshots its tools. Do not start a client or edit the host catalog.
export function nativeMcpStartup(ctx, timeoutMs = 5000) {
  const controller = new AbortController()
  const { signal } = controller
  let first
  async function observe() {
    const events = ctx.event.subscribe({ signal })
    const starting = async () => {
      const { data } = await ctx.mcp.list()
      // Connected precedes publication of native tools in OpenCode 2.2.5.
      const state = data.find(row => row.name === "local-ai-hub")?.status?.status
      return state === "pending" || state === "connected"
    }
    if (!await starting() || signal.aborted) return
    for await (const event of events) {
      if (signal.aborted) return
      if (event.type === "mcp.status.changed" && event.data?.server === "local-ai-hub" &&
          !await starting()) return
    }
  }
  async function wait() {
    if (signal.aborted) return
    const timeout = setTimeout(() => controller.abort(), timeoutMs)
    try {
      await Promise.race([
        new Promise(resolve => signal.addEventListener("abort", resolve, { once: true })),
        observe(),
      ])
    } catch {
      // The host may not support discovery. Actual turn tools remain authoritative.
    } finally {
      clearTimeout(timeout)
      controller.abort()
    }
  }
  return {
    prompt: () => first ??= wait(),
    catalog(editor) {
      if (!signal.aborted && editor.list?.().some(tool => tool.id === "local-ai-hub_local_ai_repo")) {
        controller.abort()
      }
    },
    dispose: () => controller.abort(),
  }
}

export function makeOpenCodeContextHook(_ctx, serverConfig) {
  const managedMcpPipe = usesManagedMcpPipe(serverConfig)
  return async event => {
    if (managedMcpPipe) {
      appendManagedHubContextGuidance(event)
      return
    }
    appendHubContextGuidance(event, serverConfig)
  }
}

export function openMcp(server, { spawnProcess = spawn } = {}) {
  if (!server || !Array.isArray(server.command) || server.command.length !== 3 ||
      typeof server.command[0] !== "string" || !path.isAbsolute(server.command[0]) ||
      server.command[1] !== "-m" || server.command[2] !== "local_ai_hub.mcp_server" ||
      typeof server.cwd !== "string" || !path.isAbsolute(server.cwd) ||
      !server.environment || typeof server.environment !== "object" || Array.isArray(server.environment) ||
      Object.entries(server.environment).some(([k, v]) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(k) || typeof v !== "string" || v.includes("\0"))) {
    throw new Error("invalid local MCP adapter configuration")
  }
  const child = spawnProcess(server.command[0], server.command.slice(1), {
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
      const cancelRequest = message => {
        pending.delete(id)
        finish(reject)(new Error(message))
        if (method !== "tools/call") {
          stop("MCP request outcome unknown")
          return
        }
        try { notify("notifications/cancelled", { requestId: id }) }
        catch { stop("MCP cancellation could not be sent") }
      }
      const cancel = () => cancelRequest("MCP request cancelled; outcome may be unknown")
      const timer = setTimeout(() => cancelRequest("MCP request timed out; outcome may be unknown"), REQUEST_TIMEOUT_MS)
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
        await initializeMcpClient(mcp, { name: "local-ai-hub-opencode", version: "5.0" })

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

      let preToolRegistration = null
      let contextRegistration = null
      let promptRegistration = null
      let startup
      if (configuredNativeHub(serverConfig) && !usesManagedMcpPipe(serverConfig) &&
          typeof ctx.session?.hook === "function" && typeof ctx.mcp?.list === "function" &&
          typeof ctx.event?.subscribe === "function" && typeof ctx.tool?.transform === "function") {
        startup = nativeMcpStartup(ctx)
        try {
          const hook = await ctx.session.hook("prompt", startup.prompt)
          promptRegistration = () => { startup.dispose(); return hook?.dispose?.() }
        } catch { startup.dispose() }
      }
      let routeRegistration = null
      if (typeof ctx.session?.hook === "function") {
        try {
          contextRegistration = await ctx.session.hook("context", makeOpenCodeContextHook(ctx, serverConfig))
        } catch (error) {
          console.error("Local AI Hub OpenCode context hook registration failed", error)
        }
      }
      const hasModelEndpoint = ctx.options?.modelEndpoint !== undefined
      if (hasModelEndpoint && typeof ctx.model?.transform !== "function") {
        throw new Error("OpenCode model transforms are unavailable for the output-limit hook")
      }
      const outputLimits = new Map()
      let modelRegistration = null
      if (hasModelEndpoint) {
        modelRegistration = await ctx.model.transform(editor => {
          outputLimits.clear()
          for (const model of editor.list("local-ai-hub")) {
            try {
              const output = validateHubOutputLimit(model?.limit?.output, model?.id)
              if (output > 32768 && (!Number.isSafeInteger(model?.limit?.context) || model.limit.context < 131072 || output >= model.limit.context)) continue
              outputLimits.set(model.id, output)
            } catch { /* Missing/unverified catalog output is not injected. */ }
          }
        })
      }
      if (ctx.options?.hubURL !== undefined || hasModelEndpoint) {
        if (typeof ctx.session?.hook !== "function") throw new Error("OpenCode HTTP request hooks are unavailable")
        routeRegistration = await ctx.session.hook("http.request", async event => {
          const hubURL = ctx.options?.hubURL ?? new URL(ctx.options.modelEndpoint).origin
          const root = ctx.options?.hubURL !== undefined ? ctx.location?.project?.canonical : undefined
          await routeHubModelRequest(event, root, hubURL, outputLimits.get(event?.model?.id))
        }, { providerID: "local-ai-hub" })
      }
      if (!usesManagedMcpPipe(serverConfig) && typeof ctx.tool?.hook === "function") {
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
      }

      if (typeof ctx.tool?.transform === "function") {
        await ctx.tool.transform(editor => {
          startup?.catalog(editor)
          for (const tool of tools) {
            editor.add({
              name: tool.name,
              description: tool.description,
              input: tool.inputSchema,
              options: { codemode: false },
              execute: async (args, context) => ({
                content: JSON.stringify(await mcp.request("tools/call", opencodeMcpCallParams(tool.name, args, context), context?.signal))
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
              content: JSON.stringify(await mcp.request("tools/call", opencodeMcpCallParams(tool.name, args, context), context?.signal))
            }),
          })
        }
      }
      return async () => {
        try { await preToolRegistration?.dispose?.() } catch {}
        try { await contextRegistration?.dispose?.() } catch {}
        try { await promptRegistration?.() } catch {}
        try { await routeRegistration?.dispose?.() } catch {}
        try { await modelRegistration?.dispose?.() } catch {}
        mcp?.stop()
      }
    } catch (error) {
      mcp?.stop()
      throw error
    }
  },
}
