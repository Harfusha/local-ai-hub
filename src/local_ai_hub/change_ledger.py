"""Local change observation and operator-declared review ledger.

Content identity is not authorship. An annotation is not a trusted verification
receipt, a write lease, or permission to omit independent review.
"""
from __future__ import annotations

import hashlib
import re
import stat
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

_HEX = re.compile(r"[0-9a-f]{64}")
_MAX_ATOMS = 256
_MAX_RETAINED = 10000


def _current(plan: dict[str, Any]) -> tuple[str, str, dict[str, tuple[str, str]]]:
    root, rev = plan.get("root"), plan.get("observed_change_set_id")
    if (plan.get("success") is not True or plan.get("comparison") is not None
            or plan.get("git_visible_observation_complete") is not True
            or plan.get("inventory_scope") != "git_visible_changes"
            or not isinstance(root, str) or not isinstance(rev, str) or not _HEX.fullmatch(rev)):
        raise ValueError("Complete worktree observation required")
    atoms: dict[str, tuple[str, str]] = {}
    for group in plan.get("clusters", []):
        for change in group.get("changes", []):
            for atom in change.get("atoms", []):
                aid, path, scope = atom.get("atom_id"), change.get("path"), atom.get("scope")
                if (not isinstance(aid, str) or not _HEX.fullmatch(aid) or aid in atoms
                        or not isinstance(path, str) or scope not in {"staged", "unstaged", "untracked"}):
                    raise ValueError("Invalid atom observation")
                atoms[aid] = (path, scope)
    if len(atoms) > _MAX_ATOMS:
        raise ValueError("Ledger atom budget exceeded")
    return root, rev, atoms


class ChangeLedger:
    def __init__(self, state: Path):
        state.mkdir(parents=True, exist_ok=True)
        self.path = state / "git-change-ledger.sqlite"
        if self.path.is_symlink():
            raise ValueError("Redirecting ledger is not supported")
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS change_atoms_v1 (
                root TEXT NOT NULL, atom TEXT NOT NULL, path TEXT NOT NULL, scope TEXT NOT NULL,
                first_seen REAL NOT NULL, last_seen REAL NOT NULL, revision TEXT NOT NULL,
                PRIMARY KEY(root,atom)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS change_annotations_v1 (
                root TEXT NOT NULL, atom TEXT NOT NULL, actor TEXT NOT NULL, task TEXT NOT NULL,
                status TEXT NOT NULL, revision TEXT NOT NULL, observed REAL NOT NULL,
                PRIMARY KEY(root,atom,actor)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS change_broker_transitions_v1 (
                root TEXT NOT NULL, path TEXT NOT NULL, pre_digest TEXT, pre_mode INTEGER,
                pre_git_sha1 TEXT, pre_git_sha256 TEXT, post_digest TEXT, post_mode INTEGER,
                post_git_sha1 TEXT, post_git_sha256 TEXT, task TEXT NOT NULL, session TEXT NOT NULL,
                attempt TEXT NOT NULL,
                owner TEXT NOT NULL, scope TEXT NOT NULL, lease TEXT NOT NULL, fencing_token INTEGER NOT NULL,
                transaction_id TEXT NOT NULL, observed REAL NOT NULL,
                PRIMARY KEY(root,path)
            )""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=1)
        db.row_factory = sqlite3.Row
        return db

    def observe(self, plan: dict[str, Any]) -> None:
        root, rev, atoms = _current(plan)
        now = time.time()
        with closing(self._connect()) as db, db:
            db.executemany("""INSERT INTO change_atoms_v1 VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(root,atom) DO UPDATE SET last_seen=excluded.last_seen, revision=excluded.revision""",
                [(root, aid, path, scope, now, now, rev) for aid, (path, scope) in atoms.items()])
            db.execute("""DELETE FROM change_atoms_v1 WHERE root=? AND atom IN (
                SELECT atom FROM change_atoms_v1 WHERE root=? ORDER BY last_seen DESC,atom LIMIT -1 OFFSET ?
            ) AND NOT EXISTS (SELECT 1 FROM change_annotations_v1 a WHERE a.root=change_atoms_v1.root AND a.atom=change_atoms_v1.atom)""",
                       (root, root, _MAX_RETAINED))

    def annotate(self, plan: dict[str, Any], *, expected_revision: str, record: Any) -> dict[str, Any]:
        root, rev, atoms = _current(plan)
        if rev != expected_revision:
            raise ValueError("Observation changed; refresh before annotating")
        if not isinstance(record, dict) or set(record) != {"atom_ids", "actor", "task_id", "status"}:
            raise ValueError("Annotation requires atom_ids, actor, task_id and status")
        ids, actor, task, status = (record[k] for k in ("atom_ids", "actor", "task_id", "status"))
        if (not isinstance(ids, list) or not 1 <= len(ids) <= 64
                or any(not isinstance(a, str) or a not in atoms for a in ids) or len(set(ids)) != len(ids)
                or not isinstance(actor, str) or not actor.strip() or len(actor) > 128
                or not isinstance(task, str) or len(task) > 128
                or any(ord(c) < 32 for c in actor + task)
                or not isinstance(status, str) or status not in {"assigned", "reviewed", "needs_review", "withdrawn"}):
            raise ValueError("Invalid or stale annotation")
        self.observe(plan)
        now = time.time()
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT count(*) FROM change_annotations_v1 WHERE root=?", (root,)).fetchone()[0]
            # Updates of existing declarations must not consume new retention slots.
            marks = ",".join("?" for _ in ids)
            existing = db.execute(
                "SELECT count(*) FROM change_annotations_v1 WHERE root=? AND actor=? AND atom IN (" + marks + ")",
                (root, actor, *ids),
            ).fetchone()[0]
            if count + len(ids) - existing > _MAX_RETAINED:
                raise ValueError("Local annotation retention limit reached")
            db.executemany("""INSERT INTO change_annotations_v1 VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(root,atom,actor) DO UPDATE SET task=excluded.task,status=excluded.status,
                revision=excluded.revision,observed=excluded.observed""",
                [(root, aid, actor, task, status, rev, now) for aid in ids])
        return {"success": True, "annotated_atom_count": len(ids), "observed_change_set_id": rev,
                "status": status, "authority": "operator_declaration_only", "commit_ready": False}

    def record_broker_transitions(
        self, root: str, *, task_id: str, session_id: str, attempt_id: str, transaction_id: str,
        owner_id: str, scope_id: str, lease_id: str, fencing_token: int,
        authorized_paths: tuple[str, ...], files: dict[str, tuple[Any, Any]],
    ) -> int:
        """Persist endpoints from an already-committed, server-fenced broker import."""
        from .work_fencing import is_safe_lease_path

        if (not isinstance(root, str) or not root or "\0" in root
                or not all(isinstance(v, str) and 0 < len(v) <= 256 and "\0" not in v
                           for v in (task_id, session_id, attempt_id, transaction_id, owner_id, scope_id, lease_id))
                or type(fencing_token) is not int or fencing_token <= 0):
            raise ValueError("Invalid broker transition identity")
        if (not Path(root).is_absolute() or len(files) > 256
                or not isinstance(authorized_paths, (tuple, list)) or len(authorized_paths) > 256):
            raise ValueError("Invalid broker transition scope")
        if any(not isinstance(path, str) or not is_safe_lease_path(path) or "\\" in path
               for path in authorized_paths):
            raise ValueError("Invalid broker authorized path")
        allowed = set(authorized_paths)
        now = time.time()
        rows = []
        for path, (before, after) in files.items():
            if not is_safe_lease_path(path) or "\\" in path or path not in allowed:
                raise ValueError("Broker transition is outside its authorized path scope")
            endpoints = []
            for snapshot in (before, after):
                content, mode = snapshot.content, snapshot.mode
                if content is None:
                    if mode is not None:
                        raise ValueError("Absent broker endpoint cannot have a mode")
                    endpoints.append((None, None, None, None))
                elif isinstance(content, bytes) and type(mode) is int:
                    framed = b"blob " + str(len(content)).encode("ascii") + b"\0" + content
                    endpoints.append((hashlib.sha256(content).hexdigest(), stat.S_IMODE(mode),
                                      hashlib.sha1(framed, usedforsecurity=False).hexdigest(),
                                      hashlib.sha256(framed).hexdigest()))
                else:
                    raise ValueError("Broker endpoint must contain bytes and a file mode, or be absent")
            rows.append((root, path, *endpoints[0], *endpoints[1], task_id, session_id, attempt_id,
                         owner_id, scope_id, lease_id, fencing_token, transaction_id, now))
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany("DELETE FROM change_broker_transitions_v1 WHERE root=? AND path=?",
                           [(root, path) for path in files])
            db.executemany("INSERT INTO change_broker_transitions_v1 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.execute("DELETE FROM change_broker_transitions_v1 WHERE observed<?", (now - 7 * 86400,))
            db.execute("""DELETE FROM change_broker_transitions_v1 WHERE rowid IN (
                SELECT rowid FROM change_broker_transitions_v1 ORDER BY observed DESC,rowid DESC LIMIT -1 OFFSET 2048
            )""")
        return len(rows)

    def attach_broker_transitions(self, plan: dict[str, Any]) -> None:
        """Link exact broker endpoints to matching current Git atoms; never claim authorship."""
        from .change_untracked import observe_untracked

        root, _, atoms = _current(plan)
        paths = sorted({path for path, _ in atoms.values()})
        records = {}
        if paths:
            marks = ",".join("?" for _ in paths)
            with closing(self._connect()) as db:
                records = {row["path"]: row for row in db.execute(
                    "SELECT * FROM change_broker_transitions_v1 WHERE root=? AND path IN (" + marks + ") "
                    "AND observed>=? ORDER BY path", (root, *paths, time.time() - 7 * 86400)
                ).fetchall()}
        matches: dict[str, dict[str, Any]] = {}
        for path in sorted(records)[:8]:
            row = records[path]
            matches[path] = {
                "task_id": row["task"], "session_id": row["session"], "attempt_id": row["attempt"],
                "owner_id": row["owner"], "scope_id": row["scope"], "lease_id": row["lease"],
                "fencing_token": row["fencing_token"], "transaction_id": row["transaction_id"],
                "preimage_digest": row["pre_digest"], "postimage_digest": row["post_digest"],
                "preimage_mode": row["pre_mode"], "postimage_mode": row["post_mode"],
                "observed_at": row["observed"],
                "authorship_proven": False,
            }
        linked_paths: set[str] = set()
        for group in plan.get("clusters", []):
            group_paths: set[str] = set()
            for change in group.get("changes", []):
                record = matches.get(change["path"])
                if record is None:
                    continue
                source_row = records[change["path"]]
                for atom in change.get("atoms", []):
                    exact = False
                    if atom.get("scope") == "untracked" and record["preimage_digest"] is None:
                        try:
                            metadata, _ = observe_untracked(root, change["path"])
                        except (OSError, ValueError):
                            continue
                        exact = (metadata["content_kind"] == "regular"
                                 and metadata["content_digest"] == record["postimage_digest"]
                                 and metadata["observed_mode"] == record["postimage_mode"]
                                 and atom.get("content_digest") == record["postimage_digest"]
                                 and atom.get("observed_mode") == record["postimage_mode"])
                        if exact:
                            atom["trusted_instrumentation"] = {
                                **record, "relation": "exact_untracked_atom_endpoints", "preimage": "absent",
                            }
                    elif (atom.get("scope") in {"staged", "unstaged"}
                          and atom.get("endpoint_matchable") is True
                          and record["preimage_mode"] == record["postimage_mode"]):
                        before_oid = atom.get("preimage_blob_oid")
                        after_oid = atom.get("postimage_blob_oid")
                        if (isinstance(before_oid, str) and isinstance(after_oid, str)
                                and len(before_oid) == len(after_oid) and len(before_oid) in {40, 64}
                                and all(char in "0123456789abcdef" for char in before_oid + after_oid)):
                            suffix = "sha1" if len(before_oid) == 40 else "sha256"
                            before_matches = (record["preimage_digest"] is None
                                              if set(before_oid) == {"0"}
                                              else source_row[f"pre_git_{suffix}"] == before_oid)
                            after_matches = (record["postimage_digest"] is None
                                             if set(after_oid) == {"0"}
                                             else source_row[f"post_git_{suffix}"] == after_oid)
                            exact = before_matches and after_matches
                        if exact:
                            atom["trusted_instrumentation"] = {
                                **record, "relation": "exact_tracked_atom_endpoints",
                                "preimage_blob_oid": before_oid, "postimage_blob_oid": after_oid,
                            }
                    if exact:
                        provenance = atom.get("provenance")
                        if isinstance(provenance, dict):
                            provenance["instrumentation_status"] = "exact_fenced_broker_transition"
                        linked_paths.add(change["path"])
                        group_paths.add(change["path"])
                        change["broker_transition_candidate"] = {
                            **record, "relation": atom["trusted_instrumentation"]["relation"],
                        }
            group["broker_transition_candidate_paths"] = len(group_paths)
        plan["broker_transition_context"] = {
            "matched_path_count": len(linked_paths), "linked_atom_count": sum(
                1 for group in plan.get("clusters", []) for change in group.get("changes", [])
                for atom in change.get("atoms", []) if "trusted_instrumentation" in atom
            ),
            "candidate_paths_omitted": max(0, len(records) - 8),
            "authorship_proven": False, "verification_reuse_authorized": False,
        }

    def attach(self, plan: dict[str, Any]) -> None:
        root, rev, atoms = _current(plan)
        rows: dict[str, list[dict[str, Any]]] = {}
        if atoms:
            marks = ",".join("?" for _ in atoms)
            with closing(self._connect()) as db:
                records = db.execute("SELECT * FROM change_annotations_v1 WHERE root=? AND atom IN (" + marks + ") ORDER BY atom,actor",
                                     (root, *atoms)).fetchall()
            for row in records:
                if row["status"] == "withdrawn":
                    continue
                rows.setdefault(row["atom"], []).append({
                    "actor": row["actor"], "task_id": row["task"], "status": row["status"],
                    "current_observation": row["revision"] == rev,
                })
        covered = 0
        declared_total = conflicted_total = 0
        for group in plan.get("clusters", []):
            count = current = conflicting = 0
            declared = conflicted = 0
            observed = 0
            for change in group.get("changes", []):
                for atom in change.get("atoms", []):
                    observed += 1
                    notes = rows.get(atom["atom_id"], [])
                    declarations = {(note["actor"], note["task_id"]) for note in notes}
                    conflict = len(declarations) > 1
                    if notes:
                        count += 1
                        declared += 1
                    if any(n["current_observation"] for n in notes):
                        current += 1
                    if conflict:
                        conflicting += 1
                        conflicted += 1
                    atom["local_annotations"] = notes[:4]
                    atom["local_annotations_omitted"] = max(0, len(notes) - 4)
                    atom["provenance"] = {
                        "observation": "git_atom_observed",
                        "classification": "conflicting_declarations" if conflict else "agent_declared" if notes else "unknown",
                        "declaration_count": len(notes),
                        "current_declaration": any(note["current_observation"] for note in notes),
                        "authorship_proven": False,
                        "verification_reuse_authorized": False,
                    }
            covered += current
            declared_total += declared
            conflicted_total += conflicted
            group["local_ledger"] = {"annotated_atoms": count, "current_annotation_atoms": current,
                                     "declared_atoms": declared, "multiple_actor_atoms": conflicting,
                                     "conflicted_declaration_atoms": conflicted,
                                     "unknown_attribution_atoms": observed,
                                     "authority": "operator_declaration_only"}
        plan["local_ledger"] = {"observed_atoms": len(atoms), "current_annotation_atoms": covered,
                                "declared_atoms": declared_total,
                                "conflicted_declaration_atoms": conflicted_total,
                                "unknown_attribution_atoms": len(atoms),
                                "unannotated_or_stale_atoms": len(atoms) - covered,
                                "authoritative_ownership_proven": False, "verification_reuse_authorized": False}


def attach_watcher_candidates(plan: dict[str, Any], preprocessor: Any) -> None:
    """Correlate recent path events with the current observation, not with an actor."""
    root, _, atoms = _current(plan)
    paths = sorted({path for path, _ in atoms.values()})
    if preprocessor is None:
        events = {}
        available = False
    else:
        events = preprocessor.recent_change_events(root, paths)
        available = isinstance(events, dict)
        if not available:
            events = {}
    total = 0
    for group in plan.get("clusters", []):
        matched = 0
        for change in group.get("changes", []):
            event = events.get(change["path"])
            if not isinstance(event, dict) or event.get("event") not in {"created", "modified", "deleted", "moved"}:
                continue
            observed = event.get("observed_at")
            if type(observed) not in {int, float} or not 0 < observed <= time.time() + 1:
                continue
            change["watcher_candidate"] = {"event": event["event"], "observed_at": observed,
                                           "relation": "recent_same_path_only"}
            matched += 1
        group["watcher_candidate_paths"] = matched
        total += matched
    plan["watcher_context"] = {"status": "observed" if available else "unavailable",
                               "candidate_path_count": total, "coverage_complete": False,
                               "authorship_proven": False, "verification_reuse_authorized": False}
