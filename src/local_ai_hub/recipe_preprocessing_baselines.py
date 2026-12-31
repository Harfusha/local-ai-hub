"""Locally signed, non-qualifying baseline observations for reuse."""
from __future__ import annotations

import base64
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from .recipe_qualification_signatures import _key

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = object()


def _raw(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _digest(value: Any) -> str:
    return hashlib.sha256(_raw(value)).hexdigest()


@dataclass(frozen=True)
class VerifiedBaseline:
    rows: list[dict]
    experiment_id: str
    identity: dict
    dataset_sha256: str
    output_schema_sha256: str
    _token: object


def _directory(state: Path, *, create: bool) -> Path:
    directory = state / "recipe-preprocessing-baselines"
    if not state.is_absolute() or state.resolve() != state or directory.resolve() != directory:
        raise ValueError("recipe_baseline_path_invalid")
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    return directory


def _path(state: Path, experiment_id: str, hardware_sha256: str, *, create: bool) -> Path:
    if any(type(x) is not str or not _SHA.fullmatch(x) for x in (experiment_id, hardware_sha256)):
        raise ValueError("recipe_baseline_identity_invalid")
    return _directory(state, create=create) / (_digest([experiment_id, hardware_sha256]) + ".json")


def load_preprocessing_baseline(
    state: Path, *, experiment_id: str, identity: dict, cases: list, output_schema: dict,
) -> VerifiedBaseline | None:
    """Return only a locally signed observation for the exact workload and host."""
    from cryptography.exceptions import InvalidSignature

    path = _path(state, experiment_id, identity["hardware_sha256"], create=False)
    if not path.exists():
        return None
    if path.is_symlink() or path.resolve() != path or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("recipe_baseline_file_invalid")
    try:
        from .preprocessing_paired_benchmark import _strict_json
        envelope = _strict_json(path.read_text(encoding="utf-8"))
        body = envelope["body"]
        if (set(envelope) != {"body", "signature"} or set(body) !=
                {"schema", "experiment_id", "identity", "dataset_sha256", "output_schema_sha256", "rows"}
                or body["schema"] != "hub-preprocessing-baseline/1"
                or body["experiment_id"] != experiment_id or body["identity"] != identity
                or body["dataset_sha256"] != _digest(cases)
                or body["output_schema_sha256"] != _digest(output_schema)):
            raise ValueError("recipe_baseline_binding_mismatch")
        key = _key(state, create=False)
        key.public_key().verify(base64.b64decode(envelope["signature"], validate=True), _raw(body))
        rows = body["rows"]
        if type(rows) is not list or len(rows) != len(cases):
            raise ValueError("recipe_baseline_rows_invalid")
        for row, case in zip(rows, cases):
            prompt = {k: case[k] for k in ("id", "language", "messages", "phase")}
            if (type(row) is not dict or row.get("id") != case["id"]
                    or row.get("language") != case["language"] or row.get("phase") != case["phase"]
                    or row.get("input_sha256") != _digest(prompt)
                    or row.get("complete") is not True or row.get("schema_pass") is not True
                    or row.get("exact_match") is not True
                    or row.get("required_fact_count") != len(case["evidence"])
                    or row.get("required_fact_hits") != len(case["evidence"])):
                raise ValueError("recipe_baseline_rows_invalid")
        return VerifiedBaseline(deepcopy(rows), experiment_id, deepcopy(identity), body["dataset_sha256"],
                                body["output_schema_sha256"], _TOKEN)
    except (OSError, KeyError, TypeError, InvalidSignature, ValueError) as exc:
        raise ValueError("recipe_baseline_verification_failed") from exc


def save_preprocessing_baseline(state: Path, *, experiment_id: str, evaluation: dict) -> bool:
    """Save only a complete exact baseline after the owner confirmed cleanup."""
    rows = evaluation["cases"]["baseline"]
    identity = evaluation["identities"]["baseline"]
    if not rows or not all(r["complete"] and r["schema_pass"] and r["exact_match"] for r in rows):
        raise ValueError("recipe_baseline_quality_invalid")
    path = _path(state, experiment_id, identity["hardware_sha256"], create=True)
    body = {"schema": "hub-preprocessing-baseline/1", "experiment_id": experiment_id,
            "identity": identity, "dataset_sha256": evaluation["dataset_sha256"],
            "output_schema_sha256": evaluation["output_schema_sha256"], "rows": rows}
    key = _key(state, create=True)
    raw = _raw({"body": body, "signature": base64.b64encode(key.sign(_raw(body))).decode()})
    if len(raw) > 2_000_000:
        raise ValueError("recipe_baseline_size_invalid")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return True


def verified_baseline_rows(value: Any, *, identity: dict, dataset_sha256: str, schema_sha256: str) -> list:
    if (not isinstance(value, VerifiedBaseline) or value._token is not _TOKEN or value.identity != identity
            or value.dataset_sha256 != dataset_sha256 or value.output_schema_sha256 != schema_sha256):
        raise ValueError("recipe_baseline_binding_mismatch")
    return deepcopy(value.rows)
