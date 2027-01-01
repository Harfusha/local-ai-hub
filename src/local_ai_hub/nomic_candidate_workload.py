"""Explicit local-only synthetic Nomic measurement workload.

No HTTP/MCP action, private corpus, new model route, capability evidence write
or automatic qualification. Only the registered Hub owner invokes this.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import time
from typing import Any

from .nomic_candidate_measurements import MeasurementHold, RUNTIME_ROSTER_SHA, canonical_digest, owner_identity
from .nomic_candidate_observer import candidate_input_digest
from .nomic_managed_owner import NOMIC_CUDA_ENGINE_SHA256, NOMIC_OWNED_EXECUTION_PROTOCOL
from .nomic_managed_preset import NomicHoldoutInputs, nomic_tokenize_payload
from .nomic_contract import NOMIC_V2_MOE_MODEL
from .nomic_retrieval_config import nomic_cuda_runtime_fingerprint

SYNTHETIC_MANIFEST_SHA = "99b97f94bfcd65c66359b10274682611a6f14efe8e3b034435a00c79f21f3e18"
NOMIC_CUDA_RUNTIME_MANIFEST_SHA = RUNTIME_ROSTER_SHA
_MODEL_BYTES = 370828256
_RUNTIME_BYTES = 835303248
_REQUIRED_MODULES = frozenset({"llama-server.exe", "llama-server-impl.dll", "llama-common.dll",
    "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-cuda.dll", "cudart64_13.dll",
    "cublas64_13.dll", "cublaslt64_13.dll"})


def _need(condition: bool, code: str) -> None:
    if not condition:
        raise MeasurementHold(code)


def synthetic_manifest() -> dict[str, Any]:
    """Only these synthetic, non-user inputs may enter the measurement path."""
    requests = []
    for role in ("query", "document"):
        for language in ("cs", "en"):
            for i in range(1, 21):
                if role == "query":
                    texts = [f"Jak ověřit syntetickou položku {i} v seznamu a zachovat její pořadí?" if language == "cs"
                             else f"How can synthetic item {i} be verified in a list while preserving its order?"]
                elif language == "cs":
                    texts = [
                        f"Syntetický záznam {i}: seznam položek se řadí podle pořadového čísla a zachovává původní hodnoty.",
                        f"Kontrola {i}: prázdný vstup se odmítne a výsledek má přesně jednu identitu.",
                        f"Příklad {i}: funkce pouze načte strukturu a předá výsledek bez změny zdrojového záznamu.",
                        f"Měření {i}: vyhodnotí se počet prvků, pořadí a úplnost odpovědi.",
                    ]
                else:
                    texts = [
                        f"Synthetic record {i}: the item list is ordered by ordinal and preserves original values.",
                        f"Check {i}: empty input is rejected and the result has exactly one identity.",
                        f"Example {i}: the function only reads the structure and returns the result without changing the source record.",
                        f"Measurement {i}: evaluate item count, order and response completeness.",
                    ]
                requests.append({"role": role, "language": language, "texts": texts})
    return {"schema": "nomic_synthetic_measurement_workload.v1", "kind": "synthetic_local_only", "requests": requests}


def _manifest_rows(raw: bytes) -> tuple[str, dict[str, dict[str, Any]], str]:
    _need(type(raw) is bytes and hashlib.sha256(raw).hexdigest() == RUNTIME_ROSTER_SHA,
          "candidate_runtime_manifest_pin")
    data = json.loads(raw.decode("utf-8"))
    rows = data.get("files")
    _need(type(rows) is list and len(rows) == 27 and type(data.get("root")) is str
          and PureWindowsPath(data["root"]).is_absolute(), "candidate_runtime_manifest_shape")
    result = {}
    for row in rows:
        _need(type(row) is dict and set(row) == {"name", "bytes", "sha256", "stable"}
              and type(row["name"]) is str and re.fullmatch(r"[a-zA-Z0-9._-]+", row["name"]) is not None
              and row["name"].casefold() not in result and row["stable"] is True
              and type(row["bytes"]) is int and row["bytes"] > 0
              and type(row["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", row["sha256"]) is not None,
              "candidate_runtime_manifest_row")
        result[row["name"].casefold()] = dict(row)
    _need(sum(r["bytes"] for r in result.values()) == _RUNTIME_BYTES
          and _REQUIRED_MODULES.issubset(result)
          and result["llama-server.exe"]["sha256"] == NOMIC_CUDA_ENGINE_SHA256,
          "candidate_runtime_manifest_roster")
    snapshot_entries = [{"path": r["name"], "size": r["bytes"], "sha256": r["sha256"]}
                        for r in sorted(result.values(), key=lambda row: row["name"])]
    digest = hashlib.sha256(json.dumps(snapshot_entries, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=False).encode("utf-8")).hexdigest()
    return data["root"], result, digest


def _ordinary_roster(root: Path, manifest: dict[str, dict[str, Any]]) -> None:
    for path in (root, *root.parents):
        st = path.lstat()
        _need(stat.S_ISDIR(st.st_mode) and not path.is_symlink()
              and not (getattr(st, "st_file_attributes", 0) & 0x400)
              and os.path.normcase(str(path.resolve(strict=True))) == os.path.normcase(str(path)),
              "candidate_runtime_ancestry")
    actual = list(root.iterdir())
    _need({p.name for p in actual} == {r["name"] for r in manifest.values()}
          and len(actual) == len(manifest), "candidate_runtime_roster_drift")
    for path in actual:
        st = path.lstat()
        _need(stat.S_ISREG(st.st_mode) and not path.is_symlink()
              and not (getattr(st, "st_file_attributes", 0) & 0x400)
              and st.st_size == manifest[path.name.casefold()]["bytes"],
              "candidate_runtime_file_drift")


def _configured_cuda_bin(config: dict[str, Any]) -> Path:
    from .llama_cpp_runtime import CUDA_VERSION

    # Mirror the dedicated owner's unmodified engine_dir, not its private PID/log directory.
    _need(os.name == "nt", "candidate_runtime_root_mismatch")
    state = config.get("server", {}).get("state_dir", "~/.local-ai-hub/state")
    return Path(str(state)).expanduser().resolve() / "runtime" / f"llama.cpp-{CUDA_VERSION}-cuda" / "bin"


def _runtime_ready(root: Path, expected_root: str, manifest: dict[str, dict[str, Any]],
                   expected_digest: str, check: Any):
    from .model_file_identity import snapshot_digest_info_for_load

    _need(os.name == "nt" and ntpath.normcase(str(root)) == ntpath.normcase(expected_root),
          "candidate_runtime_root_mismatch")
    _ordinary_roster(root, manifest)
    result = snapshot_digest_info_for_load(root, max_bytes=_RUNTIME_BYTES, check=check,
                                          full_postcheck_if_unavailable=True, require_reliable_observation=True)
    _need(result is not None and result[0] == (expected_digest, _RUNTIME_BYTES),
          "candidate_runtime_disk_digest")
    _ordinary_roster(root, manifest)
    _need(result[1]() is True, "candidate_runtime_disk_changed")
    return result[1]


def _loaded_names(paths: list[str], root: Path, manifest: dict[str, dict[str, Any]]) -> list[str]:
    """The known CUDA release module paths, not an OS-wide DLL audit."""
    prefix = ntpath.normcase(ntpath.normpath(str(root)))
    seen = set()
    for raw in paths:
        _need(type(raw) is str and PureWindowsPath(raw).is_absolute(), "candidate_loaded_module_path")
        full = ntpath.normcase(ntpath.normpath(raw))
        name = ntpath.basename(full).casefold()
        if name in manifest:
            _need(full == ntpath.join(prefix, manifest[name]["name"].casefold()) and name not in seen,
                  "candidate_loaded_module_foreign")
            seen.add(name)
        elif (ntpath.dirname(full) == prefix
              or (name.startswith(("llama-", "ggml-", "cublas", "cudart")) and name.endswith(".dll"))):
            raise MeasurementHold("candidate_loaded_module_unexpected")
    _need(_REQUIRED_MODULES.issubset(seen), "candidate_loaded_module_missing")
    return sorted(seen)


def _observe_loaded(owner: Any, manifest: dict[str, dict[str, Any]]) -> list[str]:
    """Read only the original retained Popen handle and exact retained Job."""
    import ctypes
    from ctypes import wintypes
    from .process_utils import process_identity, windows_job_contains_process

    _need(os.name == "nt" and ctypes.sizeof(ctypes.c_void_p) == 8,
          "candidate_loaded_module_platform")
    process, job = owner._managed_process, owner._owned_job
    before = process_identity(process.pid) if process is not None else None
    _need(process is not None and job and getattr(process, "_local_ai_job_handle", None) is job
          and process.poll() is None and type(before) is dict and before == owner._managed_process_identity
          and windows_job_contains_process(job, process.pid, before) is True,
          "candidate_loaded_owner_identity")
    psapi = ctypes.WinDLL("psapi.dll", use_last_error=True)
    enum = psapi.EnumProcessModulesEx
    enum.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                     ctypes.POINTER(wintypes.DWORD), wintypes.DWORD)
    enum.restype = wintypes.BOOL
    namefn = psapi.GetModuleFileNameExW
    namefn.argtypes = (wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
    namefn.restype = wintypes.DWORD
    handle = wintypes.HANDLE(int(process._handle))
    modules, needed = (wintypes.HMODULE * 512)(), wintypes.DWORD()
    _need(bool(enum(handle, modules, ctypes.sizeof(modules), ctypes.byref(needed), 3))
          and 0 < needed.value <= ctypes.sizeof(modules)
          and needed.value % ctypes.sizeof(wintypes.HMODULE) == 0,
          "candidate_loaded_modules_unavailable")
    paths = []
    for module in modules[:needed.value // ctypes.sizeof(wintypes.HMODULE)]:
        buffer = ctypes.create_unicode_buffer(32768)
        count = namefn(handle, module, buffer, len(buffer))
        _need(0 < count < len(buffer), "candidate_loaded_module_path")
        paths.append(buffer.value)
    names = _loaded_names(paths, owner.engine_path.parent, manifest)
    _need(owner._managed_process is process and process.poll() is None
          and process_identity(process.pid) == before and getattr(process, "_local_ai_job_handle", None) is job
          and windows_job_contains_process(job, process.pid, before) is True,
          "candidate_loaded_owner_changed")
    return names


def _resource(config: dict[str, Any], expected_gpu: str | None, *, loading: bool) -> dict[str, Any]:
    from .gpu_monitor import get_gpu_telemetry
    from .gpu_sharing import sharing_budget, estimate_weight_budget
    from .background_gpu import _host_memory_admission

    gpu = get_gpu_telemetry(refresh=True)
    _need(type(gpu) is dict, "candidate_resource_unavailable")
    identity, stamp = gpu.get("capacity_gpu_identity"), gpu.get("timestamp")
    _need(gpu.get("available") is True and gpu.get("live_metrics") is True and gpu.get("vendor") == "nvidia"
          and gpu.get("backend") == "cuda" and gpu.get("integrated") is not True and gpu.get("shared_memory") is not True
          and gpu.get("telemetry_stale", False) is False and type(gpu.get("capacity_gpu_index")) is int
          and gpu["capacity_gpu_index"] == 0 and type(identity) is str and re.fullmatch(r"[0-9a-f]{64}", identity)
          and (expected_gpu is None or expected_gpu == identity)
          and type(stamp) in (int, float) and math.isfinite(stamp) and 0 <= time.time() - stamp <= 5,
          "candidate_resource_identity")
    budget = sharing_budget(gpu, config)
    needed = estimate_weight_budget(_MODEL_BYTES)
    _need(type(needed) is int and needed == 1649355680 and budget is not None
          and budget[1] > 0 and budget[1] >= (needed if loading else 0),
          "candidate_resource_capacity")
    total = int(gpu["vram_total_mb"] * 1024**2)
    available = int(gpu["vram_available_mb"] * 1024**2)
    protected = total - budget[0]
    _need(0 < total and 0 <= available <= total and 0 <= protected <= total
          and available - protected == budget[1]
          and available >= protected + (needed if loading else 0),
          "candidate_resource_inconsistent")
    floor = 5 * 1024**3 + (needed if loading else 0)
    _need(_host_memory_admission(floor) is None and 0 <= time.time() - stamp <= 5,
          "candidate_resource_host_floor")
    return {"gpu_identity": identity, "gpu_index": 0, "timestamp": stamp,
            "vram_total_bytes": total,
            "vram_available_bytes": available,
            "protected_headroom_bytes": protected,
            "requested_model_budget_bytes": needed, "host_admission_floor_bytes": floor,
            "host_admission_passed": True, "loading": loading}


def _ordinary_log_ancestors(path: Path, *, allow_missing_parent: bool) -> None:
    for i, ancestor in enumerate(path.parents):
        try:
            st = ancestor.lstat()
        except FileNotFoundError:
            _need(allow_missing_parent and i == 0, "candidate_startup_log_ancestry")
            continue
        _need(stat.S_ISDIR(st.st_mode) and not ancestor.is_symlink()
              and not (getattr(st, "st_file_attributes", 0) & 0x400)
              and os.path.normcase(str(ancestor.resolve(strict=True))) == os.path.normcase(str(ancestor)),
              "candidate_startup_log_ancestry")


def _log_identity(st: Any) -> tuple[int, int, int]:
    birth = getattr(st, "st_birthtime_ns", None)
    _need(stat.S_ISREG(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 0x400)
          and st.st_nlink == 1 and st.st_dev > 0 and st.st_ino > 0
          and type(birth) is int and birth > 0, "candidate_startup_log_identity")
    return st.st_dev, st.st_ino, birth


def _log_anchor(owner: Any) -> tuple[Path, tuple[int, int, int] | None, int, int]:
    """Record only existing log metadata; never read earlier appended bytes."""
    path = owner.log_path
    _need(path == owner.runtime_dir / "llama.cpp-embedding.log" and path.is_absolute(),
          "candidate_startup_log_path")
    _ordinary_log_ancestors(path, allow_missing_parent=True)
    observed_at = time.time_ns()
    try:
        st = path.lstat()
    except FileNotFoundError:
        return path, None, 0, observed_at
    return path, _log_identity(st), st.st_size, observed_at


def _parse_placement(raw: bytes) -> dict[str, Any]:
    """Exact b13584 load_tensors declarations and nonzero CUDA0 model buffer.

    Source llama-model.cpp 30b3543c, exact Q5 12-layer topology. The CPU
    input buffer may still exist; this is not a claim that every tensor is GPU.
    """
    lines = raw.decode("utf-8").splitlines()
    layers, buffers = [], []
    for line in lines:
        match = re.search(r"(?:^|\s)load_tensors:\s*offloaded\s+(\d+)/(\d+) layers to GPU\s*$", line)
        if match:
            layers.append((int(match[1]), int(match[2])))
        match = re.search(r"(?:^|\s)load_tensors:\s*CUDA(\d+) model buffer size =\s*(\d+(?:\.\d+)?) MiB\s*$", line)
        if match:
            size = float(match[2])
            _need(match[1] == "0" and math.isfinite(size) and size > 0,
                  "candidate_startup_log_foreign_cuda_buffer")
            buffers.append(size)
    _need(layers == [(13, 13)] and 1 <= len(buffers) <= 16,
          "candidate_startup_log_placement_unconfirmed")
    return {"offloaded_layers": 13, "total_offloadable_layers": 13,
            "cuda0_model_buffer_mib": math.fsum(buffers),
            "fresh_startup_log_sha256": hashlib.sha256(raw).hexdigest(),
            "fresh_startup_log_bytes": len(raw)}


def _observe_startup_placement(owner: Any, anchor: tuple[Any, ...]) -> dict[str, Any]:
    path, original, offset, observed_at = anchor
    _need(path == owner.log_path, "candidate_startup_log_path")
    _ordinary_log_ancestors(path, allow_missing_parent=False)
    before = path.lstat()
    ident = _log_identity(before)
    _need((ident == original if original is not None else ident[2] >= observed_at)
          and 0 <= offset < before.st_size and before.st_size - offset <= 1024**2,
          "candidate_startup_log_scope")
    def signature(st):
        return _log_identity(st), st.st_size, st.st_mtime_ns
    expected = signature(before)
    # This never reads bytes preceding the captured prelaunch offset.
    with path.open("rb", buffering=0) as source:
        _need(signature(os.fstat(source.fileno())) == expected, "candidate_startup_log_changed")
        source.seek(offset)
        raw = source.read(before.st_size - offset)
        _need(len(raw) == before.st_size - offset
              and signature(os.fstat(source.fileno())) == expected, "candidate_startup_log_changed")
    _need(signature(path.lstat()) == expected, "candidate_startup_log_changed")
    return _parse_placement(raw)


class NomicMeasuredWorkload:
    """One explicitly pinned synthetic suite; actual authority stays in _run_owned_nomic."""

    def __init__(self, *, approved_manifest_sha256: str, runtime_manifest_raw: bytes,
                 run_id: str, valid_until: str, wire_encoding: str | None = None):
        _need(wire_encoding is None or (type(wire_encoding) is str and wire_encoding in ("float", "base64")),
              "candidate_wire_format_invalid")
        self.wire_encoding = wire_encoding
        self.wire_comparison = None
        manifest = synthetic_manifest()
        _need(approved_manifest_sha256 == SYNTHETIC_MANIFEST_SHA
              and canonical_digest(manifest) == SYNTHETIC_MANIFEST_SHA
              and type(run_id) is str and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", run_id),
              "candidate_measurement_manifest_unapproved")
        now = datetime.now(timezone.utc)
        try:
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
        except (ValueError, TypeError, AttributeError) as exc:
            raise MeasurementHold("candidate_measurement_expiry") from exc
        _need(expiry.tzinfo is not None and now < expiry <= now + timedelta(hours=24),
              "candidate_measurement_expiry")
        self.started_at, self.valid_until, self.run_id = now.isoformat(), expiry.isoformat(), run_id
        self.requests = manifest["requests"]
        self.root, self.runtime_manifest, self.snapshot_digest = _manifest_rows(runtime_manifest_raw)
        self.plans: list[dict[str, Any]] = []
        self.resources: list[dict[str, Any]] = []
        self.loaded: list[list[str]] = []
        self._still_matches = None
        self.fragment = self.durable = None
        self.host_fingerprint = None
        self.log_anchor = self.placement = None

    def preflight_runtime(self, config: dict[str, Any]) -> None:
        """Reject obvious drift before waiting for or claiming GPU capacity."""
        root = _configured_cuda_bin(config)
        _need(ntpath.normcase(str(root)) == ntpath.normcase(self.root), "candidate_runtime_root_mismatch")
        _ordinary_roster(root, self.runtime_manifest)

    def _manifest_current(self) -> None:
        _need(canonical_digest({"schema": "nomic_synthetic_measurement_workload.v1",
                                "kind": "synthetic_local_only", "requests": self.requests}) == SYNTHETIC_MANIFEST_SHA,
              "candidate_measurement_manifest_changed")

    def before_start(self, owner: Any, preset: Any, budget: Any, deadline: float, stop: Any) -> None:
        from .model_capability_matrix import host_fingerprint

        self._manifest_current()
        self.plans = []
        total = 0
        for i, request in enumerate(self.requests):
            role, language, texts = request["role"], request["language"], request["texts"]
            query = role == "query"
            self.plans.append({"request_id": canonical_digest({"dataset": SYNTHETIC_MANIFEST_SHA, "index": i}),
                               "role": role, "language": language, "item_count": len(texts),
                               "input_sha256": candidate_input_digest(preset, texts, query=query)})
            total += 512 * len(texts)
        _need(len(self.plans) == 80 and total == 102400, "candidate_measurement_plan_roster")
        budget.check("Nomic measured workload preflight")
        snapshot = budget.snapshot()
        limits, usage = snapshot["limits"], snapshot["usage"]
        _need(limits["max_auxiliary_calls"] - usage["auxiliary_calls"] >= len(self.plans)
              and limits["max_auxiliary_input_tokens"] - usage["auxiliary_input_tokens"] >= total
              and limits["max_input_tokens_per_call"] >= 2048,
              "candidate_measurement_budget")
        self.host_fingerprint = host_fingerprint(owner.config["_hardware"])
        _need(type(self.host_fingerprint) is str and re.fullmatch(r"[0-9a-f]{64}", self.host_fingerprint),
              "candidate_measurement_host")
        owner._active(deadline, stop)
        def check():
            if stop():
                raise MeasurementHold("candidate_measurement_cancelled")
        self._still_matches = _runtime_ready(owner.engine_path.parent, self.root,
                                             self.runtime_manifest, self.snapshot_digest, check)
        owner._active(deadline, stop)
        self.resources.append(_resource(owner.config, None, loading=True))
        self.log_anchor = _log_anchor(owner)
        owner._active(deadline, stop)

    def _loaded_check(self, owner: Any, receipt: dict[str, Any], deadline: float, stop: Any) -> None:
        owner._current(deadline, stop)
        _ordinary_roster(owner.engine_path.parent, self.runtime_manifest)
        _need(self._still_matches is not None and self._still_matches() is True,
              "candidate_runtime_disk_changed")
        self.loaded.append(_observe_loaded(owner, self.runtime_manifest))
        self.resources.append(_resource(owner.config, receipt["gpu_identity"], loading=False))
        owner._current(deadline, stop)
        _need(self._still_matches() is True, "candidate_runtime_disk_changed")

    def run(self, owner: Any, measured: Any, receipt: dict[str, Any], preset: Any,
            deadline: float, stop: Any) -> None:
        from .auxiliary_execution import auxiliary_identity, auxiliary_call, admit_auxiliary

        self._manifest_current()
        _need(getattr(measured, "wire_encoding", None) == self.wire_encoding, "candidate_wire_format_changed")
        identity = owner_identity(receipt)
        _need(identity["gpu_identity"] == self.resources[0]["gpu_identity"]
              and len(self.plans) == len(self.requests) == 80, "candidate_measurement_owner_binding")
        owner._verify_durable_binding(owner._capacity_lease, owner._managed_process)
        measured.require_durable_terminal_row()
        self._loaded_check(owner, receipt, deadline, stop)
        self.placement = _observe_startup_placement(owner, self.log_anchor)
        owner._current(deadline, stop)
        for plan, request in zip(self.plans, self.requests):
            _need(not stop(), "candidate_measurement_cancelled")
            query = plan["role"] == "query"
            texts = list(request["texts"])
            payload = {"model": preset.alias,
                       "input": [nomic_tokenize_payload(preset, text, query=query)["content"] for text in texts],
                       "encoding_format": self.wire_encoding or "float", "embd_normalize": 2}
            upper = 512 * len(texts)
            execution = auxiliary_identity(model_digest=receipt["model_digest"], provider="llama_cpp", device="cuda:0",
                                           payload=payload, contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                                           runtime_version=receipt["build_info"], quantization="Q5_K_M")
            admit_auxiliary(owner.config, kind="embedding", model=preset.alias, purpose=plan["role"],
                            payload=payload, execution=execution, input_tokens=upper,
                            resource_counts={"items": len(texts)}, language=plan["language"])
            with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=upper):
                # The exact measured owner validates the actual same-input normalized
                # result. Never retain or export vectors in this diagnostic path.
                measured.embed(texts, query=query, language=plan["language"], plan=plan,
                               deadline=deadline, should_stop=stop)
        self._loaded_check(owner, receipt, deadline, stop)
        owner._verify_durable_binding(owner._capacity_lease, owner._managed_process)

    def owner_finished(self, owner: Any, measured: Any) -> dict[str, Any]:
        _need(owner.cleanup_event.is_set() and owner._job_closed and owner._marker_cleaned
              and owner._capacity_lease is None and owner._managed_process is None and owner._owned_job is None,
              "candidate_measurement_owner_cleanup")
        self.fragment = measured.observation_fields()
        self.durable = measured.durable_terminal_fields()
        if self.wire_encoding is not None:
            wire = measured.wire_comparison_fields()
            _need(wire["encoding_format"] == self.wire_encoding and len(wire["requests"]) == len(self.plans)
                  and all(row["request_id"] == plan["request_id"]
                          and row["input_sha256"] == plan["input_sha256"]
                          and row["item_count"] == plan["item_count"]
                          for row, plan in zip(wire["requests"], self.plans)),
                  "candidate_wire_measurement_binding")
            self.wire_comparison = wire
        _need(len(self.fragment["owner_observation_fields"]["requests"]) == len(self.plans) == 80
              and self.durable["job_active_processes"] == 0 and len(self.loaded) == 2 and len(self.resources) == 3
              and type(self.placement) is dict and self.placement.get("offloaded_layers") == 13
              and self.placement.get("total_offloadable_layers") == 13
              and self.placement.get("cuda0_model_buffer_mib", 0) > 0,
              "candidate_measurement_incomplete")
        return {"success": True, "candidate_only": True, "production_authorized": False}

    def parent_finished(self, store: Any, reservation: tuple[str, str], owner: Any) -> dict[str, Any]:
        from .nomic_terminal_evidence import windows_host_identity
        from .model_capability_matrix import host_fingerprint

        _need(self.fragment is not None and self.durable is not None
              and owner.cleanup_event.is_set() and owner._capacity_lease is None
              and windows_host_identity() == self.durable["host_identity_sha256"]
              and host_fingerprint(owner.config["_hardware"]) == self.host_fingerprint,
              "candidate_measurement_parent_binding")
        generation = reservation[1]
        parent, present, reason, rows, internal = store.status_snapshot()
        _need(reason is None and internal is None and type(rows) is list
              and ((present is False and parent is None)
                   or (present is True and type(parent) is dict and parent.get("generation") not in (None, generation)))
              and all(type(row) is dict and row.get("reservation_generation") not in (None, generation) for row in rows),
              "candidate_measurement_parent_release_unconfirmed")
        fields = self.fragment["owner_observation_fields"]
        actual_identity = owner_identity(self.fragment["owner_receipt"])
        _need(generation == actual_identity["reservation_generation"]
              and self.durable["gpu_identity"] == actual_identity["gpu_identity"]
              and all(r["gpu_identity"] == actual_identity["gpu_identity"] for r in self.resources)
              and self.durable["requested_bytes"] == self.resources[0]["requested_model_budget_bytes"],
              "candidate_measurement_resource_binding")
        resource = {"schema": "nomic_measured_resource.v1", "owner_identity_sha256": fields["owner_identity_sha256"],
                    "requested_model_budget_bytes": self.durable["requested_bytes"], "samples": self.resources}
        closure = {"schema": "nomic_measured_loaded_runtime.v1", "manifest_sha256": RUNTIME_ROSTER_SHA,
                   "snapshot_sha256": self.snapshot_digest, "owner_identity_sha256": fields["owner_identity_sha256"],
                   "ready_loaded_names": self.loaded[0], "final_loaded_names": self.loaded[1],
                   "actual_startup_placement": self.placement}
        trace = {"schema": "nomic_measured_owner_trace.v1", "owner_identity_sha256": fields["owner_identity_sha256"],
                 "durable_terminal": self.durable, "peak_observed_ns": self.fragment["peak_observed_ns"],
                 "owner_observation_sha256": canonical_digest(fields),
                 "parent_generation": generation, "parent_release_confirmed": True}
        runtime = nomic_cuda_runtime_fingerprint()
        if self.wire_encoding == "base64":
            runtime = canonical_digest({"schema": "nomic_owned_candidate_wire_runtime.v1",
                        "base_runtime_fingerprint": runtime, "encoding_format": "base64",
                        "decoder": "canonical-f32le-768"})
        wire_report = None
        if self.wire_encoding is not None:
            _need(type(self.wire_comparison) is dict, "candidate_wire_measurement_missing")
            wire_report = {"schema": "nomic_owned_candidate_wire_comparison.v1",
                           "owner_identity_sha256": fields["owner_identity_sha256"],
                           "dataset_sha256": SYNTHETIC_MANIFEST_SHA, "runtime_fingerprint": runtime,
                           **self.wire_comparison}
            trace["wire_comparison_sha256"] = canonical_digest(wire_report)
        terminal = {"schema": "nomic_wide_stock_cuda_terminal_v1",
                    "owner_identity_sha256": fields["owner_identity_sha256"],
                    "runtime_manifest_sha256": RUNTIME_ROSTER_SHA,
                    "owner_trace_sha256": canonical_digest(trace),
                    "resource_receipt_sha256": canonical_digest(resource),
                    "runtime_closure_receipt_sha256": canonical_digest(closure),
                    "owner_verified": True, "placement_confirmed": True, "runtime_closure_verified": True,
                    "source_final_verified": True, "job_root_terminal": True, "marker_cleaned": True,
                    "capacity_cas_released": True, "parent_released": True, "cleanup_verified": True, "guard": []}
        observation = {"schema": "nomic_owned_candidate_measurement.v1", "run_id": self.run_id,
                       "dataset_sha256": SYNTHETIC_MANIFEST_SHA, "host_fingerprint": self.host_fingerprint,
                       "runtime_fingerprint": runtime,
                       "terminal_sha256": canonical_digest(terminal),
                       "resource_receipt_sha256": terminal["resource_receipt_sha256"], **fields}
        _need(datetime.now(timezone.utc) < datetime.fromisoformat(self.valid_until),
              "candidate_measurement_expired")
        return {"success": True, "candidate_only": True, "synthetic_only": True,
                "production_authorized": False, "qualification_receipt_issued": False, "activation_allowed": False,
                "cleanup_confirmed": True, "independent_review_required": True,
                "latency_scope": "owner_embed_including_tokenize_and_result_validation_excludes_outer_queue_admission",
                "cold_load_scope": "admitted_owner_start_to_loaded_receipt_excludes_prior_runtime_closure_preflight",
                "owner_receipt": self.fragment["owner_receipt"], "planned_requests": self.plans,
                "observation": observation, "terminal": terminal,
                "owner_trace": trace, "resource_receipt": resource, "runtime_closure_receipt": closure,
                "observation_sha256": canonical_digest(observation), "terminal_sha256": canonical_digest(terminal),
                "started_at": self.started_at, "valid_until": self.valid_until,
                **({"wire_comparison": wire_report,
                    "wire_comparison_sha256": trace["wire_comparison_sha256"]} if wire_report is not None else {})}


class NomicHeldOutMeasurementWorkload(NomicMeasuredWorkload):
    """Operator-attested held-out requests; synthetic workload remains separate."""

    PROFILE_DEVICE = "cuda:0"

    _ATTESTATION_KEYS = frozenset({"schema", "operator_id", "dataset_sha256", "held_out_confirmed",
                                   "label_provenance", "attested_at", "valid_until"})

    def __init__(self, *, approved_runtime_manifest_sha256: str, runtime_manifest_raw: bytes,
                 heldout_attestation: dict[str, Any], dataset_sha256: str,
                 requests: list[dict[str, Any]], run_id: str, valid_until: str, device: str):
        _need(type(device) is str and device == self.PROFILE_DEVICE,
              "candidate_heldout_device_unavailable")
        _need(approved_runtime_manifest_sha256 == NOMIC_CUDA_RUNTIME_MANIFEST_SHA,
              "candidate_heldout_runtime_manifest_unapproved")
        _need(type(run_id) is str and re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", run_id),
              "candidate_heldout_run_id_invalid")
        _need(type(dataset_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", dataset_sha256)
              and dataset_sha256 != SYNTHETIC_MANIFEST_SHA,
              "candidate_heldout_dataset_invalid")
        now = datetime.now(timezone.utc)
        try:
            expiry = datetime.fromisoformat(valid_until.replace("Z", "+00:00"))
        except (ValueError, TypeError, AttributeError) as exc:
            raise MeasurementHold("candidate_measurement_expiry") from exc
        _need(expiry.tzinfo is not None and now < expiry <= now + timedelta(hours=24),
              "candidate_measurement_expiry")
        self._validate_attestation(heldout_attestation, dataset_sha256, expiry, now)
        normalized_requests = self._validate_requests(requests)

        self.wire_encoding = None
        self.wire_comparison = None
        self.started_at, self.valid_until, self.run_id = now.isoformat(), expiry.isoformat(), run_id
        self.dataset_sha256 = dataset_sha256
        self.device = device
        self.heldout_attestation = dict(heldout_attestation)
        self.requests = normalized_requests
        self._request_manifest_sha256 = canonical_digest(self._request_manifest())
        self.root, self.runtime_manifest, self.snapshot_digest = _manifest_rows(runtime_manifest_raw)
        self.plans: list[dict[str, Any]] = []
        self.resources: list[dict[str, Any]] = []
        self.loaded: list[list[str]] = []
        self._still_matches = None
        self.fragment = self.durable = None
        self.host_fingerprint = None
        self.log_anchor = self.placement = None
        self._vectors: list[dict[str, Any]] = []

    @classmethod
    def _validate_attestation(cls, attestation: Any, dataset_sha256: str,
                              expiry: datetime, now: datetime) -> None:
        _need(type(attestation) is dict and frozenset(attestation) == cls._ATTESTATION_KEYS
              and attestation.get("schema") == "nomic_operator_heldout_attestation.v1"
              and type(attestation.get("operator_id")) is str
              and re.fullmatch(r"[A-Za-z0-9._:@-]{1,128}", attestation["operator_id"])
              and attestation.get("dataset_sha256") == dataset_sha256
              and type(attestation.get("held_out_confirmed")) is bool
              and attestation["held_out_confirmed"] is True
              and type(attestation.get("label_provenance")) is str
              and 1 <= len(attestation["label_provenance"].strip()) <= 2048,
              "candidate_heldout_attestation_invalid")
        try:
            attested_at = datetime.fromisoformat(attestation["attested_at"].replace("Z", "+00:00"))
            attested_expiry = datetime.fromisoformat(attestation["valid_until"].replace("Z", "+00:00"))
        except (ValueError, TypeError, AttributeError) as exc:
            raise MeasurementHold("candidate_heldout_attestation_invalid") from exc
        _need(attested_at.tzinfo is not None and attested_expiry.tzinfo is not None
              and attested_at <= now and now < attested_expiry <= now + timedelta(hours=24)
              and attested_expiry == expiry,
              "candidate_heldout_attestation_invalid")

    @staticmethod
    def _validate_requests(requests: Any) -> list[dict[str, Any]]:
        _need(type(requests) is list and 80 <= len(requests) <= 160,
              "candidate_heldout_request_count_invalid")
        ids: set[str] = set()
        inputs = NomicHoldoutInputs()
        counts = {(role, language): 0 for role in ("query", "document") for language in ("cs", "en")}
        output = []
        role_counts = {"query": 0, "document": 0}
        for request in requests:
            _need(type(request) is dict and set(request) == {"request_id", "role", "language", "text"}
                  and type(request.get("request_id")) is str
                  and re.fullmatch(r"[0-9a-f]{64}", request["request_id"])
                  and request["request_id"] not in ids
                  and request.get("role") in ("query", "document")
                  and request.get("language") in ("cs", "en")
                  and type(request.get("text")) is str
                  and request["text"].strip() and "\x00" not in request["text"]
                  and len(request["text"].encode("utf-8")) <= 65536,
                  "candidate_heldout_request_invalid")
            role, language = request["role"], request["language"]
            try:
                inputs.add(request["text"], query=role == "query", language=language)
            except ValueError as exc:
                raise MeasurementHold(str(exc)) from exc
            ids.add(request["request_id"])
            counts[(role, language)] += 1
            role_counts[role] += 1
            output.append(dict(request))
        _need(all(value >= 20 for value in counts.values())
              and all(value <= 80 for value in role_counts.values()),
              "candidate_heldout_request_coverage_invalid")
        return output

    def _request_manifest(self) -> list[dict[str, Any]]:
        return [{"request_id": row["request_id"], "role": row["role"],
                 "language": row["language"], "text": row["text"]} for row in self.requests]

    def _manifest_current(self) -> None:
        _need(canonical_digest(self._request_manifest()) == self._request_manifest_sha256,
              "candidate_heldout_manifest_changed")

    def before_start(self, owner: Any, preset: Any, budget: Any, deadline: float, stop: Any) -> None:
        from .model_capability_matrix import host_fingerprint

        self._manifest_current()
        self.plans = []
        total = 0
        for request in self.requests:
            texts = [request["text"]]
            self.plans.append({"request_id": request["request_id"], "role": request["role"],
                               "language": request["language"], "item_count": 1,
                               "input_sha256": candidate_input_digest(
                                   preset, texts, query=request["role"] == "query")})
            total += 512
        _need(len(self.plans) == len(self.requests) and 80 <= len(self.plans) <= 160,
              "candidate_heldout_plan_invalid")
        budget.check("Nomic held-out workload preflight")
        snapshot = budget.snapshot()
        limits, usage = snapshot["limits"], snapshot["usage"]
        _need(limits["max_auxiliary_calls"] - usage["auxiliary_calls"] >= len(self.plans)
              and limits["max_auxiliary_input_tokens"] - usage["auxiliary_input_tokens"] >= total
              and limits["max_input_tokens_per_call"] >= 512,
              "candidate_measurement_budget")
        self.host_fingerprint = host_fingerprint(owner.config["_hardware"])
        _need(type(self.host_fingerprint) is str and re.fullmatch(r"[0-9a-f]{64}", self.host_fingerprint),
              "candidate_measurement_host")
        owner._active(deadline, stop)
        def check():
            if stop():
                raise MeasurementHold("candidate_measurement_cancelled")
        self._still_matches = _runtime_ready(owner.engine_path.parent, self.root,
                                             self.runtime_manifest, self.snapshot_digest, check)
        owner._active(deadline, stop)
        self.resources.append(_resource(owner.config, None, loading=True))
        self.log_anchor = _log_anchor(owner)
        owner._active(deadline, stop)

    def run(self, owner: Any, measured: Any, receipt: dict[str, Any], preset: Any,
            deadline: float, stop: Any) -> None:
        from .auxiliary_execution import auxiliary_identity, auxiliary_call, admit_auxiliary

        self._manifest_current()
        identity = owner_identity(receipt)
        _need(identity["gpu_identity"] == self.resources[0]["gpu_identity"]
              and len(self.plans) == len(self.requests), "candidate_heldout_owner_binding")
        owner._verify_durable_binding(owner._capacity_lease, owner._managed_process)
        measured.require_durable_terminal_row()
        self._loaded_check(owner, receipt, deadline, stop)
        self.placement = _observe_startup_placement(owner, self.log_anchor)
        try:
            for plan, request in zip(self.plans, self.requests):
                _need(not stop(), "candidate_measurement_cancelled")
                texts = [request["text"]]
                query = plan["role"] == "query"
                payload = {"model": preset.alias,
                           "input": [nomic_tokenize_payload(preset, texts[0], query=query)["content"]],
                           "encoding_format": "float", "embd_normalize": 2}
                execution = auxiliary_identity(model_digest=receipt["model_digest"], provider="llama_cpp",
                                               device="cuda:0", payload=payload,
                                               contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                                               runtime_version=receipt["build_info"], quantization="Q5_K_M")
                admit_auxiliary(owner.config, kind="embedding", model=preset.alias, purpose=plan["role"],
                                payload=payload, execution=execution, input_tokens=512,
                                resource_counts={"items": 1}, language=plan["language"])
                with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=512):
                    result = measured.embed(texts, query=query, language=plan["language"], plan=plan,
                                            deadline=deadline, should_stop=stop)
                self._vectors.append({"request_id": plan["request_id"], "role": plan["role"],
                                      "language": plan["language"], "embedding": result["embeddings"][0]})
                request["text"] = ""
            self._loaded_check(owner, receipt, deadline, stop)
            owner._verify_durable_binding(owner._capacity_lease, owner._managed_process)
        finally:
            for request in self.requests:
                request["text"] = ""

    def owner_finished(self, owner: Any, measured: Any) -> dict[str, Any]:
        _need(owner.cleanup_event.is_set() and owner._job_closed and owner._marker_cleaned
              and owner._capacity_lease is None and owner._managed_process is None and owner._owned_job is None,
              "candidate_measurement_owner_cleanup")
        self.fragment = measured.observation_fields()
        self.durable = measured.durable_terminal_fields()
        _need(len(self.fragment["owner_observation_fields"]["requests"]) == len(self.plans)
              and self.durable["job_active_processes"] == 0 and len(self.loaded) == 2
              and len(self.resources) == 3 and type(self.placement) is dict
              and self.placement.get("offloaded_layers") == 13
              and self.placement.get("total_offloadable_layers") == 13
              and self.placement.get("cuda0_model_buffer_mib", 0) > 0,
              "candidate_measurement_incomplete")
        return {"success": True, "candidate_only": True, "production_authorized": False}

    def parent_finished(self, store: Any, reservation: tuple[str, str], owner: Any) -> dict[str, Any]:
        evidence = super().parent_finished(store, reservation, owner)
        evidence.pop("synthetic_only", None)
        evidence["dataset_sha256"] = self.dataset_sha256
        evidence["observation"]["dataset_sha256"] = self.dataset_sha256
        evidence["observation_sha256"] = canonical_digest(evidence["observation"])
        evidence["operator_attestation"] = {
            "schema": self.heldout_attestation["schema"],
            "operator_id": self.heldout_attestation["operator_id"],
            "attestation_sha256": canonical_digest(self.heldout_attestation),
            "provenance_status": "unverified_operator_assertion",
        }
        evidence.update(device=self.device, runtime_manifest_sha256=NOMIC_CUDA_RUNTIME_MANIFEST_SHA,
                        candidate_only=True, production_authorized=False,
                        qualification_receipt_issued=False, activation_allowed=False, fallback=False)
        return evidence

    def take_vectors(self) -> list[dict[str, Any]]:
        vectors, self._vectors = self._vectors, []
        return vectors
