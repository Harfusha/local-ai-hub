"""Inspect managed dataset references before removing a captured example."""
import hashlib
import json
import os
import re

_RECORD_ID = re.compile(r"[0-9a-f]{32}\Z")
_MAX_MANIFEST_BYTES = 128 * 1024 * 1024


def record_export_impact(store, record_id: str) -> dict:
    """Return references only. Custom exports and model weights are out of scope."""
    if type(record_id) is not str or not _RECORD_ID.fullmatch(record_id):
        raise ValueError("record_id must be an exact pipeline record identifier")
    with store._connect() as db:
        found = db.execute("SELECT 1 FROM examples WHERE record_id=?", (record_id,)).fetchone() is not None
    identity, exports = store._managed_dataset_exports()
    affected = []
    with store._hold_managed_dataset_directory(identity) as (current, handle):
        if current != identity:
            raise ValueError("managed dataset directory changed during inspection")
        for item in exports:
            if item["size_bytes"] > _MAX_MANIFEST_BYTES:
                raise ValueError("managed dataset exceeds inspection limit")
            path = store.path.parent / "datasets" / item["name"]
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ValueError("managed dataset export changed during inspection")
            if os.name != "nt":
                descriptor = os.open(item["name"], os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=handle)
                stream = os.fdopen(descriptor, "rb")
            else:
                stream = path.open("rb")
            with stream:
                raw = stream.read(_MAX_MANIFEST_BYTES + 1)
            if len(raw) != item["size_bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                raise ValueError("managed dataset export changed during inspection")
            manifest = json.loads(raw)
            examples = manifest.get("examples") if isinstance(manifest, dict) else None
            if not isinstance(examples, list) or any(not isinstance(row, dict) for row in examples):
                raise ValueError("managed dataset export has invalid examples")
            if any(row.get("record_id") == record_id for row in examples):
                affected.append(dict(item))
    return {"record_id": record_id, "found": found, "managed_exports": affected,
            "custom_exports_assessed": False, "trained_artifacts_assessed": False, "deleted": False}
