from __future__ import annotations

from .json_utils import dumps as json_dumps

import copy
import hashlib
import math
import os
import numbers
import re
import shlex
import sqlite3
from pathlib import Path
import json
import threading
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence, TypeGuard

from .agent_events import AgentEvent, AgentStateStore
from .sqlite_support import connect_sqlite, retry_busy, write_transaction


class VerificationStoreIntegrationError(RuntimeError):
    """Raised when the verification store cannot use an event/task transaction seam."""


VERIFICATION_RECEIPT_METADATA_SCHEMA = "verification_receipt_metadata.v1"
VERIFICATION_RECEIPT_FIELDS = frozenset({
    "receipt_id", "task_id", "criterion", "owner", "change_intent_id", "evidence_id",
    "command_id", "repository_revision", "mutation_generation", "evidence_type",
    "observed_at", "expires_at", "passed", "details",
})


def _adopted_proof_owners(state_store: AgentStateStore, task_id: str, current_owner: str) -> set[str]:
    """Accept prior authors only through a continuous, persisted chain of task claims."""
    if not current_owner or not getattr(state_store, "enabled", False):
        return set()
    owners: set[str] = set()
    owner = None
    try:
        with closing(connect_sqlite(state_store.db_path)) as con:
            for kind, raw in con.execute(
                "SELECT kind, payload FROM agent_events WHERE stream_id = ? "
                "AND kind IN ('task.created', 'task.claimed') ORDER BY seq",
                (f"task:{task_id}",),
            ):
                payload = json.loads(raw)
                if not isinstance(payload, dict) or payload.get("task_id") != task_id:
                    return set()
                if kind == "task.created":
                    if owner is not None:
                        return set()
                    owner = payload.get("owner")
                else:
                    if (not owner or payload.get("previous_owner") != owner
                            or payload.get("approval_basis") != "authorized_task_claim"
                            or payload.get("new_owner") == owner):
                        return set()
                    owners.add(owner)
                    owner = payload.get("new_owner")
                if not isinstance(owner, str) or not owner or owner != owner.strip():
                    return set()
    except (sqlite3.Error, OSError, TypeError, ValueError, RecursionError):
        return set()
    return owners if owner == current_owner else set()


def classify_verification_command(command: str) -> str:
    """Return the evidence kind a command can support, defaulting conservatively."""
    text = str(command or "").replace("\x00", "").lower()
    try:
        tokens = shlex.split(text, posix=False)
    except ValueError:
        tokens = text.split()
    command_tokens = [Path(token.strip("\"'")).stem.lower() for token in tokens]
    if any(token in {"benchmark", "bench", "hyperfine", "pytest-benchmark"} for token in command_tokens):
        return "benchmark"
    test_tools = {
        "pytest", "py.test", "unittest", "ctest", "tox", "nox", "jest",
        "vitest", "mocha", "phpunit", "pester",
    }
    if any(token in test_tools for token in command_tokens):
        return "test"
    for index, token in enumerate(command_tokens[:-1]):
        if token in {"dotnet", "cargo", "go"} and command_tokens[index + 1] == "test":
            return "test"
        if token in {"npm", "pnpm", "yarn"}:
            following = command_tokens[index + 1 : index + 3]
            if following[:1] == ["test"] or following == ["run", "test"]:
                return "test"
    if any(
        command_tokens[index : index + 2] == ["-m", module]
        for index in range(len(command_tokens) - 1)
        for module in ("pytest", "unittest")
    ):
        return "test"
    return "source_review"


def _configured_command_evidence_type(command: Any) -> str | None:
    """Classify an actual configured command, never an object's repr."""
    if isinstance(command, str):
        return classify_verification_command(command) if command.strip() else None
    argv = getattr(command, "argv", None)
    if (not isinstance(argv, (tuple, list)) or not argv
            or any(not isinstance(token, str) or not token or "\x00" in token for token in argv)):
        return None
    return classify_verification_command(shlex.join(argv))


def _project_rule_requirements(
    criteria: Sequence[str], verification_rules: Any,
) -> tuple[bool, bool, tuple[str, ...]]:
    """Resolve required aliases consistently for receipt creation and gating."""
    active = False
    invalid = False
    names: list[str] = []
    if isinstance(verification_rules, Mapping):
        required = set(criteria)
        rules = [value for key, value in verification_rules.items() if str(key).strip() in required]
    elif verification_rules is False or verification_rules is None:
        rules = []
    else:
        rules = [verification_rules]
    for rule in rules:
        active = True
        if rule is True:
            names.extend(("lint", "test"))
        elif isinstance(rule, (tuple, list)):
            normalized = tuple(str(item).strip() for item in rule if str(item).strip())
            invalid = invalid or not normalized
            names.extend(normalized)
        else:
            invalid = True
    return active, invalid, tuple(dict.fromkeys(names))


def project_rule_evidence_types(
    criteria: Sequence[str], verification_rules: Any, configured_commands: Mapping[str, Any],
) -> dict[str, str]:
    """Resolve only additional obligations from trusted project command policy."""
    _active, invalid, aliases = _project_rule_requirements(criteria, verification_rules)
    if invalid:
        return {}
    declared = set(criteria)
    result: dict[str, str] = {}
    for alias in aliases:
        kind = _configured_command_evidence_type(configured_commands.get(alias))
        if alias not in declared and kind is not None:
            result[alias] = kind
    return result


@dataclass(frozen=True)
class VerificationReceipt:
    receipt_id: str
    task_id: str
    criterion: str
    owner: str = ""
    change_intent_id: str = ""
    evidence_id: str = ""
    command_id: str = ""
    repository_revision: str = ""
    mutation_generation: int = 0
    evidence_type: str = field(kw_only=True)
    observed_at: float = 0.0
    expires_at: float | None = None
    passed: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if type(self.passed) is not bool:
            raise ValueError("verification receipt passed must be a boolean")
        if type(self.mutation_generation) is not int or self.mutation_generation < 0:
            raise ValueError("verification receipt mutation_generation must be a non-negative integer")
        for name, value in (
            ("receipt_id", self.receipt_id),
            ("task_id", self.task_id),
            ("criterion", self.criterion),
            ("owner", self.owner),
            ("change_intent_id", self.change_intent_id),
            ("evidence_id", self.evidence_id),
            ("command_id", self.command_id),
            ("repository_revision", self.repository_revision),
            ("evidence_type", self.evidence_type),
        ):
            if type(value) is not str or "\x00" in value or value.strip() != value:
                raise ValueError(f"verification receipt {name} must be a canonical string")
        for name in ("receipt_id", "task_id", "criterion"):
            if not getattr(self, name):
                raise ValueError(f"verification receipt {name} must be nonempty")
        if not isinstance(self.details, Mapping):
            raise ValueError("verification receipt details must be a mapping")
        object.__setattr__(self, "details", copy.deepcopy(dict(self.details)))
        for name, timestamp in (("observed_at", self.observed_at), ("expires_at", self.expires_at)):
            if name == "expires_at" and timestamp is None:
                continue
            if isinstance(timestamp, bool) or not isinstance(timestamp, numbers.Real):
                raise ValueError(f"verification receipt {name} must be a finite number")
            try:
                finite = math.isfinite(timestamp)
            except (OverflowError, TypeError, ValueError):
                finite = False
            if not finite:
                raise ValueError(f"verification receipt {name} must be a finite number")
        evidence_type = self.evidence_type
        if evidence_type not in {"test", "benchmark", "source_review"}:
            raise ValueError("verification receipt has unsupported evidence_type")
        object.__setattr__(self, "evidence_type", evidence_type)

    def is_expired(self, now: float) -> bool:
        return not self.is_fresh(now)

    def is_test(self) -> bool:
        return self.evidence_type == "test"

    def is_benchmark(self) -> bool:
        return self.evidence_type == "benchmark"

    def is_source_review(self) -> bool:
        return self.evidence_type == "source_review"

    @classmethod
    def create(
        cls,
        task_id: str,
        criterion: str,
        passed: bool = True,
        change_intent_id: str = "",
        evidence_id: str = "",
        command_id: str = "",
        repository_revision: str = "",
        owner: str = "",
        mutation_generation: int = 0,
        *,
        evidence_type: str,
        expires_at: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> VerificationReceipt:
        def canonical_text(value: Any, name: str, *, required: bool = False) -> str:
            if type(value) is not str or "\x00" in value or value.strip() != value:
                raise ValueError(f"verification receipt {name} must be a canonical string")
            if required and not value:
                raise ValueError(f"verification receipt requires {name}")
            return value

        task_key = canonical_text(task_id, "task_id", required=True)
        criterion_text = canonical_text(criterion, "criterion", required=True)
        owner_text = canonical_text(owner, "owner")
        change_intent_key = canonical_text(change_intent_id, "change_intent_id")
        evidence_key = canonical_text(evidence_id, "evidence_id")
        command_key = canonical_text(command_id, "command_id")
        revision_key = canonical_text(repository_revision, "repository_revision")
        if not task_key:
            raise ValueError("verification receipt requires task_id")
        if not criterion_text:
            raise ValueError("verification receipt requires criterion")
        if type(passed) is not bool:
            raise ValueError("verification receipt passed must be a boolean")
        passed_value = passed
        evidence_kind = canonical_text(evidence_type, "evidence_type", required=True)
        if evidence_kind not in {"test", "benchmark", "source_review"}:
            raise ValueError("verification receipt has unsupported evidence_type")
        if type(mutation_generation) is not int:
            raise ValueError("verification receipt mutation_generation must be a non-negative integer")
        generation = mutation_generation
        if generation < 0:
            raise ValueError("verification receipt mutation_generation must be non-negative")
        if passed_value and not evidence_key:
            raise ValueError("passed verification receipt requires evidence_id")
        if passed_value and evidence_kind in {"test", "benchmark"} and not command_key:
            raise ValueError(f"passed {evidence_kind} verification receipt requires command_id")
        if details is not None and not isinstance(details, Mapping):
            raise ValueError("verification receipt details must be a mapping")
        now = time.time()
        return cls(
            receipt_id=f"rcpt_{uuid.uuid4().hex[:12]}",
            task_id=task_key,
            criterion=criterion_text,
            owner=owner_text,
            change_intent_id=change_intent_key,
            evidence_id=evidence_key,
            command_id=command_key,
            repository_revision=revision_key,
            mutation_generation=generation,
            evidence_type=evidence_kind,
            observed_at=now,
            expires_at=expires_at,
            passed=passed_value,
            details={} if details is None else dict(details),
        )

    def is_fresh(self, now: float) -> bool:
        if not self.passed or not float(self.observed_at) <= float(now):
            return False
        if self.expires_at is None:
            return True
        return float(self.expires_at) >= float(now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "task_id": self.task_id,
            "criterion": self.criterion,
            "owner": self.owner,
            "change_intent_id": self.change_intent_id,
            "evidence_id": self.evidence_id,
            "command_id": self.command_id,
            "repository_revision": self.repository_revision,
            "mutation_generation": self.mutation_generation,
            "evidence_type": self.evidence_type,
            "observed_at": self.observed_at,
            "expires_at": self.expires_at,
            "passed": self.passed,
            "details": copy.deepcopy(self.details),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VerificationReceipt:
        if not isinstance(data, Mapping):
            raise TypeError("verification receipt data must be a mapping")
        if set(data) != VERIFICATION_RECEIPT_FIELDS:
            missing = sorted(VERIFICATION_RECEIPT_FIELDS.difference(data))
            extra = sorted(set(data).difference(VERIFICATION_RECEIPT_FIELDS))
            raise ValueError(
                f"verification receipt fields are non-canonical; missing={missing}, extra={extra}"
            )
        for name in (
            "receipt_id", "task_id", "criterion", "owner", "change_intent_id",
            "evidence_id", "command_id", "repository_revision", "evidence_type",
        ):
            value = data[name]
            if type(value) is not str or "\x00" in value or value.strip() != value:
                raise ValueError(f"verification receipt {name} must be a canonical string")
        if not data["receipt_id"] or not data["task_id"] or not data["criterion"]:
            raise ValueError("verification receipt requires receipt_id, task_id, and criterion")
        if data["evidence_type"] not in {"test", "benchmark", "source_review"}:
            raise ValueError("verification receipt has unsupported evidence_type")
        passed = data["passed"]
        if type(passed) is not bool:
            raise ValueError("verification receipt passed must be a boolean")
        mutation_generation = data["mutation_generation"]
        if type(mutation_generation) is not int or mutation_generation < 0:
            raise ValueError("verification receipt mutation_generation must be a non-negative integer")
        observed_at = data["observed_at"]
        expires_at = data["expires_at"]
        try:
            observed_finite = type(observed_at) in (int, float) and math.isfinite(observed_at)
        except (OverflowError, TypeError, ValueError):
            observed_finite = False
        if not observed_finite or observed_at < 0:
            raise ValueError("verification receipt observed_at must be a finite nonnegative number")
        if expires_at is not None:
            try:
                expires_finite = type(expires_at) in (int, float) and math.isfinite(expires_at)
            except (OverflowError, TypeError, ValueError):
                expires_finite = False
            if not expires_finite or expires_at < 0:
                raise ValueError("verification receipt expires_at must be null or a finite nonnegative number")
        details = data["details"]
        if not isinstance(details, Mapping):
            raise ValueError("verification receipt details must be a mapping")
        details = dict(details)
        if passed and not data["evidence_id"]:
            raise ValueError("passed verification receipt requires evidence_id")
        if passed and data["evidence_type"] in {"test", "benchmark"} and not data["command_id"]:
            raise ValueError(f"passed {data['evidence_type']} verification receipt requires command_id")
        return cls(
            receipt_id=data["receipt_id"],
            task_id=data["task_id"],
            criterion=data["criterion"],
            owner=data["owner"],
            change_intent_id=data["change_intent_id"],
            evidence_id=data["evidence_id"],
            command_id=data["command_id"],
            repository_revision=data["repository_revision"],
            mutation_generation=mutation_generation,
            evidence_type=data["evidence_type"],
            observed_at=observed_at,
            expires_at=expires_at,
            passed=passed,
            details=details,
        )


def _stored_receipt(row: Any) -> VerificationReceipt:
    """Decode the sole supported stored receipt contract without promotion."""
    if len(row) != 11 or type(row[9]) is not int or row[9] not in (0, 1):
        raise ValueError("invalid stored verification receipt passed flag")
    if not isinstance(row[10], str) or not row[10]:
        raise ValueError(
            "stored verification receipt requires canonical metadata; runtime does not convert receipts"
        )
    details = json.loads(row[10])
    if not isinstance(details, dict):
        raise ValueError("stored verification receipt details must be an object")
    metadata = details.pop("_verification_receipt", None)
    required = {"schema", "owner", "mutation_generation", "evidence_type"}
    if not isinstance(metadata, dict) or set(metadata) != required:
        raise ValueError(
            "stored verification receipt requires canonical metadata; runtime does not convert receipts"
        )
    if metadata["schema"] != VERIFICATION_RECEIPT_METADATA_SCHEMA:
        raise ValueError(
            "unsupported stored verification receipt metadata; runtime does not convert receipts"
        )
    return VerificationReceipt(
        receipt_id=row[0], task_id=row[1], criterion=row[2],
        owner=metadata["owner"], change_intent_id=row[3], evidence_id=row[4],
        command_id=row[5], repository_revision=row[6],
        mutation_generation=metadata["mutation_generation"],
        evidence_type=metadata["evidence_type"], observed_at=row[7],
        expires_at=row[8], passed=(row[9] == 1), details=details,
    )


@dataclass(frozen=True)
class ChangeIntent:
    change_id: str
    task_id: str
    affected_paths: tuple[str, ...]
    created_at: float
    affected_symbols: tuple[str, ...] = ()
    expected_impact: str = ""
    rollback_description: str = ""

    def __post_init__(self) -> None:
        for name in ("change_id", "task_id"):
            value = getattr(self, name)
            if type(value) is not str or "\x00" in value or value != value.strip():
                raise ValueError(f"{name} must be a canonical string")
        for name in ("affected_paths", "affected_symbols"):
            values = getattr(self, name)
            if type(values) not in (list, tuple):
                raise TypeError(f"{name} must be a list or tuple of strings")
            if any(type(value) is not str or not value or "\x00" in value for value in values):
                raise ValueError(f"{name} must contain nonempty strings without NUL")
            object.__setattr__(self, name, tuple(values))
        for name in ("expected_impact", "rollback_description"):
            value = getattr(self, name)
            if type(value) is not str or "\x00" in value:
                raise ValueError(f"{name} must be a string without NUL")
        if type(self.created_at) not in (int, float):
            raise ValueError("created_at must be a finite nonnegative number")
        try:
            finite_timestamp = math.isfinite(self.created_at)
        except OverflowError:
            finite_timestamp = False
        if not finite_timestamp or self.created_at < 0:
            raise ValueError("created_at must be a finite nonnegative number")

    @classmethod
    def create(
        cls,
        task_id: str,
        affected_paths: tuple[str, ...] | list[str],
        affected_symbols: tuple[str, ...] | list[str] = (),
        expected_impact: str = "",
        rollback_description: str = "",
    ) -> ChangeIntent:
        for name, values in (("affected_paths", affected_paths), ("affected_symbols", affected_symbols)):
            if type(values) not in (list, tuple):
                raise TypeError(f"{name} must be a list or tuple of strings")
        return cls(
            change_id=f"chg_{uuid.uuid4().hex[:12]}",
            task_id=task_id,
            affected_paths=tuple(affected_paths),
            affected_symbols=tuple(affected_symbols),
            expected_impact=expected_impact,
            rollback_description=rollback_description,
            created_at=time.time(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "task_id": self.task_id,
            "affected_paths": list(self.affected_paths),
            "affected_symbols": list(self.affected_symbols),
            "expected_impact": self.expected_impact,
            "rollback_description": self.rollback_description,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ChangeIntent:
        if not isinstance(data, Mapping):
            raise TypeError("change intent data must be a mapping")
        return cls(
            change_id=data["change_id"],
            task_id=data["task_id"],
            affected_paths=data["affected_paths"],
            affected_symbols=data.get("affected_symbols", ()),
            expected_impact=data.get("expected_impact", ""),
            rollback_description=data.get("rollback_description", ""),
            created_at=data["created_at"],
        )


@dataclass(frozen=True)
class OutcomeRecord:
    outcome_id: str
    kind: str
    actor: str
    created_at: float
    change_id: str = ""
    task_id: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("outcome_id", "change_id", "task_id", "actor"):
            value = getattr(self, name)
            if type(value) is not str or "\x00" in value or value != value.strip():
                raise ValueError(f"{name} must be a canonical string")
            if name in {"outcome_id", "actor"} and not value:
                raise ValueError(f"{name} must not be empty")
        if type(self.kind) is not str or self.kind not in {
            "accepted", "reverted", "corrected", "regressed", "rejected",
        }:
            raise ValueError("kind must be an explicit canonical outcome")
        if not isinstance(self.details, Mapping):
            raise TypeError("outcome details must be a mapping")
        if type(self.created_at) not in (int, float):
            raise ValueError("created_at must be a finite nonnegative number")
        try:
            finite_timestamp = math.isfinite(self.created_at)
        except OverflowError:
            finite_timestamp = False
        if not finite_timestamp or self.created_at < 0:
            raise ValueError("created_at must be a finite nonnegative number")
        object.__setattr__(self, "details", dict(self.details))

    def is_accepted(self) -> bool:
        return self.kind == "accepted"

    def is_reverted(self) -> bool:
        return self.kind == "reverted"

    def is_corrected(self) -> bool:
        return self.kind == "corrected"

    def is_regressed(self) -> bool:
        return self.kind == "regressed"

    def is_rejected(self) -> bool:
        return self.kind == "rejected"

    @classmethod
    def reverted(
        cls,
        change_id: str,
        *,
        actor: str = "user",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> OutcomeRecord:
        return cls(
            outcome_id=f"outc_{uuid.uuid4().hex[:12]}",
            change_id=change_id,
            task_id=task_id,
            kind="reverted",
            actor=actor,
            details={} if details is None else details,
            created_at=time.time(),
        )

    @classmethod
    def accepted(
        cls,
        change_id: str,
        *,
        actor: str = "user",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> OutcomeRecord:
        return cls(
            outcome_id=f"outc_{uuid.uuid4().hex[:12]}",
            change_id=change_id,
            task_id=task_id,
            kind="accepted",
            actor=actor,
            details={} if details is None else details,
            created_at=time.time(),
        )

    @classmethod
    def corrected(
        cls,
        change_id: str,
        *,
        actor: str = "user",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> OutcomeRecord:
        return cls(
            outcome_id=f"outc_{uuid.uuid4().hex[:12]}",
            change_id=change_id,
            task_id=task_id,
            kind="corrected",
            actor=actor,
            details={} if details is None else details,
            created_at=time.time(),
        )

    @classmethod
    def regressed(
        cls,
        change_id: str,
        *,
        actor: str = "user",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> OutcomeRecord:
        return cls(
            outcome_id=f"outc_{uuid.uuid4().hex[:12]}",
            change_id=change_id,
            task_id=task_id,
            kind="regressed",
            actor=actor,
            details={} if details is None else details,
            created_at=time.time(),
        )

    @classmethod
    def rejected(
        cls,
        change_id: str,
        *,
        actor: str = "user",
        task_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> OutcomeRecord:
        return cls(
            outcome_id=f"outc_{uuid.uuid4().hex[:12]}",
            change_id=change_id,
            task_id=task_id,
            kind="rejected",
            actor=actor,
            details={} if details is None else details,
            created_at=time.time(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome_id": self.outcome_id,
            "change_id": self.change_id,
            "task_id": self.task_id,
            "kind": self.kind,
            "actor": self.actor,
            "details": dict(self.details),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OutcomeRecord:
        if not isinstance(data, Mapping):
            raise TypeError("outcome record data must be a mapping")
        return cls(
            outcome_id=data["outcome_id"],
            change_id=data.get("change_id", ""),
            task_id=data.get("task_id", ""),
            kind=data["kind"],
            actor=data["actor"],
            details=data.get("details", {}),
            created_at=data["created_at"],
        )


_COMPLETION_WAIVER_ISSUER = object()


@dataclass(frozen=True)
class _CompletionWaiverCapability:
    task_store: Any = field(repr=False, compare=False)
    task_id: str
    owner: str
    repository_root: str
    repository_revision: str
    contract: Any = field(repr=False, compare=False)
    criteria: tuple[str, ...]
    mutation_generation: int
    reason: str
    snapshot: Any = field(repr=False, compare=False)
    snapshot_sha256: str
    issuer_token: object = field(repr=False, compare=False)


def _completion_snapshot_sha256(task_state: Any) -> str:
    serializer = getattr(task_state, "to_dict", None)
    if not callable(serializer):
        raise ValueError("task snapshot is not serializable")
    try:
        payload = serializer()
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("task snapshot is not canonical JSON") from exc
    return hashlib.sha256(encoded).hexdigest()


def _trusted_task_repository_root(task_store: Any, task_state: Any) -> str:
    if task_state is None:
        return ""
    from .agent_tasks import _task_scope_root
    from .repository_scope import canonical_repository_root
    from .verification_rules import _task_execution_root

    root = _task_scope_root(task_state)
    execution_root = _task_execution_root(task_store, task_state)
    if execution_root and str(execution_root) != root:
        root = str(canonical_repository_root(str(execution_root)))
    return str(canonical_repository_root(str(root))) if root else ""


def _issue_completion_waiver_capability(
    task_store: Any,
    task_id: str,
    *,
    owner: str,
    repository_root: str | Path,
    repository_revision: str,
    reason: str,
) -> _CompletionWaiverCapability:
    """Issue a one-task capability from an unchanged live task snapshot."""
    from .verified_execution import EXECUTION_KEY

    task_key = str(task_id or "")
    owner_key = str(owner or "")
    revision = str(repository_revision or "")
    waiver_reason = str(reason or "")
    if not task_key or task_key != task_key.strip() or "\x00" in task_key:
        raise ValueError("completion waiver task_id is invalid")
    if not owner_key or owner_key != owner_key.strip() or "\x00" in owner_key:
        raise ValueError("completion waiver owner is invalid")
    if revision != revision.strip() or "\x00" in revision:
        raise ValueError("completion waiver repository_revision is invalid")
    if not waiver_reason or waiver_reason != waiver_reason.strip() or "\x00" in waiver_reason:
        raise ValueError("completion waiver reason is invalid")
    getter = getattr(task_store, "get", None)
    if not callable(getter):
        raise ValueError("live task store is unavailable for completion waiver")
    task_state = getter(task_key)
    if (
        task_state is None
        or str(getattr(task_state, "task_id", "")) != task_key
        or str(getattr(task_state, "owner", "")) != owner_key
    ):
        raise ValueError("live task identity or owner does not match completion waiver")
    contract = getattr(task_state, "contract", None)
    profile = getattr(contract, "slo_profile", None)
    criteria = tuple(getattr(contract, "acceptance_criteria", ()) or ())
    if (
        not isinstance(profile, Mapping)
        or EXECUTION_KEY not in profile
        or not criteria
        or any(type(item) is not str or not item or item != item.strip() or "\x00" in item for item in criteria)
        or len(set(criteria)) != len(criteria)
    ):
        raise ValueError("completion waiver requires a canonical verified_execution contract")
    checkpoint = getattr(task_state, "checkpoint", None)
    state_data = getattr(checkpoint, "state_data", None)
    generation = state_data.get("mutation_generation", 0) if isinstance(state_data, Mapping) else None
    if type(generation) is not int or generation < 0:
        raise ValueError("completion waiver task mutation_generation is invalid")
    trusted_root = _trusted_task_repository_root(task_store, task_state)
    requested_root = str(repository_root or "")
    if not trusted_root or not requested_root:
        raise ValueError("completion waiver requires a trusted project root")
    from .repository_scope import canonical_repository_root

    canonical_requested_root = str(canonical_repository_root(requested_root))
    if canonical_requested_root != trusted_root:
        raise ValueError("completion waiver project root does not match task scope")
    snapshot = copy.deepcopy(task_state)
    snapshot_sha256 = _completion_snapshot_sha256(snapshot)
    if copy.deepcopy(getter(task_key)) != snapshot:
        raise ValueError("task changed while completion waiver capability was issued")
    return _CompletionWaiverCapability(
        task_store=task_store,
        task_id=task_key,
        owner=owner_key,
        repository_root=trusted_root,
        repository_revision=revision,
        contract=copy.deepcopy(contract),
        criteria=criteria,
        mutation_generation=generation,
        reason=waiver_reason,
        snapshot=snapshot,
        snapshot_sha256=snapshot_sha256,
        issuer_token=_COMPLETION_WAIVER_ISSUER,
    )


def _completion_waiver_capability_matches(
    capability: Any,
    task_store: Any,
    task_state: Any,
    *,
    task_id: str,
    repository_root: str,
    repository_revision: str,
    mutation_generation: int,
) -> bool:
    if type(capability) is not _CompletionWaiverCapability:
        return False
    try:
        snapshot_matches = (
            capability.snapshot_sha256 == _completion_snapshot_sha256(capability.snapshot)
        )
    except (TypeError, ValueError):
        return False
    if (
        capability.issuer_token is not _COMPLETION_WAIVER_ISSUER
        or capability.task_store is not task_store
        or capability.task_id != task_id
        or capability.repository_root != repository_root
        or capability.repository_revision != repository_revision
        or capability.mutation_generation != mutation_generation
        or not snapshot_matches
    ):
        return False
    getter = getattr(task_store, "get", None)
    if not callable(getter):
        return False
    live = getter(task_id)
    if live is None or copy.deepcopy(live) != capability.snapshot:
        return False
    current_contract = getattr(task_state, "contract", None)
    current_criteria = tuple(getattr(current_contract, "acceptance_criteria", ()) or ())
    current_checkpoint = getattr(task_state, "checkpoint", None)
    state_data = getattr(current_checkpoint, "state_data", None)
    current_generation = state_data.get("mutation_generation", 0) if isinstance(state_data, Mapping) else None
    try:
        current_root = _trusted_task_repository_root(task_store, task_state)
    except (OSError, RuntimeError, TypeError, ValueError):
        return False
    return bool(
        task_state == capability.snapshot
        and getattr(task_state, "task_id", None) == capability.task_id
        and getattr(task_state, "owner", None) == capability.owner
        and current_contract == capability.contract
        and current_criteria == capability.criteria
        and type(current_generation) is int
        and current_generation == capability.mutation_generation
        and current_root == capability.repository_root
    )


@dataclass(frozen=True)
class CompletionResult:
    task_id: str
    complete: bool
    satisfied_criteria: tuple[str, ...]
    unsatisfied_criteria: tuple[str, ...]
    stale_criteria: tuple[str, ...]
    receipts: tuple[VerificationReceipt, ...]
    consistency: dict[str, Any] = field(default_factory=dict)
    execution: dict[str, Any] = field(default_factory=dict)
    waiver_state: str = "not_requested"
    unverified_criteria: tuple[str, ...] = ()
    hard_blockers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.task_id) is not str or "\x00" in self.task_id or self.task_id != self.task_id.strip():
            raise ValueError("task_id must be a canonical string")
        if type(self.complete) is not bool:
            raise ValueError("complete must be a boolean")
        for name in (
            "satisfied_criteria", "unsatisfied_criteria", "stale_criteria",
            "unverified_criteria", "hard_blockers",
        ):
            values = getattr(self, name)
            if type(values) not in (list, tuple):
                raise TypeError(f"{name} must be a list or tuple of canonical strings")
            if any(
                type(value) is not str or not value or "\x00" in value or value != value.strip()
                for value in values
            ):
                raise ValueError(f"{name} must contain nonempty canonical strings")
            object.__setattr__(self, name, tuple(values))
        if self.complete and (self.unsatisfied_criteria or self.stale_criteria):
            raise ValueError("complete cannot be true with unsatisfied or stale criteria")
        if self.complete and not self.satisfied_criteria:
            raise ValueError("complete requires at least one satisfied criterion")
        if self.waiver_state not in {"not_requested", "blocked", "waived"}:
            raise ValueError("waiver_state is invalid")
        if self.waiver_state == "waived":
            if self.complete or not self.unverified_criteria or self.hard_blockers:
                raise ValueError("waived completion must remain incomplete and have only unverified criteria")
            if set(self.unverified_criteria) != set(self.unsatisfied_criteria + self.stale_criteria):
                raise ValueError("waived completion may only classify receipt-incomplete criteria as unverified")
        if self.waiver_state == "blocked" and (self.complete or not self.hard_blockers):
            raise ValueError("blocked completion requires hard blockers and must remain incomplete")
        if self.complete and (self.unverified_criteria or self.hard_blockers):
            raise ValueError("complete cannot have unverified criteria or hard blockers")
        if not set(self.unverified_criteria).issubset(set(self.unsatisfied_criteria + self.stale_criteria)):
            raise ValueError("unverified criteria must be unsatisfied or stale criteria")
        if type(self.receipts) not in (list, tuple) or any(
            not isinstance(receipt, VerificationReceipt) for receipt in self.receipts
        ):
            raise TypeError("receipts must be a list or tuple of VerificationReceipt objects")
        if not isinstance(self.consistency, Mapping):
            raise TypeError("consistency must be a mapping")
        if self.complete:
            backed_criteria = {
                receipt.criterion for receipt in self.receipts
                if receipt.task_id == self.task_id and receipt.passed and receipt.evidence_id
            }
            if not set(self.satisfied_criteria).issubset(backed_criteria):
                raise ValueError("complete requires passing evidence receipts for every satisfied criterion")
        object.__setattr__(self, "receipts", tuple(self.receipts))
        object.__setattr__(self, "consistency", dict(self.consistency))
        if not isinstance(self.execution, Mapping):
            raise TypeError("execution must be a mapping")
        object.__setattr__(self, "execution", dict(self.execution))

    def is_complete(self) -> bool:
        return self.complete

    def has_receipts(self) -> bool:
        return bool(self.receipts)

    def receipt_count(self) -> int:
        return len(self.receipts)

    def satisfied_count(self) -> int:
        return len(self.satisfied_criteria)

    def unsatisfied_count(self) -> int:
        return len(self.unsatisfied_criteria)

    def stale_count(self) -> int:
        return len(self.stale_criteria)

    def all_criteria(self) -> tuple[str, ...]:
        return self.satisfied_criteria + self.unsatisfied_criteria + self.stale_criteria

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "task_id": self.task_id,
            "complete": self.complete,
            "satisfied_criteria": list(self.satisfied_criteria),
            "unsatisfied_criteria": list(self.unsatisfied_criteria),
            "stale_criteria": list(self.stale_criteria),
            "receipts": [r.to_dict() for r in self.receipts],
            "waiver_state": self.waiver_state,
            "unverified_criteria": list(self.unverified_criteria),
            "hard_blockers": list(self.hard_blockers),
        }
        if self.consistency:
            payload["consistency"] = dict(self.consistency)
        if self.execution:
            payload["execution"] = dict(self.execution)
        return payload


def _trusted_criterion_mutation_generations(
    state_data: Mapping[str, Any], criteria: Sequence[str], generation: int,
) -> dict[str, int] | None:
    from .verified_execution import MUTATION_FRESHNESS_KEY

    raw = state_data.get(MUTATION_FRESHNESS_KEY)
    if (type(raw) is not dict or set(raw) != {"generation", "criteria"}
            or type(raw["generation"]) is not int or raw["generation"] != generation
            or type(raw["criteria"]) is not dict
            or set(raw["criteria"]) != set(criteria)):
        return None
    if any(type(value) is not int or not 0 <= value <= generation
           for value in raw["criteria"].values()):
        return None
    return dict(raw["criteria"])


def evaluate_completion_receipts(
    task_id: str,
    required_criteria: tuple[str, ...] | list[str],
    receipts: tuple[VerificationReceipt, ...] | list[VerificationReceipt],
    *,
    owner: str,
    valid_owners: Any | None = None,
    repository_revision: str = "",
    mutation_generation: int = 0,
    criterion_mutation_generations: Mapping[str, int] | None = None,
    mapped_receipt_ids: Mapping[str, str] | None = None,
    artifact_store: Any | None = None,
    require_repository_revision: bool = False,
    verification_rules: (
        bool | tuple[str, ...] | list[str] | Mapping[str, bool | tuple[str, ...]] | None
    ) = None,
    configured_criteria: tuple[str, ...] | list[str] | None = None,
    configured_commands: Mapping[str, Any] | None = None,
    configured_environment_sha256: Mapping[str, str] | None = None,
    project_config_digest: str = "",
    project_root: str | Path = "",
    command_execution_record_lookup: Any | None = None,
    trusted_repository_root: str | Path = "",
    require_execution_provenance: bool = False,
    now: float | None = None,
    evidence_store: Any | None = None,
    required_evidence_types: Mapping[str, str] | None = None,
    execution_config: Mapping[str, Any] | None = None,
    _waiver_capability: _CompletionWaiverCapability | None = None,
) -> CompletionResult:
    """Apply shared receipt gates to durable tasks and work-order handoffs.

    Project-rule keys apply to matching task acceptance criteria. A ``True``
    value requires configured lint and test receipts; tuple values name exact
    configured receipt criteria.
    """
    criteria = tuple(str(item) for item in required_criteria if str(item).strip())
    active_verification_rules, invalid_verification_rules, rule_criteria = _project_rule_requirements(
        criteria, verification_rules,
    )
    unavailable_rule_criteria: set[str] = set()
    evidence_types = {
        **project_rule_evidence_types(criteria, verification_rules, configured_commands or {}),
        **(required_evidence_types or {}),
    }
    if active_verification_rules:
        configured = {
            str(item).strip()
            for item in (configured_criteria or ())
            if str(item).strip()
        }
        unavailable_rule_criteria = set(rule_criteria).difference(configured)
        criteria = tuple(dict.fromkeys((*criteria, *rule_criteria)))

    current_time = float(time.time() if now is None else now)
    latest_by_criterion: dict[str, VerificationReceipt] = {}
    ambiguous_latest: set[str] = set()
    for candidate_receipt in receipts:
        criterion = candidate_receipt.criterion
        previous = latest_by_criterion.get(criterion)
        if previous is None or candidate_receipt.observed_at > previous.observed_at:
            latest_by_criterion[criterion] = candidate_receipt
            ambiguous_latest.discard(criterion)
        elif candidate_receipt.observed_at == previous.observed_at and candidate_receipt != previous:
            ambiguous_latest.add(criterion)

    satisfied: list[str] = []
    unsatisfied: list[str] = []
    stale: list[str] = []
    unverified: list[str] = []
    hard_blockers: list[str] = []
    if invalid_verification_rules:
        unsatisfied.append("verification_rules")
        hard_blockers.append("verification_rules_invalid")
    expected_owner = str(owner or "").strip()
    owners = set(valid_owners) if valid_owners is not None else ({expected_owner} if expected_owner else set())
    expected_revision = str(repository_revision or "").strip()
    revisionless_waiver = bool(
        type(_waiver_capability) is _CompletionWaiverCapability
        and _waiver_capability.issuer_token is _COMPLETION_WAIVER_ISSUER
        and not _waiver_capability.repository_revision
    )
    expected_generation = int(mutation_generation)
    mappings = mapped_receipt_ids or {}

    for criterion in criteria:
        criterion_generation = (
            criterion_mutation_generations.get(criterion, expected_generation)
            if criterion_mutation_generations is not None else expected_generation
        )
        kind = evidence_types.get(criterion)
        if criterion in unavailable_rule_criteria:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:verification_rule_unavailable")
            continue
        if kind not in {"test", "benchmark", "source_review"}:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:evidence_type_invalid")
            continue
        configured_command = (configured_commands or {}).get(criterion)
        if configured_command is not None and _configured_command_evidence_type(configured_command) != kind:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:configured_command_type_mismatch")
            continue
        if criterion in ambiguous_latest:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_timestamp_ambiguous")
            continue
        receipt = latest_by_criterion.get(criterion)
        if receipt is None:
            unsatisfied.append(criterion)
            unverified.append(criterion)
        elif receipt.task_id != task_id or receipt.criterion != criterion:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_identity_mismatch")
        elif not receipt.passed:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_failed")
        elif not str(receipt.evidence_id or "").strip():
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_evidence_missing")
        elif expected_owner and receipt.owner not in owners:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_owner_mismatch")
        elif active_verification_rules and not expected_revision and not revisionless_waiver:
            unsatisfied.append(criterion)
            hard_blockers.append("trusted_repository_revision_unavailable")
        elif (
            mapped_receipt_ids is not None
            and mappings.get(criterion) != receipt.receipt_id
            and receipt.is_fresh(current_time)
            and (not expected_revision or receipt.repository_revision == expected_revision)
            and receipt.mutation_generation == criterion_generation
        ):
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_mapping_mismatch")
        elif not _receipt_evidence_matches(
            receipt,
            artifact_store,
            expected_owner=expected_owner,
            valid_owners=owners,
            require_repository_revision=require_repository_revision,
            expected_project_command=(configured_commands or {}).get(criterion),
            expected_project_config_digest=(
                project_config_digest if criterion in (configured_commands or {}) else ""
            ),
            expected_project_environment_sha256=(configured_environment_sha256 or {}).get(criterion, ""),
            expected_project_root=project_root,
            command_execution_record_lookup=command_execution_record_lookup,
            trusted_repository_root=trusted_repository_root,
            require_execution_provenance=require_execution_provenance,
            evidence_store=evidence_store,
        ):
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_proof_invalid")
        elif kind == "test" and (
            receipt.evidence_type != "test" or not str(receipt.command_id or "").strip()
        ):
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_type_or_command_invalid")
        elif active_verification_rules and criterion == "lint" and not str(receipt.command_id or "").strip():
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_command_missing")
        elif kind == "benchmark" and (
            receipt.evidence_type != "benchmark" or not str(receipt.command_id or "").strip()
        ):
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_type_or_command_invalid")
        elif kind == "source_review" and (
            receipt.evidence_type != "source_review"
        ):
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_type_invalid")
        elif not expected_revision and revisionless_waiver:
            stale.append(criterion)
            unverified.append(criterion)
        elif not receipt.is_fresh(current_time):
            stale.append(criterion)
            unverified.append(criterion)
        elif (expected_revision and receipt.repository_revision != expected_revision
              and not (kind in {"source_review", "test", "benchmark"} and _receipt_inputs_unchanged(
                  receipt, artifact_store, trusted_repository_root, execution_config,
              ))):
            stale.append(criterion)
            unverified.append(criterion)
        elif receipt.mutation_generation != criterion_generation:
            stale.append(criterion)
            unverified.append(criterion)
        elif mapped_receipt_ids is not None and mappings.get(criterion) != receipt.receipt_id:
            unsatisfied.append(criterion)
            hard_blockers.append(f"{criterion}:receipt_mapping_mismatch")
        else:
            satisfied.append(criterion)

    return CompletionResult(
        task_id=task_id,
        complete=(
            bool(criteria)
            and not invalid_verification_rules
            and len(satisfied) == len(criteria)
        ),
        satisfied_criteria=tuple(satisfied),
        unsatisfied_criteria=tuple(unsatisfied),
        stale_criteria=tuple(stale),
        receipts=tuple(latest_by_criterion.values()),
        unverified_criteria=tuple(dict.fromkeys(unverified)),
        hard_blockers=tuple(dict.fromkeys(hard_blockers)),
    )


def _receipt_evidence_matches(
    receipt: VerificationReceipt,
    artifact_store: Any | None,
    *,
    expected_owner: str,
    require_repository_revision: bool,
    valid_owners: Any | None = None,
    expected_project_command: Any | None = None,
    expected_project_config_digest: str = "",
    expected_project_environment_sha256: str = "",
    expected_project_root: str | Path = "",
    command_execution_record_lookup: Any | None = None,
    trusted_repository_root: str | Path = "",
    require_execution_provenance: bool = False,
    evidence_store: Any | None = None,
) -> bool:
    """Bind positive receipts to complete proof with exact task/owner/repository pins."""
    owners = set(valid_owners) if valid_owners is not None else ({expected_owner} if expected_owner else set())
    if artifact_store is None or not expected_owner or receipt.owner not in owners:
        return False
    if require_execution_provenance and not receipt.command_id:
        return False
    if require_repository_revision and not receipt.repository_revision.strip():
        return False
    if receipt.evidence_type in {"test", "benchmark"} or (
        receipt.evidence_type == "source_review" and receipt.command_id.strip()
    ):
        if not receipt.repository_revision.strip():
            return False
        expected_kind = "command_verification"
    else:
        expected_kind = "source_review"
    try:
        artifact = artifact_store.get(
            receipt.evidence_id,
            max_chars=50_000,

        )
    except Exception:
        return False
    if (
        not isinstance(artifact, Mapping)
        or artifact.get("success") is not True
        or artifact.get("artifact_id") != receipt.evidence_id
        or artifact.get("kind") != expected_kind
        or artifact.get("next_offset") is not None
        or not isinstance(artifact.get("text"), str)
    ):
        return False
    expected_artifact_id = "art_" + hashlib.sha256(
        (expected_kind + "\0" + artifact["text"]).encode("utf-8")
    ).hexdigest()[:24]
    if receipt.evidence_id != expected_artifact_id:
        return False
    try:
        proof = json.loads(artifact["text"])
    except (TypeError, ValueError):
        return False
    if not isinstance(proof, Mapping) or proof.get("passed") is not True:
        return False
    if (
        proof.get("task_id") != receipt.task_id
            or proof.get("owner") != receipt.owner
            or proof.get("owner") not in owners
            or proof.get("repository_revision") != receipt.repository_revision
            or proof.get("mutation_generation") != receipt.mutation_generation
    ):
        return False
    if expected_kind == "command_verification":
        command_classification = proof.get("command_classification")
        if command_classification is not None and command_classification != receipt.evidence_type:
            return False
        if expected_project_config_digest:
            command_digest = proof.get("command_sha256")
            actual_command = proof.get("command")
            actual_tokens: list[str] | None = None
            environment_digest = proof.get("project_environment_sha256")
            configured_digest = proof.get("configured_command_sha256")
            arguments_digest = proof.get("caller_arguments_sha256")
            broker_attests_command = bool(
                require_execution_provenance
                and receipt.command_id
                and callable(command_execution_record_lookup)
            )
            if (
                command_classification != receipt.evidence_type
                or
                proof.get("project_alias") != receipt.criterion
                or proof.get("project_config_digest") != expected_project_config_digest
                or not isinstance(command_digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", command_digest) is None
                or (actual_command is None and not broker_attests_command)
                or (actual_command is not None and not isinstance(actual_command, str))
                or (
                    isinstance(actual_command, str)
                    and hashlib.sha256(actual_command.encode("utf-8")).hexdigest() != command_digest
                )
                or not isinstance(expected_project_environment_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_project_environment_sha256) is None
                or environment_digest != expected_project_environment_sha256
                or not isinstance(configured_digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", configured_digest) is None
                or not isinstance(arguments_digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", arguments_digest) is None
            ):
                return False
            if isinstance(expected_project_command, str):
                expected_command_digest = hashlib.sha256(
                    expected_project_command.encode("utf-8")
                ).hexdigest()
                if (
                    command_digest != expected_command_digest
                    or configured_digest != expected_command_digest
                    or arguments_digest != hashlib.sha256(b"[]").hexdigest()
                ):
                    return False
                if actual_command is not None or not broker_attests_command:
                    if actual_command != expected_project_command:
                        return False
                    try:
                        actual_tokens = shlex.split(actual_command, posix=(os.name != "nt"))
                    except ValueError:
                        return False
            elif expected_project_command is not None:
                argv = getattr(expected_project_command, "argv", None)
                if not isinstance(argv, (tuple, list)) or not expected_project_root:
                    return False
                configured_text = json.dumps(
                    {
                        "argv": list(argv),
                        "cwd": str(Path(expected_project_root).expanduser().resolve(strict=False)),
                        "shell": False,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
                if configured_digest != hashlib.sha256(configured_text.encode("utf-8")).hexdigest():
                    return False
                if isinstance(actual_command, str):
                    try:
                        actual_tokens = [
                            token.strip("\"'")
                            for token in shlex.split(actual_command, posix=(os.name != "nt"))
                        ]
                    except ValueError:
                        return False
                    configured_tokens = [str(token) for token in argv]
                    if actual_tokens[: len(configured_tokens)] != configured_tokens:
                        return False
                    caller_arguments = actual_tokens[len(configured_tokens) :]
                    if (
                        len(caller_arguments) > 32
                        or any(not isinstance(token, str) or len(token) > 4096 or "\x00" in token for token in caller_arguments)
                        or any(token in {";", "&&", "||", "|", ">", "<"} for token in caller_arguments)
                        or arguments_digest
                        != hashlib.sha256(
                            json.dumps(caller_arguments, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                        ).hexdigest()
                    ):
                        return False
                elif not broker_attests_command:
                    return False
            else:
                return False
            if actual_tokens is not None:
                lowered_tokens = [token.lower() for token in actual_tokens]
                no_execution_options = {
                    "-h", "--help", "--version", "-version",
                    "--collect-only", "--co", "--fixtures", "--fixtures-per-test",
                    "--list-tests", "--dry-run",
                }
                if any(
                    token in no_execution_options
                    or token.startswith(("--help=", "--version="))
                    for token in lowered_tokens
                ):
                    return False
                if not isinstance(actual_command, str) or classify_verification_command(actual_command) != receipt.evidence_type:
                    return False
            binding_fields = {
                "project_alias": receipt.criterion,
                "project_config_digest": expected_project_config_digest,
                "configured_command_sha256": configured_digest,
                "caller_arguments_sha256": arguments_digest,
                "command_sha256": command_digest,
                "project_environment_sha256": environment_digest,
            }
            expected_binding = hashlib.sha256(
                json.dumps(binding_fields, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            if proof.get("project_execution_binding_sha256") != expected_binding:
                return False
        if require_execution_provenance and receipt.command_id:
            if (
                not callable(command_execution_record_lookup)
                or not trusted_repository_root
            ):
                return False
            try:
                canonical_root = str(
                    Path(trusted_repository_root).expanduser().resolve(strict=False)
                )
                execution_record = command_execution_record_lookup(
                    receipt.command_id,
                    task_id=receipt.task_id,
                    repository_root=canonical_root,
                )
            except Exception:
                return False
            if not isinstance(execution_record, Mapping):
                return False
            receipt_sha256 = hashlib.sha256(
                json.dumps(
                    receipt.to_dict(), sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()
            root_sha256 = hashlib.sha256(canonical_root.encode("utf-8")).hexdigest()
            project_fields = (
                "project_alias",
                "project_config_digest",
                "project_environment_sha256",
                "project_execution_binding_sha256",
            )
            if (
                execution_record.get("schema") != "command_execution_record.v2"
                or execution_record.get("command_id") != receipt.command_id
                or execution_record.get("task_id") != receipt.task_id
                or execution_record.get("owner") != receipt.owner
                or (expected_owner and execution_record.get("owner") not in owners)
                or execution_record.get("criterion") != receipt.criterion
                or execution_record.get("evidence_id") != receipt.evidence_id
                or execution_record.get("receipt_sha256") != receipt_sha256
                or execution_record.get("command_sha256") != proof.get("command_sha256")
                or execution_record.get("evidence_type") != receipt.evidence_type
                or execution_record.get("repository_root") != canonical_root
                or execution_record.get("repository_root_sha256") != root_sha256
                or execution_record.get("repository_revision") != receipt.repository_revision
                or execution_record.get("mutation_generation") != receipt.mutation_generation
                or execution_record.get("configured_command_sha256", "") != proof.get("configured_command_sha256", "")
                or execution_record.get("caller_arguments_sha256", "") != proof.get("caller_arguments_sha256", "")
                or type(execution_record.get("exit_code")) is not int
                or execution_record.get("exit_code") != 0
                or execution_record.get("cached") is not False
                or proof.get("cached") is not False
                or any(
                    execution_record.get(name, "") != proof.get(name, "")
                    for name in project_fields
                )
            ):
                return False
        result = proof.get("result")
        return bool(
            proof.get("kind") == "work_command_verification"
            and proof.get("criterion") == receipt.criterion
            and proof.get("command_id") == receipt.command_id
            and bool(receipt.command_id)
            and type(proof.get("exit_code")) is int
            and proof.get("exit_code") == 0
            and isinstance(result, Mapping)
            and result.get("success") is True
            and type(result.get("exit_code")) is int
            and result.get("exit_code") == 0
        )
    criteria = proof.get("criteria")
    source_review_matches = (
        proof.get("kind") == "work_source_review"
        and "verification" not in proof
        and isinstance(criteria, list)
        and all(isinstance(item, str) for item in criteria)
        and receipt.criterion in criteria
    )
    if not source_review_matches or "criterion_scoped" not in proof:
        return source_review_matches
    scopes = proof.get("criterion_input_sha256")
    model_review = proof.get("model_review")
    return bool(
        proof["criterion_scoped"] is True
        and criteria == [receipt.criterion]
        and isinstance(model_review, Mapping)
        and model_review.get("criterion") == receipt.criterion
        and model_review.get("passed") is True
        and isinstance(scopes, Mapping)
        and set(scopes) == {receipt.criterion}
        and _valid_criterion_hashes(scopes[receipt.criterion])
    )


def _valid_criterion_hashes(inputs: object) -> TypeGuard[Mapping[str, str]]:
    return isinstance(inputs, Mapping) and 0 < len(inputs) <= 512 and all(
        type(path) is str and 0 < len(path) <= 360
        and "\\" not in path and not path.startswith("/") and not re.match(r"^[A-Za-z]:", path)
        and all(part not in {"", ".", ".."} for part in path.split("/"))
        and type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
        for path, digest in inputs.items()
    )


def _receipt_inputs_unchanged(
    receipt: VerificationReceipt, artifact_store: Any | None, root: str | Path,
    execution_config: Mapping[str, Any] | None,
) -> bool:
    """Reuse old proof only when its exact criterion-scoped files still match."""
    if artifact_store is None or not str(root or "").strip():
        return False
    try:
        artifact = artifact_store.get(receipt.evidence_id, max_chars=50_000)
        command_evidence = receipt.evidence_type in {"test", "benchmark"}
        artifact_kind = "command_verification" if command_evidence else "source_review"
        proof_kind = "work_command_verification" if command_evidence else "work_source_review"
        if (not isinstance(artifact, Mapping) or artifact.get("success") is not True
                or artifact.get("artifact_id") != receipt.evidence_id
                or artifact.get("kind") != artifact_kind
                or artifact.get("next_offset") is not None
                or not isinstance(artifact.get("text"), str)):
            return False
        text = artifact["text"]
        if "art_" + hashlib.sha256((artifact_kind + "\0" + text).encode("utf-8")).hexdigest()[:24] != receipt.evidence_id:
            return False
        proof = json.loads(text)
        if (not isinstance(proof, Mapping) or proof.get("kind") != proof_kind
                or proof.get("passed") is not True or proof.get("task_id") != receipt.task_id
                or proof.get("owner") != receipt.owner
                or proof.get("repository_revision") != receipt.repository_revision
                or proof.get("mutation_generation") != receipt.mutation_generation
                or (proof_kind == "work_source_review" and "verification" in proof)):
            return False
        if command_evidence and (
            proof.get("criterion") != receipt.criterion
            or proof.get("command_id") != receipt.command_id
            or proof.get("command_classification") != receipt.evidence_type
            or type(proof.get("exit_code")) is not int or proof.get("exit_code") != 0
        ):
            return False
        scopes = proof.get("criterion_input_sha256")
        inputs = scopes.get(receipt.criterion) if isinstance(scopes, Mapping) else None
        if not _valid_criterion_hashes(inputs):
            return False
        base = Path(root).resolve(strict=True)
        if not isinstance(execution_config, Mapping):
            return False
        from .execution_source_context import criterion_review_paths

        expected_paths = criterion_review_paths(execution_config, receipt.criterion, str(base))
        if expected_paths is None or set(inputs) != set(expected_paths):
            return False
        from .repo_tools import RepositoryTools

        total_bytes = 0
        for relative, expected in inputs.items():
            candidate = base / relative
            before = RepositoryTools._resolve_inventory_path_safe_with_stat(
                base, candidate, resolved_base=base,
            )
            if before is None or not os.path.isfile(candidate) or before[2].st_size > 512_000:
                return False
            total_bytes += int(before[2].st_size)
            if total_bytes > 32_000_000:
                return False
            with candidate.open("rb") as stream:
                content = stream.read(512_001)
            after = RepositoryTools._resolve_inventory_path_safe_with_stat(
                base, candidate, resolved_base=base,
            )
            if (len(content) > 512_000 or after is None
                    or any(getattr(after[2], field) != getattr(before[2], field)
                           for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns"))
                    or hashlib.sha256(content).hexdigest() != expected):
                return False
        return True
    except (OSError, ValueError, TypeError, UnicodeError, RecursionError, json.JSONDecodeError):
        return False


class VerificationStore:
    def __init__(
        self,
        state_store: AgentStateStore,
        *,
        task_store: Any | None = None,
        artifact_store: Any | None = None,
        evidence_store: Any | None = None,
    ) -> None:
        self.state_store = state_store
        self.task_store = task_store
        self.artifact_store = artifact_store
        self.evidence_store = evidence_store
        self.command_execution_record_lookup: Any | None = None
        self.active_task_operation_count_lookup: Any | None = None
        self.require_execution_provenance = False
        if task_store is not None:
            set_verification_store = getattr(task_store, "set_verification_store", None)
            if callable(set_verification_store):
                set_verification_store(self)
            else:
                task_store.verification_store = self
        # The verification schema is part of the task profile even when the
        # caller does not attach task-completion integration callbacks.
        if task_store is None:
            from .agent_tasks import TaskStore

            TaskStore(state_store)
        self._lock = threading.RLock()
        self._initialized = False
        self._init_tables()
        self._reconcile_task_outbox(raise_on_error=False)

    def set_command_execution_record_lookup(self, lookup: Any | None) -> None:
        """Install the trusted CommandBroker scope-checking provenance lookup."""
        self.command_execution_record_lookup = lookup if callable(lookup) else None
        self.require_execution_provenance = True

    def set_active_task_operation_count_lookup(self, lookup: Any | None) -> None:
        """Install the task-bound async job registry lookup for progress projection."""
        self.active_task_operation_count_lookup = lookup if callable(lookup) else None

    def _init_tables(self) -> None:
        if self._initialized or not self.state_store.enabled:
            return
        with self._lock:
            if self._initialized or not self.state_store.enabled:
                return
            self.state_store._ensure_schema()
            def _setup() -> None:
                con = connect_sqlite(self.state_store.db_path)
                try:
                    from .sqlite_support import validate_durable_schema

                    validate_durable_schema(
                        con,
                        self.state_store.db_path,
                        {
                            "agent_verification_receipts": [
                                ("receipt_id", "TEXT", 0, 1), ("task_id", "TEXT", 1, 0),
                                ("criterion", "TEXT", 1, 0), ("change_intent_id", "TEXT", 1, 0),
                                ("evidence_id", "TEXT", 1, 0), ("command_id", "TEXT", 1, 0),
                                ("repository_revision", "TEXT", 1, 0), ("observed_at", "REAL", 1, 0),
                                ("expires_at", "REAL", 0, 0), ("passed", "INTEGER", 1, 0),
                                ("details", "TEXT", 1, 0),
                            ],
                            "agent_change_intents": [
                                ("change_id", "TEXT", 0, 1), ("task_id", "TEXT", 1, 0),
                                ("affected_paths", "TEXT", 1, 0), ("affected_symbols", "TEXT", 1, 0),
                                ("expected_impact", "TEXT", 1, 0),
                                ("rollback_description", "TEXT", 1, 0), ("created_at", "REAL", 1, 0),
                            ],
                            "agent_outcomes": [
                                ("outcome_id", "TEXT", 0, 1), ("change_id", "TEXT", 1, 0),
                                ("task_id", "TEXT", 1, 0), ("kind", "TEXT", 1, 0),
                                ("actor", "TEXT", 1, 0), ("details", "TEXT", 1, 0),
                                ("created_at", "REAL", 1, 0),
                            ],
                        },
                        complete_groups=(
                            ("agent_verification_receipts", "agent_change_intents", "agent_outcomes"),
                        ),
                        required_if_event_kinds={
                            "agent_verification_receipts": ("verification.%",),
                            "agent_change_intents": ("change.%",),
                            "agent_outcomes": ("outcome.%",),
                        },
                    )
                    with write_transaction(
                        con,
                        max_duration_seconds=5.0,
                        rollback_label="agent verification schema initialization",
                    ):
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_verification_receipts (
                                receipt_id TEXT PRIMARY KEY,
                                task_id TEXT NOT NULL,
                                criterion TEXT NOT NULL,
                                change_intent_id TEXT NOT NULL,
                                evidence_id TEXT NOT NULL,
                                command_id TEXT NOT NULL,
                                repository_revision TEXT NOT NULL,
                                observed_at REAL NOT NULL,
                                expires_at REAL,
                                passed INTEGER NOT NULL,
                                details TEXT NOT NULL
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_verif_task
                            ON agent_verification_receipts (task_id, criterion, observed_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_verif_task_observed
                            ON agent_verification_receipts (task_id, observed_at DESC);
                            """
                        )
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_verification_task_outbox (
                                receipt_id TEXT PRIMARY KEY,
                                task_id TEXT NOT NULL,
                                criterion TEXT NOT NULL,
                                status TEXT NOT NULL DEFAULT 'pending',
                                created_at REAL NOT NULL,
                                completed_at REAL
                            );
                            """
                        )
                        con.execute(
                            "CREATE INDEX IF NOT EXISTS idx_agent_verif_task_outbox_pending "
                            "ON agent_verification_task_outbox(status, created_at)"
                        )
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_change_intents (
                                change_id TEXT PRIMARY KEY,
                                task_id TEXT NOT NULL,
                                affected_paths TEXT NOT NULL,
                                affected_symbols TEXT NOT NULL,
                                expected_impact TEXT NOT NULL,
                                rollback_description TEXT NOT NULL,
                                created_at REAL NOT NULL
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_change_task
                            ON agent_change_intents (task_id);
                            """
                        )
                        con.execute(
                            """
                            CREATE TABLE IF NOT EXISTS agent_outcomes (
                                outcome_id TEXT PRIMARY KEY,
                                change_id TEXT NOT NULL,
                                task_id TEXT NOT NULL,
                                kind TEXT NOT NULL,
                                actor TEXT NOT NULL,
                                details TEXT NOT NULL,
                                created_at REAL NOT NULL
                            );
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_outcomes_task
                            ON agent_outcomes (task_id);
                            """
                        )
                        con.execute(
                            """
                            CREATE INDEX IF NOT EXISTS idx_agent_outcomes_change
                            ON agent_outcomes (change_id);
                            """
                        )
                finally:
                    con.close()
            with self.state_store._schema_init_lock:
                retry_busy(_setup, retries=5, base_delay_seconds=0.02)
            self._initialized = True

    def _same_task_database(self) -> bool:
        return bool(
            self.task_store is not None
            and self.task_store.state_store.db_path.resolve()
            == self.state_store.db_path.resolve()
        )
    def _reconcile_task_outbox(
        self, *, receipt_id: str = "", raise_on_error: bool = False
    ) -> int:
        if not self.state_store.enabled or self.task_store is None:
            return 0
        with self._lock:
            def _pending() -> list[tuple[str, str, str]]:
                with closing(connect_sqlite(self.state_store.db_path)) as con:
                    if receipt_id:
                        rows = con.execute(
                            "SELECT receipt_id, task_id, criterion "
                            "FROM agent_verification_task_outbox "
                            "WHERE status = 'pending' AND receipt_id = ? ORDER BY created_at",
                            (receipt_id,),
                        ).fetchall()
                    else:
                        rows = con.execute(
                            "SELECT receipt_id, task_id, criterion "
                            "FROM agent_verification_task_outbox "
                            "WHERE status = 'pending' ORDER BY created_at"
                        ).fetchall()
                    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]

            rows = retry_busy(_pending, retries=5, base_delay_seconds=0.02)
            completed = 0
            for pending_receipt_id, task_id, criterion in rows:
                try:
                    self.task_store.add_verification_receipt(
                        task_id, criterion, pending_receipt_id
                    )

                    def _mark_complete() -> int:
                        con = connect_sqlite(
                            self.state_store.db_path,
                            isolation_level=None,
                            timeout_seconds=0.25,
                        )
                        try:
                            with write_transaction(
                                con, max_duration_seconds=2.0,
                                rollback_label="verification outbox completion",
                            ):
                                cur = con.execute(
                                    "UPDATE agent_verification_task_outbox "
                                    "SET status = 'completed', completed_at = ? "
                                    "WHERE receipt_id = ? AND status = 'pending'",
                                    (time.time(), pending_receipt_id),
                                )
                                return int(cur.rowcount)
                        finally:
                            con.close()

                    completed += retry_busy(
                        _mark_complete, retries=5, base_delay_seconds=0.02
                    )
                except Exception:
                    if raise_on_error:
                        raise
            return completed
    def record_in_transaction(
        self,
        con: Any,
        receipt: VerificationReceipt,
        *,
        event: AgentEvent | None = None,
        update_task: bool = True,
    ) -> list[AgentEvent]:
        """Write receipt event/projection and optional same-store task projection atomically."""
        if not self.state_store.enabled:
            raise RuntimeError("verification storage is disabled")
        if not str(receipt.task_id or "").strip():
            raise ValueError("verification receipt requires task_id")
        if not str(receipt.criterion or "").strip():
            raise ValueError("verification receipt requires criterion")
        if receipt.passed and not str(receipt.evidence_id or "").strip():
            raise ValueError("passed verification receipt requires evidence_id")
        if receipt.passed and self.artifact_store is not None and not _receipt_evidence_matches(
            receipt,
            self.artifact_store,
            expected_owner=receipt.owner,
            require_repository_revision=bool(receipt.repository_revision),
            evidence_store=self.evidence_store,
        ):
            raise ValueError("passed verification receipt requires matching trusted evidence")
        if update_task and self.task_store is not None and not self._same_task_database():
            raise ValueError("transactional task receipt projection requires a shared database")
        stored_details = dict(receipt.details)
        stored_details["_verification_receipt"] = {
            "schema": VERIFICATION_RECEIPT_METADATA_SCHEMA,
            "owner": receipt.owner,
            "mutation_generation": receipt.mutation_generation,
            "evidence_type": receipt.evidence_type,
        }
        stored_details_json = json_dumps(stored_details)
        normalized_details = json.loads(stored_details_json)
        existing = con.execute(
            """
            SELECT task_id, criterion, change_intent_id, evidence_id,
                   command_id, repository_revision, observed_at, expires_at,
                   passed, details
            FROM agent_verification_receipts
            WHERE receipt_id = ?
            """,
            (receipt.receipt_id,),
        ).fetchone()
        if existing is not None:
            try:
                existing_details = json.loads(existing[9] or "{}")
            except (TypeError, ValueError):
                existing_details = None
            existing_values = tuple(existing)
            existing_content = existing_values[:8] + (bool(existing_values[8]), existing_details)
            incoming_content = (
                receipt.task_id,
                receipt.criterion,
                receipt.change_intent_id,
                receipt.evidence_id,
                receipt.command_id,
                receipt.repository_revision,
                receipt.observed_at,
                receipt.expires_at,
                bool(receipt.passed),
                normalized_details,
            )
            if existing_content != incoming_content:
                raise ValueError("verification receipt ID reused with conflicting content")
        event = event or AgentEvent.create(
            stream_id=f"verification:{receipt.task_id}",
            kind="verification.receipt_recorded",
            payload=receipt.to_dict(),
            idempotency_key=f"rcpt_{receipt.receipt_id}",
            actor=receipt.owner or "verifier",
        )
        # Store rows round-trip through JSON; normalize tuples and other JSON
        # containers before the ordered publisher verifies the committed event.
        event = replace(event, payload=json.loads(json_dumps(event.payload)))
        append_in_transaction = getattr(self.state_store, "append_in_transaction", None)
        if not callable(append_in_transaction):
            raise VerificationStoreIntegrationError(
                "state store has no public event append transaction API"
            )
        persisted = append_in_transaction(con, event, strict_idempotency=True)
        if persisted.error or persisted.event is None:
            raise RuntimeError(persisted.error or "verification event could not be stored")
        con.execute(
            """
            INSERT INTO agent_verification_receipts (
                receipt_id, task_id, criterion, change_intent_id, evidence_id,
                command_id, repository_revision, observed_at, expires_at,
                passed, details
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(receipt_id) DO UPDATE SET
                expires_at = excluded.expires_at,
                passed = excluded.passed,
                details = excluded.details
            """,
            (
                receipt.receipt_id, receipt.task_id, receipt.criterion,
                receipt.change_intent_id, receipt.evidence_id, receipt.command_id,
                receipt.repository_revision, receipt.observed_at, receipt.expires_at,
                1 if receipt.passed else 0, stored_details_json,
            ),
        )
        published: list[AgentEvent] = []
        if not persisted.duplicate:
            published.append(persisted.event)
        if update_task and self.task_store is not None and receipt.passed:
            add_receipt_in_transaction = getattr(
                self.task_store, "add_verification_receipt_in_transaction", None
            )
            if callable(add_receipt_in_transaction):
                task_state, task_event = add_receipt_in_transaction(
                    con, receipt.task_id, receipt.criterion, receipt.receipt_id
                )
            else:
                raise VerificationStoreIntegrationError(
                    "task store has no public verification receipt transaction API"
                )
            if task_state is not None and task_event is not None:
                published.append(
                    replace(task_event, payload=json.loads(json_dumps(task_event.payload)))
                )
        return published

    def record(
        self, receipt: VerificationReceipt, *, update_task: bool = True
    ) -> VerificationReceipt:
        if not self.state_store.enabled:
            return receipt
        if update_task and not receipt.owner and self.task_store is not None:
            task = self.task_store.get(receipt.task_id)
            if task is not None and task.owner:
                receipt = replace(receipt, owner=task.owner)
        if not str(receipt.task_id or "").strip():
            raise ValueError("verification receipt requires task_id")
        if not str(receipt.criterion or "").strip():
            raise ValueError("verification receipt requires criterion")
        if receipt.passed and not str(receipt.evidence_id or "").strip():
            raise ValueError("passed verification receipt requires evidence_id")
        if receipt.passed and self.artifact_store is not None and not _receipt_evidence_matches(
            receipt,
            self.artifact_store,
            expected_owner=receipt.owner,
            require_repository_revision=bool(receipt.repository_revision),
            evidence_store=self.evidence_store,
        ):
            raise ValueError("passed verification receipt requires matching trusted evidence")
        if receipt.passed and self.require_execution_provenance:
            task = self.task_store.get(receipt.task_id) if self.task_store is not None else None
            state_data = getattr(getattr(task, "checkpoint", None), "state_data", {}) or {}
            try:
                from .verification_rules import _task_execution_root
                from .repository_scope import canonical_repository_root
                from .agent_tasks import _task_scope_root

                trusted_root = _task_scope_root(task) if task is not None else ""
                if task is not None and self.task_store is not None:
                    execution_root = _task_execution_root(self.task_store, task)
                    if execution_root and str(execution_root) != trusted_root:
                        trusted_root = str(canonical_repository_root(str(execution_root)))
            except (ImportError, AttributeError, TypeError, ValueError):
                trusted_root = ""
            if (
                task is None
                or not receipt.command_id
                or not receipt.owner
                or getattr(task, "owner", None) != receipt.owner
                or not trusted_root
                or not isinstance(state_data, Mapping)
                or not callable(self.command_execution_record_lookup)
                or self.artifact_store is None
                or not _receipt_evidence_matches(
                    receipt,
                    self.artifact_store,
                    expected_owner=receipt.owner,
                    require_repository_revision=True,
                    evidence_store=self.evidence_store,
                    command_execution_record_lookup=self.command_execution_record_lookup,
                    trusted_repository_root=trusted_root,
                    require_execution_provenance=True,
                )
            ):
                raise ValueError("passed verification receipt requires authentic broker execution provenance")
        self._init_tables()
        self._reconcile_task_outbox(raise_on_error=False)
        event = AgentEvent.create(
            stream_id=f"verification:{receipt.task_id}",
            kind="verification.receipt_recorded",
            payload=receipt.to_dict(),
            idempotency_key=f"rcpt_{receipt.receipt_id}",
            actor=receipt.owner or "verifier",
        )
        same_task_database = bool(update_task and self._same_task_database())

        def _save_transaction(con: Any) -> list[AgentEvent]:
            with write_transaction(
                con, max_duration_seconds=2.0, rollback_label="verification receipt save"
            ):
                published = self.record_in_transaction(
                    con, receipt, event=event, update_task=same_task_database
                )
                if update_task and self.task_store is not None and receipt.passed and not same_task_database:
                    con.execute(
                        "INSERT INTO agent_verification_task_outbox "
                        "(receipt_id, task_id, criterion, status, created_at) "
                        "VALUES (?, ?, ?, 'pending', ?) "
                        "ON CONFLICT(receipt_id) DO NOTHING",
                        (receipt.receipt_id, receipt.task_id, receipt.criterion, time.time()),
                    )
                return published

        def _do_save() -> list[AgentEvent]:
            con = connect_sqlite(self.state_store.db_path, isolation_level=None)
            try:
                ordered_publication = getattr(
                    self.state_store, "ordered_event_publication", None
                )
                if not callable(ordered_publication):
                    raise VerificationStoreIntegrationError(
                        "state store has no ordered event publication API"
                    )
                with ordered_publication(con) as publish_committed:
                    published_events = retry_busy(
                        lambda: _save_transaction(con),
                        retries=5,
                        base_delay_seconds=0.02,
                    )
                    publish_committed(published_events)
                    return published_events
            finally:
                con.close()

        _do_save()

        if update_task and self.task_store is not None and receipt.passed and not same_task_database:
            try:
                self._reconcile_task_outbox(receipt_id=receipt.receipt_id, raise_on_error=True)
            except Exception as exc:
                raise RuntimeError(
                    f"verification receipt persisted; task receipt projection reconciliation required: {exc}"
                ) from exc

        return receipt

    def record_change(self, change: ChangeIntent) -> ChangeIntent:
        if not self.state_store.enabled:
            return change
        self._init_tables()
        event = AgentEvent.create(
            stream_id=f"change:{change.task_id}",
            kind="change.intended",
            payload=change.to_dict(),
            idempotency_key=f"chg_{change.change_id}",
            actor="agent",
        )
        expected = (
            change.task_id,
            json_dumps(list(change.affected_paths)),
            json_dumps(list(change.affected_symbols)),
            change.expected_impact,
            change.rollback_description,
            change.created_at,
        )
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            saved = con.execute(
                "SELECT task_id, affected_paths, affected_symbols, expected_impact, rollback_description, created_at "
                "FROM agent_change_intents WHERE change_id = ?",
                (change.change_id,),
            ).fetchone()
        existing_event = self.state_store.event_by_idempotency_key(
            event.stream_id, event.idempotency_key
        )
        if saved is not None or existing_event is not None:
            if (
                saved is None
                or existing_event is None
                or tuple(saved) != expected
                or existing_event.kind != event.kind
                or existing_event.payload != event.payload
            ):
                raise ValueError("change_id already belongs to different change intent")
            return change
        # Advance freshness before publishing the intent. If this CAS fails,
        # callers cannot proceed with the repository mutation. If event
        # persistence later fails, the extra invalidation is conservative.
        if self.task_store is not None and change.task_id:
            try:
                task = self.task_store.get(change.task_id)
                if task is not None:
                    current_sd = dict(task.checkpoint.state_data or {})
                    old_generation = current_sd.get("mutation_generation", 0)
                    if type(old_generation) is not int or old_generation < 0:
                        raise ValueError("task mutation_generation is invalid")
                    generation = old_generation + 1
                    current_sd["mutation_generation"] = generation
                    execution_config = task.contract.slo_profile.get("verified_execution")
                    selective = False
                    if isinstance(execution_config, Mapping):
                        from .execution_inventory import check_repository_scope
                        from .agent_tasks import _task_scope_root
                        from .verified_execution import (
                            MUTATION_FRESHNESS_KEY,
                            mutation_affected_criteria,
                        )

                        criteria = tuple(task.contract.acceptance_criteria)
                        criterion_generations = _trusted_criterion_mutation_generations(
                            current_sd, criteria, old_generation,
                        )
                        if criterion_generations is None:
                            criterion_generations = {criterion: old_generation for criterion in criteria}
                        impacted: set[str] | None = None
                        root = _task_scope_root(task)
                        if root:
                            try:
                                scope = check_repository_scope(
                                    execution_config, root,
                                    reviewer_public_keys=getattr(
                                        getattr(self, "task_store", None), "problem_reviewer_public_keys", {},
                                    ),
                                    requester_id=task.owner,
                                )
                            except (OSError, RuntimeError, TypeError, ValueError):
                                scope = {"complete": False}
                            if scope.get("complete") is True:
                                impacted = mutation_affected_criteria(
                                    criteria, execution_config,
                                    change.affected_paths, change.affected_symbols,
                                    repository_root=root,
                                )
                        if impacted is None:
                            impacted = set(criteria)
                        for criterion in impacted:
                            criterion_generations[criterion] = generation
                        current_sd[MUTATION_FRESHNESS_KEY] = {
                            "generation": generation,
                            "criteria": criterion_generations,
                        }
                        selective = True
                    affected = list(dict.fromkeys(list(task.checkpoint.affected_paths or ()) + list(change.affected_paths or ())))
                    new_chk = replace(task.checkpoint, affected_paths=tuple(affected), state_data=current_sd)
                    self.task_store.checkpoint(
                        change.task_id, new_chk, actor="agent",
                        idempotency_key=f"chg_gen_{change.change_id}_{generation}",
                        expected_revision=task.updated_at,
                        _allow_server_mutation_freshness_refresh=selective,
                    )
            except KeyError:
                pass
        def _do_save(con: Any) -> list[AgentEvent]:
            published: list[AgentEvent] = []
            with write_transaction(
                con, max_duration_seconds=5.0, rollback_label="verification change intent"
            ):
                appended = self.state_store.append_in_transaction(
                    con, event, strict_idempotency=True
                )
                if appended.error or appended.event is None:
                    raise RuntimeError(appended.error or "change intent append returned no persisted event")
                if not appended.duplicate and appended.event:
                    published.append(appended.event)
                con.execute(
                    """
                    INSERT OR IGNORE INTO agent_change_intents (
                        change_id, task_id, affected_paths, affected_symbols,
                        expected_impact, rollback_description, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        change.change_id,
                        change.task_id,
                        json_dumps(list(change.affected_paths)),
                        json_dumps(list(change.affected_symbols)),
                        change.expected_impact,
                        change.rollback_description,
                        change.created_at,
                    ),
                )
                saved = con.execute(
                    "SELECT task_id, affected_paths, affected_symbols, expected_impact, rollback_description, created_at "
                    "FROM agent_change_intents WHERE change_id = ?",
                    (change.change_id,),
                ).fetchone()
                if not saved or tuple(saved) != expected:
                    raise ValueError("change_id already belongs to different change intent")
            return published
        con = connect_sqlite(self.state_store.db_path, isolation_level=None)
        try:
            with self.state_store.ordered_event_publication(con) as publish_committed:
                published = retry_busy(
                    lambda: _do_save(con), retries=5, base_delay_seconds=0.02
                )
                publish_committed(published)
        finally:
            con.close()
        return change

    def record_outcome(self, outcome: OutcomeRecord) -> OutcomeRecord:
        if not self.state_store.enabled:
            return outcome
        self._init_tables()
        event = AgentEvent.create(
            stream_id=f"outcome:{outcome.change_id or outcome.task_id or 'global'}",
            kind="outcome.recorded",
            payload=outcome.to_dict(),
            idempotency_key=f"outc_{outcome.outcome_id}",
            actor=outcome.actor,
        )
        expected = (
            outcome.change_id,
            outcome.task_id,
            outcome.kind,
            outcome.actor,
            json_dumps(outcome.details),
            outcome.created_at,
        )
        def _do_save(con: Any) -> list[AgentEvent]:
            published: list[AgentEvent] = []
            with write_transaction(
                con, max_duration_seconds=5.0, rollback_label="verification outcome"
            ):
                appended = self.state_store.append_in_transaction(
                    con, event, strict_idempotency=True
                )
                if appended.error or appended.event is None:
                    raise RuntimeError(appended.error or "verification outcome append returned no persisted event")
                if not appended.duplicate and appended.event:
                    published.append(appended.event)
                con.execute(
                    """
                    INSERT OR IGNORE INTO agent_outcomes (
                        outcome_id, change_id, task_id, kind, actor, details, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        outcome.outcome_id,
                        outcome.change_id,
                        outcome.task_id,
                        outcome.kind,
                        outcome.actor,
                        json_dumps(outcome.details),
                        outcome.created_at,
                    ),
                )
                saved = con.execute(
                    "SELECT change_id, task_id, kind, actor, details, created_at "
                    "FROM agent_outcomes WHERE outcome_id = ?",
                    (outcome.outcome_id,),
                ).fetchone()
                if not saved or tuple(saved) != expected:
                    raise ValueError("outcome_id already belongs to different outcome")
            return published
        con = connect_sqlite(self.state_store.db_path, isolation_level=None)
        try:
            with self.state_store.ordered_event_publication(con) as publish_committed:
                published = retry_busy(
                    lambda: _do_save(con), retries=5, base_delay_seconds=0.02
                )
                publish_committed(published)
        finally:
            con.close()
        return outcome

    def completion(
        self,
        task_id: str,
        now: float | None = None,
        *,
        include_consistency: bool = False,
        consistency_guard: Any | None = None,
        repository_revision: str = "",
        current_revision: str = "",
        current_mutation_generation: int | None = None,
        verification_rules: (
            bool | tuple[str, ...] | list[str] | Mapping[str, bool | tuple[str, ...]] | None
        ) = None,
        configured_criteria: tuple[str, ...] | list[str] | None = None,
        configured_commands: Mapping[str, Any] | None = None,
        project_config_digest: str = "",
        configured_environment_sha256: Mapping[str, str] | None = None,
        project_root: str | Path = "",
        warnings: Any = (),
        mappings: Any = (),
        records: Any = (),
        consistency: Mapping[str, Any] | None = None,
        obligation_offset: int = 0,
        obligation_limit: int = 12,
        _waiver_capability: _CompletionWaiverCapability | None = None,
    ) -> CompletionResult:
        from .verified_execution import MAX_PREVIEW

        if type(obligation_offset) is not int or not 0 <= obligation_offset <= (1 << 31) - 1:
            raise ValueError("obligation page bounds are invalid")
        if type(obligation_limit) is not int or not 1 <= obligation_limit <= MAX_PREVIEW:
            raise ValueError("obligation page bounds are invalid")
        wants_consistency = bool(include_consistency or consistency_guard is not None or consistency is not None)
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return CompletionResult(
                task_id=task_id,
                complete=False,
                satisfied_criteria=(),
                unsatisfied_criteria=(),
                stale_criteria=(),
                receipts=(),
                consistency=dict(consistency) if isinstance(consistency, Mapping) and wants_consistency else {},
                waiver_state="blocked" if _waiver_capability is not None else "not_requested",
                hard_blockers=("verification_storage_unavailable",) if _waiver_capability is not None else (),
            )
        self._init_tables()
        current_time = float(time.time() if now is None else now)
        task_state = None
        required_criteria: list[str] = []
        task_missing = False
        if self.task_store is not None:
            task_state = self.task_store.get(task_id)
            if task_state:
                required_criteria = list(task_state.contract.acceptance_criteria)
            else:
                task_missing = True
        state_data = task_state.checkpoint.state_data if task_state else {}
        trusted_current_revision = str(current_revision or repository_revision or "").strip()
        expected_revision = trusted_current_revision
        expected_generation = int(
            state_data.get("mutation_generation", 0)
            if current_mutation_generation is None
            else current_mutation_generation
        )
        criterion_generations = _trusted_criterion_mutation_generations(
            state_data, required_criteria, expected_generation,
        )
        expected_owner = str(task_state.owner or "").strip() if task_state else ""
        adopted_owners = _adopted_proof_owners(self.state_store, task_id, expected_owner)
        valid_owners = {expected_owner, *adopted_owners} - {""}

        from .repository_scope import canonical_repository_root

        trusted_repository_root = _trusted_task_repository_root(self.task_store, task_state)
        if project_root and str(canonical_repository_root(str(project_root))) != trusted_repository_root:
            raise ValueError("project_root conflicts with the server-managed task scope")
        waiver_requested = _waiver_capability is not None
        waiver_valid_at_start = bool(
            waiver_requested
            and task_state is not None
            and self.task_store is not None
            and _completion_waiver_capability_matches(
                _waiver_capability,
                self.task_store,
                task_state,
                task_id=task_id,
                repository_root=trusted_repository_root,
                repository_revision=trusted_current_revision,
                mutation_generation=expected_generation,
            )
        )
        repo_bound = bool(
            trusted_repository_root
            or (task_state and task_state.context.repository_id)
            or (task_state and task_state.checkpoint.affected_paths)
        )
        has_trusted_current_revision = bool(trusted_current_revision)
        revisionless_waiver = waiver_valid_at_start and not has_trusted_current_revision

        def _fetch_receipts() -> list[Any]:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                cur = con.execute(
                    """
                    SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                           command_id, repository_revision, observed_at, expires_at,
                           passed, details
                    FROM agent_verification_receipts
                    WHERE task_id = ?
                    ORDER BY observed_at DESC
                    """,
                    (task_id,),
                )
                return cur.fetchall()

        rows = retry_busy(_fetch_receipts, retries=5, base_delay_seconds=0.02)

        latest_by_criterion: dict[str, VerificationReceipt] = {}
        latest_receipts: list[VerificationReceipt] = []
        recent_receipts: list[VerificationReceipt] = []
        for row in rows:
            r = _stored_receipt(row)
            if len(recent_receipts) < 128:
                recent_receipts.append(r)
            previous = latest_by_criterion.get(r.criterion)
            if previous is None:
                latest_by_criterion[r.criterion] = r
                latest_receipts.append(r)
            elif r.observed_at == previous.observed_at:
                # The evaluator must see conflicting receipts at the latest timestamp.
                latest_receipts.append(r)

        visible_receipts = tuple(
            receipt
            for receipt in latest_by_criterion.values()
            if not expected_owner or receipt.owner in valid_owners
        )
        target_criteria = required_criteria
        from .verified_execution import contract_evidence_types

        gated = evaluate_completion_receipts(
            task_id,
            target_criteria,
            tuple(latest_receipts),
            owner=expected_owner,
            valid_owners=valid_owners,
            repository_revision=expected_revision,
            mutation_generation=expected_generation,
            criterion_mutation_generations=criterion_generations,
            mapped_receipt_ids=(task_state.verification_receipts if task_state else None),
            artifact_store=self.artifact_store,
            require_repository_revision=repo_bound and has_trusted_current_revision,
            verification_rules=verification_rules,
            configured_criteria=configured_criteria,
            configured_commands=configured_commands,
            configured_environment_sha256=configured_environment_sha256,
            project_config_digest=project_config_digest,
            project_root=project_root,
            command_execution_record_lookup=self.command_execution_record_lookup,
            trusted_repository_root=trusted_repository_root,
            require_execution_provenance=self.require_execution_provenance,
            now=current_time,
            evidence_store=self.evidence_store,
            required_evidence_types=contract_evidence_types(task_state.contract) if task_state else None,
            execution_config=(
                task_state.contract.slo_profile.get("verified_execution", {})
                if task_state and isinstance(task_state.contract.slo_profile, Mapping) else None
            ),
            _waiver_capability=_waiver_capability if waiver_valid_at_start else None,
        )
        if repo_bound and not has_trusted_current_revision and not revisionless_waiver:
            gated = CompletionResult(
                task_id=task_id,
                complete=False,
                satisfied_criteria=(),
                unsatisfied_criteria=tuple(required_criteria),
                stale_criteria=tuple(),
                receipts=visible_receipts,
                hard_blockers=("trusted_repository_revision_unavailable",),
            )
        elif task_missing:
            gated = CompletionResult(
                task_id=task_id,
                complete=False,
                satisfied_criteria=(),
                unsatisfied_criteria=tuple(dict.fromkeys(
                    receipt.criterion for receipt in visible_receipts
                )),
                stale_criteria=tuple(),
                receipts=visible_receipts,
                hard_blockers=("task_not_found",),
            )
        satisfied = list(gated.satisfied_criteria)
        unsatisfied = list(gated.unsatisfied_criteria)
        stale = list(gated.stale_criteria)
        unverified = list(gated.unverified_criteria)
        hard_blockers = list(gated.hard_blockers)
        is_complete = gated.complete
        if task_state is not None and "_pending_fenced_work" in state_data:
            hard_blockers.append("pending_fenced_work")
            is_complete = False

        audit: dict[str, Any] = dict(consistency) if isinstance(consistency, Mapping) else {}
        if wants_consistency and not audit and consistency_guard is not None:
            auditor = getattr(consistency_guard, "completion_audit", None)
            if callable(auditor):
                try:
                    audit = dict(auditor(
                        criteria=target_criteria,
                        receipts=visible_receipts,
                        warnings=warnings,
                        mappings=mappings,
                        records=records,
                        repository_revision=expected_revision,
                        current_revision=expected_revision,
                    ) or {})
                except Exception:
                    audit = {}

        execution: dict[str, Any] = {}
        from .verified_execution import EXECUTION_KEY, consecutive_failed_verifications, evidence_progress, execution_projection

        if task_state is not None and EXECUTION_KEY in task_state.contract.slo_profile:
            from .execution_problems import PROBLEM_STATE_KEY, problem_confirmation_dependencies, project_problems

            problem_registry = task_state.checkpoint.state_data.get(PROBLEM_STATE_KEY, {})
            if not has_trusted_current_revision and not revisionless_waiver:
                hard_blockers.append("trusted_repository_revision_unavailable")
                is_complete = False
            from .execution_steering import revision_proof_cutoffs

            cutoffs = revision_proof_cutoffs(state_data.get("contract_history", []))
            retired_receipts = {
                receipt.criterion for receipt in visible_receipts
                if receipt.criterion in satisfied and receipt.criterion in cutoffs
                and receipt.observed_at <= cutoffs[receipt.criterion]
            }
            if retired_receipts:
                satisfied = [criterion for criterion in satisfied if criterion not in retired_receipts]
                stale = list(dict.fromkeys((*stale, *sorted(retired_receipts))))
                hard_blockers.append("contract_receipts_retired")
                is_complete = False

            problems = project_problems(
                problem_registry,
                satisfied=satisfied,
                receipts={receipt.criterion: receipt for receipt in visible_receipts},
                current_owner=expected_owner,
            )
            blocking_criteria = set(problems["blocking_criteria"])
            execution = execution_projection(
                required_criteria, task_state.contract.slo_profile[EXECUTION_KEY],
                satisfied=[criterion for criterion in satisfied if criterion not in blocking_criteria],
                unsatisfied=list(dict.fromkeys((*unsatisfied, *sorted(blocking_criteria)))),
                stale=stale,
                receipt_ids={receipt.criterion: receipt.receipt_id for receipt in visible_receipts},
                receipt_gate_complete=is_complete, blockers=task_state.checkpoint.blockers,
                receipt_observed_at={receipt.criterion: receipt.observed_at for receipt in visible_receipts},
                include_verified_criteria=True,
                confirmation_dependencies=problem_confirmation_dependencies(problem_registry),
                blocking_criteria=sorted(blocking_criteria),
                obligation_offset=obligation_offset,
                obligation_limit=obligation_limit,
            )
            if retired_receipts:
                execution["revision_stale_criteria"] = sorted(retired_receipts)
            effective = set(execution.pop("verified_criteria"))
            dependency_stale = set(execution.get("dependency_stale_criteria", []))
            invalidated = set(satisfied) - effective
            if invalidated:
                satisfied = [criterion for criterion in satisfied if criterion in effective]
                stale = list(dict.fromkeys((*stale, *sorted(dependency_stale))))
                unsatisfied = list(dict.fromkeys((*unsatisfied, *sorted(invalidated - dependency_stale))))
                hard_blockers.append("execution_criteria_invalidated")
                is_complete = False
            # A valid individual receipt is insufficient to close a problem
            # when its prerequisite chain is no longer verified.
            problems = project_problems(
                problem_registry,
                satisfied=satisfied,
                receipts={receipt.criterion: receipt for receipt in visible_receipts},
                current_owner=expected_owner,
            )
            blocking_criteria = set(problems["blocking_criteria"])
            execution["problems"] = problems
            from .execution_inventory import check_repository_scope

            scope_check = check_repository_scope(
                task_state.contract.slo_profile[EXECUTION_KEY], trusted_repository_root,
                code_index=getattr(self, "code_index", None),
                reviewer_public_keys=getattr(
                    getattr(self, "task_store", None), "problem_reviewer_public_keys", {},
                ),
                requester_id=task_state.owner,
            )
            if scope_check:
                execution["scope_check"] = scope_check
                execution["inventory"]["authority"] = (
                    "server_checked_changes" if task_state.contract.slo_profile[EXECUTION_KEY]["inventory"].get("scope") == "changes"
                    else "server_checked_repository"
                )
                if not scope_check["complete"]:
                    execution["ready_for_completion_attempt"] = False
                    hard_blockers.append("repository_scope_incomplete")
                    is_complete = False
            if task_state.contract.slo_profile[EXECUTION_KEY].get("knowledge_guard"):
                from .execution_knowledge_guard import knowledge_consistency

                knowledge = knowledge_consistency(trusted_repository_root, trusted_current_revision)
                execution["knowledge_check"] = knowledge
                if not has_trusted_current_revision or knowledge["complete"] is not True:
                    execution["ready_for_completion_attempt"] = False
                    hard_blockers.append(
                        "knowledge_guard_revision_unavailable"
                        if not has_trusted_current_revision
                        else "knowledge_guard_incomplete"
                    )
                    is_complete = False
            if problems["blocking_open"]:
                execution["ready_for_completion_attempt"] = False
                hard_blockers.append("open_execution_problems")
            if task_state.checkpoint.blockers:
                hard_blockers.append("checkpoint_blockers")
            is_complete = is_complete and not task_state.checkpoint.blockers and not problems["blocking_open"]
            next_obligation = execution.get("next_obligation")
            repeated_failures = consecutive_failed_verifications(
                recent_receipts, criterion=next_obligation["criterion"], now=current_time,
                repository_revision=expected_revision, mutation_generation=expected_generation,
                valid_owners=valid_owners,
            ) if isinstance(next_obligation, dict) else 0
            from .execution_progress import (
                checkpoint_churn_count, repeated_checkpoint_count, repeated_checkpoint_cycle_count,
                repeated_completion_attempt_count,
            )
            task_event_store = getattr(getattr(self, "task_store", None), "state_store", None)
            active_operation_count = None
            lookup_active_operations = getattr(self, "active_task_operation_count_lookup", None)
            if callable(lookup_active_operations):
                try:
                    count = lookup_active_operations(task_id)
                    if type(count) is int and count >= 0:
                        active_operation_count = count
                except (OSError, RuntimeError, TypeError, ValueError):
                    pass

            execution["progress"] = evidence_progress(
                repeated_failure_count=repeated_failures,
                repeated_checkpoint_count=repeated_checkpoint_count(task_state, now=current_time),
                repeated_checkpoint_cycle_count=repeated_checkpoint_cycle_count(task_state, now=current_time),
                checkpoint_churn_count=checkpoint_churn_count(task_state, now=current_time),
                repeated_completion_attempt_count=repeated_completion_attempt_count(
                    task_event_store, task_state, repository_revision=expected_revision,
                    now=current_time,
                ),
                blocking_problem_count=problems.get("blocking_open", 0),
                checkpoint_blocker_count=len(task_state.checkpoint.blockers),
                active_operation_count=active_operation_count,
                scope_drift=(isinstance(execution.get("scope_check"), dict)
                             and execution["scope_check"].get("status") in {
                                 "scope_changed", "semantic_impact_changed", "partition_manifest_changed",
                             }),
                scope_incomplete=(isinstance(execution.get("scope_check"), dict)
                                  and execution["scope_check"].get("complete") is not True),
                knowledge_incomplete=(isinstance(execution.get("knowledge_check"), dict)
                                      and execution["knowledge_check"].get("complete") is not True),
                created_at=task_state.created_at, now=current_time,
                active=task_state.status.value in {"active", "verifying"}, complete=is_complete,
                observed_receipt_times=[receipt.observed_at for receipt in visible_receipts
                                        if receipt.criterion in satisfied and receipt.criterion not in blocking_criteria],
            )
            execution["contract_revision"] = task_state.checkpoint.state_data.get("contract_revision", 1)
            migration_state = task_state.checkpoint.state_data.get("vee_migration")
            if (isinstance(migration_state, dict)
                    and migration_state.get("requires_recontract") is True):
                hard_blockers.append("migration_requires_recontract")
                execution["migration_recovery"] = {
                    "required": True,
                    "reason": "The update migrated this task with placeholder evidence types.",
                    "action": (
                        "The task owner must review every criterion and set its evidence_type "
                        "to source_review, test, or benchmark through a revision-checked graph change. "
                        "The placeholder source_review value is not proof."
                    ),
                }
            from .execution_critic import CRITIC_REVIEW_STATE_KEY, project_critic_review

            stored_critic_review = task_state.checkpoint.state_data.get(CRITIC_REVIEW_STATE_KEY)
            projected_critic_review = None
            if stored_critic_review is not None:
                try:
                    projected_critic_review = project_critic_review(
                        stored_critic_review, task_id=task_id,
                        repository_revision=expected_revision,
                        mutation_generation=expected_generation,
                        contract_revision=execution["contract_revision"],
                    )
                    execution["critic_review"] = projected_critic_review
                except (TypeError, ValueError):
                    projected_critic_review = {
                        "status": "invalid", "identity_verified": False,
                        "reviewer_identity": "unknown", "repository_revision": "unknown",
                        "reason": "stored critic review failed server validation; request a fresh independent critic review",
                        "findings": [],
                    }
                    execution["critic_review"] = projected_critic_review
            from .execution_critic import critic_review_gate

            critic_required = task_state.contract.slo_profile[EXECUTION_KEY].get(
                "require_independent_critic", False,
            )
            critic_ready, critic_blocker = critic_review_gate(critic_required, projected_critic_review)
            if critic_required and not has_trusted_current_revision:
                critic_ready = False
                critic_blocker = "trusted repository revision is required for independent critic review"
            execution["critic_review_required"] = critic_required
            if not critic_ready:
                execution["critic_review_blocker"] = critic_blocker
                execution["ready_for_completion_attempt"] = False
                hard_blockers.append("critic_review_blocked")
                is_complete = False
        if waiver_requested:
            waiver_still_valid = bool(
                waiver_valid_at_start
                and task_state is not None
                and self.task_store is not None
                and _completion_waiver_capability_matches(
                    _waiver_capability,
                    self.task_store,
                    task_state,
                    task_id=task_id,
                    repository_root=trusted_repository_root,
                    repository_revision=trusted_current_revision,
                    mutation_generation=expected_generation,
                )
            )
            if not waiver_still_valid:
                hard_blockers.append("completion_waiver_capability_invalid")
            hard_blockers = list(dict.fromkeys(hard_blockers))
            unverified = list(dict.fromkeys(unverified))
            if is_complete and waiver_still_valid:
                waiver_state = "not_requested"
            elif (
                waiver_still_valid
                and not hard_blockers
                and bool(unverified)
                and set(unverified) == set(unsatisfied + stale)
            ):
                waiver_state = "waived"
                is_complete = False
            else:
                if not hard_blockers:
                    hard_blockers.append("completion_not_waivable")
                waiver_state = "blocked"
                is_complete = False
        else:
            waiver_state = "not_requested"
        return CompletionResult(
            task_id=task_id,
            complete=is_complete,
            satisfied_criteria=tuple(satisfied),
            unsatisfied_criteria=tuple(unsatisfied),
            stale_criteria=tuple(stale),
            receipts=visible_receipts,
            consistency=audit,
            execution=execution,
            waiver_state=waiver_state,
            unverified_criteria=tuple(unverified),
            hard_blockers=tuple(dict.fromkeys(hard_blockers)),
        )

    def receipt_for_command(self, task_id: str, command_id: str) -> VerificationReceipt | None:
        """Read one unambiguous canonical receipt for an exact task and command."""
        if not task_id or not re.fullmatch(r"[0-9a-f]{32}", command_id):
            return None
        self._init_tables()
        with closing(connect_sqlite(self.state_store.db_path)) as con:
            rows = con.execute(
                """SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                          command_id, repository_revision, observed_at, expires_at, passed, details
                   FROM agent_verification_receipts WHERE task_id=? AND command_id=? LIMIT 2""",
                (task_id, command_id),
            ).fetchall()
        if len(rows) != 1:
            return None
        try:
            return _stored_receipt(rows[0])
        except (ValueError, TypeError):
            return None

    def receipt_history_page(self, task_id: str, *, offset: int, limit: int) -> dict[str, Any]:
        from .verified_execution import MAX_PREVIEW

        task_key = str(task_id or "").strip()
        if not task_key:
            raise ValueError("task_id required")
        if type(offset) is not int or not 0 <= offset <= (1 << 31) - 1:
            raise ValueError("receipt history offset is invalid")
        if type(limit) is not int or not 1 <= limit <= MAX_PREVIEW:
            raise ValueError("receipt history limit is invalid")
        self._init_tables()

        def _fetch() -> tuple[Any, list[Any]]:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                con.execute("BEGIN")
                summary = con.execute(
                    """
                    SELECT COUNT(*), MIN(receipt_id), MAX(receipt_id), MAX(observed_at)
                    FROM agent_verification_receipts WHERE task_id = ?
                    """,
                    (task_key,),
                ).fetchone()
                rows = con.execute(
                    """
                    SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                           command_id, repository_revision, observed_at, expires_at,
                           passed, details
                    FROM agent_verification_receipts
                    WHERE task_id = ?
                    ORDER BY observed_at DESC, receipt_id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (task_key, limit, offset),
                ).fetchall()
                return summary, rows

        summary, rows = retry_busy(_fetch, retries=5, base_delay_seconds=0.02)
        total = int(summary[0])
        receipts = [_stored_receipt(row).to_dict() for row in rows]
        next_offset = offset + len(receipts) if offset + len(receipts) < total else None
        snapshot_id = hashlib.sha256(json_dumps({
            "count": total,
            "oldest_receipt_id": summary[1],
            "newest_receipt_id": summary[2],
            "latest_observed_at": summary[3],
        }).encode("utf-8")).hexdigest()
        return {
            "success": True,
            "task_id": task_key,
            "offset": offset,
            "limit": limit,
            "total": total,
            "has_more": next_offset is not None,
            "next_offset": next_offset,
            "snapshot_id": snapshot_id,
            "receipts": receipts,
        }

    def export_receipts(
        self,
        task_id: str,
        *,
        format: str = "markdown",
    ) -> dict[str, Any]:
        task_key = str(task_id or "").strip()
        fmt = str(format or "markdown").strip().lower()
        if not task_key:
            return {
                "success": False,
                "error": "task_id required",
                "task_id": "",
                "count": 0,
                "output": "",
                "format": fmt,
            }
        if not self.state_store.enabled or not self.state_store.db_path.exists():
            return {
                "success": False,
                "error": "state store not available",
                "task_id": task_key,
                "count": 0,
                "output": "",
                "format": fmt,
            }
        self._init_tables()

        def _fetch() -> list[Any]:
            with closing(connect_sqlite(self.state_store.db_path)) as con:
                cur = con.execute(
                    """
                    SELECT receipt_id, task_id, criterion, change_intent_id, evidence_id,
                           command_id, repository_revision, observed_at, expires_at,
                           passed, details
                    FROM agent_verification_receipts
                    WHERE task_id = ?
                    ORDER BY observed_at ASC
                    """,
                    (task_key,),
                )
                return cur.fetchall()

        rows = retry_busy(_fetch, retries=5, base_delay_seconds=0.02)
        receipts: list[VerificationReceipt] = []
        for row in rows:
            r = _stored_receipt(row)
            receipts.append(r)

        if fmt == "trailers":
            lines = [f"Verified-by: {r.criterion} ({r.receipt_id})" for r in receipts]
            output = "\n".join(lines)
        elif fmt == "markdown":
            header = [
                f"### Verification Receipts for Task `{task_key}`",
                "",
                "| Criterion | Status | Evidence | Revision | Command | Receipt ID |",
                "|---|---|---|---|---|---|",
            ]
            rows_md = []
            for r in receipts:
                status = "PASSED" if r.passed else "FAILED"
                ev_str = f"`{r.evidence_id}`" if r.evidence_id else "-"
                rev_str = f"`{r.repository_revision[:12]}`" if r.repository_revision else "-"
                cmd_str = f"`{r.command_id}`" if r.command_id else "-"
                rcpt_str = f"`{r.receipt_id}`" if r.receipt_id else "-"
                rows_md.append(f"| {r.criterion} | {status} | {ev_str} | {rev_str} | {cmd_str} | {rcpt_str} |")
            output = "\n".join(header + rows_md)
        elif fmt == "json":
            output = json_dumps([r.to_dict() for r in receipts])
        else:
            return {
                "success": False,
                "error": f"unsupported format: {fmt}",
                "task_id": task_key,
                "count": len(receipts),
                "output": "",
                "format": fmt,
            }

        return {
            "success": True,
            "task_id": task_key,
            "format": fmt,
            "count": len(receipts),
            "output": output,
            "receipts": [r.to_dict() for r in receipts],
        }


def export_verification_receipts(
    store: VerificationStore,
    task_id: str,
    *,
    format: str = "markdown",
) -> dict[str, Any]:
    return store.export_receipts(task_id, format=format)
