"""Verify staged stock artifacts against the checked-in portable recipe.

This proves local file contents only. It cannot prove a running backend,
device placement, scheduler admission, activation, or benchmark quality.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from . import selected_pack_installer as packs


def verify_recipe_pack(
    candidate: Mapping[str, Any], receipt_bytes: bytes, *, receipt_sha256: str, manifest_bytes: bytes,
    model_root: str, runtime_root: str,
) -> dict[str, Any]:
    """Recheck every staged member of a pinned stock recipe without starting it.

    The receipt hash must come from the caller's existing installation record.
    No paths from the receipt are opened until checked against canonical roots.
    """
    receipt = packs.parse_stage_receipt(receipt_bytes, expected_sha256=receipt_sha256)
    pack = packs._read_manifest(manifest_bytes, receipt.manifest_sha256, receipt.profile_id)
    if pack.manifest_sha256 != receipt.manifest_sha256 or pack.capability_id != receipt.capability_id:
        raise packs.PortablePackError("recipe_pack_manifest_mismatch")
    roles = candidate.get("roles")
    if not isinstance(roles, (list, tuple)) or len(roles) != 1 or not isinstance(roles[0], str):
        raise packs.PortablePackError("recipe_pack_candidate_mismatch")
    role = roles[0]
    matches = [item for item in packs.selected_stock_recipe_candidates(role)
               if item.get("id") == candidate.get("id")]
    keys = ("model_identity", "runtime_identity", "capability_predicates")
    if (len(matches) != 1 or any(candidate.get(key) != matches[0].get(key) for key in keys)
            or matches[0].get("source_profile_id") != receipt.profile_id
            or any(not isinstance(candidate.get(key), Mapping) for key in keys[:2])):
        raise packs.PortablePackError("recipe_pack_candidate_mismatch")
    variant = {}
    if candidate.get("recipe") != matches[0].get("recipe"):
        from .recipe_stock_command import catalog_recipe_variant
        if role != "preprocessing":
            raise packs.PortablePackError("recipe_pack_candidate_mismatch")
        try:
            variant = catalog_recipe_variant(matches[0], candidate.get("recipe"))
        except ValueError as exc:
            raise packs.PortablePackError("recipe_pack_candidate_mismatch") from exc
    roots = {}
    for kind, raw in (("model", model_root), ("runtime", runtime_root)):
        if not isinstance(raw, str) or not raw or "\0" in raw:
            raise packs.PortablePackError("recipe_pack_root_invalid")
        root = Path(raw)
        if not root.is_absolute() or not root.is_dir() or root.resolve() != root:
            raise packs.PortablePackError("recipe_pack_root_invalid")
        roots[kind] = root
    expected = {(member.kind, member.name): member for member in pack.members}
    if len(expected) != len(pack.members) or len(receipt.members) != len(expected):
        raise packs.PortablePackError("recipe_pack_roster_mismatch")
    seen = set()
    for member in receipt.members:
        destination = Path(member.destination)
        key = (member.kind, destination.name)
        pinned = expected.get(key)
        if (pinned is None or key in seen or destination != roots[member.kind] / pinned.name
                or destination.resolve(strict=True) != destination
                or (member.size_bytes, member.sha256) != (pinned.size_bytes, pinned.sha256)):
            raise packs.PortablePackError("recipe_pack_roster_mismatch")
        before = destination.stat()
        observed = packs._observe_file(destination)
        after = destination.stat()
        if (destination.resolve(strict=True) != destination or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            raise packs.PortablePackError("recipe_pack_member_changed")
        if observed != (pinned.size_bytes, pinned.sha256):
            raise packs.PortablePackError("recipe_pack_member_digest_mismatch")
        seen.add(key)
    if seen != set(expected):
        raise packs.PortablePackError("recipe_pack_roster_mismatch")
    return {
        "schema": "hub-recipe-installed-pack-evidence/1",
        "candidate_id": candidate["id"],
        "profile_id": receipt.profile_id,
        "manifest_sha256": pack.manifest_sha256,
        "stage_receipt_sha256": receipt_sha256,
        "model_identity": dict(candidate["model_identity"]),
        "runtime_identity": dict(candidate["runtime_identity"]),
        "verified_members": len(seen),
        "runtime_admitted": False,
        "activation_verified": False,
        **({"recipe_variant": variant} if variant else {}),
    }
