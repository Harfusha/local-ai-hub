"""Standalone operator current-state preservation, not an installer transaction.

The normal installer guard is unchanged and still refuses swapping. This
entry point takes the same installation mutex only for the exact bounded
current-state copy, validates the selected immutable pending transaction and
repeated independent owner observations, and invokes the existing V4 copier.
No payload activation, process control, journal mutation, owner adoption,
recovery, resume or restoration. No generic action under the mutex.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Callable

from .current_state_preservation import (
    PreservationError, StopObservation, _WindowsIO, _absolute, _digest_chunks, _require,
    _preserve, _verify, _limits, _target_paths, MANIFEST, PAYLOAD,
)
from .install_identity import (
    InstallIdentity, StateDirectoryLease, STATE_GUARD_NAME, read_install_identity,
    read_state_owner_identity, state_directory_lease,
)
from .file_locks import exclusive_file_update

_SHA = re.compile(r"[0-9a-f]{64}")
_MAX_JOURNAL = 64 * 1024
_MAX_CONFIG = 4 * 1024 * 1024
BLOCKER = "read_only_observation_not_copy_authority"


@dataclass(frozen=True)
class WriterIdentity:
    pid: int
    creation_identity: str
    scope: str  # e.g. MCP stdio / host hook / desktop; no command or secrets


@dataclass(frozen=True)
class WriterObservation:
    identity: WriterIdentity
    disposition: str  # closed / verified_non_writer
    owner_verified: bool
    state_scope_verified: bool
    state_handles_closed: bool
    can_write_state: bool
    respawn_prevented: bool
    alive: bool


@dataclass(frozen=True)
class RuntimeObservation:
    install: InstallIdentity
    state: Path
    manager_disabled: bool
    supervisor_stopped: bool
    hub_stopped: bool
    roster_complete: bool
    writer_admissions_blocked: bool
    writers: tuple[WriterObservation, ...]


@dataclass(frozen=True)
class ConfigBinding:
    # These are independently captured actual effective config source
    # receipts, with the same expansion used to resolve the state path.
    state: Path
    defaults: Path
    config: Path
    runtime: Path
    layer_sha256: tuple[str, str, str | None]  # None only proven absent override
    semantic_revision: str


@dataclass(frozen=True)
class OperatorExpectation:
    install: InstallIdentity
    state: Path
    expected_owner: InstallIdentity | None
    journal: Path
    journal_sha256: str
    config: ConfigBinding
    destination: Path
    candidate_writers: tuple[WriterIdentity, ...]


@dataclass(frozen=True)
class EvidenceReceipt:
    install_id: str
    state: Path
    owner_present: bool
    journal_sha256: str
    destination: Path
    writer_count: int
    evidence_validated: bool = True
    copy_authorized: bool = False
    blocker: str = BLOCKER


def _sha(value: object) -> bool:
    return type(value) is str and _SHA.fullmatch(value) is not None


def _writer_identity(value: WriterIdentity) -> None:
    _require(type(value) is WriterIdentity and type(value.pid) is int and value.pid > 0
             and type(value.creation_identity) is str and 0 < len(value.creation_identity) <= 128
             and all(32 <= ord(ch) < 127 for ch in value.creation_identity)
             and type(value.scope) is str
             and value.scope in {"mcp_stdio", "host_hook", "desktop", "other"},
             "invalid writer identity")


def _runtime(expected: OperatorExpectation, fact: RuntimeObservation) -> None:
    _require(type(fact) is RuntimeObservation and type(fact.install) is InstallIdentity
             and fact.install == expected.install and fact.state == expected.state
             and all(value is True for value in (fact.manager_disabled, fact.supervisor_stopped,
                 fact.hub_stopped, fact.roster_complete, fact.writer_admissions_blocked))
             and type(fact.writers) is tuple, "incomplete stopped-owner evidence")
    identities = expected.candidate_writers
    _require(type(identities) is tuple, "invalid expected writer roster")
    for identity in identities:
        _writer_identity(identity)
    _require(len(set(identities)) == len(identities)
             and len({identity.pid for identity in identities}) == len(identities),
             "ambiguous expected writer roster")
    observed = []
    for row in fact.writers:
        _require(type(row) is WriterObservation, "invalid writer observation")
        _writer_identity(row.identity)
        observed.append(row.identity)
        _require(all(value is True for value in (row.owner_verified, row.state_scope_verified,
                                                 row.state_handles_closed, row.respawn_prevented))
                 and row.can_write_state is False and type(row.alive) is bool,
                 "unverified or potentially writable owner")
        _require((row.disposition == "closed" and row.alive is False)
                 or (row.disposition == "verified_non_writer" and row.alive is True),
                 "unverified writer disposition")
    _require(len(observed) == len(set(observed)) and set(observed) == set(identities),
             "writer roster differs")


def _read_bytes(io, path: Path, limit: int, *, absent_allowed: bool = False) -> bytes | None:
    try:
        node = io.node(path)
    except FileNotFoundError:
        if absent_allowed:
            return None
        raise PreservationError("required evidence file absent") from None
    _require(node.kind == "file" and 0 <= node.size <= limit, "invalid evidence file")
    io.ordinary_streams(path, node)
    receipt: dict = {}
    return b"".join(_digest_chunks(io, path, node, receipt))


def _digest(raw: bytes | None) -> str | None:
    if raw is None:
        return None
    import hashlib
    return hashlib.sha256(raw).hexdigest()


def _journal(io, expected: OperatorExpectation) -> None:
    path, install = expected.journal, expected.install.install_root
    _require(path.name == "transaction.json" and path.parent.parent == install.parent
             and path.parent.name.startswith(f".{install.name}.update-stage-")
             and len(path.parent.name) > len(f".{install.name}.update-stage-"),
             "unexpected transaction journal path")
    _require(_sha(expected.journal_sha256), "invalid expected journal digest")
    raw = _read_bytes(io, path, _MAX_JOURNAL)
    _require(raw is not None and _digest(raw) == expected.journal_sha256,
             "transaction bytes differ")
    def unique(pairs):
        record = {}
        for name, value in pairs:
            _require(name not in record, "duplicate journal key")
            record[name] = value
        return record
    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, UnicodeError) as exc:
        raise PreservationError("invalid transaction journal") from exc
    _require(type(value) is dict and set(value) == {"install", "status"}
             and value["install"] == str(install) and value["status"] == "swapping",
             "unexpected transaction identity or status")


def _config(io, expected: OperatorExpectation, observed: ConfigBinding) -> None:
    binding = expected.config
    _require(type(binding) is ConfigBinding and type(observed) is ConfigBinding
             and observed == binding and binding.state == expected.state
             and binding.config == expected.install.install_root / "config.toml"
             and binding.runtime == expected.install.install_root / "config.runtime.toml"
             and binding.defaults == expected.install.install_root / "defaults.toml"
             and type(binding.layer_sha256) is tuple and len(binding.layer_sha256) == 3
             and _sha(binding.layer_sha256[0]) and _sha(binding.layer_sha256[1])
             and (binding.layer_sha256[2] is None or _sha(binding.layer_sha256[2]))
             and _sha(binding.semantic_revision), "effective configuration evidence differs")
    for index, path in enumerate((binding.defaults, binding.config, binding.runtime)):
        _absolute(path)
        # Proven missing runtime override differs from an empty ordinary file.
        raw = _read_bytes(io, path, _MAX_CONFIG,
                          absent_allowed=index == 2 and binding.layer_sha256[index] is None)
        _require(_digest(raw) == binding.layer_sha256[index], "configuration byte identity differs")


def _identity(lease: StateDirectoryLease | None, expected: OperatorExpectation) -> None:
    if lease is not None:
        _require(isinstance(lease, StateDirectoryLease) and lease.require_active() == expected.state,
                 "normal state lease not active for this path")
    _require(read_install_identity(expected.install.install_root) == expected.install,
             "installation identity differs")
    owner = read_state_owner_identity(expected.state)
    _require(owner == expected.expected_owner and (owner is None or owner == expected.install),
             "current state owner differs or is foreign")


def _destination_absent(io, destination: Path) -> None:
    try:
        io.node(destination)
    except FileNotFoundError:
        return
    raise PreservationError("destination already exists")


def _journal_nodes(io, expected: OperatorExpectation):
    stage, journal = io.node(expected.journal.parent), io.node(expected.journal)
    _require(stage.kind == "dir" and stage.ino > 0 and journal.kind == "file"
             and journal.ino > 0 and 0 < journal.size <= _MAX_JOURNAL,
             "transaction stage or journal not ordinary")
    return stage, journal


def _stage_scope(io, expected: OperatorExpectation) -> None:
    # Preserve only one exactly selected blocked transaction. No recovery
    # discovery/adoption and no use of the install guard to enter an updater.
    install = expected.install.install_root
    parent = install.parent
    prefix = f".{install.name}.update-stage-"
    recovery = f".{install.name}.auto-update-recovery"
    names = io.names(parent)
    _require([n for n in names if n.casefold().startswith(prefix.casefold())] ==
             [expected.journal.parent.name], "unexpected transaction stage roster")
    _require(not any(n.casefold() == recovery.casefold() for n in names),
             "additional update recovery evidence exists")
    _require(io.node(expected.journal.parent).kind == "dir", "transaction stage not ordinary")


def _validate(io, lease: StateDirectoryLease | None, expected: OperatorExpectation,
             observe_runtime: Callable[[], RuntimeObservation],
             observe_config: Callable[[], ConfigBinding],
             verify_private: Callable[[Path], bool], *, require_absent: bool) -> tuple[RuntimeObservation, bool]:
    _require(type(expected) is OperatorExpectation and type(expected.install) is InstallIdentity
             and type(expected.install.install_id) is str and bool(expected.install.install_id.strip()),
             "invalid operator expectation")
    for path in (expected.install.install_root, expected.state, expected.journal, expected.destination):
        _absolute(path)
    _require(not any(expected.destination.is_relative_to(root) or root.is_relative_to(expected.destination)
                     for root in (expected.state, expected.install.install_root, expected.journal.parent)),
             "destination overlaps state, installation or transaction stage")
    install_root = expected.install.install_root
    if expected.destination.is_relative_to(install_root.parent):
        relative = expected.destination.relative_to(install_root.parent)
        if relative.parts:
            first = relative.parts[0].casefold()
            _require(not first.startswith(f".{install_root.name}.update-stage-".casefold())
                     and first != f".{install_root.name}.auto-update-recovery".casefold(),
                     "destination occupies reserved installer recovery namespace")
    _identity(lease, expected)
    state_node = io.node(expected.state)
    parent_node = io.node(expected.destination.parent)
    _require(state_node.kind == parent_node.kind == "dir"
             and state_node.ino > 0 and parent_node.ino > 0
             and state_node.dev != parent_node.dev, "destination parent not independent ordinary volume")
    if require_absent:
        _destination_absent(io, expected.destination)
    _require(verify_private(expected.destination.parent) is True,
             "destination parent privacy unverified")
    journal_nodes = _journal_nodes(io, expected)
    _journal(io, expected)
    _stage_scope(io, expected)
    _config(io, expected, observe_config())
    _runtime(expected, observe_runtime())
    # No success on stale scope, drift or lease loss during callbacks.
    _journal(io, expected)
    _stage_scope(io, expected)
    _config(io, expected, observe_config())
    fact = observe_runtime()
    _runtime(expected, fact)
    private = verify_private(expected.destination.parent)
    _require(private is True
             and io.node(expected.state) == state_node
             and io.node(expected.destination.parent) == parent_node,
             "source or destination evidence changed")
    if require_absent:
        _destination_absent(io, expected.destination)
    _journal(io, expected)
    _stage_scope(io, expected)
    _config(io, expected, expected.config)
    _require(_journal_nodes(io, expected) == journal_nodes, "transaction identity changed")
    _identity(lease, expected)
    if lease is not None:
        _require(lease.require_active() == expected.state, "state lease changed during observation")
    return fact, private


def observe_operator_evidence(lease: StateDirectoryLease, expected: OperatorExpectation,
                              observe_runtime: Callable[[], RuntimeObservation],
                              observe_config: Callable[[], ConfigBinding],
                              verify_private: Callable[[Path], bool]) -> EvidenceReceipt:
    """Read-only pre-copy observation; successful validation grants no authority."""
    _require(isinstance(lease, StateDirectoryLease), "normal state lease required")
    _validate(_WindowsIO(), lease, expected, observe_runtime, observe_config,
              verify_private, require_absent=True)
    return EvidenceReceipt(expected.install.install_id, expected.state,
                           expected.expected_owner is not None, expected.journal_sha256,
                           expected.destination, len(expected.candidate_writers))


def _lock_nodes(io, expected: OperatorExpectation):
    install = expected.install.install_root
    mutex = install.with_name(f".{install.name}.hub-install.lock")
    guard = expected.state / STATE_GUARD_NAME
    nodes = []
    for path in (mutex, guard):
        try:
            node = io.node(path)
        except FileNotFoundError:
            raise PreservationError("existing regular lock file required") from None
        _require(node.kind == "file" and node.ino > 0 and node.size > 0,
                 "existing regular nonempty lock file required")
        nodes.append(node)
    return tuple(nodes)


def _run(io, expected: OperatorExpectation,
         observe_runtime: Callable[[], RuntimeObservation],
         observe_config: Callable[[], ConfigBinding], verify_private: Callable[[Path], bool],
         approved_links: dict[str, str], *, max_entries: int, max_bytes: int, reserve_bytes: int,
         install_mutex, state_lease) -> dict:
    # No new lock or destination on an initial failed observation.
    _require(type(expected) is OperatorExpectation and type(approved_links) is dict,
             "invalid operator expectation or approved link roster")
    _limits(max_entries, max_bytes, reserve_bytes)
    _target_paths(expected.state, approved_links)
    links = dict(approved_links)
    _validate(io, None, expected, observe_runtime, observe_config, verify_private,
              require_absent=True)
    lock_nodes = _lock_nodes(io, expected)
    journal_nodes = _journal_nodes(io, expected)
    def anchors() -> None:
        _require(_lock_nodes(io, expected) == lock_nodes, "lock file identity changed")
        _require(_journal_nodes(io, expected) == journal_nodes, "transaction identity changed")
    install_root = expected.install.install_root
    mutex_path = install_root.with_name(f".{install_root.name}.hub-install")
    # Same underlying mutex as installation_update_lock. This is a separate
    # exact copy-only operation, NOT a wrapper around arbitrary install work.
    with install_mutex(mutex_path, timeout=2):
        anchors()
        _validate(io, None, expected, observe_runtime, observe_config, verify_private,
                  require_absent=True)
        anchors()
        with state_lease(expected.state) as lease:
            anchors()
            _require(isinstance(lease, StateDirectoryLease), "normal state lease required")
            initial = _validate(io, lease, expected, observe_runtime, observe_config,
                                verify_private, require_absent=True)
            anchors()

            def stop_observation(observation: tuple[RuntimeObservation, bool]) -> StopObservation:
                fact, private = observation
                return StopObservation(
                    fact.install, fact.state, expected.journal_sha256, expected.destination,
                    private, fact.manager_disabled, fact.supervisor_stopped, fact.hub_stopped,
                    fact.roster_complete and fact.writer_admissions_blocked
                    and all(row.can_write_state is False for row in fact.writers),
                )

            def observe() -> StopObservation:
                anchors()
                fact = _validate(io, lease, expected, observe_runtime, observe_config,
                                 verify_private, require_absent=False)
                anchors()
                return stop_observation(fact)

            receipt = _preserve(io, lease, stop_observation(initial), observe,
                                expected.destination, links, verify_private=verify_private,
                                max_entries=max_entries, max_bytes=max_bytes,
                                reserve_bytes=reserve_bytes)
            _require(type(receipt) is dict and receipt.get("current_bytes_verified") is True
                     and receipt.get("preupdate_snapshot") is False
                     and receipt.get("restore_authorized") is False
                     and receipt.get("snapshot") == str(expected.destination)
                     and _sha(receipt.get("manifest_sha256")), "invalid current preservation receipt")
            manifest = _verify(io, expected.destination, receipt["manifest_sha256"],
                               max_entries=max_entries, max_bytes=max_bytes)
            _require(manifest["install_id"] == expected.install.install_id
                     and manifest["state"] == str(expected.state)
                     and manifest["pending_journal_sha256"] == expected.journal_sha256
                     and manifest["state_owner"] == (None if expected.expected_owner is None
                                                    else expected.expected_owner.install_id),
                     "independent preservation scope differs")
            # Recheck the final destination ACL closure after the independent
            # byte verification, not only the parent or inherited assumption.
            for path in (expected.destination, expected.destination / MANIFEST,
                         *(expected.destination / PAYLOAD / rel for rel in manifest["directories"]),
                         *(expected.destination / PAYLOAD / rel for rel in manifest["files"])):
                _require(verify_private(path) is True, "final preservation privacy changed")
            _validate(io, lease, expected, observe_runtime, observe_config, verify_private,
                      require_absent=False)
            anchors()
            return receipt


def preserve_operator_current_state(expected: OperatorExpectation,
                                    observe_runtime: Callable[[], RuntimeObservation],
                                    observe_config: Callable[[], ConfigBinding],
                                    verify_private: Callable[[Path], bool],
                                    approved_links: dict[str, str], *, max_entries: int,
                                    max_bytes: int, reserve_bytes: int) -> dict:
    """Exact current-copy only; caller supplies independently observed facts.

    No CLI, launcher, generic operation callback, state-owner or journal writer.
    Must only be used by a reviewed authorized operator with explicit ongoing
    writer and ACL evidence. Existing ordinary nonempty lock files are required;
    their normal lock-only bookkeeping is the only allowed source-side effect.
    The ordinary install guard remains unchanged.
    """
    return _run(_WindowsIO(), expected, observe_runtime, observe_config, verify_private,
                approved_links, max_entries=max_entries, max_bytes=max_bytes,
                reserve_bytes=reserve_bytes, install_mutex=exclusive_file_update,
                state_lease=state_directory_lease)
