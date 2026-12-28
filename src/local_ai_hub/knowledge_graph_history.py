"""Bounded Git snapshots of declared knowledge graphs."""
from __future__ import annotations

import hashlib
import io
import re
import subprocess
from pathlib import Path
from typing import Any

from .process_utils import clean_git_env, hidden_run_kwargs, run_hidden

_PATHS = (".local-ai-hub/knowledge", ".local-ai-hub/agent-os/tasks",
          ".local-ai-hub/agent-os/handoffs", ".local-ai-hub/agent-os/memory",
          ".local-ai-hub/agent-os/incidents", ".local-ai-hub/agent-os/questions",
          ".local-ai-hub/project.json")
_HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_GRAPH_TREE_OUTPUT_BYTES = 1024 * 1024
_GRAPH_OBJECT_COUNT = 129
_GRAPH_RECORD_BYTES = 1024 * 1024
_GRAPH_TOTAL_RECORD_BYTES = 8 * 1024 * 1024
_GRAPH_BATCH_OUTPUT_BYTES = _GRAPH_TOTAL_RECORD_BYTES + _GRAPH_OBJECT_COUNT * 128


def graph_history(root: Path, kind: str, record_id: str, project_id: str, *,
                  branch: str | None = None, cursor: str | None = None,
                  limit: int = 4, node_limit: int = 8) -> dict[str, Any]:
    """Return graph projections at commits affecting the declared knowledge tree."""
    from .knowledge_history import valid_history_branch
    from .repo_knowledge import _path_for, validate_knowledge_file
    from .repo_knowledge_graph import traverse_declared_graph
    from .repo_plan.schema_validation import RepoPlanError

    _path_for(kind, record_id)
    if (not 1 <= limit <= 4 or not 1 <= node_limit <= 8
            or (branch is not None and not valid_history_branch(branch))
            or (cursor is not None and not _HASH.fullmatch(cursor))):
        raise ValueError("Invalid graph history scope")

    def git(*args: str) -> bytes:
        limit = _GRAPH_TREE_OUTPUT_BYTES if args and args[0] == "ls-tree" else 64 * 1024
        result = run_hidden(["git", "--no-pager", "--literal-pathspecs", *args], cwd=root,
                            capture_output=True, check=True, timeout=5, env=clean_git_env(),
                            max_output_bytes=limit, **hidden_run_kwargs())
        if getattr(result, "stdout_truncated"):
            raise ValueError("Graph Git output limit")
        if not isinstance(result.stdout, bytes):
            raise ValueError("Invalid graph Git output")
        return result.stdout

    def batch(args: list[str], data: bytes) -> bytes:
        limit = _GRAPH_BATCH_OUTPUT_BYTES if args == ["--batch"] else 64 * 1024
        result = run_hidden(["git", "--no-pager", "cat-file", *args], cwd=root, input=data,
                            capture_output=True, check=True, timeout=5, env=clean_git_env(),
                            max_output_bytes=limit, **hidden_run_kwargs())
        if getattr(result, "stdout_truncated"):
            raise ValueError("Graph Git object output limit")
        if not isinstance(result.stdout, bytes):
            raise ValueError("Invalid graph Git object output")
        return result.stdout

    try:
        if Path(git("rev-parse", "--show-toplevel").decode().rstrip("\r\n")).resolve() != root.resolve():
            raise ValueError("Not a project checkout")
        checkout = git("rev-parse", "HEAD").decode("ascii").strip()
        ref = f"refs/heads/{branch}" if branch else "HEAD"
        head = git("rev-parse", "--verify", f"{ref}^{{commit}}").decode("ascii").strip()
        if cursor is not None:
            git("merge-base", "--is-ancestor", cursor, head)
        commits = git("log", "--first-parent", "--format=%H", f"-n{limit + 1}", cursor or head,
                      "--", *_PATHS).decode("ascii").splitlines()
        if not _HASH.fullmatch(head) or any(not _HASH.fullmatch(c) for c in commits):
            raise ValueError("Invalid commit")
        snapshots = []
        for commit in commits[:limit]:
            tree = git("ls-tree", "-r", "-z", commit, "--", *_PATHS)
            if len(tree) > _GRAPH_TREE_OUTPUT_BYTES:
                raise ValueError("Graph inventory limit")
            entries = []
            for entry in tree.split(b"\0"):
                if not entry:
                    continue
                meta, path_bytes = entry.split(b"\t", 1)
                mode, typ, oid = meta.decode("ascii").split()
                path = path_bytes.decode("utf-8")
                if not path.endswith(".json"):
                    continue
                if mode not in {"100644", "100755"} or typ != "blob" or not _HASH.fullmatch(oid):
                    raise ValueError("Invalid graph entry")
                entries.append((path, oid))
            if len(entries) > _GRAPH_OBJECT_COUNT:
                raise ValueError("Graph inventory limit")
            objects = list(dict.fromkeys(oid for _, oid in entries))
            sizes = batch(["--batch-check=%(objectname) %(objecttype) %(objectsize)"],
                          ("\n".join(objects) + "\n").encode("ascii")).decode("ascii").splitlines()
            if len(sizes) != len(objects):
                raise ValueError("Invalid object inventory")
            lengths = {}
            for oid, line in zip(objects, sizes, strict=True):
                actual, typ, size = line.split()
                if actual != oid or typ != "blob" or not size.isdigit() or not 0 < int(size) <= _GRAPH_RECORD_BYTES:
                    raise ValueError("Graph record size limit")
                lengths[oid] = int(size)
            if sum(lengths.values()) > _GRAPH_TOTAL_RECORD_BYTES:
                raise ValueError("Graph byte limit")
            stream = io.BytesIO(batch(["--batch"], ("\n".join(objects) + "\n").encode("ascii")))
            blobs = {}
            for oid in objects:
                if stream.readline().decode("ascii").strip() != f"{oid} blob {lengths[oid]}":
                    raise ValueError("Invalid graph object")
                blobs[oid] = stream.read(lengths[oid])
                if len(blobs[oid]) != lengths[oid] or stream.read(1) != b"\n":
                    raise ValueError("Invalid graph object size")
            records = []
            manifest = False
            for path, oid in entries:
                raw = blobs[oid]
                record = validate_knowledge_file(path, raw)
                if record["project_id"] != project_id:
                    raise ValueError("Graph project changed")
                if path == ".local-ai-hub/project.json":
                    manifest = True
                else:
                    records.append({"record": record, "revision": hashlib.sha256(raw).hexdigest()})
            if not manifest:
                raise ValueError("Graph manifest unavailable")
            _, graph = traverse_declared_graph({"records": records, "complete": True}, kind, record_id,
                                               node_limit=node_limit)
            snapshots.append({"commit": commit, "graph": graph})
        if git("rev-parse", "--verify", f"{ref}^{{commit}}").decode("ascii").strip() != head:
            return {"status": "changed", "snapshots": []}
        if git("rev-parse", "HEAD").decode("ascii").strip() != checkout:
            return {"status": "changed", "snapshots": []}
        return {"status": "available", "head": head, "branch": branch, "snapshots": snapshots,
                "scope": "local_git_first_parent_declared_graph", "truncated": len(commits) > limit,
                "next_cursor": commits[limit] if len(commits) > limit else None}
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError, RepoPlanError):
        return {"status": "unavailable", "snapshots": []}
