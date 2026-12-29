"""Real Windows AppContainer pipe transaction tests; never call a model."""

from __future__ import annotations

import ctypes
import copy
import asyncio
import base64
import json
import os
import re
import shutil
import sys
import subprocess
import socket
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack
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
    method: str = "POST", expected_body: str = '{"answer":"ok"}',
) -> str:
    if isinstance(host_port, bool) or not isinstance(host_port, int) or not 1 <= host_port <= 65535:
        raise ValueError("host_port must be a valid TCP port")
    path = json.dumps(r"\\.\pipe" + "\\" + pipe_basename)
    key = json.dumps(secret.hex())
    host_endpoint = json.dumps({"host": "127.0.0.1", "port": host_port})
    if method == "GET":
        request_text = f"GET {request_target} HTTP/1.1\r\nHost: attacker.invalid\r\n\r\n"
    elif method == "POST":
        request_text = f"POST {request_target} HTTP/1.1\r\nHost: attacker.invalid\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{{}}"
    else:
        raise ValueError("unsupported pipe client method")
    request = json.dumps(request_text)
    expected_body_json = json.dumps(expected_body)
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
socket.on('connect', () => {{ socket.write(Buffer.concat([Buffer.from({key}, 'hex'), Buffer.from({request}, 'ascii')])); }});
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
      if (!response.startsWith('HTTP/1.1 200 OK\\r\\n') || !response.endsWith({expected_body_json})) process.exit(238);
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


def _run_named_pipe_transport_behavior(client_kind: str, *, status_get: bool = False):
    request_target = "/api/live/status?light=1" if status_get else "/api/chat/completions"
    expected_body = '{"status":"ok"}' if status_get else '{"answer":"ok"}'
    hub_api_token = "test-host-held-token" if status_get else None
    observed: dict[str, object] = {}

    class Handler(BaseHTTPRequestHandler):
        def _respond(self, response):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def do_POST(self):
            observed["path"] = self.path
            observed["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self._respond(json.dumps({"answer": "ok"}, separators=(",", ":")).encode())

        def do_GET(self):
            observed["path"] = self.path
            observed["body"] = b""
            observed["agent"] = self.headers.get("X-LocalAI-Agent")
            observed["authorization"] = self.headers.get("Authorization")
            self._respond(json.dumps({"status": "ok"}, separators=(",", ":")).encode())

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
    listener = broker.WindowsOpenCodePipeListener(
        session_id=session_id,
        appcontainer_sid=sid_text.value,
        windows_session_id=windows_session_id,
        secret=secret,
        hub_port=hub.server_port,
        hub_api_token=hub_api_token,
        io_timeout=15,
    )
    if client_kind == "powershell-createfile":
        listener.pipe_name = rf"\\.\pipe\LOCAL\lah-opencode-{session_id}"

    pipe_thread = None
    dotnet_server = None
    if client_kind not in dotnet_cases:
        def serve():
            try:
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
        request_target=request_target, ack=6, host_port=hub.server_port,
        method="GET" if status_get else "POST", expected_body=expected_body,
    )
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
        if client_kind == "node":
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
        assert exit_code == 0, f"AppContainer client stage exit {exit_code}; listener={outcome}; Hub={observed}"
        assert outcome == {"returned": True}
        if status_get:
            assert observed == {
                "path": "/api/live/status?light=1", "body": b"",
                "agent": "opencode", "authorization": "Bearer test-host-held-token",
            }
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


@pytest.mark.parametrize(
    "client_kind",
    [
        "node", "powershell-container", "powershell-host", "powershell-createfile",
        "dotnet-server-local-local", "dotnet-server-plain-local",
        "dotnet-server-local-plain", "dotnet-server-plain-plain", "fromapp-plain-pipe",
    ],
    ids=[
        "node-roundtrip", "inbox-container-diagnostic", "inbox-host-control", "win32-createfile-diagnostic",
        "dotnet-server-local-local", "dotnet-server-plain-local",
        "dotnet-server-local-plain", "dotnet-server-plain-plain", "fromapp-plain-pipe",
    ],
)
def test_named_pipe_transport_behavior_under_host_and_appcontainer(client_kind: str):
    _run_named_pipe_transport_behavior(client_kind)


def test_named_pipe_status_read_from_appcontainer():
    _run_named_pipe_transport_behavior("node", status_get=True)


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
            assert escaped_file.is_file()
            node = shutil.which("node")
            assert node
            script = (
                "const fs=require('node:fs');"
                "const [stage,inside,external]=process.argv.slice(1);"
                "try{fs.renameSync(stage,stage+'-moved');process.exit(40);}catch(error){"
                "if(!['EACCES','EPERM','EBUSY'].includes(error.code))process.exit(43);}"
                "if(fs.readFileSync(inside,'utf8')!=='inside')process.exit(41);"
                "try{fs.readFileSync(external);process.exit(42);}catch(error){"
                "process.exit(['EACCES','EPERM','ENOENT'].includes(error.code)?0:43);}"
            )
            environment = {
                "SystemRoot": os.environ["SystemRoot"],
                "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", profile, "AC", "Temp"),
                "APPDATA": str(stage),
                "TEMP": str(stage),
                "TMP": str(stage),
                "PATH": os.path.dirname(node),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            exit_code = _launch_appcontainer_process(
                node, ["-e", script, str(stage), str(stage / "inside.txt"), str(escaped_file)],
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
    session = ManagedAppContainerProcessSession.create()
    with tempfile.TemporaryDirectory(prefix="lah-opencode-stage-swap-", dir=session.stage.parent) as temp_root:
        root = Path(temp_root)
        target = root / "external"
        target.mkdir()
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


def test_managed_session_stops_owned_pipe_listener_before_profile_cleanup():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    with tempfile.TemporaryDirectory(prefix="lah-opencode-listener-stage-") as temp_root:
        session = ManagedAppContainerProcessSession.create()
        try:
            session.start_pipe_listener(hub_port=1, io_timeout=0.25)
            assert session.pipe_thread is not None and session.pipe_thread.is_alive()
            assert session.pipe_listener.pipe_ready.is_set()
            worker = session.pipe_thread
            # Idle for longer than one accepted client's I/O deadline.
            time.sleep(0.75)
            assert worker.is_alive()
            assert session.pipe_listener._serve_error is None
            session.close()
            assert session.state == "closed"
            assert not worker.is_alive()
        finally:
            session.close()


@pytest.mark.parametrize("scenario", ["projection", "cancellation", "receipt", "goal_transport"])
def test_managed_session_bridge_and_opencode_profile_boundary(monkeypatch, tmp_path, scenario):
    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession
    from local_ai_hub.project_config import resolve_project_context
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.state_paths import configured_state_dir

    observed_status = []
    observed_chat = []
    task_request_headers = []
    projection_errors = []
    journal_errors = []
    host_token = "test-host-held-token"
    status_body = b'{"success":true,"hub_online":true,"version":"test","hardware_profile":"standard"}'

    class Handler(http_server.Handler):
        def do_GET(self):
            if self.path != "/api/live/status?light=1":
                return super().do_GET()
            observed_status.append((self.headers.get("X-LocalAI-Agent"), self.headers.get("Authorization")))
            self.write_fixture_reply(status_body)

        def do_POST(self):
            if self.path != "/api/chat/completions":
                if self.path in {"/api/agent-state/tasks", "/api/agent-state/verification"}:
                    task_request_headers.append((
                        self.path, self.headers.get("X-LocalAI-Agent"), self.headers.get("Authorization"),
                    ))
                return super().do_POST()
            observed_chat.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.write_fixture_reply(b'{"choices":[{"message":{"content":"managed ok"}}]}')

        def _task_projection_unavailable(self):
            projection_errors.append(str(sys.exception()))
            return super()._task_projection_unavailable()

        def write_fixture_reply(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.close_connection = True
            self.end_headers()
            self.wfile.write(body)

    check_journal = RepoKnowledgeStore._require_local_journal_ignored

    def observe_journal_check(store):
        try:
            return check_journal(store)
        except RepoPlanValidationError as exc:
            if exc.__cause__ is not None:
                journal_errors.append(repr(exc.__cause__))
            raise

    monkeypatch.setattr(RepoKnowledgeStore, "_require_local_journal_ignored", observe_journal_check)
    with ExitStack() as cleanup:
        temp_root = tmp_path
        session = ManagedAppContainerProcessSession.create()
        cleanup.callback(session.close)
        stage = session.stage
        project = temp_root / "project-source"
        project.mkdir()
        subprocess.run(["git", "-C", str(project), "init", "--quiet", "-b", "main"], check=True, timeout=15)
        subprocess.run(["git", "-C", str(project), "config", "user.name", "OpenCode E2E"], check=True, timeout=15)
        subprocess.run(["git", "-C", str(project), "config", "user.email", "opencode-e2e@example.invalid"], check=True, timeout=15)
        (project / "README.md").write_text("managed OpenCode project\n", encoding="utf-8")
        (project / ".local-ai-hub").mkdir()
        (project / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
        (project / ".local-ai-hub/project.json").write_text(json.dumps({
            "schema_version": 1, "project_id": str(uuid.uuid4()), "mode": "shared",
        }), encoding="utf-8")
        (project / "test_receipt_check.py").write_text(
            "from pathlib import Path\n\n"
            "def test_managed_workspace_readme():\n"
            "    assert (Path(__file__).parent / 'README.md').read_text(encoding='utf-8') == 'managed OpenCode project\\n'\n",
            encoding="utf-8",
        )
        (project / ".local-ai.toml").write_text(
            '[commands]\n'
            'receipt_test = { argv = ["python", "-m", "pytest", "-q", "test_receipt_check.py"] }\n'
            '[verification_rules]\n'
            'receipt_test = ["receipt_test"]\n',
            encoding="utf-8",
        )
        subprocess.run([
            "git", "-C", str(project), "add", "README.md", "test_receipt_check.py", ".local-ai.toml", ".local-ai-hub",
        ], check=True, timeout=15)
        subprocess.run(["git", "-C", str(project), "commit", "--quiet", "-m", "fixture"], check=True, timeout=15)
        project_workspace = session.prepare_workspace(project).resolve()
        task_root = str(project_workspace)

        task_api = http_server.LocalAIHTTPServer(("127.0.0.1", 0), Handler)
        cleanup.callback(task_api.server_close)
        task_config = temp_root / "task-hub.toml"
        task_config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n\n"
            f"[server]\nbind = \"127.0.0.1\"\nport = {task_api.server_address[1]}\n"
            f"state_dir = {json.dumps((temp_root / 'state').as_posix())}\n"
            "[prewarm]\nenabled = false\n\n"
            "[agent_state]\nenabled = true\n\n"
            f"[security]\nallowed_roots = [{json.dumps(project_workspace.as_posix())}]\n",
            encoding="utf-8",
        )
        task_app = LocalAIApp(str(task_config))
        cleanup.callback(task_app.close)
        monkeypatch.setattr(http_server, "APP", task_app)
        client = HubClient(config_path=str(task_config), auto_start=False)
        cleanup.callback(client.close)
        monkeypatch.setattr(mcp_server, "CLIENT", client)

        if scenario == "cancellation":
            project_context = resolve_project_context(task_root, configured_state_dir(task_app.config))
            task_app.agent_tasks.create(
                GoalContract(
                    goal="Task owned by another agent",
                    acceptance_criteria=("required-receipt",),
                    slo_profile={"verified_execution": {"version": 1, "units": {
                        "required-receipt": {"evidence_type": "test"},
                    }}},
                ),
                ScopeContext(
                    repository_id=project_context.coordination_id,
                    task_id="task_pipe_foreign",
                    session_id="ses_pipe_e2e",
                ),
                task_id="task_pipe_foreign",
                actor="codex",
                repo_root=task_root,
            )
        sync_plan_checkpoint = task_app.agent_tasks._sync_project_plan_checkpoint

        def fail_active_plan_projection(task_state):
            if task_state.task_id == "task_pipe_reconcile" and task_state.status.value == "active":
                raise RuntimeError("injected post-commit plan projection failure")
            return sync_plan_checkpoint(task_state)

        monkeypatch.setattr(task_app.agent_tasks, "_sync_project_plan_checkpoint", fail_active_plan_projection)
        task_api_thread = threading.Thread(target=task_api.serve_forever, daemon=True)
        task_api_thread.start()
        cleanup.callback(task_api_thread.join, timeout=3)
        cleanup.callback(task_api.shutdown)

        session.start_pipe_listener(
            hub_port=task_api.server_address[1], hub_api_token=host_token, repository_root=task_root, io_timeout=30,
        )
        pipe_config = _write_managed_pipe_config(session)
        node = shutil.which("node")
        assert node
        repo_root = Path(__file__).resolve().parents[1]
        bridge_copy = stage / "opencode_pipe_client.cjs"
        plugin_copy = stage / "opencode-hub-plugin.mjs"
        shutil.copy2(repo_root / "plugins/opencode/local-ai-hub/index.js", plugin_copy)
        if scenario == "goal_transport":
            for name in ("package.json", "core.js", "transport.js"):
                shutil.copy2(repo_root / "tools/opencode_goal" / name, stage / name)
        environment = {
            "SystemRoot": os.environ["SystemRoot"], "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
            "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
            "HOME": str(stage), "USERPROFILE": str(stage), "PATH": os.path.dirname(node),
        }
        os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
        bridge_port = 0
        if scenario == "projection":
            shutil.copy2(repo_root / "tools/opencode_pipe_client.cjs", bridge_copy)
            bridge_entry = (
                "const fs=require('node:fs'),Module=require('node:module');"
                "const file=process.argv[1],bridge=new Module(file);bridge.filename=file;bridge.paths=module.paths;"
                "bridge._compile(fs.readFileSync(file,'utf8'),file);bridge.exports.runCli();"
            )
            session.launch_bridge(node, ["-e", bridge_entry, str(bridge_copy)], environment)
            bridge_port = session.wait_bridge_port()
        result_path = stage / "managed-mcp-result.json"
        runner = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),http=require('node:http'),net=require('node:net');
const {pathToFileURL}=require('node:url');
const [pluginPath,resultPath,configPath,root,otherRoot,port,protocol,scenario]=process.argv.slice(1);
const identity={'ai.opencode/sessionID':'ses_pipe_e2e','ai.opencode/clientInstanceID':'a'.repeat(32)};
const otherClient={...identity,'ai.opencode/clientInstanceID':'b'.repeat(32)};
const otherSession={...identity,'ai.opencode/sessionID':'ses_pipe_other'};
const invalidRequest=/Invalid or unavailable session-bound task request|Invalid task arguments or session binding/;
let phase;
function progress(value){
 phase=value;
 fs.writeFileSync(resultPath+'.phase',phase);
}
progress('bridge');
let mcp;
function httpRequest(method,path,body){
 return new Promise((resolve,reject)=>{
  const headers=body?{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)}:{};
  const request=http.request({host:'127.0.0.1',port:Number(port),method,path,headers},response=>{
   const chunks=[];
   response.on('data',chunk=>chunks.push(chunk));
   response.on('end',()=>resolve({status:response.statusCode,body:Buffer.concat(chunks).toString('utf8')}));
   response.once('error',reject);
  });
  request.setTimeout(8000,()=>request.destroy(new Error('bridge HTTP request timed out')));
  request.once('error',reject);
  request.end(body);
 });
}
function rawChatRequest(){
 return new Promise((resolve,reject)=>{
  const connection=net.connect(Number(port),'127.0.0.1');
  const chunks=[];
  connection.setTimeout(8000,()=>connection.destroy(new Error('bridge TCP request timed out')));
  connection.on('data',chunk=>chunks.push(chunk));
  connection.once('end',()=>resolve(Buffer.concat(chunks).toString('utf8')));
  connection.once('error',reject);
  connection.write('POST /api/chat/completions HTTP/1.1\r\nHost: ignored.invalid\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}');
 });
}
async function call(name,args,metadata=identity){
 const result=await mcp.request('tools/call',{name,arguments:args,_meta:metadata});
 assert.equal(result.isError,false,JSON.stringify(result.content));
 const body=JSON.parse(result.content[0].text);
 if(name==='local_ai_goal_task')assert.deepEqual(result.structuredContent,body);
 return body;
}
function goal(task,action,args={},metadata=identity){
 return call('local_ai_goal_task',{action,root,task_id:task,...args},metadata);
}
function binding(purpose,criterion,fence,key){
 return {
  expected_binding:{goal:purpose,session_id:identity['ai.opencode/sessionID']},
  expected_root:root,expected_criteria:[criterion],attempt_fence:fence,idempotency_key:key,
 };
}
async function prepareTask(task,purpose,criterion){
 const created=await goal(task,'create',{
  idempotency_key:'create-'+task,
  contract:{goal:purpose,acceptance_criteria:[criterion],slo_profile:{
   verified_execution:{version:1,units:{[criterion]:{evidence_type:'test'}}},
  }},
 });
 assert.equal(created.success,true,JSON.stringify(created));
 assert.equal(created.task.owner,'opencode-local');
 assert.equal(created.task.context.session_id,identity['ai.opencode/sessionID']);
 const claimed=await goal(task,'claim');
 assert.equal(claimed.success,true,JSON.stringify(claimed));
 assert.ok(claimed.attempt_fence.fencing_token);
 return claimed.attempt_fence;
}
async function resumeTask(task,purpose,criterion,fence){
 return goal(task,'resume',{...binding(purpose,criterion,fence,'resume-'+task),reason:'managed AppContainer acceptance'});
}
(async()=>{
 try{
  if(scenario==='projection'){
   const status=await httpRequest('GET','/api/live/status?light=1');
   assert.equal(status.status,200);
   assert.equal(JSON.parse(status.body).hub_online,true);
   const rawChat=await rawChatRequest();
   assert.ok(rawChat.startsWith('HTTP/1.1 200 OK\r\n')&&rawChat.includes('managed ok'));
   const chat=await httpRequest('POST','/api/chat/completions','{}');
   assert.equal(chat.status,200);
   assert.equal(JSON.parse(chat.body).choices[0].message.content,'managed ok');
  }

  progress('initialize');
  const plugin=await import(pathToFileURL(pluginPath));
  mcp=plugin.openManagedMcpPipe(JSON.parse(fs.readFileSync(configPath,'utf8')));
  const initialized=await mcp.request('initialize',{protocolVersion:protocol,capabilities:{},clientInfo:{name:'managed-e2e',version:'1'}});
  assert.equal(initialized.protocolVersion,protocol);
  mcp.notify('notifications/initialized');
  plugin.selectManagedHubTools((await mcp.request('tools/list',{})).tools);
  if(scenario==='projection'){
   assert.equal((await call('local_ai_status',{detail:'brief'})).hub_online,true);
   const gitStatus=await call('local_ai_repo',{action:'git_status'});
   assert.equal(gitStatus.success,true,JSON.stringify(gitStatus));
   assert.equal(gitStatus.root,root);
  }

  let receipt;
  if(scenario==='projection'){
   progress('projection reconciliation');
   const reconcileTask='task_pipe_reconcile',reconcileGoal='Managed OpenCode plan projection';
   const reconcileFence=await prepareTask(reconcileTask,reconcileGoal,'required-receipt');
   const reconcile=await resumeTask(reconcileTask,reconcileGoal,'required-receipt',reconcileFence);
   assert.equal(reconcile.error_code,'task_plan_checkpoint_sync_failed',JSON.stringify(reconcile));
   assert.equal(reconcile.mutation_applied,true);
   assert.equal(reconcile.outcome_unknown,false);
   assert.equal(reconcile.reconciliation_required,true);
   assert.equal(reconcile.attempt_fence.fencing_token,reconcileFence.fencing_token);
  }else if(scenario==='cancellation'){
   progress('owner rejection');
   const foreign=await goal('task_pipe_foreign','claim');
   assert.equal(foreign.success,false,JSON.stringify(foreign));
   assert.match(foreign.error_code??foreign.error,/owner/i);
   assert.equal(foreign.attempt_fence,undefined);

   progress('fenced cancellation');
   const cancelTask='task_pipe_cancel',cancelGoal='Managed OpenCode cancellation';
   const cancelFence=await prepareTask(cancelTask,cancelGoal,'required-receipt');
   const started=await resumeTask(cancelTask,cancelGoal,'required-receipt',cancelFence);
   assert.equal(started.success,true,JSON.stringify(started));
   const cancelInput={
    ...binding(cancelGoal,'required-receipt',started.attempt_fence,'cancel-'+cancelTask),
    status:'cancelled',reason:'managed AppContainer acceptance complete',
   };
   await assert.rejects(goal(cancelTask,'get',{root:otherRoot}),invalidRequest);
   await assert.rejects(goal(cancelTask,'claim',{actor:'operator'}),invalidRequest);
   const wrongSession=await goal(cancelTask,'get',{},otherSession);
   assert.equal(wrongSession.success,false,JSON.stringify(wrongSession));
   assert.equal(wrongSession.task,undefined);
   await assert.rejects(goal(cancelTask,'transition',cancelInput,otherClient),invalidRequest);
   const wrongToken={
    ...cancelInput,attempt_fence:{...cancelInput.attempt_fence,fencing_token:cancelInput.attempt_fence.fencing_token+1},
    idempotency_key:'wrong-token-'+cancelTask,
   };
   const stale=await goal(cancelTask,'transition',wrongToken);
   assert.equal(stale.success,false,JSON.stringify(stale));
   assert.match(stale.error_code??stale.error,/fenc|attempt/i);
   assert.equal((await goal(cancelTask,'get')).task.status,'active');
   const cancelled=await goal(cancelTask,'transition',cancelInput);
   assert.equal(cancelled.success,true,JSON.stringify(cancelled));
   assert.equal(cancelled.task.status,'cancelled');
  }else if(scenario==='goal_transport'){
   progress('managed goal transport');
   const {createHash}=require('node:crypto');
   const {createGoal}=await import(new URL('./core.js',pathToFileURL(pluginPath)));
   const transport=await import(new URL('./transport.js',pathToFileURL(pluginPath)));
   const sessionId=identity['ai.opencode/sessionID'];
   const taskId='goal-'+createHash('sha256').update(sessionId).digest('hex');
   const state={
    ...createGoal({goal:'Managed goal transport',root,taskId,criteria:['receipt_test']}),
    verified_execution:{version:1,units:{receipt_test:{evidence_type:'test'}}},
   };
   const options={
    sessionId,clientInstanceID:plugin.opencodeClientInstanceID,
    goalMcpCall:(args,sessionID,opts)=>mcp.request('tools/call',
     plugin.opencodeMcpCallParams('local_ai_goal_task',args,{sessionID}),opts?.signal),
   };
   const created=await transport.createTask(state,sessionId,options);
   assert.equal(created.success,true,created.error);
   const saved=await transport.saveGoalState(state,sessionId,options);
   assert.deepEqual(saved,{success:true,revision:1});
   progress('managed project test');
   const verified=await transport.runProjectCommand(state,sessionId,'receipt_test','d'.repeat(32),options);
   assert.equal(verified.success,true,verified.error);
   receipt=verified.verification_receipt;
   assert.equal(receipt.passed,true);
   progress('managed task completion');
   const completed=await transport.completeTask(state,{...options,onMutationStart:async()=>{
    const intent={...state,_hubRevision:1,status:'BLOCKED',pendingOperation:'task_complete',
     pendingEventId:'event-managed',outcomeUnknown:true};
    const recorded=await transport.saveGoalState(intent,sessionId,options);
    assert.deepEqual(recorded,{success:true,revision:2});
    return true;
   }});
   assert.equal(completed.success,true,completed.error);
   assert.equal(completed.task.verification_receipts.receipt_test,receipt.receipt_id);
   const recovered=await transport.getGoalStateForSession(sessionId,root,options);
   assert.equal(recovered.state?.status,'DONE',recovered.error);
   assert.deepEqual(recovered.state.eventIds,['event-managed']);
   assert.equal(recovered.state.turns,1);
  }else{
   progress('receipt-gated completion');
   const receiptTask='task_pipe_receipt',receiptGoal='Managed OpenCode receipt task',criterion='receipt_test';
   const receiptFence=await prepareTask(receiptTask,receiptGoal,criterion);
   const running=await resumeTask(receiptTask,receiptGoal,criterion,receiptFence);
   assert.equal(running.success,true,JSON.stringify(running));
   const current=await goal(receiptTask,'get');
   const checkpointed=await goal(receiptTask,'checkpoint',{
    ...binding(receiptGoal,criterion,running.attempt_fence,'checkpoint-'+receiptTask),
    expected_revision:current.task.checkpoint_revision,
    checkpoint:{state_data:{memory_audit:{used_ids:[],not_used_reason:'The test consults no repository memory'}}},
   });
   assert.equal(checkpointed.success,true,JSON.stringify(checkpointed));
   const currentFence=checkpointed.attempt_fence??running.attempt_fence;
   const before=await goal(receiptTask,'complete',binding(receiptGoal,criterion,currentFence,'refuse-'+receiptTask));
   assert.equal(before.success,false,JSON.stringify(before));
   assert.match(before.error_code??before.error,/receipt|verif|completion/i);
   assert.equal((await goal(receiptTask,'get')).task.status,'active');
   const verified=await goal(receiptTask,'project_command',{
    alias:criterion,request_id:'c'.repeat(32),attempt_fence:before.attempt_fence??currentFence,
   });
   assert.equal(verified.success,true,JSON.stringify(verified));
   assert.equal(verified.exit_code,0);
   assert.equal(verified.verification_receipt.passed,true);
   assert.equal(verified.verification_receipt.evidence_type,'test');
   const completed=await goal(receiptTask,'complete',binding(receiptGoal,criterion,verified.attempt_fence,'complete-'+receiptTask));
   assert.equal(completed.success,true,JSON.stringify(completed));
   assert.equal(completed.task.status,'completed');
   receipt=verified.verification_receipt;
  }
  fs.writeFileSync(resultPath,JSON.stringify({receipt,cwd:process.cwd()}));
 }catch(error){
  fs.writeFileSync(resultPath,JSON.stringify({phase,error:error?.stack??String(error)}));
  process.exitCode=96;
 }finally{if(mcp)await mcp.stop();}
})();
"""
        runner_pid = session.launch(node, [
            "--preserve-symlinks", "-e", runner,
            str(plugin_copy), str(result_path), str(pipe_config), task_root, str(project.resolve()),
            str(bridge_port), broker.MCP_PROTOCOL_VERSION, scenario,
        ], environment)
        try:
            runner_exit = session.wait_child(runner_pid, 90_000)
        except TimeoutError:
            phase_file = Path(str(result_path) + ".phase")
            phase = phase_file.read_text(encoding="utf-8") if phase_file.exists() else "startup"
            pytest.fail(f"AppContainer MCP runner timed out during {phase}; projection errors: {projection_errors!r}")
        assert result_path.is_file(), f"AppContainer MCP runner exited {runner_exit} without results, listener={session.pipe_error!r}"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if runner_exit != 0:
            pytest.fail(json.dumps({
                **result, "projection_errors": projection_errors, "journal_errors": journal_errors,
            }, ensure_ascii=False))
        assert Path(result["cwd"]).resolve() == project_workspace
        if scenario in {"receipt", "goal_transport"}:
            receipt = result["receipt"]
            persisted = task_app.agent_tasks.get("task_pipe_receipt" if scenario == "receipt" else receipt["task_id"])
            assert persisted.status.value == "completed"
            assert receipt["task_id"] == persisted.task_id and receipt["criterion"] == "receipt_test"
            assert receipt["owner"] == "opencode-local" and receipt["repository_revision"] and receipt["evidence_id"]
            assert persisted.verification_receipts["receipt_test"] == receipt["receipt_id"]
        elif scenario == "cancellation":
            assert task_app.agent_tasks.get("task_pipe_cancel").status.value == "cancelled"
            foreign = task_app.agent_tasks.get("task_pipe_foreign")
            assert foreign.owner == "codex" and foreign.status.value == "planned"
        else:
            assert task_app.agent_tasks.get("task_pipe_reconcile").status.value == "active"
            assert ("opencode", f"Bearer {host_token}") in observed_status
            assert [json.loads(body) for body in observed_chat] == [{"root": task_root}] * 2
        if scenario != "projection":
            assert not observed_status and not observed_chat
        task_routes = {"/api/agent-state/tasks"}
        if scenario in {"receipt", "goal_transport"}:
            task_routes.add("/api/agent-state/verification")
        assert {path for path, _agent, _token in task_request_headers} == task_routes
        assert all(agent == "opencode-local" and token == f"Bearer {host_token}"
                   for _path, agent, token in task_request_headers)
        assert session.processes == []
        assert isinstance(session.export_workspace_patch(), bytes)
    assert not stage.exists(), f"session stage was not removed: {stage}"


def _write_managed_pipe_config(session):
    config = session.stage / "opencode.json"
    config.write_text(json.dumps({
        "transport": "managed_pipe",
        "environment": {
            "LOCAL_AI_PIPE_NAME": session.pipe_listener.pipe_name,
            "LOCAL_AI_PIPE_SECRET": session.secret.hex(),
        },
    }), encoding="utf-8")
    return config


def test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler(monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    observed = {}
    goal_requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            uri = urlsplit(self.path)
            if uri.path == "/api/git/status":
                root = parse_qs(uri.query)["root"][0]
                observed["repository_root"] = root
                reply = {"success": True, "root": root, "branch": "main", "dirty": False}
            else:
                observed["path"] = self.path
                reply = {
                    "success": True, "hub_online": True, "version": "test",
                    "hardware_profile": "standard", "capabilities": {}, "scheduler": {},
                }
            self.write_reply(reply)

        def do_POST(self):
            if self.path != "/api/agent-state/tasks":
                self.send_error(404)
                return
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            goal_requests.append(payload)
            root = payload["root"]
            self.write_reply({"success": True, "task": {
                "task_id": payload["task_id"], "status": "active", "owner": "opencode-local",
                "repo_root": root, "context": {"session_id": "ses_pipe_e2e"},
                "contract": {"goal": "Read managed task", "acceptance_criteria": ["test"]},
                "checkpoint": {"state_data": {"_agent_task_scope": {
                    "version": 4, "repo_root": root,
                    "project_id": "835ca370-6e8d-4c96-a4c6-fdf9e2268e39",
                    "worktree_id": "a" * 64, "snapshot_id": "b" * 64,
                }}},
            }})

        def write_reply(self, reply):
            body = json.dumps(reply).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    hub = HTTPServer(("127.0.0.1", 0), Handler)
    hub_thread = threading.Thread(target=hub.serve_forever, daemon=True)
    hub_thread.start()
    session = None
    client = None
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-mcp-pipe-") as temp_root:
            config_path = Path(temp_root) / "config.toml"
            config_path.write_text(
                f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nport = {hub.server_port}\nbind = "127.0.0.1"\n', encoding="utf-8",
            )
            client = HubClient(config_path=str(config_path), auto_start=False)
            monkeypatch.setattr(mcp_server, "CLIENT", client)
            monkeypatch.setenv("LOCAL_AI_CONFIG", str(config_path))
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            session.start_pipe_listener(hub_port=hub.server_port, repository_root=temp_root, io_timeout=10)
            pipe_config = _write_managed_pipe_config(session)
            node = shutil.which("node")
            assert node
            repo_root = Path(__file__).resolve().parents[1]
            bridge_copy = stage / "opencode_pipe_client.cjs"
            shutil.copy2(repo_root / "tools" / "opencode_pipe_client.cjs", bridge_copy)
            plugin_copy = stage / "opencode-hub-plugin.mjs"
            shutil.copy2(repo_root / "plugins" / "opencode" / "local-ai-hub" / "index.js", plugin_copy)
            environment = {
                "SystemRoot": os.environ["SystemRoot"], "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
                "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
                "HOME": str(stage), "USERPROFILE": str(stage), "PATH": os.path.dirname(node),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            bridge_loader = (
                "const fs=require('node:fs'),Module=require('node:module');"
                "const file=process.argv[1],bridge=new Module(file);bridge.filename=file;bridge.paths=module.paths;"
                "bridge._compile(fs.readFileSync(file,'utf8'),file);bridge.exports.runCli();"
            )
            session.launch_bridge(node, ["-e", bridge_loader, str(bridge_copy)], environment)

            result_path = stage / "mcp-result.json"
            runner = (
                "const fs=require('node:fs'),{pathToFileURL}=require('node:url');"
                "const [hubPluginFile,resultFile,configFile,root]=process.argv.slice(1);"
                "const progressFile=resultFile+'.progress';"
                "const progress=value=>fs.appendFileSync(progressFile,value+'\\n');"
                "progress('started');"
                "let mcp; (async()=>{try{"
                "const plugin=await import(pathToFileURL(hubPluginFile));"
                "mcp=plugin.openManagedMcpPipe(JSON.parse(fs.readFileSync(configFile,'utf8')));"
                "const call=async(name,args,sessionID='ses_pipe_e2e')=>{"
                "const reply=await mcp.request('tools/call',{name,arguments:args,_meta:{'ai.opencode/sessionID':sessionID,'ai.opencode/clientInstanceID':'a'.repeat(32)}});"
                "if(reply.isError)throw new Error(reply.content[0].text);return JSON.parse(reply.content[0].text);};"
                "progress('initialize');const init=await mcp.request('initialize',{protocolVersion:'2025-03-26',capabilities:{},clientInfo:{name:'pipe-e2e',version:'1'}});"
                "mcp.notify('notifications/initialized');"
                "progress('list');plugin.selectManagedHubTools((await mcp.request('tools/list',{})).tools);"
                "progress('call');const status=await call('local_ai_status',{detail:'brief'});"
                "if(status.hub_online!==true)throw new Error('status result not verified');"
                "progress('repo');const repo=await call('local_ai_repo',{action:'git_status'});"
                "if(repo.success!==true||repo.branch!=='main')throw new Error('repo result not verified');"
                "progress('goal');const args={action:'get',root,task_id:'task_pipe_e2e'};"
                "const goal=await call('local_ai_goal_task',args);"
                "if(goal.task?.context?.session_id!=='ses_pipe_e2e')throw new Error('goal binding not verified');"
                "const mismatched=await call('local_ai_goal_task',args,'ses_other');"
                "if(mismatched.success!==false)throw new Error('mismatched session was accepted');"
                "fs.writeFileSync(resultFile,JSON.stringify({success:true,protocol:init.protocolVersion}));"
                "}catch(error){fs.writeFileSync(resultFile,JSON.stringify({success:false,error:error?.stack??String(error)}));process.exitCode=96;}finally{if(mcp)await mcp.stop();}})();"
            )
            runner_pid = session.launch(
                # Node's AppContainer ESM realpath checks cannot query C:\\; preserve symlink identity in this harness.
                node, ["--preserve-symlinks", "-e", runner, str(plugin_copy), str(result_path), str(pipe_config), temp_root], environment,
            )
            try:
                runner_exit = session.wait_child(runner_pid, 11_000)
            except TimeoutError as exc:
                progress_path = Path(str(result_path) + ".progress")
                raise AssertionError(
                    f"MCP runner timeout; progress={progress_path.read_text(encoding='utf-8') if progress_path.exists() else None}; "
                    f"result={result_path.read_text(encoding='utf-8') if result_path.exists() else None}; "
                    f"listener={session.pipe_error}; Hub={observed}"
                ) from exc
            assert runner_exit == 0, (
                f"MCP runner failed; result={result_path.read_text(encoding='utf-8') if result_path.exists() else None}; "
                f"progress={Path(str(result_path) + '.progress').read_text(encoding='utf-8') if Path(str(result_path) + '.progress').exists() else None}; "
                f"listener={session.pipe_error}; Hub={observed}"
            )
            result = json.loads(result_path.read_text(encoding="utf-8"))
            assert result["success"] is True, result
            assert result["protocol"] == "2025-03-26"
            assert [item["action"] for item in goal_requests] == ["get", "get"]
            assert all(item["root"] == temp_root and item["task_id"] == "task_pipe_e2e" for item in goal_requests)
            assert observed == {
                "path": "/api/live/status?light=1",
                "repository_root": str(Path(temp_root).resolve()),
            }
            assert session.processes == []
    finally:
        if session is not None:
            session.close()
        if client is not None:
            client.close()
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()


_BRIDGE_READY_SCRIPT = (
    "require('node:fs').writeFileSync(process.env.LOCAL_AI_PIPE_PORT_FILE,'12345');"
    "setInterval(()=>{},1000)"
)


_WORKSPACE_CONFLICT_SCRIPT = """
const fs = require('node:fs');
fs.writeFileSync('existing.txt', 'opencode');
fs.writeFileSync('ready.txt', 'ready', {flag: 'wx'});
const deadline = setTimeout(() => process.exit(124), Number(process.argv[1]));
const poll = setInterval(() => {
  if (!fs.existsSync('release.txt')) return;
  clearInterval(poll);
  clearTimeout(deadline);
  process.exit(0);
}, 20);
"""


def test_managed_bridge_and_open_code_children_share_one_job_without_secret_inheritance():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    assert node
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
        bridge_pid = session.launch_bridge(node, ["-e", _BRIDGE_READY_SCRIPT], common_environment)
        env_probe = session.stage / "open-code-env.txt"
        check_secret = (
            "const present=Object.hasOwn(process.env,'LOCAL_AI_PIPE_SECRET');"
            "require('node:fs').writeFileSync(process.argv[1],String(present));"
            "setInterval(()=>{},1000)"
        )
        opencode_pid = session.launch(node, ["-e", check_secret, str(env_probe)], common_environment)
        assert bridge_pid != opencode_pid
        assert len(session.processes) == 2
        assert session.processes[0].job_handle == session.processes[1].job_handle == session.job_handle
        assert all(not child.owns_job for child in session.processes)
        deadline = time.monotonic() + 5
        while not env_probe.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert env_probe.read_text(encoding="utf-8") == "false"
        session.cancel()
        assert session.state == "cancelled" and not session.processes
    finally:
        session.close()


def test_managed_appcontainer_cannot_bypass_named_pipe_with_direct_tcp():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    assert node
    import psutil

    host_ip = next((
        entry.address for addresses in psutil.net_if_addrs().values() for entry in addresses
        if entry.family == socket.AF_INET and not entry.address.startswith("127.")
    ), None)
    if host_ip is None:
        pytest.skip("no non-loopback IPv4 host address is available")
    loopback_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    interface_listener = None
    session = None
    try:
        loopback_listener.bind(("127.0.0.1", 0))
        loopback_listener.listen(1)
        interface_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        interface_listener.bind((host_ip, 0))
        interface_listener.listen(1)
        interface_listener.settimeout(2)
        # Use the same Node TCP API outside and inside the sandbox against this host address.
        host_probe = (
            "const net=require('node:net');"
            "const connection=net.createConnection(Number(process.argv[2]),process.argv[1]);"
            "connection.setTimeout(2000,()=>connection.destroy(new Error('local listener timeout')));"
            "connection.once('connect',()=>connection.destroy());"
        )
        subprocess.run(
            [node, "-e", host_probe, host_ip, str(interface_listener.getsockname()[1])],
            capture_output=True, timeout=5, check=True,
        )
        host_connection, _ = interface_listener.accept()
        host_connection.close()
        session = ManagedAppContainerProcessSession.create()
        stage = session.stage
        result_path = stage / "tcp-probe.json"
        environment = {
            "SystemRoot": os.environ["SystemRoot"], "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
            "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
            "HOME": str(stage), "USERPROFILE": str(stage), "PATH": os.path.dirname(node),
        }
        os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
        probe = (
            "const fs=require('node:fs'),net=require('node:net');"
            "const [targetsFile,result]=process.argv.slice(1);"
            "const targets=JSON.parse(fs.readFileSync(targetsFile,'utf8'));"
            "Promise.all(targets.map(target=>new Promise(resolve=>{let done=false;"
            "const finish=(connected,code)=>{if(done)return;done=true;resolve({connected,code});};"
            "const socket=net.createConnection({host:target.host,port:target.port});"
            "socket.once('connect',()=>{socket.destroy();finish(true,null)});"
            "socket.once('error',error=>finish(false,error.code??'ERROR'));"
            "setTimeout(()=>{socket.destroy();finish(false,'TIMEOUT')},4000).unref();})))"
            ".then(results=>fs.writeFileSync(result,JSON.stringify(results)));"
        )
        targets_path = stage / "tcp-targets.json"
        targets_path.write_text(json.dumps([
            {"host": "127.0.0.1", "port": loopback_listener.getsockname()[1]},
            {"host": host_ip, "port": interface_listener.getsockname()[1]},
        ]), encoding="utf-8")
        pid = session.launch(node, ["-e", probe, str(targets_path), str(result_path)], environment)
        assert session.wait_child(pid, 6000) == 0
        results = json.loads(result_path.read_text(encoding="utf-8"))
        assert len(results) == 2 and all(item["connected"] is False for item in results), (
            "AppContainer reached host TCP outside the managed pipe", results,
        )
        assert results[0]["code"] not in {None, "TIMEOUT"}, results
    finally:
        loopback_listener.close()
        if interface_listener is not None:
            interface_listener.close()
        if session is not None:
            session.close()


@pytest.mark.skipif(
    os.environ.get("LOCAL_AI_HUB_OPENCODE_LIVE_STATUS") != "1",
    reason="explicit live Hub status acceptance only",
)
def test_managed_appcontainer_opencode_mcp_reads_live_hub_status_without_autostart(monkeypatch):
    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    assert node
    session = None
    client = None
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-live-status-") as temp_root:
            config_path = Path(temp_root) / "config.toml"
            hub_port = int(os.environ.get("LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT", "11435"))
            config_path.write_text(
                f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nport = {hub_port}\nbind = "127.0.0.1"\n',
                encoding="utf-8",
            )
            client = HubClient(config_path=str(config_path), auto_start=False)
            monkeypatch.setattr(mcp_server, "CLIENT", client)
            repo_root = Path(__file__).resolve().parents[1]
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            project = Path(temp_root) / "project-source"
            project.mkdir()
            subprocess.run(["git", "-C", str(project), "init", "--quiet"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "OpenCode E2E"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "opencode-e2e@example.invalid"], check=True)
            (project / "README.md").write_text("managed workspace fixture\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(project), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "--quiet", "-m", "fixture"], check=True)
            project_workspace = session.prepare_workspace(project)
            assert project_workspace.is_relative_to(stage)
            assert (project_workspace / "README.md").read_text(encoding="utf-8") == "managed workspace fixture\n"
            session.start_pipe_listener(hub_port=hub_port, repository_root=str(project.resolve()), io_timeout=10)
            pipe_config = _write_managed_pipe_config(session)
            plugin_copy = stage / "opencode-hub-plugin.mjs"
            shutil.copy2(repo_root / "plugins" / "opencode" / "local-ai-hub" / "index.js", plugin_copy)
            environment = {
                "SystemRoot": os.environ["SystemRoot"], "WINDIR": os.environ["WINDIR"],
                "LOCALAPPDATA": os.path.join(os.environ["LOCALAPPDATA"], "Packages", session.profile.name, "AC", "Temp"),
                "APPDATA": str(stage), "TEMP": str(stage), "TMP": str(stage),
                "HOME": str(stage), "USERPROFILE": str(stage), "PATH": os.path.dirname(node),
            }
            os.makedirs(environment["LOCALAPPDATA"], exist_ok=True)
            result_path = stage / "live-status-result.json"
            runner = (
                "const fs=require('node:fs'),{pathToFileURL}=require('node:url');"
                "const [pluginFile,resultFile,configFile]=process.argv.slice(1);let mcp;"
                "(async()=>{try{const plugin=await import(pathToFileURL(pluginFile));"
                "mcp=plugin.openManagedMcpPipe(JSON.parse(fs.readFileSync(configFile,'utf8')));"
                "const init=await mcp.request('initialize',{protocolVersion:'2025-03-26',capabilities:{},clientInfo:{name:'live-status-e2e',version:'1'}});"
                "mcp.notify('notifications/initialized');"
                "plugin.selectManagedHubTools((await mcp.request('tools/list',{})).tools);"
                "const call=async(name,args)=>{const reply=await mcp.request('tools/call',{name,arguments:args});"
                "if(reply.isError)throw new Error(reply.content[0].text);return JSON.parse(reply.content[0].text);};"
                "const status=await call('local_ai_status',{detail:'brief'});"
                "const repo=await call('local_ai_repo',{action:'git_status'});"
                "fs.writeFileSync(resultFile,JSON.stringify({protocol:init.protocolVersion,status,repo,cwd:process.cwd()}));"
                "}catch(error){fs.writeFileSync(resultFile,JSON.stringify({error:error?.stack??String(error)}));process.exitCode=96;}"
                "finally{if(mcp)await mcp.stop();}})();"
            )
            runner_pid = session.launch(
                node, ["--preserve-symlinks", "-e", runner, str(plugin_copy), str(result_path), str(pipe_config)], environment,
            )
            runner_exit = session.wait_child(runner_pid, 15_000)
            assert result_path.is_file(), f"Live MCP probe exited {runner_exit} without results"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            assert runner_exit == 0, result
            assert result["protocol"] == "2025-03-26"
            assert "error" not in result, result
            assert Path(result["cwd"]).resolve() == project_workspace.resolve()
            status = result["status"]
            assert status["success"] is True and status["hub_online"] is True, result
            assert isinstance(status.get("version"), str) and status["version"]
            assert result["repo"]["success"] is True
            assert result["repo"]["root"] == str(project.resolve())
    finally:
        if session is not None:
            session.close()
        if client is not None:
            client.close()


def _init_managed_workspace(project: Path) -> None:
    project.mkdir()
    (project / "existing.txt").write_text("baseline", encoding="utf-8")
    for arguments in (
        ("init", "--quiet"),
        ("add", "existing.txt"),
        ("-c", "user.name=Workspace fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "--quiet", "-m", "baseline"),
    ):
        subprocess.run(["git", "-C", str(project), *arguments], check=True, timeout=20)


def test_managed_workspace_export_waits_for_bridge_and_excludes_runtime_files(tmp_path):
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    powershell = shutil.which("powershell")
    assert node and powershell
    project = tmp_path / "project"
    _init_managed_workspace(project)
    session = ManagedAppContainerProcessSession.create()
    try:
        session.prepare_workspace(project)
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
        session.launch_bridge(node, ["-e", _BRIDGE_READY_SCRIPT], environment)
        (session.stage / "opencode.json").write_text(
            '{"LOCAL_AI_PIPE_SECRET":"test-secret"}', encoding="utf-8"
        )
        script = "[IO.File]::WriteAllText('created.txt','from-opencode')"
        pid = session.launch(
            powershell, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], environment
        )

        assert session.wait_child(pid, 10_000) == 0

        assert session.processes == []
        patch = session.export_workspace_patch()
        assert b"created.txt" in patch and b"from-opencode" in patch
        assert b"opencode.json" not in patch
        assert not (project / "created.txt").exists()
        assert not (project / "opencode.json").exists()
    finally:
        session.close()
        if session.state == "recovery_required":
            assert session._remove_session_stage(remove=True)
            session.profile.close()


def test_managed_workspace_conflict_preserves_recovery_and_fails_closed(tmp_path):
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession
    from local_ai_hub.opencode_workspace import WorkspaceSnapshotError

    node = shutil.which("node")
    assert node
    project = tmp_path / "project"
    _init_managed_workspace(project)
    source_file = project / "existing.txt"
    session = ManagedAppContainerProcessSession.create()
    recovery_stage = session.stage
    try:
        workspace = session.prepare_workspace(project)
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
        session.launch_bridge(node, ["-e", _BRIDGE_READY_SCRIPT], environment)
        ready = workspace / "ready.txt"
        # Hold the child until the host edit is complete. A sleep races the host
        # and also makes this workspace test depend on PowerShell cmdlet loading.
        pid = session.launch(node, ["-e", _WORKSPACE_CONFLICT_SCRIPT, "10000"], environment)
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), "AppContainer did not write the staged readiness marker"
        source_file.write_text("user-edit", encoding="utf-8")
        (workspace / "release.txt").write_text("source edit complete", encoding="utf-8")

        assert session.wait_child(pid, 10_000) == 0

        with pytest.raises(WorkspaceSnapshotError, match="source project changed"):
            session.export_workspace_patch()
        assert source_file.read_text(encoding="utf-8") == "user-edit"
        assert (workspace / "existing.txt").read_text(encoding="utf-8") == "opencode"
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
        session.close()
        if session.state == "recovery_required":
            assert session._remove_session_stage(remove=True)
            session.profile.close()


@pytest.mark.parametrize("acceptance_smoke", [False, True], ids=["repo-status", "acceptance-smoke"])
def test_managed_launcher_runs_real_opencode_through_pipe_and_cleans_session(monkeypatch, acceptance_smoke):
    import importlib.util
    from types import SimpleNamespace

    observed: dict[str, object] = {"requests": [], "repo_roots": []}
    tool_name = "local_ai_status" if acceptance_smoke else "local_ai_repo"
    tool_arguments = {"detail": "brief"} if acceptance_smoke else {"action": "git_status"}
    tool_result = "smoke-status-request" if acceptance_smoke else "mcp-e2e"
    prompt = f"call {tool_name} once, then report its result"

    def fake_repo_status(root):
        observed["repo_roots"].append(root)
        return {"success": True, "root": root, "branch": "mcp-e2e", "is_git": True}

    def fake_hub_status(arguments):
        observed.setdefault("status_calls", []).append(arguments)
        return {"success": True, "gpu_admission_state": "available", "request_id": "smoke-status-request"}

    real_listener = broker.WindowsOpenCodePipeListener

    def test_listener(**kwargs):
        kwargs["mcp_repo_status_handler"] = fake_repo_status
        kwargs["mcp_status_handler"] = fake_hub_status
        listener = real_listener(**kwargs)
        serve_once = listener.serve_once
        def track_pipe_instance(**options):
            observed["pipe_instance_attempts"] = int(observed.get("pipe_instance_attempts", 0)) + 1
            try:
                return serve_once(**options)
            except BaseException as exc:
                observed.setdefault("pipe_errors", []).append(f"{type(exc).__name__}: {exc}")
                raise
        listener.serve_once = track_pipe_instance
        observed["pipe_listener"] = listener
        return listener

    # Exercise the real repo MCP handler while keeping its Hub HTTP client offline.
    monkeypatch.setattr(broker, "WindowsOpenCodePipeListener", test_listener)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            request = json.loads(body)
            if self.path == "/api/agent-state/tasks" and request.get("action") == "get":
                observed.setdefault("goal_lookups", []).append(request)
                response = b'{"success":false,"error":"task not found","status_code":404,"terminal":true,"retryable":false}'
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)
                return
            if self.path != "/api/chat/completions":
                observed.setdefault("unexpected_requests", []).append((self.path, request.get("action")))
                self.send_error(404)
                return
            observed["request_count"] = int(observed.get("request_count", 0)) + 1
            observed["path"] = self.path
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
                if tool_name in tool_names and not tool_result_seen:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                          "model":request.get("model"),"choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_status","type":"function","function":{"name":tool_name,"arguments":json.dumps(tool_arguments)}}]},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":request.get("model"),"choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]},
                    ]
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
            _init_managed_workspace(project_root)
            opencode = shutil.which("opencode") or (
                str(Path.home() / "AppData" / "Local" / "Programs" / "OpenCode-LocalAIHub"
                    / "2.2.5" / "opencode.exe")
            )
            if not opencode or not os.path.isfile(opencode):
                pytest.skip("OpenCode 2.2.5 executable is not installed")
            script = Path(__file__).resolve().parents[1] / "tools" / "opencode_local.py"
            spec = importlib.util.spec_from_file_location("opencode_local_acceptance", script)
            launcher = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(launcher)
            args = SimpleNamespace(
                model="auto",
                project=project_root,
                executable=Path(opencode),
                timeout_seconds=45,
                hub_port=hub.server_port,
                config=None,
                acceptance_smoke=acceptance_smoke,
                context_tokens=8192 if acceptance_smoke else 131072,
                opencode_args=[
                    "--print-logs", "--log-level", "error", "run", "--standalone",
                    "--format", "json", prompt,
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
            first_request = requests[0]
            assert observed["path"] == "/api/chat/completions"
            assert not observed.get("unexpected_requests"), observed.get("unexpected_requests")
            assert first_request["model"] == "auto"
            assert first_request.get("root") == str(project_root.resolve())
            assert any(
                tool.get("function", {}).get("name") == tool_name
                for request in requests for tool in request.get("tools", [])
            ), f"{tool_name} was not advertised in model requests: {requests}"
            if acceptance_smoke:
                assert observed["status_calls"] == [{"detail": "brief", "response_profile": "minimal"}]
                assert observed["repo_roots"] == []
            else:
                assert observed["repo_roots"] == [str(project_root.resolve())]
            tool_messages = [
                message for request in requests for message in request.get("messages", [])
                if message.get("role") == "tool"
            ]
            assert len(tool_messages) == 1
            assert tool_result in str(tool_messages[0].get("content", ""))
            assert any(prompt in str(message.get("content")) for message in first_request["messages"])
            assert int(observed.get("request_count", 0)) >= 2
            assert observed.get("response_sent_count") == observed.get("request_count")
            assert observed.get("model") == "auto"
            assert observed.get("stream") is True
    finally:
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()
