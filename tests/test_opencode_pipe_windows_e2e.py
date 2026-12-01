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
                "agent": "opencode", "authorization": None,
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
            script = (
                "$ErrorActionPreference='Stop';"
                f"try {{ Move-Item -LiteralPath '{stage}' -Destination '{stage}-moved' -ErrorAction Stop; exit 40 }} catch {{ }};"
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


def test_managed_session_bridge_and_opencode_profile_boundary(monkeypatch):
    from local_ai_hub import opencode_pipe_broker
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    observed: dict[str, object] = {}
    mcp_calls: list[dict[str, object]] = []
    mcp_requests: list[dict[str, object]] = []
    mcp_responses: list[dict[str, object]] = []
    model_turns: list[dict[str, object]] = []
    live_hub_status = os.environ.get("LOCAL_AI_HUB_OPENCODE_LIVE_STATUS") == "1"
    original_mcp_handler = opencode_pipe_broker.handle_hub_mcp_request
    pipe_request_lines: list[str] = []
    pipe_read_failures: list[str] = []
    original_pipe_reader = opencode_pipe_broker._read_pipe_http_request

    def observe_pipe_request(read_some, read_exact):
        header_prefix = bytearray()

        def capture_header(limit):
            chunk = read_some(limit)
            if len(header_prefix) < 4096:
                header_prefix.extend(chunk[:4096 - len(header_prefix)])
            return chunk

        try:
            raw = original_pipe_reader(capture_header, read_exact)
        except Exception as error:
            line = bytes(header_prefix).partition(b"\r\n")[0].decode("ascii", "replace")
            pipe_read_failures.append(f"{line}: {type(error).__name__}: {error}")
            raise
        pipe_request_lines.append(raw.partition(b"\r\n")[0].decode("ascii", "replace"))
        return raw

    monkeypatch.setattr(opencode_pipe_broker, "_read_pipe_http_request", observe_pipe_request)

    def observe_mcp_request(raw, *, status_handler=None, repo_search_handler=None, goal_handler=None, goal_root=None):
        request_line = raw.partition(b"\r\n")[0]
        request = None
        if request_line == b"POST /api/opencode/mcp HTTP/1.1":
            body = raw.split(b"\r\n\r\n", 1)[1]
            request = json.loads(body)
            mcp_requests.append(request)
        result = original_mcp_handler(
            raw, status_handler=status_handler, repo_search_handler=repo_search_handler,
            goal_handler=goal_handler, goal_root=goal_root,
        )
        if request is not None:
            status, _content_type, body = result
            mcp_responses.append({
                "method": request.get("method"),
                "name": request.get("params", {}).get("name"), "status": status,
                "body": json.loads(body) if body else None,
            })
        return result

    monkeypatch.setattr(opencode_pipe_broker, "handle_hub_mcp_request", observe_mcp_request)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed["path"] = self.path
            body = self.rfile.read(int(self.headers["Content-Length"]))
            observed["body"] = body
            request = json.loads(body)
            request_messages = request.get("messages", [])
            if "tools" in request:
                observed["tools"] = [
                    item.get("function", {}).get("name")
                    for item in request.get("tools", []) if isinstance(item, dict)
                ]
            previous_tool_result = any(message.get("role") == "tool" for message in request_messages)
            status_tool = next((
                item.get("function", {}).get("name")
                for item in request.get("tools", [])
                if isinstance(item, dict)
                and isinstance(item.get("function"), dict)
                and item["function"].get("name", "").endswith("local_ai_status")
            ), None)
            repo_tool = next((
                item.get("function", {}).get("name")
                for item in request.get("tools", [])
                if isinstance(item, dict)
                and isinstance(item.get("function"), dict)
                and item["function"].get("name", "").endswith("local_ai_repo")
            ), None)
            execute_tool = next((
                item.get("function", {}).get("name")
                for item in request.get("tools", [])
                if isinstance(item, dict)
                and isinstance(item.get("function"), dict)
                and item["function"].get("name") == "execute"
            ), None)
            selected_tool = (repo_tool if live_hub_status else status_tool) or execute_tool
            model_turns.append({
                "model": request.get("model"), "stream": request.get("stream"),
                "tools": observed.get("tools"), "selected_tool": selected_tool,
                "previous_tool_result": previous_tool_result,
                "tool_results": [str(message.get("content", ""))[:500]
                                 for message in request_messages if message.get("role") == "tool"],
            })
            if selected_tool == repo_tool and repo_tool:
                tool_arguments = {"action": "search", "query": "handle_hub_mcp_request", "limit": 3}
            elif selected_tool == status_tool and status_tool:
                tool_arguments = {}
            else:
                tool_arguments = {
                    "code": 'return await tools["local-ai-hub"].local_ai_status({detail: "brief"})'
                }
            if request.get("stream") is True:
                if selected_tool and not previous_tool_result:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":"fake-model","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":"fake-model","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call-status","type":"function","function":{"name":selected_tool,"arguments":json.dumps(tool_arguments,separators=(",",":"))}}]},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":"fake-model","choices":[{"index":0,"delta":{},"finish_reason":"tool_calls"}]},
                    ]
                else:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":"fake-model","choices":[{"index":0,"delta":{"role":"assistant","content":"managed ok"},"finish_reason":None}]},
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                         "model":"fake-model","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]},
                    ]
                chunks.append({
                    "id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                    "model":"fake-model","choices":[],"usage":{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3},
                })
                response = b"".join(
                    b"data: " + json.dumps(chunk, separators=(",", ":")).encode("utf-8") + b"\n\n"
                    for chunk in chunks
                ) + b"data: [DONE]\n\n"
                content_type = "text/event-stream; charset=utf-8"
            else:
                message = ({
                    "role": "assistant", "tool_calls": [{
                        "id": "call-status", "type": "function",
                        "function": {"name": selected_tool, "arguments": json.dumps(tool_arguments)},
                    }],
                } if selected_tool and not previous_tool_result else {
                    "role": "assistant", "content": "managed ok",
                })
                finish_reason = "tool_calls" if "tool_calls" in message else "stop"
                response = json.dumps({
                    "id": "chatcmpl-test", "object": "chat.completion", "created": 0,
                    "model": "fake-model", "choices": [{
                        "index": 0, "message": message, "finish_reason": finish_reason,
                    }],
                }).encode("utf-8")
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
            observed["response_sent"] = True

        def do_GET(self):
            observed["path"] = self.path
            observed["agent"] = self.headers.get("X-LocalAI-Agent")
            observed["authorization"] = self.headers.get("Authorization")
            response = b'{"status":"ok"}'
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
    session = None
    live_hub_client = None
    task_app = None
    task_api = None
    task_api_thread = None
    task_state_temp = None
    repo_search_failures: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="lah-opencode-managed-roundtrip-") as temp_root:
            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            project = Path(temp_root) / "project-source"
            project.mkdir()
            subprocess.run(["git", "-C", str(project), "init", "--quiet"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.name", "OpenCode E2E"], check=True)
            subprocess.run(["git", "-C", str(project), "config", "user.email", "opencode-e2e@example.invalid"], check=True)
            (project / "README.md").write_text("managed OpenCode project\n", encoding="utf-8")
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
            subprocess.run(["git", "-C", str(project), "add", "README.md"], check=True)
            subprocess.run(["git", "-C", str(project), "add", "test_receipt_check.py"], check=True)
            subprocess.run(["git", "-C", str(project), "add", ".local-ai.toml"], check=True)
            subprocess.run(["git", "-C", str(project), "commit", "--quiet", "-m", "fixture"], check=True)
            project_workspace = session.prepare_workspace(project)
            from local_ai_hub import http_server
            from local_ai_hub.agent_identity import ScopeContext
            from local_ai_hub.agent_tasks import GoalContract
            from local_ai_hub.app import LocalAIApp
            from local_ai_hub.opencode_pipe_broker import make_hub_goal_handler
            from local_ai_hub.project_config import resolve_project_context
            from local_ai_hub.state_paths import configured_state_dir

            task_api = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
            task_state_temp = tempfile.TemporaryDirectory(prefix="lah-opencode-task-state-")
            task_config = Path(temp_root) / "task-hub.toml"
            task_config.write_text(
                "[local_ai_hub]\nconfig_schema_version = 1\n\n"
                f"[server]\nbind = \"127.0.0.1\"\nport = {task_api.server_address[1]}\n"
                f"state_dir = {json.dumps(Path(task_state_temp.name).as_posix())}\n\n"
                "[agent_state]\nenabled = true\n\n"
                f"[security]\nallowed_roots = [{json.dumps(project_workspace.as_posix())}]\n",
                encoding="utf-8",
            )
            task_app = LocalAIApp(str(task_config))
            monkeypatch.setattr(http_server, "APP", task_app)
            task_api_thread = threading.Thread(target=task_api.serve_forever, daemon=True)
            task_api_thread.start()
            task_root = str(project_workspace)
            task_session_id = "ses_pipe_e2e"
            task_id = "task_pipe_e2e"
            project_context = resolve_project_context(task_root, configured_state_dir(task_app.config))
            task_app.agent_tasks.create(
                GoalContract(
                    goal="Managed OpenCode task lifecycle",
                    acceptance_criteria=("required-receipt",),
                ),
                ScopeContext(
                    repository_id=project_context.coordination_id,
                    session_id=task_session_id,
                    task_id=task_id,
                ),
                task_id=task_id,
                actor="opencode-local",
                repo_root=task_root,
            )
            receipt_session_id = "ses_pipe_receipt"
            receipt_task_id = "task_pipe_receipt"
            task_app.agent_tasks.create(
                GoalContract(
                    goal="Managed OpenCode receipt task",
                    acceptance_criteria=("receipt_test",),
                ),
                ScopeContext(
                    repository_id=project_context.coordination_id,
                    session_id=receipt_session_id,
                    task_id=receipt_task_id,
                ),
                task_id=receipt_task_id,
                actor="opencode-local",
                repo_root=task_root,
            )
            sync_plan_checkpoint = task_app.agent_tasks._sync_project_plan_checkpoint

            def fail_active_plan_projection(task_state):
                if task_state.task_id == task_id and task_state.status.value == "active":
                    raise RuntimeError("injected post-commit plan projection failure")
                return sync_plan_checkpoint(task_state)

            monkeypatch.setattr(
                task_app.agent_tasks, "_sync_project_plan_checkpoint", fail_active_plan_projection,
            )
            goal_handler = make_hub_goal_handler(
                hub_port=task_api.server_address[1], goal_root=task_root, actor="opencode-local", timeout=10,
            )
            if live_hub_status:
                from local_ai_hub import mcp_server
                from local_ai_hub.client import HubClient
                from mcp.server.lowlevel.server import request_ctx
                from types import SimpleNamespace

                live_hub_port = int(os.environ.get("LOCAL_AI_HUB_OPENCODE_LIVE_STATUS_PORT", "11435"))
                live_config = Path(temp_root) / "live-hub.toml"
                live_config.write_text(
                    f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nport = {live_hub_port}\nbind = "127.0.0.1"\n',
                    encoding="utf-8",
                )
                live_hub_client = HubClient(config_path=str(live_config), auto_start=False)
                monkeypatch.setattr(mcp_server, "CLIENT", live_hub_client)

                def status_handler():
                    status = mcp_server._local_ai_status(detail="brief")
                    mcp_calls.append(status)
                    return status

                def repo_search_handler(*, query, limit, metadata):
                    token = request_ctx.set(SimpleNamespace(meta=metadata))
                    try:
                        _contents, result = asyncio.run(mcp_server._compact_mcp_call_tool(
                            "local_ai_repo", {
                                "action": "search", "root": str(Path(__file__).resolve().parents[1]),
                                "query": query, "limit": limit, "search_mode": "lexical",
                            },
                        ))
                        return result
                    except Exception as exc:
                        repo_search_failures.append(f"{type(exc).__name__}: {exc}")
                        raise
                    finally:
                        request_ctx.reset(token)
            else:
                status_handler = lambda: mcp_calls.append({
                    "success": True, "hub_online": True, "version": "test",
                }) or mcp_calls[-1]
                repo_search_handler = lambda **_kwargs: {
                    "success": True, "root": str(Path(__file__).resolve().parents[1]), "results": [],
                }
            session.start_pipe_listener(
                hub_port=hub.server_port,
                mcp_status_handler=status_handler,
                mcp_repo_search_handler=repo_search_handler,
                mcp_goal_handler=goal_handler, mcp_goal_root=task_root,
                io_timeout=30,
            )
            node = shutil.which("node")
            assert node
            bridge_source = Path(__file__).resolve().parents[1] / "tools" / "opencode_pipe_client.cjs"
            bridge_copy = stage / "opencode_pipe_client.cjs"
            shutil.copy2(bridge_source, bridge_copy)
            mcp_source = Path(__file__).resolve().parents[1] / "tools" / "opencode_pipe_mcp.cjs"
            mcp_copy = stage / "opencode_pipe_mcp.cjs"
            shutil.copy2(mcp_source, mcp_copy)
            plugin_adapter_dir = stage / "tools"
            plugin_adapter_dir.mkdir()
            shutil.copy2(mcp_source, plugin_adapter_dir / "opencode_pipe_mcp.cjs")
            goal_plugin = stage / "tools" / "opencode_goal"
            shutil.copytree(Path(__file__).resolve().parents[1] / "tools" / "opencode_goal", goal_plugin)
            hub_plugin = stage / "plugins" / "opencode" / "local-ai-hub"
            shutil.copytree(
                Path(__file__).resolve().parents[1] / "plugins" / "opencode" / "local-ai-hub",
                hub_plugin,
            )
            mcp_loader = (
                "const fs=require('node:fs'),Module=require('node:module');"
                "const file=process.argv[1],adapter=new Module(file);"
                "adapter.filename=file;adapter.paths=module.paths;"
                "adapter._compile(fs.readFileSync(file,'utf8'),file);adapter.exports.runCli();"
            )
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
            status_script = f"""
const http=require('node:http');
const req=http.get({{host:'127.0.0.1',port:{bridge_port},path:'/api/live/status?light=1'}},res=>{{
  const chunks=[];
  res.on('data',chunk=>chunks.push(chunk));
  res.on('end',()=>process.exit(res.statusCode===200&&Buffer.concat(chunks).toString()==='{{"status":"ok"}}'?0:94));
}});
req.setTimeout(5000,()=>req.destroy());
req.on('error',()=>process.exit(95));
"""
            # Keep unrelated bridge preflights out of the live MCP session.
            if not live_hub_status:
                status_pid = session.launch(node, ["-e", status_script], environment)
                assert session.wait_child(status_pid, 10_000) == 0
                assert observed == {
                    "path": "/api/live/status?light=1",
                    "agent": "opencode",
                    "authorization": None,
                }
                observed.clear()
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
            if not live_hub_status:
                client_pid = session.launch(node, ["-e", client_script], environment)
                assert session.wait_child(client_pid, 15_000) == 0, (
                    f"request child failed; listener={session.pipe_error}; Hub={observed}"
                )
                assert bridge_pid in [child.pid for child in session.processes]
                assert observed == {
                    "path": "/api/chat/completions", "body": b"{}", "response_sent": True,
                }
                observed.clear()
            http_script = f"""
const http=require('node:http');
const req=http.request({{host:'127.0.0.1',port:{bridge_port},method:'POST',path:'/api/chat/completions',headers:{{'Content-Type':'application/json','Content-Length':2}}}},res=>{{
  const chunks=[];
  res.on('data',chunk=>chunks.push(chunk));
  res.on('end',()=>{{
    try {{ process.exit(res.statusCode===200&&JSON.parse(Buffer.concat(chunks).toString()).choices?.[0]?.message?.content==='managed ok'?0:93); }}
    catch {{ process.exit(93); }}
  }});
}});
req.setTimeout(8000,()=>req.destroy());
req.on('error',()=>process.exit(94));
req.end('{{}}');
"""
            if not live_hub_status:
                http_pid = session.launch(node, ["-e", http_script], environment)
                assert session.wait_child(http_pid, 15_000) == 0, (
                    f"Node HTTP request child failed; listener={session.pipe_error}; Hub={observed}"
                )
                assert observed == {
                    "path": "/api/chat/completions", "body": b"{}", "response_sent": True,
                }
            mcp_probe_path = stage / "mcp-sidecar-probe.json"
            mcp_probe_script = r"""
const fs=require('node:fs');
const goalRoot=process.argv[4],repoRoot=process.argv[5],taskId='task_pipe_e2e',sessionId='ses_pipe_e2e';
const clientInstanceID='0123456789abcdef0123456789abcdef';
const requests=[
  {jsonrpc:'2.0',id:1,method:'initialize',params:{protocolVersion:'2025-11-25',capabilities:{},clientInfo:{name:'probe',version:'1'}}},
  {jsonrpc:'2.0',id:2,method:'tools/list',params:{}},
  {jsonrpc:'2.0',id:3,method:'tools/call',params:{name:'local_ai_status',arguments:{detail:'brief'}}},
  {jsonrpc:'2.0',id:4,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'get',root:goalRoot,task_id:taskId,session_id:sessionId},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}},
  {jsonrpc:'2.0',id:5,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'claim',root:goalRoot,task_id:taskId},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}},
  {jsonrpc:'2.0',id:6,method:'tools/call',params:{name:'local_ai_repo',arguments:{action:'search',query:'handle_hub_mcp_request',limit:3},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}},
];
(async()=>{
 try {
  const Module=require('node:module'),file=process.argv[1],adapter=new Module(file);
  adapter.filename=file;adapter.paths=module.paths;
  adapter._compile(fs.readFileSync(file,'utf8'),file);
  const {forwardMcpMessage}=adapter.exports;
  const responses=[];
  for(const request of requests)responses.push(await forwardMcpMessage(process.argv[2],request));
  const claim=responses[4].result?.structuredContent;
  const repo=responses[5].result?.structuredContent;
  const resume={jsonrpc:'2.0',id:7,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'resume',root:goalRoot,task_id:taskId,session_id:sessionId,reason:'managed AppContainer acceptance',attempt_fence:claim?.attempt_fence,expected_binding:{goal:'Managed OpenCode task lifecycle',session_id:sessionId},expected_root:goalRoot,expected_criteria:['required-receipt'],idempotency_key:'resume-'+taskId},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}};
  responses.push(await forwardMcpMessage(process.argv[2],resume));
  const resumed=responses[6].result?.structuredContent;
  const complete={jsonrpc:'2.0',id:8,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'complete',root:goalRoot,task_id:taskId,expected_criteria:['required-receipt'],expected_binding:{goal:'Managed OpenCode task lifecycle',session_id:sessionId},attempt_fence:resumed?.attempt_fence},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}};
  responses.push(await forwardMcpMessage(process.argv[2],complete));
  const completion=responses[7].result?.structuredContent;
  const cancel={jsonrpc:'2.0',id:9,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'transition',root:goalRoot,task_id:taskId,session_id:sessionId,status:'cancelled',reason:'managed AppContainer acceptance complete',expected_binding:{goal:'Managed OpenCode task lifecycle',session_id:sessionId},attempt_fence:completion?.attempt_fence},_meta:{'ai.opencode/sessionID':sessionId,'ai.opencode/clientInstanceID':clientInstanceID}}};
  responses.push(await forwardMcpMessage(process.argv[2],cancel));
  const receiptTaskId='task_pipe_receipt',receiptSessionId='ses_pipe_receipt';
  const receiptMeta={'ai.opencode/sessionID':receiptSessionId,'ai.opencode/clientInstanceID':clientInstanceID};
  const receiptGet=await forwardMcpMessage(process.argv[2],{jsonrpc:'2.0',id:10,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'get',root:goalRoot,task_id:receiptTaskId,session_id:receiptSessionId},_meta:receiptMeta}});
  const receiptClaim=await forwardMcpMessage(process.argv[2],{jsonrpc:'2.0',id:11,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'claim',root:goalRoot,task_id:receiptTaskId},_meta:receiptMeta}});
  const receiptResume=await forwardMcpMessage(process.argv[2],{jsonrpc:'2.0',id:12,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'resume',root:goalRoot,task_id:receiptTaskId,session_id:receiptSessionId,reason:'receipt acceptance',attempt_fence:receiptClaim.result?.structuredContent?.attempt_fence,expected_binding:{goal:'Managed OpenCode receipt task',session_id:receiptSessionId},expected_root:goalRoot,expected_criteria:['receipt_test'],idempotency_key:'resume-'+receiptTaskId},_meta:receiptMeta}});
  const receiptCommand=await forwardMcpMessage(process.argv[2],{jsonrpc:'2.0',id:13,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'project_command',root:goalRoot,task_id:receiptTaskId,session_id:receiptSessionId,alias:'receipt_test',request_id:'c'.repeat(32),attempt_fence:receiptResume.result?.structuredContent?.attempt_fence},_meta:receiptMeta}});
  const receiptResult=receiptCommand.result?.structuredContent;
  const receiptComplete=await forwardMcpMessage(process.argv[2],{jsonrpc:'2.0',id:14,method:'tools/call',params:{name:'local_ai_goal',arguments:{action:'complete',root:goalRoot,task_id:receiptTaskId,expected_criteria:['receipt_test'],expected_binding:{goal:'Managed OpenCode receipt task',session_id:receiptSessionId},attempt_fence:receiptResult?.attempt_fence??receiptResume.result?.structuredContent?.attempt_fence},_meta:receiptMeta}});
  responses.push(receiptGet,receiptClaim,receiptResume,receiptCommand,receiptComplete);
  const evidence={responses};
  fs.writeFileSync(process.argv[3],JSON.stringify(evidence));
  const goalGet=responses[3].result?.structuredContent,goalClaim=responses[4].result?.structuredContent,goalResume=responses[6].result?.structuredContent,goalComplete=responses[7].result?.structuredContent,goalCancel=responses[8].result?.structuredContent;
  const taskGet=receiptGet.result?.structuredContent,taskClaim=receiptClaim.result?.structuredContent,taskResume=receiptResume.result?.structuredContent,taskCommand=receiptCommand.result?.structuredContent,taskComplete=receiptComplete.result?.structuredContent;
  const checks={
    response_count:responses.length===14,
    protocol:responses[0].result?.protocolVersion==='2025-11-25',
    status_tool:responses[1].result?.tools?.some(tool=>tool.name==='local_ai_status'),
    goal_tool:responses[1].result?.tools?.some(tool=>tool.name==='local_ai_goal'),
    repo_tool:responses[1].result?.tools?.some(tool=>tool.name==='local_ai_repo'),
    repo_result:repo?.success===true&&repo?.root===repoRoot,
    status_result:Boolean(responses[2].result?.structuredContent),
    task_session:goalGet?.task?.context?.session_id===sessionId,
    claim_fence:goalClaim?.success===true&&Boolean(goalClaim?.attempt_fence?.fencing_token),
    resume_reconciles:goalResume?.error_code==='task_plan_checkpoint_sync_failed'&&goalResume?.mutation_applied===true&&
      goalResume?.outcome_unknown===false&&goalResume?.reconciliation_required===true&&Boolean(goalResume?.attempt_fence?.fencing_token),
    completion_fails_closed:goalComplete?.success===false&&Boolean(goalComplete?.attempt_fence?.fencing_token),
    cancellation:goalCancel?.success===true&&goalCancel?.task?.status==='cancelled',
    receipt_session:taskGet?.task?.context?.session_id===receiptSessionId,
    receipt_claim:taskClaim?.success===true,
    receipt_resume:taskResume?.success===true,
    receipt_command:taskCommand?.success===true,
    receipt_complete:taskComplete?.success===true&&taskComplete?.task?.status==='completed',
  };
  if(Object.values(checks).some(passed=>!passed)){
    fs.writeFileSync(process.argv[3],JSON.stringify({responses,checks}));
    process.exit(93);
  }
 } catch(error) {
  fs.writeFileSync(process.argv[3],JSON.stringify({error:String(error&&error.stack||error)}));
  process.exitCode=1;
 }
})();
"""
            if not live_hub_status:
                # Keep the real OpenCode client first on its pipe; the raw probe runs in isolated mode.
                mcp_probe_pid = session.launch(
                    node, ["-e", mcp_probe_script, str(mcp_copy), str(bridge_port), str(mcp_probe_path), task_root, str(Path(__file__).resolve().parents[1])], environment,
                )
                mcp_probe_exit = session.wait_child(mcp_probe_pid, 45_000)
                assert mcp_probe_path.is_file(), f"AppContainer MCP probe produced no evidence file; exit={mcp_probe_exit}; listener={session.pipe_error!r}"
                mcp_probe = json.loads(mcp_probe_path.read_text(encoding="utf-8"))
                assert mcp_probe_exit == 0, (
                    f"AppContainer MCP sidecar probe failed: {mcp_probe!r}; "
                    f"repo_search_failures={repo_search_failures!r}; "
                    f"requests={[item.get('params', {}).get('name') for item in mcp_requests]!r}; "
                    f"pipe_requests={pipe_request_lines!r}; pipe_read_failures={pipe_read_failures!r}; "
                    f"responses={[(item['method'], item['status']) for item in mcp_responses]!r}; "
                    f"listener={session.pipe_error!r}"
                )
                assert [item["method"] for item in mcp_requests] == [
                    "initialize", "tools/list", *(["tools/call"] * 12),
                ]
                assert len(mcp_calls) == 1 and mcp_calls[0]["hub_online"] is True
                probe_responses = mcp_probe["responses"]
                assert probe_responses[3]["result"]["structuredContent"]["task"]["context"]["session_id"] == task_session_id
                assert probe_responses[4]["result"]["structuredContent"]["task"]["status"] == "planned"
                repo_result = probe_responses[5]["result"]["structuredContent"]
                assert repo_result["success"] is True
                assert repo_result["root"] == str(Path(__file__).resolve().parents[1])
                assert probe_responses[6]["result"]["structuredContent"]["success"] is False
                assert probe_responses[6]["result"]["structuredContent"]["mutation_applied"] is True
                assert probe_responses[6]["result"]["structuredContent"]["outcome_unknown"] is False
                assert probe_responses[6]["result"]["structuredContent"]["reconciliation_required"] is True
                assert probe_responses[6]["result"]["structuredContent"]["attempt_fence"]["fencing_token"]
                assert probe_responses[7]["result"]["structuredContent"]["success"] is False
                assert probe_responses[7]["result"]["structuredContent"]["attempt_fence"]["fencing_token"]
                assert probe_responses[8]["result"]["structuredContent"]["task"]["status"] == "cancelled"
                assert task_app.agent_tasks.get(task_id).status.value == "cancelled"
            mcp_requests.clear()
            mcp_responses.clear()
            mcp_calls.clear()
            pipe_request_lines.clear()
            observed.clear()

            from tools.opencode_local import _DEFAULT_EXECUTABLE

            opencode = shutil.which("opencode") or str(_DEFAULT_EXECUTABLE)
            assert opencode and os.path.isfile(opencode), "OpenCode 2.2.5 executable is unavailable"
            staged_opencode = stage / "opencode.exe"
            shutil.copy2(opencode, staged_opencode)
            config_dir = stage / "xdg-config" / "opencode"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "opencode.json"
            config_path.write_text(json.dumps({
                "plugins": [{"package": str(goal_plugin), "options": {
                    "hubURL": f"http://127.0.0.1:{bridge_port}", "actor": "opencode-local",
                }}],
                "providers": {
                    "local-ai-hub": {
                        "name": "Local AI Hub",
                        "package": "@opencode/ai/providers/openai-compatible",
                        "settings": {"baseURL": f"http://127.0.0.1:{bridge_port}/api"},
                        "headers": {"X-LocalAI-Agent": "opencode"},
                        "models": {"fake-model": {
                            "name": "Fake model",
                            "modelID": "fake-model",
                            "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                            "limit": {"context": 32768, "output": 1024},
                        }},
                    },
                },
                "model": "local-ai-hub/fake-model",
                "permissions": [{
                    "action": "local-ai-hub_local_ai_status", "resource": "*", "effect": "allow",
                }, {
                    "action": "local-ai-hub_local_ai_repo", "resource": "*", "effect": "allow",
                }],
                "mcp": {"servers": {"local-ai-hub": {
                    "type": "local",
                    "command": [node, "-e", mcp_loader, str(mcp_copy), str(bridge_port)],
                    "environment": {},
                    "protocol": "legacy",
                    "codemode": False,
                    "timeout": {"startup": 10000, "catalog": 10000},
                }}},
            }), encoding="utf-8")
            opencode_environment = {
                **environment,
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
            with socket.socket() as port_socket:
                port_socket.bind(("127.0.0.1", 0))
                opencode_server_port = port_socket.getsockname()[1]
            mcp_ready_path = stage / "opencode-mcp-ready"
            opencode_result_path = stage / "opencode-run-result.json"
            opencode_server_log = stage / "opencode-server.log"
            opencode_mcp_list_log = stage / "opencode-command-list.log"
            opencode_client_log = stage / "opencode-client.log"
            opencode_runner = r"""
const fs=require('node:fs'),http=require('node:http'),{spawn}=require('node:child_process');
const [executable,port,readyPath,resultPath,serverLog,mcpListLog,clientLog,prompt]=process.argv.slice(1);
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function start(args,logPath,extraEnv={}){
  const fd=fs.openSync(logPath,'w');
  const child=spawn(executable,args,{env:{...process.env,...extraEnv},stdio:['ignore',fd,fd],windowsHide:true});
  child.once('error',error=>fs.appendFileSync(logPath,'\\n'+String(error&&error.stack||error)));
  return child;
}
function exitOf(child){return new Promise((resolve,reject)=>{
  child.once('error',reject);
  child.once('exit',(code,signal)=>resolve({code,signal}));
});}
(async()=>{
  let server;
  try{
    server=start(['serve','--hostname','127.0.0.1','--port',port,'--print-logs','--log-level','debug'],serverLog);
    const serverExit=exitOf(server);
    const deadline=Date.now()+30000;
    while(!fs.existsSync(serverLog)||!fs.readFileSync(serverLog,'utf8').includes('server listening')){
      if(server.exitCode!==null)throw new Error('OpenCode serve exited before MCP catalog was ready');
      if(Date.now()>=deadline)throw new Error('timed out waiting for managed MCP catalog');
      await delay(25);
    }
    const passwordLine=fs.readFileSync(serverLog,'utf8').split(String.fromCharCode(10)).find(line=>line.startsWith('server password '));
    const password=passwordLine?.slice('server password '.length);
    if(!password)throw new Error('OpenCode server did not expose its isolated client credential');
    const clientEnvironment={OPENCODE_SERVER_PASSWORD:password};
    const auth='Basic '+Buffer.from(`opencode:${password}`).toString('base64');
    const query=new URLSearchParams({'location[directory]':process.cwd()});
    const readMcp=()=>new Promise((resolve,reject)=>{
      const request=http.get({host:'127.0.0.1',port,path:`/api/mcp?${query}`,headers:{Authorization:auth}},response=>{
        const chunks=[];response.on('data',chunk=>chunks.push(chunk));
        response.on('end',()=>resolve({status:response.statusCode,body:Buffer.concat(chunks).toString('utf8')}));
      });
      request.setTimeout(3000,()=>request.destroy(new Error('OpenCode MCP API timed out')));
      request.on('error',reject);
    });
    const readCommands=()=>new Promise((resolve,reject)=>{
      const request=http.get({host:'127.0.0.1',port,path:`/api/command?${query}`,headers:{Authorization:auth}},response=>{
        const chunks=[];response.on('data',chunk=>chunks.push(chunk));
        response.on('end',()=>resolve({status:response.statusCode,body:Buffer.concat(chunks).toString('utf8')}));
      });
      request.setTimeout(3000,()=>request.destroy(new Error('OpenCode command API timed out')));
      request.on('error',reject);
    });
    const postJson=(path,body)=>new Promise((resolve,reject)=>{
      const payload=Buffer.from(JSON.stringify(body));
      const request=http.request({host:'127.0.0.1',port,path,method:'POST',headers:{
        Authorization:auth,'Content-Type':'application/json','Content-Length':payload.length,
      }},response=>{
        const chunks=[];response.on('data',chunk=>chunks.push(chunk));
        response.on('end',()=>resolve({status:response.statusCode,body:Buffer.concat(chunks).toString('utf8')}));
      });
      request.setTimeout(5000,()=>request.destroy(new Error('OpenCode session command API timed out')));
      request.on('error',reject);request.end(payload);
    });
    let commandApiResult,mcpApiResult;
    while(Date.now()<deadline){
      try{commandApiResult=await readCommands();}catch(error){commandApiResult={error:String(error)};}
      try{mcpApiResult=await readMcp();}catch(error){mcpApiResult={error:String(error)};}
      fs.writeFileSync(mcpListLog,JSON.stringify(commandApiResult));
      if(commandApiResult.status===200&&/"name"\s*:\s*"local-ai-goal"/.test(commandApiResult.body)&&
         mcpApiResult.status===200&&mcpApiResult.body.includes('local-ai-hub')&&mcpApiResult.body.includes('connected'))break;
      if(server.exitCode!==null)throw new Error('OpenCode serve exited before Hub command and MCP registration');
      await delay(100);
    }
    fs.writeFileSync(resultPath+'.commands',JSON.stringify(commandApiResult));
    fs.writeFileSync(resultPath+'.mcp',JSON.stringify(mcpApiResult));
    if(commandApiResult?.status!==200||!/"name"\s*:\s*"local-ai-goal"/.test(commandApiResult.body)||
       mcpApiResult?.status!==200||!mcpApiResult.body.includes('local-ai-hub')||!mcpApiResult.body.includes('connected'))
      throw new Error('OpenCode did not register Hub goal command and MCP server');
    const sessionResult=await postJson('/api/session',{title:'Managed goal status acceptance'});
    if(sessionResult.status!==200)throw new Error(`OpenCode session creation failed: ${JSON.stringify(sessionResult)}`);
    const sessionID=JSON.parse(sessionResult.body)?.data?.id;
    if(typeof sessionID!=='string'||!sessionID)throw new Error(`OpenCode session response omitted ID: ${sessionResult.body}`);
    const goalStatusResult=await postJson(`/api/session/${encodeURIComponent(sessionID)}/command`,{
      name:'local-ai-goal',text:'status',
    });
    fs.writeFileSync(resultPath+'.goal-status',JSON.stringify(goalStatusResult));
    const goalStatusError=goalStatusResult.status===500?JSON.parse(goalStatusResult.body):null;
    if(goalStatusError?._tag!=='CommandExecutionError'||!goalStatusError.message?.includes('NO_GOAL'))
      throw new Error(`OpenCode /local-ai-goal status command did not report the isolated empty-goal state: ${JSON.stringify(goalStatusResult)}`);
    while(!fs.existsSync(readyPath)){
      if(server.exitCode!==null)throw new Error('OpenCode serve exited before client run');
      if(Date.now()>=deadline)throw new Error('timed out waiting for managed MCP acceptance');
      await delay(25);
    }
    const client=start(['--server',`http://127.0.0.1:${port}`,'--print-logs','--log-level','debug',
      'run','--model','local-ai-hub/fake-model','--format','json',prompt],clientLog,clientEnvironment);
    const result=await exitOf(client);
    if(result.code!==0)throw new Error(`OpenCode run exited ${result.code} (${result.signal||'no signal'})`);
    server.kill();
    await serverExit;
    fs.writeFileSync(resultPath,JSON.stringify({ok:true,clientExit:result.code,cwd:process.cwd()}));
  }catch(error){
    if(server&&server.exitCode===null)server.kill();
    fs.writeFileSync(resultPath,JSON.stringify({ok:false,error:String(error&&error.stack||error)}));
    process.exitCode=1;
  }
})();
"""
            observed.clear()
            opencode_runner_pid = session.launch(
                node,
                ["-e", opencode_runner, str(staged_opencode), str(opencode_server_port),
                 str(mcp_ready_path), str(opencode_result_path), str(opencode_server_log),
                 str(opencode_mcp_list_log), str(opencode_client_log),
                 ("call local_ai_repo with action search, query handle_hub_mcp_request and limit 3, then respond with exactly managed ok"
                  if live_hub_status else "call local_ai_status, then respond with exactly managed ok")],
                opencode_environment,
            )
            mcp_deadline = time.monotonic() + 20
            while time.monotonic() < mcp_deadline and "tools/list" not in [
                item.get("method") for item in mcp_requests
            ]:
                time.sleep(0.05)
            assert "tools/list" in [item.get("method") for item in mcp_requests], (
                f"OpenCode did not load managed MCP catalog; requests={mcp_requests!r}; "
                f"server_log={opencode_server_log.read_text(encoding='utf-8', errors='replace') if opencode_server_log.exists() else None!r}; "
                f"command_list_log={opencode_mcp_list_log.read_text(encoding='utf-8', errors='replace') if opencode_mcp_list_log.exists() else None!r}; "
                f"runner_result={opencode_result_path.read_text(encoding='utf-8', errors='replace') if opencode_result_path.exists() else None!r}; "
                f"pipe_lines={pipe_request_lines[-12:]!r}; mcp_responses={mcp_responses[-8:]!r}; "
                f"pipe_read_failures={pipe_read_failures[-4:]!r}; listener={session.pipe_error!r}"
            )
            mcp_ready_path.write_text("ready", encoding="ascii")
            try:
                opencode_runner_exit = session.wait_child(opencode_runner_pid, 30_000)
            except TimeoutError as exc:
                server_log_text = opencode_server_log.read_text(encoding="utf-8", errors="replace") if opencode_server_log.exists() else ""
                mcp_transport_errors = [
                    line for line in server_log_text.splitlines()
                    if "Managed MCP request failed:" in line
                ]
                raise AssertionError(
                    f"managed OpenCode client timed out; mcp_requests={mcp_requests!r}; "
                    f"mcp_calls={mcp_calls!r}; model_turns={model_turns!r}; "
                    f"mcp_transport_errors={mcp_transport_errors!r}; "
                    f"pipe_requests={pipe_request_lines[-8:]!r}; pipe_read_failures={pipe_read_failures[-4:]!r}; "
                    f"mcp_responses={[(item['method'], item.get('name'), item['status'], item['body']) for item in mcp_responses[-8:]]!r}; "
                    f"listener={session.pipe_error!r}; "
                    f"commands_api={opencode_mcp_list_log.read_text(encoding='utf-8', errors='replace') if opencode_mcp_list_log.exists() else None!r}; "
                    f"client_log={opencode_client_log.read_text(encoding='utf-8', errors='replace') if opencode_client_log.exists() else None!r}"
                ) from exc
            run_result = json.loads(opencode_result_path.read_text(encoding="utf-8"))
            server_log_text = opencode_server_log.read_text(encoding="utf-8", errors="replace") if opencode_server_log.exists() else ""
            mcp_transport_errors = [
                line for line in server_log_text.splitlines()
                if "Managed MCP request failed:" in line
            ]
            assert not mcp_transport_errors, f"managed MCP transport reported errors: {mcp_transport_errors!r}"
            assert opencode_runner_exit == 0 and run_result.get("ok") is True, (
                f"managed OpenCode client failed: {run_result!r}; "
                f"server_log={opencode_server_log.read_text(encoding='utf-8', errors='replace') if opencode_server_log.exists() else None!r}; "
                f"client_log={opencode_client_log.read_text(encoding='utf-8', errors='replace') if opencode_client_log.exists() else None!r}"
            )
            assert Path(run_result["cwd"]).resolve() == project_workspace.resolve()
            command_list = json.loads(Path(str(opencode_result_path) + ".commands").read_text(encoding="utf-8"))
            assert command_list["status"] == 200 and re.search(r'"name"\s*:\s*"local-ai-goal"', command_list["body"]), command_list
            request = json.loads(observed["body"])
            assert observed.get("path") == "/api/chat/completions"
            assert request["model"] == "fake-model"
            expected_prompt = (
                "call local_ai_repo with action search, query handle_hub_mcp_request and limit 3, then respond with exactly managed ok"
                if live_hub_status else "call local_ai_status, then respond with exactly managed ok"
            )
            assert any(expected_prompt in str(message.get("content")) for message in request["messages"])
            assert any(
                item.get("method") == "initialize"
                and item.get("params", {}).get("clientInfo", {}).get("name") == "local-ai-hub-goal"
                for item in mcp_requests
            ), (
                f"OpenCode goal plugin did not initialize over the managed pipe: {mcp_requests!r}; "
                f"plugin_log={[line for line in opencode_server_log.read_text(encoding='utf-8', errors='replace').splitlines() if any(word in line.lower() for word in ('plugin', 'error', 'failed', 'goal'))][-20:] if opencode_server_log.exists() else None!r}"
            )
            model_hub_tools = [name for name in observed.get("tools", [])
                               if any(term in str(name).lower() for term in ("mcp", "hub", "local_ai"))]
            assert (not mcp_calls if live_hub_status else
                    len(mcp_calls) == 1 and mcp_calls[0]["hub_online"] is True), (
                f"mcp_calls={mcp_calls!r}; mcp_responses={mcp_responses!r}; "
                f"model_turns={model_turns!r}; "
                f"pipe_lines={pipe_request_lines[-8:]!r}; provider_tools={observed.get('tools')!r}; "
                f"model_hub_tools={model_hub_tools!r}; "
                f"pipe_read_failures={pipe_read_failures[-4:]!r}; "
                f"listener={session.pipe_error!r}"
            )
            if live_hub_status:
                repo_calls = [
                    item for item in mcp_requests
                    if item.get("method") == "tools/call"
                    and item.get("params", {}).get("name") == "local_ai_repo"
                ]
                assert len(repo_calls) == 1, mcp_requests
                repo_result = next(
                    (item["body"].get("result", {}).get("structuredContent")
                     for item in mcp_responses if item.get("method") == "tools/call"
                     and item.get("name") == "local_ai_repo"),
                    None,
                )
                assert isinstance(repo_result, dict), (
                    f"repo args={repo_calls[0].get('params', {}).get('arguments')!r}; "
                    f"repo metadata={repo_calls[0].get('params', {}).get('_meta')!r}; "
                    f"repo response={mcp_responses[-1].get('body')!r}; "
                    f"handler failures={repo_search_failures!r}"
                )
                assert repo_result["success"] is True, mcp_responses
                assert repo_result["root"] == str(Path(__file__).resolve().parents[1]), mcp_responses
            session.cancel()
            assert isinstance(session.export_workspace_patch(), bytes)
            staged_path = session.stage
            session.close()
            assert not staged_path.exists(), f"session stage was not removed: {staged_path}"
    finally:
        if session is not None:
            session.close()
        if live_hub_client is not None:
            live_hub_client.close()
        if task_api is not None:
            task_api.shutdown()
            task_api.server_close()
        if task_api_thread is not None:
            task_api_thread.join(timeout=3)
        if task_app is not None:
            task_app.close()
        if task_state_temp is not None:
            task_state_temp.cleanup()
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()


def test_managed_appcontainer_mcp_status_over_pipe_uses_real_handler(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from local_ai_hub import mcp_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession
    from mcp.server.lowlevel.server import request_ctx

    observed = {}
    goal_requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            observed["path"] = self.path
            body = json.dumps({
                "success": True, "hub_online": True, "version": "test",
                "hardware_profile": "standard", "capabilities": {}, "scheduler": {},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/search":
                observed["search_path"] = self.path
                observed["search_payload"] = payload
                result = {
                    "success": True, "root": payload["root"], "query": payload["query"],
                    "results": [{"path": "src/example.py", "text": "bounded match"}],
                    "total_matches": 1, "has_more": False,
                    "limit": payload["limit"], "offset": payload["offset"],
                }
            elif self.path == "/api/agent-state/tasks":
                goal_requests.append((payload, {key.lower(): value for key, value in self.headers.items()}))
                if payload["action"] == "get":
                    result = {"success": True, "task": {
                        "task_id": payload["task_id"], "status": "active", "owner": "opencode-local",
                        "repo_root": payload["root"], "context": {"session_id": payload["session_id"]},
                    }}
                elif payload["action"] == "claim":
                    result = {"success": True, "attempt_fence": {
                        "resource": "C:\\state\\agent_state.db", "work_id": payload["task_id"],
                        "attempt_id": "b" * 32,
                        "owner_id": f"{payload['owner']}:{payload['client_instance_id']}",
                        "fencing_token": 7, "expires_at": 9_999_999_999,
                        "scope_id": f"project:{payload['session_id']}",
                    }}
                else:
                    result = {"success": False, "terminal": True, "retryable": False}
            else:
                result = {"success": True}
            body = json.dumps(result).encode("utf-8")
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
            status_handler = lambda: mcp_server._local_ai_status(detail="brief")

            def repo_search_handler(*, query, limit, metadata):
                token = request_ctx.set(SimpleNamespace(meta=metadata))
                try:
                    _contents, result = asyncio.run(mcp_server._compact_mcp_call_tool(
                        "local_ai_repo", {
                            "action": "search", "root": temp_root,
                            "query": query, "limit": limit, "search_mode": "lexical",
                        },
                    ))
                    return result
                finally:
                    request_ctx.reset(token)

            session = ManagedAppContainerProcessSession.create()
            stage = session.stage
            session.start_pipe_listener(
                hub_port=hub.server_port, mcp_status_handler=status_handler,
                mcp_repo_search_handler=repo_search_handler,
                mcp_goal_root=temp_root, io_timeout=10,
            )
            node = shutil.which("node")
            assert node
            repo_root = Path(__file__).resolve().parents[1]
            bridge_copy = stage / "opencode_pipe_client.cjs"
            tools_stage = stage / "tools"
            tools_stage.mkdir(parents=True)
            shutil.copy2(repo_root / "tools" / "opencode_pipe_client.cjs", bridge_copy)
            shutil.copy2(repo_root / "tools" / "opencode_pipe_mcp.cjs", tools_stage / "opencode_pipe_mcp.cjs")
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
            bridge_pid = session.launch_bridge(node, ["-e", bridge_loader, str(bridge_copy)], environment)

            result_path = stage / "mcp-result.json"
            runner = (
                "const fs=require('node:fs'),{pathToFileURL}=require('node:url');"
                "const [hubPluginFile,resultFile,stage]=process.argv.slice(1);"
                "const progressFile=resultFile+'.progress';"
                "const progress=value=>fs.appendFileSync(progressFile,value+'\\n');"
                "progress('started');"
                "let mcp; (async()=>{try{"
                "const plugin=await import(pathToFileURL(hubPluginFile));"
                "const port=process.env.LOCAL_AI_PIPE_PORT;if(!/^[1-9][0-9]{0,4}$/.test(port??'')||Number(port)>65535)throw new Error('managed pipe port was not injected');"
                "const server={command:[process.execPath,stage+'/tools/opencode_pipe_mcp.cjs',port],cwd:stage,environment:{}};"
                "mcp=plugin.openMcp(server);"
                "const call=(name,args)=>mcp.request('tools/call',plugin.opencodeMcpCallParams(name,args,{sessionID:'ses_pipe_e2e'}));"
                "progress('initialize');const init=await mcp.request('initialize',{protocolVersion:'2025-11-25',capabilities:{},clientInfo:{name:'pipe-e2e',version:'1'}});"
                "mcp.notify('notifications/initialized');"
                "progress('list');const list=await mcp.request('tools/list',{});"
                "if(!list.tools?.some(t=>t.name==='local_ai_status'))throw new Error('status tool missing');"
                "if(!list.tools?.some(t=>t.name==='local_ai_repo'))throw new Error('repo tool missing');"
                "if(!list.tools?.some(t=>t.name==='local_ai_goal'))throw new Error('goal tool missing');"
                "progress('call');const status=await call('local_ai_status',{detail:'brief'});"
                "if(status.structuredContent?.hub_online!==true)throw new Error('status result not verified');"
                "progress('repo');const repo=await call('local_ai_repo',{action:'search',query:'pipe search',limit:3});"
                "if(repo.structuredContent?.results?.[0]?.path!=='src/example.py')throw new Error('repo result not verified');"
                f"const goal=await call('local_ai_goal',{{action:'get',root:{json.dumps(temp_root)},task_id:'task_pipe_e2e',session_id:'ses_pipe_e2e'}});"
                "if(goal.structuredContent?.task?.context?.session_id!=='ses_pipe_e2e')throw new Error('goal binding not verified');"
                f"const claim=await call('local_ai_goal',{{action:'claim',root:{json.dumps(temp_root)},task_id:'task_pipe_e2e'}});"
                "if(claim.structuredContent?.attempt_fence?.fencing_token!==7)throw new Error('task fence not verified');"
                "fs.writeFileSync(resultFile,JSON.stringify({success:true,protocol:init.protocolVersion,status:status.structuredContent,repo:repo.structuredContent,goal:goal.structuredContent,claim:claim.structuredContent,clientInstanceID:plugin.opencodeClientInstanceID}));"
                "}catch(error){fs.writeFileSync(resultFile,JSON.stringify({success:false,error:error?.stack??String(error)}));process.exitCode=96;}finally{if(mcp)await mcp.stop();}})();"
            )
            runner_pid = session.launch(
                # Node's AppContainer ESM realpath checks cannot query C:\\; preserve symlink identity in this harness.
                node, ["--preserve-symlinks", "-e", runner, str(plugin_copy), str(result_path), str(stage)], environment,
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
            assert [item[0]["action"] for item in goal_requests] == ["get", "claim"]
            assert goal_requests[0][0]["session_id"] == "ses_pipe_e2e"
            assert goal_requests[1][0]["client_instance_id"] == result["clientInstanceID"]
            assert re.fullmatch(r"[a-f0-9]{32}", result["clientInstanceID"])
            assert all("authorization" not in item[1] for item in goal_requests)
            assert observed == {
                "path": "/api/live/status?light=1",
                "search_path": "/api/search",
                "search_payload": {
                    "root": str(Path(temp_root).resolve()), "query": "pipe search",
                    "top_k": 12, "enrich": False, "limit": 3, "offset": 0,
                    "search_mode": "lexical",
                },
            }
            assert bridge_pid in [child.pid for child in session.processes]
    finally:
        if session is not None:
            session.close()
        if client is not None:
            client.close()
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
        bridge_script = (
            "require('node:fs').writeFileSync(process.env.LOCAL_AI_PIPE_PORT_FILE,'12345');"
            "setInterval(()=>{},1000)"
        )
        bridge_pid = session.launch_bridge(node, ["-e", bridge_script], common_environment)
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
        deadline = time.monotonic() + 5
        while not env_probe.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert env_probe.read_text(encoding="utf-8") == "False"
        session.cancel()
        assert session.state == "cancelled" and not session.processes
    finally:
        session.close()


def test_managed_appcontainer_cannot_bypass_named_pipe_with_direct_tcp():
    from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession

    node = shutil.which("node")
    assert node
    loopback_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    loopback_listener.bind(("127.0.0.1", 0))
    loopback_listener.listen(1)
    host_ip = next(
        (item[4][0] for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
         if not item[4][0].startswith("127.")),
        None,
    )
    if host_ip is None:
        loopback_listener.close()
        pytest.skip("no non-loopback IPv4 host address is available")
    interface_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    interface_listener.bind((host_ip, 0))
    interface_listener.listen(1)
    interface_listener.settimeout(2)
    with socket.create_connection(interface_listener.getsockname(), timeout=2):
        host_connection, _ = interface_listener.accept()
        host_connection.close()
    session = None
    try:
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
    from mcp.server.lowlevel.server import request_ctx
    from types import SimpleNamespace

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
            status_handler = lambda: mcp_server._local_ai_status(detail="brief")
            repo_root = Path(__file__).resolve().parents[1]

            def repo_search_handler(*, query, limit, metadata):
                token = request_ctx.set(SimpleNamespace(meta=metadata))
                try:
                    _contents, result = asyncio.run(mcp_server._compact_mcp_call_tool(
                        "local_ai_repo", {
                            "action": "search", "root": str(repo_root),
                            "query": query, "limit": limit, "search_mode": "lexical",
                        },
                    ))
                    return result
                finally:
                    request_ctx.reset(token)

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
            session.start_pipe_listener(
                hub_port=hub_port,
                mcp_status_handler=status_handler,
                mcp_repo_search_handler=repo_search_handler,
                io_timeout=10,
            )
            tools_stage = stage / "tools"
            tools_stage.mkdir(parents=True)
            shutil.copy2(repo_root / "tools" / "opencode_pipe_client.cjs", stage / "opencode_pipe_client.cjs")
            shutil.copy2(repo_root / "tools" / "opencode_pipe_mcp.cjs", tools_stage / "opencode_pipe_mcp.cjs")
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
            session.launch_bridge(node, ["-e", bridge_loader, str(stage / "opencode_pipe_client.cjs")], environment)

            result_path = stage / "live-status-result.json"
            runner = (
                "const fs=require('node:fs'),{pathToFileURL}=require('node:url');"
                "const [pluginFile,resultFile,stage]=process.argv.slice(1);let mcp;"
                "(async()=>{try{const plugin=await import(pathToFileURL(pluginFile));"
                "const port=process.env.LOCAL_AI_PIPE_PORT;"
                "const server={command:[process.execPath,stage+'/tools/opencode_pipe_mcp.cjs',port],cwd:stage,environment:{}};"
                "mcp=plugin.openMcp(server);"
                "const init=await mcp.request('initialize',{protocolVersion:'2025-11-25',capabilities:{},clientInfo:{name:'live-status-e2e',version:'1'}});"
                "mcp.notify('notifications/initialized');const list=await mcp.request('tools/list',{});"
                "if(!list.tools?.some(t=>t.name==='local_ai_status'))throw new Error('status tool missing');"
                "if(!list.tools?.some(t=>t.name==='local_ai_repo'))throw new Error('repo tool missing');"
                "const status=await mcp.request('tools/call',plugin.opencodeMcpCallParams('local_ai_status',{detail:'brief'},{sessionID:'ses_live_status'}));"
                "const repo=await mcp.request('tools/call',plugin.opencodeMcpCallParams('local_ai_repo',{action:'search',query:'handle_hub_mcp_request',limit:3},{sessionID:'ses_live_status'}));"
                "fs.writeFileSync(resultFile,JSON.stringify({protocol:init.protocolVersion,status:status.structuredContent,repo:repo.structuredContent,cwd:process.cwd()}));"
                "}catch(error){fs.writeFileSync(resultFile,JSON.stringify({error:error?.stack??String(error)}));process.exitCode=96;}"
                "finally{if(mcp)await mcp.stop();}})();"
            )
            runner_pid = session.launch(
                node, ["--preserve-symlinks", "-e", runner, str(plugin_copy), str(result_path), str(stage)], environment,
            )
            assert session.wait_child(runner_pid, 15_000) == 0
            result = json.loads(result_path.read_text(encoding="utf-8"))
            assert "error" not in result, result
            assert Path(result["cwd"]).resolve() == project_workspace.resolve()
            status = result["status"]
            assert status["success"] is True and status["hub_online"] is True, result
            assert isinstance(status.get("version"), str) and status["version"]
            assert result["repo"]["success"] is True
            assert result["repo"]["root"] == str(repo_root)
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


_MANAGED_WORKSPACE_TEST_BRIDGE = (
    "require('node:fs').writeFileSync(process.env.LOCAL_AI_PIPE_PORT_FILE,'12345');"
    "setInterval(()=>{},1000)"
)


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
        session.launch_bridge(node, ["-e", _MANAGED_WORKSPACE_TEST_BRIDGE], environment)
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
    powershell = shutil.which("powershell")
    assert node and powershell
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
        session.launch_bridge(node, ["-e", _MANAGED_WORKSPACE_TEST_BRIDGE], environment)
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


def test_managed_launcher_runs_real_opencode_through_pipe_and_cleans_session(monkeypatch):
    import importlib.util
    from types import SimpleNamespace

    observed: dict[str, object] = {"requests": [], "repo_roots": []}

    def fake_repo_status(root):
        observed["repo_roots"].append(root)
        return {"success": True, "root": root, "branch": "mcp-e2e", "is_git": True}

    real_listener = broker.WindowsOpenCodePipeListener

    def test_listener(**kwargs):
        kwargs["mcp_repo_status_handler"] = fake_repo_status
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

    # Exercise the real repo MCP handler while keeping its Hub HTTP client offline.
    monkeypatch.setattr(broker, "WindowsOpenCodePipeListener", test_listener)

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
                if "local_ai_repo" in tool_names and not tool_result_seen:
                    chunks = [
                        {"id":"chatcmpl-test","object":"chat.completion.chunk","created":0,
                          "model":request.get("model"),"choices":[{"index":0,"delta":{"role":"assistant","tool_calls":[{"index":0,"id":"call_repo_status","type":"function","function":{"name":"local_ai_repo","arguments":"{\"action\":\"git_status\"}"}}]},"finish_reason":None}]},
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
                opencode_args=[
                    "--print-logs", "--log-level", "error", "run", "--standalone",
                    "--format", "json", "call local_ai_repo git_status, then report its branch",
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
            assert first_request["model"] == "auto"
            assert first_request.get("root") == str(project_root.resolve())
            assert any(
                tool.get("function", {}).get("name") == "local_ai_repo"
                for request in requests for tool in request.get("tools", [])
            ), f"local_ai_repo tool was not advertised in model requests: {requests}"
            assert observed["repo_roots"] == [str(project_root.resolve())]
            tool_messages = [
                message for request in requests for message in request.get("messages", [])
                if message.get("role") == "tool"
            ]
            assert len(tool_messages) == 1
            assert "mcp-e2e" in str(tool_messages[0].get("content", ""))
            assert any("call local_ai_repo git_status" in str(message.get("content"))
                       for message in first_request["messages"])
            assert int(observed.get("request_count", 0)) >= 2
            assert observed.get("response_sent_count") == observed.get("request_count")
            assert observed.get("model") == "auto"
            assert observed.get("stream") is True
    finally:
        hub.shutdown()
        hub_thread.join(timeout=2)
        hub.server_close()
