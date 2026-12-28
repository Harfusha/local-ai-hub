"""Bounded, inspectable products over existing artifact and cache owners.

Products describe completed local scopes. Their validation is supplied by the
existing producer; neither a cached leaf nor an execution identity
establishes semantic truth, a verification receipt, or completion of a whole goal.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import sqlite3
from typing import Any

from .model_capability_matrix import execution_identity
from .monotonic_deadline import current_deadline
from .source_slice import MAX_SOURCE_BYTES, MAX_SOURCE_LINES, read_source_document, slice_source_document

_SCHEMA = 1
_ARTIFACT_KIND = "task_product_v1"
_MAX_SOURCES = 64
_MAX_DEPENDENCIES = 16
_MAX_PRODUCT_BYTES = 262_144
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_UNRESOLVED_FLAGS = (
    "in_progress", "outcome_unknown", "cleanup_unconfirmed", "_lah_partial_response",
    "cancelled", "timed_out", "preempted",
)


class _ProductError(ValueError):
    def __init__(self, code: str, message: str, *, state: str = "rejected") -> None:
        self.code, self.state = code, state
        super().__init__(message)


def _rejected(error: _ProductError) -> dict[str, Any]:
    return {"success": False, "complete": False, "goal_complete": False, "reusable": False,
            "state": error.state, "error_code": error.code, "error": str(error),
            "terminal": True, "retryable": False, "unresolved": [{"reason": error.code}]}


def _text(value: Any, name: str, limit: int = 512) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or "\0" in value:
        raise _ProductError("invalid_product_contract", f"{name} must be a bounded nonempty string")
    try:
        value.encode("utf-8")
    except UnicodeError as error:
        raise _ProductError("invalid_product_contract", f"{name} must be valid UTF-8 text") from error
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _bounded_copy(value: Any, max_bytes: int) -> Any:
    nodes, text_bytes = 0, 0

    def visit(item: Any, depth: int) -> None:
        nonlocal nodes, text_bytes
        nodes += 1
        if nodes > 8192 or depth > 16:
            raise _ProductError("product_limit", "product structure exceeds its bounded contract")
        if item is None or type(item) is bool:
            return
        if type(item) is int and item.bit_length() <= 63:
            return
        if type(item) is float and math.isfinite(item):
            return
        if isinstance(item, str):
            try:
                text_bytes += len(item.encode("utf-8"))
            except UnicodeError as error:
                raise _ProductError("invalid_product_output", "product text must be valid UTF-8") from error
            if text_bytes > max_bytes:
                raise _ProductError("product_limit", "product text exceeds its byte bound")
            return
        if isinstance(item, (list, tuple)) and len(item) <= 4096:
            for child in item:
                visit(child, depth + 1)
            return
        if isinstance(item, Mapping) and len(item) <= 1024 and all(isinstance(key, str) for key in item):
            for key, child in item.items():
                visit(key, depth + 1)
                visit(child, depth + 1)
            return
        raise _ProductError("invalid_product_output", "product values must be finite bounded JSON")

    visit(value, 0)
    serialized = _canonical(value)
    if len(serialized.encode("utf-8")) > max_bytes:
        raise _ProductError("product_limit", "serialized product exceeds its byte bound")
    return json.loads(serialized)


def _relative_path(value: Any) -> str:
    path = _text(value, "source path", 4096).replace("\\", "/")
    if (path.startswith("/") or PureWindowsPath(path).drive or ":" in path
            or any(part in {"", ".", ".."} for part in path.split("/"))
            or any(ord(char) < 32 or ord(char) == 127 for char in path)):
        raise _ProductError("source_scope_rejected", "source paths must be literal repository-relative paths")
    return path


def _source(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or value.get("stale") is True or value.get("source_verified") is False:
        raise _ProductError("source_identity_unavailable", "current source identity is required", state="partial")
    digest = value.get("source_hash", value.get("file_sha256", value.get("content_hash", value.get("sha256"))))
    if not isinstance(digest, str) or _HASH.fullmatch(digest) is None:
        raise _ProductError("invalid_source_hash", "source_hash must be a full SHA-256 digest")
    aliases = ("source_hash", "file_sha256", "content_hash", "sha256")
    if any(value[key] != digest for key in aliases if key in value):
        raise _ProductError("conflicting_source_hash", "source digest aliases disagree")
    if "source_id" in value:
        if "root" in value or "path" in value:
            raise _ProductError("source_scope_rejected", "memory and filesystem source identities cannot be mixed")
        result: dict[str, Any] = {"source_id": _text(value["source_id"], "source_id"), "source_hash": digest}
    else:
        root = _text(value.get("root"), "source root", 4096)
        if not Path(root).is_absolute():
            raise _ProductError("source_scope_rejected", "source root must be absolute")
        try:
            root = str(Path(root).resolve(strict=False))
        except (OSError, RuntimeError, ValueError) as error:
            raise _ProductError("source_scope_rejected", "source root is unavailable") from error
        result = {"root": root, "path": _relative_path(value.get("path")), "source_hash": digest}
    if "evidence_id" in value:
        result["evidence_id"] = _text(value["evidence_id"], "evidence_id", 128)
    for canonical, alternative in (("start_line", "line_start"), ("end_line", "line_end")):
        number = value.get(canonical, value.get(alternative))
        if number is not None:
            if type(number) is not int or not 0 <= number <= 2**31:
                raise _ProductError("invalid_source_range", "source line bounds must be nonnegative integers")
            result[canonical] = number
    if "start_line" in result and result["start_line"] < 1:
        raise _ProductError("invalid_source_range", "source start_line must be positive")
    if (result.get("end_line", result.get("start_line", 1)) < result.get("start_line", 1)
            and not (result.get("start_line") == 1 and result.get("end_line") == 0)):
        raise _ProductError("invalid_source_range", "source line range is reversed")
    if "text" in value or "raw" in value:
        text = value.get("text", value.get("raw"))
        if not isinstance(text, str):
            raise _ProductError("invalid_source_text", "source text must remain a string")
        try:
            raw = text.encode("utf-8")
        except UnicodeError as error:
            raise _ProductError("invalid_source_text", "source text must be valid UTF-8") from error
        if len(raw) > _MAX_PRODUCT_BYTES:
            raise _ProductError("product_limit", "source text exceeds its byte bound")
        if "source_id" in result and hashlib.sha256(raw).hexdigest() != digest:
            raise _ProductError("source_hash_mismatch", "memory source text does not match its digest")
        result["text"] = text
    return result


def _sources(values: Any) -> list[dict[str, Any]]:
    if not isinstance(values, (list, tuple)) or len(values) > _MAX_SOURCES:
        raise _ProductError("source_limit", f"products accept at most {_MAX_SOURCES} explicit sources")
    sources = [_source(value) for value in values]
    return sorted(sources, key=_canonical)


def _source_hashes(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    identities: dict[str, dict[str, Any]] = {}
    for source in sources:
        identity = {key: source[key] for key in ("root", "path", "source_id", "source_hash") if key in source}
        key = _canonical({name: value for name, value in identity.items() if name != "source_hash"})
        if key in identities and identities[key] != identity:
            raise _ProductError("conflicting_source_hash", "one source has conflicting current revisions")
        identities[key] = identity
    if len(identities) > _MAX_SOURCES:
        raise _ProductError("source_limit", "dependency sources exceed the product source bound")
    return [identities[key] for key in sorted(identities)]


def _assert_live(required: list[dict[str, Any]], supplied: list[dict[str, Any]]) -> None:
    current = {_canonical(source): source for source in _source_hashes(supplied)}
    if any(_canonical(source) not in current for source in required):
        raise _ProductError("source_identity_changed", "required live source identities are missing or changed", state="partial")


def _semantic(value: Any) -> dict[str, Any]:
    exact = execution_identity(value) if isinstance(value, Mapping) else None
    if exact is None:
        raise _ProductError("semantic_identity_unavailable", "semantic products require an exact execution identity")
    return {**exact,
            **{key: _text(value[key], key) for key in ("model", "host_id", "device", "runtime_version") if key in value}}


def _reference(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or type(value.get("schema_version")) is not int or value["schema_version"] != _SCHEMA:
        raise _ProductError("invalid_product_reference", "product reference schema is invalid")
    patterns = {"product_id": r"tp_[0-9a-f]{64}", "cache_key": r"task-product:v1:[0-9a-f]{64}",
                "artifact_id": r"art_[0-9a-f]{24}"}
    if any(not isinstance(value.get(key), str) or re.fullmatch(pattern, value[key]) is None
           for key, pattern in patterns.items()):
        raise _ProductError("invalid_product_reference", "product reference identity is invalid")
    return {"schema_version": _SCHEMA, **{key: value[key] for key in patterns}}


def _dependencies(values: Any) -> list[dict[str, Any]]:
    if not isinstance(values, (list, tuple)) or len(values) > _MAX_DEPENDENCIES:
        raise _ProductError("dependency_limit", f"products accept at most {_MAX_DEPENDENCIES} explicit dependencies")
    references = [_reference(value) for value in values]
    if len({value["cache_key"] for value in references}) != len(references):
        raise _ProductError("conflicting_dependency", "a product dependency slot cannot occur twice")
    return sorted(references, key=lambda value: value["cache_key"])


def _dependency_semantics(reference: Mapping[str, Any], product: Mapping[str, Any], supplied: Any) -> None:
    if product["identity"]["kind"] != "semantic":
        return
    if (not isinstance(supplied, Mapping) or len(supplied) > 64
            or reference["product_id"] not in supplied):
        raise _ProductError("dependency_identity_unavailable", "current semantic dependency identity is required", state="partial")
    if _semantic(supplied[reference["product_id"]]) != product["identity"]["semantic_identity"]:
        raise _ProductError("dependency_identity_changed", "semantic dependency execution identity changed", state="partial")


def _unresolved_output(value: Any) -> bool:
    """Inspect an already bounded JSON product without hiding a nested recovery result."""
    if isinstance(value, Mapping):
        if (any(value.get(key) for key in _UNRESOLVED_FLAGS)
                or value.get("terminal") is False or value.get("final_response_produced") is False):
            return True
        return any(_unresolved_output(child) for child in value.values())
    return isinstance(value, list) and any(_unresolved_output(child) for child in value)


class TaskProductStore:
    def __init__(self, artifacts: Any, cache: Any, *, max_product_bytes: int = 131_072) -> None:
        if type(max_product_bytes) is not int or not 1024 <= max_product_bytes <= _MAX_PRODUCT_BYTES:
            raise ValueError("max_product_bytes must be between 1024 and 262144")
        self.artifacts, self.cache, self.max_product_bytes = artifacts, cache, max_product_bytes

    @staticmethod
    def _identity(*, purpose: str, contract: str, output_type: str, sources: list[dict[str, Any]], kind: str, semantic_identity: Any, dependencies: list[dict[str, Any]]) -> dict[str, Any]:
        if kind not in ("exact", "semantic") or output_type not in ("object", "array", "text"):
            raise _ProductError("invalid_product_contract", "product kind or output type is unsupported")
        return {"schema_version": _SCHEMA, "purpose": _text(purpose, "purpose", 256),
                "contract": _text(contract, "contract", 256), "output_type": output_type, "kind": kind,
                "sources": [{**{key: value for key, value in source.items() if key != "text"},
                             **({"text_hash": hashlib.sha256(source["text"].encode()).hexdigest()} if "text" in source else {})}
                            for source in sources],
                "semantic_identity": _semantic(semantic_identity) if kind == "semantic" else None,
                "dependencies": dependencies}

    def _read(self, reference: dict[str, Any]) -> dict[str, Any]:
        deadline = current_deadline()
        if deadline is not None and deadline.is_expired:
            raise _ProductError("product_deadline_exceeded", "product lookup exceeded the request deadline", state="partial")
        current = self.cache.get(reference["cache_key"])
        if not isinstance(current, Mapping) or dict(current) != reference:
            raise _ProductError("product_identity_changed", "product is missing, superseded or uncached", state="partial")
        pieces, offset, total = [], 0, None
        while offset <= self.max_product_bytes:
            page = self.artifacts.get(reference["artifact_id"], offset=offset, max_chars=50_000)
            if (not isinstance(page, Mapping) or page.get("success") is not True
                    or page.get("kind") != _ARTIFACT_KIND or not isinstance(page.get("text"), str)
                    or type(page.get("total_chars")) is not int or not 0 <= page["total_chars"] <= self.max_product_bytes
                    or (total is not None and total != page["total_chars"])):
                raise _ProductError("product_artifact_unavailable", "complete product artifact is unavailable", state="partial")
            total = page["total_chars"]
            pieces.append(page["text"])
            offset += len(page["text"])
            if page.get("next_offset") is None:
                break
            if page["next_offset"] != offset or not page["text"]:
                raise _ProductError("product_artifact_invalid", "product artifact paging identity changed")
        text = "".join(pieces)
        if offset != total or len(text.encode("utf-8")) > self.max_product_bytes:
            raise _ProductError("product_limit", "product artifact exceeds its bounded contract")
        try:
            product = _bounded_copy(json.loads(text), self.max_product_bytes)
            if not isinstance(product, dict):
                raise ValueError("product must be an object")
            valid = (product.get("schema_version") == _SCHEMA
                     and reference["product_id"] == "tp_" + _digest(product)
                     and reference["cache_key"] == "task-product:v1:" + _digest(product["identity"]))
        except (KeyError, TypeError, ValueError) as error:
            raise _ProductError("product_artifact_invalid", "product artifact is not its referenced content") from error
        if not valid:
            raise _ProductError("product_artifact_invalid", "product artifact is not its referenced content")
        return product

    def _read_dependency(self, reference: dict[str, Any], identities: Any, checked: dict[str, dict[str, Any] | None], depth: int = 0) -> dict[str, Any]:
        product_id = reference["product_id"]
        if product_id in checked:
            cached = checked[product_id]
            if cached is None:
                raise _ProductError("dependency_cycle", "cyclic product dependency is unavailable")
            return cached
        if len(checked) >= 64 or depth >= 8:
            raise _ProductError("dependency_limit", "declared dependency chain exceeds its bounded scope")
        product = self._read(reference)
        _dependency_semantics(reference, product, identities)
        if product["validation"] != "validated" or product["unresolved"]:
            raise _ProductError("dependency_unresolved", "a product dependency is unresolved", state="partial")
        checked[product_id] = None
        for child in _dependencies(product["identity"]["dependencies"]):
            self._read_dependency(child, identities, checked, depth + 1)
        checked[product_id] = product
        return product

    @staticmethod
    def _result(product: dict[str, Any], reference: dict[str, Any], *, reused: bool) -> dict[str, Any]:
        validated = product["validation"] == "validated" and not product["unresolved"]
        return {"success": validated, "complete": validated, "goal_complete": False, "reusable": validated,
                "state": "complete" if validated else product["validation"], "reused": reused,
                "reference": reference, "artifact_id": reference["artifact_id"],
                "source_hashes": product["source_hashes"], "sources": product["sources"],
                "semantic_identity": product["identity"]["semantic_identity"],
                "output": product["output"], "validation": product["validation"],
                "unresolved": product["unresolved"], "dependencies": product["identity"]["dependencies"]}

    def publish(self, *, purpose: str, contract: str, output_type: str, output: Any, sources: Any,
                kind: str = "exact", semantic_identity: Any = None, dependencies: Any = (),
                validation: str = "validated", unresolved: Any = (), live_sources: Any = None,
                dependency_semantic_identities: Any = None) -> dict[str, Any]:
        try:
            normalized, references = _sources(sources), _dependencies(dependencies)
            if not normalized and not references:
                raise _ProductError("unscoped_product", "a product requires explicit source or dependency identities")
            if validation not in ("validated", "partial", "rejected"):
                raise _ProductError("invalid_product_validation", "product validation state is unsupported")
            expected_type = {"object": dict, "array": list, "text": str}.get(output_type)
            if expected_type is None or not isinstance(output, expected_type):
                raise _ProductError("invalid_product_output", "output does not match its declared type")
            if not isinstance(unresolved, (list, tuple)) or len(unresolved) > 64:
                raise _ProductError("invalid_product_validation", "unresolved scope must be a bounded list")
            missing = _bounded_copy(list(unresolved), self.max_product_bytes)
            output = _bounded_copy(output, self.max_product_bytes)
            if _unresolved_output(output):
                missing.append({"reason": "execution_unresolved"})
            if missing and validation == "validated":
                validation = "partial"
            required_sources = list(normalized)
            checked: dict[str, dict[str, Any] | None] = {}
            for reference in references:
                dependency = self._read_dependency(reference, dependency_semantic_identities, checked)
                required_sources.extend(dependency["source_hashes"])
            required = _source_hashes(required_sources)
            _assert_live(required, normalized if live_sources is None else _sources(live_sources))
            identity = self._identity(purpose=purpose, contract=contract, output_type=output_type, sources=normalized,
                                      kind=kind, semantic_identity=semantic_identity, dependencies=references)
            product = _bounded_copy({"schema_version": _SCHEMA, "identity": identity, "sources": normalized,
                                     "source_hashes": required, "output": {"type": output_type, "value": output},
                                     "validation": validation, "unresolved": missing, "goal_complete": False},
                                    self.max_product_bytes)
            artifact_id = self.artifacts.put(_canonical(product), kind=_ARTIFACT_KIND)
            reference = _reference({"schema_version": _SCHEMA, "artifact_id": artifact_id,
                                    "product_id": "tp_" + _digest(product),
                                    "cache_key": "task-product:v1:" + _digest(identity)})
            if validation == "validated" and not missing:
                self.cache.set(reference["cache_key"], dict(reference))
            return self._result(product, reference, reused=False)
        except _ProductError as error:
            return _rejected(error)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
            return _rejected(_ProductError("product_store_unavailable", f"product storage unavailable: {type(error).__name__}", state="partial"))

    def reuse(self, reference: Any, *, live_sources: Any, semantic_identity: Any = None,
              dependencies: Any = (), dependency_semantic_identities: Any = None) -> dict[str, Any]:
        try:
            reference = _reference(reference)
            product = self._read(reference)
            _assert_live(product["source_hashes"], _sources(live_sources))
            identity = product["identity"]
            if identity["kind"] == "semantic" and _semantic(semantic_identity) != identity["semantic_identity"]:
                raise _ProductError("semantic_identity_changed", "model, prompt or execution settings changed", state="partial")
            references = _dependencies(dependencies)
            if references != identity["dependencies"]:
                raise _ProductError("dependency_identity_changed", "current product dependencies differ", state="partial")
            checked: dict[str, dict[str, Any] | None] = {}
            for dependency in references:
                self._read_dependency(dependency, dependency_semantic_identities, checked)
            return self._result(product, reference, reused=True)
        except _ProductError as error:
            return _rejected(error)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
            return _rejected(_ProductError("product_store_unavailable", f"product storage unavailable: {type(error).__name__}", state="partial"))

    def lookup(self, *, purpose: str, contract: str, output_type: str, sources: Any, kind: str = "exact",
               semantic_identity: Any = None, dependencies: Any = (), live_sources: Any = None,
               dependency_semantic_identities: Any = None) -> dict[str, Any]:
        try:
            normalized, references = _sources(sources), _dependencies(dependencies)
            identity = self._identity(purpose=purpose, contract=contract, output_type=output_type, sources=normalized,
                                      kind=kind, semantic_identity=semantic_identity, dependencies=references)
            reference = self.cache.get("task-product:v1:" + _digest(identity))
            if reference is None:
                return _rejected(_ProductError("product_not_found", "no current exact product matches this scope", state="partial"))
            return self.reuse(reference, live_sources=normalized if live_sources is None else live_sources,
                              semantic_identity=semantic_identity, dependencies=references,
                              dependency_semantic_identities=dependency_semantic_identities)
        except _ProductError as error:
            return _rejected(error)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
            return _rejected(_ProductError("product_store_unavailable", f"product storage unavailable: {type(error).__name__}", state="partial"))



def publish_named_source_products(named: Mapping[str, Any], store: TaskProductStore | None) -> list[dict[str, Any]]:
    """Publish source copies only when the caller explicitly requests products."""
    products: list[dict[str, Any]] = []
    for source in named.get("sources", []):
        product: dict[str, Any]
        if store is None:
            product = {"error_code": "product_store_unavailable", "state": "partial"}
        else:
            contract = {"purpose": source["gap_name"], "contract": "named-source-gap-v1",
                        "output_type": "text", "sources": [source]}
            product = store.lookup(**contract)
            if product.get("reusable") is not True:
                product = store.publish(**contract, output=source["text"],
                                        validation="validated" if source["complete"] else "partial",
                                        unresolved=[] if source["complete"] else ["requested range incomplete"])
        entry: dict[str, Any] = {"name": source["gap_name"], "path": source["path"],
                 "complete": product.get("complete", False), "goal_complete": False}
        if product.get("reference"):
            entry.update(reference=product["reference"], reused=product.get("reused", False))
        else:
            entry.update(error_code=product.get("error_code", "product_publication_failed"),
                         state=product.get("state", "partial"))
        products.append(entry)
    return products


def normalize_named_gaps(gaps: Any, *, max_count: int = 8) -> list[dict[str, Any]]:
    """Validate the exact read contract without resolving paths or reading files."""
    if type(max_count) is not int or not 1 <= max_count <= 16:
        raise _ProductError("gap_limit", "named gap count must be between 1 and 16")
    if not isinstance(gaps, (list, tuple)) or not 1 <= len(gaps) <= max_count:
        raise _ProductError("gap_limit", "provide a bounded nonempty list of named gaps")
    normalized = []
    for gap in gaps:
        if not isinstance(gap, Mapping) or set(gap) - {"name", "path", "start_line", "end_line", "expected_file_sha256"}:
            raise _ProductError("invalid_named_gap", "named gap fields are unsupported")
        name, path = _text(gap.get("name"), "gap name", 256), _relative_path(gap.get("path"))
        if any(char in path for char in "*?[]{}"):
            raise _ProductError("source_scope_rejected", "named gaps require literal paths without globs")
        start = gap.get("start_line", 1)
        if type(start) is not int or start < 1:
            raise _ProductError("invalid_named_gap", "named gap start_line is invalid")
        end = gap.get("end_line", start + 79)
        if type(end) is not int or not start <= end <= 2**31 or end - start >= MAX_SOURCE_LINES:
            raise _ProductError("invalid_named_gap", "named gap line bounds are invalid")
        expected = gap.get("expected_file_sha256", "")
        if not isinstance(expected, str) or (expected and _HASH.fullmatch(expected) is None):
            raise _ProductError("invalid_named_gap", "expected_file_sha256 must be a full digest")
        normalized.append({"name": name, "path": path, "start_line": start, "end_line": end,
                           "expected_file_sha256": expected})
    if len({gap["name"] for gap in normalized}) != len(normalized):
        raise _ProductError("invalid_named_gap", "named gap names must be unique")
    return normalized


def lookup_named_gaps(repo_tools: Any, *, root: str, gaps: Any, evidence_store: Any = None,
                      max_count: int = 8, max_bytes: int = 32_768, cancel_event: Any = None) -> dict[str, Any]:
    """Read only explicitly named source ranges; missing scope never broadens it."""
    try:
        if type(max_bytes) is not int or not 1024 <= max_bytes <= _MAX_PRODUCT_BYTES:
            raise _ProductError("gap_limit", "named gap byte bound must be between 1024 and 262144")
        root_text = _text(root, "root", 4096)
        if not Path(root_text).is_absolute():
            raise _ProductError("source_scope_rejected", "named gap root must be absolute")
        normalized = normalize_named_gaps(gaps, max_count=max_count)
        base = repo_tools._root(root_text)
    except _ProductError as error:
        return {**_rejected(error), "products": [], "sources": [], "evidence": [], "context": ""}
    except (OSError, TypeError, ValueError, RuntimeError) as error:
        return {**_rejected(_ProductError("source_scope_rejected", f"named gap root unavailable: {type(error).__name__}")),
                "products": [], "sources": [], "evidence": [], "context": ""}

    result: dict[str, Any] = {"success": True, "complete": True, "goal_complete": False, "root": str(base),
                              "products": [], "sources": [], "evidence": [], "unresolved": [], "context": "",
                              "source_hashes": [], "state": "complete", "terminal": True, "retryable": False}
    reserved_failures = [{"name": gap["name"], "path": gap["path"],
                          "reason": "source_revision_changed_or_unavailable"} for gap in normalized]
    reserved_bytes = len(_canonical(reserved_failures).encode("utf-8")) + 32
    if len(_canonical(result).encode("utf-8")) + reserved_bytes > max_bytes:
        return {**_rejected(_ProductError("gap_output_byte_limit", "named gap metadata exceeds the output byte bound")),
                "products": [], "sources": [], "evidence": [], "context": ""}
    read_bytes = 0
    snapshots: dict[str, tuple[tuple[int, ...], dict[str, Any]]] = {}
    deadline = current_deadline()

    def file_identity(value: Any) -> tuple[int, ...]:
        return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
    for gap in normalized:
        def missing(reason: str) -> None:
            result["unresolved"].append({"name": gap["name"], "path": gap["path"], "reason": reason})

        if cancel_event is not None and cancel_event.is_set():
            missing("cancelled")
            continue
        if deadline is not None and deadline.is_expired:
            missing("request_deadline_exceeded")
            continue
        safe = repo_tools._resolve_inventory_path_safe_with_stat(base, base / gap["path"])
        if safe is None:
            missing("source_missing_or_unsafe")
            continue
        identity = file_identity(safe[2])
        size = safe[2].st_size
        cached = snapshots.get(gap["path"])
        if cached is not None and cached[0] != identity:
            missing("source_revision_changed_or_unavailable")
            continue
        if cached is None:
            if size < 0 or read_bytes + size > MAX_SOURCE_BYTES:
                missing("source_read_byte_limit")
                continue
            read_bytes += size
            document = read_source_document(str(base), gap["path"])
            current = repo_tools._resolve_inventory_path_safe_with_stat(base, base / gap["path"])
            if current is None or file_identity(current[2]) != identity:
                missing("source_revision_changed_or_unavailable")
                continue
            if document.get("success") is not True:
                missing("source_revision_changed_or_unavailable")
                continue
            snapshots[gap["path"]] = (identity, document)
        else:
            document = cached[1]
        expected = gap["expected_file_sha256"]
        if expected and document["file_sha256"] != expected:
            missing("source_revision_changed_or_unavailable")
            continue
        source = slice_source_document(document, line_start=gap["start_line"], requested_end=gap["end_line"],
                                       max_chars=min(50_000, max_bytes))
        if (not source.get("success") or source.get("relative_path") != gap["path"]
                or not repo_tools._inventory_path_safe(base, base / gap["path"])):
            missing("source_revision_changed_or_unavailable")
            continue
        if (cancel_event is not None and cancel_event.is_set()) or (deadline is not None and deadline.is_expired):
            missing("cancelled" if cancel_event is not None and cancel_event.is_set() else "request_deadline_exceeded")
            continue
        item = {"root": str(base), "path": gap["path"], "source_hash": source["file_sha256"],
                "file_sha256": source["file_sha256"], "start_line": source["line_start"], "end_line": source["line_end"],
                "text": source["text"], "gap_name": gap["name"], "complete": source["complete"]}
        if evidence_store is not None and item["text"] and read_bytes + 2 * size <= MAX_SOURCE_BYTES:
            # Existing evidence verification hashes the source and then reads its
            # range. Reserve both bounded passes instead of hiding extra reads.
            read_bytes += 2 * size
            try:
                evidence_id = evidence_store.put(str(base), item)
                existing = evidence_store.get(evidence_id, verify=True, root=str(base)) if evidence_id else {}
                if (existing.get("success") is True and existing.get("source_verified") is True
                        and existing.get("text") == item["text"] and existing.get("file_sha256") == item["source_hash"]):
                    item["evidence_id"] = evidence_id
            except (OSError, sqlite3.Error, TypeError, ValueError):
                pass
        if (cancel_event is not None and cancel_event.is_set()) or (deadline is not None and deadline.is_expired):
            missing("cancelled" if cancel_event is not None and cancel_event.is_set() else "request_deadline_exceeded")
            continue
        product = {"name": gap["name"], "kind": "exact", "purpose": gap["name"], "contract": "named-source-gap-v1",
                   "output_type": "text", "output": item["text"], "complete": item["complete"], "goal_complete": False}
        context = result["context"] + (("\n" if result["context"] else "")
                  + f"--- {item['path']}:{item['start_line']}-{item['end_line']} ---\n" + item["text"])
        trial = {**result, "products": [*result["products"], product], "sources": [*result["sources"], item],
                 "evidence": [*result["evidence"], item], "context": context,
                 "source_hashes": [*result["source_hashes"], {key: item[key] for key in ("root", "path", "source_hash")}]}
        if len(_canonical(trial).encode("utf-8")) + reserved_bytes > max_bytes:
            missing("gap_output_byte_limit")
            continue
        result = trial
        if not item["complete"]:
            missing("source_range_incomplete")
    result["success"] = result["complete"] = not result["unresolved"]
    result["state"] = "complete" if result["complete"] else "partial" if result["sources"] else "rejected"
    return result
