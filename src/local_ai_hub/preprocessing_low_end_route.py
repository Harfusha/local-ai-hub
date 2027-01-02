"""Explicit, fail-closed routing policy for the notebook Gemma low-end lane.

This module describes route choice and the owner handoff contract.  It does not
qualify model quality: accepted low-end responses remain visibly unqualified.
The caller retains queued work until a route is started and its exact placement
is observed.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol


MODEL_ID = "gemma4:e2b-it-qat-q4_0"
MODEL_SHA256 = "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634"
RUNTIME_TAG = "b13871"
RUNTIME_COMMIT = "10bca5f4060f04e1841e6d40a8161a193834b123"
RUNTIME_ARCHIVE_SHA256 = "d1e5e07be3b53592f74d4bd3c5602c9608e573ae92aa95cd23b0cb933ca3cae6"
RUNTIME_ARCHIVE_BYTES = 110_904_320

QUALITY_POLICY = "low_end_accepted_with_limits"
QUALITY_STATUS = "accepted_unqualified"


@dataclass(frozen=True)
class GemmaRoute:
    device: str
    openvino_device: str | None
    cache_namespace: str
    model_id: str = MODEL_ID
    model_sha256: str = MODEL_SHA256
    runtime_tag: str = RUNTIME_TAG
    runtime_commit: str = RUNTIME_COMMIT
    runtime_archive_sha256: str = RUNTIME_ARCHIVE_SHA256
    runtime_archive_bytes: int = RUNTIME_ARCHIVE_BYTES
    runtime_channel: str = "upstream_prerelease"
    context_length: int = 8192
    parallel: int = 1
    threads: int = 12
    threads_batch: int = 12
    batch_size: int = 256
    ubatch_size: int = 256
    cache_type_k: str = "f16"
    cache_type_v: str = "f16"
    prompt_cache_mib: int = 0
    context_shift: bool = False
    max_output_tokens: int | None = None
    truncate: bool = False
    explicit_low_end_acceptance: bool = True
    production_qualified: bool = False
    cpu_fallback: bool = False
    vulkan: bool = False
    output_validation: str = "strict_schema_provenance_and_uncertainty"
    quality_policy: str = QUALITY_POLICY
    quality_status: str = QUALITY_STATUS

    @property
    def process_environment(self) -> dict[str, str]:
        return ({"GGML_OPENVINO_DEVICE": self.openvino_device}
                if self.openvino_device is not None else {})


NPU_ROUTE = GemmaRoute("OPENVINO2", "NPU", "gemma-e2b-q4-b13871-npu")
IGPU_ROUTE = GemmaRoute(
    "SYCL0", None, "gemma-e2b-q4-b13584-sycl-igpu",
    runtime_tag="b13584",
    runtime_commit="30b3543c9438d7a05f3e085a2e232e2b071ad974",
    runtime_archive_sha256="8a5e9ba6ad4a54e07de13dfc000f5be6450e3fa6acf1bde15cc5c68eac809915",
    runtime_archive_bytes=179_510_799,
    runtime_channel="official_release",
)


def select_gemma_route(mode: str, *, model: str, model_sha256: str,
                       cpu_fallback: bool = False, vulkan: bool = False) -> GemmaRoute:
    """Select NPU for ordinary background work and Arc only in preprocessing mode."""
    if model != MODEL_ID or model_sha256 != MODEL_SHA256:
        raise ValueError("gemma_low_end_model_identity_mismatch")
    if cpu_fallback is not False or vulkan is not False:
        raise ValueError("gemma_low_end_forbidden_fallback")
    if mode == "background":
        return NPU_ROUTE
    if mode == "preprocessing":
        return IGPU_ROUTE
    raise ValueError("gemma_low_end_mode_invalid")


def route_profile_admission(mode: str, *, model: str, model_sha256: str,
                            runtime_config: dict[str, Any], runtime: Any) -> tuple[bool, str, GemmaRoute | None]:
    """Check that the worker's configured profile agrees with the current mode.

    This is only a pre-start route check. It never proves loaded placement or
    authorizes a request; the owner must still verify the actual device after
    loading and before dispatch.
    """
    try:
        target = select_gemma_route(mode, model=model, model_sha256=model_sha256)
    except ValueError as exc:
        return False, str(exc), None
    if not isinstance(runtime_config, dict):
        return False, "gemma_route_config_unavailable", target
    if target is NPU_ROUTE:
        marker = runtime_config.get("_preprocessing_npu")
        if (not isinstance(marker, dict) or marker.get("device") != "OPENVINO2"
                or marker.get("runtime_version") != NPU_ROUTE.runtime_tag
                or marker.get("runtime_archive_sha256") != NPU_ROUTE.runtime_archive_sha256
                or any(runtime_config.get(key) is not None for key in (
                    "_preprocessing_igpu", "_preprocessing_cuda", "_preprocessing_cpu"))):
            return False, "gemma_npu_profile_not_configured", target
        # This is a pre-start check. The managed provider is created lazily
        # when the owner provisions/loads the selected NPU runtime. Actual
        # placement remains fail-closed in the post-load owner check.
        return True, "gemma_npu_profile_ready_for_owner_check", target
    marker = runtime_config.get("_preprocessing_igpu")
    if (not isinstance(marker, dict)
            or marker.get("device") != IGPU_ROUTE.device
            or marker.get("runtime_version") != IGPU_ROUTE.runtime_tag
            or marker.get("runtime_archive_sha256") != IGPU_ROUTE.runtime_archive_sha256
            or any(runtime_config.get(key) is not None for key in (
                "_preprocessing_npu", "_preprocessing_cuda", "_preprocessing_cpu"))):
        return False, "gemma_igpu_profile_not_configured", target
    return True, "gemma_igpu_profile_selected", target


class RouteOwner(Protocol):
    """Required lifecycle surface for a single owned OpenVINO route."""
    route: GemmaRoute
    device: str

    def drain(self, timeout_seconds: float) -> bool: ...
    def stop(self) -> bool: ...
    def cleanup_confirmed(self) -> bool: ...
    def start(self) -> bool: ...
    def observed_device(self) -> str | None: ...


@dataclass(frozen=True)
class HandoffResult:
    started: bool
    active_owner: RouteOwner | None
    reason: str
    queued_items_preserved: bool = True


def handoff_gemma_route(current: RouteOwner | None, target: GemmaRoute, *,
                        owner_factory: Callable[[GemmaRoute], RouteOwner],
                        drain_timeout_seconds: float = 30.0) -> HandoffResult:
    """Drain and close the previous owner before starting one exact target.

    ``owner_factory`` must only construct a dormant owner; process creation belongs
    to ``start`` so a failed factory cannot leave an unobservable child behind.
    The queue is deliberately outside this function and is never consumed here.
    Failure to drain or prove cleanup leaves the old owner as the sole owner.
    A target with wrong placement is closed and is never returned as active.
    """
    if (target not in (NPU_ROUTE, IGPU_ROUTE) or type(drain_timeout_seconds) not in (int, float)
            or not 0 < drain_timeout_seconds <= 300):
        return HandoffResult(False, current, "route_request_invalid")
    if current is not None:
        try:
            if (current.route == target and current.device == target.device
                    and current.observed_device() == target.device):
                return HandoffResult(True, current, "already_on_requested_route")
        except Exception:
            return HandoffResult(False, current, "current_owner_identity_unavailable")
    if current is not None:
        try:
            drained = current.drain(float(drain_timeout_seconds)) is True
        except Exception:
            drained = False
        if not drained:
            return HandoffResult(False, current, "active_request_did_not_drain")
        if not _stop_and_confirm_cleanup(current):
            return HandoffResult(False, current, "previous_owner_cleanup_unconfirmed")
    candidate = owner_factory(target)
    try:
        if candidate.route != target or candidate.device != target.device:
            return HandoffResult(False, candidate, "target_owner_identity_mismatch")
    except Exception:
        return HandoffResult(False, candidate, "target_owner_identity_unavailable")
    try:
        started = candidate.start() is True
    except Exception:
        started = False
    if not started:
        if not _stop_and_confirm_cleanup(candidate):
            return HandoffResult(False, candidate, "target_owner_cleanup_unconfirmed")
        return HandoffResult(False, None, "target_owner_start_failed")
    try:
        placement_matches = candidate.observed_device() == target.device
    except Exception:
        placement_matches = False
    if not placement_matches:
        if not _stop_and_confirm_cleanup(candidate):
            return HandoffResult(False, candidate, "wrong_placement_cleanup_unconfirmed")
        return HandoffResult(False, None, "target_placement_mismatch")
    return HandoffResult(True, candidate, "route_started")


def _stop_and_confirm_cleanup(owner: RouteOwner) -> bool:
    """Treat exceptions and partial stop results as unconfirmed ownership."""
    try:
        stopped = owner.stop() is True
        clean = owner.cleanup_confirmed() is True
        return stopped and clean
    except Exception:
        return False
