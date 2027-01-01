"""Explicitly owned Magnitude service lifecycle. Starting never loads a model."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import socket
import time
from typing import Any, Callable
import uuid
from urllib.request import Request
from urllib.parse import quote

from .llama_cpp import _cancel_response_on_stop, _open_interruptible_response, _read_response_body
from .magnitude_owner import MagnitudeOwnerGuard
from .process_utils import popen_managed, terminate_tree


@dataclass(frozen=True)
class MagnitudeLoadPlan:
    model_id: str
    context_tokens: int
    required_bytes: int
    device_id: str
    guard: Any


class MagnitudeOwnedService:
    """Own only the child created by this object; never adopt a running service."""

    def __init__(self, *, executable: Path, installation: Path, executable_sha256: str, manifest_sha256: str,
                 runtime_files: tuple[dict[str, Any], ...], model_store: Path, cache_root: Path, port: int,
                 admission_valid: Callable[[], bool], model_folder: Path | None = None,
                 start_deadline: float | None = None, should_stop: Callable[[], bool] | None = None):
        if (not all(path.is_absolute() for path in (executable, installation, model_store, cache_root))
                or not executable.is_file() or not installation.is_file()
                or not model_store.is_dir() or not cache_root.is_dir()
                or type(port) is not int or not 1 <= port <= 65535
                or not callable(admission_valid)):
            raise ValueError("Invalid Magnitude service configuration")
        self.executable = executable.resolve()
        self.installation = installation.resolve()
        if self.executable.parent != self.installation.parent / "bin":
            raise ValueError("Magnitude executable does not belong to installation")
        self.executable_sha256 = executable_sha256
        self.manifest_sha256 = manifest_sha256
        if not isinstance(runtime_files, (tuple, list)) or not runtime_files:
            raise ValueError("Magnitude runtime dependency closure is required")
        closure = []
        for row in runtime_files:
            if (not isinstance(row, dict) or set(row) != {"path", "sha256", "size_bytes"}
                    or not isinstance(row["path"], str) or not re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
                    or type(row["size_bytes"]) is not int or row["size_bytes"] < 0):
                raise ValueError("Invalid Magnitude runtime dependency closure")
            member = Path(row["path"]).resolve(strict=True)
            if not member.is_file() or not member.is_relative_to(self.installation.parent):
                raise ValueError("Magnitude runtime dependency escapes installation")
            closure.append((member, row["sha256"], row["size_bytes"]))
        if self.executable not in {member for member, _, _ in closure}:
            raise ValueError("Magnitude runtime dependency closure omits executable")
        self.runtime_files = tuple(closure)
        self.start_deadline = start_deadline
        self.should_stop = should_stop
        self.model_store = model_store.resolve()
        self.cache_root = cache_root.resolve()
        if model_folder is not None and (not model_folder.is_absolute() or not model_folder.is_dir()):
            raise ValueError("Magnitude model folder must be an existing absolute directory")
        self.model_folder = model_folder.resolve() if model_folder is not None else None
        self.port = port
        self.admission_valid = admission_valid
        self.process: Any | None = None
        self.guard: MagnitudeOwnerGuard | None = None
        self._token: str | None = None
        self._lifecycle_lock = threading.RLock()
        self._tree_stopped = False
        self._local_config_path: Path | None = None

    def _check_start(self) -> None:
        if ((self.should_stop is not None and self.should_stop())
                or (self.start_deadline is not None and time.monotonic() >= self.start_deadline)):
            raise InterruptedError("Magnitude runtime closure verification cancelled or expired")

    def start(self) -> None:
        """Launch the service under an already valid admission; no model request."""
        with self._lifecycle_lock:
            self._check_start()
            self._start()

    def _start(self) -> None:
        if self.process is not None:
            raise RuntimeError("Magnitude service already owned")
        # A previous unlink may have failed after the child was reaped.
        # Do not replace the only reference to that owned configuration.
        self._remove_local_config()
        if self.admission_valid() is not True:
            raise PermissionError("Magnitude service requires current admission")
        for path, expected in ((self.executable, self.executable_sha256),
                               (self.installation, self.manifest_sha256)):
            self._check_start()
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    self._check_start()
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise ValueError("Magnitude executable or manifest identity changed")
        for path, expected, size in self.runtime_files:
            self._check_start()
            if path.is_symlink() or path.resolve(strict=True) != path:
                raise ValueError("Magnitude runtime dependency identity changed")
            before = path.stat()
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    self._check_start()
                    digest.update(block)
            after = path.stat()
            before_identity = (
                before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            after_identity = (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
            if before_identity != after_identity or after.st_size != size or digest.hexdigest() != expected:
                raise ValueError("Magnitude runtime dependency identity changed")
        self._check_start()
        if self.admission_valid() is not True:
            raise PermissionError("Magnitude admission changed before launch")
        instance = uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        env = dict(os.environ)
        env["MAGNITUDE_ICN_AUTH_TOKEN"] = token
        args = [str(self.executable), "serve", "--installation", str(self.installation),
                "--bind", f"127.0.0.1:{self.port}", "--instance-id", instance,
                "--exit-on-stdin-eof", "--model-store", str(self.model_store),
                "--cache-root", str(self.cache_root)]
        local_config = {"roots": ([{"kind": "Folder", "path": str(self.model_folder), "enabled": True}]
                                  if self.model_folder else []), "added": [], "hidden": [], "drafters": []}
        try:
            # Native CLI expects a configuration file path. Keep it until the
            # owned process tree has stopped, since the runtime may reread it.
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_root,
                                             prefix="local-models-", suffix=".json", delete=False) as config:
                self._local_config_path = Path(config.name)
                json.dump(local_config, config, separators=(",", ":"))
            args += ["--local-models-config", str(self._local_config_path)]
            process = popen_managed(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, env=env)
        except BaseException:
            self._remove_local_config()
            raise
        self.process = process
        self._tree_stopped = False
        self._token = token
        try:
            self.guard = MagnitudeOwnerGuard(process, executable=self.executable,
                installation=self.installation, instance_id=instance, port=self.port,
                admission_valid=lambda: self.process is process and self.guard is not None and self.admission_valid())
        except BaseException:
            self.close()
            raise

    def stream_opener(self) -> Callable[..., Any]:
        if self.guard is None or self._token is None:
            raise RuntimeError("Magnitude service is not owned")
        return self.guard.stream_opener(token=self._token)

    def wait_listener(self, *, deadline: float, should_stop: Callable[[], bool] | None = None) -> None:
        """Wait for this child to bind, bounded by the preparation deadline."""
        guard = self.guard
        process = self.process
        while (guard is not None and process is not None and process.poll() is None
               and self.guard is guard and self.process is process):
            if time.monotonic() >= deadline or (should_stop and should_stop()):
                raise TimeoutError("Magnitude listener startup cancelled or expired")
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=0.1):
                    if guard(("127.0.0.1", self.port)):
                        return
                    raise PermissionError("Magnitude listener ownership changed")
            except ConnectionRefusedError:
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
        raise RuntimeError("Magnitude service exited before listener readiness")

    def read_metadata(self, path: str, *, deadline: float,
                      should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Read only allowlisted metadata from the currently owned listener."""
        if path not in {"/health", "/openapi.json", "/v1/models", "/api/v1/local-models",
                        "/api/v1/local-models/configuration"}:
            raise ValueError("Unsupported Magnitude metadata endpoint")
        return self._request_json(path, None, deadline=deadline, should_stop=should_stop)

    def _request_json(self, path: str, body: dict[str, Any] | None, *, deadline: float,
                      should_stop: Callable[[], bool] | None = None, expected_guard: Any = None,
                      method: str | None = None) -> dict[str, Any]:
        guard, token = self.guard, self._token
        if guard is None or token is None or (expected_guard is not None and guard is not expected_guard):
            raise RuntimeError("Magnitude service is not owned")
        target = f"http://127.0.0.1:{self.port}{path}"
        request = Request(target, data=None if body is None else json.dumps(body).encode("utf-8"), method=method,
                          headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})

        def verify(url: str, peer: tuple[Any, ...]) -> None:
            if url != target or self.guard is not guard or not guard(peer):
                raise PermissionError("Magnitude owner or admission changed")

        with _open_interruptible_response(request, deadline, should_stop, before_send=verify,
                                          allow_redirects=False) as response, \
                _cancel_response_on_stop(response, should_stop, deadline):
            if response.status != 200:
                raise RuntimeError("Magnitude metadata unavailable")
            value = json.loads(_read_response_body(response, deadline, should_stop, max_bytes=8 * 1024 * 1024))
        if not isinstance(value, dict):
            raise ValueError("Invalid Magnitude metadata")
        return value

    def plan_load(self, model_id: str, *, deadline: float,
                  should_stop: Callable[[], bool] | None = None) -> MagnitudeLoadPlan:
        """Request the native bodyless plan. Planning does not grant load permission."""
        if not isinstance(model_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", model_id):
            raise ValueError("Unsupported Magnitude model identifier")
        guard = self.guard
        schema = self.read_metadata("/openapi.json", deadline=deadline, should_stop=should_stop)
        paths = schema.get("paths")
        template = "/api/v1/models/{model_id}/load-plan"
        operation = paths.get(template, {}).get("post") if isinstance(paths, dict) and isinstance(paths.get(template), dict) else None
        response_schema = (((operation or {}).get("responses", {}).get("200", {}).get("content", {})
                            .get("application/json", {}).get("schema", {})) if isinstance(operation, dict) else {})
        if (guard is None or self.guard is not guard or not isinstance(operation, dict)
                or "requestBody" in operation
                or response_schema.get("$ref") != "#/components/schemas/ModelLoadPlan"):
            raise ValueError("Magnitude load-plan protocol unavailable")
        row = self._request_json(template.replace("{model_id}", quote(model_id, safe="")), None,
                                 method="POST", deadline=deadline, should_stop=should_stop, expected_guard=guard)
        context, required, device = row.get("contextWindowTokens"), row.get("requiredMemoryBytes"), row.get("device")
        if (type(context) is not int or context <= 0 or type(required) is not int or required <= 0
                or not isinstance(device, dict) or device.get("backend") != "cuda"
                or not isinstance(device.get("id"), str) or not device["id"].startswith("cuda:")
                or (row.get("devices") is not None and row["devices"] != [device])
                or self.guard is not guard):
            raise ValueError("Magnitude requires a single verified CUDA load plan")
        return MagnitudeLoadPlan(model_id, context, required, device["id"], guard)

    def find_local_model(self, model: Path, size: int, *, deadline: float,
                         should_stop: Callable[[], bool] | None = None) -> str:
        """Resolve exactly one installed local GGUF by its candidate-bound path and size."""
        if self.model_folder is None or model.resolve().parent != self.model_folder or type(size) is not int or size <= 0:
            raise ValueError("Magnitude model is outside the selected folder")
        inventory = self.read_metadata("/api/v1/local-models", deadline=deadline, should_stop=should_stop)
        if inventory.get("reconciliationComplete") is not True:
            raise RuntimeError("Magnitude local inventory is incomplete")
        matches = []
        for row in inventory.get("models", []):
            if (not isinstance(row, dict) or not isinstance(row.get("state"), dict)
                    or row["state"].get("_tag") != "Ready"):
                continue
            files = row.get("files")
            if (not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict)
                    or files[0].get("sizeBytes") != size or row.get("projector") is not None):
                continue
            path = files[0].get("path")
            identity = row.get("modelId")
            if isinstance(path, str) and Path(path).resolve() == model.resolve() and isinstance(identity, str) and identity.startswith("local:"):
                matches.append(identity)
        if len(matches) != 1:
            raise ValueError("Magnitude local model identity is ambiguous or unavailable")
        return matches[0]

    def configure_context(self, model_id: str, context: int, *, deadline: float,
                          should_stop: Callable[[], bool] | None = None) -> None:
        if type(context) is not int or context <= 0:
            raise ValueError("Invalid Magnitude context")
        guard = self.guard
        if guard is None:
            raise RuntimeError("Magnitude service is not owned")
        config = self.read_metadata("/api/v1/local-models/configuration", deadline=deadline, should_stop=should_stop)
        if not all(isinstance(config.get(key), list) for key in ("roots", "added", "hidden", "drafters")):
            raise ValueError("Invalid Magnitude local configuration")
        contexts = config.get("contexts", [])
        if not isinstance(contexts, list) or any(not isinstance(item, dict) for item in contexts):
            raise ValueError("Invalid Magnitude context configuration")
        config["contexts"] = [item for item in contexts if item.get("modelId") != model_id] + [
            {"modelId": model_id, "context": {"_tag": "Fixed", "tokens": context}}]
        result = self._request_json("/api/v1/local-models/configuration", config, method="PUT",
                                    deadline=deadline, should_stop=should_stop, expected_guard=guard)
        if result.get("contexts") != config["contexts"]:
            raise ValueError("Magnitude fixed context was not applied")

    def model_properties(self, model_id: str, *, deadline: float) -> dict[str, Any]:
        if not isinstance(model_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", model_id):
            raise ValueError("Unsupported Magnitude model identifier")
        guard = self.guard
        schema = self.read_metadata("/openapi.json", deadline=deadline)
        operation = schema.get("paths", {}).get("/api/v1/models/{model_id}/properties", {}).get("post", {})
        response = operation.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
        if guard is None or self.guard is not guard or "requestBody" in operation or response.get("$ref") != "#/components/schemas/PropsResponse":
            raise ValueError("Magnitude properties protocol unavailable")
        return self._request_json("/api/v1/models/" + quote(model_id, safe="") + "/properties", None,
                                  method="POST", deadline=deadline, expected_guard=guard)

    def ensure_instance(self, plan: MagnitudeLoadPlan, *, logical_model: str, grant: Any,
                        deadline: float, should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Load only after binding the full scheduler budget to the native plan."""
        from .basalt_capacity import NativeCapacityGrant
        from .basalt_resource_guard import sample_resources

        if (not isinstance(grant, NativeCapacityGrant) or grant.model != logical_model
                or grant.context_tokens != plan.context_tokens or self.guard is not plan.guard
                or not 0 < plan.required_bytes <= grant.model_budget_bytes):
            raise PermissionError("Magnitude native plan does not match scheduler admission")
        schema = self.read_metadata("/openapi.json", deadline=deadline, should_stop=should_stop)
        operation = schema.get("paths", {}).get("/api/v1/instances", {}).get("post", {})
        request = operation.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
        response = operation.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
        if (request.get("$ref") != "#/components/schemas/EnsureModelInstanceRequest"
                or response.get("$ref") != "#/components/schemas/ModelInstance"):
            raise ValueError("Magnitude instance protocol unavailable")
        sample = sample_resources(0)
        def gpu_uuid(value: str) -> str:
            return value.lower().removeprefix("cuda:").removeprefix("gpu-").replace("-", "")
        if (len(gpu_uuid(plan.device_id)) != 32 or gpu_uuid(plan.device_id) != gpu_uuid(sample.gpu_uuid)
                or not grant.valid() or sample.vram_free_bytes < grant.model_budget_bytes + grant.reserve_bytes
                or self.guard is not plan.guard or not grant.bind(grant.model_budget_bytes, sample)):
            raise PermissionError("Magnitude CUDA capacity binding failed")
        try:
            instance = self._request_json("/api/v1/instances", {"modelId": plan.model_id}, method="POST",
                                          deadline=deadline, should_stop=should_stop, expected_guard=plan.guard)
            lifecycle = instance.get("lifecycle", {})
            allocation = lifecycle.get("allocation", {})
            device = lifecycle.get("device", {})
            if (instance.get("modelId") != plan.model_id or not isinstance(instance.get("id"), str)
                    or lifecycle.get("_tag") != "Ready" or allocation.get("contextWindowTokens") != plan.context_tokens
                    or device != {"id": plan.device_id, "backend": "cuda"}
                    or (lifecycle.get("devices") is not None and lifecycle["devices"] != [device])):
                raise ValueError("Magnitude ready instance does not match the admitted plan")
            return instance
        except BaseException:
            # A dispatched create may have succeeded even if its response was lost.
            # Stop the exclusively owned service before releasing the scheduler lease.
            self.close()
            raise

    def inspect_protocol(self, *, deadline: float,
                         should_stop: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Check owner health and advertised routes without loading a model."""
        guard = self.guard
        health = self.read_metadata("/health", deadline=deadline, should_stop=should_stop)
        if guard is None or self.guard is not guard or health.get("instance_id", health.get("instanceId")) != guard.instance_id:
            raise ValueError("Magnitude health instance identity mismatch")
        schema = self.read_metadata("/openapi.json", deadline=deadline, should_stop=should_stop)
        paths = schema.get("paths")
        if (self.guard is not guard or not isinstance(paths, dict)
                or not isinstance(paths.get("/v1/chat/completions"), dict)
                or "post" not in paths["/v1/chat/completions"]):
            raise ValueError("Magnitude chat protocol unavailable")
        load_paths = sorted(path for path in paths if isinstance(path, str) and path.endswith("/load-plan"))
        return {"instance_id": guard.instance_id, "chat_available": True,
                "load_plan_paths": load_paths, "model_loaded": "not_checked", "runtime_qualified": False}

    def close(self, timeout: float = 10) -> None:
        """Close the private stdin and reap only this object's retained child."""
        with self._lifecycle_lock:
            self._close(timeout)

    def _remove_local_config(self) -> None:
        if self._local_config_path is not None:
            self._local_config_path.unlink(missing_ok=True)
            self._local_config_path = None

    def _close(self, timeout: float) -> None:
        process = self.process
        if process is None:
            self._remove_local_config()
            return
        self.guard = None
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                # The child may already have closed its pipe. Still reap its tree.
                pass
        # The managed handle owns the Windows Job Object or POSIX process
        # group. Keep it until tree cleanup is confirmed, even if the root exits.
        if not self._tree_stopped:
            if not terminate_tree(process.pid, process_handle=process, grace_seconds=timeout):
                raise RuntimeError("Magnitude owned process tree cleanup is unconfirmed")
            self._tree_stopped = True
        # Closing a Windows job terminates its members asynchronously. Reap
        # the retained child handle before dropping ownership.
        process.wait(timeout=timeout)
        self.process = None
        self._token = None
        self._tree_stopped = False
        self._remove_local_config()
