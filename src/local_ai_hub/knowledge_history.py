"""Bounded local Git history for an exact canonical knowledge record."""
from __future__ import annotations

import re
import subprocess
import io
import json
from pathlib import Path
from typing import Any

from .process_utils import clean_git_env, hidden_run_kwargs, run_hidden

_GIT_HISTORY_OUTPUT_BYTES = 256 * 1024
_GIT_HISTORY_OBJECTS = 16  # Eight commits, each compared with its first parent.


def valid_history_branch(branch: str) -> bool:
    return (isinstance(branch, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", branch))
            and ".." not in branch and "//" not in branch and not branch.endswith(("/", ".", ".lock")))


def _followed_paths(root: Path, head: str, relative_path: str) -> dict[str, tuple[str, str]]:
    """Map each followed commit to its path and first-parent path without exposing either."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        raise ValueError("invalid history head")
    result = run_hidden(
        ["git", "--no-pager", "--literal-pathspecs", "log", "--follow", "--find-renames=50%",
         "--no-ext-diff", "--no-textconv", "--no-show-signature", "-n20",
         "--format=%x00%H%x00%ct%x00", "--name-status", "-z", head, "--", relative_path],
        cwd=root, capture_output=True, check=True, timeout=5, env=clean_git_env(),
        max_output_bytes=_GIT_HISTORY_OUTPUT_BYTES, **hidden_run_kwargs(),
    )
    if getattr(result, "stdout_truncated"):
        raise ValueError("Git history output limit")
    if not isinstance(result.stdout, bytes):
        raise ValueError("Invalid Git history output")
    raw = result.stdout.split(b"\0")
    paths = {}
    current = relative_path
    index = 0
    while index < len(raw) and raw[index] == b"":
        index += 1
        if index == len(raw):
            break
        commit = raw[index].decode("ascii")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
            raise ValueError("invalid followed commit")
        if not raw[index + 1].isdigit() or raw[index + 2] != b"":
            raise ValueError("invalid followed metadata")
        status = raw[index + 3].lstrip(b"\n")
        if not re.fullmatch(rb"[AMDT]|[RC][0-9]{1,3}", status):
            raise ValueError("invalid followed status")
        first = raw[index + 4].decode("utf-8")
        if status[:1] in (b"R", b"C"):
            destination = raw[index + 5].decode("utf-8")
            if destination != current:
                raise ValueError("inconsistent followed path")
            paths[commit] = (current, first)
            current = first
            index += 6
        else:
            if first != current:
                raise ValueError("inconsistent followed path")
            paths[commit] = (current, current)
            index += 5
    return paths


def record_history(root: Path, relative_path: str, *, limit: int = 20,
                   branch: str | None = None) -> dict[str, Any]:
    """Return commit metadata only; never expose historical file contents or messages."""
    if not 1 <= limit <= 20 or not relative_path or relative_path.startswith(('/', '-')) or '..' in Path(relative_path).parts:
        raise ValueError("invalid history scope")
    if branch is not None and not valid_history_branch(branch):
        raise ValueError("invalid local branch")

    def git(*args: str) -> bytes:
        result = run_hidden(["git", "--no-pager", "--literal-pathspecs", *args], cwd=root,
                            capture_output=True, check=True, timeout=5, env=clean_git_env(),
                            max_output_bytes=_GIT_HISTORY_OUTPUT_BYTES, **hidden_run_kwargs())
        if getattr(result, "stdout_truncated"):
            raise ValueError("Git history output limit")
        if not isinstance(result.stdout, bytes):
            raise ValueError("Invalid Git history output")
        return result.stdout

    try:
        top = Path(git("rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n")).resolve()
        if top != root.resolve():
            return {"status": "unavailable", "commits": []}
        checkout_head = git("rev-parse", "HEAD").decode("ascii").strip()
        ref = f"refs/heads/{branch}" if branch else "HEAD"
        head = git("rev-parse", "--verify", f"{ref}^{{commit}}").decode("ascii").strip()
        raw = git("log", "--follow", "--find-renames=50%", "--no-ext-diff", "--no-textconv",
                  "--no-show-signature", f"-n{limit + 1}",
                  "--format=%H%x00%ct", head, "--", relative_path).decode("ascii")
        changed = bool(git("status", "--porcelain=v1", "--untracked-files=all", "--", relative_path))
        commits = []
        for line in raw.splitlines():
            commit, timestamp = line.split("\0")
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit) or not timestamp.isdigit():
                raise ValueError("invalid Git history")
            commits.append({"commit": commit, "committed_at": int(timestamp)})
        if (git("rev-parse", "--verify", f"{ref}^{{commit}}").decode("ascii").strip() != head
                or git("rev-parse", "HEAD").decode("ascii").strip() != checkout_head):
            return {"status": "changed", "commits": []}
        return {"status": "available", "head": head, "commits": commits[:limit],
                "truncated": len(commits) > limit, "working_tree_changed": changed,
                "scope": "local_git_ref_ancestry" if branch else "local_git_head_ancestry",
                "branch": branch, "checkout_matches_ref": checkout_head == head,
                "rename_detection": "git_similarity_50_percent"}
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        return {"status": "unavailable", "commits": []}


def record_history_changes(root: Path, relative_path: str, history: dict[str, Any],
                           project_id: str) -> dict[str, Any]:
    """Project bounded, validated record changes without returning Git file contents."""
    from .repo_knowledge import _MAX_BYTES, validate_knowledge_file
    from .repo_knowledge_privacy import contains_private_project_data
    from .repo_plan.schema_validation import RepoPlanValidationError

    commits = history.get("commits", [])[:8]
    if history.get("status") != "available" or not commits:
        return {"status": "unavailable", "changes": []}
    if not re.fullmatch(r"[a-z0-9_./-]+", relative_path) or ".." in relative_path:
        raise ValueError("invalid history path")
    hashes = [entry["commit"] for entry in commits]
    if any(not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit) for commit in hashes):
        raise ValueError("invalid history commit")

    def batch(args: list[str], data: bytes) -> bytes:
        maximum = (_GIT_HISTORY_OBJECTS * (_MAX_BYTES + 128)
                   if args == ["--batch"] else 64 * 1024)
        result = run_hidden(["git", "--no-pager", "cat-file", *args], cwd=root, input=data,
                            capture_output=True, check=True, timeout=5, env=clean_git_env(),
                            max_output_bytes=maximum, **hidden_run_kwargs())
        if getattr(result, "stdout_truncated"):
            raise ValueError("Git history object output limit")
        if not isinstance(result.stdout, bytes):
            raise ValueError("Invalid Git history object output")
        return result.stdout

    try:
        # Compare each commit to its own first parent. Adjacent log entries
        # need not be parent and child in a merged history.
        followed = _followed_paths(root, history["head"], relative_path) if history.get("head") else None
        paths: list[str] = []
        for commit in hashes:
            pair = followed.get(commit, ("", "")) if followed is not None else (relative_path, relative_path)
            paths.extend(path if re.fullmatch(r"[a-z0-9_./-]+", path) and ".." not in path
                         and path.startswith(".local-ai-hub/") else "" for path in pair)
        specs = [f"{commit}{'^' if parent else ''}:{path or '../invalid-history-path'}"
                 for commit, pair in zip(hashes, zip(paths[::2], paths[1::2]), strict=True)
                 for parent, path in enumerate(pair)]
        checks = batch(["--batch-check=%(objectname) %(objecttype) %(objectsize)"],
                       ("\n".join(specs) + "\n").encode("ascii")).decode("ascii").splitlines()
        if len(checks) != len(specs):
            raise ValueError("invalid history object inventory")
        objects = []
        for line in checks:
            parts = line.split()
            objects.append(parts[0] if len(parts) == 3 and parts[1] == "blob"
                           and parts[2].isdigit() and 0 < int(parts[2]) <= _MAX_BYTES
                           and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", parts[0]) else None)
        unique = list(dict.fromkeys(oid for oid in objects if oid))
        raw = io.BytesIO(batch(["--batch"], ("\n".join(unique) + "\n").encode("ascii"))) if unique else io.BytesIO()
        snapshots = {}
        for oid in unique:
            header = raw.readline().decode("ascii").strip().split()
            if len(header) != 3 or header[:2] != [oid, "blob"] or not header[2].isdigit() or int(header[2]) > _MAX_BYTES:
                raise ValueError("invalid history object")
            data = raw.read(int(header[2]))
            if raw.read(1) != b"\n":
                raise ValueError("invalid history object")
            snapshots[oid] = data

        def validated(index: int) -> dict[str, Any] | None:
            oid = objects[index]
            data = snapshots.get(oid) if oid is not None else None
            if not data or not paths[index]:
                return None
            try:
                record = validate_knowledge_file(paths[index], data)
                return record if record["project_id"] == project_id and not contains_private_project_data(record) else None
            except (ValueError, KeyError, TypeError, RepoPlanValidationError):
                return None
        changes = []
        for index, commit in enumerate(hashes):
            after = validated(2 * index)
            before = validated(2 * index + 1)
            if after is None or before is None or before["kind"] != after["kind"]:
                changes.append({"commit": commit, "status": "baseline_or_record_unavailable"})
                continue
            fields = []
            for section in ("payload", "provenance", "evidence", "relations"):
                if before[section] != after[section]:
                    fields.append(section)
            values = {}
            for field in ("title", "statement", "layer"):
                if before["payload"].get(field) != after["payload"].get(field):
                    values[field] = {"before": before["payload"].get(field), "after": after["payload"].get(field)}
            for field in ("origin_kind", "review_ref"):
                if before["provenance"].get(field) != after["provenance"].get(field):
                    values[field] = {"before": before["provenance"].get(field), "after": after["provenance"].get(field)}
            deltas = {}
            for section in ("evidence", "relations"):
                old = {json.dumps(item, sort_keys=True, separators=(",", ":")): item for item in before[section]}
                new = {json.dumps(item, sort_keys=True, separators=(",", ":")): item for item in after[section]}
                added = sorted(new.keys() - old.keys())
                removed = sorted(old.keys() - new.keys())
                if added or removed:
                    deltas[section] = {"added": [new[key] for key in added[:4]],
                                       "removed": [old[key] for key in removed[:4]],
                                       "truncated": len(added) > 4 or len(removed) > 4}
            changes.append({"commit": commit, "status": "compared", "changed_sections": fields,
                            "values": values, "deltas": deltas,
                            "record_identity_changed": before["id"] != after["id"]})
        return {"status": "available", "comparison": "first_parent_followed_path",
                "changes": changes, "truncated": len(history["commits"]) > len(commits)}
    except (OSError, ValueError, UnicodeError, IndexError, subprocess.SubprocessError):
        return {"status": "unavailable", "changes": []}
