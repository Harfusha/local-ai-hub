"""Read-only local asset binding for one shared GGUF text/vision release.

A trusted owner supplies the exact canonical manifest digest and local
locations. The existing bundle verifier authenticates bytes; one location
per digest is reused across requested profiles. This is not a loader, a
distribution registry, a downloader, a capacity claim, or qualification.
The serialized owner must keep paths stable and revalidate at native launch.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import stat
from typing import Any, Mapping

from .model_release_bundle import (
    BundleError, BundleMember, MAX_MANIFEST_BYTES, _bounded_int, _canonical,
    _check, _commit, _exact, _filename, _member_observation, _name,
    _repository, _sha, _unique_pairs, _verify_members,
)

SCHEMA = "hub-model-role-assets/1"
_MAX_PROFILES = 64


@dataclass(frozen=True, slots=True)
class RoleAssetProfile:
    profile_id: str
    logical_model: str
    modality: str
    hardware_fingerprint: str
    execution_profile_sha256: str
    target_sha256: str
    draft_sha256: str | None
    projector_sha256: str | None
    binding_sha256: str

    def required_digests(self) -> tuple[str, ...]:
        return tuple(d for d in (self.target_sha256, self.draft_sha256,
                                 self.projector_sha256) if d is not None)


@dataclass(frozen=True, slots=True)
class RoleAssetManifest:
    manifest_sha256: str
    release: str
    members: tuple[BundleMember, ...]
    profiles: tuple[RoleAssetProfile, ...]


def load_role_asset_manifest(raw: bytes, *, expected_sha256: str) -> RoleAssetManifest:
    """Parse only the independently pinned bytes; no file lookup occurs."""
    _check(_sha(expected_sha256), "role_assets_digest_required")
    _check(type(raw) is bytes and 0 < len(raw) <= MAX_MANIFEST_BYTES,
           "role_assets_manifest_size_invalid")
    _check(hashlib.sha256(raw).hexdigest() == expected_sha256,
           "role_assets_digest_mismatch")
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise BundleError("role_assets_manifest_invalid") from None
    _check(_canonical(doc) == raw, "role_assets_manifest_not_canonical")
    doc = _exact(doc, {"schema", "release", "artifacts", "profiles"}, "role_assets_manifest_invalid")
    _check(doc["schema"] == SCHEMA and _name(doc["release"]), "role_assets_manifest_invalid")
    _check(type(doc["artifacts"]) is list and 2 <= len(doc["artifacts"]) <= 3,
           "role_assets_artifact_roster_invalid")
    by_kind: dict[str, BundleMember] = {}
    seen_digests: set[str] = set()
    seen_names: set[str] = set()
    for value in doc["artifacts"]:
        item = _exact(value, {"filename", "sha256", "size_bytes", "kind", "repository", "revision"},
                      "role_assets_artifact_invalid")
        kind = item["kind"]
        _check(type(kind) is str and kind in ("model", "draft", "projector")
               and kind not in by_kind and _filename(item["filename"])
               and _sha(item["sha256"]) and _bounded_int(item["size_bytes"], 1 << 50)
               and _repository(item["repository"]) and _commit(item["revision"]),
               "role_assets_artifact_invalid")
        _check(item["sha256"] not in seen_digests and item["filename"].casefold() not in seen_names,
               "role_assets_artifact_duplicate")
        seen_digests.add(item["sha256"])
        seen_names.add(item["filename"].casefold())
        by_kind[kind] = BundleMember(**item)
    _check("model" in by_kind and "projector" in by_kind, "role_assets_artifact_roster_invalid")
    target, projector = by_kind["model"], by_kind["projector"]
    _check((target.repository, target.revision) == (projector.repository, projector.revision),
           "role_assets_projector_provenance_mismatch")
    _check(type(doc["profiles"]) is list and 2 <= len(doc["profiles"]) <= _MAX_PROFILES,
           "role_assets_profile_roster_invalid")
    profiles: list[RoleAssetProfile] = []
    ids: set[str] = set()
    modalities: set[str] = set()
    used_members: set[str] = set()
    draft = by_kind.get("draft")
    for value in doc["profiles"]:
        item = _exact(value, {"profile_id", "logical_model", "modality", "hardware_fingerprint",
                              "execution_profile_sha256", "target_sha256", "draft_sha256", "projector_sha256"},
                      "role_assets_profile_invalid")
        profile_id = item["profile_id"]
        modality = item["modality"]
        _check(_name(profile_id) and profile_id not in ids and _name(item["logical_model"])
               and type(modality) is str and modality in ("text", "vision")
               and _sha(item["hardware_fingerprint"]) and _sha(item["execution_profile_sha256"])
               and type(item["target_sha256"]) is str and item["target_sha256"] == target.sha256,
               "role_assets_profile_invalid")
        if modality == "text":
            _check(item["projector_sha256"] is None
                   and (item["draft_sha256"] is None or
                        (draft is not None and type(item["draft_sha256"]) is str
                         and item["draft_sha256"] == draft.sha256)),
                   "role_assets_text_binding_invalid")
        else:
            _check(item["draft_sha256"] is None and type(item["projector_sha256"]) is str
                   and item["projector_sha256"] == projector.sha256,
                   "role_assets_vision_binding_invalid")
        binding = hashlib.sha256(_canonical({"manifest_sha256": expected_sha256, "profile": item})).hexdigest()
        profile = RoleAssetProfile(**item, binding_sha256=binding)
        profiles.append(profile)
        ids.add(profile_id)
        modalities.add(modality)
        used_members.update(profile.required_digests())
    _check(modalities == {"text", "vision"} and used_members == seen_digests,
           "role_assets_profile_roster_invalid")
    return RoleAssetManifest(expected_sha256, doc["release"], tuple(by_kind.values()), tuple(profiles))


@dataclass(frozen=True, slots=True)
class VerifiedRoleAsset:
    """Internal path observation only; do not expose paths in a user report."""
    member: BundleMember
    path: str
    root_identity: tuple[int, int]
    file_identity: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class RoleAssetsCandidate:
    manifest_sha256: str
    profile: RoleAssetProfile
    assets: tuple[VerifiedRoleAsset, ...]
    missing_or_unverified: tuple[str, ...]

    @property
    def assets_complete(self) -> bool:
        return not self.missing_or_unverified

    @property
    def execution_ready(self) -> bool:
        return False

    @property
    def promotion_allowed(self) -> bool:
        return False


def _observe(root: Path, member: BundleMember) -> VerifiedRoleAsset:
    info = root.lstat()
    _check(stat.S_ISDIR(info.st_mode) and not root.is_symlink()
           and not getattr(info, "st_file_attributes", 0) & 0x400
           and root.resolve(strict=True) == root
           and type(info.st_dev) is int and info.st_dev >= 0
           and type(info.st_ino) is int and info.st_ino > 0,
           "role_assets_location_invalid")
    _, path, identity = _member_observation(root, member)
    _check(type(identity) is tuple and len(identity) == 6
           and all(type(value) is int for value in identity)
           and identity[0] >= 0 and identity[1] > 0 and identity[2] == member.size_bytes,
           "role_assets_location_invalid")
    return VerifiedRoleAsset(member, path, (info.st_dev, info.st_ino), identity)


def inspect_role_assets(raw: bytes, *, expected_sha256: str, locations: Mapping[str, str],
                        profile_ids: tuple[str, ...]) -> tuple[RoleAssetsCandidate, ...]:
    """Resolve existing local files, once per requested digest; never copy.

    Locations are explicit canonical absolute paths, keyed by digest. Missing
    or invalid assets block just the dependent profile(s). No implicit
    fallback profile, no filesystem search, and no activation on success.
    """
    manifest = load_role_asset_manifest(raw, expected_sha256=expected_sha256)
    profiles = {profile.profile_id: profile for profile in manifest.profiles}
    members = {member.sha256: member for member in manifest.members}
    _check(type(profile_ids) is tuple and 0 < len(profile_ids) <= _MAX_PROFILES
           and all(type(key) is str and key in profiles for key in profile_ids)
           and len(set(profile_ids)) == len(profile_ids), "role_assets_selection_invalid")
    _check(isinstance(locations, Mapping), "role_assets_locations_invalid")
    paths = dict(locations)
    _check(all(type(key) is str and key in members and type(path) is str
               and 0 < len(path) <= 32768 and "\x00" not in path
               for key, path in paths.items()), "role_assets_locations_invalid")
    selected = tuple(profiles[key] for key in profile_ids)
    required = dict.fromkeys(digest for profile in selected for digest in profile.required_digests())
    verified: dict[str, tuple[Path, VerifiedRoleAsset]] = {}
    for digest in required:
        if digest not in paths:
            continue
        member = members[digest]
        try:
            path = Path(paths[digest])
            _check(path.is_absolute() and path.name == member.filename
                   and str(path) == paths[digest] and path.resolve(strict=True) == path,
                   "role_assets_location_invalid")
            root = path.parent
            before = _observe(root, member)
            _verify_members(root, (member,), ("model-release-role-assets", digest))
            after = _observe(root, member)
            _check(before == after, "role_assets_location_changed")
            verified[digest] = (root, after)
        except (OSError, ValueError, RuntimeError):
            continue
    # Another asset's verification can take minutes. Re-observe every earlier
    # member, keeping only stable references. The owner must still check again
    # before actual loading; this is not an atomic filesystem snapshot.
    for digest, (root, prior) in tuple(verified.items()):
        try:
            _check(_observe(root, prior.member) == prior, "role_assets_location_changed")
        except (OSError, ValueError, RuntimeError):
            del verified[digest]
    return tuple(
        RoleAssetsCandidate(manifest.manifest_sha256, profile,
                            tuple(verified[digest][1] for digest in profile.required_digests()
                                  if digest in verified),
                            tuple(digest for digest in profile.required_digests() if digest not in verified))
        for profile in selected
    )
