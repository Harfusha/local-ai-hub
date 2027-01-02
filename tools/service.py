from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import time
import ipaddress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
INSTALL_ROOT_ENV = "LOCAL_AI_INSTALL_ROOT"
WINDOWS_RUN_COMMAND_MAX_UTF16_UNITS = 260
sys.path.insert(0, str(ROOT))
from tools.service_entry import _service_source

# Match the managed entrypoint's installed wheel or editable checkout selection.
sys.path.insert(0, str(_service_source(ROOT)))
from local_ai_hub.config import load_config
from local_ai_hub.client import HubClient
from local_ai_hub.process_utils import (
    find_listening_pid,
    hidden_run_kwargs,
    process_identity,
    pid_alive,
    process_owner_record,
    process_owner_state,
    process_parent_pid,
    terminate_owned_process,
)
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.startup_timing import startup_wait_seconds

ROOT_CONFIG = ROOT / "config.toml"
CFG = load_config(os.environ.get("LOCAL_AI_CONFIG") or (str(ROOT_CONFIG) if ROOT_CONFIG.is_file() else None))
_ACTIVE_CONFIG = Path(str(CFG.get("_config_path", ""))).expanduser()
_ACTIVE_CONFIG_ARG = str(_ACTIVE_CONFIG) if _ACTIVE_CONFIG.is_file() else None
STATE = Path(CFG["server"]["state_dir"])
STATE.mkdir(parents=True, exist_ok=True)
DISABLED = STATE / "service.disabled"
MANAGED = STATE / "service.managed"
_venv_py = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PY = _venv_py if _venv_py.exists() else Path(sys.executable)
PYWIN = PY.with_name("pythonw.exe") if os.name == "nt" else PY
if os.name == "nt" and not PYWIN.exists():
    PYWIN = PY


def run(cmd: list[object], timeout: float = 12.0) -> subprocess.CompletedProcess[bytes]:
    argv = [str(x) for x in cmd]
    try:
        return subprocess.run(argv, check=False, timeout=max(1.0, timeout), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **hidden_run_kwargs())
    except subprocess.TimeoutExpired:
        # Service management is best-effort; never leave installer/control commands hung.
        return subprocess.CompletedProcess(argv, 124)
    except (OSError, ValueError):
        return subprocess.CompletedProcess(argv, 127)


def _windows_service_entry_args() -> list[str]:
    """Run the selected install's entrypoint and preserve its active config."""
    script_path = ROOT / "tools" / "service_entry.py"
    args = ["-X", "utf8", str(script_path)]
    if _ACTIVE_CONFIG_ARG:
        active_config = Path(_ACTIVE_CONFIG_ARG).resolve()
        if active_config == ROOT_CONFIG.resolve():
            args.append("--config-from-root")
        else:
            args.extend(["--config", _ACTIVE_CONFIG_ARG])
    else:
        args.append("--config-from-root")
    return args


def _windows_service_command_line() -> str:
    return subprocess.list2cmdline([str(PYWIN), *_windows_service_entry_args()])


def _service_caller_tag(argv: list[str]) -> str:
    """Return fixed diagnostic labels only, never free-form paths or arguments."""
    if not argv:
        return "other"
    executable = Path(argv[0]).name.lower().removesuffix(".exe")
    if executable in {"pwsh", "powershell", "cmd", "bash", "sh", "codex", "opencode",
                      "local-ai-hub-desktop", "pytest", "taskeng", "taskhostw"}:
        return executable
    if not re.fullmatch(r"pythonw?(?:\d+(?:\.\d+)?)?", executable):
        return "other"
    args = argv[1:]
    while args and args[0] in {"-B", "-u", "-I", "-E", "-s", "-S", "-X", "-W"}:
        args = args[2:] if args[0] in {"-X", "-W"} else args[1:]
    if args[:2] == ["-m", "pytest"]:
        return "pytest"
    if not args:
        return "python"
    script = Path(args[0]).name.lower()
    if script not in {"service.py", "hubctl.py", "desktop.py", "install.py", "update.py"}:
        return "python"
    if script == "hubctl.py":
        args = args[1:]
        while args and args[0] in {"--json", "--config", "--no-auto-start"}:
            args = args[2:] if args[0] == "--config" else args[1:]
        if args and args[0] in {"start", "stop", "restart"}:
            return f"hubctl.py/{args[0]}"
    return script


def _record_service_request(action: str) -> None:
    """Keep control requests distinct from crashes without logging argv or environment."""
    if action not in {"stop", "restart", "start", "uninstall", "install"}:
        return
    caller = "other"
    lineage: list[str] = []
    try:
        parent, pid = os.getppid(), os.getpid()
    except (AttributeError, OSError):
        return  # Diagnostics must never block service control.
    try:
        import psutil
    except ImportError:
        pass
    else:
        try:
            # Windows venv launchers insert one extra python.exe per script.
            # parent() checks PID reuse. Keep the chain bounded and advisory.
            process = psutil.Process(pid)
            for _ in range(6):
                process = process.parent()
                if process is None:
                    break
                try:
                    tag = _service_caller_tag(process.cmdline())
                except psutil.AccessDenied:
                    tag = "other"
                lineage.append(f"{tag}:{process.pid}")
                if caller == "other" and tag not in {"other", "service.py", "python"}:
                    caller = tag
        except (OSError, ValueError, psutil.Error):
            pass
    try:
        path = STATE / "supervisor.log"
        if path.is_symlink() or (path.exists() and path.stat().st_size >= 1_000_000):
            return
        with path.open("a", encoding="utf-8") as log:
            log.write(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} service request action={action} "
                f"pid={pid} parent_pid={parent} caller={caller} ancestry={','.join(lineage) or 'unknown'}\n"
            )
    except OSError:
        pass  # Diagnostics must not prevent an explicit stop or start.


def mark_disabled(disabled: bool) -> None:
    if disabled:
        DISABLED.write_text(f"disabled {time.time()}\n", encoding="utf-8")
    else:
        DISABLED.unlink(missing_ok=True)


def mark_managed() -> None:
    MANAGED.write_text(f"managed {time.time()}\n", encoding="utf-8")


def _wmi_creation_outcome(result: subprocess.CompletedProcess[bytes]) -> str:
    """Distinguish a reported creation from a proven ordinary non-start."""
    if result.returncode != 0:
        return "unknown"
    try:
        receipt = json.loads(result.stdout)
    except (TypeError, ValueError, UnicodeError):
        return "unknown"
    if type(receipt) is not dict or set(receipt) != {"ReturnValue", "ProcessId"}:
        return "unknown"
    code, pid = receipt["ReturnValue"], receipt["ProcessId"]
    if type(code) is not int or not 0 <= code <= 0xffffffff:
        return "unknown"
    if code == 0:
        return "created" if type(pid) is int and 0 < pid <= 0xffffffff else "unknown"
    if not (pid is None or type(pid) is int and pid == 0):
        return "unknown"
    if code in {2, 3}:
        return "denied"
    # Win32_Process.Create documents 9 as path not found and 21 as invalid
    # parameter. Neither starts a process; other failures remain ambiguous.
    return "not_started" if code in {9, 21} else "unknown"


def spawn_detached() -> None:
    if supervisor_pid() > 0:
        return
    if os.name == "nt":
        powershell = shutil.which("powershell") or shutil.which("pwsh")
        script_path = ROOT / "tools" / "service_entry.py"
        if powershell and script_path.exists():
            cmdline = _windows_service_command_line()
            script = (
                "$ErrorActionPreference = 'Stop'; "
                f"$proc = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
                f"-Arguments @{{CommandLine = {_ps_quote(cmdline)}; CurrentDirectory = {_ps_quote(str(ROOT))}}}; "
                "[pscustomobject]@{ReturnValue = $proc.ReturnValue; ProcessId = $proc.ProcessId} "
                "| ConvertTo-Json -Compress"
            )
            try:
                cp = subprocess.run(
                    [powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                    timeout=10.0, check=False, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    **hidden_run_kwargs(),
                )
                outcome = _wmi_creation_outcome(cp)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                outcome = "unknown"
            if outcome == "created":
                return  # Creation only; wait_for_hub still verifies service readiness.
            if outcome != "not_started":
                print(f"WMI supervisor creation {outcome}; detached fallback skipped.", file=sys.stderr)
                return
            if supervisor_pid() > 0:
                return
    env = os.environ.copy()
    env[INSTALL_ROOT_ENV] = str(ROOT)
    if _ACTIVE_CONFIG_ARG:
        env["LOCAL_AI_CONFIG"] = _ACTIVE_CONFIG_ARG
    env["PYTHONPATH"] = str(ROOT / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    kwargs = {"env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, **hidden_run_kwargs(detached=True)}
    if os.name != "nt":
        kwargs["start_new_session"] = True
    subprocess.Popen([str(PYWIN if os.name == "nt" else PY), "-X", "utf8", "-m", "local_ai_hub.supervisor"], **kwargs)


def supervisor_pid() -> int:
    try:
        pid = int((STATE / "supervisor.pid").read_text(encoding="utf-8").strip() or 0)
        owner = _read_owner("supervisor")
        if pid > 0 and owner and int(owner.get("pid", 0)) == pid and process_owner_state(owner, STATE, "supervisor") == "owned":
            return pid
    except Exception:
        pass
    return 0


VALID_SERVICE_ROLES = {"supervisor", "hub", "ollama"}


def is_valid_service_role(role: Any) -> bool:
    """Return True if role is a supported managed service role."""
    if not isinstance(role, str):
        return False
    return role.strip().lower() in VALID_SERVICE_ROLES


def _read_owner(role: str) -> dict | None:
    if not isinstance(role, str) or "\x00" in role or "/" in role or "\\" in role:
        return None
    try:
        value = json.loads((STATE / f"{role}.owner.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _role_stopped(role: str) -> bool:
    """Return true only when role PID metadata proves no live process remains."""
    if not isinstance(role, str) or "\x00" in role or "/" in role or "\\" in role:
        return False
    pid_path = STATE / f"{role}.pid"
    try:
        pid_text = pid_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        pid_text = ""
    except OSError:
        return False
    if not pid_text:
        owner = _read_owner(role)
        return not owner or process_owner_state(owner, STATE, role) == "stale"
    try:
        pid = int(pid_text)
    except ValueError:
        return False
    if pid <= 0 or not pid_alive(pid):
        return True
    owner = _read_owner(role)
    owner_pid = owner.get("pid") if isinstance(owner, dict) else None
    return bool(
        type(owner_pid) is int
        and owner_pid == pid
        and process_owner_state(owner, STATE, role) == "stale"
    )


def all_supervisor_pids() -> list[int]:
    pids: set[int] = set()
    sup_pid = supervisor_pid()
    if sup_pid > 0 and pid_alive(sup_pid):
        pids.add(sup_pid)
    if os.name == "nt":
        try:
            script = "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*service_entry.py*' -or $_.CommandLine -like '*local_ai_hub.supervisor*' } | Select-Object -ExpandProperty ProcessId"
            cp = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=5.0, check=False, **hidden_run_kwargs()
            )
            for line in (cp.stdout or "").splitlines():
                line = line.strip()
                if line.isdigit() and int(line) != os.getpid():
                    pids.add(int(line))
        except Exception:
            pass
    elif shutil.which("pgrep"):
        try:
            cp = subprocess.run(["pgrep", "-f", "local_ai_hub.supervisor"], capture_output=True, text=True, timeout=3.0, check=False)
            for line in (cp.stdout or "").splitlines():
                if line.strip().isdigit() and int(line.strip()) != os.getpid():
                    pids.add(int(line.strip()))
        except Exception:
            pass
    return list(pids)


def kill_supervisor() -> bool:
    owner = _read_owner("supervisor")
    if owner and process_owner_state(owner, STATE, "supervisor") == "owned":
        if not terminate_owned_process(owner, STATE, "supervisor", grace_seconds=5.0):
            return False
    return _role_stopped("supervisor")




def hub_pid() -> int:
    try:
        pid = int((STATE / "hub.pid").read_text(encoding="utf-8").strip() or 0)
        owner = _read_owner("hub")
        if pid > 0 and owner and int(owner.get("pid", 0)) == pid and process_owner_state(owner, STATE, "hub") == "owned":
            return pid
    except Exception:
        pass
    return 0


def managed_service_running() -> bool:
    if supervisor_pid() > 0 or hub_pid() > 0:
        return True
    port = int(CFG.get("server", {}).get("port", 11435))
    listening_pid = find_listening_pid(port)
    owner = _read_owner("hub")
    return bool(
        listening_pid
        and owner
        and int(owner.get("pid", 0)) == int(listening_pid)
        and process_owner_state(owner, STATE, "hub") == "owned"
    )

def kill_hub() -> bool:
    owner = _read_owner("hub")
    if owner and process_owner_state(owner, STATE, "hub") == "owned":
        launcher_pid = int(owner.get("pid", 0))
        listener_pid = find_listening_pid(int(CFG.get("server", {}).get("port", 11435))) or 0
        if not listener_pid:
            try:
                listener_pid = int((STATE / "hub.pid").read_text(encoding="utf-8").strip())
            except (FileNotFoundError, OSError, ValueError):
                listener_pid = 0
        if listener_pid > 0 and listener_pid != launcher_pid and pid_alive(listener_pid):
            # On Windows the venv pythonw launcher may own a second interpreter
            # process that hosts the HTTP listener. Stop it only when both its
            # parent and its process identity prove it belongs to this hub.
            if process_parent_pid(listener_pid) != launcher_pid:
                return False
            listener_owner = process_owner_record(listener_pid, STATE, "hub")
            if (
                listener_owner is None
                or process_owner_state(listener_owner, STATE, "hub") != "owned"
            ):
                return False
            if not terminate_owned_process(
                listener_owner, STATE, "hub", grace_seconds=5.0
            ) and not _role_stopped("hub"):
                return False
        if not terminate_owned_process(owner, STATE, "hub", grace_seconds=5.0):
            return _role_stopped("hub")
    return _role_stopped("hub")

def stop_managed_ollama(*, force: bool = False) -> bool:
    if not force and not bool(CFG.get("headless", {}).get("stop_managed_ollama_on_stop", True)):
        return True
    try:
        return bool(OllamaRuntime(CFG).stop_managed_server())
    except Exception:
        return False


def _service_manager_stop_result(backend: str, returncode: int) -> dict[str, object]:
    timed_out = returncode == 124
    reason = f"{backend}_stop_timeout" if timed_out else f"{backend}_stop_failed" if returncode else ""
    return {
        "backend": backend,
        "returncode": returncode,
        "success": returncode == 0,
        "timed_out": timed_out,
        "reason": reason,
    }


def _windows_probe_hresult(exit_status: int) -> str | None:
    if exit_status == 124 or exit_status in {0, 1, 2, 3}:
        return None
    if 0x80000000 <= exit_status <= 0xFFFFFFFF:
        return f"0x{exit_status:08X}"
    if -(2**31) <= exit_status < 0:
        return f"0x{exit_status & 0xFFFFFFFF:08X}"
    return None


_WINDOWS_PROBE_STAGES = frozenset({
    "activate_scheduler", "connect", "get_folder", "get_tasks", "match_task",
    "inspect_task", "inspect_startup_entry",
})


def _parse_windows_probe_marker(output: bytes | str) -> dict[str, str | None] | None:
    """Accept only the one bounded, redacted PowerShell diagnostic record."""
    try:
        text = output.decode("ascii") if isinstance(output, bytes) else output
    except UnicodeDecodeError:
        return None
    if not isinstance(text, str) or len(text) > 128:
        return None
    match = re.fullmatch(
        r"LOCAL_AI_SERVICE_PROBE_FAILURE:([a-z_]+):(0x[0-9A-F]{8}|unknown)\r?\n?",
        text,
    )
    if match is None or match.group(1) not in _WINDOWS_PROBE_STAGES:
        return None
    return {
        "stage": match.group(1),
        "hresult": None if match.group(2) == "unknown" else match.group(2),
    }


def _run_windows_service_probe(powershell: str, script: str) -> subprocess.CompletedProcess[bytes]:
    """Run fixed probe script; its only stdout is one <=128 byte error marker."""
    command = [powershell, "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        return subprocess.run(
            command, check=False, timeout=12.0,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            **hidden_run_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, stdout=b"")
    except (OSError, ValueError):
        return subprocess.CompletedProcess(command, 127, stdout=b"")


def _ps_quote(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _windows_service_probe_script(
    scheduler_factory: str = "New-Object -ComObject Schedule.Service",
    startup_reader: str = "Get-LocalAIHubStartupCommand",
) -> str:
    startup_arguments = subprocess.list2cmdline(_windows_service_entry_args())
    startup_command = _windows_service_command_line()
    return "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "$probePhase = 'activate_scheduler'",
        "function Get-ProbeFailureHresult($exception) {",
        "  $current = $exception; $hr = $null",
        "  while ($null -ne $current) { $hr = [int]$current.HResult; $current = $current.InnerException }",
        "  return $hr",
        "}",
        "function Get-LocalAIHubStartupCommand($registryRoot) {",
        "  $runKey = $null",
        "  try {",
        "    if ($null -eq $registryRoot) { $registryRoot = [Microsoft.Win32.Registry]::CurrentUser }",
        "    $runKey = $registryRoot.OpenSubKey('Software\\Microsoft\\Windows\\CurrentVersion\\Run', $false)",
        "    if ($null -eq $runKey) { return $null }",
        "    return $runKey.GetValue('LocalAIHubSupervisor', $null)",
        "  } finally { if ($null -ne $runKey) { $runKey.Dispose() } }",
        "}",
        "try {",
        f"  $scheduler = {scheduler_factory}",
        "  $probePhase = 'connect'",
        "  $null = $scheduler.Connect()",
        "  $probePhase = 'get_folder'",
        "  $folder = $scheduler.GetFolder('\\')",
        "  $probePhase = 'get_tasks'",
        "  $tasks = $folder.GetTasks(1)",  # TASK_ENUM_HIDDEN includes hidden registrations.
        "  if ($null -eq $tasks) { throw [System.InvalidOperationException]::new('Task Scheduler returned no task collection') }",
        "  $task = $null",
        "  $probePhase = 'match_task'",
        "  foreach ($candidate in $tasks) {",
        "    if ([string]$candidate.Name -ieq 'LocalAIHubSupervisor') { $task = $candidate; break }",
        "  }",
        "  $probePhase = 'inspect_task'",
        "  if ($null -ne $task -and $task.Definition.Actions.Count -eq 1) {",
        "    $action = $task.Definition.Actions.Item(1)",
        "    if ($action.Type -eq 0) {",
        "      $executable = ([string]$action.Path).Trim() -replace '^\"(.*)\"$', '$1'",
        "      $argument = ([string]$action.Arguments).Trim() -replace '^\"(.*)\"$', '$1'",
        f"      if ($executable -ieq {_ps_quote(PYWIN)} -and $argument -ieq {_ps_quote(startup_arguments)}) {{ exit 0 }}",
        "    }",
        "  }",
        "  $probePhase = 'inspect_startup_entry'",
        f"  $command = {startup_reader}",
        f"  if ($command -ieq {_ps_quote(startup_command)}) {{ exit 2 }}",
        "  exit 3",
        "} catch {",
        "  $probeHresult = Get-ProbeFailureHresult $_.Exception",
        "  if ($null -ne $probeHresult -and $probeHresult -lt 0) {",
        "    [Console]::Out.WriteLine(('LOCAL_AI_SERVICE_PROBE_FAILURE:{0}:0x{1:X8}' -f $probePhase, ($probeHresult -band 0xFFFFFFFF)))",
        "    exit $probeHresult",
        "  }",
        "  [Console]::Out.WriteLine(('LOCAL_AI_SERVICE_PROBE_FAILURE:{0}:unknown' -f $probePhase))",
        "  exit 1",
        "}",
    ])


def _windows_uses_default_config() -> bool:
    default_config = ROOT_CONFIG if ROOT_CONFIG.is_file() else Path.home() / ".local-ai-hub" / "config.toml"
    return not _ACTIVE_CONFIG_ARG or Path(_ACTIVE_CONFIG_ARG).resolve() == default_config.resolve()


def _windows_service_manager() -> tuple[str, int]:
    """Identify the registration that starts this checkout's default config."""
    if not _windows_uses_default_config():
        return "detached", 0
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        return "schtasks", 127
    script = _windows_service_probe_script()
    probe = _run_windows_service_probe(powershell, script)
    returncode = probe.returncode
    diagnostic = _parse_windows_probe_marker(probe.stdout or b"")
    if diagnostic is not None:
        print(
            "LOCAL_AI_SERVICE_PROBE_DIAGNOSTIC "
            + json.dumps(diagnostic, sort_keys=True, separators=(",", ":")),
            file=sys.stderr, flush=True,
        )
    if returncode == 2:
        return "windows-user-startup", 0
    if returncode == 3:
        return "detached", 0
    return "schtasks", returncode


def _ollama_listener_snapshot() -> dict[str, object]:
    """Capture local Ollama listener PID and OS creation identity without stopping it."""
    server = CFG.get("server")
    raw_url = server.get("ollama_url") if isinstance(server, dict) else None
    if not isinstance(raw_url, str) or not raw_url.strip():
        return {"scope": "unknown", "listener_pid": None, "identity": None}
    try:
        parsed = urlsplit(raw_url)
        host = (parsed.hostname or "").casefold()
        port = parsed.port or 11434
    except ValueError:
        return {"scope": "unknown", "listener_pid": None, "identity": None}
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if parsed.scheme not in {"http", "https"} or not loopback or not 1 <= port <= 65535:
        return {"scope": "external_or_unknown", "listener_pid": None, "identity": None}
    try:
        connection = socket.create_connection((host, port), timeout=0.5)
    except OSError as exc:
        refused = isinstance(exc, ConnectionRefusedError) or getattr(exc, "winerror", None) == 10061
        if refused:
            return {"scope": "loopback", "listener_state": "absent", "listener_pid": None, "identity": None}
        return {"scope": "loopback", "listener_state": "unknown", "listener_pid": None, "identity": None}
    else:
        connection.close()
    try:
        pid = find_listening_pid(port)
    except (OSError, RuntimeError, ValueError):
        pid = None
    if pid is None:
        return {"scope": "loopback", "listener_state": "present", "listener_pid": None, "identity": None}
    identity = process_identity(pid)
    if not isinstance(identity, dict):
        return {"scope": "loopback", "listener_state": "present", "listener_pid": pid, "identity": None}
    creation = identity.get("creation_identity")
    identity_type = identity.get("creation_identity_type")
    executable = identity.get("executable")
    if identity.get("pid") != pid or creation is None or not isinstance(identity_type, str) or not identity_type or not isinstance(executable, str) or not executable:
        return {"scope": "loopback", "listener_pid": pid, "identity": None}
    return {
        "scope": "loopback",
        "listener_state": "present",
        "listener_pid": pid,
        "identity": {
            "pid": pid,
            "creation_identity": creation,
            "creation_identity_type": identity_type,
            "executable": executable,
        },
    }


def _ollama_snapshot_proven(snapshot: dict[str, object]) -> bool:
    if snapshot.get("scope") != "loopback":
        return False
    pid = snapshot.get("listener_pid")
    identity = snapshot.get("identity")
    state = snapshot.get("listener_state")
    if state == "absent":
        return pid is None and identity is None
    if state != "present" or not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(identity, dict):
        return False
    return (
        identity.get("pid") == pid
        and identity.get("creation_identity") is not None
        and isinstance(identity.get("creation_identity_type"), str)
        and bool(identity.get("creation_identity_type"))
        and isinstance(identity.get("executable"), str)
        and bool(identity.get("executable"))
    )


def _ollama_preservation_receipt(before: dict[str, object], after: dict[str, object]) -> dict[str, object]:
    before_pid = before.get("listener_pid")
    after_pid = after.get("listener_pid")
    before_identity = before.get("identity")
    after_identity = after.get("identity")
    if before.get("scope") != "loopback" or after.get("scope") != "loopback":
        status = "unverified"
        verified = False
    elif before.get("listener_state") == after.get("listener_state") == "absent":
        status = "absent"
        verified = before_pid is None and after_pid is None and before_identity is None and after_identity is None
    elif (
        before.get("listener_state") == after.get("listener_state") == "present"
        and isinstance(before_identity, dict)
        and isinstance(after_identity, dict)
        and before_identity == after_identity
        and before_pid == after_pid == before_identity.get("pid")
    ):
        status = "same_process"
        verified = True
    elif before.get("listener_state") == after.get("listener_state") == "present":
        if isinstance(before_identity, dict) and isinstance(after_identity, dict):
            status = "replacement"
        else:
            status = "unverified"
        verified = False
    else:
        status = "unverified"
        verified = False
    return {
        "domain": "local-ai-hub.ollama-preservation.v1",
        "status": status,
        "verified": verified,
        "before": before,
        "after": after,
        "ownership": "not_inferred_from_parent_process",
    }


def native_stop(
    *,
    force_managed_ollama: bool = False,
    leave_managed_ollama_running: bool = False,
) -> dict[str, object]:
    errors: list[str] = []
    manager: dict[str, object] = {"supported": True, "success": False, "timed_out": False}
    ollama_before = _ollama_listener_snapshot() if leave_managed_ollama_running else None
    if leave_managed_ollama_running and not _ollama_snapshot_proven(ollama_before or {}):
        receipt = _ollama_preservation_receipt(ollama_before or {}, ollama_before or {})
        return {
            "success": False,
            "stopped": False,
            "service_manager": manager,
            "supervisor_stopped": False,
            "hub_stopped": False,
            "managed_ollama_stopped": False,
            "ollama_left_running": False,
            "ollama_left_running_verified": False,
            "ollama_preservation": receipt,
            "port_listener_pid": find_listening_pid(int(CFG.get("server", {}).get("port", 11435))),
            "errors": ["managed_ollama_preservation_preflight_unverified"],
        }
    try:
        mark_disabled(True)
    except OSError:
        errors.append("disable_marker_write_failed")
    else:
        if CFG.get("headless", {}).get("respect_disabled_marker", True):
            # Give the managed child time to drain and release owned GPU fences.
            # Existing owner-checked termination remains the bounded fallback.
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if _role_stopped("supervisor") and _role_stopped("hub"):
                    break
                time.sleep(0.1)
    if os.name == "nt":
        backend, returncode = _windows_service_manager()
        if backend == "schtasks" and returncode == 0:
            returncode = run(["schtasks", "/Change", "/TN", "LocalAIHubSupervisor", "/DISABLE"]).returncode
        manager.update(_service_manager_stop_result(backend, returncode))
        manager["supported"] = backend != "detached"
    elif sys.platform == "darwin":
        dest = Path.home() / "Library/LaunchAgents/com.localai.hub.plist"
        if not dest.is_file():
            manager.update(backend="launchctl", supported=False, success=True, reason="managed_launch_agent_not_installed")
        else:
            result = run(["launchctl", "bootout", f"gui/{os.getuid()}", str(dest)])
            manager.update(_service_manager_stop_result("launchctl", result.returncode))
    else:
        systemctl = shutil.which("systemctl")
        dest = Path.home() / ".config/systemd/user/local-ai-hub.service"
        if not dest.is_file():
            manager.update(backend="systemctl", supported=False, success=True, reason="managed_user_unit_not_installed")
        elif not systemctl:
            manager.update(_service_manager_stop_result("systemctl", 127))
        else:
            result = run([systemctl, "--user", "stop", "local-ai-hub.service"])
            manager.update(_service_manager_stop_result("systemctl", result.returncode))
    if manager.get("success") is not True:
        errors.append(str(manager.get("reason") or f"{manager.get('backend', 'service_manager')}_stop_failed"))
    supervisor_stopped = kill_supervisor()
    hub_stopped = kill_hub()
    if not supervisor_stopped:
        errors.append("supervisor_stop_unverified")
    port = int(CFG.get("server", {}).get("port", 11435))
    deadline = time.monotonic() + 2.0
    listener = find_listening_pid(port)
    while listener is not None and time.monotonic() < deadline:
        time.sleep(0.1)
        listener = find_listening_pid(port)
    if listener is not None:
        errors.append("hub_port_listener_remains")
    elif not hub_stopped:
        hub_stopped = _role_stopped("hub")
    if not hub_stopped:
        errors.append("hub_stop_unverified")
    ollama_receipt = None
    ollama_stopped = False
    ollama_left_running = False
    if leave_managed_ollama_running:
        ollama_after = _ollama_listener_snapshot()
        ollama_receipt = _ollama_preservation_receipt(ollama_before or {}, ollama_after)
        ollama_left_running = ollama_receipt.get("status") == "same_process"
        if not ollama_receipt.get("verified"):
            errors.append("managed_ollama_preservation_unverified")
    else:
        ollama_stopped = stop_managed_ollama(force=True) if force_managed_ollama else stop_managed_ollama()
        if not ollama_stopped:
            errors.append("managed_ollama_stop_unverified")
    ollama_policy_satisfied = ollama_stopped or bool(ollama_receipt and ollama_receipt.get("verified"))
    stopped = supervisor_stopped and hub_stopped and listener is None and ollama_policy_satisfied
    return {
        "success": stopped and not errors,
        "stopped": stopped,
        "service_manager": manager,
        "supervisor_stopped": supervisor_stopped,
        "hub_stopped": hub_stopped,
        "managed_ollama_stopped": ollama_stopped,
        "ollama_left_running": ollama_left_running,
        "ollama_left_running_verified": ollama_receipt.get("verified") if ollama_receipt else None,
        "ollama_preservation": ollama_receipt,
        "port_listener_pid": listener,
        "errors": errors,
    }


def native_start() -> None:
    mark_managed()
    mark_disabled(False)
    if supervisor_pid() > 0:
        return
    if os.name == "nt":
        if _windows_service_manager() == ("schtasks", 0):
            cp = run(["schtasks", "/Change", "/TN", "LocalAIHubSupervisor", "/ENABLE"])
            if cp.returncode == 0:
                run_cp = run(["schtasks", "/Run", "/TN", "LocalAIHubSupervisor"])
                if run_cp.returncode == 0:
                    return
        # Task Scheduler can start the supervisor even when its control command
        # reports failure. Re-check before the fallback spawn to avoid duplicates.
        if supervisor_pid() > 0:
            return
        spawn_detached(); return
    if sys.platform == "darwin":
        dest = Path.home() / "Library/LaunchAgents/com.localai.hub.plist"
        if dest.exists():
            cp = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(dest)])
            if cp.returncode == 0: return
        if supervisor_pid() > 0:
            return
        spawn_detached(); return
    systemctl = shutil.which("systemctl")
    dest = Path.home() / ".config/systemd/user/local-ai-hub.service"
    if systemctl and dest.exists():
        cp = run([systemctl, "--user", "start", "local-ai-hub.service"])
        if cp.returncode == 0: return
    if supervisor_pid() > 0:
        return
    spawn_detached()


def _startup_wait_seconds() -> float:
    return startup_wait_seconds(CFG)


def wait_for_hub(timeout: float | None = None) -> bool:
    """Wait until the configured Hub endpoint reports ready."""
    if timeout is None:
        timeout = _startup_wait_seconds()
    client = HubClient(config_path=_ACTIVE_CONFIG_ARG, auto_start=False)
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        if client._online(timeout=min(1.0, remaining)):
            return time.monotonic() <= deadline
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.25, remaining))


def set_windows_user_startup(enabled: bool) -> bool:
    """Keep logon startup available when Task Scheduler requires elevation."""
    command = _windows_service_command_line() if enabled else None
    if command is not None and _utf16_units(command) > WINDOWS_RUN_COMMAND_MAX_UTF16_UNITS:
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            if enabled:
                winreg.SetValueEx(key, "LocalAIHubSupervisor", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "LocalAIHubSupervisor")
                except FileNotFoundError:
                    pass
        return True
    except (ImportError, OSError):
        return False


def _utf16_units(value: str) -> int:
    """Return the number of UTF-16 code units in a Windows command value."""
    return len(value.encode("utf-16-le")) // 2


def install_windows() -> str:
    if not _windows_uses_default_config():
        if not managed_service_running():
            spawn_detached()
        return "detached-fallback"
    # Run one persistent supervisor at logon. Task Scheduler restarts the supervisor
    # after a crash; it does not launch a second singleton every minute.
    task = "LocalAIHubSupervisor"
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if powershell:
        def psq(value: object) -> str:
            return "'" + str(value).replace("'", "''") + "'"
        arguments = subprocess.list2cmdline(_windows_service_entry_args())
        script = "; ".join([
            f"$a=New-ScheduledTaskAction -Execute {psq(PYWIN)} -Argument {psq(arguments)} -WorkingDirectory {psq(str(ROOT))}",
            "$t=New-ScheduledTaskTrigger -AtLogOn",
            "$s=New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable",
            f"Register-ScheduledTask -TaskName {psq(task)} -Action $a -Trigger $t -Settings $s -Force | Out-Null",
        ])
        cp = run([powershell, "-NoProfile", "-NonInteractive", "-Command", script])
        if cp.returncode == 0:
            set_windows_user_startup(False)
            run(["schtasks", "/Run", "/TN", task])
            return "windows-logon-task"
    cp = run(["schtasks", "/Create", "/TN", task, "/TR", _windows_service_command_line(), "/SC", "ONLOGON", "/RL", "LIMITED", "/F"])
    if cp.returncode != 0:
        if os.environ.get("LOCAL_AI_HUB_INSTALL_ROOT_MIGRATION") == "1":
            # A second registry startup entry could coexist with an old task.
            # Migration must either replace the single task or fail for rollback.
            raise RuntimeError("managed task replacement failed; migration refused a second startup entry")
        # Task registration can be denied by a policy while an older managed task
        # is already running. Do not turn that recoverable control-plane failure
        # into a second detached supervisor competing for the same hub port.
        if set_windows_user_startup(True):
            if not managed_service_running():
                spawn_detached()
            return "windows-user-startup"
        if managed_service_running():
            return "existing-service"
        spawn_detached(); return "detached-fallback"
    set_windows_user_startup(False)
    run(["schtasks", "/Run", "/TN", task])
    return "windows-logon-task"


def install_macos() -> str:
    dest = Path.home() / "Library/LaunchAgents/com.localai.hub.plist"
    dest.parent.mkdir(parents=True, exist_ok=True)
    service_env = {"PYTHONPATH": str(ROOT / "src"), INSTALL_ROOT_ENV: str(ROOT)}
    if _ACTIVE_CONFIG_ARG:
        service_env["LOCAL_AI_CONFIG"] = _ACTIVE_CONFIG_ARG
    payload = {
        "Label": "com.localai.hub",
        "ProgramArguments": [str(PY), "-m", "local_ai_hub.supervisor"],
        "RunAtLoad": True, "KeepAlive": True, "WorkingDirectory": str(ROOT), "ProcessType": "Background",
        "EnvironmentVariables": service_env,
    }
    with dest.open("wb") as fh:
        plistlib.dump(payload, fh)
    run(["launchctl", "bootout", f"gui/{os.getuid()}", str(dest)])
    cp = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(dest)])
    if cp.returncode != 0:
        spawn_detached(); return "detached-fallback"
    return "launchd"


def install_linux() -> str:
    systemctl = shutil.which("systemctl")
    if not systemctl:
        spawn_detached(); return "detached-fallback"
    dest = Path.home() / ".config/systemd/user/local-ai-hub.service"
    dest.parent.mkdir(parents=True, exist_ok=True)
    def sdq(value: object) -> str:
        return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'
    environment_lines = [f"Environment={sdq('PYTHONPATH=' + str(ROOT / 'src'))}"]
    environment_lines.append(f"Environment={sdq(INSTALL_ROOT_ENV + '=' + str(ROOT))}")
    if _ACTIVE_CONFIG_ARG:
        environment_lines.append(f"Environment={sdq('LOCAL_AI_CONFIG=' + _ACTIVE_CONFIG_ARG)}")
    unit = "\n".join([
        "[Unit]", "Description=Local AI Hub headless supervisor", "After=network.target", "",
        "[Service]", "Type=simple", f"WorkingDirectory={sdq(ROOT)}", *environment_lines,
        f"ExecStart={sdq(PY)} -m local_ai_hub.supervisor", "Restart=always", "RestartSec=2", "TimeoutStopSec=15", "",
        "[Install]", "WantedBy=default.target", "",
    ])
    dest.write_text(unit, encoding="utf-8")
    run([systemctl, "--user", "daemon-reload"])
    cp = run([systemctl, "--user", "enable", "--now", "local-ai-hub.service"])
    if cp.returncode != 0:
        spawn_detached(); return "detached-fallback"
    return "systemd-user"


def install() -> str:
    mark_managed()
    mark_disabled(False)
    if os.name == "nt": return install_windows()
    if sys.platform == "darwin": return install_macos()
    return install_linux()


def uninstall() -> dict[str, Any]:
    # Uninstall can be followed immediately by removal of the interpreter and
    # its loaded libraries. The ordinary stop preference must not leave an
    # owned runtime alive while reporting that this installation was removed.
    result: dict[str, Any] = native_stop(force_managed_ollama=True)
    result["uninstalled"] = False
    if not result["success"]:
        return result

    def failure(reason: str, returncode: int | None = None) -> dict[str, Any]:
        result["success"] = False
        result["errors"].append(reason)
        if returncode is not None:
            result["uninstall_returncode"] = returncode
        return result

    def checked(returncode: int, operation: str) -> bool:
        if returncode == 0:
            return True
        failure(f"{operation}_{'timeout' if returncode == 124 else 'failed'}", returncode)
        return False

    try:
        if os.name == "nt":
            removed: set[str] = set()
            # A task and a user startup entry can coexist. Recheck ownership
            # after each removal, preserving registrations from other installs.
            for _ in range(3):
                backend, returncode = _windows_service_manager()
                if not checked(returncode, "service_registration_probe"):
                    result["service_registration_probe"] = {
                        "exit_status": returncode,
                        "hresult": _windows_probe_hresult(returncode),
                    }
                    return result
                if backend == "detached":
                    break
                if backend in removed:
                    return failure("service_registration_remains")
                if backend == "schtasks":
                    cp = run(["schtasks", "/Delete", "/TN", "LocalAIHubSupervisor", "/F"])
                    if not checked(cp.returncode, "schtasks_uninstall"):
                        return result
                elif backend == "windows-user-startup":
                    if not set_windows_user_startup(False):
                        return failure("windows_startup_uninstall_failed")
                else:
                    return failure("service_registration_unknown")
                removed.add(backend)
        elif sys.platform == "darwin":
            # native_stop already confirmed bootout for a registered agent.
            dest = Path.home() / "Library/LaunchAgents/com.localai.hub.plist"
            dest.unlink(missing_ok=True)
        else:
            dest = Path.home() / ".config/systemd/user/local-ai-hub.service"
            if dest.is_file():
                systemctl = shutil.which("systemctl")
                if not systemctl:
                    return failure("systemctl_uninstall_failed", 127)
                cp = run([systemctl, "--user", "disable", "--now", "local-ai-hub.service"])
                if not checked(cp.returncode, "systemctl_uninstall"):
                    return result
                dest.unlink()
                cp = run([systemctl, "--user", "daemon-reload"])
                if not checked(cp.returncode, "systemctl_reload"):
                    return result
        MANAGED.unlink(missing_ok=True)
    except OSError as exc:
        result["error"] = str(exc)
        return failure("service_uninstall_filesystem_failed")
    result["uninstalled"] = True
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Install/control Local AI Hub headless supervisor")
    parser.add_argument("action", choices=["install", "start", "stop", "restart", "status", "uninstall"])
    parser.add_argument(
        "--leave-managed-ollama-running",
        action="store_true",
        help="Stop Hub and supervisor but do not attempt to stop Ollama",
    )
    args = parser.parse_args()
    action = args.action
    if args.leave_managed_ollama_running and action != "stop":
        parser.error("--leave-managed-ollama-running is valid only with stop")
    _record_service_request(action)
    if action == "install": print(install()); return 0
    if action == "uninstall":
        result = uninstall()
        if not result.get("success"):
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 1
        print("uninstalled")
        return 0
    if action == "stop":
        result = native_stop(leave_managed_ollama_running=args.leave_managed_ollama_running)
        if not result.get("success"):
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 1
        if args.leave_managed_ollama_running:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        else:
            print("stopped")
        return 0
    if action == "start":
        native_start()
        if not wait_for_hub():
            print(json.dumps({
                "success": False, "error": "hub endpoint unavailable after start",
                "cleanup": {"status": "skipped", "reason": "start_attempt_ownership_unavailable"},
            }, ensure_ascii=False))
            return 1
        print("started")
        return 0
    if action == "restart":
        result = native_stop()
        if not result.get("success"):
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 1
        time.sleep(0.5)
        native_start()
        if not wait_for_hub():
            print(json.dumps({
                "success": False, "error": "hub endpoint unavailable after restart",
                "cleanup": {"status": "skipped", "reason": "start_attempt_ownership_unavailable"},
            }, ensure_ascii=False))
            return 1
        print("restarted")
        return 0
    client = HubClient(config_path=_ACTIVE_CONFIG_ARG, auto_start=False)
    status_path = STATE / "supervisor.status.json"
    try:
        status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {"state": "stopped"}
    except (OSError, ValueError):
        status = {"state": "unknown"}
    if not isinstance(status, dict):
        status = {"state": "unknown"}
    online = bool(client._online())
    status["hub_online"] = online
    if not online:
        # A supervisor status file can outlive its child after an abrupt stop.
        # Never report that stale state as running and never auto-start from a
        # read-only status command.
        supervisor = supervisor_pid()
        hub = hub_pid()
        if "pid" in status:
            status["pid"] = supervisor
        if "hub_pid" in status:
            status["hub_pid"] = hub
        state = status.get("state")
        if (
            state in ("running", "starting", "degraded", "cooldown")
            and not supervisor and not hub
            and _role_stopped("supervisor") and _role_stopped("hub")
        ):
            status["state"] = "stopped"
        elif state in ("running", "starting"):
            status["state"] = "unavailable"
        status["last_error"] = status.get("last_error") or "hub endpoint unavailable"
        status["ollama_online"] = False
    print(json.dumps(status, ensure_ascii=False, sort_keys=True))
    return 0 if online else 1


if __name__ == "__main__":
    raise SystemExit(main())
