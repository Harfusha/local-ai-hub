"""Real Windows AppContainer pipe transaction tests; never call a model."""

from __future__ import annotations

import ctypes
import base64
import copy
import json
import os
import shutil
import sys
import subprocess
import tempfile
import threading
import time
import uuid
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import local_ai_hub.client as hub_client
import local_ai_hub.opencode_pipe_broker as broker


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows AppContainer APIs required")


class _STARTUPINFO(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_ubyte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class _STARTUPINFOEX(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFO), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ("AppContainerSid", ctypes.c_void_p),
        ("Capabilities", ctypes.c_void_p),
        ("CapabilityCount", wintypes.DWORD),
        ("Reserved", wintypes.DWORD),
    ]


def _launch_appcontainer_process(
    application: str, arguments: list[str], appcontainer_sid: ctypes.c_void_p,
    expected_sid: str, expected_session_id: int, expected_logon_sid: str,
    *, environment: dict[str, str] | None = None,
) -> int:
    """Run a short command under the supplied disposable package SID."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    attribute_list = None
    process_info = _PROCESS_INFORMATION()
    sid_string = wintypes.LPWSTR()
    try:
        advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
        if not advapi32.ConvertSidToStringSidW(appcontainer_sid, ctypes.byref(sid_string)):
            raise ctypes.WinError(ctypes.get_last_error())

        required = ctypes.c_size_t(0)
        kernel32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)
        ]
        kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(required))
        if ctypes.get_last_error() != 122:
            raise ctypes.WinError(ctypes.get_last_error())
        attribute_list = ctypes.create_string_buffer(required.value)
        if not kernel32.InitializeProcThreadAttributeList(attribute_list, 1, 0, ctypes.byref(required)):
            raise ctypes.WinError(ctypes.get_last_error())

        capabilities = _SECURITY_CAPABILITIES(appcontainer_sid, None, 0, 0)
        kernel32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
        ]
        kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        if not kernel32.UpdateProcThreadAttribute(
            attribute_list, 0, 0x00020009, ctypes.byref(capabilities), ctypes.sizeof(capabilities), None, None
        ):
            raise ctypes.WinError(ctypes.get_last_error())

        startup = _STARTUPINFOEX()
        startup.StartupInfo.cb = ctypes.sizeof(startup)
        startup.StartupInfo.lpDesktop = r"WinSta0\Default"
        startup.lpAttributeList = ctypes.cast(attribute_list, ctypes.c_void_p)
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline([application, *arguments]))
        environment_buffer = None
        environment_pointer = None
        creation_flags = 0x00080000  # EXTENDED_STARTUPINFO_PRESENT
        if environment is not None:
            if any(not key or "=" in key or "\x00" in key or "\x00" in value
                   for key, value in environment.items()):
                raise ValueError("invalid explicit process environment")
            environment_text = "\0".join(
                f"{key}={value}" for key, value in sorted(environment.items(), key=lambda item: item[0].casefold())
            ) + "\0\0"
            environment_buffer = ctypes.create_unicode_buffer(environment_text)
            environment_pointer = ctypes.cast(environment_buffer, ctypes.c_void_p)
            creation_flags |= 0x00000400  # CREATE_UNICODE_ENVIRONMENT
        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.c_void_p, ctypes.POINTER(_PROCESS_INFORMATION),
        ]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        if not kernel32.CreateProcessW(
            application, command_line, None, None, False, creation_flags,
            environment_pointer, os.path.dirname(application), ctypes.byref(startup), ctypes.byref(process_info),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        import win32api
        import win32security
        process_token = win32security.OpenProcessToken(
            process_info.hProcess, win32security.TOKEN_QUERY
        )
        try:
            actual_sid = broker._token_appcontainer_sid(int(process_token))
            if actual_sid != expected_sid:
                raise AssertionError(f"AppContainer process token SID mismatch: {actual_sid!r}")
            actual_session = win32security.GetTokenInformation(
                process_token, win32security.TokenSessionId
            )
            if actual_session != expected_session_id:
                raise AssertionError(f"AppContainer token session mismatch: {actual_session!r}")
            groups = win32security.GetTokenInformation(
                process_token, win32security.TokenGroups
            )
            logon_sids = [
                win32security.ConvertSidToStringSid(sid)
                for sid, attributes in groups
                if attributes & 0xC0000000 == 0xC0000000
            ]
            if logon_sids != [expected_logon_sid]:
                raise AssertionError(f"AppContainer token logon SID mismatch: {logon_sids!r}")
        finally:
            win32api.CloseHandle(process_token)
        if kernel32.WaitForSingleObject(process_info.hProcess, 20000) != 0:
            kernel32.TerminateProcess(process_info.hProcess, 124)
            kernel32.WaitForSingleObject(process_info.hProcess, 5000)
            return 124
        exit_code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(process_info.hProcess, ctypes.byref(exit_code)):
            raise ctypes.WinError(ctypes.get_last_error())
        return exit_code.value
    finally:
        if process_info.hThread:
            kernel32.CloseHandle(process_info.hThread)
        if process_info.hProcess:
            kernel32.CloseHandle(process_info.hProcess)
        if attribute_list:
            kernel32.DeleteProcThreadAttributeList(attribute_list)
        if sid_string:
            kernel32.LocalFree(ctypes.cast(sid_string, wintypes.HLOCAL))


def _client_js(
    pipe_basename: str, secret: bytes, *, request_target: str, ack: int, host_port: int,
    request_body: bytes = b"{}", expected_response_body: str = '{"answer":"ok"}',
) -> str:
    if isinstance(host_port, bool) or not isinstance(host_port, int) or not 1 <= host_port <= 65535:
        raise ValueError("host_port must be a valid TCP port")
    path = json.dumps(r"\\.\pipe" + "\\" + pipe_basename)
    key = json.dumps(secret.hex())
    host_endpoint = json.dumps({"host": "127.0.0.1", "port": host_port})
    request = json.dumps(base64.b64encode(
        f"POST {request_target} HTTP/1.1\r\nHost: attacker.invalid\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(request_body)}\r\n\r\n".encode("ascii")
        + request_body
    ).decode("ascii"))
    expected_body = json.dumps(expected_response_body)
    return f"""
const net = require('node:net');
const timer = setTimeout(() => process.exit(250), 12000);
function blocked(endpoint) {{
  return new Promise((resolve, reject) => {{
    const client = net.connect(endpoint);
    const timeout = setTimeout(() => {{ client.destroy(); resolve(); }}, 1200);
    client.once('connect', () => {{ clearTimeout(timeout); client.destroy(); reject(new Error('host network reachable')); }});
    client.once('error', () => {{ clearTimeout(timeout); resolve(); }});
  }});
}}
async function checkNetworkBoundary() {{
  const server = net.createServer(client => client.end('container-loopback-ok'));
  await new Promise((resolve, reject) => {{ server.once('error', reject); server.listen(0, '127.0.0.1', resolve); }});
  try {{
    await new Promise((resolve, reject) => {{
      const client = net.connect(server.address().port, '127.0.0.1');
      const timeout = setTimeout(() => {{ client.destroy(); reject(new Error('container loopback timed out')); }}, 1500);
      client.once('data', data => {{ clearTimeout(timeout); data.toString() === 'container-loopback-ok' ? resolve() : reject(new Error('bad loopback response')); }});
      client.once('error', error => {{ clearTimeout(timeout); reject(error); }});
    }});
  }} finally {{ await new Promise(resolve => server.close(resolve)); }}
  await blocked({host_endpoint});
  await blocked({{ host: '1.1.1.1', port: 443 }});
}}
checkNetworkBoundary().then(() => {{
const socket = net.connect({path});
let pending = Buffer.alloc(0), chunks = [], ackSent = false;
socket.on('connect', () => {{ socket.write(Buffer.concat([Buffer.from({key}, 'hex'), Buffer.from({request}, 'base64')])); }});
socket.on('data', data => {{
  pending = Buffer.concat([pending, data]);
  while (pending.length >= 4) {{
    const length = pending.readUInt32BE(0);
    if (length > 65536) process.exit(240);
    if (pending.length < 4 + length) return;
    const chunk = pending.subarray(4, 4 + length);
    pending = pending.subarray(4 + length);
    if (length === 0) {{
      if (pending.length) process.exit(239);
      const response = Buffer.concat(chunks).toString('ascii');
      if (!response.startsWith('HTTP/1.1 200 OK\\r\\n') || !response.endsWith({expected_body})) process.exit(238);
      ackSent = true;
      socket.write(Buffer.from([{ack}]), () => {{ clearTimeout(timer); socket.end(); process.exit(0); }});
      return;
    }}
    chunks.push(chunk);
  }}
}});
socket.on('error', error => {{ if (ackSent) return; clearTimeout(timer); process.exit(100 + ((Math.abs(error.errno || 1)) % 100)); }});
}}).catch(() => process.exit(231));
"""


<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
def _managed_mcp_client_js(
    pipe_basename: str, secret: bytes, status: dict[str, object],
    repo_status: dict[str, object], repository_root: str, goal_task_result: dict[str, object],
) -> str:
    """Exercise status, fixed-root repo status and bound task dispatch over one secured MCP pipe session."""
<<<<<<< HEAD
    pipe_path = json.dumps(r"\\.\pipe" + "\\" + pipe_basename)
    encoded_secret = json.dumps(secret.hex())
    expected_status = json.dumps(json.dumps(status, separators=(",", ":")))
    expected_repo_status = json.dumps(json.dumps(repo_status, separators=(",", ":")))
    expected_goal_task = json.dumps(json.dumps(goal_task_result, separators=(",", ":")))
=======
def _managed_mcp_client_js(pipe_basename: str, secret: bytes, status: dict[str, object]) -> str:
    """Exercise the full bounded MCP handshake and status call over one secured pipe session."""
    pipe_path = json.dumps(r"\\.\pipe" + "\\" + pipe_basename)
    encoded_secret = json.dumps(secret.hex())
    expected_status = json.dumps(json.dumps(status, separators=(",", ":")))
>>>>>>> origin/feat/git-change-intelligence
=======
    pipe_path = json.dumps(r"\\.\pipe" + "\\" + pipe_basename)
    encoded_secret = json.dumps(secret.hex())
    expected_status = json.dumps(json.dumps(status, separators=(",", ":")))
    expected_repo_status = json.dumps(json.dumps(repo_status, separators=(",", ":")))
    expected_goal_task = json.dumps(json.dumps(goal_task_result, separators=(",", ":")))
>>>>>>> codex/pr9-v4-completion
    return f"""
const net = require('node:net');
const pipe = {pipe_path};
const secret = {encoded_secret};
const expectedStatus = {expected_status};
<<<<<<< HEAD
<<<<<<< HEAD
const expectedRepoStatus = {expected_repo_status};
const expectedGoalTask = {expected_goal_task};
=======
>>>>>>> origin/feat/git-change-intelligence
=======
const expectedRepoStatus = {expected_repo_status};
const expectedGoalTask = {expected_goal_task};
>>>>>>> codex/pr9-v4-completion
const timer = setTimeout(() => process.exit(250), 15000);
function transact(message) {{
  return new Promise((resolve, reject) => {{
    let attempts = 0, sent = false, done = false, ackPending = false, pending = Buffer.alloc(0), chunks = [], size = 0;
    function connect() {{
      attempts += 1;
      const socket = net.connect(pipe);
      let connected = false;
      socket.on('connect', () => {{
        connected = true; sent = true;
        const body = Buffer.from(JSON.stringify(message), 'utf8');
        const head = Buffer.from(`POST /mcp HTTP/1.1\\r\\nHost: local-ai-hub\\r\\nContent-Type: application/json\\r\\nContent-Length: ${{body.length}}\\r\\nConnection: close\\r\\n\\r\\n`, 'ascii');
        socket.write(Buffer.concat([Buffer.from(secret, 'hex'), head, body]));
      }});
      socket.on('error', error => {{
        if (ackPending) return;
        const retryable = ['ENOENT','EBUSY','ERR_PIPE_BUSY','EAGAIN','ECONNREFUSED','EINTR'].includes(error?.code);
        if (!connected && !sent && retryable && attempts < 40) {{ setTimeout(connect, Math.min(25 * attempts, 250)); return; }}
        if (!done) {{ done = true; reject(new Error(`pipe connect failed:${{error?.code||'unknown'}}`)); }}
      }});
      socket.on('data', chunk => {{
        pending = Buffer.concat([pending, chunk]);
        while (pending.length >= 4) {{
          const length = pending.readUInt32BE(0);
          if (length > 65536 || size + length > 65536 + 16384) return reject(new Error('frame limit'));
          if (pending.length < length + 4) return;
          const frame = pending.subarray(4, length + 4); pending = pending.subarray(length + 4);
          if (length === 0) {{
            if (pending.length) return reject(new Error('trailing frame data'));
            const raw = Buffer.concat(chunks, size);
            ackPending = true;
            socket.write(Buffer.from([6]), error => {{
              if (error) return reject(new Error('response acknowledgement failed'));
              const split = raw.indexOf(Buffer.from('\\r\\n\\r\\n'));
              if (split < 0) return reject(new Error('bad HTTP response'));
              const headers = raw.subarray(0, split).toString('ascii');
              const body = raw.subarray(split + 4);
              if (Number(/Content-Length: (\\d+)/i.exec(headers)?.[1]) !== body.length) return reject(new Error('bad HTTP envelope'));
              done = true;
              if (headers.startsWith('HTTP/1.1 204 ') && body.length === 0) resolve(undefined);
              else if (headers.startsWith('HTTP/1.1 200 OK')) {{ try {{ resolve(JSON.parse(body.toString('utf8'))); }} catch {{ reject(new Error('bad MCP JSON')); }} }}
              else reject(new Error(`unexpected HTTP status:${{headers.slice(0,32)}}`));
              socket.end(); clearTimeout(timer);
            }});
            return;
          }}
          size += length; chunks.push(frame);
        }}
      }});
    }}
    connect();
  }});
}}
(async () => {{
  const initialized = await transact({{jsonrpc:'2.0',id:1,method:'initialize',params:{{protocolVersion:'2025-03-26',capabilities:{{}},clientInfo:{{name:'opencode',version:'2.2.5'}}}}}}).catch(() => process.exit(240));
  if (initialized.id !== 1 || initialized.result.protocolVersion !== '2025-03-26') process.exit(231);
  const ready = await transact({{jsonrpc:'2.0',method:'notifications/initialized',params:{{}}}}).catch(() => process.exit(241));
  if (ready !== undefined) process.exit(232);
  const catalog = await transact({{jsonrpc:'2.0',id:2,method:'tools/list',params:{{}}}}).catch(() => process.exit(242));
<<<<<<< HEAD
<<<<<<< HEAD
  if (catalog.id !== 2 || catalog.result.tools.length !== 3 || catalog.result.tools[0].name !== 'local_ai_status' || catalog.result.tools[1].name !== 'local_ai_repo' || catalog.result.tools[2].name !== 'local_ai_goal_task') process.exit(233);
  const called = await transact({{jsonrpc:'2.0',id:3,method:'tools/call',params:{{name:'local_ai_status',arguments:{{detail:'brief'}},_meta:{{'ai.opencode/sessionID':'ses_appcontainer_test'}}}}}}).catch(() => process.exit(243));
  if (called.id !== 3 || called.result.isError !== false || called.result.content[0].text !== expectedStatus) process.exit(234);
  const calledRepo = await transact({{jsonrpc:'2.0',id:4,method:'tools/call',params:{{name:'local_ai_repo',arguments:{{action:'git_status'}}}}}}).catch(() => process.exit(244));
  if (calledRepo.id !== 4 || calledRepo.result.isError !== false || calledRepo.result.content[0].text !== expectedRepoStatus) process.exit(245);
  const callGoalTask = (id, args) => transact({{jsonrpc:'2.0',id,method:'tools/call',params:{{name:'local_ai_goal_task',arguments:args,_meta:{{'ai.opencode/sessionID':'ses_appcontainer_test'}}}}}});
  const created = await callGoalTask(5, {{action:'create',task_id:'task-safe',goal:'safe managed task',acceptance_criteria:['inspect safely']}}).catch(() => process.exit(246));
  if (created.id !== 5 || created.result.isError !== false || JSON.parse(created.result.content[0].text).task?.status !== 'planned') process.exit(247);
  const calledGoalTask = await callGoalTask(6, {{action:'get',task_id:'task-safe'}}).catch(() => process.exit(248));
  if (calledGoalTask.id !== 6 || calledGoalTask.result.isError !== false || calledGoalTask.result.content[0].text !== expectedGoalTask) process.exit(249);
  const checkpoint = {{phase:'pipe checkpoint',next_action:'resume through MCP',affected_paths:[],evidence_ids:[],blockers:[],state_data:{{probe:'isolated'}}}};
  const checkpointed = await callGoalTask(7, {{action:'checkpoint',task_id:'task-safe',checkpoint}}).catch(() => process.exit(250));
  if (checkpointed.id !== 7 || checkpointed.result.isError !== false || JSON.parse(checkpointed.result.content[0].text).success !== true) process.exit(251);
  const resumed = await callGoalTask(8, {{action:'resume',task_id:'task-safe'}}).catch(() => process.exit(252));
  if (resumed.id !== 8 || resumed.result.isError !== false || JSON.parse(resumed.result.content[0].text).task?.status !== 'active') process.exit(253);
  const verified = await callGoalTask(9, {{action:'verify',task_id:'task-safe',alias:'safe-alias'}}).catch(() => process.exit(254));
  if (verified.id !== 9 || verified.result.isError !== false || JSON.parse(verified.result.content[0].text).receipt?.passed !== true) process.exit(255);
  const completed = await callGoalTask(10, {{action:'complete',task_id:'task-safe'}}).catch(() => process.exit(256));
  const completionResult = JSON.parse(completed.result.content[0].text);
  if (completed.id !== 10 || completed.result.isError !== false || completionResult.success !== false || completionResult.outcome_unknown !== true) process.exit(257);
  const cancelled = await callGoalTask(11, {{action:'cancel',task_id:'task-safe'}}).catch(() => process.exit(258));
  if (cancelled.id !== 11 || cancelled.result.isError !== false || JSON.parse(cancelled.result.content[0].text).task?.status !== 'cancelled') process.exit(259);
=======
  if (catalog.id !== 2 || catalog.result.tools.length !== 1 || catalog.result.tools[0].name !== 'local_ai_status') process.exit(233);
  const called = await transact({{jsonrpc:'2.0',id:3,method:'tools/call',params:{{name:'local_ai_status',arguments:{{detail:'brief'}}}}}}).catch(() => process.exit(243));
  if (called.id !== 3 || called.result.isError !== false || called.result.content[0].text !== expectedStatus) process.exit(234);
>>>>>>> origin/feat/git-change-intelligence
=======
  if (catalog.id !== 2 || catalog.result.tools.length !== 3 || catalog.result.tools[0].name !== 'local_ai_status' || catalog.result.tools[1].name !== 'local_ai_repo' || catalog.result.tools[2].name !== 'local_ai_goal_task') process.exit(233);
  const called = await transact({{jsonrpc:'2.0',id:3,method:'tools/call',params:{{name:'local_ai_status',arguments:{{detail:'brief'}},_meta:{{'ai.opencode/sessionID':'ses_appcontainer_test'}}}}}}).catch(() => process.exit(243));
  if (called.id !== 3 || called.result.isError !== false || called.result.content[0].text !== expectedStatus) process.exit(234);
  const calledRepo = await transact({{jsonrpc:'2.0',id:4,method:'tools/call',params:{{name:'local_ai_repo',arguments:{{action:'git_status'}}}}}}).catch(() => process.exit(244));
  if (calledRepo.id !== 4 || calledRepo.result.isError !== false || calledRepo.result.content[0].text !== expectedRepoStatus) process.exit(245);
  const callGoalTask = (id, args) => transact({{jsonrpc:'2.0',id,method:'tools/call',params:{{name:'local_ai_goal_task',arguments:args,_meta:{{'ai.opencode/sessionID':'ses_appcontainer_test'}}}}}});
  const created = await callGoalTask(5, {{action:'create',task_id:'task-safe',goal:'safe managed task',acceptance_criteria:['inspect safely']}}).catch(() => process.exit(246));
  if (created.id !== 5 || created.result.isError !== false || JSON.parse(created.result.content[0].text).task?.status !== 'planned') process.exit(247);
  const calledGoalTask = await callGoalTask(6, {{action:'get',task_id:'task-safe'}}).catch(() => process.exit(248));
  if (calledGoalTask.id !== 6 || calledGoalTask.result.isError !== false || calledGoalTask.result.content[0].text !== expectedGoalTask) process.exit(249);
  const checkpoint = {{phase:'pipe checkpoint',next_action:'resume through MCP',affected_paths:[],evidence_ids:[],blockers:[],state_data:{{probe:'isolated'}}}};
  const checkpointed = await callGoalTask(7, {{action:'checkpoint',task_id:'task-safe',checkpoint}}).catch(() => process.exit(250));
  if (checkpointed.id !== 7 || checkpointed.result.isError !== false || JSON.parse(checkpointed.result.content[0].text).success !== true) process.exit(251);
  const resumed = await callGoalTask(8, {{action:'resume',task_id:'task-safe'}}).catch(() => process.exit(252));
  if (resumed.id !== 8 || resumed.result.isError !== false || JSON.parse(resumed.result.content[0].text).task?.status !== 'active') process.exit(253);
  const verified = await callGoalTask(9, {{action:'verify',task_id:'task-safe',alias:'safe-alias'}}).catch(() => process.exit(254));
  if (verified.id !== 9 || verified.result.isError !== false || JSON.parse(verified.result.content[0].text).receipt?.passed !== true) process.exit(255);
  const completed = await callGoalTask(10, {{action:'complete',task_id:'task-safe'}}).catch(() => process.exit(256));
  const completionResult = JSON.parse(completed.result.content[0].text);
  if (completed.id !== 10 || completed.result.isError !== false || completionResult.success !== false || completionResult.outcome_unknown !== true) process.exit(257);
  const cancelled = await callGoalTask(11, {{action:'cancel',task_id:'task-safe'}}).catch(() => process.exit(258));
  if (cancelled.id !== 11 || cancelled.result.isError !== false || JSON.parse(cancelled.result.content[0].text).task?.status !== 'cancelled') process.exit(259);
>>>>>>> codex/pr9-v4-completion
  process.exit(0);
}})().catch(() => process.exit(235));
"""


def _powershell_pipe_open(
    pipe_basename: str, payload: bytes = b"", *, local_namespace: bool = True
) -> list[str]:
    """Use the inbox .NET pipe client to isolate AppContainer namespace visibility."""
    pipe_name = ("LOCAL\\" if local_namespace else "") + pipe_basename
    script = (
        "$ErrorActionPreference='Stop';"
        "try {$p=[System.IO.Pipes.NamedPipeClientStream]::new('.',"
        f"'{pipe_name}',[System.IO.Pipes.PipeDirection]::InOut);"
        "$p.Connect(5000);$p.Dispose();exit 0}"
        "catch {exit ($_.Exception.HResult -band 255)}"
    )
    if payload:
        script = (
            "$ErrorActionPreference='Stop';"
            "$p=[System.IO.Pipes.NamedPipeClientStream]::new('.',"
            f"'{pipe_name}',[System.IO.Pipes.PipeDirection]::InOut);"
            f"$p.Connect(5000);$b=[Convert]::FromBase64String('{base64.b64encode(payload).decode('ascii')}');"
            "$p.Write($b,0,$b.Length);$p.Flush();$p.Dispose();exit 0"
        )
    return ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16le")).decode("ascii")]


def _powershell_pipe_server(pipe_name: str, appcontainer_sid: str) -> list[str]:
    """Create a .NET host control pipe with owner plus exact package SID ACL."""
    script = f"""
$ErrorActionPreference='Stop'
$sec=[System.IO.Pipes.PipeSecurity]::new()
$sec.SetAccessRuleProtection($true,$false)
$owner=[System.Security.Principal.WindowsIdentity]::GetCurrent().User
$sec.AddAccessRule([System.IO.Pipes.PipeAccessRule]::new($owner,[System.IO.Pipes.PipeAccessRights]::FullControl,[System.Security.AccessControl.AccessControlType]::Allow))
$package=[System.Security.Principal.SecurityIdentifier]::new('{appcontainer_sid}')
$rights=[System.Enum]::ToObject([System.IO.Pipes.PipeAccessRights],0x12019B)
$sec.AddAccessRule([System.IO.Pipes.PipeAccessRule]::new($package,$rights,[System.Security.AccessControl.AccessControlType]::Allow))
$server=[System.IO.Pipes.NamedPipeServerStream]::new('{pipe_name}',[System.IO.Pipes.PipeDirection]::InOut,1,[System.IO.Pipes.PipeTransmissionMode]::Byte,[System.IO.Pipes.PipeOptions]::Asynchronous,65536,65536,$sec)
Write-Output 'READY'
$server.WaitForConnection()
$buffer=New-Object byte[] 32
$offset=0
while($offset -lt 32){{$n=$server.Read($buffer,$offset,32-$offset);if($n -le 0){{throw 'client disconnected'}};$offset+=$n}}
Write-Output "RECEIVED=$offset"
$server.Dispose()
"""
    return ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16le")).decode("ascii")]


def _powershell_createfile_probe(pipe_name: str) -> list[str]:
    """Return the exact Win32 CreateFile error instead of .NET's retry timeout."""
    path = "'" + pipe_name.replace("'", "''") + "'"
    script = f"""
$ErrorActionPreference='Stop'
$source=@'
using System;
using System.Runtime.InteropServices;
public static class OpenCodePipeProbe {{
  [DllImport("kernel32.dll", EntryPoint="CreateFileW", CharSet=CharSet.Unicode, SetLastError=true)]
  public static extern IntPtr CreateFile(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern bool CloseHandle(IntPtr handle);
}}
'@
try {{
  Add-Type -TypeDefinition $source -ErrorAction Stop
  $access=[Convert]::ToUInt32('3221225472')
  $handle=[OpenCodePipeProbe]::CreateFile({path},$access,0,[IntPtr]::Zero,3,0,[IntPtr]::Zero)
  if($handle.ToInt64() -eq -1){{exit [Runtime.InteropServices.Marshal]::GetLastWin32Error()}}
  [OpenCodePipeProbe]::CloseHandle($handle)|Out-Null
  exit 0
}} catch {{
  try {{ [System.IO.File]::WriteAllText((Join-Path $env:TEMP 'opencode-createfile-error.txt'),$_.Exception.ToString()) }} catch {{}}
  exit 240
}}
"""
    return ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16le")).decode("ascii")]


def _powershell_createfile_from_app_probe(pipe_name: str, payload: bytes) -> list[str]:
    """Open a host pipe through the AppContainer-aware Win32 entry point."""
    path = "'" + pipe_name.replace("'", "''") + "'"
    encoded_payload = base64.b64encode(payload).decode("ascii")
    script = f"""
$ErrorActionPreference='Stop'
$source=@'
using System;
using System.Runtime.InteropServices;
public static class OpenCodePipeFromAppProbe {{
  [DllImport("kernelbase.dll", EntryPoint="CreateFileFromAppW", CharSet=CharSet.Unicode, SetLastError=true)]
  public static extern IntPtr CreateFile(string name, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern bool WriteFile(IntPtr handle, byte[] buffer, uint length, out uint written, IntPtr overlapped);
  [DllImport("kernel32.dll", SetLastError=true)]
  public static extern bool CloseHandle(IntPtr handle);
}}
'@
try {{
  Add-Type -TypeDefinition $source -ErrorAction Stop
  $access=[Convert]::ToUInt32('3221225472')
  $handle=[OpenCodePipeFromAppProbe]::CreateFile({path},$access,0,[IntPtr]::Zero,3,0,[IntPtr]::Zero)
  if($handle.ToInt64() -eq -1){{exit [Runtime.InteropServices.Marshal]::GetLastWin32Error()}}
  $bytes=[Convert]::FromBase64String('{encoded_payload}')
  [uint32]$written=0
  if(-not [OpenCodePipeFromAppProbe]::WriteFile($handle,$bytes,$bytes.Length,[ref]$written,[IntPtr]::Zero)){{exit [Runtime.InteropServices.Marshal]::GetLastWin32Error()}}
  [OpenCodePipeFromAppProbe]::CloseHandle($handle)|Out-Null
  if($written -ne $bytes.Length){{exit 234}}
  exit 0
}} catch {{
  try {{ [System.IO.File]::WriteAllText((Join-Path $env:TEMP 'opencode-fromapp-error.txt'),$_.Exception.ToString()) }} catch {{}}
  exit 240
}}
"""
    return ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16le")).decode("ascii")]


@pytest.mark.parametrize(
    "client_kind",
    [
        "node", "node-mcp", "powershell-container", "powershell-host", "powershell-createfile",
        "dotnet-server-local-local", "dotnet-server-plain-local",
        "dotnet-server-local-plain", "dotnet-server-plain-plain", "fromapp-plain-pipe",
    ],
    ids=[
        "node-roundtrip", "appcontainer-mcp-status", "inbox-container-diagnostic", "inbox-host-control", "win32-createfile-diagnostic",
        "dotnet-server-local-local", "dotnet-server-plain-local",
        "dotnet-server-local-plain", "dotnet-server-plain-plain", "fromapp-plain-pipe",
    ],
)
def test_named_pipe_transport_behavior_under_host_and_appcontainer(client_kind: str, monkeypatch):
    observed: dict[str, object] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["path"] = self.path
            observed["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            response = json.dumps({"answer": "ok"}, separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *_args):
            pass

    hub = HTTPServer(("127.0.0.1", 0), Handler)
    hub_thread = threading.Thread(target=hub.serve_forever, daemon=True)
    hub_thread.start()
    session_id = uuid.uuid4().hex
    secret = os.urandom(32)
    outcome: dict[str, object] = {}
    dotnet_cases = {
        "dotnet-server-local-local": (True, True),
        "dotnet-server-plain-local": (False, True),
        "dotnet-server-local-plain": (True, False),
        "dotnet-server-plain-plain": (False, False),
        "fromapp-plain-pipe": (False, False),
    }

    # First create a temporary AppContainer to learn the package SID used by the pipe ACL.
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    profile = "LocalAIHub-OpenCode-Test-" + uuid.uuid4().hex
    app_sid = ctypes.c_void_p()
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    hr = userenv.CreateAppContainerProfile(profile, profile, "temporary OpenCode pipe test", None, 0, ctypes.byref(app_sid))
    assert hr >= 0, f"CreateAppContainerProfile HRESULT 0x{hr & 0xFFFFFFFF:08x}"
    sid_text = wintypes.LPWSTR()
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    assert advapi32.ConvertSidToStringSidW(app_sid, ctypes.byref(sid_text))
    import win32api
    import win32security
    current_token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    windows_session_id = win32security.GetTokenInformation(current_token, win32security.TokenSessionId)
    current_groups = win32security.GetTokenInformation(current_token, win32security.TokenGroups)
    logon_sids = [
        win32security.ConvertSidToStringSid(sid)
        for sid, attributes in current_groups
        if attributes & 0xC0000000 == 0xC0000000
    ]
    win32api.CloseHandle(current_token)
    assert len(logon_sids) == 1, f"expected one host logon SID, got {logon_sids!r}"
    mcp_calls: list[dict[str, object]] = []
    mcp_requests: list[dict[str, object]] = []
    mcp_status = {"success": True, "hub_online": True, "active_model": "test-safe-status"}
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
    mcp_repo_status = {"success": True, "branch": "master", "modified_count": 0}
    repository_root = r"C:\\opencode-test"
    mcp_repo_calls: list[str] = []
    mcp_goal_calls: list[tuple[dict[str, object], str, str]] = []
    goal_task_client_calls: list[tuple[str, str, str]] = []
    goal_task_client_started: list[bool] = []
    goal_task_client_closed: list[bool] = []
    goal_task_post_calls: list[tuple[str, dict[str, object], float, str]] = []
    bound_goal_task = {
        "task_id": "task-safe",
        "owner": "opencode-local",
        "repo_root": repository_root,
        "status": "planned",
        "context": {"session_id": "ses_appcontainer_test"},
        "contract": {"goal": "safe managed task", "acceptance_criteria": ["inspect safely"]},
        "checkpoint": {"state_data": {"_agent_task_scope": {"version": 2, "repo_root": repository_root}}},
    }

    class NoAutostartHubClient:
        def __init__(self, *, auto_start):
            goal_task_client_started.append(auto_start)
            assert auto_start is False
            self.agent = ""
            self.max_request_timeout = 30

        def coord(self, *, action, root, task_id, **kwargs):
            goal_task_client_calls.append((action, root, task_id))
            assert self.agent == "opencode-local"
            assert kwargs["response_budget_tokens"] == 3072
            if action == "task_create":
                assert kwargs["context"] == {"session_id": "ses_appcontainer_test"}
                assert kwargs["contract"] == {
                    "goal": "safe managed task", "acceptance_criteria": ["inspect safely"],
                }
            elif action == "task_checkpoint":
                assert kwargs["checkpoint"]["phase"] == "pipe checkpoint"
            elif action == "task_resume":
                bound_goal_task["status"] = "active"
            elif action == "task_transition":
                assert kwargs["status"] == "cancelled"
                assert kwargs["expected_binding"] == {
                    "goal": "safe managed task", "session_id": "ses_appcontainer_test",
                }
                bound_goal_task["status"] = "cancelled"
            elif action == "task_complete":
                return {"success": False, "error": "verification receipt required"}
            elif action != "task_get":
                raise AssertionError(f"unexpected Hub task action: {action}")
            return {"success": True, "task": copy.deepcopy(bound_goal_task)}

        def post(self, path, payload, *, timeout, request_id):
            goal_task_post_calls.append((path, payload, timeout, request_id))
            return {"success": True, "receipt": {"passed": True, "source": "test double"}}

        def close(self):
            goal_task_client_closed.append(True)

    monkeypatch.setattr(hub_client, "HubClient", NoAutostartHubClient)
    goal_task_result = {"success": True, "task": bound_goal_task}
    expected_goal_task = json.dumps(goal_task_result, separators=(",", ":"))
<<<<<<< HEAD
    if client_kind == "node-mcp":
        dispatch_original = broker.dispatch_managed_mcp_request

        def record_mcp_request(
            payload, status_handler, *, session_state=None,
            repo_status_handler=None, goal_task_handler=None, repository_root=None,
        ):
            mcp_requests.append(payload)
            return dispatch_original(
                payload, status_handler, session_state=session_state,
                repo_status_handler=repo_status_handler, goal_task_handler=goal_task_handler,
                repository_root=repository_root,
            )

        monkeypatch.setattr(broker, "dispatch_managed_mcp_request", record_mcp_request)

    def call_goal_task(arguments, session, root):
        mcp_goal_calls.append((arguments, session, root))
        return broker._call_local_ai_goal_task(arguments, session, root)

=======
=======
>>>>>>> codex/pr9-v4-completion
    if client_kind == "node-mcp":
        dispatch_original = broker.dispatch_managed_mcp_request

        def record_mcp_request(
            payload, status_handler, *, session_state=None,
            repo_status_handler=None, goal_task_handler=None, repository_root=None,
        ):
            mcp_requests.append(payload)
            return dispatch_original(
                payload, status_handler, session_state=session_state,
                repo_status_handler=repo_status_handler, goal_task_handler=goal_task_handler,
                repository_root=repository_root,
            )

        monkeypatch.setattr(broker, "dispatch_managed_mcp_request", record_mcp_request)
<<<<<<< HEAD
>>>>>>> origin/feat/git-change-intelligence
=======

    def call_goal_task(arguments, session, root):
        mcp_goal_calls.append((arguments, session, root))
        return broker._call_local_ai_goal_task(arguments, session, root)

>>>>>>> codex/pr9-v4-completion
    listener = broker.WindowsOpenCodePipeListener(
        session_id=session_id,
        appcontainer_sid=sid_text.value,
        windows_session_id=windows_session_id,
        secret=secret,
        hub_port=hub.server_port,
        io_timeout=15,
        mcp_status_handler=(lambda args: mcp_calls.append(args) or mcp_status) if client_kind == "node-mcp" else None,
<<<<<<< HEAD
<<<<<<< HEAD
=======
>>>>>>> codex/pr9-v4-completion
        repository_root=repository_root if client_kind == "node-mcp" else None,
        mcp_repo_status_handler=(lambda root: mcp_repo_calls.append(root) or mcp_repo_status)
        if client_kind == "node-mcp" else None,
        mcp_goal_task_handler=call_goal_task
        if client_kind == "node-mcp" else None,
<<<<<<< HEAD
=======
>>>>>>> origin/feat/git-change-intelligence
=======
>>>>>>> codex/pr9-v4-completion
    )
    if client_kind == "powershell-createfile":
        listener.pipe_name = rf"\\.\pipe\LOCAL\lah-opencode-{session_id}"

    pipe_thread = None
    dotnet_server = None
    if client_kind not in dotnet_cases:
        def serve():
            try:
                if client_kind == "node-mcp":
                    listener.serve_forever()
                else:
                    listener.serve_once()
                outcome["returned"] = True
            except Exception as exc:
                outcome["error"] = exc

        pipe_thread = threading.Thread(target=serve, daemon=True)
        pipe_thread.start()
    else:
        powershell = shutil.which("powershell")
        assert powershell
        server_local, _client_local = dotnet_cases[client_kind]
        server_name = ("LOCAL\\" if server_local else "") + f"lah-opencode-{session_id}"
        dotnet_server = subprocess.Popen(
            [powershell, *_powershell_pipe_server(server_name, sid_text.value)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    client_script = _client_js(
        f"lah-opencode-{session_id}", secret,
        request_target="/api/chat/completions", ack=6, host_port=hub.server_port,
    )
    if client_kind == "node-mcp":
<<<<<<< HEAD
<<<<<<< HEAD
        client_script = _managed_mcp_client_js(
            f"lah-opencode-{session_id}", secret, mcp_status, mcp_repo_status, repository_root, goal_task_result
        )
=======
        client_script = _managed_mcp_client_js(f"lah-opencode-{session_id}", secret, mcp_status)
>>>>>>> origin/feat/git-change-intelligence
=======
        client_script = _managed_mcp_client_js(
            f"lah-opencode-{session_id}", secret, mcp_status, mcp_repo_status, repository_root, goal_task_result
        )
>>>>>>> codex/pr9-v4-completion
    try:
        if client_kind in dotnet_cases:
            assert dotnet_server is not None and dotnet_server.stdout is not None
            ready: dict[str, str] = {}
            ready_thread = threading.Thread(
                target=lambda: ready.setdefault("line", dotnet_server.stdout.readline()), daemon=True
            )
            ready_thread.start()
            ready_thread.join(timeout=10)
            assert ready == {"line": "READY\n"}, f".NET pipe server failed to start: {ready}"
        else:
            assert listener.pipe_ready.wait(timeout=5), f"pipe listener did not become ready: {outcome}"
        if client_kind in {"node", "node-mcp"}:
            application = shutil.which("node")
            assert application
            arguments = ["-e", client_script]
        elif client_kind == "powershell-createfile":
            application = shutil.which("powershell")
            assert application
            arguments = _powershell_createfile_probe(listener.pipe_name)
        elif client_kind in {"powershell-container", "powershell-host", *dotnet_cases}:
            application = shutil.which("powershell")
            assert application
            payload = bytes(32) if client_kind in {"powershell-host", "powershell-container", *dotnet_cases} else b""
            local_namespace = dotnet_cases.get(client_kind, (False, False))[1]
            arguments = _powershell_pipe_open(
                f"lah-opencode-{session_id}", payload, local_namespace=local_namespace
            )
        if client_kind == "fromapp-plain-pipe":
            application = shutil.which("powershell")
            assert application
            arguments = _powershell_createfile_from_app_probe(
                rf"\\.\pipe\lah-opencode-{session_id}", bytes(32)
            )
        if client_kind == "powershell-host":
            result = subprocess.run([application, *arguments], timeout=10, check=False)
            exit_code = result.returncode
        elif client_kind in dotnet_cases:
            exit_code = _launch_appcontainer_process(
                application, arguments, app_sid, sid_text.value,
                windows_session_id, logon_sids[0],
            )
            assert dotnet_server is not None
            if exit_code != 0:
                dotnet_server.terminate()
            server_stdout, server_stderr = dotnet_server.communicate(timeout=10)
        else:
            exit_code = _launch_appcontainer_process(
                application, arguments, app_sid, sid_text.value,
                windows_session_id, logon_sids[0],
            )
        if client_kind == "node-mcp":
            listener.stop()
        if pipe_thread is not None:
            pipe_thread.join(timeout=20)
            assert not pipe_thread.is_alive(), "host pipe listener did not finish"
        if client_kind in dotnet_cases:
            if client_kind == "fromapp-plain-pipe":
                assert exit_code == 0, f"CreateFileFromAppW exit {exit_code}; server={server_stdout!r} {server_stderr!r}"
                assert dotnet_server is not None and dotnet_server.returncode == 0
                assert "RECEIVED=32" in server_stdout
                return
            if exit_code != 0:
                assert dotnet_server is not None and dotnet_server.returncode != 0
                assert "RECEIVED=32" not in server_stdout
                assert not observed
                return
            assert dotnet_server is not None and dotnet_server.returncode == 0
            assert "RECEIVED=32" in server_stdout
            return
        if client_kind == "powershell-host":
            assert exit_code == 0, f"full-trust .NET pipe client exit {exit_code}; listener={outcome}"
            assert isinstance(outcome.get("error"), PermissionError), outcome
            assert not observed
            return
        if client_kind == "powershell-container":
            assert exit_code == 0, f"AppContainer .NET client could not open the unqualified pipe; listener={outcome}"
            assert isinstance(outcome.get("error"), PermissionError), outcome
            assert not observed
            return
        if client_kind == "powershell-createfile":
            probe_error_path = os.path.join(
                os.environ["LOCALAPPDATA"], "Packages", profile, "AC", "Temp",
                "opencode-createfile-error.txt",
            )
            probe_error = ""
            if os.path.exists(probe_error_path):
                with open(probe_error_path, encoding="utf-8") as error_file:
                    probe_error = error_file.read()
            assert exit_code == 2, (
                f"Win32 CreateFileW error {exit_code}; probe={probe_error!r}; listener={outcome}"
            )
            assert isinstance(outcome.get("error"), TimeoutError), outcome
            assert not observed
            return
        assert exit_code == 0, f"AppContainer client stage exit {exit_code}; listener={outcome}; Hub={observed}; MCP={mcp_requests}"
        assert outcome == {"returned": True}
        if client_kind == "node-mcp":
            assert observed == {}
            assert [request["method"] for request in mcp_requests] == [
<<<<<<< HEAD
<<<<<<< HEAD
                "initialize", "notifications/initialized", "tools/list", *(["tools/call"] * 9),
            ]
            assert mcp_calls == [{"detail": "brief", "response_profile": "minimal"}]
            assert mcp_requests[3]["params"]["_meta"] == {"ai.opencode/sessionID": "ses_appcontainer_test"}
            assert mcp_repo_calls == [repository_root]
            goal_calls = mcp_requests[5:]
            assert [request["params"]["arguments"]["action"] for request in goal_calls] == [
                "create", "get", "checkpoint", "resume", "verify", "complete", "cancel",
            ]
            assert all(request["params"]["_meta"] == {"ai.opencode/sessionID": "ses_appcontainer_test"}
                       for request in goal_calls)
            assert [call[0]["action"] for call in mcp_goal_calls] == [
                "create", "get", "checkpoint", "resume", "verify", "complete", "cancel",
            ]
            assert all(call[1:] == ("ses_appcontainer_test", repository_root) for call in mcp_goal_calls)
            assert goal_task_client_started == [False] * 7
            assert goal_task_client_calls == [
                ("task_create", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_checkpoint", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_resume", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_complete", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_transition", repository_root, "task-safe"),
            ]
            assert goal_task_client_closed == [True] * 7
            assert len(goal_task_post_calls) == 1
            verify_path, verify_payload, verify_timeout, verify_request_id = goal_task_post_calls[0]
            assert verify_path == "/api/agent-state/verification"
            assert verify_payload == {
                "action": "project_command", "root": repository_root, "task_id": "task-safe",
                "session_id": "ses_appcontainer_test", "alias": "safe-alias",
            }
            assert verify_timeout == 30.0
            assert len(verify_request_id) == 32 and all(char in "0123456789abcdef" for char in verify_request_id)
=======
                "initialize", "notifications/initialized", "tools/list", "tools/call",
            ]
            assert mcp_calls == [{"detail": "brief", "response_profile": "minimal"}]
>>>>>>> origin/feat/git-change-intelligence
=======
                "initialize", "notifications/initialized", "tools/list", *(["tools/call"] * 9),
            ]
            assert mcp_calls == [{"detail": "brief", "response_profile": "minimal"}]
            assert mcp_requests[3]["params"]["_meta"] == {"ai.opencode/sessionID": "ses_appcontainer_test"}
            assert mcp_repo_calls == [repository_root]
            goal_calls = mcp_requests[5:]
            assert [request["params"]["arguments"]["action"] for request in goal_calls] == [
                "create", "get", "checkpoint", "resume", "verify", "complete", "cancel",
            ]
            assert all(request["params"]["_meta"] == {"ai.opencode/sessionID": "ses_appcontainer_test"}
                       for request in goal_calls)
            assert [call[0]["action"] for call in mcp_goal_calls] == [
                "create", "get", "checkpoint", "resume", "verify", "complete", "cancel",
            ]
            assert all(call[1:] == ("ses_appcontainer_test", repository_root) for call in mcp_goal_calls)
            assert goal_task_client_started == [False] * 7
            assert goal_task_client_calls == [
                ("task_create", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_checkpoint", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_resume", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_complete", repository_root, "task-safe"),
                ("task_get", repository_root, "task-safe"),
                ("task_transition", repository_root, "task-safe"),
            ]
            assert goal_task_client_closed == [True] * 7
            assert len(goal_task_post_calls) == 1
            verify_path, verify_payload, verify_timeout, verify_request_id = goal_task_post_calls[0]
            assert verify_path == "/api/agent-state/verification"
            assert verify_payload == {
                "action": "project_command", "root": repository_root, "task_id": "task-safe",
                "session_id": "ses_appcontainer_test", "alias": "safe-alias",
            }
            assert verify_timeout == 30.0
            assert len(verify_request_id) == 32 and all(char in "0123456789abcdef" for char in verify_request_id)
>>>>>>> codex/pr9-v4-completion
        else:
            assert observed == {"path": "/api/chat/completions", "body": b"{}"}
    finally:
        if pipe_thread is not None:
            pipe_thread.join(timeout=20)
        if dotnet_server is not None and dotnet_server.poll() is None:
            dotnet_server.terminate()
            try:
                dotnet_server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                dotnet_server.kill()
                dotnet_server.wait(timeout=5)
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()
        if sid_text:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(sid_text, wintypes.HLOCAL))
        if app_sid:
            advapi32.FreeSid(app_sid)
        userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        userenv.DeleteAppContainerProfile.restype = ctypes.c_long
        userenv.DeleteAppContainerProfile(profile)


def test_appcontainer_workspace_junction_cannot_read_private_external_target():
    """A writable staged root must not grant access through a junction escape."""
    import win32api
    import win32security

    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    profile = "LAH-OC-WKSP-" + uuid.uuid4().hex
    app_sid = ctypes.c_void_p()
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    hr = userenv.CreateAppContainerProfile(profile, profile, "temporary workspace isolation test", None, 0, ctypes.byref(app_sid))
    assert hr >= 0, f"CreateAppContainerProfile HRESULT 0x{hr & 0xFFFFFFFF:08x}"
    sid_text = wintypes.LPWSTR()
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    assert advapi32.ConvertSidToStringSidW(app_sid, ctypes.byref(sid_text))

    current_token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    try:
        user_sid = win32security.GetTokenInformation(current_token, win32security.TokenUser)[0]
        session_id = win32security.GetTokenInformation(current_token, win32security.TokenSessionId)
        groups = win32security.GetTokenInformation(current_token, win32security.TokenGroups)
        logon_sids = [
            win32security.ConvertSidToStringSid(sid)
            for sid, attributes in groups
            if attributes & 0xC0000000 == 0xC0000000
        ]
    finally:
        win32api.CloseHandle(current_token)
    assert len(logon_sids) == 1, f"expected one host logon SID, got {logon_sids!r}"

    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-workspace-test-") as temp_root:
            root = Path(temp_root)
            stage = root / "workspace"
            external = Path(__file__).resolve().parents[1]
            stage.mkdir()

            dacl = win32security.ACL()
            inherit = win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE
            for sid in (user_sid, win32security.CreateWellKnownSid(win32security.WinLocalSystemSid, None),
                        win32security.ConvertStringSidToSid(sid_text.value)):
                dacl.AddAccessAllowedAceEx(
                        win32security.ACL_REVISION_DS, inherit, 0x1F01FF, sid,
                )
            win32security.SetNamedSecurityInfo(
                str(stage), win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, dacl, None,
            )
            (stage / "inside.txt").write_text("inside", encoding="utf-8")

            junction = stage / "escape"
            powershell = shutil.which("powershell")
            assert powershell, "Windows PowerShell executable not found"
            result = subprocess.run(
                [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                 f"New-Item -ItemType Junction -Path '{junction}' -Target '{external}' | Out-Null"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            assert result.returncode == 0 and junction.is_dir(), result.stderr or result.stdout

            escaped_file = junction / "docs" / "OPENCODE.md"
            script = (
                "$ErrorActionPreference='Stop';"
                f"try {{ [IO.Directory]::Move('{stage}', '{stage}-moved'); exit 40 }} catch {{ }};"
                f"if([IO.File]::ReadAllText('{stage / 'inside.txt'}') -ne 'inside'){{exit 41}};"
                "try { [void][IO.File]::ReadAllText('" + str(escaped_file) + "'); exit 42 } "
                "catch [System.UnauthorizedAccessException] { exit 0 } "
                "catch [System.IO.IOException] { exit 0 } "
                "catch [System.Security.SecurityException] { exit 0 } "
                "catch { exit 43 }"
            )
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", profile, "AC", "Temp"),
                "APPDATA": str(stage),
                "TEMP": str(stage),
                "TMP": str(stage),
                "PATH": os.path.dirname(powershell),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            exit_code = _launch_appcontainer_process(
                powershell,
                ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                 base64.b64encode(script.encode("utf-16le")).decode("ascii")],
                app_sid, sid_text.value, session_id, logon_sids[0], environment=environment,
            )
            assert exit_code == 0, f"AppContainer junction read probe exited {exit_code}"
    finally:
        if sid_text:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(sid_text, wintypes.HLOCAL))
        if app_sid:
            advapi32.FreeSid(app_sid)
        userenv.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
        userenv.DeleteAppContainerProfile.restype = ctypes.c_long
        userenv.DeleteAppContainerProfile(profile)


def test_production_appcontainer_process_uses_explicit_environment_and_job():
    """Exercise the production suspended launch primitive with a disposable child."""
    from local_ai_hub.opencode_appcontainer import (
        ManagedAppContainerProcessSession,
    )

    session = None
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-production-stage-") as temp_root:
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            (stage / "inside.txt").write_text("inside", encoding="utf-8")
            powershell = shutil.which("powershell")
            assert powershell
            external = Path(__file__).resolve().parents[1]
            junction = stage / "escape"
            result = subprocess.run(
                [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                 f"New-Item -ItemType Junction -Path '{junction}' -Target '{external}' | Out-Null"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            assert result.returncode == 0 and junction.is_dir(), result.stderr or result.stdout
            escaped_file = junction / "docs" / "OPENCODE.md"
            script = (
                "$ErrorActionPreference='Stop';"
                f"if([IO.File]::ReadAllText('{stage / 'inside.txt'}') -ne 'inside'){{exit 41}};"
                "try { [void][IO.File]::ReadAllText('" + str(escaped_file) + "'); exit 42 } "
                "catch [System.UnauthorizedAccessException] { exit 0 } "
                "catch [System.IO.IOException] { exit 0 } "
                "catch [System.Security.SecurityException] { exit 0 } "
                "catch { exit 43 }"
            )
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
                "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
                "PATH": os.path.dirname(powershell),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            session.launch(
                powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                    base64.b64encode(script.encode("utf-16le")).decode("ascii")],
                environment,
            )
            assert session.wait(15_000) == 0
            session.close()
            assert session.state == "closed"
    finally:
        if session is not None:
            session.close()


def test_managed_appcontainer_session_cancel_confirms_owned_job_empty():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    powershell = shutil.which("powershell")
    assert powershell
    session = None
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-cancel-stage-") as temp_root:
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
                "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
                "PATH": os.path.dirname(powershell),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            session.launch(powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "Start-Sleep -Seconds 30"], environment)
            time.sleep(0.2)
            session.cancel()
            assert session.state == "cancelled"
            session.close()
    finally:
        if session is not None:
            session.close()


def test_stage_acl_refuses_a_root_junction_without_touching_target():
    from local_ai_hub.opencode_appcontainer import grant_staged_workspace_access

    with tempfile.TemporaryDirectory(prefix="lah-opencode-stage-junction-") as temp_root:
        root = Path(temp_root)
        target = root / "target"
        target.mkdir()
        link = root / "workspace"
        powershell = shutil.which("powershell")
        assert powershell
        result = subprocess.run(
            [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
             f"New-Item -ItemType Junction -Path '{link}' -Target '{target}' | Out-Null"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        assert result.returncode == 0 and link.is_dir(), result.stderr or result.stdout
        with pytest.raises(ValueError, match="reparse point"):
            grant_staged_workspace_access(link, "S-1-15-2-123-456")


def test_managed_session_rejects_stage_path_replacement_before_launch():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    powershell = shutil.which("powershell")
    assert powershell
    with tempfile.TemporaryDirectory(prefix="lah-opencode-stage-swap-") as temp_root:
        root = Path(temp_root)
        target = root / "external"
        target.mkdir()
        sentinel = target / "opencode.json"
        sentinel.write_text("keep", encoding="utf-8")
        session = ManagedAppContainerProcessSession.create()
        stage = session.stage
        try:
            moved = root / "workspace-original"
            stage.rename(moved)
            result = subprocess.run(
                [powershell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                 f"New-Item -ItemType Junction -Path '{stage}' -Target '{target}' | Out-Null"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            assert result.returncode == 0 and stage.is_dir(), result.stderr or result.stdout
            with pytest.raises(RuntimeError, match="path changed"):
                session.launch(powershell, ["-NoProfile", "-Command", "exit 0"], {
                    "SystemRoot": os.environ["SystemRoot"],
                    "WINDIR": os.environ["WINDIR"],
                    "LOCALAPPDATA": os.environ["LOCALAPPDATA"],
                    "TEMP": str(stage), "TMP": str(stage), "PATH": os.path.dirname(powershell),
                })
        finally:
            session.close()
        assert sentinel.read_text(encoding="utf-8") == "keep"


def test_managed_session_stops_owned_pipe_listener_before_profile_cleanup():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    with tempfile.TemporaryDirectory(prefix="lah-opencode-listener-stage-") as temp_root:
        session = ManagedAppContainerProcessSession.create()
        try:
            session.start_pipe_listener(hub_port=1, io_timeout=5)
            assert session.pipe_thread is not None and session.pipe_thread.is_alive()
            assert session.pipe_listener.pipe_ready.is_set()
            worker = session.pipe_thread
            session.close()
            assert session.state == "closed"
            assert not worker.is_alive()
        finally:
            session.close()


def test_managed_session_close_invalidates_credentials_and_removes_stage():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    session = ManagedAppContainerProcessSession.create()
    stage = session.stage
    profile = session.profile
    session.start_pipe_listener(hub_port=1, hub_api_token="host-only-test-token")
    listener = session.pipe_listener
    assert listener is not None
    temporary_descriptor = stage / ("bridge-" + session.session_id + ".port")
    temporary_descriptor.write_text("12345", encoding="ascii")

    session.close()

    assert session.state == "closed"
    assert session.secret == b""
    assert listener.secret == b""
    assert listener.hub_api_token is None
    assert session.pipe_listener is None
    assert session.pipe_thread is None
    assert session.stage_handle is None
    assert session.job_handle == 0
    assert profile._closed
    assert not temporary_descriptor.exists()
    assert not stage.exists()


<<<<<<< HEAD
<<<<<<< HEAD
@pytest.mark.parametrize("managed_tool", ["repo", "status"])
def test_managed_launcher_runs_real_opencode_through_pipe_and_cleans_session(monkeypatch, managed_tool):
    import importlib.util
    from types import SimpleNamespace

    if managed_tool == "status" and os.environ.get("LOCAL_AI_HUB_OPENCODE_LIVE_STATUS") != "1":
        pytest.skip("set LOCAL_AI_HUB_OPENCODE_LIVE_STATUS=1 for the bounded live Hub status GET")

    observed: dict[str, object] = {"requests": [], "repo_roots": []}

    actual_repo_status = broker._call_local_ai_repo_status
    def track_actual_repo_status(root):
        observed["repo_roots"].append(root)
        observed.setdefault("actual_repo_roots", []).append(root)
        result = actual_repo_status(root)
        observed["actual_repo_result"] = result
        return result

    monkeypatch.setattr(broker, "_call_local_ai_repo_status", track_actual_repo_status)
=======
def test_managed_launcher_runs_real_opencode_through_pipe_and_cleans_session(monkeypatch):
    import importlib.util
    from types import SimpleNamespace

=======
def test_managed_launcher_runs_real_opencode_through_pipe_and_cleans_session(monkeypatch):
    import importlib.util
    from types import SimpleNamespace

>>>>>>> codex/pr9-v4-completion
    observed: dict[str, object] = {"requests": [], "repo_roots": []}

    def fake_repo_status(root):
        observed["repo_roots"].append(root)
        return {"success": True, "root": root, "branch": "mcp-e2e", "is_git": True}
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion

    real_listener = broker.WindowsOpenCodePipeListener

    def test_listener(**kwargs):
<<<<<<< HEAD
<<<<<<< HEAD
        if managed_tool == "repo":
            kwargs["mcp_repo_status_handler"] = track_actual_repo_status
=======
        kwargs["mcp_repo_status_handler"] = fake_repo_status
>>>>>>> origin/feat/native-desktop-hub
=======
        kwargs["mcp_repo_status_handler"] = fake_repo_status
>>>>>>> codex/pr9-v4-completion
        listener = real_listener(**kwargs)
        serve_once = listener.serve_once
        def track_pipe_instance():
            observed["pipe_instance_attempts"] = int(observed.get("pipe_instance_attempts", 0)) + 1
            try:
                return serve_once()
            except BaseException as exc:
                observed.setdefault("pipe_errors", []).append(f"{type(exc).__name__}: {exc}")
                raise
        listener.serve_once = track_pipe_instance
        observed["pipe_listener"] = listener
        return listener

<<<<<<< HEAD
<<<<<<< HEAD
    # Both read-only Hub calls use the live endpoint without starting the service.
    monkeypatch.setattr(broker, "WindowsOpenCodePipeListener", test_listener)

    status_client = None
    if managed_tool in {"repo", "status"}:
        from local_ai_hub.client import HubClient

        status_client = HubClient(
            config_path=str(Path.home() / ".local-ai-hub" / "config.toml"),
            auto_start=False,
        )
        assert status_client.auto_start is False
        services_module = next((
            module for name, module in sys.modules.items()
            if name.startswith("local_ai_hub._mcp_server_") and module is not None
        ), None)
        if services_module is None:
            from local_ai_hub import mcp_server as services_module
        monkeypatch.setattr(services_module, "CLIENT", status_client)
=======
    # Exercise the real repo MCP handler while keeping its Hub HTTP client offline.
    monkeypatch.setattr(broker, "WindowsOpenCodePipeListener", test_listener)
>>>>>>> origin/feat/native-desktop-hub
=======
    # Exercise the real repo MCP handler while keeping its Hub HTTP client offline.
    monkeypatch.setattr(broker, "WindowsOpenCodePipeListener", test_listener)
>>>>>>> codex/pr9-v4-completion

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["request_count"] = int(observed.get("request_count", 0)) + 1
            observed["path"] = self.path
            body = self.rfile.read(int(self.headers["Content-Length"]))
            request = json.loads(body)
            observed["requests"].append(request)
            observed["model"] = request.get("model")
            observed["stream"] = request.get("stream") is True
            if request.get("stream") is True:
                tool_names = {
                    item.get("function", {}).get("name")
                    for item in request.get("tools", []) if isinstance(item, dict)
                }
                tool_result_seen = any(message.get("role") == "tool" for message in request.get("messages", []))
                title_request = any(
                    message.get("role") == "system" and "You name conversations" in str(message.get("content", ""))
                    for message in request.get("messages", [])
                )
<<<<<<< HEAD
<<<<<<< HEAD
                if managed_tool == "repo" and "local_ai_repo" in tool_names and not observed.get("repo_tool_requested"):
                    observed["repo_tool_requested"] = True
=======
                if "local_ai_repo" in tool_names and not tool_result_seen:
>>>>>>> origin/feat/native-desktop-hub
=======
                if "local_ai_repo" in tool_names and not tool_result_seen:
>>>>>>> codex/pr9-v4-completion
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                          "model":request.get("model"),"choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_repo_status","type":"function","function":{"name":"local_ai_repo","arguments":"{\"action\":\"git_status\"}"}}]},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":request.get("model"),"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]},
                    ]
<<<<<<< HEAD
<<<<<<< HEAD
                elif managed_tool == "status" and "local_ai_status" in tool_names and not tool_result_seen:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                          "model":request.get("model"),"choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_local_status","type":"function","function":{"name":"local_ai_status","arguments":"{\"detail\":\"brief\"}"}}]},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":request.get("model"),"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]},
                    ]
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
                else:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":request.get("model"),"choices":[{"index":0,"delta":{"role":"assistant","content":"Local AI repo status" if title_request else "managed tool ok"},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":request.get("model"),"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]},
                    ]
                chunks.append(
                    {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                     "model":request.get("model"),"choices":[],"usage":{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3}}
                )
                response = b"".join(
                    b"data: " + json.dumps(chunk, separators=(",", ":")).encode("utf-8") + b"\n\n"
                    for chunk in chunks
                ) + b"data: [DONE]\n\n"
                content_type = "text/event-stream; charset=utf-8"
            else:
                response = (
                b'{"id":"chatcmpl-test","object":"chat.completion","created":0,'
                b'"model":"' + str(request.get("model", "")).encode("utf-8") + b'","choices":[{"index":0,"message":'
                b'{"role":"assistant","content":"managed tool ok"},"finish_reason":"stop"}]}'
                )
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
            observed["response_sent_count"] = int(observed.get("response_sent_count", 0)) + 1

        def log_message(self, *_args):
            pass

    hub = HTTPServer(("127.0.0.1", 0), Handler)
    hub_thread = threading.Thread(target=hub.serve_forever, daemon=True)
    hub_thread.start()
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-managed-roundtrip-") as temp_root:
            project_root = Path(temp_root) / "authorized-project"
            project_root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            if managed_tool == "repo":
                subprocess.run(
                    ["git", "init", "--initial-branch=mcp-e2e", str(project_root)],
                    check=True,
                    capture_output=True,
                    text=True,
=======
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            session.start_pipe_listener(
                hub_port=hub.server_port, repository_root=str(project_root.resolve()), io_timeout=10,
            )
            node = shutil.which("node")
            assert node
            bridge_source = Path(__file__).resolve().parents[1] / "tools" / "opencode_pipe_client.cjs"
            bridge_copy = stage / "opencode_pipe_client.cjs"
            shutil.copy2(bridge_source, bridge_copy)
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
                "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
                "HOME": str(stage), "USERPROFILE": str(stage),
                "PATH": os.path.dirname(node),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            appcontainer_entry = (
                "const fs=require('node:fs'),Module=require('node:module');"
                "const file=process.argv[1],bridge=new Module(file);"
                "bridge.filename=file;bridge.paths=module.paths;"
                "bridge._compile(fs.readFileSync(file,'utf8'),file);bridge.exports.runCli();"
            )
            bridge_pid = session.launch_bridge(node, ["-e", appcontainer_entry, str(bridge_copy)], environment)
            bridge_port = session.wait_bridge_port()
            client_script = f"""
const net=require('node:net');
const client=net.connect({bridge_port},'127.0.0.1');
const chunks=[];
const timer=setTimeout(()=>process.exit(90),8000);
client.on('data',data=>chunks.push(data));
client.on('end',()=>{{
  const response=Buffer.concat(chunks).toString('ascii');
  if(!response.startsWith('HTTP/1.1 200 OK\\r\\n') || !response.includes('managed ok')) process.exit(91);
  clearTimeout(timer); process.exit(0);
}});
client.on('error',()=>process.exit(92));
client.write('POST /api/chat/completions HTTP/1.1\\r\\nHost: ignored.invalid\\r\\nContent-Type: application/json\\r\\nContent-Length: 2\\r\\n\\r\\n{{}}');
"""
            client_pid = session.launch(node, ["-e", client_script], environment)
            assert session.wait_child(client_pid, 15_000) == 0, (
                f"request child failed; listener={session.pipe_error}; Hub={observed}"
            )
            assert bridge_pid in [child.pid for child in session.processes]
            assert observed["path"] == "/api/chat/completions"
            assert json.loads(observed["body"]) == {"root": str(project_root.resolve())}
            assert observed["response_sent"] is True

<<<<<<< HEAD
            opencode = shutil.which("opencode") or str(
                Path(os.environ["LOCALAPPDATA"])
                / "Programs"
                / "OpenCode-LocalAIHub"
                / "2.2.5"
                / "opencode.exe"
=======
=======
>>>>>>> codex/pr9-v4-completion
            opencode = shutil.which("opencode") or (
                Path.home() / "AppData/Local/Programs/OpenCode-LocalAIHub/2.2.5/opencode.exe"
>>>>>>> origin/feat/verified-execution-engine
            )
            assert opencode and os.path.isfile(opencode), "OpenCode 2.2.5 executable is unavailable"
<<<<<<< HEAD
            staged_opencode = stage / "opencode.exe"
            shutil.copy2(opencode, staged_opencode)
            config_path = stage / "opencode.json"
            config_path.write_text(json.dumps({
                "providers": {
                    "local-ai-hub": {
                        "name": "Local AI Hub",
                        "package": "@opencode/ai/providers/openai-compatible",
                        "settings": {"baseURL": f"http://127.0.0.1:{bridge_port}/api"},
                        "headers": {"X-LocalAI-Agent": "opencode"},
                        "models": {"auto": {
                            "name": "Local AI Hub Auto",
                            "modelID": "auto",
                            "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                            "limit": {"context": 32768, "output": 1024},
                        }},
                    },
                },
                "model": "local-ai-hub/auto",
            }), encoding="utf-8")
            opencode_environment = {
                **environment,
                "OPENCODE_CONFIG": str(config_path),
                "OPENCODE_DISABLE_AUTOUPDATE": "1",
                "OPENCODE_DISABLE_TELEMETRY": "1",
                "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
                "OPENCODE_DISABLE_MODELS_FETCH": "1",
                "XDG_CONFIG_HOME": str(stage / "xdg-config"),
                "XDG_DATA_HOME": str(stage / "xdg-data"),
                "XDG_CACHE_HOME": str(stage / "xdg-cache"),
                "XDG_STATE_HOME": str(stage / "xdg-state"),
                "TMPDIR": str(stage / "tmpdir"),
            }
            debug_paths_pid = session.launch(str(staged_opencode), ["debug", "paths"], opencode_environment)
            assert session.wait_child(debug_paths_pid, 10_000) == 0
            observed.clear()
            opencode_pid = session.launch(str(staged_opencode), [
                "--print-logs", "--log-level", "error", "run", "--standalone",
                "--model", "local-ai-hub/auto", "--format", "json",
                "respond with exactly managed ok",
            ], opencode_environment)
            try:
                opencode_exit = session.wait_child(opencode_pid, 15_000)
            except TimeoutError:
                request = json.loads(observed["body"])
                prompt_present = any(
                    "respond with exactly managed ok" in str(message.get("content"))
                    for message in request["messages"]
>>>>>>> origin/feat/git-change-intelligence
                )
=======
>>>>>>> origin/feat/native-desktop-hub
            opencode = shutil.which("opencode") or (
                str(Path.home() / "AppData" / "Local" / "Programs" / "OpenCode-LocalAIHub"
                    / "2.2.5" / "opencode.exe")
            )
<<<<<<< HEAD
            assert opencode and os.path.isfile(opencode), "OpenCode 2.2.5 executable is unavailable"
=======
            if not opencode or not os.path.isfile(opencode):
                pytest.skip("OpenCode 2.2.5 executable is not installed")
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
            script = Path(__file__).resolve().parents[1] / "tools" / "opencode_local.py"
            spec = importlib.util.spec_from_file_location("opencode_local_acceptance", script)
            launcher = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(launcher)
<<<<<<< HEAD
<<<<<<< HEAD
            prompt = (
                "call local_ai_repo git_status, then report its branch"
                if managed_tool == "repo"
                else "call local_ai_status briefly, then report Hub readiness"
            )
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
            args = SimpleNamespace(
                model="auto",
                project=project_root,
                executable=Path(opencode),
                timeout_seconds=45,
                hub_port=hub.server_port,
                config=None,
                opencode_args=[
                    "--print-logs", "--log-level", "error", "run", "--standalone",
<<<<<<< HEAD
<<<<<<< HEAD
                    "--format", "json", prompt,
=======
                    "--format", "json", "call local_ai_repo git_status, then report its branch",
>>>>>>> origin/feat/native-desktop-hub
=======
                    "--format", "json", "call local_ai_repo git_status, then report its branch",
>>>>>>> codex/pr9-v4-completion
                ],
            )
            # Exercise the isolated mechanics without opening the public launcher gate.
            launcher_exit = launcher._run_managed_after_acceptance(args)
            requests = observed["requests"]
            request_summary = [
                {
                    "tools": sorted(
                        tool.get("function", {}).get("name", "")
                        for tool in request.get("tools", []) if isinstance(tool, dict)
                    ),
                    "message_roles": [message.get("role") for message in request.get("messages", [])],
                    "tool_calls": [
                        call.get("function", {}).get("name")
                        for message in request.get("messages", [])
                        for call in message.get("tool_calls", []) if isinstance(call, dict)
                    ],
                }
                for request in requests
            ]
            assert launcher_exit == 0, (
                f"launcher exit={launcher_exit}; requests={request_summary}; "
                f"repo_roots={observed['repo_roots']}; sent={observed.get('response_sent_count')}; "
                f"pipe_error={getattr(observed.get('pipe_listener'), '_serve_error', None)!r}; "
                f"pipe_instance_attempts={observed.get('pipe_instance_attempts')}; "
                f"pipe_errors={observed.get('pipe_errors', [])}"
            )
<<<<<<< HEAD
<<<<<<< HEAD
            assert not any((project_root / path).exists() for path in (
                "opencode.json", "opencode.exe", "opencode_pipe_client.cjs", "plugins",
            )), "managed runtime files or pipe secret leaked into the project workspace"
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
            first_request = requests[0]
            assert observed["path"] == "/api/chat/completions"
            assert first_request["model"] == "auto"
            assert first_request.get("root") == str(project_root.resolve())
            assert any(
                tool.get("function", {}).get("name") == "local_ai_repo"
                for request in requests for tool in request.get("tools", [])
            ), f"local_ai_repo tool was not advertised in model requests: {requests}"
<<<<<<< HEAD
<<<<<<< HEAD
=======
            assert observed["repo_roots"] == [str(project_root.resolve())]
>>>>>>> origin/feat/native-desktop-hub
=======
            assert observed["repo_roots"] == [str(project_root.resolve())]
>>>>>>> codex/pr9-v4-completion
            tool_messages = [
                message for request in requests for message in request.get("messages", [])
                if message.get("role") == "tool"
            ]
            assert len(tool_messages) == 1
<<<<<<< HEAD
<<<<<<< HEAD
            if managed_tool == "repo":
                assert observed["repo_roots"] == [str(project_root.resolve())]
                assert observed["actual_repo_roots"] == [str(project_root.resolve())]
                assert "mcp-e2e" in str(tool_messages[0].get("content", ""))
                assert any("call local_ai_repo git_status" in str(message.get("content"))
                           for message in first_request["messages"])
            else:
                status_envelope = json.loads(tool_messages[0]["content"])
                status_payload = json.loads(status_envelope["content"][0]["text"])
                assert status_payload.get("success") is True, status_payload
                assert status_payload["hub_online"] is True
                assert status_payload["gpu_admission_state"] in {
                    "available", "external_reservation", "background_lease",
                    "preparing_model", "inference_active", "outcome_unknown", "unknown",
                }
                assert status_payload["vram_pressure"] in {"nominal", "moderate", "high", "critical", "unknown"}
                assert any("call local_ai_status briefly" in str(message.get("content"))
                           for message in first_request["messages"])
=======
            assert "mcp-e2e" in str(tool_messages[0].get("content", ""))
            assert any("call local_ai_repo git_status" in str(message.get("content"))
                       for message in first_request["messages"])
>>>>>>> origin/feat/native-desktop-hub
=======
            assert "mcp-e2e" in str(tool_messages[0].get("content", ""))
            assert any("call local_ai_repo git_status" in str(message.get("content"))
                       for message in first_request["messages"])
>>>>>>> codex/pr9-v4-completion
            assert int(observed.get("request_count", 0)) >= 2
            assert observed.get("response_sent_count") == observed.get("request_count")
            assert observed.get("model") == "auto"
            assert observed.get("stream") is True
    finally:
<<<<<<< HEAD
<<<<<<< HEAD
        if status_client is not None:
            status_client.close()
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()


def test_managed_bridge_and_open_code_children_share_one_job_without_secret_inheritance():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    powershell = shutil.which("powershell")
    assert node and powershell
    session = ManagedAppContainerProcessSession.create()
    try:
        session.start_pipe_listener(hub_port=1, io_timeout=5)
        common_environment = {
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
            "APPDATA": str(session.stage), "TEMP": str(session.stage), "TMP": str(session.stage),
            "PATH": os.path.dirname(node),
        }
        os.makedirs(common_environment["LOCALAPPDATA"], exist_ok=True)
        bridge_pid = session.launch_bridge(node, ["-e", "setInterval(()=>{},1000)"], common_environment)
        app_environment = {**common_environment, "PATH": os.path.dirname(powershell)}
        env_probe = session.stage / "open-code-env.txt"
        check_secret = (
            "$present=Test-Path Env:LOCAL_AI_PIPE_SECRET;"
            f"[IO.File]::WriteAllText('{env_probe}',[string]$present);"
            "Start-Sleep -Seconds 30"
        )
        opencode_pid = session.launch(
            powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", check_secret],
            app_environment,
        )
        assert bridge_pid != opencode_pid
        assert len(session.processes) == 2
        assert session.processes[0].job_handle == session.processes[1].job_handle == session.job_handle
        assert all(not child.owns_job for child in session.processes)
        deadline = time.monotonic() + 15
        while not env_probe.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert env_probe.read_text(encoding="utf-8") == "False"
        session.cancel()
        assert session.state == "cancelled" and not session.processes
    finally:
        session.close()


def test_managed_workspace_copyback_waits_for_bridge_and_excludes_runtime_files(tmp_path):
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    powershell = shutil.which("powershell")
    assert node and powershell
    project = tmp_path / "project"
    project.mkdir()
    session = ManagedAppContainerProcessSession.create(project)
    try:
        session.start_pipe_listener(hub_port=1, io_timeout=5)
        environment = {
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": os.path.join(
                os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"
            ),
            "APPDATA": str(session.stage), "TEMP": str(session.stage), "TMP": str(session.stage),
            "PATH": os.path.dirname(node),
        }
        os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
        session.launch_bridge(node, ["-e", "setInterval(()=>{},1000)"], environment)
        (session.stage / "opencode.json").write_text(
            '{"LOCAL_AI_PIPE_SECRET":"test-secret"}', encoding="utf-8"
        )
        script = "[IO.File]::WriteAllText('created.txt','from-opencode')"
        pid = session.launch(
            powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], environment
        )

        assert session.wait_child(pid, 10_000) == 0

        assert (project / "created.txt").read_text(encoding="utf-8") == "from-opencode"
        assert not (project / "opencode.json").exists()
        assert session.workspace_transfer_result.applied == ("created.txt",)
        assert session.workspace_transfer_result.conflicts == ()
        assert session.processes == []
    finally:
        session.close()


def test_managed_workspace_conflict_preserves_recovery_and_fails_closed(tmp_path):
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    powershell = shutil.which("powershell")
    assert node and powershell
    project = tmp_path / "project"
    project.mkdir()
    source_file = project / "existing.txt"
    source_file.write_text("baseline", encoding="utf-8")
    session = ManagedAppContainerProcessSession.create(project)
    recovery_stage = session.stage
    try:
        session.start_pipe_listener(hub_port=1, io_timeout=5)
        environment = {
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": os.path.join(
                os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"
            ),
            "APPDATA": str(session.stage), "TEMP": str(session.stage), "TMP": str(session.stage),
            "PATH": os.path.dirname(node),
        }
        os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
        session.launch_bridge(node, ["-e", "setInterval(()=>{},1000)"], environment)
        workspace = session.workspace_snapshot.staging_root
        ready = workspace / "ready.txt"
        script = (
            "[IO.File]::WriteAllText('existing.txt','opencode'); "
            "[IO.File]::WriteAllText('ready.txt','ready'); Start-Sleep -Seconds 3"
        )
        pid = session.launch(
            powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], environment
        )
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), "AppContainer did not write the staged readiness marker"
        source_file.write_text("user-edit", encoding="utf-8")

        assert session.wait_child(pid, 10_000) == 0

        assert session.workspace_transfer_result.conflicts == ("existing.txt",)
        assert source_file.read_text(encoding="utf-8") == "user-edit"
        assert (workspace / "existing.txt").read_text(encoding="utf-8") == "opencode"
        assert session.state == "workspace_conflict"
        session.close()
        assert session.state == "recovery_required"
        assert recovery_stage.is_dir()
        assert not (recovery_stage / "opencode.json").exists()
        assert not session.secret
        assert session.pipe_listener is None
        assert session.processes == []
        assert session.job_handle == 0
        assert session.stage_handle is None
    finally:
        if session.state == "running":
            session.cancel()
        if session.state == "recovery_required":
            shutil.rmtree(recovery_stage, ignore_errors=False)
            session.profile.close()
        else:
            session.close()
