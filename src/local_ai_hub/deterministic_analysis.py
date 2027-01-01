from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import Any

from .deterministic_state import DeterministicState
from .breaking_change_detection import compare_api_definitions
from .call_graph_diff import analyze_call_graph_diff
from .deterministic_answer_rendering import render_deterministic_answer
from .deterministic_symbol_context import build_symbol_context
from .diff_regexes import (
    _DIFF_EVAL_I,
    _DIFF_SECRET_PASSWORD_I,
    _DIFF_SHELL_I,
)
from .file_card_summary import build_file_card
from .json_utils import dumps as json_dumps
from .module_card_summary import build_module_card_summary
from .project_card_summary import build_project_card_summary
from .related_path_ranking import rank_related_paths
from .source_facts import (
    CONCURRENCY_RE,
    SECURITY_RE,
    SQL_RE,
)
from .sqlite_support import sqlite_batches
from .search_pagination import pagination_bounds_error
from .unified_diff_parser import parse_unified_diff


class DeterministicAnalysisMixin(DeterministicState):
    def file_card(self, root: str, path: str, *, expected_hash: str | None = None) -> dict[str, Any]:
        """Build a reusable semantic-ish card using only parsed deterministic facts."""
        root_s = self._root(root)
        with self._lock, closing(self._connect()) as con:
            if expected_hash is not None:
                # Bind path-keyed facts and their source receipt to one SQLite
                # read snapshot. An editor may update the registry before this
                # independent facts owner, or another owner may reindex now.
                con.execute("BEGIN")
                file_row = con.execute(
                    "SELECT content_hash,language,is_test FROM files WHERE root=? AND path=?", (root_s, path),
                ).fetchone()
                if not expected_hash or file_row is None or file_row["content_hash"] != expected_hash:
                    return {"success": False, "error_code": "deterministic_source_digest_unverified"}
            rows = [dict(r) for r in con.execute(
                "SELECT kind,name,value,line,extra_json FROM facts WHERE root=? AND path=? ORDER BY line,kind", (root_s, path)
            ).fetchall()]
            if expected_hash is None:
                file_row = con.execute("SELECT language,is_test FROM files WHERE root=? AND path=?", (root_s, path)).fetchone()
        return self._file_card_from_rows(root_s, path, expected_hash, file_row, rows)

    def _file_card_from_rows(self, root_s: str, path: str, expected_hash: str | None,
                             file_row: Any, rows: list[dict[str, Any]]) -> dict[str, Any]:
        # Keep each kind's first-seen order without a growing list scan for
        # every fact in a dense generated file.
        values_by_kind: dict[str, dict[str, None]] = defaultdict(dict)
        for r in rows:
            value = str(r.get("name") or r.get("value") or "")
            if value:
                values_by_kind[str(r.get("kind"))][value] = None
        kinds = {kind: list(values) for kind, values in values_by_kind.items()}
        language = str(file_row["language"]) if file_row else self._language(path)
        is_test = bool(file_row["is_test"]) if file_row else self._is_test(path)
        symbol_values: dict[str, None] = {}
        for row in rows:
            if str(row.get("kind") or "") in {"class", "function"}:
                value = str(row.get("name") or row.get("value") or "")
                if value:
                    symbol_values[value] = None
        symbols = list(symbol_values)[:24]
        deps = kinds.get("import", [])[:24]
        for group in ("container_base", "container_image", "ci_action", "terraform_provider"):
            for item in kinds.get(group, []):
                if item not in deps and len(deps) < 24:
                    deps.append(item)
        ci = {}
        if self.code_index is not None and hasattr(self.code_index, "file_summary"):
            try:
                if expected_hash is None:
                    ci = self.code_index.file_summary(root_s, path, 80)
                else:
                    from .code_index import CodeIndex
                    if type(self.code_index) is CodeIndex:
                        summary = self.code_index.file_summary(root_s, path, 80, expected_hash=expected_hash)
                        if (summary.get("success") is True and summary.get("root") == root_s
                                and summary.get("path") == path and summary.get("content_hash") == expected_hash):
                            ci = summary
            except Exception:
                ci = {}
        return build_file_card(path, language, is_test, kinds, symbols, deps, ci)

    def file_card_batch(self, root: str, expected_hashes: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Read at most 32 digest-bound cards from one deterministic snapshot."""
        if len(expected_hashes) > 32:
            raise ValueError("file card batch exceeds 32 paths")
        if not expected_hashes:
            return {}
        root_s = self._root(root)
        paths = list(expected_hashes)
        placeholders = ",".join("?" for _ in paths)
        facts: dict[str, list[dict[str, Any]]] = defaultdict(list)
        with self._lock, closing(self._connect()) as con:
            con.execute("BEGIN")
            files = {str(row["path"]): row for row in con.execute(
                f"SELECT path,content_hash,language,is_test FROM files WHERE root=? AND path IN ({placeholders})",
                (root_s, *paths),
            ).fetchall()}
            valid = [path for path in paths if expected_hashes[path]
                     and path in files and files[path]["content_hash"] == expected_hashes[path]]
            if valid:
                placeholders = ",".join("?" for _ in valid)
                for row in con.execute(
                    f"SELECT path,kind,name,value,line,extra_json FROM facts WHERE root=? AND path IN ({placeholders}) "
                    "ORDER BY path,line,kind", (root_s, *valid),
                ):
                    facts[str(row["path"])].append(dict(row))
        valid_paths = set(valid)
        return {
            path: (self._file_card_from_rows(root_s, path, expected_hashes[path], files[path], facts[path])
                   if path in valid_paths else
                   {"success": False, "error_code": "deterministic_source_digest_unverified"})
            for path in paths
        }

    def module_card(self, root: str, module: str, file_cards: list[dict[str, Any]]) -> dict[str, Any]:
        """Synthesize a factual module card without an LLM.

        The input cards are already content-addressed. This reducer intentionally
        performs set/structure aggregation only; it does not infer behavioral claims.
        """
        paths = [str(x.get("path", "")) for x in file_cards if x.get("path")]
        # Exact parser facts can add route/entrypoint/test coordinates without prose inference.
        rows: list[sqlite3.Row] = []
        if paths:
            with self._lock, closing(self._connect()) as con:
                con.execute("BEGIN")
                for batch in sqlite_batches(sorted(set(paths))):
                    placeholders = ",".join("?" for _ in batch)
                    rows.extend(con.execute(
                        f"SELECT path,kind,name,value,line FROM facts WHERE root=? AND path IN ({placeholders}) "
                        "AND kind IN ('entrypoint','entrypoint_file','route','test_file') ORDER BY path,line LIMIT ?",
                        (self._root(root), *batch, 120 - len(rows)),
                    ).fetchall())
                    if len(rows) >= 120:
                        break
        return build_module_card_summary(module, file_cards, paths, rows)

    def project_card(self, root: str, profile: dict[str, Any] | None = None, repo_map: dict[str, Any] | None = None,
                     modules: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Build a project navigation card entirely from deterministic state."""
        root_s = self._root(root)
        profile = profile or {}
        repo_map = repo_map or {}
        modules = modules or []

        entry = self.query(root_s, "entrypoint startup bootstrap main", limit=30)
        config = self.query(root_s, "configuration environment settings", limit=35)
        security = self.query(root_s, "security authentication authorization token", limit=30)
        concurrency = self.query(root_s, "concurrency async threads locks queues", limit=30)
        database = self.query(root_s, "database sql persistence", limit=30)
        infrastructure = self.query(root_s, "docker compose terraform deployment ci workflow ports protobuf", limit=40)
        commands = self.query(root_s, "test lint build commands", limit=30)
        syntax = self.query(root_s, "syntax parse error", limit=20)
        return build_project_card_summary(
            profile, repo_map, modules, entry, config, security, concurrency,
            database, infrastructure, commands, syntax,
        )

    def _detect_breaking_changes(self, file_path: str, deleted_lines: list[str], added_lines: list[str]) -> list[dict[str, Any]]:
        if self._is_test(file_path):
            return []
        lang = self._language(file_path)
        if lang == "python":
            old_defs = self._extract_py_diff_defs(deleted_lines)
            new_defs = self._extract_py_diff_defs(added_lines)
        elif lang in ("typescript", "javascript"):
            old_defs = self._extract_ts_diff_defs(deleted_lines)
            new_defs = self._extract_ts_diff_defs(added_lines)
        elif lang in ("csharp", "java"):
            old_defs = self._extract_cs_diff_defs(deleted_lines)
            new_defs = self._extract_cs_diff_defs(added_lines)
        elif lang == "go":
            old_defs = self._extract_go_diff_defs(deleted_lines)
            new_defs = self._extract_go_diff_defs(added_lines)
        elif lang == "rust":
            old_defs = self._extract_rust_diff_defs(deleted_lines)
            new_defs = self._extract_rust_diff_defs(added_lines)
        else:
            return []

        return compare_api_definitions(file_path, old_defs, new_defs)

    def diff_facts(self, diff: str) -> dict[str, Any]:
        """Parse a unified diff into factual risk/validation metadata without an LLM."""
        parsed_diff = parse_unified_diff(diff)
        files = parsed_diff.files
        added = parsed_diff.additions
        deleted = parsed_diff.deletions
        hunks = parsed_diff.hunks
        added_lines = parsed_diff.added_lines
        file_diff_lines = parsed_diff.file_diff_lines

        breaking_changes: list[dict[str, Any]] = []
        for file_path, lines_dict in file_diff_lines.items():
            bcs = self._detect_breaking_changes(file_path, lines_dict["deleted"], lines_dict["added"])
            breaking_changes.extend(bcs)
            if len(breaking_changes) >= 50:
                breaking_changes = breaking_changes[:50]
                break

        test_files = [p for p in files if self._is_test(p)]
        manifests = [p for p in files if Path(p).name.lower() in {"package.json","composer.json","pyproject.toml","cargo.toml","go.mod","pom.xml"} or Path(p).suffix.lower() in {".csproj",".fsproj",".vbproj"}]
        signals: Counter[str] = Counter()
        signal_patterns = {
            "security": SECURITY_RE, "database": SQL_RE, "concurrency": CONCURRENCY_RE,
            "shell-exec": _DIFF_SHELL_I,
            "dynamic-eval": _DIFF_EVAL_I,
            "secret-like": _DIFF_SECRET_PASSWORD_I,
        }
        for _path, text in added_lines:
            for name, pattern in signal_patterns.items():
                if pattern.search(text):
                    signals[name] += 1
        if breaking_changes:
            signals["breaking-change"] = len(breaking_changes)
        docs_only = bool(files) and all(Path(p).suffix.lower() in {".md", ".rst", ".txt", ".adoc"} for p in files)
        tests_only = bool(files) and len(test_files) == len(files)
        score = min(100, len(files) * 3 + hunks * 2 + len(manifests) * 12 + signals.get("security",0) * 4 + signals.get("database",0) * 3 + signals.get("concurrency",0) * 4 + signals.get("shell-exec",0) * 8 + signals.get("dynamic-eval",0) * 10)
        if docs_only or tests_only:
            score = max(0, score - 12)
        if breaking_changes:
            score = min(100, max(50, score + len(breaking_changes) * 15))
            level = "high"
        else:
            level = "high" if score >= 45 else "medium" if score >= 18 else "low"
        return {
            "deterministic": True, "files": files, "file_count": len(files), "hunks": hunks,
            "additions": added, "deletions": deleted, "test_files": test_files, "manifest_files": manifests,
            "docs_only": docs_only, "tests_only": tests_only, "risk_signals": dict(signals),
            "breaking_changes": breaking_changes,
            "risk_score": score, "risk_level": level,
        }

    def call_graph_diff(self, root: str | Path, diff: str | None = None) -> dict[str, Any]:
        """Analyze breaking function/class signature changes against all call sites in the repository."""
        return analyze_call_graph_diff(root, diff, self._detect_breaking_changes)

    def render_answer(self, result: dict[str, Any], max_items: int = 16) -> str:
        """Render a terse deterministic answer without invoking any model."""
        return render_deterministic_answer(result, max_items)

    def related_paths(
        self,
        root: str,
        query: str,
        limit: int = 24,
        *,
        result: dict[str, Any] | None = None,
    ) -> list[str]:
        if result is None:
            result = self.query(root, query, limit=max(limit, 24))
        return rank_related_paths(result, limit)

    def context_pack(self, root: str, query: str, max_chars: int = 5200, max_raw_evidence: int = 5) -> dict[str, Any]:
        """Build a tiny deterministic context pack with only selected exact evidence.

        This is the preferred seed for tool-aware local models. It avoids RAG and
        embeddings when parsers already provide enough coverage.
        """
        max_chars = max(0, int(max_chars))
        try:
            result = self.query(root, query, limit=30)
        except (OSError, sqlite3.Error):
            result = None
        if (not isinstance(result, dict) or result.get("success") is not True
                or not isinstance(result.get("evidence", []), list)):
            # A failed query is not an empty successful result. In particular,
            # a disabled engine must not generate a facts header or run another
            # code-index lookup behind the caller's back.
            disabled = getattr(self, "enabled", True) is False
            failure: dict[str, Any] = {
                "success": False, "terminal": True, "retryable": False,
                "status_code": 403 if disabled else 503,
                "error_code": "capability_feature_disabled" if disabled else "deterministic_context_unavailable",
                "error": "deterministic context is disabled in configuration" if disabled else "deterministic query did not return valid results",
                "context": "", "evidence": [], "semantic_used": False,
                "context_budget_chars": max_chars, "_cacheable": False,
            }
            if disabled:
                failure["unsupported"] = True
            elif isinstance(result, dict):
                # Preserve explicit denial rather than recasting it as an
                # infrastructure failure. Never copy arbitrary nested payloads.
                status = result.get("status_code")
                if type(status) is int and 400 <= status <= 599:
                    failure["status_code"] = status
                for field in ("blocked", "policy_blocked", "unsupported"):
                    if result.get(field) is True:
                        failure[field] = True
                if failure.get("policy_blocked") or failure["status_code"] in (401, 403) and not failure.get("unsupported"):
                    failure["policy_blocked"] = True
                    failure["error_code"] = "deterministic_context_policy_denied"
                    failure["error"] = "deterministic context is denied by policy"
            return failure
        pieces = [
            "DETERMINISTIC FACTS:",
            self.render_answer(result, max_items=14),
        ]
        initial = "\n".join(pieces)
        truncated = len(initial) > max_chars
        pieces = [initial[:max_chars]]
        used = len(pieces[0])
        omitted_evidence: list[dict[str, Any]] = []
        raw_count = 0
        if self.evidence is not None:
            evidence_items = [
                (ev, str(ev.get("evidence_id", "")))
                for ev in result.get("evidence", [])
                if isinstance(ev, dict) and str(ev.get("evidence_id", ""))
            ] if max_raw_evidence > 0 else []
            get_many = getattr(self.evidence, "get_many", None)
            for offset in range(0, len(evidence_items), max(1, max_raw_evidence)):
                evidence_batch = evidence_items[offset:offset + max(1, max_raw_evidence)]
                if callable(get_many):
                    exact_items = get_many([eid for _ev, eid in evidence_batch], verify=True)
                else:
                    exact_items = [self.evidence.get(eid, verify=True) for _ev, eid in evidence_batch]
                for (ev, eid), exact in zip(evidence_batch, exact_items):
                    if raw_count >= max_raw_evidence:
                        break
                    if not exact.get("success", True) or exact.get("stale"):
                        # The original pointer remains available, but explicitly
                        # distinguish failed source verification from a budget omission.
                        omitted_evidence.append({
                            "evidence_id": eid, "path": ev.get("path"),
                            "start_line": ev.get("start_line"), "end_line": ev.get("end_line"),
                            "reason": (
                                "evidence_unavailable" if not exact.get("success", True)
                                else "evidence_source_stale"
                            ),
                        })
                        continue
                    text = str(exact.get("text", ""))
                    block = f"\n--- {eid} {exact.get('path')}:{exact.get('start_line')}-{exact.get('end_line')} ---\n{text}"
                    if used + 1 + len(block) > max_chars:
                        truncated = True
                        omitted_evidence.append({"evidence_id": eid, "path": exact.get("path"),
                                                 "start_line": exact.get("start_line"), "end_line": exact.get("end_line"),
                                                 "reason": "complete_source_exceeds_context_budget"})
                        continue
                    pieces.append(block); used += 1 + len(block); raw_count += 1
                if raw_count >= max_raw_evidence:
                    break

        if self.code_index is not None and used < max_chars:
            try:
                indexed_symbols = result.get("code_index")
                symbol_result = (
                    indexed_symbols
                    if isinstance(indexed_symbols, dict)
                    and isinstance(indexed_symbols.get("symbols"), list)
                    else None
                )
                sym_text, symbol_truncated = build_symbol_context(
                    self.code_index, root, query, self._terms(query), max_chars, used,
                    symbol_result=symbol_result,
                )
            except Exception:
                sym_text, symbol_truncated = "", False
            if sym_text:
                pieces.append(sym_text)
            truncated = truncated or symbol_truncated

        context = "\n".join(pieces)
        return {
            "success": True, "root": self._root(root), "query": query, "context": context,
            "evidence": result.get("evidence", []), "deterministic": result,
            "estimated_tokens": max(1, len(context) // 4), "semantic_used": False,
            "scanned_files": 0, "context_budget_chars": max_chars,
            "truncated": truncated, "omitted_evidence": omitted_evidence,
        }

    def compact_context(self, root: str, query: str, max_chars: int = 2800) -> str:
        result = self.query(root, query, limit=20)
        compact = {
            "intent": result.get("intent"), "confidence": result.get("confidence"),
            "direct_answer": result.get("direct_answer"), "requires_synthesis": result.get("requires_synthesis"),
            "facts": result.get("facts", [])[:12], "dependencies": result.get("dependencies", [])[:16],
            "scripts": result.get("scripts", [])[:12], "test_candidates": result.get("test_candidates", [])[:10],
            "code_index": result.get("code_index", {}), "evidence": result.get("evidence", [])[:10],
        }
        text = json_dumps(compact, ensure_ascii=False, separators=(",", ":"))
        return text[:max_chars]

    def cross_project_graph(self, roots: list[str]) -> dict[str, Any]:
        """Observe shared indexed names and route literals, not verified project dependencies.

        The additive coverage receipt describes a single stored-index read,
        including bounded collections and prior index metadata. It never certifies
        current source coverage or the direction of a dependency.
        """
        nodes: dict[str, dict[str, Any]] = {}
        package_map: dict[str, list[str]] = defaultdict(list)
        route_map: dict[str, list[str]] = defaultdict(list)
        coverage: dict[str, dict[str, Any]] = {}
        examples: dict[str, dict[str, dict[str, str]]] = {}
        route_methods: dict[str, dict[str, str]] = {}
        # Source facts store the literal in name and the HTTP method in value.
        # Some older rows have no name and a literal in value; never mistake a bare method for a path.
        route_literal = ("CASE WHEN trim(name)<>'' THEN name "
                         "WHEN trim(name)='' AND substr(value,1,1)='/' AND value=trim(value) "
                         "AND instr(value,char(10))=0 AND instr(value,char(13))=0 AND instr(value,char(9))=0 THEN value END")
        route_query = f"""WITH route_rows AS (
            SELECT {route_literal} AS literal, path,
                   CASE WHEN trim(name)<>'' AND trim(value)<>'' THEN value END AS method,
                   CASE WHEN trim(name)='' THEN 1 ELSE 0 END AS legacy
            FROM facts WHERE root=? AND kind='route'
        ), ranked AS (
            SELECT literal,path,method,MAX(legacy) OVER (PARTITION BY literal) AS has_legacy,
                   ROW_NUMBER() OVER (PARTITION BY literal ORDER BY path, method IS NULL, method) AS ordinal
            FROM route_rows WHERE literal IS NOT NULL
        ) SELECT literal,path,method,has_legacy FROM ranked WHERE ordinal=1 ORDER BY literal LIMIT ?"""
        collections = (
            ("packages", "SELECT name, MIN(source) FROM dependencies WHERE root=? GROUP BY name ORDER BY name LIMIT ?", 500),
            ("routes", route_query, 200),
            ("entrypoints", "SELECT DISTINCT value FROM facts WHERE root=? AND kind='entrypoint_file' ORDER BY value LIMIT ?", 20),
        )
        unique_roots: list[tuple[str, str]] = []
        seen_roots: set[str] = set()
        for raw_root in roots:
            root = self._root(raw_root)
            if root in seen_roots:
                continue
            seen_roots.add(root)
            unique_roots.append((raw_root, root))
            nodes[raw_root] = {"root": raw_root, "packages": [], "routes": [], "entrypoints": []}
            examples[raw_root] = {"packages": {}, "routes": {}}
            route_methods[raw_root] = {}
            coverage[raw_root] = {
                "root": raw_root, "read_state": "unavailable", "read_complete": False,
                "index_state": "unknown", "indexed_file_rows": None, "manifest_scan_recorded": None,
                "generation": None, "index_updated_at": None, "errors": [],
                "collections": {field: {"limit": limit, "returned": None, "truncated": None}
                                for field, _, limit in collections},
            }
            coverage[raw_root]["collections"]["routes"].update({"ignored_invalid_rows": None, "legacy_path_fallback_labels": None})

        snapshot_started = False
        snapshot_error: dict[str, str] | None = None
        if unique_roots:
            try:
                with self._lock, closing(self._connect()) as con:
                    con.execute("BEGIN")
                    snapshot_started = True
                    for raw_root, root in unique_roots:
                        receipt = coverage[raw_root]
                        if not con.in_transaction:
                            receipt["errors"].append({"stage": "snapshot", "error_class": "SnapshotUnavailable"})
                            continue
                        try:
                            state = con.execute(
                                "SELECT manifest_hash,generation,updated_at FROM project_state WHERE root=?", (root,),
                            ).fetchone()
                            file_rows = int(con.execute("SELECT COUNT(*) FROM files WHERE root=?", (root,)).fetchone()[0])
                            manifest_recorded = bool(state and state[0])
                            receipt.update({
                                "indexed_file_rows": file_rows, "manifest_scan_recorded": manifest_recorded,
                                "generation": state[1] if state else None, "index_updated_at": state[2] if state else None,
                                "index_state": "recorded" if manifest_recorded and file_rows else (
                                    "partial" if manifest_recorded or file_rows else "unrecorded"
                                ),
                            })
                        except (OSError, sqlite3.Error) as exc:
                            receipt["errors"].append({"stage": "index_metadata", "error_class": type(exc).__name__})
                        for field, query, limit in collections:
                            if not con.in_transaction:
                                receipt["errors"].append({"stage": "snapshot", "error_class": "SnapshotUnavailable"})
                                break
                            try:
                                rows = con.execute(query, (root, limit + 1)).fetchall()
                                if field == "routes":
                                    invalid_routes = int(con.execute(
                                        f"SELECT COUNT(*) FROM facts WHERE root=? AND kind='route' AND ({route_literal}) IS NULL", (root,)
                                    ).fetchone()[0])
                            except (OSError, sqlite3.Error) as exc:
                                receipt["errors"].append({"stage": field, "error_class": type(exc).__name__})
                                continue
                            retained = rows[:limit]
                            nodes[raw_root][field] = [str(row[0]) for row in retained]
                            receipt["collections"][field].update({"returned": len(retained), "truncated": len(rows) > limit})
                            if field == "routes":
                                receipt["collections"][field].update({"ignored_invalid_rows": invalid_routes,
                                    "legacy_path_fallback_labels": sum(bool(row[3]) for row in retained)})
                                route_methods[raw_root] = {str(row[0]): str(row[2]) for row in retained if row[1] and row[2]}
                            if field in examples[raw_root]:
                                # MIN(path/source) is a real stored path for that exact label, not a guessed line or version.
                                examples[raw_root][field] = {str(row[0]): str(row[1]) for row in retained if row[1]}
            except (OSError, sqlite3.Error) as exc:
                snapshot_error = {"stage": "snapshot", "error_class": type(exc).__name__}

        for raw_root, _ in unique_roots:
            receipt = coverage[raw_root]
            # This is public graph coverage, distinct from generic internal search/index diagnostics.
            # Keep the older key for direct/full responses; ordinary wire projection preserves this explicit alias.
            receipt["recorded_index_state"] = receipt["index_state"]
            metadata_read = receipt["index_state"] != "unknown"
            observed = sum(item["returned"] is not None for item in receipt["collections"].values())
            if snapshot_error is not None:
                receipt["errors"].append(snapshot_error.copy())
            receipt["read_state"] = "observed" if metadata_read and observed == len(collections) and not receipt["errors"] else (
                "partial" if metadata_read or observed else "unavailable"
            )
            if receipt["collections"]["routes"]["ignored_invalid_rows"]:
                receipt["read_state"] = "partial"
            receipt["read_complete"] = receipt["read_state"] == "observed" and all(
                item["truncated"] is False for item in receipt["collections"].values()
            )
            for package in nodes[raw_root]["packages"]:
                package_map[package].append(raw_root)
            for route in nodes[raw_root]["routes"]:
                route_map[route].append(raw_root)

        # Build edges from shared packages/routes
        edges: list[dict[str, Any]] = []
        seen_edges: set[frozenset[str]] = set()
        for pkg, pkg_roots in package_map.items():
            if len(pkg_roots) < 2:
                continue
            for i, r1 in enumerate(pkg_roots):
                for r2 in pkg_roots[i + 1:]:
                    key = frozenset({r1, r2})
                    if key not in seen_edges:
                        seen_edges.add(key)
                        edges.append({"from": r1, "to": r2, "type": "shared_package", "label": pkg})
                    else:
                        # Add to existing edge's labels
                        for e in edges:
                            if frozenset({e["from"], e["to"]}) == key:
                                e.setdefault("labels", [e["label"]]).append(pkg)
                                break

        seen_route_edges: set[frozenset[str]] = set()
        for route, route_roots in route_map.items():
            if len(route_roots) < 2:
                continue
            for i, r1 in enumerate(route_roots):
                for r2 in route_roots[i + 1:]:
                    key = frozenset({r1, r2})
                    if key not in seen_route_edges:
                        seen_route_edges.add(key)
                        edges.append({"from": r1, "to": r2, "type": "shared_route", "label": route})
                    else:
                        for edge in edges:
                            if edge.get("type") == "shared_route" and frozenset({edge["from"], edge["to"]}) == key:
                                edge.setdefault("labels", [edge["label"]]).append(route)
                                break

        shared_packages = {name for name, participants in package_map.items() if len(participants) >= 2}
        shared_routes = {value for value, participants in route_map.items() if len(participants) >= 2}
        evidence = [
            {"root": raw_root, "type": kind, "label": label, "path": path,
             **({"method": route_methods[raw_root][label]} if kind == "shared_route" and label in route_methods[raw_root] else {})}
            for raw_root, _ in unique_roots
            for field, kind, matches in (("packages", "shared_package", shared_packages),
                                         ("routes", "shared_route", shared_routes))
            for label, path in examples[raw_root][field].items() if label in matches
        ]
        read_complete = bool(coverage) and snapshot_started and snapshot_error is None and all(
            receipt["read_complete"] for receipt in coverage.values()
        )
        return {
            "success": True,
            "nodes": list(nodes.values()),
            "edges": edges,
            "projects": len(nodes),
            "shared_packages": len(shared_packages),
            "shared_routes": len(shared_routes),
            "evidence": evidence,
            "coverage": {
                "scope": "recorded_deterministic_index", "source_current": None,
                "route_semantics": "literal_path_only",
                "snapshot_started": snapshot_started, "read_complete": read_complete,
                "observation_complete": read_complete and all(
                    receipt["index_state"] == "recorded" for receipt in coverage.values()
                ),
                "roots": list(coverage.values()),
            },
        }

    def cross_repo_symbol_find(self, roots: list[str], query: str, limit: int = 50) -> dict[str, Any]:
        """Find symbols matching query across multiple repository roots."""
        matches: list[dict[str, Any]] = []
        clean_query = query.strip()
        if not clean_query:
            return {"success": True, "symbols": [], "total": 0}

        for raw_root in roots:
            resolved = self._root(raw_root)
            if self.code_index is not None:
                try:
                    with self.code_index._lock, closing(self.code_index._connect()) as con:
                        rows = con.execute(
                            "SELECT name, kind, path, line, end_line FROM symbols "
                            "WHERE root=? AND (name LIKE ? OR lower(name)=lower(?)) LIMIT ?",
                            (resolved, f"%{clean_query}%", clean_query, limit),
                        ).fetchall()
                        for r in rows:
                            matches.append({
                                "repo": raw_root,
                                "name": str(r[0]),
                                "kind": str(r[1]),
                                "path": str(r[2]),
                                "line": int(r[3]),
                                "end_line": int(r[4] or r[3]),
                            })
                except (OSError, sqlite3.Error):
                    pass
            try:
                with self._lock, closing(self._connect()) as con:
                    f_rows = con.execute(
                        "SELECT name, kind, path, line, value FROM facts "
                        "WHERE root=? AND (name LIKE ? OR value LIKE ?) LIMIT ?",
                        (resolved, f"%{clean_query}%", f"%{clean_query}%", limit),
                    ).fetchall()
                    for fr in f_rows:
                        matches.append({
                            "repo": raw_root,
                            "name": str(fr[0] or fr[4]),
                            "kind": str(fr[1]),
                            "path": str(fr[2] or ""),
                            "line": int(fr[3] or 1),
                            "detail": str(fr[4] or ""),
                        })
            except (OSError, sqlite3.Error):
                pass

        seen: set[tuple[str, str, str, int]] = set()
        deduped: list[dict[str, Any]] = []
        for m in matches:
            k = (m["repo"], m["name"], m["path"], m.get("line", 0))
            if k not in seen:
                seen.add(k)
                deduped.append(m)

        return {
            "success": True,
            "query": clean_query,
            "total": len(deduped),
            "symbols": deduped[:limit],
            "repos": list({m["repo"] for m in deduped}),
        }

    def cross_project_impact(self, symbol: str, roots: list[str], origin_root: str | None = None) -> dict[str, Any]:
        """Compute blast radius and cross-boundary references of a symbol across multiple projects.

        Helps coordinate cross-repo refactors (e.g. backend API -> Unity client -> Web frontend).
        """
        clean_symbol = symbol.strip()
        if not clean_symbol or not roots:
            return {"success": False, "error": "symbol and roots are required"}

        declared_repos: list[str] = []
        references_by_repo: dict[str, list[dict[str, Any]]] = defaultdict(list)
        declarations: list[dict[str, Any]] = []

        for raw_root in roots:
            resolved = self._root(raw_root)
            if self.code_index is not None:
                try:
                    with self.code_index._lock, closing(self.code_index._connect()) as con:
                        syms = con.execute(
                            "SELECT name, kind, path, line FROM symbols WHERE root=? AND (name=? OR lower(name)=lower(?))",
                            (resolved, clean_symbol, clean_symbol),
                        ).fetchall()
                        for s in syms:
                            declarations.append({
                                "repo": raw_root, "name": str(s[0]), "kind": str(s[1]),
                                "path": str(s[2]), "line": int(s[3]),
                            })
                            if raw_root not in declared_repos:
                                declared_repos.append(raw_root)

                        refs = con.execute(
                            "SELECT DISTINCT path, line FROM refs WHERE root=? AND (name=? OR lower(name)=lower(?)) LIMIT 100",
                            (resolved, clean_symbol, clean_symbol),
                        ).fetchall()
                        for rf in refs:
                            references_by_repo[raw_root].append({
                                "path": str(rf[0]), "line": int(rf[1]),
                            })
                except Exception:
                    pass

            try:
                with self._lock, closing(self._connect()) as con:
                    f_rows = con.execute(
                        "SELECT kind, path, line, value FROM facts WHERE root=? AND (name=? OR value=?)",
                        (resolved, clean_symbol, clean_symbol),
                    ).fetchall()
                    for fr in f_rows:
                        declarations.append({
                            "repo": raw_root, "name": clean_symbol, "kind": str(fr[0]),
                            "path": str(fr[1] or ""), "line": int(fr[2] or 1), "value": str(fr[3]),
                        })
                        if raw_root not in declared_repos:
                            declared_repos.append(raw_root)
            except Exception:
                pass

        detected_origin = origin_root or (declared_repos[0] if declared_repos else roots[0])
        impacted_repos = [r for r in roots if r != detected_origin and references_by_repo.get(r)]
        total_cross_refs = sum(len(references_by_repo.get(r, [])) for r in impacted_repos)

        if not impacted_repos:
            risk = "low"
        elif len(impacted_repos) == 1 and total_cross_refs <= 3:
            risk = "medium"
        elif len(impacted_repos) >= 2 or total_cross_refs > 10:
            risk = "critical"
        else:
            risk = "high"

        suggested_order = [detected_origin] + impacted_repos

        return {
            "success": True,
            "symbol": clean_symbol,
            "origin_repo": detected_origin,
            "declared_in": declared_repos,
            "declarations": declarations,
            "impacted_repos": impacted_repos,
            "cross_boundary_references_count": total_cross_refs,
            "references_by_repo": {r: references_by_repo[r] for r in impacted_repos},
            "risk_score": risk,
            "suggested_order_of_edits": suggested_order,
        }

    def symbol_callgraph(self, root: str, symbol_name: str | None = None, limit: int = 50) -> dict[str, Any]:
        """Compute caller/callee callgraph for a specific symbol or top symbols in the project."""
        bounds_error = pagination_bounds_error(limit, 0)
        if bounds_error:
            return {"success": False, "status_code": 400, "terminal": True, "retryable": False,
                    "error": bounds_error, "nodes": [], "edges": []}
        if self.code_index is None:
            return {"success": False, "error": "code index unavailable", "nodes": [], "edges": []}
        resolved = self._root(root)
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        seen_nodes: set[str] = set()

        def add_node(name: str, kind: str, path: str = "") -> None:
            if name not in seen_nodes:
                seen_nodes.add(name)
                nodes.append({"id": name, "label": name, "kind": kind, "path": path})

        if self.code_index is not None:
            try:
                with self.code_index._lock, closing(self.code_index._connect()) as con:
                    if symbol_name:
                        sym_rows = con.execute(
                            "SELECT name,kind,path,line,end_line FROM symbols WHERE root=? AND (name=? OR lower(name)=lower(?)) LIMIT ?",
                            (resolved, symbol_name, symbol_name, limit),
                        ).fetchall()
                    else:
                        sym_rows = con.execute(
                            "SELECT name,kind,path,line,end_line FROM symbols WHERE root=? AND kind IN ('function','method','class') LIMIT ?",
                            (resolved, limit),
                        ).fetchall()

                    for row in sym_rows:
                        name, kind, path, line, end_line = str(row[0]), str(row[1]), str(row[2]), int(row[3]), int(row[4] or row[3])
                        add_node(name, kind, path)

                        # Find callers: references outside this symbol's line range
                        caller_rows = con.execute(
                            "SELECT DISTINCT path, line FROM refs WHERE root=? AND name=? AND (path<>? OR line < ? OR line > ?) LIMIT 15",
                            (resolved, name, path, line, end_line),
                        ).fetchall()
                        for c in caller_rows:
                            cpath, cline = str(c[0]), int(c[1])
                            caller_id = f"{Path(cpath).stem}:{cline}"
                            add_node(caller_id, "caller_site", cpath)
                            edges.append({"from": caller_id, "to": name, "type": "calls"})

                        # Find callees: symbols referenced within this symbol's line range
                        callee_rows = con.execute(
                            "SELECT DISTINCT name FROM refs WHERE root=? AND path=? AND line >= ? AND line <= ? AND name<>? LIMIT 15",
                            (resolved, path, line, end_line, name),
                        ).fetchall()
                        for cl in callee_rows:
                            cl_name = str(cl[0])
                            add_node(cl_name, "callee_symbol", path)
                            edges.append({"from": name, "to": cl_name, "type": "calls"})
            except Exception as exc:
                return {"success": False, "error": str(exc), "nodes": [], "edges": []}

        return {
            "success": True,
            "root": resolved,
            "symbol": symbol_name,
            "nodes": nodes,
            "edges": edges,
        }

    def detect_dead_code(self, root: str, limit: int = 50) -> dict[str, Any]:
        """Detect symbols (functions, methods, private classes) with zero incoming references."""
        resolved = self._root(root)
        dead: list[dict[str, Any]] = []

        EXCLUDED_NAMES = {
            "main", "init", "run", "setup", "teardown", "__init__",
            "Awake", "Start", "Update", "FixedUpdate", "LateUpdate", "OnEnable", "OnDisable", "OnDestroy",
            "OnTriggerEnter", "OnCollisionEnter", "OnGUI", "Reset",
        }

        if self.code_index is not None:
            try:
                with self.code_index._lock, closing(self.code_index._connect()) as con:
                    # The refs relation is a SQLite view over compressed graph
                    # payloads. Querying it once per symbol repeatedly expands
                    # every file payload, so materialize the project scan once
                    # in a connection-local table and index by name.
                    con.execute(
                        """CREATE TEMP TABLE IF NOT EXISTS _lah_dead_code_refs(
                               name TEXT NOT NULL,
                               path TEXT NOT NULL,
                               line INTEGER
                           )"""
                    )
                    con.execute(
                        """CREATE INDEX IF NOT EXISTS temp._lah_dead_code_refs_name_path_line
                           ON _lah_dead_code_refs(name, path, line)"""
                    )
                    con.execute("DELETE FROM temp._lah_dead_code_refs")
                    con.execute(
                        """INSERT INTO temp._lah_dead_code_refs(name, path, line)
                           SELECT DISTINCT name, path, line FROM refs WHERE root=?""",
                        (resolved,),
                    )
                    rows = con.execute(
                        """SELECT s.name, s.kind, s.path, s.line, s.container
                           FROM symbols s
                           WHERE s.root=?
                             AND s.kind IN ('function','method','class')
                             AND s.path NOT LIKE '%/test/%'
                             AND s.path NOT LIKE '%/tests/%'
                             AND s.path NOT LIKE '%_test.%'
                             AND s.path NOT LIKE '%.test.%'
                           ORDER BY s.path, s.line""",
                        (resolved,),
                    ).fetchall()

                    for row in rows:
                        name, kind, path, line, container = str(row[0]), str(row[1]), str(row[2]), int(row[3]), str(row[4] or "")
                        if name in EXCLUDED_NAMES or name.startswith("test_") or name.startswith("On"):
                            continue
                        if Path(path).name.lower() in ("main.py", "app.py", "index.ts", "index.js", "program.cs"):
                            continue

                        has_reference = con.execute(
                            """SELECT 1 FROM temp._lah_dead_code_refs
                               WHERE name=? AND (path<>? OR line<>?) LIMIT 1""",
                            (name, path, line),
                        ).fetchone()

                        if has_reference is None:
                            dead.append({
                                "name": name,
                                "kind": kind,
                                "path": path,
                                "line": line,
                                "container": container,
                                "reason": "0 references found across repository",
                            })
                            if len(dead) >= limit:
                                break
            except Exception as exc:
                return {"success": False, "error": str(exc), "dead_symbols": []}

        if not dead and self.code_index is None:
            try:
                with self._lock, closing(self._connect()) as con:
                    rows = con.execute(
                        """SELECT name, kind, path, line
                           FROM facts
                           WHERE root=? AND kind IN ('function', 'class')
                             AND path NOT LIKE '%/test/%' AND path NOT LIKE '%/tests/%'
                             AND path NOT LIKE '%_test.%' AND path NOT LIKE '%.test.%'
                           ORDER BY path, line""",
                        (resolved,),
                    ).fetchall()
                    for r in rows:
                        s_name, s_kind, s_path, s_line = str(r[0]), str(r[1]), str(r[2]), int(r[3])
                        if s_name in EXCLUDED_NAMES or s_name.startswith("test_") or s_name.startswith("On"):
                            continue
                        if Path(s_path).name.lower() in ("main.py", "app.py", "index.ts", "index.js", "program.cs"):
                            continue
                        count = con.execute(
                            "SELECT COUNT(*) FROM facts WHERE root=? AND (name=? OR value=?) AND path<>?",
                            (resolved, s_name, s_name, s_path),
                        ).fetchone()[0]
                        if count == 0:
                            dead.append({
                                "name": s_name,
                                "kind": s_kind,
                                "path": s_path,
                                "line": s_line,
                                "container": "",
                                "reason": "0 references found in deterministic facts",
                            })
                            if len(dead) >= limit:
                                break
            except Exception:
                pass

        return {
            "success": True,
            "root": resolved,
            "dead_symbols_count": len(dead),
            "dead_symbols": dead,
        }

