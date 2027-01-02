from __future__ import annotations

from contextlib import AbstractContextManager, closing
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from typing import Any
import uuid

from .cache import stable_hash
from .rag_state import RAGState
from .embedding_contracts import _E5_MODEL, _E5_REVISION, local_e5_tokenizer as _local_e5_tokenizer
from .process_utils import canonical_root
from .project_config import validate_document_language
from .rag_chunking import (
    _check_rag_publish_budget,
    _fragment_hash,
    _rag_source_still_current,
    _read_bounded_file,
    _serialize_embedding,
)
from .rag_constants import (
    EmbeddingChunkContractUnavailable,
    ProjectPolicySyncError,
    RAG_CHUNKER_VERSION,
    _INDEX_EMBED_BATCH_SIZE,
    _RAGSourceChangedBeforePublish,
)
from .rag_text import decode_rag_text
from .rag_outcomes import unconfirmed_embedding_result
from .scheduler import QueueFullError
from .request_budget import BudgetExceededError


from .sqlite_support import is_busy_error, retry_busy, write_transaction


RAGStore = None


def _embedding_scope_matches(route: dict[str, Any], result: dict[str, Any]) -> bool:
    """Keep private shadow batches and ordinary retrieval results disjoint."""
    if route.get("candidate_only") is not True:
        return all(
            "candidate_identity_sha256" not in row
            and row.get("candidate_only", False) is False
            and row.get("production_authorized", True) is True
            for row in (route, result)
        )

    from .nomic_contract import NOMIC_V2_MOE_MODEL
    from .nomic_managed_preset import NOMIC_Q5_SHA256
    from .nomic_retrieval_config import nomic_shadow_candidate_space_id

    identity = route.get("candidate_identity_sha256")
    if (type(identity) is not str or re.fullmatch(r"[a-f0-9]{64}", identity) is None
            or route.get("operation") != "document" or route.get("model") != NOMIC_V2_MOE_MODEL
            or route.get("backend") != "llama_cpp" or route.get("model_digest") != NOMIC_Q5_SHA256):
        return False
    try:
        space = nomic_shadow_candidate_space_id(route["device"], route["runtime_fingerprint"])
    except (KeyError, ValueError):
        return False
    return all(
        row.get("candidate_only") is True and row.get("production_authorized") is False
        and row.get("activation_allowed", False) is False
        and "qualification_id" not in row and "paired_qualification_id" not in row
        and row.get("candidate_identity_sha256") == identity
        and row.get("runtime_fingerprint") == route["runtime_fingerprint"]
        and row.get("embedding_space_id") == space
        for row in (route, result)
    )


class _RAGIndexLanguageProvenanceChanged(RuntimeError):
    pass


class _RAGIndexDeletedPathChanged(RuntimeError):
    pass


class RAGWorkspaceBindingConflict(ValueError):
    """Existing workspace belongs to a different or unresolved repository root."""


def _decode_workspace_read_uncertainty(raw: Any) -> set[str]:
    """Decode recorded uncertainty; malformed evidence remains unresolved."""
    if not raw:
        return set()
    try:
        values = json.loads(str(raw))
    except (TypeError, ValueError):
        return {"*"}
    if not isinstance(values, list):
        return {"*"}
    if any(not isinstance(path, str) or not path.strip() or "\x00" in path for path in values):
        return {"*"}
    return {path.replace("\\", "/") for path in values}


class RAGIndexMixin(RAGState):
    @staticmethod
    def _document_language(value: Any) -> str | None:
        return validate_document_language(value)

    @classmethod
    def _document_languages(cls, root: str | Path, values: Any) -> dict[str, str | None]:
        if values is None:
            return {}
        if not isinstance(values, dict) or len(values) > 4096:
            raise ValueError("document_languages must be a mapping with at most 4096 paths")
        root_path = Path(root).resolve()
        result: dict[str, str | None] = {}
        normalized_keys: set[str] = set()
        for raw_path, raw_language in values.items():
            if type(raw_path) is not str or not raw_path.strip() or "\0" in raw_path:
                raise ValueError("document_languages keys must be non-empty root-relative paths")
            relative = raw_path.replace("\\", "/")
            parts = relative.split("/")
            if (relative.startswith("/") or re.match(r"^[A-Za-z]:", relative)
                    or any(part in {"", ".", ".."} for part in parts)):
                raise ValueError("document_languages paths must be normalized root-relative paths without traversal")
            normalized = "/".join(parts)
            collision_key = os.path.normcase(normalized)
            if collision_key in normalized_keys:
                raise ValueError("document_languages contains colliding normalized paths")
            try:
                (root_path / Path(*parts)).resolve(strict=False).relative_to(root_path)
            except (OSError, RuntimeError, ValueError) as exc:
                raise ValueError("document_languages path escapes the authorized root") from exc
            result[normalized] = cls._document_language(raw_language)
            normalized_keys.add(collision_key)
        return result

    @staticmethod
    def _document_route_id(route: dict[str, Any] | None) -> str | None:
        if route is None:
            return None
        from .cache import stable_hash
        identity = {key: route.get(key) for key in (
            "language", "model", "backend", "device", "model_digest", "model_revision",
        )}
        if isinstance(route.get("embedding_space_id"), str):
            identity["embedding_space_id"] = route["embedding_space_id"]
        return stable_hash(identity)

    @staticmethod
    def _document_vector_identity(route: dict[str, Any] | None) -> tuple[Any, ...] | None:
        if route is None:
            return None
        identity = tuple(route.get(key) for key in (
            "model", "backend", "device", "model_digest", "model_revision",
        ))
        return (*identity, route["embedding_space_id"]) if isinstance(route.get("embedding_space_id"), str) else identity

    def _nomic_index_selected(self) -> bool:
        from .nomic_managed_retrieval import nomic_managed_retrieval_requested
        return (getattr(self, "_managed_structural_identity", None) is None
                and (getattr(self, "_nomic_namespace_selected", False)
                     or nomic_managed_retrieval_requested(self.config)))

    def _embedding_route_disabled(self) -> bool:
        if self._nomic_index_selected():
            return False
        features = self.config.get("features", {})
        models = self.config.get("models", {})
        if isinstance(models, dict) and "embedding" in models:
            model = models["embedding"]
            if not isinstance(model, str) or not model.strip() or "\0" in model:
                return True
            from .nomic_contract import is_nomic_v2_moe_model

            if is_nomic_v2_moe_model(model):
                return self._embedding_retrieval_route("document", language="und") is None
        return isinstance(features, dict) and (
            features.get("rag", True) is False or features.get("local_models", True) is False
        )

    def _embedding_retrieval_route(
        self, operation: str, *, language: str | None = None,
    ) -> dict[str, Any] | None:
        from .model_capability_matrix import current_embedding_retrieval_route

        route_options = {"language": language} if language is not None else {}
        if self._nomic_index_selected():
            from .nomic_managed_retrieval import configured_nomic_retrieval_route
            return configured_nomic_retrieval_route(self.config, operation=operation, **route_options)
        return current_embedding_retrieval_route(self.config, operation=operation, **route_options)

    def _embedding_document_route(
        self, language: str | None,
    ) -> tuple[str | None, dict[str, Any] | None]:
        # Keep unknown-language documents in the same searchable route set as
        # language-tagged documents. `und` is the canonical stored label.
        language = str(language or "und").strip().casefold() or "und"
        route = self._embedding_retrieval_route("document", language=language)
        if route is not None:
            language = str(route.get("language") or language)
        return language, route

    @staticmethod
    def _embedding_route_matches(route: Any, result: Any) -> bool:
        """Match configured selectors against the actual loaded embedding route.

        `auto` is a selector, not a runtime identity. A configured digest or
        revision must match at least one observed identity; any identity that
        is present on both sides must agree.
        """
        if (not isinstance(route, dict) or not isinstance(result, dict) or result.get("success") is not True
                or unconfirmed_embedding_result(result) is not None):
            return False
        if not _embedding_scope_matches(route, result):
            return False
        if "qualification_id" in route and any(
                result.get(key) != route.get(key) for key in
                ("runtime_fingerprint", "embedding_space_id", "qualification_id")):
            return False
        expected_model = route.get("model")
        actual_model = result.get("model")
        if not isinstance(expected_model, str) or not expected_model.strip() or actual_model != expected_model:
            return False
        for key in ("backend", "device"):
            expected = route.get(key)
            actual = result.get(key)
            if not isinstance(actual, str) or not actual.strip():
                return False
            if (isinstance(expected, str) and expected.strip()
                    and expected.strip().casefold() not in {"auto", "unknown"}
                    and expected.strip().casefold() != actual.strip().casefold()):
                return False
        expected_digest = route.get("model_digest")
        actual_digest = result.get("model_digest")
        expected_revision = route.get("model_revision")
        actual_revision = result.get("model_revision")
        matches: list[bool] = []
        for expected, actual in ((expected_digest, actual_digest), (expected_revision, actual_revision)):
            if isinstance(expected, str) and expected.strip():
                if isinstance(actual, str) and actual.strip():
                    if expected.strip().casefold() != actual.strip().casefold():
                        return False
                    matches.append(True)
        expected_space = route.get("embedding_space_id")
        if isinstance(expected_space, str) and result.get("embedding_space_id") != expected_space:
            return False
        pinned = any(isinstance(value, str) and value.strip()
                     for value in (expected_digest, expected_revision, expected_space))
        space_matches = (isinstance(expected_space, str) and bool(expected_space.strip())
                         and result.get("embedding_space_id") == expected_space)
        return not pinned or any(matches) or space_matches

    def _prepare_nomic_chunk_groups(self, seeds, *, should_yield=None):
        """One owned tokenizer session per bounded same-language group of misses."""
        prepare = getattr(self.services, "prepare_nomic_document_chunks", None)
        if not callable(prepare):
            return {"success": False, "error_code": "embedding_chunk_limit_unavailable",
                    "request_not_sent": True, "terminal": True, "retryable": False}
        grouped = {}
        for index, (text, route) in enumerate(seeds):
            grouped.setdefault(route["language"], []).append((index, text, route))
        result = [None] * len(seeds)
        class Cancellation:
            def is_set(self):
                return callable(should_yield) and should_yield()
        cancel = Cancellation()
        for language, rows in grouped.items():
            for offset in range(0, len(rows), 64):
                batch = rows[offset:offset + 64]
                route = batch[0][2]
                if cancel.is_set():
                    return {"success": False, "cancelled": True, "request_not_sent": True,
                            "terminal": True, "retryable": False}
                if not _embedding_scope_matches(route, route) or any(row[2] != route for row in batch):
                    return {"success": False, "error_code": "embedding_route_identity_changed",
                            "request_not_sent": True, "terminal": True, "retryable": False}
                # Keep an independent record of each exact split. Owner cleanup
                # and route identity alone cannot detect swapped or edited groups.
                observed = []

                def record_split(chunks, fits, *, require_fit):
                    parts = self._split_chunks_by_fit(chunks, fits, require_fit=require_fit)
                    observed.append((tuple(chunks), require_fit, [p for p in parts if p.strip()]))
                    return parts

                response = prepare([row[1] for row in batch], language=language,
                    splitter=record_split, priority=0 if callable(should_yield) else 2,
                    cancel_event=cancel)
                uncertain = unconfirmed_embedding_result(response)
                if uncertain is not None:
                    return uncertain
                if not isinstance(response, dict) or response.get("success") is not True:
                    return response if isinstance(response, dict) else {"success": False,
                            "error_code": "embedding_chunk_limit_unavailable", "retryable": False}
                groups = response.get("chunks")
                # Private batches share a session whose cleanup is attested
                # only after the entire build. Production needs per-call proof.
                if (not _embedding_scope_matches(route, response)
                        or (route.get("candidate_only") is not True and response.get("cleanup_confirmed") is not True)
                        or any(response.get(key) != route.get(key) for key in
                               ("runtime_fingerprint", "embedding_space_id", "qualification_id"))
                        or type(groups) is not list or len(groups) != len(batch)
                        or len(observed) != len(batch)
                        or any(type(parts) is not list or not parts or any(
                               type(part) is not str or not part.strip() for part in parts) for parts in groups)
                        or any(inputs != (row[1],) or required is not True or parts != expected
                               for row, parts, (inputs, required, expected) in zip(batch, groups, observed))
                        or cancel.is_set()):
                    return {"success": False, "error_code": "embedding_chunk_contract_unconfirmed",
                            "terminal": True, "retryable": False}
                for row, (_, _, parts) in zip(batch, observed):
                    result[row[0]] = parts
        return {"success": True, "chunks": result}

    def _embedding_safe_chunks(
        self, chunks: list[str], route: dict[str, Any] | None,
    ) -> list[str]:
        """Split configured-route chunks that cannot fit embedding model input."""
        if not route or not isinstance(route.get("model"), str):
            return chunks
        chunks = [chunk for chunk in chunks if chunk.strip()]
        if not chunks:
            return []

        services = getattr(self, "services", None)
        embeddings = getattr(services, "embeddings", None)
        model = getattr(embeddings, "_model", None)
        loaded_route_model = (
            model is not None
            and getattr(embeddings, "_loaded_model_name", None) == route.get("model")
        )
        if (route.get("model") == _E5_MODEL and route.get("model_revision") == _E5_REVISION
                and route.get("backend") in {"sentence-transformers", "openvino", "auto"}
                and (not loaded_route_model or not callable(getattr(getattr(model, "tokenizer", None), "encode", None)))):
            max_length = min(512, getattr(embeddings, "max_seq_length", 512) or 512,
                             (getattr(model, "max_seq_length", 512) or 512) if loaded_route_model else 512)
            try:
                # Full-index file workers share one cached tokenizer, not a loaded
                # embedding model. No network or accelerator admission is needed.
                tokenizer = _local_e5_tokenizer()
                def fits(part: str) -> bool:
                    return len(tokenizer.encode("passage: " + part, add_special_tokens=True,
                                                truncation=False)) <= max_length
                # The exact pinned tokenizer certifies each nonblank leaf as it
                # is emitted. Do not encode the identical result a second time.
                return [part for part in self._split_chunks_by_fit(chunks, fits, require_fit=True) if part.strip()]
            except Exception as exc:
                raise EmbeddingChunkContractUnavailable(
                    "Exact E5 tokenizer unavailable; cache the pinned tokenizer before indexing."
                ) from exc

        if loaded_route_model:
            max_length = getattr(model, "max_seq_length", None)
            prompt_getter = getattr(embeddings, "_embedding_prompt", None)
            if type(max_length) is int and max_length > 0 and callable(prompt_getter):
                try:
                    prompt = prompt_getter(False)
                except Exception:
                    # Preserve the embedding admission failure when prompt
                    # metadata cannot be established; do not guess a limit.
                    return chunks
                if not isinstance(prompt, str):
                    return chunks
                from .auxiliary_execution import AuxiliaryAdmissionError, auxiliary_model_tokens

                def fits(part: str) -> bool:
                    try:
                        auxiliary_model_tokens(model, [prompt + part], max_length=max_length)
                        return True
                    except AuxiliaryAdmissionError as exc:
                        if exc.result().get("error_code") == "invalid_auxiliary_input":
                            return False
                        raise

                # Tokenizer batch calls avoid repeating Python overhead for
                # every ordinary chunk. Keep exact, untruncated token counts;
                # oversized chunks still use the conservative recursive check.
                tokenizer = getattr(model, "tokenizer", None)
                if callable(tokenizer):
                    try:
                        encoded = tokenizer(
                            [prompt + part for part in chunks],
                            add_special_tokens=True, truncation=False, padding=False,
                        )
                        token_ids = encoded["input_ids"]
                        lengths = [len(ids) for ids in token_ids]
                        if len(lengths) == len(chunks):
                            result: list[str] = []
                            for part, token_count in zip(chunks, lengths):
                                if token_count <= max_length:
                                    result.append(part)
                                else:
                                    result.extend(self._split_chunks_by_fit([part], fits))
                            return [part for part in result if part.strip()]
                    except Exception:
                        pass

                return [part for part in self._split_chunks_by_fit(chunks, fits) if part.strip()]

        # Cold BGE-small route has a verified 512-position limit. Reserve
        # 32 UTF-8 bytes for prompt and special-token overhead; do not load it.
        if (
            route["model"].casefold() == "harfusha/local-ai-hub-bge-small-en-v1-5-code"
            and not loaded_route_model
        ):
            return [
                part for part in self._split_chunks_by_fit(
                    chunks, lambda part: len(part.encode("utf-8")) <= 448,
                )
                if part.strip()
            ]
        return chunks

    @staticmethod
    def _split_chunks_by_fit(chunks: list[str], fits: Any, *, require_fit: bool = False) -> list[str]:
        """Deterministically bisect oversized chunks without dropping characters.

        Exact E5 mode refuses a nonblank irreducible leaf, rather than relying
        on a second pass over successful outputs. Generic callers keep their
        historical one-character fallback.
        """
        result: list[str] = []
        pending = list(reversed(chunks))
        while pending:
            part = pending.pop()
            if fits(part):
                result.append(part)
                continue
            if len(part) <= 1:
                if require_fit and part.strip():
                    raise ValueError("tokenizer could not partition source")
                result.append(part)
                continue
            midpoint = len(part) // 2
            # Prefer whitespace, then punctuation, near midpoint. This keeps
            # identifiers intact when possible and always makes strict progress.
            radius = max(1, len(part) // 8)
            lower = max(0, midpoint - radius)
            upper = min(len(part) - 1, midpoint + radius)
            whitespace = [i for i in range(lower, upper + 1) if part[i].isspace()]
            punctuation = set(".,;:()[]{}=+-/*\\<>\"'`|")
            candidates = whitespace or [i for i in range(lower, upper + 1) if part[i] in punctuation]
            boundary = min(candidates, key=lambda i: (abs(i - midpoint), i)) if candidates else midpoint
            split = boundary + 1
            if split >= len(part):
                split = midpoint
            pending.append(part[split:])
            pending.append(part[:split])
        return result

    @staticmethod
    def _get_ts_language(language: str) -> Any:
        """Load a tree-sitter Language object for the given language identifier."""
        if os.name == "nt" and sys.version_info >= (3, 13):
            return None
        try:
            from tree_sitter import Language
            if language in ("python",):
                import tree_sitter_python
                return Language(tree_sitter_python.language())
            elif language in ("c_sharp",):
                import tree_sitter_c_sharp
                return Language(tree_sitter_c_sharp.language())
            elif language in ("typescript",):
                import tree_sitter_typescript
                return Language(tree_sitter_typescript.language_typescript())
            elif language in ("javascript",):
                import tree_sitter_javascript
                return Language(tree_sitter_javascript.language())
        except Exception:
            pass
        return None

    def _text_chunks(self, text: str, size: int, overlap: int) -> list[str]:
        """Paragraph/newline-aware overlap chunker (original logic)."""
        size = max(1, size)
        overlap = min(max(0, overlap), size // 3)
        if len(text) <= size:
            return [text] if text.strip() else []
        chunks: list[str] = []
        start = 0
        while start < len(text):
            end = min(len(text), start + size)
            piece = text[start:end]
            if end < len(text):
                split = max(piece.rfind("\n\n"), piece.rfind("\n"))
                if split > size // 2:
                    end = start + split
                    piece = text[start:end]
            if piece.strip():
                chunks.append(piece)
            if end >= len(text):
                break
            start = max(start + 1, end - overlap)
        return chunks

    @staticmethod
    def _workspace_embedding_space_key(workspace: str) -> str:
        return "workspace_embedding_space:" + stable_hash({"workspace": workspace})

    @staticmethod
    def _workspace_chunker_version_key(workspace: str) -> str:
        return "workspace_chunker_version:" + stable_hash({"workspace": workspace})

    def _stored_workspace_chunker_version(
        self, con: sqlite3.Connection, workspace: str,
    ) -> str | None:
        row = con.execute(
            "SELECT value FROM rag_meta WHERE key=?",
            (self._workspace_chunker_version_key(workspace),),
        ).fetchone()
        return str(row[0]) if row is not None and row[0] else None

    def _rag_chunker_version(self) -> str:
        return RAG_CHUNKER_VERSION

    def _workspace_chunker_index_is_current(
        self, con: sqlite3.Connection, workspace: str,
    ) -> bool:
        stored = self._stored_workspace_chunker_version(con, workspace)
        if stored is not None:
            return stored == self._rag_chunker_version()
        has_files = con.execute(
            "SELECT 1 FROM files WHERE workspace=? LIMIT 1", (workspace,),
        ).fetchone()
        has_chunks = con.execute(
            "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,),
        ).fetchone()
        return has_files is None and has_chunks is None

    def _store_workspace_chunker_version(
        self, con: sqlite3.Connection, workspace: str,
    ) -> None:
        con.execute(
            "INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
            (self._workspace_chunker_version_key(workspace), self._rag_chunker_version()),
        )

    @staticmethod
    def _workspace_index_generation_key(workspace: str) -> str:
        return "workspace_index_generation:" + stable_hash({"workspace": workspace})

    @staticmethod
    def _workspace_publication_key(workspace: str) -> str:
        return "workspace_publication:" + stable_hash({"workspace": workspace})

    @staticmethod
    def _project_root_identity(root: str | Path) -> str:
        canonical = canonical_root(str(Path(root).resolve(strict=False)))
        return stable_hash({"root": canonical})

    @staticmethod
    def _workspace_root_identity_key(workspace: str) -> str:
        return "workspace_root_identity:" + stable_hash({"workspace": workspace})

    @staticmethod
    def _workspace_has_rows(con: sqlite3.Connection, workspace: str) -> bool:
        """Whether any repository-owned RAG table already uses this workspace."""
        return any(
            con.execute(f"SELECT 1 FROM {table} WHERE workspace=? LIMIT 1", (workspace,)).fetchone()
            is not None
            for table in ("files", "chunks", "rag_documents", "project_file_owners")
        )

    def _set_workspace_repository_id(self, workspace: str, repository_id: str) -> None:
        guard = getattr(self, "_workspace_locks_guard", None)
        if guard is None:
            guard = threading.Lock()
            self._workspace_locks_guard = guard
        cache = getattr(self, "_workspace_repository_ids", None)
        if cache is None:
            cache = {}
            self._workspace_repository_ids = cache
        with guard:
            if repository_id:
                cache[workspace] = repository_id
            else:
                cache.pop(workspace, None)

    def _get_workspace_repository_id(self, workspace: str) -> str:
        guard = getattr(self, "_workspace_locks_guard", None)
        cache = getattr(self, "_workspace_repository_ids", None)
        if guard is None or not isinstance(cache, dict):
            return ""
        with guard:
            value = cache.get(workspace, "")
        return value if isinstance(value, str) else ""

    def _verified_workspace_root_binding(self, *, workspace: str, root: str,
                                         metadata_only: bool = False,
                                         connection: sqlite3.Connection | None = None) -> tuple[Path, bool]:
        """Require an exact repository/workspace binding before workspace access.

        A legacy populated workspace without a recorded root is ambiguous. It is
        rejected rather than adopted; callers can reindex current repository
        files under a new workspace while leaving the old rows untouched.
        """
        if type(root) is not str or not root or root != root.strip() or "\x00" in root:
            raise ValueError("RAG root must be a canonical non-empty path string")
        try:
            resolved = Path(root).resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise ValueError("RAG root must be an existing repository directory") from exc
        if (
            not resolved.is_dir()
            or Path(root).is_symlink()
            or os.path.normcase(str(Path(root).absolute())) != os.path.normcase(str(resolved))
        ):
            raise ValueError("RAG root must be a real canonical directory without symlink aliases")
        if (
            type(workspace) is not str
            or not workspace
            or workspace != workspace.strip()
            or "\x00" in workspace
            or len(workspace) > 256
            or "/" in workspace
            or "\\" in workspace
            or any(ord(character) < 32 or ord(character) == 127 for character in workspace)
        ):
            raise ValueError("RAG workspace must be a canonical bounded identifier")

        expected_identity = self._project_root_identity(resolved)
        root_key = self._workspace_root_identity_key(workspace)
        connection_context: AbstractContextManager[sqlite3.Connection]
        if connection is not None:
            if not metadata_only:
                raise ValueError("shared root binding snapshot is metadata-only")
            from contextlib import nullcontext
            connection_context = nullcontext(connection)
        elif metadata_only:
            from .sqlite_support import connect_sqlite
            connection_context = closing(connect_sqlite(self.db_path, timeout_seconds=5.0, read_only=True, wal=False))
        else:
            connection_context = closing(self._connect())
        with connection_context as con:
            if metadata_only and connection is None:
                con.execute("BEGIN")
            bound = con.execute(
                "SELECT value FROM rag_meta WHERE key=?", (root_key,)
            ).fetchone()
            if bound is None:
                if self._workspace_has_rows(con, workspace):
                    raise RAGWorkspaceBindingConflict(
                        "populated RAG workspace has no repository binding; existing rows were preserved; "
                        "index the repository under a new workspace"
                    )

        if bound is not None and str(bound[0]) != expected_identity:
            raise RAGWorkspaceBindingConflict("RAG workspace is already bound to a different repository root")
        return resolved, bound is not None

    def require_workspace_root_metadata(self, *, workspace: str, root: str,
                                        _connection: sqlite3.Connection | None = None) -> None:
        """Status-only binding check: no project config/Git or retrieval identity mutation."""
        _resolved, bound = self._verified_workspace_root_binding(
            workspace=workspace, root=root, metadata_only=True, connection=_connection,
        )
        if not bound:
            raise RAGWorkspaceBindingConflict("structural status workspace has no repository binding")

    def require_workspace_root(self, *, workspace: str, root: str) -> None:
        resolved, bound = self._verified_workspace_root_binding(workspace=workspace, root=root)
        if not bound:
            self._set_workspace_repository_id(workspace, "")
            return

        repository_id = ""
        try:
            project_context = self.project_context(resolved)
            candidate_id = getattr(project_context, "coordination_id", "")
            if (
                isinstance(candidate_id, str)
                and candidate_id
                and candidate_id == candidate_id.strip()
                and "\x00" not in candidate_id
            ):
                repository_id = candidate_id
        except Exception:
            repository_id = ""
        self._set_workspace_repository_id(workspace, repository_id)

    @staticmethod
    def _workspace_project_config_key(
        workspace: str, root_identity: str = ""
    ) -> str:
        return "workspace_project_config:" + stable_hash({
            "workspace": workspace, "root": root_identity,
        })

    @staticmethod
    def _workspace_read_uncertainty_key(workspace: str) -> str:
        return "workspace_read_uncertainty:" + stable_hash({"workspace": workspace})

    def _workspace_read_uncertain_paths(self, con: sqlite3.Connection, workspace: str) -> set[str]:
        key = self._workspace_read_uncertainty_key(workspace)
        row = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
        return _decode_workspace_read_uncertainty(None if row is None else row[0])

    @staticmethod
    def _uncertainty_path_is_absent(root: Path, relative: str) -> bool:
        """Prove absence only for a normalized, unlinked root-relative path."""
        parts = relative.split("/")
        if (relative == "*" or "\\" in relative or ":" in relative
                or any(part in {"", ".", ".."} for part in parts)):
            return False
        candidate = root.joinpath(*parts)
        try:
            if candidate.resolve(strict=False) != candidate:
                return False
        except (OSError, RuntimeError, ValueError):
            return False
        try:
            candidate.lstat()
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            pass
        return False

    def _update_workspace_read_uncertainty(
        self, con: sqlite3.Connection, workspace: str,
        *, uncertain_paths: set[str] | None = None, clear_paths: set[str] | None = None,
        bump_generation: bool = True,
    ) -> bool:
        key = self._workspace_read_uncertainty_key(workspace)
        current = self._workspace_read_uncertain_paths(con, workspace)
        updated = current - {str(path).replace("\\", "/") for path in (clear_paths or set())}
        updated |= {str(path).replace("\\", "/") for path in (uncertain_paths or set())}
        if updated == current:
            return False
        if updated:
            con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)", (
                key, json.dumps(sorted(updated), separators=(",", ":")),
            ))
        else:
            con.execute("DELETE FROM rag_meta WHERE key=?", (key,))
        if bump_generation:
            self._bump_workspace_index_generation(con, workspace)
        return True

    def _publish_workspace_read_uncertainty(
        self, workspace: str, uncertain_paths: set[str]
    ) -> None:
        if not uncertain_paths:
            return

        def publish() -> None:
            with closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="RAG read uncertainty"
            ):
                changed = self._update_workspace_read_uncertainty(
                    con, workspace,
                    uncertain_paths=uncertain_paths,
                    bump_generation=False,
                )
                if changed:
                    self._bump_workspace_index_generation(con, workspace)

        retry_busy(
            publish,
            retries=self._sqlite_write_retries,
            base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
        )

    def _sync_workspace_project_policy_identity(
        self,
        root: str | Path,
        workspace: str,
        project_context: Any | None,
    ) -> int:
        """Bind policy state to one root and prune only paths conclusively rejected."""
        digest = getattr(project_context, "config_digest", None)
        root_path = Path(root).resolve(strict=False)
        root_identity = self._project_root_identity(root_path)
        context_root = getattr(project_context, "root", None)
        if context_root is not None and self._project_root_identity(context_root) != root_identity:
            raise ProjectPolicySyncError(
                "project policy context belongs to a different root",
                retryable=False,
            )
        key = self._workspace_project_config_key(workspace, root_identity)
        root_key = self._workspace_root_identity_key(workspace)
        if project_context is None or not isinstance(digest, str) or not digest:
            with closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="RAG project policy identity"
            ):
                bound = con.execute("SELECT value FROM rag_meta WHERE key=?", (root_key,)).fetchone()
                if bound is not None and str(bound[0]) != root_identity:
                    raise ProjectPolicySyncError(
                        "RAG workspace is already bound to a different project root",
                        retryable=False,
                    )
                if bound is None:
                    if self._workspace_has_rows(con, workspace):
                        raise ProjectPolicySyncError(
                            "populated RAG workspace has no repository binding; existing rows were preserved; "
                            "index the repository under a new workspace",
                            retryable=False,
                        )
                    con.execute(
                        "INSERT INTO rag_meta(key,value) VALUES(?,?)", (root_key, root_identity)
                    )
            return 0
        with closing(self._connect()) as con:
            bound_root = con.execute("SELECT value FROM rag_meta WHERE key=?", (root_key,)).fetchone()
            if bound_root is not None and str(bound_root[0]) != root_identity:
                raise ProjectPolicySyncError(
                    "RAG workspace is already bound to a different project root",
                    retryable=False,
                )
            previous = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
            previous_digest = str(previous[0]) if previous is not None else None
            if previous_digest == digest and bound_root is not None:
                return 0
            rows = con.execute(
                "SELECT f.path FROM files f WHERE f.workspace=? AND NOT EXISTS ("
                "SELECT 1 FROM rag_documents d WHERE d.workspace=f.workspace AND d.path=f.path)",
                (workspace,),
            ).fetchall()
            has_chunks = con.execute(
                "SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)
            ).fetchone()
            if bound_root is None and (rows or has_chunks is not None):
                raise ProjectPolicySyncError(
                    "populated RAG workspace has no repository binding; existing rows were preserved; "
                    "index the repository under a new workspace",
                    retryable=False,
                )

        cfg = self.config.get("rag", {})
        extensions = {str(ext).lower() for ext in cfg.get("extensions", [])}
        ignored = {str(name).lower() for name in cfg.get("ignore_dirs", [])}
        max_bytes = int(cfg.get("max_file_bytes", 2_000_000))
        settings = project_context.settings
        if settings.max_file_size_bytes is not None:
            max_bytes = min(max_bytes, int(settings.max_file_size_bytes))
        rag_enabled = self._project_phase_allowed(project_context, "rag")
        rejected: list[str] = []
        uncertain: set[str] = set()
        for row in rows:
            rel = str(row[0]).replace("\\", "/")
            try:
                candidate = (root_path / rel).resolve(strict=False)
                candidate.relative_to(root_path)
                stat = candidate.stat()
                if not candidate.is_file():
                    rejected.append(rel)
                    continue
                api = self.project_config_api()
                kind = api.custom_extension_kind(candidate.name, settings) if api is not None else None
                if (
                    not rag_enabled
                    or any(part.lower() in ignored for part in Path(rel).parts[:-1])
                    or (extensions and candidate.suffix.lower() not in extensions and kind != "text")
                    or int(stat.st_size) > max_bytes
                ):
                    rejected.append(rel)
                    continue
                allowed, kind = self._project_path_decision(
                    root_path, candidate, project_context, phase="rag",
                    size_bytes=int(stat.st_size),
                )
                if not allowed or kind == "binary":
                    rejected.append(rel)
            except ValueError:
                rejected.append(rel)
                continue
            except OSError as exc:
                if exc.errno in {errno.ENOENT, errno.ENOTDIR}:
                    rejected.append(rel)
                    continue
                uncertain.add(rel)
            except RuntimeError:
                uncertain.add(rel)

        if uncertain:
            self._publish_workspace_read_uncertainty(workspace, uncertain)
            raise ProjectPolicySyncError(
                "project policy scan could not verify indexed paths; retry required",
                retryable=True,
            )

        def verify_current_context() -> None:
            current_context = self.project_context(root_path)
            current_digest = getattr(current_context, "config_digest", None)
            current_root = getattr(current_context, "root", None)
            if (
                current_digest != digest
                or (current_root is not None and self._project_root_identity(current_root) != root_identity)
            ):
                raise ProjectPolicySyncError(
                    "project policy changed during RAG policy synchronization",
                    retryable=True,
                )

        def persist_identity() -> int:
            # Project config reads stay outside the SQLite writer transaction.
            verify_current_context()
            with closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="RAG project policy sync"
            ):
                current_root = con.execute(
                    "SELECT value FROM rag_meta WHERE key=?", (root_key,)
                ).fetchone()
                if current_root is not None and str(current_root[0]) != root_identity:
                    raise ProjectPolicySyncError(
                        "RAG workspace was concurrently bound to a different project root",
                        retryable=False,
                    )
                current = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
                current_digest = str(current[0]) if current is not None else None
                if current_digest == digest and current_root is not None:
                    return 0
                if current_digest != previous_digest:
                    raise ProjectPolicySyncError(
                        "project policy identity changed during RAG policy synchronization",
                        retryable=True,
                    )
                removed_paths: set[str] = set()
                if rejected:
                    # Recheck the bounded rejected paths inside the writer CAS.
                    # A file may now be a separately ingested document or no
                    # longer exist. Foreign ownership is an inconsistent binding,
                    # not authority to delete another root's retained data.
                    owner_root = str(root_path)
                    paths = sorted(set(rejected))
                    for offset in range(0, len(paths), 400):
                        batch = paths[offset : offset + 400]
                        placeholders = ",".join("?" for _ in batch)
                        observed = con.execute(
                            f"""SELECT f.path,
                                EXISTS (SELECT 1 FROM rag_documents d WHERE d.workspace=f.workspace AND d.path=f.path),
                                EXISTS (SELECT 1 FROM project_file_owners o WHERE o.workspace=f.workspace
                                        AND o.path=f.path AND o.root IS NOT ?)
                                FROM files f WHERE f.workspace=? AND f.path IN ({placeholders})""",
                            (owner_root, workspace, *batch),
                        ).fetchall()
                        if any(row[2] for row in observed):
                            raise ProjectPolicySyncError(
                                "RAG policy synchronization found conflicting workspace ownership; existing rows were preserved",
                                retryable=False,
                            )
                        current_paths = [str(row[0]) for row in observed if not row[1]]
                        if not current_paths:
                            continue
                        current_marks = ",".join("?" for _ in current_paths)
                        params = (workspace, *current_paths)
                        con.execute(
                            f"DELETE FROM chunks WHERE workspace=? AND path IN ({current_marks})", params,
                        )
                        removed = con.execute(
                            f"DELETE FROM files WHERE workspace=? AND path IN ({current_marks})", params,
                        )
                        if removed.rowcount != len(current_paths):
                            raise ProjectPolicySyncError(
                                "RAG indexed paths changed during policy synchronization", retryable=True,
                            )
                        con.execute(
                            f"DELETE FROM rag_file_chunker_versions WHERE workspace=? AND path IN ({current_marks})", params,
                        )
                        con.execute(
                            f"DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path IN ({current_marks})",
                            (workspace, owner_root, *current_paths),
                        )
                        self._delete_chunk_fts_paths(con, workspace, current_paths)
                        removed_paths.update(current_paths)
                    if removed_paths:
                        self._update_workspace_read_uncertainty(
                            con, workspace, clear_paths=removed_paths, bump_generation=False
                        )
                con.execute(
                    "INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                    (root_key, root_identity),
                )
                con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)", (key, digest))
                self._bump_workspace_index_generation(con, workspace)
            return len(removed_paths)

        return retry_busy(
            persist_identity,
            retries=5,
            base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
        )

    def _workspace_index_generation(self, con: sqlite3.Connection, workspace: str) -> int:
        key = self._workspace_index_generation_key(workspace)
        row = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
        try:
            return max(0, int(row[0])) if row and row[0] is not None else 0
        except (TypeError, ValueError):
            return 0

    def _bump_workspace_index_generation(self, con: sqlite3.Connection, workspace: str) -> int:
        key = self._workspace_index_generation_key(workspace)
        generation = self._workspace_index_generation(con, workspace) + 1
        con.executemany(
            "INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
            [(key, str(generation)),
             (self._workspace_publication_key(workspace), f"{generation}:{uuid.uuid4().hex}")],
        )
        return generation

    def _workspace_publication(
        self, con: sqlite3.Connection, workspace: str, generation: int,
    ) -> str | None:
        row = con.execute(
            "SELECT value FROM rag_meta WHERE key=?", (self._workspace_publication_key(workspace),),
        ).fetchone()
        if not row or not isinstance(row[0], str):
            return None
        recorded_generation, _, nonce = row[0].partition(":")
        if recorded_generation != str(generation) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
            return None
        return nonce

    def _stored_workspace_embedding_space(
        self, con: sqlite3.Connection, workspace: str
    ) -> str | None:
        key = self._workspace_embedding_space_key(workspace)
        row = con.execute("SELECT value FROM rag_meta WHERE key=?", (key,)).fetchone()
        return str(row[0]) if row and row[0] else None

    @staticmethod
    def _workspace_has_vectors_in_space(con: sqlite3.Connection, workspace: str, space: str) -> bool:
        return con.execute(
            """SELECT 1 FROM chunks WHERE workspace=? AND embedding_space=?
               AND embedding IS NOT NULL AND length(embedding)>0
               AND NOT (typeof(embedding)='text' AND trim(embedding)='[]')
               AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D') LIMIT 1""",
            (workspace, space),
        ).fetchone() is not None

    @staticmethod
    def _workspace_has_stale_vectors(con: sqlite3.Connection, workspace: str, space: str) -> bool:
        return con.execute(
            """SELECT 1 FROM chunks WHERE workspace=? AND COALESCE(embedding_space,'')<>''
               AND COALESCE(embedding_space,'')<>? LIMIT 1""",
            (workspace, space),
        ).fetchone() is not None

    @staticmethod
    def _workspace_reindex_target_key(workspace: str) -> str:
        return f"workspace_reindex_target:{workspace}"

    def _stored_workspace_reindex_target(
        self, con: sqlite3.Connection, workspace: str
    ) -> str | None:
        row = con.execute(
            "SELECT value FROM rag_meta WHERE key=?",
            (self._workspace_reindex_target_key(workspace),),
        ).fetchone()
        return str(row[0]) if row and row[0] else None

    def _request_workspace_reindex(self, workspace: str, embedding_space: str) -> None:
        key = self._workspace_reindex_target_key(workspace)

        def persist() -> None:
            with closing(self._connect()) as con:
                if self._stored_workspace_reindex_target(con, workspace) == embedding_space:
                    return
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="RAG embedding-space reindex request"):
                    if self._stored_workspace_reindex_target(con, workspace) != embedding_space:
                        con.execute(
                            "INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)",
                            (key, embedding_space),
                        )

        retry_busy(
            persist,
            retries=self._sqlite_write_retries,
            base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
        )

    def _store_workspace_embedding_space(
        self, con: sqlite3.Connection, workspace: str, embedding_space: str
    ) -> None:
        key = self._workspace_embedding_space_key(workspace)
        con.execute("INSERT OR REPLACE INTO rag_meta(key,value) VALUES(?,?)", (key, embedding_space))

    def _embedding_space_is_resolved(self, result: dict[str, Any] | None = None) -> bool:
        if isinstance(result, dict) and result.get("embedding_space_id"):
            return True
        service_space = getattr(self.services, "space_id", None)
        if service_space and not callable(service_space):
            return True
        if isinstance(result, dict) and result.get("success"):
            embeddings = result.get("embeddings")
            if isinstance(embeddings, (list, tuple)) and embeddings:
                return True
        embedder = getattr(self.services, "embeddings", None)
        if getattr(embedder, "_active_cache_identity", None):
            return True
        if callable(getattr(embedder, "embedding_space_id", None)):
            # The configured revision cannot attest the unloaded backend or its vector space.
            return False
        models = self.config.get("models", {})
        return bool(
            models.get("embedding_digest") or models.get("embedding_revision")
        )

    def _embedding_space_cache_identity_known(self) -> bool:
        service_space = getattr(self.services, "space_id", None)
        if service_space and not callable(service_space):
            return True
        embedder = getattr(self.services, "embeddings", None)
        return bool(getattr(embedder, "_active_cache_identity", None))

    def _embedding_dimension_cache_identity(self) -> dict[str, Any]:
        models = self.config.get("models", {})
        cpu_cfg = self.config.get("cpu_retrieval", {})

        def valid_dimension(value: Any) -> int | None:
            return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None

        dimensions: dict[str, Any] = {
            "configured_model": valid_dimension(models.get("embedding_dimension")),
            "configured_cpu": valid_dimension(cpu_cfg.get("embedding_dimension")),
        }
        for owner_name, owner in (
            ("services", self.services),
            ("embedder", getattr(self.services, "embeddings", None)),
        ):
            for attribute in ("_active_embedding_dimension", "embedding_dimension", "dimension"):
                dimension = valid_dimension(getattr(owner, attribute, None)) if owner is not None else None
                if dimension is not None:
                    dimensions[f"{owner_name}_{attribute}"] = dimension
        return dimensions

    def _embedding_space_id(self, result: dict[str, Any] | None = None) -> str:
        if isinstance(result, dict) and result.get("embedding_space_id"):
            return str(result["embedding_space_id"])
        service_space = getattr(self.services, "space_id", None)
        if service_space and not callable(service_space):
            return str(service_space)
        embedder = getattr(self.services, "embeddings", None)
        identity_factory = getattr(embedder, "embedding_space_id", None)
        # Ollama vectors are produced by the runtime, not the local embedding
        # object. Its cached identity cannot identify this result.
        observed_ollama = (isinstance(result, dict) and result.get("backend") == "ollama"
                           and bool(result.get("model_digest")))
        if callable(identity_factory) and not observed_ollama:
            return str(identity_factory())
        models = self.config.get("models", {})
        backend = str((result or {}).get("backend") or models.get("embedding_backend", "unknown"))
        model = str((result or {}).get("model") or models.get("embedding", "unknown"))
        result_dimension = (result or {}).get("embedding_dimension") or models.get("embedding_dimension")
        normalized = (result or {}).get("normalized", models.get("embedding_normalized"))
        if normalized is None and backend in {"sentence-transformers", "openvino"}:
            normalized = True
        elif normalized is None and backend == "ollama":
            normalized = False
        payload = {
            "backend": backend,
            "model": model,
            "digest": (result or {}).get("model_digest") or models.get("embedding_digest"),
            "revision": (result or {}).get("model_revision") or models.get("embedding_revision"),
            "device": (result or {}).get("device") or models.get("embedding_device"),
            "dimension": result_dimension,
            "normalized": normalized,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def index(
        self,
        root: str,
        *,
        workspace: str | None = None,
        should_yield: Any | None = None,
        document_languages: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        resolved_root = str(Path(root).resolve())
        resolved_workspace = workspace or self.workspace_id(resolved_root)
        try:
            normalized_languages = self._document_languages(resolved_root, document_languages)
        except ValueError as exc:
            return {"success": False, "error_code": "invalid_document_language", "error": str(exc), "terminal": True, "retryable": False}
        from .rag_index_wait import RAGIndexWait

        waits = RAGIndexWait(should_yield, self._index_wait_timeout_seconds)
        # Keep caller-specific cancellation and yield policies isolated.
        flight_key = (resolved_root, resolved_workspace, stable_hash(normalized_languages), waits.scope_key())
        with self._index_flights_lock:
            flight = self._index_flights.get(flight_key)
            if flight is None:
                flight = {"event": threading.Event(), "result": None}
                self._index_flights[flight_key] = flight
                owner = True
            else:
                owner = False

        if not owner:
            while not flight["event"].is_set():
                stopped = waits.stopped(coalesced=True)
                if stopped is not None:
                    return stopped
                flight["event"].wait(min(0.05, max(0.0, waits.until - time.monotonic())))
            shared_result = flight.get("result")
            if isinstance(shared_result, dict):
                return {**shared_result, "coalesced": True}
            return {
                "success": False,
                "error": "identical RAG indexing work ended without a result",
                "retryable": True,
                "coalesced": True,
            }

        result: dict[str, Any] = {
            "success": False, "error": "RAG indexing ended without a confirmed result",
            "outcome_unknown": True, "terminal": True, "retryable": False,
        }
        try:
            with waits.workspace_lock(self._get_workspace_lock(resolved_workspace)) as stopped:
                if stopped is not None:
                    result = stopped
                    return result
                result = self._index_locked(
                    resolved_root, resolved_workspace, should_yield=should_yield,
                    document_languages=normalized_languages,
                )
        except Exception as exc:
            result = {
                "success": False, "error": str(exc),
                "retryable": bool(getattr(exc, "retryable", is_busy_error(exc))),
            }
        finally:
            flight["result"] = result
            flight["event"].set()
            with self._index_flights_lock:
                self._index_flights.pop(flight_key, None)
        return result

    def _index_locked(
        self, root: str, workspace: str | None = None, *,
        should_yield: Any | None = None,
        document_languages: dict[str, str | None] | None = None,
        _space_override: str | None = None, _identity_retry: bool = False,
        _rescan_vectors: dict[tuple[str, str, str], Any] | None = None,
        _rescan_files: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        from .async_jobs import current_job_should_stop
        from .rag_index_wait import RAGIndexStopped

        def cancelled_result() -> dict[str, Any]:
            return {"success": False, "error": "RAG indexing cancelled before publish completed", "retryable": True}

        try:
            root_path = Path(root).resolve()
            root_available = root_path.exists() and root_path.is_dir()
        except OSError as exc:
            return {
                "success": False,
                "retryable": True,
                "error": f"unable to inspect root directory: {exc}",
            }
        if not root_available:
            return {
                "success": False,
                "retryable": True,
                "error": f"root directory is unavailable: {root_path}",
            }
        project_context = self.project_context(root_path)
        workspace = workspace or self.workspace_id(str(root_path))
        if not self._project_phase_allowed(project_context, "rag"):
            removed = self.prune_missing(str(root_path), workspace, [])
            return {
                "success": True, "workspace": workspace,
                "skipped": True, "reason": "project phase disabled",
                "removed_paths": removed, "processed_paths": [],
            }
        self._sync_workspace_project_policy_identity(root_path, workspace, project_context)
        document_languages = {**self._project_document_languages(project_context), **(document_languages or {})}
        embedding_route = None
        lexical_only = True
        embedding_space = _space_override or self._embedding_space_id()

        with closing(self._connect()) as con:
            uncertain_retry_paths = self._workspace_read_uncertain_paths(con, workspace)
            old_files_rows = con.execute(
                "SELECT f.path,f.mtime_ns,f.size,f.content_hash,f.source_hash,f.language,f.route_id "
                "FROM files f WHERE f.workspace=? AND NOT EXISTS ("
                "SELECT 1 FROM rag_documents d WHERE d.workspace=f.workspace AND d.path=f.path)",
                (workspace,),
            ).fetchall()
            old_chunk_rows = con.execute(
                "SELECT c.path,c.chunk_no,c.content_hash,c.embedding_space FROM chunks c "
                "WHERE c.workspace=? AND NOT EXISTS ("
                "SELECT 1 FROM rag_documents d WHERE d.workspace=c.workspace AND d.path=c.path)",
                (workspace,),
            ).fetchall()
            unidentified_vector_paths = {
                str(row[0]).replace("\\", "/")
                for row in con.execute(
                    "SELECT DISTINCT c.path FROM chunks c WHERE c.workspace=? AND NOT EXISTS ("
                    "SELECT 1 FROM rag_documents d WHERE d.workspace=c.workspace AND d.path=c.path) "
                    "AND COALESCE(TRIM(embedding_space),'')='' "
                    "AND embedding IS NOT NULL AND length(embedding)>0 "
                    "AND NOT (typeof(embedding)='text' AND trim(embedding)='[]') "
                    "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')",
                    (workspace,),
                ).fetchall()
            }
            missing_embedding_paths = {
                str(row[0]).replace("\\", "/")
                for row in con.execute(
                    "SELECT DISTINCT c.path FROM chunks c WHERE c.workspace=? AND NOT EXISTS ("
                    "SELECT 1 FROM rag_documents d WHERE d.workspace=c.workspace AND d.path=c.path) AND ("
                    "embedding IS NULL OR length(embedding)=0 OR "
                    "(typeof(embedding)='text' AND trim(embedding)='[]') OR "
                    "(typeof(embedding)='blob' AND embedding=X'5B5D'))",
                    (workspace,),
                ).fetchall()
            }
            stored_chunker_version = self._stored_workspace_chunker_version(con, workspace)
        chunker_version_changed = stored_chunker_version != self._rag_chunker_version()
        old_files = {r[0]: {
            "mtime_ns": int(r[1]), "size": int(r[2]), "content_hash": r[3],
            "source_hash": r[4] or r[3], "language": r[5], "route_id": r[6],
        } for r in old_files_rows}
        # A surviving files row does not prove its searchable chunks survived.
        # Missing chunks must be repaired even when size, mtime and hash match.
        paths_with_chunks = {str(row[0]) for row in old_chunk_rows}
        persisted_spaces = {
            str(r[3]).strip()
            for r in old_chunk_rows
            if r[3] and str(r[3]).strip()
        }
        stored_embedding_space = None
        with closing(self._connect()) as con:
            stored_embedding_space = self._stored_workspace_embedding_space(con, workspace)
        embedding_space_changed = False

        current_meta: dict[str, tuple[Path, int, int]] = {}
        metadata_scanned = 0
        discovery_errors: set[str] = set()

        def report_progress(percent: float, stage: str) -> None:
            if _identity_retry:
                percent = 55.0 + min(100.0, max(0.0, percent)) * 0.4
                stage = f"identity retry: {stage}"
            try:
                from .async_jobs import report_job_progress
            except ImportError:
                return
            report_job_progress(percent, stage)

        report_progress(5.0, "scanning files")
        for path in self._iter_files(
            root_path, project_context,
            discovery_errors,
        ):
            if current_job_should_stop():
                return cancelled_result()
            metadata_scanned += 1
            if metadata_scanned == 1 or metadata_scanned % 25 == 0:
                report_progress(5.0, f"scanning files ({metadata_scanned} found)")
            try:
                stat = path.stat()
                rel = str(path.relative_to(root_path)).replace("\\", "/")
                current_meta[rel] = (path, int(stat.st_mtime_ns), int(stat.st_size))
            except OSError:
                discovery_errors.add(path.relative_to(root_path).as_posix())
                continue

        # A first scan can lose an entire subtree without hiding any known
        # row. Never publish or prune from an incomplete enumeration.
        if discovery_errors:
            return {
                "success": False, "workspace": workspace, "retryable": True,
                "terminal": False, "error_code": "rag_discovery_incomplete",
                "error": "RAG indexing could not inspect all project paths",
                "discovery_error_count": len(discovery_errors),
                "processed_paths": [], "index_preserved": True,
            }
        report_progress(15.0, f"file discovery complete ({metadata_scanned} found)")
        current_paths = set(current_meta)
        old_paths = set(old_files)
        language_by_path: dict[str, str | None] = {}
        route_by_path: dict[str, dict[str, Any] | None] = {}
        route_id_by_path: dict[str, str | None] = {}
        provenance_changed_paths: set[str] = set()
        routes_by_language: dict[str, dict[str, Any]] = {}
        for rel in current_paths:
            old = old_files.get(rel, {})
            language = document_languages[rel] if rel in document_languages else old.get("language")
            language, route = self._embedding_document_route(language)
            language_by_path[rel] = language
            route_by_path[rel] = route
            route_id = self._document_route_id(route)
            route_id_by_path[rel] = route_id
            if language != old.get("language") or route_id != old.get("route_id"):
                provenance_changed_paths.add(rel)
            if route is not None:
                routes_by_language[str(language)] = route
        vector_identities = {self._document_vector_identity(route) for route in routes_by_language.values()}
        if len(vector_identities) > 1:
            return {
                "success": False, "workspace": workspace, "degraded": True,
                "error_code": "mixed_embedding_route_identity",
                "error": "language routes do not share one model, backend, device, digest, and vector identity",
                "request_not_sent": True, "terminal": True, "retryable": False,
            }
        native_nomic = self._nomic_index_selected()
        if native_nomic and any(route is None for route in route_by_path.values()):
            return {"success": False, "workspace": workspace, "degraded": True,
                    "error_code": "nomic_retrieval_qualification_unavailable",
                    "processed_paths": [], "index_preserved": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        embedding_route = next(iter(routes_by_language.values()), None)
        lexical_only = embedding_route is None
        preserved_vectors = self._paths_with_stored_vectors(
            workspace, [path for path, route in route_by_path.items() if route is None],
        )
        if lexical_only:
            if preserved_vectors:
                return {
                    "success": False, "workspace": workspace, "degraded": True,
                    "error_code": "embedding_retrieval_unavailable_index_preserved",
                    "error": "configured embedding route is unavailable; existing vector index was preserved",
                    "index_preserved": True, "request_not_sent": True,
                    "retryable": False, "fallback": "embedding_route_unavailable",
                }
            embedding_space = stored_embedding_space or ""
        else:
            embedding_space = _space_override or self._embedding_space_id()
            if _space_override is None and len(persisted_spaces) == 1 and (
                not getattr(self.services, "space_id", None)
                and not self.config.get("models", {}).get("embedding_digest")
                and not self.config.get("models", {}).get("embedding_revision")
            ):
                embedding_space = next(iter(persisted_spaces))
        embedding_space_changed = any(
            str(row[3] or "").strip() and str(row[3]) != embedding_space for row in old_chunk_rows
        )
        if embedding_space_changed and preserved_vectors:
            return {
                "success": False, "workspace": workspace, "degraded": True,
                "error_code": "embedding_retrieval_unavailable_index_preserved",
                "error": "embedding space change requires the configured route for previously embedded documents",
                "index_preserved": True, "preserved_paths": sorted(preserved_vectors),
                "request_not_sent": True, "retryable": False,
                "fallback": "embedding_route_unavailable",
            }
        deleted_paths = sorted(old_paths - current_paths)
        # Never-published paths have no files row for normal policy pruning.
        # Clear an existing marker only for a demonstrably excluded regular
        # file. Missing, linked, malformed and unreadable paths stay separate.
        excluded_uncertainty: set[str] = set()
        policy_digest = getattr(project_context, "config_digest", None)
        if policy_digest:
            for rel in uncertain_retry_paths - old_paths - current_paths:
                if ("*" in rel or "\\" in rel or ":" in rel
                        or any(part in {"", ".", ".."} for part in rel.split("/"))):
                    continue
                candidate = root_path / rel
                try:
                    if candidate.resolve(strict=True) != candidate or not candidate.is_file():
                        continue
                    allowed, _ = self._project_path_decision(
                        root_path, candidate, project_context, phase="rag", size_bytes=0,
                    )
                    if not allowed:
                        excluded_uncertainty.add(rel)
                except (OSError, RuntimeError, ValueError):
                    continue
        absent_unindexed_uncertainty = {
            rel for rel in uncertain_retry_paths - old_paths - current_paths
            if self._uncertainty_path_is_absent(root_path, rel)
        }
        # A path that was physically missing during discovery must not be
        # silently pruned if it reappears while embeddings are computed.
        # Paths excluded by current project policy still need normal pruning.
        physically_absent_deletions = {
            rel for rel in deleted_paths if not (root_path / rel).exists()
        }
        unchanged_paths: list[str] = []
        changed_paths: list[str] = []
        rag_cfg = self.config.get("rag", {})
        max_file_bytes = max(0, int(rag_cfg.get("max_file_bytes", 2_000_000)))
        settings = project_context.settings if project_context is not None else None
        if settings is not None and settings.max_file_size_bytes is not None:
            max_file_bytes = min(max_file_bytes, int(settings.max_file_size_bytes))
        verified_raw_by_path: dict[str, bytes] = {}
        read_uncertain_paths: set[str] = set()
        skipped = 0
        read_files = 0
        total_metadata_files = max(1, len(current_meta))
        for file_index, (rel, (_path, mtime_ns, size)) in enumerate(current_meta.items(), 1):
            if file_index == 1 or file_index % 25 == 0 or file_index == len(current_meta):
                report_progress(
                    15.0 + 20.0 * file_index / total_metadata_files,
                    f"checking file metadata ({file_index}/{len(current_meta)})",
                )
            previous = old_files.get(rel)
            if (
                previous and previous["mtime_ns"] == mtime_ns and previous["size"] == size
                and rel not in uncertain_retry_paths and not embedding_space_changed
                and rel not in provenance_changed_paths
            ):
                # Stat metadata can be preserved across edits. Verify the
                # persisted content digest before trusting an indexed file.
                try:
                    raw = _read_bounded_file(_path, max_file_bytes, root=root_path)
                    if raw is None:
                        skipped += 1
                        read_uncertain_paths.add(rel)
                        unchanged_paths.append(rel)
                        continue
                    read_files += 1
                    file_hash = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
                except Exception:
                    skipped += 1
                    read_uncertain_paths.add(rel)
                    unchanged_paths.append(rel)
                    continue
                if file_hash == previous.get("source_hash"):
                    needs_chunk_check = rel not in paths_with_chunks
                    text = decode_rag_text(raw) if needs_chunk_check else None
                    if needs_chunk_check and text is None:
                        skipped += 1
                        read_uncertain_paths.add(rel)
                        unchanged_paths.append(rel)
                        continue
                    if text is not None and self._chunks(text, path=rel):
                        # Lost-chunk recovery: an unchanged nonblank document
                        # with no persisted chunks is not a complete index.
                        changed_paths.append(rel)
                        verified_raw_by_path[rel] = raw
                    else:
                        # Whitespace-only documents legitimately have no chunks.
                        unchanged_paths.append(rel)
                else:
                    changed_paths.append(rel)
                    verified_raw_by_path[rel] = raw
            else:
                changed_paths.append(rel)
        if embedding_space_changed:
            unchanged_paths = []
            changed_paths = sorted(current_meta)
        elif chunker_version_changed:
            unchanged_paths = []
            changed_paths = sorted(current_meta)
        else:
            qualified_paths = {
                path for path, route in route_by_path.items() if route is not None
            }
            rebuild_paths = (
                unidentified_vector_paths | missing_embedding_paths
            ) & current_paths & qualified_paths
            if rebuild_paths:
                unchanged_paths = [path for path in unchanged_paths if path not in rebuild_paths]
                changed_paths = sorted(set(changed_paths) | rebuild_paths)
        deferred_paths = sorted(preserved_vectors.intersection(changed_paths))
        if deferred_paths:
            changed_paths = [path for path in changed_paths if path not in preserved_vectors]

        # Preserve vectors only for changed files whose chunk hashes may be
        # reused. Reading every embedding blob for an unchanged workspace made
        # a no-op index scale with the full vector table size.
        old_chunks: dict[tuple[str, int, str], Any] = {}
        if changed_paths and embedding_space:
            with closing(self._connect()) as con:
                for offset in range(0, len(changed_paths), 400):
                    batch_paths = changed_paths[offset:offset + 400]
                    placeholders = ",".join("?" for _ in batch_paths)
                    rows = con.execute(
                        "SELECT path,chunk_no,content_hash,embedding FROM chunks "
                        f"WHERE workspace=? AND embedding_space=? AND path IN ({placeholders}) "
                        "AND embedding IS NOT NULL AND length(embedding)>0 "
                        "AND NOT (typeof(embedding)='text' AND trim(embedding)='[]') "
                        "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')",
                        (workspace, embedding_space, *batch_paths),
                    ).fetchall()
                    for row in rows:
                        if row[3] is not None:
                            old_chunks[(str(row[0]), int(row[1]), str(row[2]))] = row[3]

        changed_records: list[dict[str, Any]] = []
        file_rows: list[tuple[Any, ...]] = []
        reused_chunks = 0
        changed_indices: list[int] = []
        near_duplicates_skipped = 0

        preparation_stopped = threading.Event()

        def prepare_changed_file(rel: str) -> tuple[Any, ...]:
            if preparation_stopped.is_set():
                return rel, None, (), 0, 0
            path, mtime_ns, size = current_meta[rel]
            try:
                raw = verified_raw_by_path.pop(rel, None)
                if raw is None:
                    raw = _read_bounded_file(path, max_file_bytes, root=root_path)
                if raw is None:
                    return rel, None, (), 0, 1
                text = decode_rag_text(raw)
                if text is None:
                    return rel, None, (), 0, 1
                file_hash = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
            except Exception:
                return rel, None, (), 0, 1
            language = language_by_path[rel]
            route = route_by_path[rel]
            route_id = route_id_by_path[rel]
            cache_hash = stable_hash({"content_hash": file_hash, "language": language, "route_id": route_id})
            # The first pass already split these bytes against the exact
            # language and route. Reuse only complete, space-matched files
            # within this one build. The publication check still rereads them.
            if _rescan_files and embedding_space and route is not None:
                prepared = _rescan_files.get((rel, cache_hash))
                if prepared and all(r["embedding_space"] == embedding_space and r["embedding"]
                                    for r in prepared):
                    row = (rel, mtime_ns, size, cache_hash, file_hash, language, route_id, len(prepared))
                    return rel, row, prepared, 1, 0
            file_chunks = self._embedding_safe_chunks(self._chunks(text, path=rel), route)
            chunk_seq = 0
            records: list[dict[str, Any]] = []
            skipped_duplicates = 0
            for chunk in file_chunks:
                if preparation_stopped.is_set():
                    return rel, None, (), 0, 0
                # Similarity is not source identity: even one differing token
                # may carry the answer. Preserve every occurrence as incremental
                # indexing does; exact hash/space reuse below shares vectors only.
                source_chunk_hash = _fragment_hash(chunk)
                chunk_hash = (
                    stable_hash({"chunk_hash": source_chunk_hash, "language": language, "route_id": route_id})
                    if language is not None or route_id is not None else source_chunk_hash
                )
                record = {
                    "path": rel,
                    "chunk_no": chunk_seq,
                    "file_content_hash": cache_hash,
                    "text": chunk,
                    "hash": chunk_hash,
                    "embedding": old_chunks.get((rel, chunk_seq, chunk_hash)),
                    "language": language,
                }
                record["embedding_space"] = embedding_space if record["embedding"] is not None else ""
                chunk_seq += 1
                if record["embedding"] is None and route is None:
                    record["embedding"] = ""
                records.append(record)
            row = (rel, mtime_ns, size, cache_hash, file_hash, language, route_id, chunk_seq)
            return rel, row, tuple(records), 1, skipped_duplicates

        total_changed_files = max(1, len(changed_paths))
        worker_count = min(32, max(1, os.cpu_count() or 1), len(changed_paths) or 1)
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="rag-index-read") as pool:
            pending = {}
            paths = iter(changed_paths)
            for _ in range(worker_count * 2):
                initial_rel = next(paths, None)
                if initial_rel is None:
                    break
                pending[pool.submit(prepare_changed_file, initial_rel)] = initial_rel
            file_index = 0
            while pending:
                if current_job_should_stop():
                    preparation_stopped.set()
                    for future in pending:
                        future.cancel()
                    return cancelled_result()
                completed, _ = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                if not completed:
                    continue
                future = next(iter(completed))
                rel = pending.pop(future)
                try:
                    result_rel, file_row, records, read_count, duplicates = future.result()
                except EmbeddingChunkContractUnavailable as exc:
                    preparation_stopped.set()
                    for pending_future in pending:
                        pending_future.cancel()
                    return exc.result(workspace)
                file_index += 1
                report_progress(
                    35.0 + 15.0 * (file_index - 1) / total_changed_files,
                    f"reading changed files ({file_index - 1}/{len(changed_paths)})",
                )
                if file_row is None:
                    skipped += 1
                    read_uncertain_paths.add(result_rel)
                else:
                    read_files += read_count
                    near_duplicates_skipped += duplicates
                    file_rows.append(file_row)
                    for record in records:
                        idx = len(changed_records)
                        changed_records.append(record)
                        if record["embedding"] is None and route_by_path[result_rel] is not None:
                            changed_indices.append(idx)
                        elif record["embedding"] is not None:
                            reused_chunks += 1
                next_rel = next(paths, None)
                if next_rel is not None:
                    pending[pool.submit(prepare_changed_file, next_rel)] = next_rel

        report_progress(50.0, f"changed-file chunks prepared ({len(changed_paths)} files)")
        self._publish_workspace_read_uncertainty(workspace, read_uncertain_paths)
        unreadable_indexed_paths = set(read_uncertain_paths) & set(old_files)
        if (
            embedding_space_changed and unreadable_indexed_paths
        ) or (unidentified_vector_paths & unreadable_indexed_paths):
            return {
                "success": False,
                "retryable": True,
                "workspace": workspace,
                "error": "embedding index rebuild could not read previously indexed files",
            }

        if embedding_space and any(record["embedding"] is None for record in changed_records):
            indices_by_file: dict[str, list[int]] = {}
            for idx, record in enumerate(changed_records):
                indices_by_file.setdefault(str(record["file_content_hash"]), []).append(idx)
            # Re-embed damaged same-workspace rows; use CAS for cross-workspace reuse.
            workspace_file_hashes = {
                str(old["content_hash"]) for old in old_files.values() if old.get("content_hash")
            }
            file_hashes = [
                file_hash for file_hash in indices_by_file
                if file_hash not in workspace_file_hashes
            ]
            cached_by_file: dict[str, dict[int, tuple[str, Any]]] = {}
            with closing(self._connect()) as con:
                for offset in range(0, len(file_hashes), 500):
                    batch_hashes = file_hashes[offset:offset + 500]
                    placeholders = ",".join("?" for _ in batch_hashes)
                    rows = con.execute(
                        "SELECT content_hash, chunk_index, chunk_text, embedding_blob "
                        "FROM content_rag_chunks WHERE embedding_space=? "
                        "AND embedding_blob IS NOT NULL AND length(embedding_blob)>0 "
                        "AND NOT (typeof(embedding_blob)='text' AND trim(embedding_blob)='[]') "
                        "AND NOT (typeof(embedding_blob)='blob' AND embedding_blob=X'5B5D') "
                        f"AND content_hash IN ({placeholders})",
                        (embedding_space, *batch_hashes),
                    ).fetchall()
                    for content_hash, chunk_index, chunk_text, embedding_blob in rows:
                        cached_by_file.setdefault(str(content_hash), {})[int(chunk_index)] = (
                            str(chunk_text), embedding_blob,
                        )

            reused_indices: set[int] = set()
            for content_hash, indices in indices_by_file.items():
                cached = cached_by_file.get(content_hash)
                if not cached:
                    continue
                expected = {int(changed_records[idx]["chunk_no"]): idx for idx in indices}
                if set(cached) != set(expected) or any(
                    cached[chunk_index][0] != str(changed_records[idx]["text"])
                    or not cached[chunk_index][1]
                    for chunk_index, idx in expected.items()
                ):
                    continue
                for chunk_index, idx in expected.items():
                    record = changed_records[idx]
                    if record["embedding"] is None:
                        record["embedding"] = cached[chunk_index][1]
                        record["embedding_space"] = embedding_space
                        reused_indices.add(idx)
            if reused_indices:
                changed_indices = [idx for idx in changed_indices if idx not in reused_indices]
                reused_chunks += len(reused_indices)

        if changed_indices:
            # Cross-workspace chunk reuse check
            pending_by_hash: dict[str, list[int]] = {}
            for idx in changed_indices:
                pending_by_hash.setdefault(str(changed_records[idx]["hash"]), []).append(idx)
            missing_hashes = list(pending_by_hash)
            global_chunks: dict[str, Any] = {}
            with closing(self._connect()) as con:
                for i in range(0, len(missing_hashes), 500):
                    batch_h = missing_hashes[i:i + 500]
                    placeholders = ",".join("?" for _ in batch_h)
                    rows = con.execute(
                        f"SELECT content_hash, embedding FROM chunks WHERE embedding_space=? "
                        f"AND embedding_space<>'' AND content_hash IN ({placeholders}) "
                        "AND embedding IS NOT NULL AND length(embedding)>0 "
                        "AND NOT (typeof(embedding)='text' AND trim(embedding)='[]') "
                        "AND NOT (typeof(embedding)='blob' AND embedding=X'5B5D')",
                        (embedding_space, *batch_h),
                    ).fetchall()
                    for r in rows:
                        if r[0] and r[1] and str(r[0]) not in global_chunks:
                            global_chunks[str(r[0])] = r[1]

            if global_chunks:
                still_indices: list[int] = []
                for chash, indices in pending_by_hash.items():
                    if chash in global_chunks:
                        for idx in indices:
                            changed_records[idx]["embedding"] = global_chunks[chash]
                            changed_records[idx]["embedding_space"] = embedding_space
                        reused_chunks += len(indices)
                    else:
                        first_idx = indices[0]
                        still_indices.append(first_idx)
                changed_indices = still_indices
            else:
                changed_indices = [indices[0] for indices in pending_by_hash.values()]

        if lexical_only:
            changed_indices = []
            for record in changed_records:
                if record["embedding_space"] != embedding_space:
                    record["embedding"] = ""
                    record["embedding_space"] = ""

        if changed_indices and not lexical_only:
            runtime = getattr(self.services, "embeddings", None)
            prepare_contract = getattr(runtime, "prepare_document_chunking", None)
            runtime_model = getattr(runtime, "model_name", None)
            runtime_backend = str(getattr(runtime, "backend", "")).casefold()
            pending_routes = [
                route_by_path.get(str(record["path"]))
                for record in changed_records
                if record["embedding"] is None
                and route_by_path.get(str(record["path"])) is not None
            ]
            route_models = {
                str(route.get("model", "")).casefold()
                for route in pending_routes if isinstance(route, dict)
            }
            uses_sentence_transformers = (
                runtime_backend not in {"", "ollama", "auto"}
                or (runtime_backend == "auto" and isinstance(runtime_model, str) and "/" in runtime_model)
            )
            cold_known_bge = route_models == {"harfusha/local-ai-hub-bge-small-en-v1-5-code"}
            nomic_parts = None
            if native_nomic:
                positions = [index for index, record in enumerate(changed_records)
                             if record["embedding"] is None and route_by_path.get(str(record["path"])) is not None]
                prepared = self._prepare_nomic_chunk_groups([
                    (str(changed_records[index]["text"]), route_by_path[str(changed_records[index]["path"])])
                    for index in positions], should_yield=should_yield)
                if prepared.get("success") is not True:
                    return {**prepared, "workspace": workspace, "processed_paths": []}
                nomic_parts = dict(zip(positions, prepared["chunks"]))
            cold_prepare = (
                not native_nomic and runtime is not None
                and getattr(runtime, "_model", None) is None
                and callable(prepare_contract)
                and uses_sentence_transformers
                and isinstance(runtime_model, str)
                and route_models == {runtime_model.casefold()}
                and not cold_known_bge
            )
            if cold_prepare:
                route_gate = getattr(type(self.services), "_run_embedding_route", None)
                prepared = (self.services._run_embedding_route(runtime, prepare_contract)
                            if self.services is not None and callable(route_gate) else prepare_contract())
                if not isinstance(prepared, dict) or prepared.get("success") is not True:
                    failure = dict(prepared) if isinstance(prepared, dict) else {}
                    failure.update({"workspace": workspace, "processed_paths": []})
                    return failure
                loaded_model = getattr(runtime, "_model", None)
                loaded_name = getattr(runtime, "_loaded_model_name", None)
                if loaded_model is None or not isinstance(loaded_name, str):
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_chunk_limit_unavailable",
                        "error": "The selected embedding model did not expose its loaded input limit.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }
                if loaded_name.casefold() != runtime_model.casefold():
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_route_identity_changed",
                        "error": "The loaded embedding model differs from the selected route.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }
                max_length = getattr(loaded_model, "max_seq_length", None)
                if type(max_length) is not int or max_length <= 0:
                    return {
                        "success": False, "workspace": workspace, "processed_paths": [],
                        "error_code": "embedding_chunk_limit_unavailable",
                        "error": "The selected embedding model did not expose its loaded input limit.",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False,
                    }

            if cold_prepare or nomic_parts is not None:
                expanded_records: list[dict[str, Any]] = []
                chunk_counts: dict[str, int] = {}
                for record_index, record in enumerate(changed_records):
                    record_path = str(record["path"])
                    route = route_by_path.get(record_path)
                    parts = (
                        nomic_parts[record_index] if nomic_parts is not None and record_index in nomic_parts
                        else self._embedding_safe_chunks([str(record["text"])], route)
                        if record["embedding"] is None and route is not None
                        else [str(record["text"])]
                    )
                    for part in parts:
                        expanded = dict(record)
                        expanded["chunk_no"] = chunk_counts.get(record_path, 0)
                        chunk_counts[record_path] = expanded["chunk_no"] + 1
                        if part != record["text"]:
                            expanded["text"] = part
                            source_chunk_hash = _fragment_hash(part)
                            language = expanded["language"]
                            route_id = route_id_by_path[record_path]
                            expanded["hash"] = (
                                stable_hash({"chunk_hash": source_chunk_hash,
                                             "language": language, "route_id": route_id})
                                if language is not None or route_id is not None else source_chunk_hash
                            )
                            expanded["embedding"] = None
                            expanded["embedding_space"] = ""
                        # Native fitting can expose an unchanged child of a
                        # changed seed. Match the already-loaded same-space row
                        # only after the final ordinal and route hash are known.
                        if (nomic_parts is not None and record_index in nomic_parts
                                and expanded["embedding"] is None and route is not None
                                and embedding_space and route.get("embedding_space_id") == embedding_space):
                            cached = old_chunks.get((record_path, expanded["chunk_no"], expanded["hash"]))
                            if cached is not None:
                                expanded["embedding"] = cached
                                expanded["embedding_space"] = embedding_space
                                reused_chunks += 1
                        expanded_records.append(expanded)

                changed_records = expanded_records
                file_rows = [
                    (*row[:7], chunk_counts.get(str(row[0]), int(row[7])))
                    for row in file_rows
                ]
                pending_by_hash = {}
                for index, record in enumerate(changed_records):
                    if record["embedding"] is None and route_by_path.get(str(record["path"])) is not None:
                        pending_by_hash.setdefault(str(record["hash"]), []).append(index)
                changed_indices = [indices[0] for indices in pending_by_hash.values()]

        if changed_indices and _rescan_vectors:
            # Reuse only within this unpublished build, after final chunk splitting.
            # The chunk hash includes language and route. Require exact text too.
            remaining_indices = []
            for index in changed_indices:
                record = changed_records[index]
                vector = _rescan_vectors.get((embedding_space, record["hash"], record["text"]))
                if vector is None:
                    remaining_indices.append(index)
                    continue
                for duplicate in pending_by_hash[record["hash"]]:
                    changed_records[duplicate]["embedding"] = vector
                    changed_records[duplicate]["embedding_space"] = embedding_space
                    reused_chunks += 1
            changed_indices = remaining_indices
            _rescan_vectors.clear()

        if changed_indices:
            observed_embedding_space: str | None = None
            total_embedding_chunks = len(changed_indices)
            completed_embeddings = 0
            grouped_indices: dict[str, list[int]] = {}
            for idx in changed_indices:
                grouped_indices.setdefault(str(changed_records[idx]["language"]), []).append(idx)
            batches = [
                (language, indices[offset:offset + _INDEX_EMBED_BATCH_SIZE])
                for language, indices in grouped_indices.items()
                for offset in range(0, len(indices), _INDEX_EMBED_BATCH_SIZE)
            ]
            for offset, (language, batch_indices) in enumerate(batches):
                route = routes_by_language[language]
                report_progress(
                    55.0 + 30.0 * completed_embeddings / total_embedding_chunks,
                    f"embedding chunks ({completed_embeddings}/{total_embedding_chunks})",
                )
                if callable(should_yield) and should_yield():
                    self._publish_workspace_read_uncertainty(workspace, read_uncertain_paths)
                    return {
                        "success": True, "workspace": workspace, "preempted": True,
                        "processed_paths": [], "embedded_chunks": completed_embeddings,
                        "reused_chunks": reused_chunks,
                    }
                batch_texts = [str(changed_records[idx]["text"]) for idx in batch_indices]
                try:
                    admission_deadline = time.monotonic() + 15.0
                    admission_delay = 0.5
                    while True:
                        if current_job_should_stop():
                            return cancelled_result()
                        if self.services is None:
                            raise RuntimeError("Embedding service unavailable")
                        vectors_result = self.services.embed(
                            batch_texts, priority=0 if callable(should_yield) else 2,
                            background=callable(should_yield), query=False,
                            _embedding_operation="document", language=language,
                        )
                        # Retry only a confirmed admission rejection. An encoder
                        # failure or unknown outcome must never replay the batch.
                        if not (
                            isinstance(vectors_result, dict)
                            and vectors_result.get("error_code") == "gpu_reserved"
                            and vectors_result.get("retryable") is True
                            and vectors_result.get("operation_not_started") is True
                            and unconfirmed_embedding_result(vectors_result) is None
                        ):
                            break
                        # Background project scheduling owns retry and fairness.
                        # Release this worker so other roots can make progress.
                        if callable(should_yield):
                            break
                        remaining = admission_deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        time.sleep(min(admission_delay, remaining))
                        admission_delay = min(2.0, admission_delay * 2)
                except QueueFullError as exc:
                    # Admission rejection happens before this batch is sent to
                    # an encoder. Preserve the scheduler's actual retryability
                    # and let the project scheduler re-queue this root soon;
                    # its shared age/order policy gives other roots a turn.
                    retryable = bool(exc.retryable)
                    return {
                        "success": False,
                        "error_code": str(exc.reason or "embedding_admission_rejected"),
                        "error": "document embedding admission deferred",
                        "status_code": 503,
                        "operation_not_started": True,
                        "request_not_sent": True,
                        "terminal": not retryable,
                        "retryable": retryable,
                        "retry_after_seconds": 5 if retryable else 0,
                    }
                except BudgetExceededError as exc:
                    if exc.reason == "cancelled" and callable(should_yield) and should_yield():
                        return {"success": True, "workspace": workspace, "preempted": True,
                                "processed_paths": [], "embedded_chunks": completed_embeddings,
                                "reused_chunks": reused_chunks}
                    return exc.result()
                except TimeoutError as exc:
                    return {
                        "success": False, "error_code": "embedding_timeout",
                        "error": "document embedding timed out",
                        "status_code": 503, "failure_kind": type(exc).__name__[:64],
                        "outcome_unknown": True, "terminal": True, "retryable": False,
                    }
                except Exception as exc:
                    return {
                        "success": False, "error_code": "document_embedding_failed",
                        "error": "document embedding failed",
                        "status_code": 502, "failure_kind": type(exc).__name__[:64],
                        "request_not_sent": False, "outcome_unknown": True, "terminal": True, "retryable": False,
                    }
                unconfirmed = unconfirmed_embedding_result(vectors_result)
                if unconfirmed is not None:
                    return unconfirmed
                if not vectors_result.get("success"):
                    failure = dict(vectors_result)
                    # A backend may return a plain failure without a retry contract.
                    # Do not let the project scheduler retry it indefinitely.
                    failure["success"] = False
                    failure.setdefault("error_code", "document_embedding_failed")
                    if type(failure.get("retryable")) is not bool:
                        failure["retryable"] = False
                        failure["terminal"] = not any(failure.get(key) for key in (
                            "outcome_unknown", "cleanup_unconfirmed", "in_progress",
                        ))
                    return failure
                if not self._embedding_route_matches(route, vectors_result):
                    return {"success": False, "degraded": True, "error_code": "embedding_route_identity_changed",
                            "request_not_sent": False, "terminal": True, "retryable": False}
                vectors = vectors_result.get("embeddings", [])
                if not isinstance(vectors, (list, tuple)):
                    return {"success": False, "error_code": "invalid_embedding_vectors", "retryable": False,
                            "terminal": True, "error": "embedding backend returned invalid vectors"}
                if len(vectors) != len(batch_indices):
                    return {"success": False, "error_code": "embedding_count_mismatch", "retryable": False,
                            "terminal": True, "error": f"embedding count mismatch: {len(vectors)} != {len(batch_indices)}"}
                batch_space = self._embedding_space_id(vectors_result)
                if observed_embedding_space is not None and observed_embedding_space != batch_space:
                    return {"success": False, "error": "embedding identity changed during atomic index build", "retryable": True}
                observed_embedding_space = batch_space
                if batch_space != embedding_space:
                    if _identity_retry:
                        return {"success": False, "error": "embedding identity changed during atomic index retry", "retryable": True}
                    if old_chunk_rows or reused_chunks:
                        return self._index_locked(
                            str(root_path), workspace, should_yield=should_yield,
                            document_languages=document_languages,
                            _space_override=batch_space, _identity_retry=True,
                        )
                    embedding_space = batch_space
                for idx, vector in zip(batch_indices, vectors):
                    embedding = _serialize_embedding(vector)
                    if embedding is None:
                        return {"success": False, "error_code": "invalid_embedding_vectors", "retryable": False,
                                "terminal": True, "error": "embedding backend returned an invalid vector"}
                    for duplicate_idx in pending_by_hash[str(changed_records[idx]["hash"])]:
                        changed_records[duplicate_idx]["embedding"] = embedding
                        changed_records[duplicate_idx]["embedding_space"] = batch_space
                completed_embeddings += len(batch_indices)
                report_progress(
                    55.0 + 30.0 * completed_embeddings / total_embedding_chunks,
                    f"embedding chunks ({completed_embeddings}/{total_embedding_chunks})",
                )
                if callable(should_yield) and should_yield():
                    self._publish_workspace_read_uncertainty(workspace, read_uncertain_paths)
                    return {
                        "success": True, "workspace": workspace, "preempted": True,
                        "processed_paths": [], "embedded_chunks": completed_embeddings,
                        "reused_chunks": reused_chunks,
                    }
        else:
            report_progress(85.0, "embedding complete (0 new chunks)")


        # Run this on every SQLite publish attempt, not once before its busy
        # retries: source bytes can change while waiting for the writer lock.
        def assert_current_sources() -> None:
            stale_sources = [
                rel for rel, mtime_ns, size, _cache_hash, file_hash, _language, _route_id, _chunk_count in file_rows
                if not _rag_source_still_current(
                    root_path, rel, expected_hash=file_hash,
                    expected_size=size, expected_mtime_ns=mtime_ns,
                    max_bytes=max_file_bytes,
                )
            ]
            for rel in physically_absent_deletions:
                try:
                    (root_path / rel).lstat()
                except FileNotFoundError:
                    continue
                except OSError:
                    # Uncertain existence cannot authorize an irreversible
                    # deletion of previously committed indexed chunks.
                    pass
                stale_sources.append(rel)
            if stale_sources:
                raise _RAGSourceChangedBeforePublish(sorted(set(stale_sources)))

        chunker_version_publishable = (
            not chunker_version_changed
            or (
                not discovery_errors and not read_uncertain_paths and skipped == 0
                and len(file_rows) == len(current_meta)
            )
        )

        # One transaction publishes all changed/deleted file state atomically.
        # The embed phase is intentionally outside this retry: a transient writer
        # must not cause expensive model work to run again.
        def publish() -> None:
            assert_current_sources()
            publish_budget_seconds = 120.0
            with self._get_workspace_lock(workspace,), closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=publish_budget_seconds, rollback_label="RAG index publish"
            ):
                publish_started = time.monotonic()
                if len(changed_records) >= 8192:
                    # This connection is private to the atomic publication. Keep
                    # hot index pages resident across the delete/insert phases.
                    con.execute("PRAGMA cache_size=-131072")
                for rel in deleted_paths:
                    current = con.execute(
                        "SELECT language,route_id,source_hash FROM files WHERE workspace=? AND path=?",
                        (workspace, rel),
                    ).fetchone()
                    current_identity = (
                        str(current[0]) if current[0] is not None else None,
                        str(current[1]) if current[1] is not None else None,
                        str(current[2]) if current[2] is not None else None,
                    ) if current else None
                    old = old_files.get(rel)
                    expected_identity = (
                        str(old["language"]) if old.get("language") is not None else None,
                        str(old["route_id"]) if old.get("route_id") is not None else None,
                        str(old["source_hash"]) if old.get("source_hash") is not None else None,
                    ) if old else None
                    if current_identity != expected_identity:
                        raise _RAGIndexDeletedPathChanged(f"indexed path changed before deletion: {rel}")
                    if rel in physically_absent_deletions:
                        try:
                            (root_path / rel).lstat()
                        except FileNotFoundError:
                            pass
                        except OSError as exc:
                            raise _RAGIndexDeletedPathChanged(f"deleted path state became uncertain: {rel}") from exc
                        else:
                            raise _RAGIndexDeletedPathChanged(f"deleted path reappeared before publish: {rel}")
                for rel in {str(row[0]) for row in file_rows}:
                    current = con.execute(
                        "SELECT language,route_id,source_hash FROM files WHERE workspace=? AND path=?",
                        (workspace, rel),
                    ).fetchone()
                    current_identity = (
                        str(current[0]) if current[0] is not None else None,
                        str(current[1]) if current[1] is not None else None,
                        str(current[2]) if current[2] is not None else None,
                    ) if current else None
                    old = old_files.get(rel)
                    expected_identity = (
                        str(old["language"]) if old.get("language") is not None else None,
                        str(old["route_id"]) if old.get("route_id") is not None else None,
                        str(old["source_hash"]) if old.get("source_hash") is not None else None,
                    ) if old else None
                    if current_identity != expected_identity:
                        raise _RAGIndexLanguageProvenanceChanged(rel)
                fts_exists = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
                ).fetchone()
                _check_rag_publish_budget(
                    started_at=publish_started, stage="inspect_fts", budget_seconds=publish_budget_seconds,
                )
                successfully_read_paths = {str(row[0]) for row in file_rows}
                publish_paths = deleted_paths + [rel for rel in changed_paths if rel in successfully_read_paths]
                del_paths = [(workspace, rel) for rel in publish_paths]
                if del_paths:
                    con.executemany("DELETE FROM chunks WHERE workspace=? AND path=?", del_paths)
                    con.executemany("DELETE FROM files WHERE workspace=? AND path=?", del_paths)
                    self._delete_chunk_fts_paths(con, workspace, publish_paths)
                _check_rag_publish_budget(
                    started_at=publish_started, stage="delete_old_rows", budget_seconds=publish_budget_seconds,
                )
                owner_root = str(root_path)
                owner_paths = [(workspace, owner_root, rel) for rel in publish_paths]
                if owner_paths:
                    con.executemany(
                        "DELETE FROM project_file_owners WHERE workspace=? AND root=? AND path=?",
                        owner_paths,
                    )
                _check_rag_publish_budget(
                    started_at=publish_started, stage="delete_root_owners", budget_seconds=publish_budget_seconds,
                )
                con.executemany(
                    "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                    [
                        (workspace, r["path"], r["chunk_no"], r["hash"], r["text"], r["embedding"], r["embedding_space"])
                        for r in changed_records
                    ],
                )
                _check_rag_publish_budget(
                    started_at=publish_started, stage="insert_chunks", budget_seconds=publish_budget_seconds,
                )
                if fts_exists:
                    self._insert_chunk_fts_rows(
                        con,
                        [
                            (workspace, record["path"], record["chunk_no"], record["text"])
                            for record in changed_records
                        ],
                    )
                _check_rag_publish_budget(
                    started_at=publish_started, stage="insert_fts", budget_seconds=publish_budget_seconds,
                )
                con.executemany(
                    "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) VALUES(?,?,?,?,?,?,?,?,?)",
                    [(workspace, *row) for row in file_rows],
                )
                _check_rag_publish_budget(
                    started_at=publish_started, stage="insert_files", budget_seconds=publish_budget_seconds,
                )
                # Write the same validated rows in CAS key order, without
                # reading every vector back from the chunks table and joining files.
                by_path = {row[0]: row[3] for row in file_rows}
                cas_rows = sorted(
                    (r for r in changed_records if r["path"] in by_path
                     and r["embedding_space"] and r["embedding"]
                     and r["embedding"] != b"[]"
                     and not (isinstance(r["embedding"], str) and r["embedding"].strip() == "[]")),
                    key=lambda r: (by_path[r["path"]], r["embedding_space"], r["chunk_no"]),
                )
                for offset in range(0, len(cas_rows), 2048):
                    created = time.time()
                    con.executemany(
                        "INSERT OR REPLACE INTO content_rag_chunks "
                        "(content_hash,embedding_space,chunk_index,chunk_text,embedding_blob,created_at) "
                        "VALUES(?,?,?,?,?,?)",
                        ((by_path[r["path"]], r["embedding_space"], r["chunk_no"],
                          r["text"], r["embedding"], created) for r in cas_rows[offset:offset + 2048]),
                    )
                    _check_rag_publish_budget(
                        started_at=publish_started, stage="insert_content_cas", budget_seconds=publish_budget_seconds,
                    )
                con.executemany(
                    "INSERT OR IGNORE INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    [
                        (workspace, owner_root, rel)
                        for rel, _mtime_ns, _size, _cache_hash, _source_hash, _language, _route_id, _chunk_count in file_rows
                    ],
                )
                _check_rag_publish_budget(
                    started_at=publish_started, stage="insert_root_owners", budget_seconds=publish_budget_seconds,
                )
                if embedding_space:
                    self._store_workspace_embedding_space(con, workspace, embedding_space)
                if chunker_version_changed and chunker_version_publishable:
                    self._store_workspace_chunker_version(con, workspace)
                uncertainty_changed = self._update_workspace_read_uncertainty(
                    con, workspace,
                    uncertain_paths=read_uncertain_paths,
                    clear_paths=set(publish_paths) | (
                        excluded_uncertainty if excluded_uncertainty and
                        getattr(self.project_context(root_path), "config_digest", None) == policy_digest
                        else set()
                    ) | {
                        rel for rel in absent_unindexed_uncertainty
                        if self._uncertainty_path_is_absent(root_path, rel)
                    },
                    bump_generation=False,
                )
                if publish_paths or uncertainty_changed:
                    self._bump_workspace_index_generation(con, workspace)
                _check_rag_publish_budget(
                    started_at=publish_started, stage="update_index_metadata", budget_seconds=publish_budget_seconds,
                )
                # The filesystem can change while SQLite rows and metadata are
                # staged. Validate again inside the transaction so a stale
                # snapshot rolls back instead of becoming visible at commit.
                assert_current_sources()

        report_progress(90.0, "publishing index")
        try:
            retry_busy(
                publish,
                retries=self._sqlite_write_retries,
                base_delay_seconds=min(0.25, max(0.01, self._sqlite_busy_seconds / 10.0)),
            )
        except RAGIndexStopped as exc:
            return dict(exc.result, workspace=workspace, processed_paths=[])
        except _RAGSourceChangedBeforePublish as exc:
            # A long interactive rebuild can race an editor. The publication
            # transaction has not committed. Re-read the workspace once with
            # the same budget, then enforce the full source checks again.
            if (_rescan_vectors is None and embedding_space
                    and len(changed_indices) > _INDEX_EMBED_BATCH_SIZE
                    and not current_job_should_stop()):
                vectors_by_text = {
                    (embedding_space, record["hash"], record["text"]): record["embedding"]
                    for record in changed_records
                    if record["embedding_space"] == embedding_space and record["embedding"]
                }
                prepared_files: dict[tuple[str, str], list[dict[str, Any]]] = {}
                for record in changed_records:
                    key = (record["path"], record["file_content_hash"])
                    prepared_files.setdefault(key, []).append(record)
                report_progress(85.0, "rechecking changed sources before publication")
                changed_records.clear()
                old_chunks.clear()
                verified_raw_by_path.clear()
                rescanned = self._index_locked(
                    str(root_path), workspace, should_yield=should_yield, document_languages=document_languages,
                    _space_override=embedding_space, _identity_retry=True,
                    _rescan_vectors=vectors_by_text, _rescan_files=prepared_files,
                )
                return {**rescanned, "source_rescanned": True,
                        "first_pass_embedded_chunks": len(changed_indices)}
            return {
                "success": False, "retryable": True, "workspace": workspace,
                "error": "source_changed_before_publish",
                "stale_source_paths": exc.paths,
                "read_uncertain_paths": sorted(set(read_uncertain_paths) | set(exc.paths)),
            }
        except _RAGIndexLanguageProvenanceChanged as exc:
            return {
                "success": False, "workspace": workspace, "status_code": 409,
                "error_code": "language_provenance_changed_before_publish",
                "error": str(exc), "stale_language_paths": [str(exc)],
                "retryable": False, "terminal": True,
            }
        except _RAGIndexDeletedPathChanged as exc:
            return {
                "success": False, "workspace": workspace,
                "error_code": "deleted_path_changed_before_publish",
                "error": str(exc), "retryable": True, "terminal": False,
            }
        except Exception as exc:
            timed_out = isinstance(exc, TimeoutError)
            retryable = is_busy_error(exc) or timed_out
            return {
                "success": False, "workspace": workspace,
                "error": "publish_failed",
                "error_code": ("rag_publish_timeout" if timed_out else
                               "rag_workspace_busy" if retryable else "publish_failed"),
                "status_code": 503 if retryable else 500,
                "terminal": not retryable,
                "retryable": retryable,
                "failure_kind": type(exc).__name__[:64],
                **({"timed_out": True} if timed_out else {}),
                **({"retry_after_seconds": 5} if retryable else {}),
            }

        with closing(self._connect()) as con:
            chunk_count = con.execute(
                "SELECT COUNT(*) FROM chunks WHERE workspace=?", (workspace,)
            ).fetchone()[0]
            file_count = con.execute(
                "SELECT COUNT(*) FROM files WHERE workspace=?", (workspace,)
            ).fetchone()[0]

        report_progress(95.0, "index published")
        language_reindex_required = sorted(
            rel for rel in changed_paths if rel in provenance_changed_paths and route_by_path[rel] is None
        )
        unqualified_paths = sorted(preserved_vectors | {
            str(record["path"]) for record in changed_records
            if route_by_path.get(str(record["path"])) is None and not record["embedding"]
        })
        return {
            "success": True,
            "workspace": workspace,
            "files_root": str(root_path),
            "files": int(file_count),
            "chunks": int(chunk_count),
            "metadata_scanned_files": metadata_scanned,
            "read_files": read_files,
            "unchanged_files": len(unchanged_paths),
            "changed_files": len(changed_paths),
            "deleted_files": len(deleted_paths),
            "embedded_chunks": len(changed_indices),
            "reused_chunks": reused_chunks,
            "skipped_files": skipped,
            "read_uncertain_paths": sorted(read_uncertain_paths),
            "near_duplicates_skipped": near_duplicates_skipped,
            "embedding_space_id": embedding_space,
            "degraded": lexical_only or bool(language_reindex_required) or bool(unqualified_paths),
            "retrieval_mode": "lexical_only" if lexical_only else "semantic",
            "fallback": "embedding_route_unavailable" if lexical_only or language_reindex_required or unqualified_paths else None,
            "language_reindex_required": language_reindex_required,
            "unqualified_paths": unqualified_paths,
            "remaining_changed_paths": deferred_paths,
            "reindex_required": bool(chunker_version_changed and not chunker_version_publishable),
        }

