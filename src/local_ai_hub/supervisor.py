from __future__ import annotations

import ctypes
import errno
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .json_utils import dumps as json_dumps
from .config import load_config
from .ollama import OllamaRuntime
from .llama_cpp_runtime import llama_cpp_managed_selected
from .process_utils import (
    atomic_write_file,
    close_pidfd,
    find_listening_pid,
    hidden_run_kwargs,
    open_pidfd,
    process_identity,
    process_owner_record,
    process_owner_state,
    process_parent_pid,
    terminate_owned_process,
    terminate_process_handle,
)


def atomic_json(path: Path | str, data: dict[str, Any]) -> bool:
    if not isinstance(data, dict):
        return False
    if not isinstance(path, (Path, str)) or "\x00" in str(path):
        return False
    try:
        p = Path(path)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json_dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, p)
                return True
            except OSError:
                if attempt < 3:
                    time.sleep(0.02)
        return False
    except Exception:
        return False


class Supervisor:
    # Let recently closed exclusive Windows loopback sockets drain without
    # blocking child startup, weakening ownership or restarting a healthy Hub.
    _MCP_BIND_DELAYS = (2.0, 8.0, 30.0, 60.0, 120.0)
    _mcp_bind_retry: tuple[float, int, int] | None = None

    def __init__(self, config_path: str | None = None):
        self.config = load_config(config_path, include_capability_evidence=False)
        self.config_path = self.config["_config_path"]
        self.cfg = self.config.get("headless", {})
        from .state_paths import configured_state_dir

        self.state_dir = configured_state_dir(self.config)
        self.pid_path = self.state_dir / "supervisor.pid"
        self.owner_path = self.state_dir / "supervisor.owner.json"
        self.lock_path = self.state_dir / "supervisor.lock"
        self.lock_guard_path = self.state_dir / "supervisor.lock.guard"
        self.status_path = self.state_dir / "supervisor.status.json"
        self.hub_pid_path = self.state_dir / "hub.pid"
        self.hub_owner_path = self.state_dir / "hub.owner.json"
        self.disabled_path = self.state_dir / "service.disabled"
        self.log_path = self.state_dir / "supervisor.log"
        self.runtime = OllamaRuntime(self.config)
        self.child: subprocess.Popen[Any] | None = None
        self._mcp_http: Any = None
        self.child_owner: dict[str, Any] | None = None
        self.child_pidfd: int | None = None
        self.child_ready = False
        self.stopping = False
        self._stop_event = threading.Event()
        self._signal_wake_reader: socket.socket | None = None
        self._signal_wake_writer: socket.socket | None = None
        self._signal_wake_thread: threading.Thread | None = None
        self._managed_llama_worker: threading.Thread | None = None
        self.started_at = time.time()
        self.restarts = 0
        self.spawns = 0
        self.crashes: list[float] = []
        self._state_version_mismatch: tuple[int, int] | None = None
        self._lock_fd: int | None = None
        self._log_lock = threading.RLock()

    def is_supervisor_stopping(self) -> bool:
        return bool(self.stopping)

    def _start_managed_llama_cpp(self) -> None:
        llama = self.config.get("llama_cpp", {})
        if not isinstance(llama, dict) or not (
            llama_cpp_managed_selected(self.config) or llama.get("managed_with_ollama") is True
        ):
            return
        if llama.get("lazy_load_models") is True:
            # The scheduler owns cold native-only requests and model admission.
            return
        if self.stopping or self._stop_event.is_set():
            return
        if self._managed_llama_worker is not None and self._managed_llama_worker.is_alive():
            return
        owner = self.runtime.llama_cpp_managed
        if getattr(self, "_managed_llama_last_report", None) == ("ready", ""):
            is_online = getattr(owner, "is_online", None)
            try:
                if callable(is_online) and is_online():
                    return
            except Exception:
                pass

        def start_owned() -> None:
            try:
                started = owner.ensure_running(
                    should_stop=lambda: self.stopping or self._stop_event.is_set()
                )
                if started:
                    publish_inventory = getattr(owner, "publish_supervisor_inventory_owner", None)
                    if callable(publish_inventory):
                        publish_inventory()
                    publish_residency = getattr(owner, "publish_supervisor_residency", None)
                    if callable(publish_residency):
                        publish_residency()
                    publish_vision = getattr(owner, "publish_supervisor_vision_owner", None)
                    if callable(publish_vision):
                        publish_vision()
                    self._managed_llama_last_report = ("ready", "")
                elif not self.stopping and not self._stop_event.is_set():
                    reason = str(getattr(owner, "_last_error", "") or "ensure_running_returned_false")
                    report = ("incomplete", reason)
                    if getattr(self, "_managed_llama_last_report", None) != report:
                        self.log(f"managed llama.cpp startup incomplete: {reason}")
                        self._managed_llama_last_report = report
            except Exception as exc:
                self.log(f"managed llama.cpp startup failed: {type(exc).__name__}")
            finally:
                if (self.stopping or self._stop_event.is_set()) and getattr(owner, "_managed_process", None) is not None:
                    owner.stop()

        self._managed_llama_worker = threading.Thread(target=start_owned, name="managed-llama-start", daemon=True)
        self._managed_llama_worker.start()

    def _stop_managed_llama_cpp(self) -> None:
        worker = getattr(self, "_managed_llama_worker", None)
        if worker is None:
            return
        self._stop_event.set()
        worker.join(timeout=5.0)
        if worker.is_alive():
            self.log("managed llama.cpp startup is still cancelling")
            return
        owner = self.runtime.llama_cpp_managed
        if getattr(owner, "_managed_process", None) is not None:
            owner.stop()

    def _start_mcp_http(self) -> None:
        settings = self.config.get("mcp_http", {})
        if not isinstance(settings, dict) or settings.get("enabled") is not True:
            return
        if self._mcp_http is not None:
            raise RuntimeError("HTTP MCP transport is already running")
        from .mcp_transport_identity import shared_http_bootstrap

        # This process already resolved the owner's physical profile and
        # effective routes. Shared HTTP starts before the Hub child, so it
        # must not self-query the child or repeat host/config discovery.
        with shared_http_bootstrap(self.config):
            try:
                from . import mcp_server
            except SystemExit as exc:
                # The stdio entrypoint exits on initialization failure. Embedded
                # MCP must stay unavailable without killing the Hub supervisor.
                raise RuntimeError("HTTP MCP bootstrap failed") from exc

        expected_config = getattr(self, "config_path", None)
        actual_config = mcp_server.CFG.get("_config_path")
        if expected_config and (not actual_config or Path(expected_config).resolve() != Path(actual_config).resolve()):
            raise RuntimeError("HTTP MCP transport configuration differs from supervisor configuration")
        expected_revision = self.config.get("_static_capability_config_revision")
        if expected_revision is not None:
            if mcp_server.CFG.get("_static_capability_config_revision") != expected_revision:
                raise RuntimeError("HTTP MCP static configuration differs from supervisor configuration")
            # A generic preloaded module may still have the deferred snapshot;
            # bind the exact current owner before the listener is exposed.
            mcp_server.prepare_shared_http_transport(self.config)

        self._bind_mcp_http(settings.get("port", 11436), 0)

    def _bind_mcp_http(self, port: int, attempt: int) -> None:
        from .mcp_http import HTTPMCPService

        service = HTTPMCPService(port=port)
        try:
            service.start()
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            # Windows may report WSAEACCES for an exclusive socket collision.
            conflict = exc.errno == errno.EADDRINUSE or winerror in (10048, 10013)
            next_step = "no retry scheduled"
            if conflict and attempt < len(self._MCP_BIND_DELAYS):
                delay = self._MCP_BIND_DELAYS[attempt]
                self._mcp_bind_retry = (time.monotonic() + delay, port, attempt + 1)
                next_step = f"retry in {delay:g}s"
            self.log(
                f"HTTP MCP listener unavailable on port {port} "
                f"({type(exc).__name__} errno={exc.errno} winerror={winerror}); {next_step}; "
                "stdio-configured MCP clients remain unaffected"
            )
            return
        self._mcp_http = service
        if attempt:
            self.log(f"HTTP MCP listener recovered on port {port} after {attempt} retries")

    def _retry_mcp_bind(self) -> None:
        pending = self._mcp_bind_retry
        if pending is None or self.stopping or time.monotonic() < pending[0]:
            return
        self._mcp_bind_retry = None
        if self._mcp_http is not None:
            return
        try:
            self._bind_mcp_http(pending[1], pending[2])
        except Exception as exc:
            self.log(f"HTTP MCP transport retry failed: {type(exc).__name__}")

    def _stop_mcp_http(self) -> None:
        self._mcp_bind_retry = None
        if self._mcp_http is not None:
            self._mcp_http.stop()
            self._mcp_http = None

    def supervisor_uptime(self) -> float:
        return max(0.0, time.time() - self.started_at)

    def log(self, message: str) -> None:
        try:
            self._append_bounded_log(
                self.log_path,
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} {str(message)[:4096]}\n",
            )
        except OSError:
            pass

    def _append_bounded_log(self, path: Path, line: str, *, max_bytes: int = 1_000_000, backups: int = 3) -> None:
        encoded = line.encode("utf-8", errors="replace")
        if len(encoded) > max_bytes:
            encoded = encoded[: max_bytes - 1] + b"\n"
        with self._log_lock:
            try:
                current_size = path.stat().st_size
            except FileNotFoundError:
                current_size = 0
            if current_size + len(encoded) > max_bytes:
                path.with_name(f"{path.name}.{backups}").unlink(missing_ok=True)
                for index in range(backups - 1, 0, -1):
                    source = path.with_name(f"{path.name}.{index}")
                    if source.exists():
                        source.replace(path.with_name(f"{path.name}.{index + 1}"))
                if path.exists():
                    path.replace(path.with_name(f"{path.name}.1"))
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as log_file:
                log_file.write(encoded)

    def _drain_hub_stderr(self, stream: Any, pid: int | None = None) -> None:
        stderr_path = self.state_dir / "logs" / "hub_stderr.log"
        first_chunk = True
        try:
            while True:
                chunk = stream.readline(8192)
                if not chunk:
                    break
                mismatch = re.search(rb"State version mismatch \(found=(\d+), target=(\d+), unexpected=", chunk)
                if mismatch:
                    self._state_version_mismatch = (int(mismatch.group(1)), int(mismatch.group(2)))
                if first_chunk:
                    self._append_bounded_log(
                        stderr_path,
                        f"{time.strftime('%Y-%m-%d %H:%M:%S')} hub stderr pid={pid}\n",
                    )
                    first_chunk = False
                self._append_bounded_log(stderr_path, chunk.decode("utf-8", errors="replace"))
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    @staticmethod
    def _read_owner(path: Path) -> dict[str, Any] | None:
        try:
            with path.open("r", encoding="utf-8") as owner_file:
                raw = owner_file.read(16_385)
            if len(raw) > 16_384:
                return None
            value = json.loads(raw)
            return value if isinstance(value, dict) else None
        except (OSError, ValueError, TypeError):
            return None

    def _remove_stale_owner(self, pid_path: Path, owner_path: Path, role: str) -> None:
        lease = getattr(self, "_state_directory_lease", None)
        if lease is None or not lease.active:
            return
        owner = self._read_owner(owner_path)
        if owner is None or process_owner_state(owner, self.state_dir, role) != "stale":
            return
        try:
            current_owner = owner_path.read_text(encoding="utf-8")
            current_pid = pid_path.read_text(encoding="utf-8").strip()
            if current_owner == json_dumps(owner, ensure_ascii=False, separators=(",", ":")) and current_pid == str(owner.get("pid", "")):
                pid_path.unlink(missing_ok=True)
                owner_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _lock_guard(self) -> bool:
        active_lease = getattr(self, "_state_directory_lease", None)
        if active_lease is not None:
            if active_lease.active:
                return False
            self._state_directory_lease = None
        lease = None
        try:
            from .install_identity import (
                state_directory_lease,
                validate_runtime_identity,
            )

            lease = state_directory_lease(self.state_dir, timeout=0.0)
            lease.__enter__()
            validate_runtime_identity(lease)
        except (ImportError, OSError, TimeoutError, ValueError):
            if lease is not None and lease.active:
                try:
                    lease.__exit__(None, None, None)
                except (ImportError, OSError):
                    pass
            return False
        self._state_directory_lease = lease
        return True

    def _unlock_guard(self) -> None:
        lease = getattr(self, "_state_directory_lease", None)
        self._state_directory_lease = None
        self._lock_fd = None
        if lease is None:
            return
        try:
            lease.__exit__(None, None, None)
        except (OSError, ImportError):
            pass

    def acquire(self) -> bool:
        owner = process_owner_record(os.getpid(), self.state_dir, "supervisor")
        if owner is None or not self._lock_guard():
            return False
        acquired = False
        published_lock = False
        try:
            if self.lock_path.exists():
                existing = self._read_owner(self.lock_path)
                if existing is None:
                    return False
                state = process_owner_state(existing, self.state_dir, "supervisor")
                if state != "stale":
                    return False
                # The OS guard serializes this stale-owner check and replacement.
                current = self._read_owner(self.lock_path)
                if current != existing or process_owner_state(current, self.state_dir, "supervisor") != "stale":
                    return False
                self.lock_path.unlink(missing_ok=True)
            if not atomic_json(self.lock_path, owner):
                return False
            published_lock = True
            if not atomic_json(self.owner_path, owner):
                return False
            self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
            acquired = True
            return True
        except (OSError, ValueError, TypeError):
            return False
        finally:
            if not acquired:
                if published_lock:
                    try:
                        if self._read_owner(self.lock_path) == owner:
                            self.lock_path.unlink(missing_ok=True)
                        if self._read_owner(self.owner_path) == owner:
                            self.owner_path.unlink(missing_ok=True)
                        if self.pid_path.read_text(encoding="utf-8").strip() == str(owner["pid"]):
                            self.pid_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                self._unlock_guard()

    def release_lock(self) -> None:
        try:
            owner = json.loads(self.lock_path.read_text(encoding="utf-8"))
            if process_owner_state(owner, self.state_dir, "supervisor") == "owned" and int(owner.get("pid", 0)) == os.getpid():
                self.lock_path.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError):
            pass
        try:
            owner = self._read_owner(self.owner_path)
            if owner and int(owner.get("pid", 0)) == os.getpid() and process_owner_state(owner, self.state_dir, "supervisor") == "owned":
                self.pid_path.unlink(missing_ok=True)
                self.owner_path.unlink(missing_ok=True)
        except (OSError, TypeError, ValueError):
            pass
        self._unlock_guard()

    def _owned_hub_child(self) -> bool:
        child = self.child
        owner = self.child_owner
        if child is None or owner is None:
            return False
        try:
            if child.poll() is not None or int(owner.get("pid", 0)) != int(child.pid):
                return False
        except (OSError, TypeError, ValueError, AttributeError):
            return False
        return process_owner_state(owner, self.state_dir, "hub") == "owned"

    def _listener_is_owned(self, listener_pid: int | None) -> bool:
        """Recognize the owned interpreter behind a Windows venv launcher."""
        if not self._owned_hub_child():
            return False
        if listener_pid == int(self.child.pid):
            return True
        if sys.platform != "win32" or not isinstance(listener_pid, int) or isinstance(listener_pid, bool):
            return False
        launcher = process_identity(int(self.child.pid))
        worker = process_identity(listener_pid)
        if not isinstance(launcher, dict) or not isinstance(worker, dict):
            return False
        interpreter = Path(str(launcher.get("executable", ""))).name.casefold()
        if interpreter not in {"python.exe", "pythonw.exe"}:
            return False
        if (Path(str(worker.get("executable", ""))).name.casefold() != interpreter
                or worker.get("pid") != listener_pid
                or worker.get("creation_identity") is None
                or process_parent_pid(listener_pid) != int(self.child.pid)):
            return False
        # Recheck both identities after reading the relationship. Unknown/reused
        # PIDs must never turn a foreign listener into a healthy managed Hub.
        return (process_identity(listener_pid) == worker
                and process_identity(int(self.child.pid)) == launcher
                and self._owned_hub_child())

    def hub_online(self) -> bool:
        self.last_health_error = ""
        if not self.child_ready:
            self.last_health_error = "child_not_ready"
            return False
        if not self._owned_hub_child():
            self.last_health_error = "child_identity_unverified"
            return False
        server = self.config["server"]
        host = "127.0.0.1"
        try:
            timeout = max(0.1, min(10.0, float(self.cfg.get("health_probe_timeout_seconds", 5.0))))
            with urlopen(Request(f"http://{host}:{int(server.get('port', 11435))}/health"), timeout=timeout) as response:
                if response.status != 200:
                    self.last_health_error = f"http_status_{response.status}"
                    return False
                try:
                    response.read()
                except (TimeoutError, socket.timeout):
                    self.last_health_error = "probe_timeout"
                    return False
                except URLError as exc:
                    is_timeout = isinstance(exc.reason, (TimeoutError, socket.timeout)) or "timed out" in str(exc.reason).lower()
                    self.last_health_error = "probe_timeout" if is_timeout else "probe_transport_error"
                    return False
                except OSError:
                    self.last_health_error = "probe_transport_error"
                    return False
                except Exception:
                    self.last_health_error = "probe_internal_error"
                    return False
            listener_pid = find_listening_pid(int(server.get("port", 11435)))
            healthy = self._listener_is_owned(listener_pid)
            if not healthy:
                self.last_health_error = "listener_identity_unverified"
            return healthy
        except HTTPError as exc:
            # Admission-control 503 means the process is alive and intentionally
            # shedding load. Recycling it here would amplify overload into restart churn.
            with exc:
                healthy = exc.code == 503 and self._listener_is_owned(
                    find_listening_pid(int(server.get("port", 11435)))
                )
                if not healthy:
                    self.last_health_error = "listener_identity_unverified" if exc.code == 503 else f"http_status_{exc.code}"
                return healthy
        except (TimeoutError, socket.timeout):
            self.last_health_error = "probe_timeout"
            return False
        except URLError as exc:
            is_timeout = isinstance(exc.reason, (TimeoutError, socket.timeout)) or "timed out" in str(exc.reason).lower()
            self.last_health_error = "probe_timeout" if is_timeout else "probe_transport_error"
            return False
        except Exception:
            self.last_health_error = "probe_internal_error"
            return False

    def hub_ready(self) -> bool:
        if not self._owned_hub_child():
            return False
        server = self.config["server"]
        host = "127.0.0.1"
        try:
            timeout = max(0.1, min(3.0, float(self.cfg.get("readiness_probe_timeout_seconds", 1.0))))
            with urlopen(Request(f"http://{host}:{int(server.get('port', 11435))}/ready"), timeout=timeout) as response:
                if response.status != 200:
                    return False
                payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict) or payload.get("ready") is not True:
                    return False
            listener_pid = find_listening_pid(int(server.get("port", 11435)))
            return self._listener_is_owned(listener_pid)
        except HTTPError as exc:
            with exc:
                return False
        except Exception:
            return False

    def write_status(self, state: str, error: str = "", ollama_online: bool | None = None) -> None:
        hub_pid = 0
        supervisor_owner = process_owner_record(os.getpid(), self.state_dir, "supervisor")
        if supervisor_owner:
            atomic_json(self.owner_path, supervisor_owner)
            try:
                atomic_write_file(self.pid_path, str(os.getpid()))
            except OSError as exc:
                self.log(f"supervisor pid marker write failed: {type(exc).__name__} errno={exc.errno}")
        hub_owner = self.child_owner
        if self.child is not None and self.child.poll() is None:
            if hub_owner is None:
                hub_owner = process_owner_record(int(self.child.pid), self.state_dir, "hub")
                self.child_owner = hub_owner
            if hub_owner and process_owner_state(hub_owner, self.state_dir, "hub") == "owned":
                hub_pid = int(hub_owner["pid"])
        if not hub_pid:
            existing_hub_owner = self._read_owner(self.hub_owner_path)
            if existing_hub_owner and process_owner_state(existing_hub_owner, self.state_dir, "hub") == "owned":
                hub_owner = existing_hub_owner
                hub_pid = int(existing_hub_owner["pid"])
        if hub_pid and hub_owner:
            if not self._persist_hub_owner(hub_owner):
                self.log("hub owner marker persistence failed")
        else:
            self._remove_stale_owner(self.hub_pid_path, self.hub_owner_path, "hub")
        status = {
            "state": state,
            "pid": os.getpid(),
            "hub_pid": hub_pid,
            "supervisor_owner": supervisor_owner,
            "hub_owner": hub_owner if hub_pid else None,
            "hub_ready": self.hub_ready() if state != "stopping" else False,
            "heartbeat": time.time(),
            "started_at": self.started_at,
            "restarts": self.restarts,
            "last_error": str(error)[:240],
            "ollama_online": False if state == "stopping" else ollama_online,
        }
        if state == "degraded" and self._state_version_mismatch is not None:
            found, target = self._state_version_mismatch
            status["startup_diagnostic"] = {
                "code": "state_version_mismatch",
                "found": found,
                "target": target,
            }
        atomic_json(self.status_path, status)

    def spawn_hub(self) -> subprocess.Popen[Any]:
        self._state_version_mismatch = None
        env = os.environ.copy()
        from .owned_model import _cuda_worker_environment

        cuda_environment = _cuda_worker_environment({"device": "cuda"})
        if cuda_environment is not None:
            env["CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK"] = cuda_environment[
                "CUBLASLT_DISABLE_CPU_INSTRUCTIONS_MASK"
            ]
        env["LOCAL_AI_CONFIG"] = self.config_path
        source_root = str(Path(__file__).resolve().parents[1])
        env["PYTHONPATH"] = source_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        py_exe = sys.executable
        if sys.platform == "win32":
            executable = Path(sys.executable)
            if executable.name.casefold() == "pythonw.exe":
                # The child pipes stderr; pythonw can surface startup failures as GUI dialogs.
                console_candidate = executable.with_name("python.exe")
                if not console_candidate.is_file():
                    raise FileNotFoundError(
                        f"Windows console interpreter is unavailable: {console_candidate}"
                    )
                py_exe = str(console_candidate)
        logs_dir = self.state_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "env": env, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE,
            **hidden_run_kwargs(detached=True),
        }
        if os.name != "nt":
            kwargs["start_new_session"] = True
        command = [py_exe, "-X", "utf8", "-X", "faulthandler", "-m", "local_ai_hub.http_server"]
        if sys.platform == "win32":
            # Windows children inherit this mode; suppress WER dialogs for background services.
            set_error_mode = ctypes.WinDLL("kernel32", use_last_error=True).SetErrorMode
            set_error_mode.argtypes = [ctypes.c_uint]
            set_error_mode.restype = ctypes.c_uint
            previous_error_mode = set_error_mode(0x0001 | 0x0002)
            try:
                return subprocess.Popen(command, **kwargs)
            finally:
                set_error_mode(previous_error_mode)
        return subprocess.Popen(command, **kwargs)

    def _persist_hub_owner(self, owner: dict[str, Any]) -> bool:
        if not atomic_json(self.hub_owner_path, owner):
            return False
        temp_pid = self.hub_pid_path.with_suffix(self.hub_pid_path.suffix + ".tmp")
        try:
            temp_pid.write_text(str(owner["pid"]), encoding="utf-8")
            os.replace(temp_pid, self.hub_pid_path)
            return True
        except OSError:
            try:
                temp_pid.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def _start_child(self) -> subprocess.Popen[Any]:
        previous_child = self.child
        if previous_child is not None and previous_child.poll() is not None:
            self._log_child_exit(previous_child, reason="already_exited_before_restart")
        self.child_ready = False
        child = self.spawn_hub()
        self.child = child
        # Open pidfd before any poll/wait can reap a fast-exiting child.
        self.child_pidfd = open_pidfd(int(child.pid))
        owner = process_owner_record(int(child.pid), self.state_dir, "hub")
        self.child_owner = owner
        if owner is None or not self._persist_hub_owner(owner):
            stopped = terminate_process_handle(child, self.child_pidfd, grace_seconds=2.0)
            if stopped:
                self._log_child_exit(child, reason="owner_tracking_failed")
                close_pidfd(self.child_pidfd)
                self.child_pidfd = None
                self.child = None
                self.child_owner = None
                self._remove_stale_owner(self.hub_pid_path, self.hub_owner_path, "hub")
            else:
                self.log("hub child tracking failed; retained-handle termination unavailable")
            raise RuntimeError("could not persist hub process owner after spawn")
        stderr_stream = getattr(child, "stderr", None)
        if stderr_stream is not None:
            threading.Thread(target=self._drain_hub_stderr, args=(stderr_stream, int(child.pid)), daemon=True).start()
        self.log(
            f"hub spawned pid={child.pid} supervisor_pid={os.getpid()} "
            f"stderr={self.state_dir / 'logs' / 'hub_stderr.log'} faulthandler=enabled"
        )
        return child

    def _log_child_exit(self, child: subprocess.Popen[Any], *, reason: str) -> None:
        exit_code = child.poll()
        native_status = f"0x{exit_code & 0xffffffff:08x}" if isinstance(exit_code, int) else "unknown"
        self.log(
            f"hub exited pid={child.pid} exit_code={exit_code} native_status={native_status} reason={reason}"
        )

    def _handle_signal(self, signum: int, _frame: Any = None) -> None:
        # Avoid logging/locks in a signal handler: the interrupted code may own them.
        self._stop_reason = f"signal={int(signum)}"
        self.stopping = True
        wake_writer = self._signal_wake_writer
        if wake_writer is not None:
            try:
                wake_writer.send(b"\0")
            except (OSError, ValueError):
                pass

    def _wait_interruptibly(self, timeout: float) -> bool:
        return self._stop_event.wait(max(0.0, float(timeout)))

    def _start_signal_wakeup(self) -> None:
        reader, writer = socket.socketpair()
        try:
            writer.setblocking(False)

            def relay_wakeup() -> None:
                try:
                    if reader.recv(1):
                        self._stop_event.set()
                except OSError:
                    pass

            relay = threading.Thread(
                target=relay_wakeup,
                name="local-ai-supervisor-signal-wakeup",
                daemon=True,
            )
            self._signal_wake_reader = reader
            self._signal_wake_writer = writer
            self._signal_wake_thread = relay
            relay.start()
        except BaseException:
            reader.close()
            writer.close()
            self._signal_wake_reader = None
            self._signal_wake_writer = None
            self._signal_wake_thread = None
            raise

    def _stop_signal_wakeup(self) -> None:
        reader = self._signal_wake_reader
        writer = self._signal_wake_writer
        relay = self._signal_wake_thread
        self._signal_wake_writer = None
        try:
            if writer is not None:
                try:
                    writer.send(b"\0")
                except (OSError, ValueError):
                    pass
                try:
                    writer.close()
                except OSError:
                    pass
            if relay is not None and relay.is_alive():
                relay.join(timeout=1.0)
        finally:
            if reader is not None:
                try:
                    reader.close()
                except OSError:
                    pass
            self._signal_wake_reader = None
            self._signal_wake_thread = None

    def terminate_child(self) -> bool:
        child = self.child
        was_running = child is not None and child.poll() is None
        if was_running:
            try:
                listener_pid = find_listening_pid(int(self.config.get("server", {}).get("port", 11435)))
            except Exception:
                self.log("hub listener identity unavailable; retained child left running")
                return False
            if listener_pid is not None and int(listener_pid) != int(child.pid) and self._listener_is_owned(listener_pid):
                worker_owner = process_owner_record(int(listener_pid), self.state_dir, "hub")
                if worker_owner is None or not self._listener_is_owned(listener_pid):
                    self.log("hub interpreter identity changed; retained child left running")
                    return False
                if not terminate_owned_process(worker_owner, self.state_dir, "hub", grace_seconds=5.0):
                    self.log("hub interpreter not signaled; safe process handle unavailable")
                    return False
            self.log(f"hub termination requested pid={child.pid}")
            if not terminate_process_handle(child, self.child_pidfd, grace_seconds=5.0):
                self.log("hub child not signaled; safe retained process handle unavailable")
                return False
        elif child is None:
            owner = self._read_owner(self.hub_owner_path)
            if owner and process_owner_state(owner, self.state_dir, "hub") == "owned":
                if not terminate_owned_process(owner, self.state_dir, "hub", grace_seconds=5.0):
                    self.log("hub owner not signaled; safe platform process handle unavailable")
                    return False
        if child is not None:
            try:
                child.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                if child.poll() is None:
                    return False
            self._log_child_exit(child, reason="termination_requested" if was_running else "already_exited")
            close_pidfd(self.child_pidfd)
            self.child_pidfd = None
            self.child = None
            self.child_owner = None
            self.child_ready = False
        self._remove_stale_owner(self.hub_pid_path, self.hub_owner_path, "hub")
        return True

    def _ensure_configured_backends(self) -> bool | None:
        manage_ollama = bool(self.cfg.get("manage_ollama", True))
        manage_llama_cpp = llama_cpp_managed_selected(self.config)
        llama = self.config.get("llama_cpp", {})
        managed_with_ollama = isinstance(llama, dict) and llama.get("managed_with_ollama") is True
        if manage_llama_cpp or managed_with_ollama:
            # Keep Hub HTTP available for eager native startup; lazy routes
            # remain scheduler-owned and this method never starts them.
            self._start_managed_llama_cpp()
        if not manage_ollama:
            return None
        if not manage_llama_cpp:
            return self.runtime.ensure_running()
        ollama = self.config.get("ollama", {})
        if isinstance(ollama, dict) and bool(ollama.get("enabled", False)):
            # This status field is the ordinary Ollama endpoint, not aggregate
            # inference readiness or a claim that lazy native is loaded.
            return self.runtime.ensure_independent_ollama(
                should_stop=lambda: self.stopping or self._stop_event.is_set())
        return None

    def run(self) -> int:
        if bool(self.cfg.get("respect_disabled_marker", True)) and self.disabled_path.exists():
            return 0
        if not self.acquire():
            return 0
        if bool(self.cfg.get("respect_disabled_marker", True)) and self.disabled_path.exists():
            self.release_lock(); return 0
        self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        supervisor_owner = process_owner_record(os.getpid(), self.state_dir, "supervisor")
        if supervisor_owner:
            atomic_json(self.owner_path, supervisor_owner)
        self._stop_reason = "loop_finished"

        interval = min(30.0, max(0.5, float(self.cfg.get("health_check_interval_seconds", 2.0))))
        unhealthy_grace = min(300.0, max(interval, float(self.cfg.get("unhealthy_grace_seconds", 45.0))))
        startup_grace = min(300.0, max(unhealthy_grace, float(self.cfg.get("startup_grace_seconds", 120.0))))
        initial_backoff = max(0.25, float(self.cfg.get("restart_backoff_initial_seconds", 1.0)))
        max_backoff = max(initial_backoff, float(self.cfg.get("restart_backoff_max_seconds", 30.0)))
        rapid_window = max(10.0, float(self.cfg.get("rapid_crash_window_seconds", 60.0)))
        rapid_limit = max(2, int(self.cfg.get("rapid_crash_limit", 8)))
        cooldown = max(5.0, float(self.cfg.get("rapid_crash_cooldown_seconds", 60.0)))
        backoff = initial_backoff
        unhealthy_since = 0.0
        self.log(f"supervisor started pid={os.getpid()} parent_pid={os.getppid()} executable={sys.executable}")
        try:
            self._start_signal_wakeup()
            try:
                self._start_mcp_http()
            except Exception as exc:
                self.log(f"HTTP MCP transport unavailable: {type(exc).__name__}")
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    signal.signal(sig, self._handle_signal)
                except Exception:
                    pass
            while not self.stopping:
                if bool(self.cfg.get("respect_disabled_marker", True)) and self.disabled_path.exists():
                    self.log("disabled marker observed; stopping")
                    self._stop_reason = "disabled_marker"
                    self.stopping = True
                    break
                self._retry_mcp_bind()
                if self.child is None:
                    try:
                        owner = find_listening_pid(int(self.config.get("server", {}).get("port", 11435)))
                    except Exception:
                        owner = None
                    if owner and int(owner) != os.getpid():
                        self.log(f"reaping stale hub listener pid {int(owner)} before managed start")
                        if not self.terminate_child():
                            self.log("hub listener retained; safe termination unavailable")
                            self._wait_interruptibly(interval)
                            continue
                now = time.monotonic()
                ollama_online = self._ensure_configured_backends()
                if self.child_ready and self.hub_online():
                    unhealthy_since = 0.0
                    backoff = initial_backoff
                    self.write_status("running", ollama_online=ollama_online)
                    self._wait_interruptibly(interval)
                    continue

                if unhealthy_since == 0.0:
                    unhealthy_since = now
                    if self.child_ready:
                        self.log(f"hub health probe failed: {getattr(self, 'last_health_error', 'probe_failed')}")
                if self.child is not None and self.child.poll() is None and now - unhealthy_since < unhealthy_grace:
                    self.write_status("starting", getattr(self, "last_health_error", "probe_failed"), ollama_online=ollama_online)
                    self._wait_interruptibly(interval)
                    continue
                if self.child is not None and self.child.poll() is None:
                    self.log(f"hub unhealthy beyond grace; recycling reason={getattr(self, 'last_health_error', 'probe_failed')}")
                    if not self.terminate_child():
                        self.write_status("degraded", "safe hub termination unavailable", ollama_online=ollama_online)
                        self._wait_interruptibly(backoff)
                        backoff = min(max_backoff, backoff * 2)
                        continue

                self.crashes = [t for t in self.crashes if now - t <= rapid_window]
                if len(self.crashes) >= rapid_limit:
                    self.write_status("cooldown", "rapid crash protection", ollama_online=ollama_online)
                    self._wait_interruptibly(cooldown)
                    self.crashes.clear()
                    continue
                try:
                    is_restart = self.spawns > 0
                    self._start_child()
                    self.spawns += 1
                    if is_restart:
                        self.restarts += 1
                        self.crashes.append(now)
                    self.write_status("starting", ollama_online=ollama_online)
                except Exception as exc:
                    self.log(f"hub spawn failed: {type(exc).__name__}: {exc}")
                    self.write_status("degraded", type(exc).__name__, ollama_online=ollama_online)

                # Cold startup may initialize several local derived stores and model
                # metadata. Do not recycle a live child using the much shorter runtime
                # unhealthy grace; that creates a self-sustaining restart storm.
                deadline = time.monotonic() + startup_grace
                startup_healthy = False
                while not self.stopping and time.monotonic() < deadline:
                    if self.hub_ready():
                        self.child_ready = True
                        if self.hub_online():
                            startup_healthy = True
                            break
                    if self.child is not None and self.child.poll() is not None:
                        break
                    self._wait_interruptibly(0.25)
                if self.stopping:
                    break
                if not self.child_ready or not startup_healthy:
                    self.log("hub failed startup health check; recycling after backoff")
                    if not self.terminate_child():
                        self.write_status("degraded", "safe hub termination unavailable", ollama_online=ollama_online)
                        self._wait_interruptibly(backoff)
                        backoff = min(max_backoff, backoff * 2)
                        continue
                    unhealthy_since = 0.0
                    self.write_status("degraded", "hub failed health check", ollama_online=ollama_online)
                    self._wait_interruptibly(backoff)
                    backoff = min(max_backoff, backoff * 2)
                else:
                    # A healthy cold start starts a fresh runtime grace period.
                    # Readiness and startup health retries above must not count as
                    # a post-start runtime outage.
                    unhealthy_since = 0.0
        except BaseException:
            self._stop_reason = "unhandled_exception"
            self.log(f"supervisor exception pid={os.getpid()}\n{traceback.format_exc()}")
            raise
        finally:
            if self._stop_reason == "disabled_marker" and self.child is not None:
                # The child watches the same marker and closes its GPU leases.
                # Bound the drain before falling back to retained-handle termination.
                try:
                    self.child.wait(timeout=15.0)
                except subprocess.TimeoutExpired:
                    self.log("hub cooperative shutdown timed out")
            self._stop_managed_llama_cpp()
            self._stop_signal_wakeup()
            try:
                self._stop_mcp_http()
            except Exception as exc:
                self.log(f"HTTP MCP transport shutdown failed: {type(exc).__name__}")
            self.write_status("stopping", ollama_online=False)
            if not self.terminate_child():
                self.log("shutdown left hub running; safe termination unavailable")
            self.release_lock()
            self.log(f"supervisor stopped pid={os.getpid()} reason={self._stop_reason}")
        return 0


def main() -> int:
    config_path = os.environ.get("LOCAL_AI_CONFIG")
    if "--config" in sys.argv:
        try:
            config_path = sys.argv[sys.argv.index("--config") + 1]
        except IndexError:
            pass
    return Supervisor(config_path).run()


if __name__ == "__main__":
    raise SystemExit(main())
