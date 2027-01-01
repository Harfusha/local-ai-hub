"""Portable, path-free identity for reviewed teacher evidence."""
import re
from collections.abc import Mapping

_HASH = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = ("teacher_model", "teacher_revision", "gold_sha256", "policy_sha256",
           "evaluation_sha256", "review_sha256")
_SCHEMA = "teacher-evidence-identity-v1"


def _label(value):
    return (type(value) is str and 0 < len(value) <= 256 and value == value.strip()
            and not value.startswith("/") and "\\" not in value
            and not re.match(r"^[A-Za-z]:/", value)
            and all(part not in (".", "..") for part in value.split("/"))
            and not any(ord(char) < 32 for char in value))


def validate_teacher_evidence_identity(identity, data_class):
    """Validate a receipt identity without consulting local files or granting approval."""
    if data_class == "synthetic-fixture":
        if identity is not None:
            raise ValueError("synthetic evidence must not carry a reviewed identity")
        return None
    if data_class != "operator-reviewed-local":
        raise ValueError("explicit teacher evidence data class required")
    if (not isinstance(identity, Mapping) or set(identity) != {"schema", *_FIELDS}
            or identity["schema"] != _SCHEMA or any(not _label(identity[key]) for key in _FIELDS[:2])
            or any(type(identity[key]) is not str or not _HASH.fullmatch(identity[key]) for key in _FIELDS[2:])):
        raise ValueError("invalid teacher evidence identity")
    return {key: identity[key] for key in ("schema", *_FIELDS)}


def teacher_evidence_identity(teacher_quality, data_class):
    """Call only after the pinned local teacher review gate has succeeded."""
    if data_class == "synthetic-fixture":
        return None
    if not isinstance(teacher_quality, Mapping) or any(key not in teacher_quality for key in _FIELDS):
        raise ValueError("reviewed teacher evidence identity required")
    identity = {"schema": _SCHEMA, **{key: teacher_quality[key] for key in _FIELDS}}
    return validate_teacher_evidence_identity(identity, data_class)
