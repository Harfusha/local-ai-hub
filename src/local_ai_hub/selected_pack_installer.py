"""Portable, content-pinned staging and transaction for selected stock packs.

Source URLs are supplied by verified manifest metadata; this module never
chooses a source or grants capability. Runtime launch, activation, and owner
admission remain explicit callbacks. Portable manifests describe normalized
hardware requirements; local qualification checks driver, memory, process,
and lease state.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable, Mapping
from urllib.parse import quote

from . import selected_stock_packs as stock

PORTABLE_SCHEMA = "hub-selected-stock-portable-pack/1"
_SHA = re.compile(r"^[0-9a-f]{64}$")


class PortablePackError(ValueError):
    """Portable manifest or staging operation failed closed."""


@dataclass(frozen=True, slots=True)
class PackMember:
    kind: str
    name: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True, slots=True)
class PortableStockPack:
    manifest_sha256: str
    profile_id: str
    capability_id: str
    members: tuple[PackMember, ...]
    route: Mapping[str, Any]
    manifest_bytes: bytes


@dataclass(frozen=True, slots=True)
class StagedMember:
    kind: str
    source: str
    destination: str
    size_bytes: int
    sha256: str
    created: bool


@dataclass(frozen=True, slots=True)
class PortableStageReceipt:
    schema: str
    stage_id: str
    manifest_sha256: str
    capability_id: str
    profile_id: str
    members: tuple[StagedMember, ...]
    prior_active_revision: str | None = None


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as exc:
        raise PortablePackError("portable_manifest_not_canonical") from exc


def _mapping(value: Any, code: str) -> dict[str, Any]:
    if type(value) is not dict:
        raise PortablePackError(code)
    return value


def _normalize_capability(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Keep portable hardware facts; reject identifiers tied to one machine."""
    if not isinstance(raw, Mapping):
        raise PortablePackError("portable_capability_invalid")
    lowered = {str(key).casefold(): value for key, value in raw.items()}
    required = {"platform", "architecture", "backend", "vendor", "family", "driver_min_major", "runtime_revision"}
    if not required.issubset(lowered):
        raise PortablePackError("portable_capability_fields_invalid")
    platform = str(lowered["platform"]).strip().casefold()
    architecture = str(lowered["architecture"]).strip().casefold().replace("amd64", "x86_64").replace("x64", "x86_64").replace("arm64", "aarch64")
    backend = str(lowered["backend"]).strip().casefold()
    vendor = str(lowered["vendor"]).strip().casefold()
    family = str(lowered["family"]).strip().casefold()
    driver = lowered["driver_min_major"]
    revision = lowered["runtime_revision"]
    if (platform not in {"windows", "linux", "macos"} or architecture not in {"x86_64", "aarch64"}
            or backend not in {"cpu", "cuda", "openvino", "rocm", "metal"} or not vendor or not family
            or (driver is not None and (type(driver) is not int or not 1 <= driver <= 999))
            or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{40}", revision)):
        raise PortablePackError("portable_capability_invalid")
    if backend == "cuda" and (vendor != "nvidia" or driver is None):
        raise PortablePackError("portable_cuda_driver_floor_required")
    if backend == "cpu" and (vendor != "cpu" or driver is not None):
        raise PortablePackError("portable_cpu_capability_invalid")
    if backend in {"rocm", "metal"} and (
            vendor != {"rocm": "amd", "metal": "apple"}[backend] or driver is not None):
        raise PortablePackError("portable_accelerator_capability_invalid")
    return {"platform": platform, "architecture": architecture, "backend": backend,
            "vendor": vendor, "family": family, "driver_min_major": driver,
            "runtime_revision": revision}


def _normalize_actual_capability(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise PortablePackError("portable_actual_capability_invalid")
    lowered = {str(key).casefold(): value for key, value in raw.items()}
    required = {"platform", "architecture", "backend", "vendor", "family", "driver_major"}
    if not required.issubset(lowered):
        raise PortablePackError("portable_actual_capability_invalid")
    driver = lowered["driver_major"]
    if driver is not None and (type(driver) is not int or not 1 <= driver <= 999):
        raise PortablePackError("portable_actual_capability_invalid")
    platform = str(lowered["platform"]).strip().casefold()
    platform = {"win32": "windows", "nt": "windows", "darwin": "macos"}.get(platform, platform)
    architecture = str(lowered["architecture"]).strip().casefold().replace("amd64", "x86_64").replace("x64", "x86_64").replace("arm64", "aarch64")
    backend = str(lowered["backend"]).strip().casefold()
    vendor = str(lowered["vendor"]).strip().casefold()
    family = str(lowered["family"]).strip().casefold()
    if (platform not in {"windows", "linux", "macos"} or architecture not in {"x86_64", "aarch64"}
            or backend not in {"cpu", "cuda", "openvino", "rocm", "metal"} or not vendor or not family):
        raise PortablePackError("portable_actual_capability_invalid")
    if backend in {"rocm", "metal"} and (
            vendor != {"rocm": "amd", "metal": "apple"}[backend] or driver is not None):
        raise PortablePackError("portable_actual_capability_invalid")
    return {"platform": platform, "architecture": architecture,
            "backend": backend, "vendor": vendor, "family": family,
            "driver_major": driver}


def _capability_matches(target: Mapping[str, Any], actual_raw: Mapping[str, Any]) -> bool:
    actual = _normalize_actual_capability(actual_raw)
    driver = actual["driver_major"]
    return (
        actual["platform"] == target["platform"] and actual["architecture"] == target["architecture"]
        and actual["backend"] == target["backend"] and actual["vendor"] == target["vendor"]
        and actual["family"] == target["family"]
        and (target["driver_min_major"] is None
             or (type(driver) is int and driver >= target["driver_min_major"]))
    )


def _capability_id(capability: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(dict(capability))).hexdigest()


def portable_capability_for_profile(profile_id: str) -> dict[str, Any]:
    """Read the pinned runtime's target. Qualification and device binding remain separate."""
    try:
        recipe = stock.RECIPE_MANIFESTS[profile_id]
        manifest = stock.RUNTIME_MANIFESTS[recipe.runtime_id]
        profile = stock._profile(profile_id)
    except Exception as exc:
        raise PortablePackError("portable_profile_unknown") from exc
    target = manifest.portable_target
    revision = manifest.revision
    keys = {"platform", "architecture", "backend", "vendor", "family", "driver_min_major"}
    if (not isinstance(target, Mapping) or set(target) != keys
            or any(type(target[key]) is not str or not target[key].strip()
                   for key in keys - {"driver_min_major"})
            or any("vulkan" in str(target[key]).casefold() for key in keys)
            or target["backend"] != manifest.accelerator
            or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or (target["driver_min_major"] is not None
                and (type(target["driver_min_major"]) is not int or target["driver_min_major"] <= 0))):
        raise PortablePackError("portable_runtime_identity_missing")
    if type(manifest.platform) is not str:
        raise PortablePackError("portable_runtime_platform_mismatch")
    platform, separator, arch = manifest.platform.rpartition("-")
    arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
    if not separator or platform != target["platform"] or arch != target["architecture"]:
        raise PortablePackError("portable_runtime_platform_mismatch")
    if target["backend"] == "openvino" and profile.get("execution", {}).get("native_device") != "OPENVINO1":
        raise PortablePackError("portable_runtime_closure_unqualified")
    return {**target, "runtime_revision": revision}


def normalize_host_capability(profile_id: str, hardware: Mapping[str, Any]) -> dict[str, Any]:
    """Project detected hardware into stable, non-serial compatibility facts."""
    target = portable_capability_for_profile(profile_id)
    if not isinstance(hardware, Mapping):
        raise PortablePackError("portable_actual_capability_invalid")
    platform = str(hardware.get("platform", "")).casefold()
    architecture = str(hardware.get("arch", hardware.get("architecture", ""))).casefold()
    platform = {"win32": "windows", "nt": "windows", "darwin": "macos"}.get(platform, platform)
    architecture = architecture.replace("amd64", "x86_64").replace("x64", "x86_64").replace("arm64", "aarch64")
    if target["backend"] == "cpu":
        return {"platform": platform, "architecture": architecture, "backend": "cpu",
                "vendor": "cpu", "family": architecture, "driver_major": None}
    if target["backend"] == "openvino":
        from .recipe_accelerator_inventory import match_portable_capability
        if match_portable_capability(target, hardware)["status"] != "compatible":
            raise PortablePackError("portable_openvino_capability_unavailable")
        return {"platform": platform, "architecture": architecture, "backend": "openvino",
                "vendor": "intel", "family": "integrated", "driver_major": None}
    if target["backend"] in {"rocm", "metal"}:
        from .recipe_accelerator_inventory import match_portable_capability
        if match_portable_capability(target, hardware)["status"] != "compatible":
            raise PortablePackError("portable_accelerator_capability_unavailable")
        return {"platform": platform, "architecture": architecture, "backend": target["backend"],
                "vendor": target["vendor"], "family": target["family"], "driver_major": None}
    gpus = hardware.get("gpus")
    if type(gpus) is not list:
        raise PortablePackError("portable_actual_capability_invalid")
    matches = [row for row in gpus if type(row) is dict
               and str(row.get("vendor", "")).casefold() == target["vendor"]
               and str(row.get("backend", "")).casefold() == target["backend"]]
    if len(matches) != 1:
        raise PortablePackError("portable_cuda_device_count_mismatch")
    from .recipe_accelerator_inventory import normalize_accelerator_inventory
    devices = normalize_accelerator_inventory(hardware)["devices"]
    if devices is None:
        raise PortablePackError("portable_cuda_capability_unavailable")
    observed = [device for device in devices if device["vendor"] == target["vendor"]
                and device["backend"] == target["backend"]]
    if len(observed) != 1 or observed[0]["family"] is None or observed[0]["driver_major"] is None:
        raise PortablePackError("portable_cuda_capability_unavailable")
    family, driver_major = observed[0]["family"], observed[0]["driver_major"]
    return {"platform": platform, "architecture": architecture, "backend": "cuda",
            "vendor": "nvidia", "family": family, "driver_major": driver_major}


def _profile_members(profile: Mapping[str, Any]) -> tuple[PackMember, ...]:
    result: list[PackMember] = []
    for row in profile.get("artifacts", ()):
        if type(row) is not dict:
            raise PortablePackError("portable_artifact_invalid")
        name, size, digest = row.get("filename"), row.get("size_bytes"), row.get("sha256")
        if (type(name) is not str or not name or Path(name).name != name or type(size) is not int
                or size < 1 or type(digest) is not str or not _SHA.fullmatch(digest)):
            raise PortablePackError("portable_artifact_invalid")
        result.append(PackMember("model", name, size, digest))
    for row in profile.get("runtime_files", ()):
        if type(row) not in {list, tuple} or len(row) != 3:
            raise PortablePackError("portable_runtime_invalid")
        name, size, digest = row
        if (type(name) is not str or not name or Path(name).name != name or type(size) is not int
                or size < 1 or type(digest) is not str or not _SHA.fullmatch(digest)):
            raise PortablePackError("portable_runtime_invalid")
        result.append(PackMember("runtime", name, size, digest))
    runtime = profile.get("runtime")
    executable_sha256 = runtime.get("executable_sha256") if isinstance(runtime, Mapping) else None
    if type(executable_sha256) is not str or not _SHA.fullmatch(executable_sha256):
        raise PortablePackError("portable_runtime_executable_invalid")
    executable = next((item for item in result if item.kind == "runtime"
                       and item.name == stock.RUNTIME_EXECUTABLE_FILENAME), None)
    if executable is None:
        result.append(PackMember(
            "runtime", stock.RUNTIME_EXECUTABLE_FILENAME,
            stock.RUNTIME_EXECUTABLE_SIZE_BYTES, executable_sha256,
        ))
    elif executable.sha256 != executable_sha256:
        raise PortablePackError("portable_runtime_executable_mismatch")
    if not result or len({(item.kind, item.name) for item in result}) != len(result):
        raise PortablePackError("portable_member_roster_invalid")
    return tuple(result)


def compose_portable_stock_pack(profile_id: str, *, capability: Mapping[str, Any] | None = None) -> PortableStockPack:
    """Create reproducible portable manifest from exact source recipe bytes.

    Capability fields must come from verified inventory and a published
    backend compatibility rule. This function intentionally does not infer a
    driver floor, memory floor, or device family from a benchmark result.
    """
    qwen9b_vision = profile_id == "qwen-vision-nvfp4-b13584-cuda"
    if (type(profile_id) is not str or not profile_id
            or ("vision" in profile_id.casefold() and not qwen9b_vision)):
        raise PortablePackError("portable_profile_out_of_scope")
    try:
        profile = stock._profile(profile_id)
    except Exception as exc:
        raise PortablePackError("portable_profile_unknown") from exc
    if profile.get("role") not in {"embedding", "preprocessing"} and not (
            qwen9b_vision and profile.get("role") == "vision"):
        raise PortablePackError("portable_profile_out_of_scope")
    target = _normalize_capability(portable_capability_for_profile(profile_id))
    normalized = target if capability is None else _normalize_capability(capability)
    # A caller may require a newer driver, but cannot relabel a pinned runtime
    # closure as another platform, accelerator, device family or revision.
    if any(normalized[key] != target[key] for key in target if key != "driver_min_major"):
        raise PortablePackError("portable_profile_capability_mismatch")
    target_driver, declared_driver = target["driver_min_major"], normalized["driver_min_major"]
    if (target_driver is None and declared_driver is not None
            or target_driver is not None and (declared_driver is None or declared_driver < target_driver)):
        raise PortablePackError("portable_profile_capability_mismatch")
    runtime = profile.get("runtime", {})
    if type(runtime) is not dict or runtime.get("runtime_artifact_sha256") is None:
        raise PortablePackError("portable_runtime_identity_missing")
    runtime_rows = profile.get("runtime_files", ())
    if stock._digest(runtime_rows) != runtime["runtime_artifact_sha256"]:
        raise PortablePackError("portable_runtime_closure_mismatch")
    members = _profile_members(profile)
    value = {
        "schema": PORTABLE_SCHEMA,
        "profile_id": profile_id,
        "capability": normalized,
        "model": profile["model"],
        "role": profile["role"],
        "scope": profile["scope"],
        "members": [{"kind": item.kind, "name": item.name, "size_bytes": item.size_bytes,
                     "sha256": item.sha256} for item in members],
        "artifact_provenance": profile["artifacts"],
        "runtime_revision": target["runtime_revision"] if qwen9b_vision else runtime.get("version"),
        "runtime_closure_sha256": runtime["runtime_artifact_sha256"],
        "route_settings": profile["route_settings"],
        "execution": profile["execution"],
        "resource_recipe": {
            "model_bytes": sum(item.size_bytes for item in members if item.kind == "model"),
            "runtime_bytes": sum(item.size_bytes for item in members if item.kind == "runtime"),
            "stage_bytes_max": sum(item.size_bytes for item in members),
            "ram_peak_bytes": None,
            "vram_peak_bytes": None,
            "live_admission": "owner_measured_each_start",
        },
        "resource_evidence": {"state": "owner_qualification_required",
                              "activation_allowed": False},
        "external_distribution_allowed": False,
    }
    raw = _canonical(value)
    return PortableStockPack(hashlib.sha256(raw).hexdigest(), profile_id,
                             _capability_id(normalized), members,
                             dict(profile["route_settings"]), raw)


def _read_manifest(raw: bytes, expected_sha256: str, profile_id: str) -> PortableStockPack:
    if type(raw) is not bytes or type(expected_sha256) is not str or not _SHA.fullmatch(expected_sha256):
        raise PortablePackError("portable_manifest_invalid")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise PortablePackError("portable_manifest_invalid") from exc
    normalized = _normalize_capability(value.get("capability", {})) if type(value) is dict else {}
    if (type(value) is not dict or value.get("schema") != PORTABLE_SCHEMA
            or value.get("profile_id") != profile_id or value.get("capability") != normalized
            or value.get("external_distribution_allowed") is not False):
        raise PortablePackError("portable_manifest_mismatch")
    generated = compose_portable_stock_pack(profile_id, capability=normalized)
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise PortablePackError("portable_manifest_mismatch")
    if raw != generated.manifest_bytes:
        # Accept the exact older Vision manifest whose revision was recorded
        # only in capability. All other fields must match the generated pack.
        legacy = json.loads(generated.manifest_bytes)
        legacy["runtime_revision"] = None
        if profile_id != "qwen-vision-nvfp4-b13584-cuda":
            raise PortablePackError("portable_manifest_mismatch")
        if raw != _canonical(legacy):
            # The published V2 pack also predates the specialist quality field.
            # Accept only its exact pinned digest and otherwise identical data.
            legacy["execution"].pop("native_specialist_quality", None)
            if expected_sha256 != "3c77068d9a87d7c20bc2d5a4fb2ffb705af6d36418c63010084110791ebd9138" or raw != _canonical(legacy):
                raise PortablePackError("portable_manifest_mismatch")
        return replace(generated, manifest_sha256=expected_sha256, manifest_bytes=raw)
    return generated


def _observe_file(path: Path) -> tuple[int, str]:
    if path.is_symlink() or not path.is_file():
        raise PortablePackError("portable_member_not_regular_file")
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            digest.update(block)
    return size, digest.hexdigest()


def _stage_receipt_body(receipt: PortableStageReceipt) -> dict[str, Any]:
    return {"schema": receipt.schema, "manifest_sha256": receipt.manifest_sha256,
            "capability_id": receipt.capability_id, "profile_id": receipt.profile_id,
            "prior_active_revision": receipt.prior_active_revision,
            "members": [{"kind": row.kind, "source": row.source, "destination": row.destination,
                         "size_bytes": row.size_bytes, "sha256": row.sha256, "created": row.created}
                        for row in receipt.members]}


def serialize_stage_receipt(receipt: PortableStageReceipt) -> tuple[bytes, str]:
    if not isinstance(receipt, PortableStageReceipt):
        raise PortablePackError("portable_stage_receipt_invalid")
    body = _stage_receipt_body(receipt)
    if hashlib.sha256(_canonical({key: value for key, value in body.items() if key != "schema"})).hexdigest() != receipt.stage_id:
        raise PortablePackError("portable_stage_receipt_invalid")
    raw = _canonical({**body, "stage_id": receipt.stage_id})
    return raw, hashlib.sha256(raw).hexdigest()


def parse_stage_receipt(raw: bytes, *, expected_sha256: str) -> PortableStageReceipt:
    if type(raw) is not bytes or type(expected_sha256) is not str or not _SHA.fullmatch(expected_sha256):
        raise PortablePackError("portable_stage_receipt_invalid")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise PortablePackError("portable_stage_receipt_invalid") from exc
    keys = {"schema", "stage_id", "manifest_sha256", "capability_id", "profile_id",
            "prior_active_revision", "members"}
    if type(value) is not dict or set(value) != keys or value.get("schema") != PORTABLE_SCHEMA:
        raise PortablePackError("portable_stage_receipt_invalid")
    members: list[StagedMember] = []
    for row in value["members"] if type(value["members"]) is list else ():
        if (type(row) is not dict or set(row) != {"kind", "source", "destination", "size_bytes", "sha256", "created"}
                or row.get("kind") not in {"model", "runtime"} or type(row.get("source")) is not str
                or type(row.get("destination")) is not str or type(row.get("size_bytes")) is not int
                or row["size_bytes"] < 1 or type(row.get("sha256")) is not str or not _SHA.fullmatch(row["sha256"])
                or type(row.get("created")) is not bool):
            raise PortablePackError("portable_stage_receipt_invalid")
        members.append(StagedMember(row["kind"], row["source"], row["destination"],
                                    row["size_bytes"], row["sha256"], row["created"]))
    receipt = PortableStageReceipt(PORTABLE_SCHEMA, value["stage_id"], value["manifest_sha256"],
                                   value["capability_id"], value["profile_id"], tuple(members),
                                   value["prior_active_revision"])
    body = _stage_receipt_body(receipt)
    if (hashlib.sha256(raw).hexdigest() != expected_sha256
            or hashlib.sha256(_canonical({key: item for key, item in body.items() if key != "schema"})).hexdigest() != receipt.stage_id
            or raw != _canonical({**body, "stage_id": receipt.stage_id})):
        raise PortablePackError("portable_stage_receipt_invalid")
    return receipt


def _stage_posix_executable(source: Path, destination: Path, size: int, digest: str) -> None:
    """Publish a verified executable copy without changing the shared CAS inode."""
    fd, temporary = tempfile.mkstemp(prefix=".runtime-stage-", dir=destination.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as input_file:
            remaining = size
            while remaining:
                block = input_file.read(min(1024 * 1024, remaining))
                if not block:
                    raise PortablePackError("portable_post_stage_digest_mismatch")
                output.write(block)
                remaining -= len(block)
            if input_file.read(1):
                raise PortablePackError("portable_post_stage_digest_mismatch")
            output.flush()
            os.fsync(output.fileno())
        if _observe_file(temporary_path) != (size, digest):
            raise PortablePackError("portable_post_stage_digest_mismatch")
        os.chmod(temporary_path, 0o755)
        os.link(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def _artifact_closure_root(root: Path, members: list[tuple[str, int, str]]) -> Path:
    """Keep different artifact closures side by side under the managed root."""
    identity = sorted(members)
    digest = hashlib.sha256(_canonical(identity)).hexdigest()
    directory = root / "closures" / digest
    if directory.resolve() != directory:
        raise PortablePackError("portable_destination_invalid")
    return directory


def _posix_runtime_executable(pack: PortableStockPack, profile_id: str,
                              capability: Mapping[str, Any]) -> PackMember | None:
    if capability.get("platform") not in {"linux", "macos"}:
        return None
    target = portable_capability_for_profile(profile_id)
    if any(capability.get(key) != target[key] for key in ("platform", "architecture", "runtime_revision")):
        raise PortablePackError("portable_runtime_platform_mismatch")
    runtime_id = stock.RECIPE_MANIFESTS[profile_id].runtime_id
    digest = stock.RUNTIME_MANIFESTS[runtime_id].executable_sha256
    matches = [member for member in pack.members if member.kind == "runtime" and member.sha256 == digest]
    if len(matches) != 1:
        raise PortablePackError("portable_runtime_executable_ambiguous")
    return matches[0]


def stage_portable_stock_pack(
    raw: bytes, *, expected_sha256: str, profile_id: str,
    actual_capability: Mapping[str, Any], source_locations: Mapping[str, str],
    model_root: str, runtime_root: str, prior_active_revision: str | None = None,
) -> PortableStageReceipt:
    """Hardlink verified files into canonical stores without overwriting bytes."""
    pack = _read_manifest(raw, expected_sha256, profile_id)
    if not _capability_matches(json.loads(raw)["capability"], actual_capability):
        raise PortablePackError("portable_capability_mismatch")
    if prior_active_revision is not None and (type(prior_active_revision) is not str
            or not 1 <= len(prior_active_revision) <= 128 or "\x00" in prior_active_revision):
        raise PortablePackError("portable_prior_revision_invalid")
    if not isinstance(source_locations, Mapping) or set(source_locations) != {
        f"{item.kind}:{item.name}" for item in pack.members
    }:
        raise PortablePackError("portable_source_roster_mismatch")
    roots: dict[str, Path] = {}
    for kind, raw_root in (("model", model_root), ("runtime", runtime_root)):
        if type(raw_root) is not str or not raw_root or "\x00" in raw_root:
            raise PortablePackError("portable_destination_invalid")
        root = Path(raw_root)
        if not root.is_absolute() or (root.exists() and (root.is_symlink() or not root.is_dir())):
            raise PortablePackError("portable_destination_invalid")
        roots[kind] = root.resolve()

    for kind in ("model", "runtime"):
        identity = [(member.name, member.size_bytes, member.sha256) for member in pack.members if member.kind == kind]
        if identity:
            roots[kind] = _artifact_closure_root(roots[kind], identity)

    executable = _posix_runtime_executable(pack, profile_id, json.loads(raw)["capability"])
    if executable is not None and os.name != "posix":
        raise PortablePackError("portable_runtime_host_platform_unsupported")
    executable_digest = executable.sha256 if executable is not None else None

    staged: list[StagedMember] = []
    created_paths: list[tuple[Path, int, str]] = []
    try:
        for member in pack.members:
            key = f"{member.kind}:{member.name}"
            source_raw = source_locations[key]
            if type(source_raw) is not str or not source_raw or "\x00" in source_raw:
                raise PortablePackError("portable_source_invalid")
            source = Path(source_raw)
            if not source.is_absolute() or source.name != member.name or source.resolve(strict=True) != source:
                raise PortablePackError("portable_source_invalid")
            if _observe_file(source) != (member.size_bytes, member.sha256):
                raise PortablePackError("portable_source_digest_mismatch")
            root = roots[member.kind]
            destination = root / member.name
            if destination.exists():
                if _observe_file(destination) != (member.size_bytes, member.sha256):
                    raise PortablePackError("portable_destination_collision")
                if (member.kind == "runtime" and member.sha256 == executable_digest
                        and not os.access(destination, os.X_OK)):
                    raise PortablePackError("portable_runtime_executable_permission_missing")
                staged.append(StagedMember(member.kind, str(source), str(destination),
                                           member.size_bytes, member.sha256, False))
                continue
            root.mkdir(parents=True, exist_ok=True)
            if root.resolve() != root:
                raise PortablePackError("portable_destination_invalid")
            try:
                if source.stat().st_dev != root.stat().st_dev:
                    raise PortablePackError("portable_cross_volume_stage_denied")
                if member.kind == "runtime" and member.sha256 == executable_digest:
                    _stage_posix_executable(source, destination, member.size_bytes, member.sha256)
                else:
                    os.link(source, destination)
            except FileExistsError:
                if _observe_file(destination) != (member.size_bytes, member.sha256):
                    raise PortablePackError("portable_destination_collision")
                if (member.kind == "runtime" and member.sha256 == executable_digest
                        and not os.access(destination, os.X_OK)):
                    raise PortablePackError("portable_runtime_executable_permission_missing")
                staged.append(StagedMember(member.kind, str(source), str(destination),
                                           member.size_bytes, member.sha256, False))
                continue
            created_paths.append((destination, member.size_bytes, member.sha256))
            if _observe_file(destination) != (member.size_bytes, member.sha256):
                raise PortablePackError("portable_post_stage_digest_mismatch")
            staged.append(StagedMember(member.kind, str(source), str(destination),
                                       member.size_bytes, member.sha256, True))
    except BaseException:
        for path, expected_size, expected_digest in reversed(created_paths):
            try:
                if path.exists() and not path.is_symlink() and _observe_file(path) == (expected_size, expected_digest):
                    path.unlink()
            except OSError:
                pass
        raise
    receipt_base = {"manifest_sha256": pack.manifest_sha256, "capability_id": pack.capability_id,
                    "profile_id": profile_id, "prior_active_revision": prior_active_revision,
                    "members": [{"kind": row.kind, "source": row.source, "destination": row.destination,
                                 "size_bytes": row.size_bytes, "sha256": row.sha256, "created": row.created}
                                for row in staged]}
    stage_id = hashlib.sha256(_canonical(receipt_base)).hexdigest()
    return PortableStageReceipt(PORTABLE_SCHEMA, stage_id, pack.manifest_sha256,
                                pack.capability_id, profile_id, tuple(staged), prior_active_revision)


def rollback_portable_stage(receipt: PortableStageReceipt, *, model_root: str,
                            runtime_root: str, owner_idle: Callable[[], bool]) -> tuple[str, ...]:
    """Remove only stage-created links after owning runtime confirms idle."""
    if (not isinstance(receipt, PortableStageReceipt) or receipt.schema != PORTABLE_SCHEMA
            or not callable(owner_idle) or owner_idle() is not True):
        raise PortablePackError("portable_rollback_owner_not_idle")
    receipt_base = {key: value for key, value in _stage_receipt_body(receipt).items() if key != "schema"}
    if (not _SHA.fullmatch(receipt.manifest_sha256) or not _SHA.fullmatch(receipt.capability_id)
            or hashlib.sha256(_canonical(receipt_base)).hexdigest() != receipt.stage_id):
        raise PortablePackError("portable_rollback_receipt_invalid")
    roots = {"model": Path(model_root).resolve(), "runtime": Path(runtime_root).resolve()}
    if any(row.kind not in roots for row in receipt.members):
        raise PortablePackError("portable_rollback_path_invalid")
    closure_roots = {}
    for kind in ("model", "runtime"):
        identity = [(Path(row.destination).name, row.size_bytes, row.sha256)
                    for row in receipt.members if row.kind == kind]
        if identity:
            closure_roots[kind] = _artifact_closure_root(roots[kind], identity)

    # Validate the entire removal set before removing any member. A changed
    # later member must leave earlier, still-valid links intact.
    def identity(stat):
        # Unlinking another hardlink changes ctime without changing content.
        return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)

    pending = []
    seen = set()
    for row in receipt.members:
        if not row.created:
            continue
        path = Path(row.destination)
        allowed = {roots[row.kind], closure_roots[row.kind]}
        if (not path.is_absolute() or path.parent.resolve() not in allowed
                or path.is_symlink() or path in seen):
            raise PortablePackError("portable_rollback_path_invalid")
        seen.add(path)
        if not path.exists():
            continue
        before = path.stat()
        if _observe_file(path) != (row.size_bytes, row.sha256):
            raise PortablePackError("portable_rollback_member_changed")
        after = path.stat()
        if identity(before) != identity(after) or before.st_ctime_ns != after.st_ctime_ns:
            raise PortablePackError("portable_rollback_member_changed")
        pending.append((path, path.parent.resolve(), identity(after)))

    if owner_idle() is not True:
        raise PortablePackError("portable_rollback_owner_not_idle")
    removed: list[str] = []
    for path, expected_parent, expected_identity in pending:
        if path.is_symlink() or path.parent.resolve() != expected_parent:
            raise PortablePackError("portable_rollback_path_invalid")
        if identity(path.stat()) != expected_identity:
            raise PortablePackError("portable_rollback_member_changed")
        path.unlink()
        removed.append(str(path))
    return tuple(removed)


def _stock_recipe_experiment_options(
    profile_id: str, route: Mapping[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Offer only conservative sweeps that the pinned stock smoke factory maps."""
    from .managed_stock_smoke import _SUPPORTED_LLAMA_SERVER_PROFILES

    if profile_id not in _SUPPORTED_LLAMA_SERVER_PROFILES:
        return [], []
    knobs = ("context_length", "threads", "threads_batch", "batch_size", "ubatch_size")
    supported = sorted(key for key in knobs if key in route)
    options: list[dict[str, Any]] = []
    for key in knobs:
        value = route.get(key)
        if type(value) is not int or value <= 2 or (key == "context_length" and value <= 2048):
            continue
        proposed = max(1, value // 2)
        # A logical batch cannot be smaller than its physical microbatch.
        # Clamp a sweep to the valid boundary, or omit it if no reduction exists.
        microbatch = route.get("ubatch_size")
        if key == "batch_size" and type(microbatch) is int and microbatch > 0:
            proposed = max(proposed, microbatch)
            if proposed >= value:
                continue
        options.append({
            "id": f"{key}-half" if proposed == value // 2 else f"{key}-bounded",
            "parameters": {key: proposed},
            "expected_gain": 0,
            "expected_benefit": (
                "Measure complete-task quality, latency, and peak memory against the same held-out suite; "
                "no gain is presumed."
            ),
            "risks": [
                "throughput_may_decrease",
                "quality_floor_may_fail",
                *(["suite_inputs_may_exceed_reduced_context"] if key == "context_length" else []),
            ],
            "requires_approval": True,
        })
    if profile_id == "gemma-cpu-short-4k" and route.get("flash_attention") == "auto":
        supported.append("flash_attention")
        for mode in ("on", "off"):
            options.append({
                "id": f"flash-attention-{mode}", "parameters": {"flash_attention": mode},
                "expected_gain": 0,
                "expected_benefit": "Compare CPU attention kernels on the same held-out workload.",
                "risks": ["kernel_may_be_unavailable", "throughput_may_decrease", "quality_floor_may_fail"],
                "requires_approval": True,
            })
    if profile_id == "gemma-cpu-short-4k" and route.get("cache_type_k") == "f16":
        supported.append("cache_type_k")
        options.append({
            "id": "kv-key-q8", "parameters": {"cache_type_k": "q8_0"}, "expected_gain": 0,
            "expected_benefit": "Compare key-cache memory and complete-task quality at lower precision.",
            "risks": ["cache_kernel_may_be_unavailable", "quality_floor_may_fail", "throughput_may_decrease"],
            "requires_approval": True,
        })
    return supported, options


def _stock_candidate_exact_identities(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Expose identities only when model and complete runtime rosters are pinned."""
    result: dict[str, Any] = {}
    artifacts = profile.get("artifacts")
    if isinstance(artifacts, (list, tuple)) and artifacts and isinstance(artifacts[0], Mapping):
        artifact = artifacts[0]
        repository, revision, digest = artifact.get("repository"), artifact.get("revision"), artifact.get("sha256")
        if (isinstance(repository, str) and repository and isinstance(revision, str) and revision
                and isinstance(digest, str) and len(digest) == 64
                and all(char in "0123456789abcdef" for char in digest)):
            result["model_identity"] = {"id": repository, "revision": revision, "sha256": digest}

    runtime = profile.get("runtime")
    runtime_files = profile.get("runtime_files")
    normalized_files: list[dict[str, Any]] = []
    if isinstance(runtime_files, (list, tuple)):
        for item in runtime_files:
            if (not isinstance(item, (list, tuple)) or len(item) != 3
                    or not isinstance(item[0], str) or not item[0]
                    or type(item[1]) is not int or item[1] <= 0
                    or not isinstance(item[2], str) or len(item[2]) != 64
                    or any(char not in "0123456789abcdef" for char in item[2])):
                normalized_files = []
                break
            normalized_files.append({"filename": item[0], "size_bytes": item[1], "sha256": item[2]})
    if (isinstance(runtime, Mapping) and isinstance(runtime.get("backend"), str) and runtime["backend"]
            and isinstance(runtime.get("revision"), str) and runtime["revision"] and normalized_files):
        result["runtime_identity"] = {
            "id": runtime["backend"],
            "version": runtime["revision"],
            "closure_sha256": runtime["runtime_artifact_sha256"],
        }
    result["capability_predicates"] = {
        "requires": ([] if not isinstance(runtime, Mapping) or runtime.get("accelerator") == "cpu"
                     else [runtime.get("accelerator")]),
        "forbids": [],
    }
    return result


def selected_stock_recipe_candidates(role: str) -> list[dict[str, Any]]:
    """Project approved-model recipes into existing recipe-discovery contract."""
    profile_ids = tuple(profile_id for profile_id, manifest in stock.RECIPE_MANIFESTS.items()
                        if manifest.role == role) if type(role) is str else ()
    if not profile_ids:
        if role in {"fast_code", "primary", "max"}:
            # These public model roles have no stock recipe manifest yet.
            # Return no fabricated candidate; the planner must report unavailable.
            return []
        raise PortablePackError("recipe_discovery_role_invalid")
    result: list[dict[str, Any]] = []
    for profile_id in profile_ids:
        profile = stock._profile(profile_id)
        model_artifacts = profile["artifacts"]
        model_digest = model_artifacts[0]["sha256"]
        artifact_set_sha256 = hashlib.sha256(_canonical(model_artifacts)).hexdigest()
        runtime = profile["runtime"]
        supported_parameters, experiment_options = _stock_recipe_experiment_options(
            profile_id, profile["route_settings"],
        )
        candidate = {
            "id": profile_id,
            "model_id": f"{profile['model']}@sha256:{model_digest}",
            "backend_id": f"{runtime['backend']}:{runtime['revision']}:{runtime['accelerator']}",
            "artifact_set_sha256": artifact_set_sha256,
            "artifact_provenance": model_artifacts,
            "qualification_status": "candidate",
            "roles": [role],
            "requires": ([] if runtime["accelerator"] == "cpu" else [runtime["accelerator"]]),
            "preferred_capabilities": [],
            "recipe": dict(profile["route_settings"]),
            "qualification_baseline_priority": profile["qualification_baseline_priority"],
            "runtime_distribution_manifest": stock.RUNTIME_MANIFESTS[
                stock.RECIPE_MANIFESTS[profile_id].runtime_id
            ].distribution_manifest(),
            "runtime_supported_parameters": supported_parameters,
            "experiment_options": experiment_options,
            "source_profile_id": profile_id,
            "profile_selection_state": profile["selection_state"],
            "historical_evidence_scope": profile["historical_evidence_scope"],
            "production_qualified": profile["production_qualified"],
            "qualification_evidence": profile.get("historical_receipt_sha256"),
            "activation_authorized": False,
        }
        candidate.update(_stock_candidate_exact_identities(profile))
        result.append(candidate)
    return result


MANAGED_INSTALL_SCHEMA = "hub-managed-stock-install-receipt/1"


@dataclass(frozen=True, slots=True)
class ManagedInstallReceipt:
    """Local orchestration receipt; callback records are not independently trusted proofs."""

    schema: str
    install_id: str
    stage_receipt_sha256: str
    manifest_sha256: str
    profile_id: str
    registry_refs: Mapping[str, str]
    prior_active_revision: str | None
    active_revision: str
    smoke_record: Mapping[str, Any]


class ManagedInstallError(PortablePackError):
    """Transactional install failure with stage and compensation state retained."""

    def __init__(self, code: str, *, stage_receipt: PortableStageReceipt,
                 compensation_complete: bool, rollback_error: str | None = None):
        super().__init__(code)
        self.stage_receipt = stage_receipt
        self.compensation_complete = compensation_complete
        self.rollback_error = rollback_error


def _managed_receipt_body(receipt: ManagedInstallReceipt) -> dict[str, Any]:
    return {
        "schema": receipt.schema,
        "stage_receipt_sha256": receipt.stage_receipt_sha256,
        "manifest_sha256": receipt.manifest_sha256,
        "profile_id": receipt.profile_id,
        "registry_refs": dict(receipt.registry_refs),
        "prior_active_revision": receipt.prior_active_revision,
        "active_revision": receipt.active_revision,
        "smoke_record": dict(receipt.smoke_record),
    }


def serialize_managed_install_receipt(receipt: ManagedInstallReceipt) -> tuple[bytes, str]:
    """Serialize local callback results; this does not authenticate registry/runtime evidence."""
    if not isinstance(receipt, ManagedInstallReceipt) or receipt.schema != MANAGED_INSTALL_SCHEMA:
        raise PortablePackError("managed_install_receipt_invalid")
    body = _managed_receipt_body(receipt)
    if hashlib.sha256(_canonical(body)).hexdigest() != receipt.install_id:
        raise PortablePackError("managed_install_receipt_invalid")
    raw = _canonical({**body, "install_id": receipt.install_id})
    return raw, hashlib.sha256(raw).hexdigest()


def install_managed_stock_pack(
    raw: bytes, *, expected_sha256: str, profile_id: str,
    actual_capability: Mapping[str, Any], source_locations: Mapping[str, str],
    model_root: str, runtime_root: str, prior_active_revision: str | None,
    owner_idle: Callable[[], bool],
    smoke: Callable[[PortableStageReceipt, int], Mapping[str, Any]],
    register: Callable[[PortableStageReceipt], Mapping[str, str]],
    unregister: Callable[[Mapping[str, str]], bool],
    activate: Callable[[Mapping[str, str], str | None], str],
    restore_active: Callable[[str | None], bool],
    smoke_timeout_seconds: int = 30,
) -> ManagedInstallReceipt:
    """Stage, smoke, register, then activate with compensating rollback.

    Registry callbacks are explicit adapters because current registry APIs do
    not expose one shared transaction contract. `register` must be atomic on
    exceptions. `smoke` receives a bounded timeout budget and must enforce it
    in its native runner. Callback returns are recorded as supplied; this
    function does not authenticate them.
    """
    callbacks = (owner_idle, smoke, register, unregister, activate, restore_active)
    if not all(callable(callback) for callback in callbacks):
        raise PortablePackError("managed_install_callback_invalid")
    if type(smoke_timeout_seconds) is not int or not 1 <= smoke_timeout_seconds <= 60:
        raise PortablePackError("managed_install_smoke_budget_invalid")
    try:
        idle = owner_idle()
    except Exception as exc:
        raise PortablePackError("managed_install_owner_check_failed") from exc
    if idle is not True:
        raise PortablePackError("managed_install_owner_busy")

    stage = stage_portable_stock_pack(
        raw, expected_sha256=expected_sha256, profile_id=profile_id,
        actual_capability=actual_capability, source_locations=source_locations,
        model_root=model_root, runtime_root=runtime_root,
        prior_active_revision=prior_active_revision,
    )
    registry_refs: Mapping[str, str] | None = None
    activation_started = False
    registration_result_received = False
    try:
        smoke_record = smoke(stage, smoke_timeout_seconds)
        if (not isinstance(smoke_record, Mapping)
                or smoke_record.get("status") != "passed"):
            raise ManagedInstallError("managed_install_smoke_failed", stage_receipt=stage,
                                      compensation_complete=False)
        smoke_record = dict(smoke_record)
        _canonical(smoke_record)
        registered = register(stage)
        registration_result_received = True
        if isinstance(registered, Mapping):
            registry_refs = dict(registered)
        required_refs = {"model_id", "runtime_id", "recipe_id"}
        if (not isinstance(registered, Mapping) or set(registered) != required_refs
                or any(type(value) is not str or not value for value in registered.values())):
            raise ManagedInstallError("managed_install_registry_result_invalid", stage_receipt=stage,
                                      compensation_complete=False)
        registry_refs = dict(registered)
        activation_started = True
        active_revision = activate(registry_refs, prior_active_revision)
        if type(active_revision) is not str or not active_revision:
            raise ManagedInstallError("managed_install_activation_result_invalid", stage_receipt=stage,
                                      compensation_complete=False)
    except Exception as exc:
        compensation_errors: list[str] = []
        prior_activation_restored = not activation_started
        if activation_started:
            try:
                prior_activation_restored = restore_active(prior_active_revision) is True
                if not prior_activation_restored:
                    compensation_errors.append("restore_active_rejected")
            except Exception as rollback_exc:
                prior_activation_restored = False
                compensation_errors.append(f"restore_active_failed:{type(rollback_exc).__name__}")
        if registry_refs is not None and prior_activation_restored:
            try:
                if unregister(registry_refs) is not True:
                    compensation_errors.append("registry_unregister_rejected")
            except Exception as rollback_exc:
                compensation_errors.append(f"registry_unregister_failed:{type(rollback_exc).__name__}")
        elif registry_refs is not None:
            compensation_errors.append("registry_retained_activation_unresolved")
        elif registration_result_received:
            compensation_errors.append("registry_reference_unavailable")
        if not compensation_errors:
            try:
                removed = rollback_portable_stage(
                    stage, model_root=model_root, runtime_root=runtime_root, owner_idle=owner_idle,
                )
                if len(removed) != sum(1 for member in stage.members if member.created):
                    compensation_errors.append("stage_rollback_incomplete")
            except Exception as rollback_exc:
                compensation_errors.append(f"stage_rollback_failed:{type(rollback_exc).__name__}")
        if isinstance(exc, ManagedInstallError):
            code = str(exc)
        else:
            code = f"managed_install_callback_failed:{type(exc).__name__}"
        raise ManagedInstallError(
            code, stage_receipt=stage, compensation_complete=not compensation_errors,
            rollback_error=";".join(compensation_errors) if compensation_errors else None,
        ) from exc

    staged_raw, staged_sha = serialize_stage_receipt(stage)
    del staged_raw
    receipt_base = {
        "schema": MANAGED_INSTALL_SCHEMA,
        "stage_receipt_sha256": staged_sha,
        "manifest_sha256": stage.manifest_sha256,
        "profile_id": stage.profile_id,
        "registry_refs": dict(registry_refs or {}),
        "prior_active_revision": prior_active_revision,
        "active_revision": active_revision,
        "smoke_record": dict(smoke_record),
    }
    return ManagedInstallReceipt(
        schema=MANAGED_INSTALL_SCHEMA,
        install_id=hashlib.sha256(_canonical(receipt_base)).hexdigest(),
        stage_receipt_sha256=staged_sha,
        manifest_sha256=stage.manifest_sha256,
        profile_id=stage.profile_id,
        registry_refs=dict(registry_refs or {}),
        prior_active_revision=prior_active_revision,
        active_revision=active_revision,
        smoke_record=dict(smoke_record),
    )


def _authorize_local_qualified_pack(
    profile_id: str, *, state_dir: Any, version: str, trusted_public_keys: tuple[str, ...],
    hardware: Mapping[str, Any], activation_authorized: bool = False, staging_authorized: bool = False,
) -> None:
    """Authorize local installation of an exact signed qualification, without changing its manifest."""
    from .recipe_candidate_store import RecipeCandidateStore
    from .recipe_qualification_signatures import verify_recipe_record
    from .recipe_discovery import build_recipe_discovery_plan

    if ((activation_authorized is not True and staging_authorized is not True)
            or not isinstance(trusted_public_keys, tuple)
            or any(type(key) is not str for key in trusted_public_keys)
            or type(version) is not str or not re.fullmatch(r"[a-f0-9]{64}", version)
            or not isinstance(hardware, Mapping) or state_dir is None):
        raise PortablePackError("managed_install_profile_not_authorized")
    root = Path(state_dir)
    if not root.is_absolute() or root.resolve() != root:
        raise PortablePackError("managed_install_profile_not_authorized")
    manifest = stock.RECIPE_MANIFESTS.get(profile_id)
    candidates = ([candidate for candidate in selected_stock_recipe_candidates(manifest.role)
                   if candidate["id"] == profile_id] if manifest is not None else [])
    records = [row for row in RecipeCandidateStore(root).list_versions()
               if row.get("version") == version and row.get("candidate_id") == profile_id]
    if len(candidates) != 1 or len(records) != 1:
        raise PortablePackError("managed_install_profile_not_authorized")
    candidate, record = candidates[0], records[0]
    review = record.get("qualification_review")
    if isinstance(review, dict) and review.get("status") == "promotion_ready":
        try:
            if "preprocessing" in candidate.get("roles", ()):
                from .recipe_preprocessing_publication import qualified_preprocessing_candidates
                projected = qualified_preprocessing_candidates(
                    root, [candidate], hardware, trusted_public_keys=trusted_public_keys, preferred_version=version,
                )[0]
            else:
                from .recipe_nomic_publication import owned_qualified_stock_candidates
                projected = owned_qualified_stock_candidates(
                    root, [candidate], hardware=hardware, trusted_public_keys=trusted_public_keys,
                    preferred_version=version,
                )[0]
        except ValueError as exc:
            raise PortablePackError("managed_install_profile_not_authorized") from exc
        if projected.get("qualification_evidence") != version or projected.get("recipe") != record.get("recipe"):
            raise PortablePackError("managed_install_profile_not_authorized")
        return
    if (record.get("qualification_status") != "qualified" or not isinstance(review, dict)
            or review.get("status") != "eligible_for_review"
            or not isinstance(review.get("portable_requirements"), dict)
            or record.get("role") not in candidate.get("roles", ())
            or any(record.get(key) != candidate.get(key) for key in
                   ("model_identity", "runtime_identity", "capability_predicates", "recipe"))
            or not verify_recipe_record(root, record, trusted_public_keys=trusted_public_keys)):
        raise PortablePackError("managed_install_profile_not_authorized")
    qualified = {**candidate, "qualification_status": "qualified",
                 "qualified_portable_requirements": review["portable_requirements"]}
    plan = build_recipe_discovery_plan(hardware=hardware, candidates=[qualified], role=record["role"])
    if plan["baseline"] is None:
        raise PortablePackError("managed_install_qualified_hardware_mismatch")


def install_managed_stock_pack_from_store(
    raw: bytes,
    *,
    expected_sha256: str,
    profile_id: str,
    actual_capability: Mapping[str, Any],
    artifact_store: Any,
    artifact_paths: Mapping[str, str] | None = None,
    artifact_urls: Mapping[str, str] | None = None,
    model_root: str,
    runtime_root: str,
    prior_active_revision: str | None,
    owner_idle: Callable[[], bool],
    register: Callable[[PortableStageReceipt], Mapping[str, str]],
    unregister: Callable[[Mapping[str, str]], bool],
    activate: Callable[[Mapping[str, str], str | None], str],
    restore_active: Callable[[str | None], bool],
    smoke: Callable[[PortableStageReceipt, int], Mapping[str, Any]] | None = None,
    smoke_timeout_seconds: int = 30,
    qualification_state_dir: Any = None,
    qualified_version: str | None = None,
    trusted_public_keys: tuple[str, ...] = (),
    qualification_hardware: Mapping[str, Any] | None = None,
    activation_authorized: bool = False,
    stage_only: bool = False,
    staging_authorized: bool = False,
    downloads_authorized: bool = False,
) -> ManagedInstallReceipt | PortableStageReceipt:
    """Resolve exact pack members through shared CAS, then use normal transaction.

    Keys in ``artifact_paths`` and ``artifact_urls`` are ``kind:filename``.
    Each member must have one explicit source. URLs are never inferred from a
    repository name or mutable branch. Existing CAS entries are reused without
    network access; downloaded bytes still must match manifest size and SHA.
    """
    from .managed_artifact_store import ManagedArtifactStore

    if type(stage_only) is not bool or (stage_only and (
            staging_authorized is not True or activation_authorized is not False)):
        raise PortablePackError("managed_staging_authorization_required")
    if not isinstance(artifact_store, ManagedArtifactStore):
        raise PortablePackError("managed_artifact_store_invalid")
    local_paths = dict(artifact_paths or {})
    remote_urls = dict(artifact_urls or {})
    if (not all(type(key) is str and type(value) is str for key, value in local_paths.items())
            or not all(type(key) is str and type(value) is str for key, value in remote_urls.items())):
        raise PortablePackError("managed_artifact_sources_invalid")
    if set(local_paths) & set(remote_urls):
        raise PortablePackError("managed_artifact_sources_ambiguous")

    pack = _read_manifest(raw, expected_sha256, profile_id)
    manifest_value = json.loads(raw)
    profile_value = manifest_value.get("profile")
    if stage_only or not (manifest_value.get("external_distribution_allowed") is True
            and type(profile_value) is dict and profile_value.get("activation_allowed") is True
            and profile_value.get("production_qualified") is True):
        _authorize_local_qualified_pack(
            profile_id, state_dir=qualification_state_dir, version=qualified_version,
            trusted_public_keys=trusted_public_keys, hardware=qualification_hardware,
            activation_authorized=activation_authorized, staging_authorized=stage_only and staging_authorized,
        )
    if not callable(owner_idle):
        raise PortablePackError("managed_install_callback_invalid")
    if not stage_only:
        if smoke is None:
            raise PortablePackError("managed_install_native_smoke_adapter_required")
        if not all(callable(callback) for callback in (smoke, register, unregister, activate, restore_active)):
            raise PortablePackError("managed_install_callback_invalid")
        if type(smoke_timeout_seconds) is not int or not 1 <= smoke_timeout_seconds <= 60:
            raise PortablePackError("managed_install_smoke_budget_invalid")
    required_keys = {f"{member.kind}:{member.name}" for member in pack.members}
    if (set(local_paths) | set(remote_urls)) - required_keys:
        raise PortablePackError("managed_artifact_source_roster_mismatch")
    if not _capability_matches(manifest_value["capability"], actual_capability):
        raise PortablePackError("portable_capability_mismatch")
    if prior_active_revision is not None and (type(prior_active_revision) is not str
            or not 1 <= len(prior_active_revision) <= 128 or "\x00" in prior_active_revision):
        raise PortablePackError("portable_prior_revision_invalid")
    roots: list[Path] = []
    for raw_root in (model_root, runtime_root):
        if type(raw_root) is not str or not raw_root or "\x00" in raw_root:
            raise PortablePackError("portable_destination_invalid")
        root = Path(raw_root)
        if not root.is_absolute() or (root.exists() and (root.is_symlink() or not root.is_dir())):
            raise PortablePackError("portable_destination_invalid")
        cursor = root
        while not cursor.exists():
            if cursor == cursor.parent:
                raise PortablePackError("portable_destination_invalid")
            cursor = cursor.parent
        if cursor.is_symlink() or not cursor.is_dir():
            raise PortablePackError("portable_destination_invalid")
        roots.append(cursor.resolve())
    try:
        store_device = artifact_store.root.stat().st_dev
        if any(root.stat().st_dev != store_device for root in roots):
            raise PortablePackError("managed_artifact_store_volume_mismatch")
    except OSError as exc:
        raise PortablePackError("managed_artifact_store_volume_unavailable") from exc
    manifest_body = manifest_value
    by_name = {member.name: member for member in pack.members if member.kind == "model"}
    pinned_model_urls: dict[str, str] = {}
    provenance = manifest_body.get("artifact_provenance")
    if type(provenance) is not list:
        raise PortablePackError("managed_artifact_provenance_invalid")
    seen_provenance: set[str] = set()
    for row in provenance:
        if type(row) is not dict:
            raise PortablePackError("managed_artifact_provenance_invalid")
        filename = row.get("filename")
        repository = row.get("repository")
        revision = row.get("revision")
        member = by_name.get(filename) if type(filename) is str else None
        if member is None or filename in seen_provenance:
            raise PortablePackError("managed_artifact_provenance_member_mismatch")
        seen_provenance.add(filename)
        if row.get("sha256") != member.sha256 or row.get("size_bytes") != member.size_bytes:
            raise PortablePackError("managed_artifact_source_provenance_invalid")
        if repository is None and revision is None:
            continue
        if (type(repository) is not str or re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repository) is None
                or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{40}", revision)):
            raise PortablePackError("managed_artifact_source_provenance_invalid")
        key = f"model:{filename}"
        pinned_model_urls[key] = (
            "https://huggingface.co/" + quote(repository, safe="/")
            + "/resolve/" + revision + "/" + quote(filename, safe="") + "?download=true"
        )
    for key, pinned_url in pinned_model_urls.items():
        if key in remote_urls and remote_urls[key] != pinned_url:
            raise PortablePackError("managed_artifact_source_mismatch")
        remote_urls.setdefault(key, pinned_url)
    unpinned_model_urls = {key for key in remote_urls if key.startswith("model:")} - set(pinned_model_urls)
    if unpinned_model_urls:
        raise PortablePackError("managed_artifact_source_unpinned")
    try:
        idle = owner_idle()
    except Exception as exc:
        raise PortablePackError("managed_install_owner_check_failed") from exc
    if idle is not True:
        raise PortablePackError("managed_install_owner_busy")
    # Reuse verified member blobs even when a pinned remote source is available.
    for member in pack.members:
        key = f"{member.kind}:{member.name}"
        if key not in local_paths:
            cached = artifact_store.find_verified_artifact(
                member.name, expected_sha256=member.sha256, size_bytes=member.size_bytes,
            )
            if cached is not None:
                local_paths[key] = str(cached.path)
    def require_download_authority() -> None:
        if downloads_authorized is not True:
            code = ("managed_staging_download_authorization_required" if stage_only
                    else "managed_install_download_authorization_required")
            raise PortablePackError(code)

    unavailable_nonruntime = {
        key for key in required_keys - (set(local_paths) | set(remote_urls))
        if not key.startswith("runtime:")
    }
    if unavailable_nonruntime:
        raise PortablePackError("managed_artifact_source_roster_mismatch")
    if (required_keys - set(local_paths)) & set(remote_urls):
        require_download_authority()
    runtime_members = [
        member for member in pack.members
        if member.kind == "runtime" and f"runtime:{member.name}" not in local_paths
        and f"runtime:{member.name}" not in remote_urls
    ]
    capacity_identities = [(member.name, member.sha256, member.size_bytes) for member in pack.members]
    executable = _posix_runtime_executable(pack, profile_id, manifest_value["capability"])
    executable_bytes = executable.size_bytes if executable is not None else 0
    if runtime_members:
        # Resolve the runtime manifest by the canonical recipe's runtime ID.
        runtime_id = stock.RECIPE_MANIFESTS[profile_id].runtime_id
        runtime_manifest = stock.RUNTIME_MANIFESTS.get(runtime_id) if type(runtime_id) is str else None
        if runtime_manifest is None:
            raise PortablePackError("managed_runtime_source_unavailable")
        distribution = runtime_manifest.distribution_manifest()
        target = portable_capability_for_profile(profile_id)
        platform = target["platform"]
        architecture = {"x86_64": "amd64", "aarch64": "arm64"}.get(target["architecture"])
        if (platform not in {"windows", "linux", "macos"} or architecture is None
                or distribution.get("platform") != f"{platform}-{architecture}"):
            raise PortablePackError("managed_runtime_source_platform_unsupported")
        from .managed_runtime_archives import import_runtime_members_from_archives
        sources = distribution.get("sources", ())
        if not isinstance(sources, (list, tuple)) or not sources:
            raise PortablePackError("managed_runtime_sources_unavailable")
        for source in sources:
            if not isinstance(source, Mapping):
                raise PortablePackError("managed_runtime_source_invalid")
            if downloads_authorized is not True:
                cached_archive = artifact_store.find_verified_artifact(
                    source.get("filename"), expected_sha256=source.get("sha256"), size_bytes=source.get("size_bytes"),
                )
                if cached_archive is None:
                    require_download_authority()
            capacity_identities.append((source.get("filename"), source.get("sha256"), source.get("size_bytes")))
        temporary_member_bytes = sum({
            member.sha256: member.size_bytes for member in runtime_members
        }.values())
        artifact_store.preflight_capacity(
            capacity_identities, temporary_bytes=temporary_member_bytes + executable_bytes,
        )
        try:
            local_paths.update(import_runtime_members_from_archives(
                artifact_store, runtime_members, sources, downloads_authorized=downloads_authorized,
            ))
        except PortablePackError:
            raise
        except Exception as exc:
            raise PortablePackError(f"managed_runtime_source_prepare_failed:{type(exc).__name__}") from exc
    else:
        artifact_store.preflight_capacity(capacity_identities, temporary_bytes=executable_bytes)
    if set(local_paths) | set(remote_urls) != required_keys:
        raise PortablePackError("managed_artifact_source_roster_mismatch")
    source_locations: dict[str, str] = {}
    try:
        for member in pack.members:
            key = f"{member.kind}:{member.name}"
            if key in local_paths:
                stored = artifact_store.import_file(
                    local_paths[key], member.name,
                    expected_sha256=member.sha256, size_bytes=member.size_bytes,
                )
            else:
                stored = artifact_store.ensure_artifact(
                    member.name,
                    expected_sha256=member.sha256,
                    size_bytes=member.size_bytes,
                    source_url=remote_urls[key],
                )
            source_locations[key] = str(stored.path)
    except Exception as exc:
        raise PortablePackError(f"managed_artifact_prepare_failed:{type(exc).__name__}") from exc

    if stage_only:
        return stage_portable_stock_pack(
            raw, expected_sha256=expected_sha256, profile_id=profile_id,
            actual_capability=actual_capability, source_locations=source_locations,
            model_root=model_root, runtime_root=runtime_root, prior_active_revision=prior_active_revision,
        )

    return install_managed_stock_pack(
        raw,
        expected_sha256=expected_sha256,
        profile_id=profile_id,
        actual_capability=actual_capability,
        source_locations=source_locations,
        model_root=model_root,
        runtime_root=runtime_root,
        prior_active_revision=prior_active_revision,
        owner_idle=owner_idle,
        smoke=smoke,
        register=register,
        unregister=unregister,
        activate=activate,
        restore_active=restore_active,
        smoke_timeout_seconds=smoke_timeout_seconds,
    )
