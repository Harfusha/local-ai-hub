"""Sign locally approved recipe records. Imported signers require explicit trust."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import stat

from .process_utils import atomic_write_file


def _canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _dpapi(raw: bytes, *, decrypt: bool) -> bytes:
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source, target = Blob(len(raw), buffer), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise OSError("recipe_signing_dpapi_failed")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel.LocalFree(target.data)


def _directory(state: Path, *, create: bool) -> Path:
    directory = state / "recipe-signing"
    if not state.is_absolute() or state.resolve() != state or directory.resolve() != directory:
        raise ValueError("recipe_signing_path_invalid")
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.exists() and os.name != "nt":
        info = directory.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("recipe_signing_permissions_invalid")
    return directory


def _key(state: Path, *, create: bool):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory = _directory(state, create=create)
    path = directory / "signer.key"
    if path.is_symlink():
        raise ValueError("recipe_signing_path_invalid")
    if create and not path.exists():
        key = Ed25519PrivateKey.generate()
        raw = key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
        raw = _dpapi(raw, decrypt=False) if os.name == "nt" else raw
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
    if not path.is_file() or path.stat().st_size > 8192:
        raise ValueError("recipe_signing_key_unavailable")
    if os.name != "nt":
        info = path.stat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("recipe_signing_permissions_invalid")
    raw = path.read_bytes()
    raw = _dpapi(raw, decrypt=True) if os.name == "nt" else raw
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign_recipe_record(state: Path, record: dict) -> None:
    from cryptography.hazmat.primitives import serialization

    version = record.get("version")
    if (type(version) is not str or len(version) != 64 or any(c not in "0123456789abcdef" for c in version)
            or hashlib.sha256(_canonical({k: v for k, v in record.items() if k != "version"})).hexdigest() != version):
        raise ValueError("recipe_signing_record_invalid")
    key = _key(state, create=True)
    public = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    envelope = {"schema": "hub-recipe-signature/1", "version": version,
                "public_key": base64.b64encode(public).decode(),
                "signature": base64.b64encode(key.sign(_canonical(record))).decode()}
    directory = _directory(state, create=True) / "receipts"
    if directory.resolve() != directory:
        raise ValueError("recipe_signing_path_invalid")
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / (version + ".json")
    if target.is_symlink():
        raise ValueError("recipe_signing_path_invalid")
    atomic_write_file(target, _canonical(envelope).decode())


def _verify_envelope(record: dict, envelope: dict, trusted_keys: set[str]) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        version = record["version"]
        if (type(version) is not str or len(version) != 64 or any(c not in "0123456789abcdef" for c in version)
                or hashlib.sha256(_canonical({k: v for k, v in record.items() if k != "version"})).hexdigest() != version
                or envelope.get("schema") != "hub-recipe-signature/1" or envelope.get("version") != version):
            return False
        public = base64.b64decode(envelope["public_key"], validate=True)
        if base64.b64encode(public).decode() not in trusted_keys:
            return False
        Ed25519PublicKey.from_public_bytes(public).verify(
            base64.b64decode(envelope["signature"], validate=True), _canonical(record))
        return True
    except (ValueError, KeyError, TypeError, AttributeError, InvalidSignature):
        return False


def verify_recipe_record(state: Path, record: dict, *, trusted_public_keys: tuple[str, ...] = ()) -> bool:
    from cryptography.hazmat.primitives import serialization

    try:
        version = record["version"]
        if type(version) is not str or len(version) != 64 or any(c not in "0123456789abcdef" for c in version):
            return False
        path = _directory(state, create=False) / "receipts" / (version + ".json")
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 4096:
            return False
        envelope = json.loads(path.read_bytes())
        from .recipe_release_catalog import effective_recipe_keys
        trusted = set(effective_recipe_keys(trusted_public_keys))
        try:
            local = _key(state, create=False).public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            trusted.add(base64.b64encode(local).decode())
        except (OSError, ValueError):
            pass
        return _verify_envelope(record, envelope, trusted)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def export_signed_recipe(state: Path, version: str, *, trusted_public_keys: tuple[str, ...] = ()) -> dict:
    from .recipe_candidate_store import RecipeCandidateStore

    records = [row for row in RecipeCandidateStore(state).list_versions() if row["version"] == version]
    if len(records) != 1 or not verify_recipe_record(state, records[0], trusted_public_keys=trusted_public_keys):
        raise ValueError("recipe_signed_version_unavailable")
    envelope = json.loads((_directory(state, create=False) / "receipts" / (version + ".json")).read_bytes())
    return {"schema": "hub-signed-recipe-bundle/1", "record": records[0], "signature": envelope}


def validate_signed_recipe_bundle(bundle: dict, *, trusted_public_keys: tuple[str, ...]) -> dict:
    """Validate a portable record without writing local state."""
    if (type(bundle) is not dict or set(bundle) != {"schema", "record", "signature"}
            or bundle["schema"] != "hub-signed-recipe-bundle/1"
            or type(bundle["record"]) is not dict or type(bundle["signature"]) is not dict):
        raise ValueError("recipe_signed_bundle_invalid")
    from .recipe_release_catalog import effective_recipe_keys

    record, envelope = bundle["record"], bundle["signature"]
    review = record.get("qualification_review")
    if (not _verify_envelope(record, envelope, set(effective_recipe_keys(trusted_public_keys)))
            or record.get("schema_version") != 1 or record.get("qualification_status") != "qualified"
            or not isinstance(record.get("candidate_id"), str) or not record["candidate_id"]
            or not isinstance(review, dict) or review.get("activation_authorized") is not False
            or review.get("review_sha256") != hashlib.sha256(_canonical(
                {k: v for k, v in review.items() if k != "review_sha256"})).hexdigest()):
        raise ValueError("recipe_signed_bundle_untrusted")
    evidence = record.get("benchmark_evidence")
    if not isinstance(evidence, list) or not evidence or any(not isinstance(row, dict) for row in evidence):
        raise ValueError("recipe_signed_bundle_evidence_invalid")
    receipts = sorted(row.get("receipt_sha256", "") for row in evidence)
    if review.get("schema") == "hub-nomic-recipe-review/1":
        valid = review.get("status") == "eligible_for_review" and receipts == review.get("observation_sha256")
    elif review.get("schema") == "hub-recipe-qualification-review/1":
        from .recipe_qualification_gate import valid_portable_requirements
        valid = (review.get("status") == "promotion_ready" and receipts == review.get("candidate_receipt_sha256")
                 and all(row.get("experiment_id") == review.get("candidate_experiment_id") for row in evidence)
                 and valid_portable_requirements(review.get("portable_requirements")))
    else:
        valid = False
    if not valid:
        raise ValueError("recipe_signed_bundle_evidence_invalid")
    return record


def bundled_signed_recipes(*, trusted_public_keys: tuple[str, ...], directory=None) -> list[dict]:
    """Read bounded, explicitly trusted release bundles from installed package data."""
    from .recipe_release_catalog import effective_recipe_keys

    trusted_public_keys = effective_recipe_keys(trusted_public_keys)
    if not trusted_public_keys:
        return []
    if directory is None:
        from importlib.resources import files
        directory = files("local_ai_hub").joinpath("data", "qualified_recipes")
    if not directory.is_dir():
        return []
    from itertools import islice
    entries = list(islice(directory.iterdir(), 65))
    if len(entries) > 64:
        raise ValueError("recipe_bundle_catalog_too_large")
    bundles = []
    for entry in sorted(entries, key=lambda item: item.name):
        if not entry.is_file() or not entry.name.endswith(".json"):
            continue
        with entry.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("recipe_bundle_catalog_entry_too_large")
        bundle = json.loads(raw)
        record = validate_signed_recipe_bundle(bundle, trusted_public_keys=trusted_public_keys)
        if entry.name != record["version"] + ".json":
            raise ValueError("recipe_bundle_catalog_name_mismatch")
        bundles.append(bundle)
    return bundles


def import_signed_recipe(state: Path, bundle: dict, *, trusted_public_keys: tuple[str, ...]) -> dict:
    """Import a trusted portable record without installing or activating anything."""
    from .recipe_candidate_store import RecipeCandidateStore

    record = validate_signed_recipe_bundle(bundle, trusted_public_keys=trusted_public_keys)
    envelope = bundle["signature"]
    version = record["version"]
    store = RecipeCandidateStore(state)
    target_dir = state / "recipe-candidates" / hashlib.sha256(record["candidate_id"].encode()).hexdigest()
    target = target_dir / (version + ".json")
    store._prepare_target(target_dir, target)
    directory = _directory(state, create=True) / "receipts"
    if directory.resolve() != directory:
        raise ValueError("recipe_signing_path_invalid")
    directory.mkdir(mode=0o700, exist_ok=True)
    signature_path = directory / (version + ".json")
    if signature_path.is_symlink() or target.is_symlink():
        raise ValueError("recipe_signing_path_invalid")
    if target.exists() and store._read_record(target) != record:
        raise ValueError("recipe_candidate_version_collision")
    atomic_write_file(signature_path, _canonical(envelope))
    if not target.exists():
        atomic_write_file(target, _canonical(record))
    return {"version": version, "candidate_id": record["candidate_id"], "activation_authorized": False}
