"""treesitter_parser.py — Tree-Sitter AST symbol and reference extractor.

Provides robust, syntax-aware AST extraction for C#, TypeScript/TSX,
JavaScript, Python, Go, and Rust. Falls back when grammars are missing.
"""
from __future__ import annotations

import logging
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, TimeoutError
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

_PARSERS: dict[str, Any] = {}
_LANGUAGES: dict[str, Any] = {}
_INIT_ATTEMPTED = False
_PARSER_LOCK = threading.RLock()
_LAZY_LANGUAGE_PACKS = {"java": "java", "cpp": "cpp", "php": "php"}

_IN_WORKER = False
_WORKER_POOL: ProcessPoolExecutor | None = None
_WORKER_POOL_LOCK = threading.Lock()
_WORKER_DISPATCH_LOCK = threading.Lock()
_WORKER_DISABLED_CAUSE: str | None = None
_WER_FAULT_REPORTING_NO_UI = 0x0020
_WER_ERROR_NOT_FOUND_HRESULT = 0x80070490
_TREE_CACHE: OrderedDict[tuple[str, str], tuple[bytes, Any, int]] = OrderedDict()
_TREE_CACHE_BYTES = 0
_TREE_CACHE_MAX_ENTRIES = 32
_TREE_CACHE_MAX_BYTES = 8 * 1024 * 1024
_TREE_CACHE_MAX_SOURCE_BYTES = 2 * 1024 * 1024
_MAX_TREE_SITTER_SOURCE_BYTES = 8_388_608
_MODULE_LINK_CACHE: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_MODULE_LINK_CACHE_LOCK = threading.Lock()
_MODULE_LINK_CACHE_BYTES = 0
_MODULE_LINK_CACHE_MAX_BYTES = 32 * 1024 * 1024
_MODULE_LINK_CACHE_MAX_ENTRIES = 8192


def _discard_tree(source_key: str | None, language: str) -> None:
    global _TREE_CACHE_BYTES
    if source_key is None:
        return
    previous = _TREE_CACHE.pop((source_key, language), None)
    if previous is not None:
        _TREE_CACHE_BYTES -= len(previous[0])


def _byte_point(source: bytes, offset: int) -> tuple[int, int]:
    return source.count(b"\n", 0, offset), offset - source.rfind(b"\n", 0, offset) - 1


def _source_edit(before: bytes, after: bytes) -> dict[str, Any]:
    """Describe one contiguous UTF-8 edit; points use byte columns, not characters."""
    start, shared = 0, min(len(before), len(after))
    while start + 4096 <= shared and before[start:start + 4096] == after[start:start + 4096]:
        start += 4096
    while start < shared and before[start] == after[start]:
        start += 1
    old_end, new_end = len(before), len(after)
    while old_end - start >= 4096 and new_end - start >= 4096 and before[old_end - 4096:old_end] == after[new_end - 4096:new_end]:
        old_end -= 4096
        new_end -= 4096
    while old_end > start and new_end > start and before[old_end - 1] == after[new_end - 1]:
        old_end -= 1
        new_end -= 1
    while start > 0 and ((start < len(before) and before[start] & 0xC0 == 0x80)
                         or (start < len(after) and after[start] & 0xC0 == 0x80)):
        start -= 1
    while old_end < len(before) and new_end < len(after) and before[old_end] & 0xC0 == 0x80:
        old_end += 1
        new_end += 1
    return {"start_byte": start, "old_end_byte": old_end, "new_end_byte": new_end,
            "start_point": _byte_point(before, start), "old_end_point": _byte_point(before, old_end),
            "new_end_point": _byte_point(after, new_end)}


def _parse_tree(parser: Any, source: bytes, language: str, source_key: str | None) -> tuple[Any, dict[str, Any]]:
    """Use worker-local native Trees; caller holds _PARSER_LOCK for the whole walk."""
    global _TREE_CACHE_BYTES
    key = (source_key, language) if isinstance(source_key, str) and 0 < len(source_key) <= 256 else None
    previous = _TREE_CACHE.pop(key, None) if key is not None else None
    if previous is not None:
        _TREE_CACHE_BYTES -= len(previous[0])
    report: dict[str, Any] = {"incremental": False, "tree_cache_hit": previous is not None}
    tree = None
    if previous is not None and previous[2] == id(parser):
        old_source, old_tree, _ = previous
        if old_source == source:
            tree = old_tree
            report.update(incremental=True, tree_reused=True)
        else:
            try:
                edit = _source_edit(old_source, source)
                old_tree.edit(**edit)
                tree = parser.parse(source, old_tree)
                if tree is None:
                    raise RuntimeError("incremental parser returned no tree")
                report.update(incremental=True, edit=edit)
            except Exception as exc:
                # An edited tree must never be retained after an unsuccessful parse.
                report["incremental_fallback"] = type(exc).__name__
                reset = getattr(parser, "reset", None)
                if callable(reset):
                    try:
                        reset()
                    except Exception:
                        pass
    if tree is None:
        tree = parser.parse(source)
        if tree is None:
            raise RuntimeError("parser returned no tree")
    if key is not None and len(source) <= _TREE_CACHE_MAX_SOURCE_BYTES:
        _TREE_CACHE[key] = (source, tree, id(parser))
        _TREE_CACHE_BYTES += len(source)
        while len(_TREE_CACHE) > _TREE_CACHE_MAX_ENTRIES or _TREE_CACHE_BYTES > _TREE_CACHE_MAX_BYTES:
            _, discarded = _TREE_CACHE.popitem(last=False)
            _TREE_CACHE_BYTES -= len(discarded[0])
    return tree, report


def _get_worker_pool() -> ProcessPoolExecutor:
    global _WORKER_POOL
    with _WORKER_POOL_LOCK:
        if _WORKER_DISABLED_CAUSE is not None:
            raise RuntimeError("isolated Tree-sitter worker is disabled")
        if _WORKER_POOL is None:
            _WORKER_POOL = ProcessPoolExecutor(
                max_workers=1,
                initializer=_initialize_isolated_worker,
            )
        return _WORKER_POOL


def _load_worker_windows_api() -> Any:
    import ctypes

    return getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)


def _worker_runtime_is_windows() -> bool:
    return os.name == "nt"


def _initialize_isolated_worker() -> None:
    """Disable fault-dialog UI in this worker before loading native parsers."""
    if not _worker_runtime_is_windows():
        return

    import ctypes

    api = _load_worker_windows_api()
    handle_type = ctypes.c_void_p
    dword_type = ctypes.c_uint32
    hresult_type = ctypes.c_int32

    # Cover critical-error and general-protection dialogs as well as WER UI.
    # This initializer runs only in the owned worker; parent/operator flags
    # stay untouched, and existing child error-mode bits remain set.
    get_error_mode = api.GetErrorMode
    get_error_mode.argtypes = []
    get_error_mode.restype = dword_type
    set_error_mode = api.SetErrorMode
    set_error_mode.argtypes = [dword_type]
    set_error_mode.restype = dword_type
    set_error_mode(get_error_mode() | 0x0001 | 0x0002)

    get_current_process = api.GetCurrentProcess
    get_current_process.argtypes = []
    get_current_process.restype = handle_type
    process = get_current_process()
    if not process:
        raise OSError("GetCurrentProcess returned a null process handle")

    get_flags = api.WerGetFlags
    get_flags.argtypes = [handle_type, ctypes.POINTER(dword_type)]
    get_flags.restype = hresult_type
    flags = dword_type()
    result = get_flags(process, ctypes.byref(flags))
    if result < 0:
        hresult = result & 0xFFFFFFFF
        if hresult != _WER_ERROR_NOT_FOUND_HRESULT:
            raise OSError(f"WerGetFlags failed with HRESULT 0x{hresult:08X}")
        flags.value = 0

    set_flags = api.WerSetFlags
    set_flags.argtypes = [dword_type]
    set_flags.restype = hresult_type
    updated_flags = flags.value | _WER_FAULT_REPORTING_NO_UI
    result = set_flags(updated_flags)
    if result < 0:
        raise OSError(f"WerSetFlags failed with HRESULT 0x{result & 0xFFFFFFFF:08X}")


def _disable_worker_pool(cause: str) -> bool:
    """Trip the process-lifetime breaker before attempting worker cleanup."""
    global _WORKER_DISABLED_CAUSE
    with _WORKER_POOL_LOCK:
        if _WORKER_DISABLED_CAUSE is None:
            _WORKER_DISABLED_CAUSE = cause
    return _reset_worker_pool()


def _worker_disabled_result() -> dict[str, Any] | None:
    with _WORKER_POOL_LOCK:
        cause = _WORKER_DISABLED_CAUSE
    if cause is None:
        return None
    return {
        "result": None,
        "status": "unavailable",
        "fallback_reason": "worker_disabled",
        "worker_disabled_cause": cause,
        "syntax_error_count": 0,
    }


def _reset_worker_pool() -> bool:
    global _WORKER_POOL
    with _WORKER_POOL_LOCK:
        pool = _WORKER_POOL
        _WORKER_POOL = None
        if pool is None:
            return True
        terminate_workers = getattr(pool, "terminate_workers", None)
        if callable(terminate_workers):
            try:
                terminate_workers()
                return True
            except Exception:
                return False
        confirmed = True
        try:
            workers = list(dict(getattr(pool, "_processes", None) or {}).values())
        except Exception:
            workers = []
            confirmed = False
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            confirmed = False
        for worker in workers:
            try:
                if worker.is_alive():
                    worker.terminate()
                worker.join(timeout=0.5)
                if worker.is_alive():
                    worker.kill()
                    worker.join(timeout=0.5)
                confirmed = not worker.is_alive() and confirmed
            except Exception:
                confirmed = False
        return confirmed


def _use_isolated_worker() -> bool:
    return os.name == "nt" and sys.version_info >= (3, 13)


def _init_treesitter() -> bool:
    with _PARSER_LOCK:
        return _init_treesitter_once()


def _init_treesitter_once() -> bool:
    global _INIT_ATTEMPTED
    if _INIT_ATTEMPTED:
        return bool(_PARSERS)
    _INIT_ATTEMPTED = True

    # A supervised Windows/Python 3.13 process crashed in native Node.children
    # traversal even with language-pack parsing serialized by _PARSER_LOCK.
    # The language pack is not a safe escape from the native binding guard.
    # When running outside of an isolated worker on Windows Python 3.13+, fall back
    # so access violations in native code cannot take down the Hub daemon.
    if not _IN_WORKER and _use_isolated_worker():
        logger.warning("Tree-sitter disabled in main process on Windows Python 3.13+; isolated worker pool will be used")
        return False

    try:
        import tree_sitter_language_pack as tslp
        mapping = {
            "csharp": "csharp",
            "typescript": "typescript",
            "tsx": "tsx",
            "javascript": "javascript",
            "python": "python",
            "go": "go",
            "rust": "rust",
            "java": "java",
            "cpp": "cpp",
        }
        for internal_key, tslp_key in mapping.items():
            try:
                if tslp.has_language(tslp_key):
                    _LANGUAGES[internal_key] = tslp.get_language(tslp_key)
                    _PARSERS[internal_key] = tslp.get_parser(tslp_key)
            except Exception as e:
                logger.debug("Failed loading %s via tree_sitter_language_pack: %s", tslp_key, e)
        if _PARSERS:
            return True
    except Exception as exc:
        logger.debug("tree_sitter_language_pack unavailable: %s", exc)

    try:
        from tree_sitter import Language, Parser
    except ImportError:
        return False

    # C#
    try:
        import tree_sitter_c_sharp as tscs
        lang = Language(tscs.language())
        _LANGUAGES["csharp"] = lang
        _PARSERS["csharp"] = Parser(lang)
    except Exception as exc:
        logger.debug("Tree-sitter C# grammar unavailable: %s", exc)

    # TypeScript
    try:
        import tree_sitter_typescript as tsts
        lang_ts = Language(tsts.language_typescript())
        _LANGUAGES["typescript"] = lang_ts
        _PARSERS["typescript"] = Parser(lang_ts)
        lang_tsx = Language(tsts.language_tsx())
        _LANGUAGES["tsx"] = lang_tsx
        _PARSERS["tsx"] = Parser(lang_tsx)
    except Exception as exc:
        logger.debug("Tree-sitter TypeScript grammar unavailable: %s", exc)

    # JavaScript
    try:
        import tree_sitter_javascript as tsjs
        lang = Language(tsjs.language())
        _LANGUAGES["javascript"] = lang
        _PARSERS["javascript"] = Parser(lang)
    except Exception as exc:
        logger.debug("Tree-sitter JavaScript grammar unavailable: %s", exc)

    # Python
    try:
        import tree_sitter_python as tspy
        lang = Language(tspy.language())
        _LANGUAGES["python"] = lang
        _PARSERS["python"] = Parser(lang)
    except Exception as exc:
        logger.debug("Tree-sitter Python grammar unavailable: %s", exc)

    # Go
    try:
        import tree_sitter_go as tsgo
        lang = Language(tsgo.language())
        _LANGUAGES["go"] = lang
        _PARSERS["go"] = Parser(lang)
    except Exception as exc:
        logger.debug("Tree-sitter Go grammar unavailable: %s", exc)

    # Rust
    try:
        import tree_sitter_rust as tsrs
        lang = Language(tsrs.language())
        _LANGUAGES["rust"] = lang
        _PARSERS["rust"] = Parser(lang)
    except Exception as exc:
        logger.debug("Tree-sitter Rust grammar unavailable: %s", exc)

    return bool(_PARSERS)


def _load_lazy_language_pack(language: str) -> bool:
    pack_language = _LAZY_LANGUAGE_PACKS.get(language)
    if not pack_language:
        return False
    with _PARSER_LOCK:
        if language in _PARSERS:
            return True
        try:
            import tree_sitter_language_pack as tslp

            if not tslp.has_language(pack_language):
                return False
            parsed_language = tslp.get_language(pack_language)
            parser = tslp.get_parser(pack_language)
        except Exception as exc:
            logger.debug("Tree-sitter %s grammar unavailable: %s", pack_language, exc)
            return False
        _LANGUAGES[language] = parsed_language
        _PARSERS[language] = parser
        return True


_KNOWN_LANGUAGES = {
    "csharp": "csharp", "cs": "csharp",
    "typescript": "typescript", "ts": "typescript",
    "tsx": "tsx",
    "javascript": "javascript", "js": "javascript", "jsx": "javascript",
    "php": "php",
    "python": "python", "py": "python",
    "go": "go", "golang": "go",
    "rust": "rust", "rs": "rust",
    "java": "java",
    "cpp": "cpp", "c++": "cpp", "c": "cpp",
}
_KNOWN_EXTENSIONS = (
    ".c", ".cc", ".cpp", ".cs", ".cxx", ".go", ".h", ".hpp",
    ".java", ".js", ".jsx", ".php", ".py", ".rs", ".ts", ".tsx",
)


def supported_languages() -> list[str]:
    return sorted(set(_KNOWN_LANGUAGES.values()))


def is_supported_language(lang: Any) -> bool:
    if not isinstance(lang, str):
        return False
    norm = lang.replace("\x00", "").strip().lower()
    return norm in _KNOWN_LANGUAGES


def supported_extensions() -> list[str]:
    return sorted(_KNOWN_EXTENSIONS)


def is_treesitter_available(lang: str) -> bool:
    if not isinstance(lang, str):
        return False
    norm = lang.replace("\x00", "").strip().lower()
    if not norm:
        return False
    if _use_isolated_worker() and not _IN_WORKER:
        # The parent deliberately has no native parser table on Windows 3.13+.
        # Ask the guarded worker instead of reporting every grammar unavailable.
        if _worker_disabled_result() is not None:
            return False
        if not _WORKER_DISPATCH_LOCK.acquire(timeout=12.0):
            logger.warning("Tree-sitter availability probe could not acquire worker dispatch")
            return False
        try:
            if _worker_disabled_result() is not None:
                return False
            available = _get_worker_pool().submit(_worker_available, norm).result(timeout=10.0)
            return type(available) is bool and available
        except (BrokenProcessPool, TimeoutError, OSError, RuntimeError) as exc:
            logger.warning("Tree-sitter availability probe failed: %s", type(exc).__name__)
            _disable_worker_pool(f"worker_availability:{type(exc).__name__}")
            return False
        finally:
            _WORKER_DISPATCH_LOCK.release()
    if not _INIT_ATTEMPTED:
        _init_treesitter()
    if _use_isolated_worker() and _worker_disabled_result() is not None:
        return False
    lazy_language = "cpp" if norm in ("c++", "c") else norm
    if lazy_language in _LAZY_LANGUAGE_PACKS:
        _load_lazy_language_pack(lazy_language)
    if norm in ("cs", "csharp"):
        return "csharp" in _PARSERS
    if norm in ("ts", "typescript"):
        return "typescript" in _PARSERS
    if norm == "tsx":
        return "tsx" in _PARSERS or "typescript" in _PARSERS
    if norm in ("js", "javascript", "jsx"):
        return "javascript" in _PARSERS
    if norm in ("py", "python"):
        return "python" in _PARSERS
    if norm in ("go", "golang"):
        return "go" in _PARSERS
    if norm in ("rs", "rust"):
        return "rust" in _PARSERS
    if norm == "java":
        return "java" in _PARSERS
    if norm == "php":
        return "php" in _PARSERS
    if norm in ("cpp", "c++", "c"):
        return "cpp" in _PARSERS
    return False


def language_for_path(path: str, fallback_language: str, settings: Any | None = None) -> str:
    """Resolve project-configured extensions to parser language names."""
    fallback = str(fallback_language or "").strip().lower()
    if not isinstance(path, (str, Path)):
        return fallback
    try:
        clean_path = str(path).replace("\x00", "").strip()
        if not clean_path:
            return fallback
        suffix = Path(clean_path).suffix.lower()
    except Exception:
        return fallback
    overrides = getattr(settings, "language_overrides", {}) if settings is not None else {}
    if isinstance(overrides, dict) or hasattr(overrides, "items"):
        for language, override in overrides.items():
            extensions = override.get("text_extensions", ()) if hasattr(override, "get") else ()
            if suffix in {str(extension).lower() for extension in extensions}:
                return str(language).strip().lower()
    return fallback


def parse_treesitter(
    text: str, language: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Return syntax data while retaining the tuple API."""
    result: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None = (
        parse_treesitter_with_status(text, language)["result"]
    )
    return result


def _parse_treesitter_internal(text: str, language: str, *, source_key: str | None = None,
                               include_business_guards: bool = False, full_business: bool = False,
                               module_links_only: bool = False, include_test_code: bool = False) -> dict[str, Any]:
    """Internal synchronous parser execution."""
    if not text or not text.strip():
        return {"result": ([], [], []), "status": "empty", "parser": "tree_sitter", "syntax_error_count": 0}

    if not _INIT_ATTEMPTED:
        _init_treesitter()

    norm = language.lower().strip()
    key = {
        "cs": "csharp", "csharp": "csharp",
        "ts": "typescript", "typescript": "typescript",
        "tsx": "tsx" if "tsx" in _PARSERS else "typescript",
        "js": "javascript", "jsx": "javascript", "javascript": "javascript",
        "php": "php",
        "py": "python", "python": "python",
        "go": "go", "golang": "go",
        "rs": "rust", "rust": "rust",
        "java": "java", "cpp": "cpp", "c++": "cpp",
    }.get(norm)

    if key in _LAZY_LANGUAGE_PACKS and key not in _PARSERS:
        _load_lazy_language_pack(key)

    if not key or key not in _PARSERS:
        return {"result": None, "status": "unavailable", "parser": "tree_sitter", "fallback_reason": "parser_unavailable", "syntax_error_count": 0}

    parser = _PARSERS[key]
    source_bytes = text.encode("utf-8", errors="replace")
    # Keep native parsing, syntax walk and extraction in one critical section.
    with _PARSER_LOCK:
        try:
            # Parser instances are mutable in the native Tree-sitter bindings and are
            # shared per language. Serialize calls so concurrent preprocessing cannot
            # corrupt parser state and crash the Python process.
            tree, incremental = _parse_tree(parser, source_bytes, key, source_key)
        except Exception as exc:
            logger.debug("Tree-sitter parse failed for %s: %s", language, exc)
            return {"result": None, "status": "failed", "parser": key, "fallback_reason": "parser_error", "error_type": type(exc).__name__, "syntax_error_count": 0}

        lines = text.splitlines()
        root = tree.root_node
        has_syntax_errors = bool(getattr(root, "has_error", False))
        error_count = 0
        error_count_truncated = False
        if has_syntax_errors:
            pending = [root]
            visited = 0
            while pending and visited < 10000:
                node = pending.pop()
                visited += 1
                if bool(getattr(node, "is_error", False)) or bool(getattr(node, "is_missing", False)):
                    error_count += 1
                    if error_count >= 64:
                        error_count_truncated = bool(pending) or bool(getattr(node, "child_count", 0))
                        break
                try:
                    pending.extend(reversed(node.children))
                except Exception:
                    continue
            if pending and visited >= 10000:
                error_count_truncated = True
            # Tree-sitter reports root.has_error for recovery cases where a grammar
            # does not expose an explicit ERROR or missing node in the bounded walk.
            if error_count == 0:
                error_count = 1
                error_count_truncated = True

        if module_links_only:
            if has_syntax_errors or key not in ("javascript", "typescript", "tsx", "csharp", "rust", "go", "php"):
                return {"status": "syntax_error" if has_syntax_errors else "unavailable", "module_links": None}
            try:
                if key == "go":
                    from .source_business_go_modules import extract_go_calls

                    links = extract_go_calls(root, source_bytes)
                elif key == "rust":
                    from .source_business_rust_modules import extract_rust_calls

                    links = extract_rust_calls(root, source_bytes)
                elif key == "csharp":
                    from .source_business_csharp_modules import extract_csharp_calls

                    links = extract_csharp_calls(root, source_bytes)
                elif key == "php":
                    from .source_business_php_modules import extract_php_static_references

                    links = extract_php_static_references(root, source_bytes)
                else:
                    from .source_business_js_modules import extract_module_calls

                    links = extract_module_calls(root, source_bytes)
                return {"status": "ok", "module_links": links}
            except (ValueError, UnicodeError, RecursionError):
                return {"status": "failed", "module_links": None}

        try:
            if key == "csharp":
                result = _extract_csharp(root, lines, source_bytes)
            elif key in ("typescript", "tsx", "javascript"):
                result = _extract_js_ts(root, lines, source_bytes)
            elif key == "python":
                result = _extract_python(root, lines, source_bytes)
            elif key == "go":
                result = _extract_go(root, lines, source_bytes)
            elif key == "rust":
                result = _extract_rust(root, lines, source_bytes)
            elif key == "java":
                result = _extract_java(root, lines, source_bytes)
            elif key == "php":
                result = _extract_php(root, source_bytes)
            elif key == "cpp":
                result = _extract_cpp(root, lines, source_bytes)
            else:
                return {"result": None, "status": "unavailable", "parser": key, "fallback_reason": "parser_unavailable", "syntax_error_count": 0}
        except Exception as exc:
            logger.debug("Tree-sitter extraction failed for %s: %s", language, exc)
            _discard_tree(source_key, key)
            return {"result": None, "status": "failed", "parser": key, "fallback_reason": "parser_error", "error_type": type(exc).__name__, "syntax_error_count": 0}

        guards = []
        transitions = []
        decisions = []
        sequences = []
        conditional_flows = []
        cucumber_steps = []
        cucumber_status = "not_applicable"
        business_status = "syntax_error" if has_syntax_errors else "unavailable"
        if include_business_guards and key in ("javascript", "typescript", "tsx", "csharp", "java", "go", "rust", "cpp", "php") and not has_syntax_errors:
            try:
                observation_limit = 4096 if full_business else 16
                node_limit = 1000000 if full_business else 10000
                if full_business and root.descendant_count >= node_limit:
                    raise ValueError("business traversal limit")
                skip_scope = (None if include_test_code else
                              _explicit_test_scope_filter(root, source_bytes, key, node_limit))
                if key in ("javascript", "typescript", "tsx", "csharp", "java"):
                    guards = _extract_entry_guards(root, source_bytes, limit=observation_limit if full_business else 4, node_limit=node_limit, skip_scope=skip_scope)
                extra_guards = _extract_failure_guards(root, source_bytes, key, limit=observation_limit, node_limit=node_limit, skip_scope=skip_scope)
                # Literal text alone can repeat in different methods. Only
                # suppress the same cited location already observed as an entry guard.
                existing_quotes = {(item["line_start"], item["quote"]) for item in guards}
                guards.extend(item for item in extra_guards
                              if (item["line_start"], item["quote"]) not in existing_quotes)
                decisions = _extract_return_decisions(root, source_bytes, limit=observation_limit, node_limit=node_limit, skip_scope=skip_scope)
                transitions = _extract_state_transitions(root, source_bytes, limit=observation_limit if full_business else 4, node_limit=node_limit, skip_scope=skip_scope)
                sequences = _extract_call_sequences(root, source_bytes, key, limit=observation_limit, node_limit=node_limit)
                if key in ("javascript", "typescript", "tsx", "php", "csharp"):
                    from .source_business_parsed_flows import extract_conditional_return_flows

                    conditional_flows = extract_conditional_return_flows(
                        root, source_bytes, limit=observation_limit, node_limit=node_limit,
                        language=key, skip_scope=skip_scope)
                business_status = ("limited" if full_business and any(
                    len(items) >= observation_limit for items in (guards, extra_guards, decisions, transitions, sequences, conditional_flows)
                ) else "ok")
            except Exception:
                guards, decisions, transitions, sequences, conditional_flows = [], [], [], [], []
                business_status = "failed"
                logger.debug("Tree-sitter guard extraction failed for %s", language, exc_info=True)
        if (include_business_guards and business_status == "ok" and key in ("javascript", "typescript", "tsx")
                and b"@cucumber/cucumber" in source_bytes):
            try:
                from .source_cucumber_links import extract_cucumber_steps

                cucumber_steps = extract_cucumber_steps(root, source_bytes)
                cucumber_status = "ok"
            except Exception:
                cucumber_status = "failed"
                logger.debug("Tree-sitter Cucumber extraction failed for %s", language, exc_info=True)
        return {
            "result": result,
            "status": "syntax_error" if has_syntax_errors else "ok",
            "parser": key,
            **({"business_guards": guards} if include_business_guards else {}),
            **({"business_decisions": decisions} if include_business_guards else {}),
            **({"business_transitions": transitions} if include_business_guards else {}),
            **({"business_sequences": sequences, "business_conditional_flows": conditional_flows}
               if include_business_guards else {}),
            **({"cucumber_steps": cucumber_steps} if include_business_guards else {}),
            **({"cucumber_status": cucumber_status} if include_business_guards else {}),
            **({"business_status": business_status} if include_business_guards else {}),
            "syntax_error_count": error_count,
            "syntax_error_count_truncated": error_count_truncated,
            **incremental,
        }


def _worker_available(language: str) -> bool:
    """Probe installed native grammars exclusively inside the isolated worker."""
    global _IN_WORKER, _INIT_ATTEMPTED
    if not _IN_WORKER:
        _IN_WORKER = True
        _INIT_ATTEMPTED = False
    return is_treesitter_available(language)


def _worker_parse(text: str, language: str, source_key: str | None = None,
                  include_business_guards: bool = False, full_business: bool = False,
                  module_links_only: bool = False, include_test_code: bool = False) -> dict[str, Any]:
    """Entrypoint executed in isolated worker subprocess."""
    global _IN_WORKER, _INIT_ATTEMPTED
    if not _IN_WORKER:
        _IN_WORKER = True
        _INIT_ATTEMPTED = False
    _init_treesitter()
    try:
        if module_links_only:
            return _parse_treesitter_internal(text, language, source_key=source_key, module_links_only=True)
        if include_business_guards:
            return _parse_treesitter_internal(text, language, source_key=source_key, include_business_guards=True, full_business=full_business, include_test_code=include_test_code)
        return (_parse_treesitter_internal(text, language, source_key=source_key)
                if source_key is not None else _parse_treesitter_internal(text, language))
    except Exception as exc:
        return {
            "result": None,
            "status": "failed",
            "fallback_reason": "worker_error",
            "error_type": type(exc).__name__,
            "syntax_error_count": 0,
        }


def _worker_module_links(items: list[tuple[str, str]]) -> list[dict[str, Any]]:
    return [_worker_parse(text, language, module_links_only=True) if text.strip() else
            {"status": "ok", "module_links": ({"package": "", "imports": [], "functions": []} if language == "go" else
                                             {"modules": [], "imports": [], "functions": []} if language == "rust" else
                                             {"types": [], "callers": []} if language in {"csharp", "php"} else
                                              {"imports": [], "exports": [], "callers": []})}
            for text, language in items]


def _parse_module_links_uncached(items: list[tuple[str, str]], *, timeout: float) -> dict[str, Any]:
    """Use a disposable worker so a bounded graph scan cannot trip the shared parser breaker."""
    if not items:
        return {"status": "ok", "results": []}
    if timeout <= 0 or len(items) > 512 or sum(len(text.encode("utf-8")) for text, _ in items) > 32 * 1024 * 1024:
        return {"status": "scan_limit", "results": []}
    pool = None
    completed = False
    try:
        pool = ProcessPoolExecutor(max_workers=1, initializer=_initialize_isolated_worker)
        future = pool.submit(_worker_module_links, items)
        results = future.result(timeout=min(timeout, 25.0))
        completed = True
        return {"status": "ok", "results": results}
    except TimeoutError:
        return {"status": "scan_limit", "results": []}
    except Exception:
        return {"status": "parser_unavailable", "results": []}
    finally:
        if pool is not None:
            if completed:
                pool.shutdown(wait=True, cancel_futures=True)
            else:
                workers = list((getattr(pool, "_processes", None) or {}).values())
                pool.shutdown(wait=False, cancel_futures=True)
                for worker in workers:
                    try:
                        if worker.is_alive():
                            worker.terminate()
                            worker.join(timeout=0.5)
                            if worker.is_alive():
                                worker.kill()
                                worker.join(timeout=0.5)
                    except (OSError, ValueError):
                        logger.warning("Could not stop the disposable module parser worker")


def _parse_module_links_isolated(items: list[tuple[str, str]], *, deadline: float) -> dict[str, Any]:
    """Keep healthy observations when a native parser crashes on one input."""
    attempts_left = 8

    def parse(part: list[tuple[str, str]]) -> dict[str, Any]:
        nonlocal attempts_left
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"status": "scan_limit", "results": []}
        if attempts_left <= 0:
            return {"status": "ok", "results": [
                {"status": "unavailable", "module_links": None} for _ in part
            ]}
        attempts_left -= 1
        result = _parse_module_links_uncached(part, timeout=remaining)
        if result["status"] == "ok":
            return result if len(result["results"]) == len(part) else {
                "status": "parser_unavailable", "results": []
            }
        if result["status"] != "parser_unavailable":
            return result
        if len(part) == 1:
            return {"status": "ok", "results": [{"status": "unavailable", "module_links": None}]}
        middle = len(part) // 2
        left = parse(part[:middle])
        if left["status"] != "ok":
            return left
        right = parse(part[middle:])
        if right["status"] != "ok":
            return right
        return {"status": "ok", "results": left["results"] + right["results"]}

    return parse(items) if items else {"status": "ok", "results": []}


def parse_module_links_batch(items: list[tuple[str, str]], *, timeout: float) -> dict[str, Any]:
    """Reuse content-addressed syntax observations and parse misses in bounded batches."""
    global _MODULE_LINK_CACHE_BYTES
    deadline = time.monotonic() + timeout
    if timeout <= 0 or len(items) > 4096:
        return {"status": "scan_limit", "results": []}
    keys, missing, resolved = [], {}, {}
    source_bytes = 0
    for text, language in items:
        if len(text) > 256 * 1024:
            return {"status": "scan_limit", "results": []}
        encoded = text.encode("utf-8")
        if len(encoded) > 256 * 1024:
            return {"status": "scan_limit", "results": []}
        source_bytes += len(encoded)
        if source_bytes > 64 * 1024 * 1024 or time.monotonic() >= deadline:
            return {"status": "scan_limit", "results": []}
        key = (language, hashlib.sha256(encoded).hexdigest())
        keys.append(key)
        if key in resolved or key in missing:
            continue
        with _MODULE_LINK_CACHE_LOCK:
            cached = _MODULE_LINK_CACHE.get(key)
            if cached is not None:
                _MODULE_LINK_CACHE.move_to_end(key)
        if cached is None:
            missing[key] = (text, language, len(encoded))
        else:
            resolved[key] = cached

    pending = list(missing.items())
    offset = 0
    while offset < len(pending):
        batch: list[tuple[tuple[str, str], str, str]] = []
        size = 0
        while offset < len(pending) and len(batch) < 128:
            key, (text, language, length) = pending[offset]
            if batch and size + length > 32 * 1024 * 1024:
                break
            if length > 32 * 1024 * 1024:
                return {"status": "scan_limit", "results": []}
            batch.append((key, text, language))
            size += length
            offset += 1
        result = _parse_module_links_isolated([(text, language) for _, text, language in batch],
                                              deadline=deadline)
        if result["status"] != "ok" or len(result["results"]) != len(batch):
            return {"status": result["status"] if result["status"] != "ok" else "parser_unavailable", "results": []}
        for (key, _, _), observation in zip(batch, result["results"]):
            payload = json.dumps(observation, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            resolved[key] = payload
            if observation.get("status") not in {"ok", "syntax_error"} or len(payload) > _MODULE_LINK_CACHE_MAX_BYTES:
                continue
            with _MODULE_LINK_CACHE_LOCK:
                previous = _MODULE_LINK_CACHE.pop(key, None)
                if previous is not None:
                    _MODULE_LINK_CACHE_BYTES -= len(previous)
                _MODULE_LINK_CACHE[key] = payload
                _MODULE_LINK_CACHE_BYTES += len(payload)
                while (_MODULE_LINK_CACHE_BYTES > _MODULE_LINK_CACHE_MAX_BYTES
                       or len(_MODULE_LINK_CACHE) > _MODULE_LINK_CACHE_MAX_ENTRIES):
                    _, evicted = _MODULE_LINK_CACHE.popitem(last=False)
                    _MODULE_LINK_CACHE_BYTES -= len(evicted)
    if time.monotonic() >= deadline:
        return {"status": "scan_limit", "results": []}
    results = [json.loads(resolved[key]) for key in keys]
    if results and all(row.get("status") == "unavailable" for row in results):
        return {"status": "parser_unavailable", "results": []}
    return {"status": "ok", "results": results}


def parse_treesitter_with_status(text: str, language: str, *, source_key: str | None = None,
                                 include_business_guards: bool = False, full_business: bool = False,
                                 include_test_code: bool = False) -> dict[str, Any]:
    """Return extracted syntax data and an explicit, bounded parser outcome."""
    if not isinstance(text, str) or not text.strip():
        return {"result": ([], [], []), "status": "empty", "parser": "tree_sitter", "syntax_error_count": 0}
    if not isinstance(language, str) or not language.replace("\x00", "").strip():
        return {"result": None, "status": "unavailable", "parser": "tree_sitter", "fallback_reason": "invalid_language", "syntax_error_count": 0}

    if len(text.encode("utf-8", errors="surrogatepass")) > _MAX_TREE_SITTER_SOURCE_BYTES:
        return {
            "result": None,
            "status": "unavailable",
            "parser": "tree_sitter",
            "fallback_reason": "source_too_large",
            "syntax_error_count": 0,
        }

    disabled = _worker_disabled_result()
    if disabled is not None:
        return disabled

    if _use_isolated_worker():
        if not _WORKER_DISPATCH_LOCK.acquire(timeout=12.0):
            disabled = _worker_disabled_result()
            if disabled is not None:
                return disabled
            return {
                "result": None,
                "status": "failed",
                "fallback_reason": "worker_dispatch_busy",
                "syntax_error_count": 0,
            }
        parse_timeout_seconds = 25.0
        try:
            disabled = _worker_disabled_result()
            if disabled is not None:
                return disabled
            pool = _get_worker_pool()
            if include_business_guards:
                if include_test_code:
                    future = pool.submit(_worker_parse, text, language, source_key, True, full_business,
                                         False, True)
                else:
                    future = (pool.submit(_worker_parse, text, language, source_key, True, True) if full_business
                              else pool.submit(_worker_parse, text, language, source_key, True))
            else:
                future = (pool.submit(_worker_parse, text, language, source_key)
                          if source_key is not None else pool.submit(_worker_parse, text, language))
            result = future.result(timeout=parse_timeout_seconds)
            if isinstance(result, dict) and result.get("fallback_reason") == "worker_error":
                cleanup = _disable_worker_pool(
                    f"worker_error:{result.get('error_type', 'unknown')}"
                )
                result["worker_cleanup_confirmed"] = cleanup
            return result
        except BrokenProcessPool as exc:
            logger.warning("Tree-sitter worker pool broke: %s", exc)
            cleanup = _disable_worker_pool(f"worker_crash:{type(exc).__name__}")
            return {
                "result": None,
                "status": "failed",
                "fallback_reason": "worker_crash",
                "worker_cleanup_confirmed": cleanup,
                "error_type": type(exc).__name__,
                "syntax_error_count": 0,
            }
        except TimeoutError as exc:
            cleanup = _disable_worker_pool(f"worker_timeout:{type(exc).__name__}")
            logger.warning(
                "Tree-sitter worker timed out input_chars=%d timeout_seconds=%g cleanup_confirmed=%s",
                len(text), parse_timeout_seconds, cleanup,
            )
            return {
                "result": None,
                "status": "failed",
                "fallback_reason": "worker_timeout",
                "worker_cleanup_confirmed": cleanup,
                "error_type": type(exc).__name__,
                "syntax_error_count": 0,
            }
        except Exception as exc:
            logger.warning("Tree-sitter worker execution failed: %s", exc)
            cleanup = _disable_worker_pool(f"worker_error:{type(exc).__name__}")
            return {
                "result": None,
                "status": "failed",
                "fallback_reason": "worker_error",
                "error_type": type(exc).__name__,
                "worker_cleanup_confirmed": cleanup,
                "syntax_error_count": 0,
            }
        finally:
            _WORKER_DISPATCH_LOCK.release()

    if include_business_guards:
        return _parse_treesitter_internal(text, language, source_key=source_key,
                                         include_business_guards=True, full_business=full_business,
                                         include_test_code=include_test_code)
    return (_parse_treesitter_internal(text, language, source_key=source_key)
            if source_key is not None else _parse_treesitter_internal(text, language))


def _node_text(node: Any, source_bytes: bytes) -> str:
    if node is None:
        return ""
    return source_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace").strip()


def _literal_decision_label(node: Any, source_bytes: bytes, *, rust: bool) -> tuple[str, bytes] | None:
    raw = source_bytes[node.start_byte:node.end_byte]
    if node.type in {"integer", "integer_literal"} and re.fullmatch(rb"(?:0|[1-9][0-9]{0,8})", raw):
        return "integer", raw
    if rust and node.type == "boolean_literal" and raw in {b"true", b"false"}:
        return "boolean", raw
    if (node.type in ({"string_literal"} if rust else {"string", "encapsed_string"})
            and len(raw) >= 2 and raw[:1] == raw[-1:] and raw[:1] in {b"'", b'"'}
            and b"\\" not in raw[1:-1] and all(child.type == "string_content" for child in node.named_children)):
        value = raw[1:-1]
        # PHP switch uses loose comparison. Do not invent disjoint branches
        # for numeric-looking string labels or mixed literal categories.
        if not rust and re.fullmatch(rb"\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\s*", value):
            return None
        return "string", value
    return None


def _qualified_attached_decision(node: Any, source_bytes: bytes, *, rust: bool) -> bool:
    """Qualify only the exact existing PHP/Rust decision fragment for publication."""
    block = node.child_by_field_name("body")
    subject = node.child_by_field_name("value" if rust else "condition")
    expected_block = "match_block" if rust else "switch_block"
    if block is None or block.type != expected_block or subject is None:
        return False

    def php_reference(value: Any, depth: int = 0) -> bool:
        if depth > 8:
            return False
        if value.type == "parenthesized_expression" and len(value.named_children) == 1:
            return php_reference(value.named_children[0], depth + 1)
        if value.type == "variable_name":
            return len(value.named_children) == 1 and value.named_children[0].type == "name"
        if value.type == "member_access_expression":
            receiver, name = value.child_by_field_name("object"), value.child_by_field_name("name")
            return (receiver is not None and name is not None and name.type == "name"
                    and source_bytes[receiver.end_byte:name.start_byte].strip() == b"->"
                    and php_reference(receiver, depth + 1))
        return False

    if (subject.type != "identifier" if rust else not php_reference(subject)):
        return False
    arms = [child for child in block.named_children if child.type not in {"comment", "line_comment", "block_comment"}]
    if not arms:
        return False
    keys: set[tuple[str, bytes]] = set()
    defaults = 0
    for index, arm in enumerate(arms):
        if rust:
            if arm.type != "match_arm":
                return False
            pattern, returned = arm.child_by_field_name("pattern"), arm.child_by_field_name("value")
            if pattern is None or returned is None or pattern.child_by_field_name("condition") is not None:
                return False
            value = source_bytes[returned.start_byte:returned.end_byte]
            # The prior graph may display arbitrary Result expressions. Only
            # literal/unit results qualify here, never a call or guarded pattern.
            if (not 0 < len(value.decode("utf-8")) <= 120 or not (
                    _literal_decision_label(returned, source_bytes, rust=True) is not None
                    or (returned.type == "unit_expression" and value == b"()")
                    or (returned.type == "float_literal" and not returned.named_children))):
                return False
            if source_bytes[pattern.start_byte:pattern.end_byte] == b"_":
                if index != len(arms) - 1:
                    return False
                defaults += 1
                continue
            if len(pattern.named_children) != 1:
                return False
            label = pattern.named_children[0]
        else:
            # PHP switch graph already passed the direct literal return gate.
            if arm.type == "default_statement":
                defaults += 1
                continue
            if arm.type != "case_statement":
                return False
            label = arm.child_by_field_name("value")
            if label is None:
                return False
        key = _literal_decision_label(label, source_bytes, rust=rust)
        if key is None or key in keys:
            return False
        keys.add(key)
    return defaults <= 1 and bool(keys) and len({kind for kind, _ in keys}) == 1


def _switch_return_observations(statement: Any, name: Any, source_bytes: bytes) -> list[dict[str, Any]]:
    """Observe direct returns in switch cases without inferring fallthrough."""
    if statement.type not in {"switch_statement", "switch_expression", "expression_switch_statement"}:
        return []
    subject = statement.child_by_field_name("value") or statement.child_by_field_name("condition")
    block = statement.child_by_field_name("body")
    if block is None and statement.type == "expression_switch_statement":
        block = statement
    if subject is None or block is None:
        return []
    function = _node_text(name, source_bytes)
    subject_text = _node_text(subject, source_bytes)
    if not 0 < len(function) <= 100 or not 0 < len(subject_text) <= 100:
        return []
    results: list[dict[str, Any]] = []
    flow_complete = True
    comment_types = {"comment", "line_comment", "block_comment"}
    label_types = {"switch_label", "case_switch_label", "default_switch_label", "case_label", "default_label"}

    def direct_literal_return(children: list[Any]) -> bool:
        if len(children) != 1 or children[0].type != "return_statement":
            return False
        values = [child for child in children[0].named_children if child.type not in comment_types]
        if len(values) != 1:
            return False
        value = values[0]
        for _ in range(8):
            if value.type not in {"expression_list", "parenthesized_expression"}:
                break
            if len(value.named_children) != 1:
                return False
            value = value.named_children[0]
        if value.type in {"true", "false", "null", "null_literal", "boolean", "boolean_literal", "nil",
                          "number", "number_literal", "integer", "integer_literal", "decimal_integer_literal",
                          "hex_integer_literal", "octal_integer_literal", "binary_integer_literal", "int_literal",
                          "float", "float_literal", "real_literal", "decimal_floating_point_literal",
                          "hex_floating_point_literal"}:
            return not value.named_children
        return (value.type in {"string", "string_literal", "encapsed_string", "interpreted_string_literal",
                               "raw_string_literal", "character_literal", "char_literal"}
                and all(child.type in {"string_content", "string_fragment", "string_literal_content",
                                       "interpreted_string_literal_content", "raw_string_literal_content",
                                       "character_literal_content", "escape_sequence"}
                        for child in value.named_children))

    case_types = {"switch_case", "switch_default", "switch_section", "switch_block_statement_group",
                  "expression_case", "default_case", "case_statement", "default_statement"}
    for arm in (child for child in block.named_children if child.type in case_types):
        before_arm = len(results)
        label_count = sum(child.type in label_types for child in arm.named_children)
        if label_count > 1:
            flow_complete = False
        quote = _node_text(arm, source_bytes)
        label_node = None
        if re.match(r"^default\s*:", quote):
            pattern = "default"
        else:
            label_node = arm.child_by_field_name("value")
            if label_node is None and arm.named_children:
                label_node = arm.named_children[0]
            if label_node is None:
                flow_complete = False
                continue
            pattern = _node_text(label_node, source_bytes)
            if label_node.type == "switch_label":
                if not pattern.startswith("case "):
                    flow_complete = False
                    continue
                pattern = pattern[5:].strip()
            if not re.match(r"^case\s+" + re.escape(pattern) + r"\s*:", quote):
                flow_complete = False
                continue
        statements: list[Any] = []
        for child in arm.named_children:
            if child == label_node or child.type in label_types | comment_types:
                continue
            if child.type == "statement_list":
                statements.extend(grandchild for grandchild in child.named_children
                                  if grandchild.type not in comment_types)
            else:
                statements.append(child)
        # A visible return somewhere in a case is still a literal source
        # observation. It is not a complete branch if another statement could
        # execute first, change control flow, or make the return unreachable.
        if not direct_literal_return(statements):
            flow_complete = False
        children = list(arm.named_children)
        children.extend(grandchild for child in arm.named_children if child.type == "statement_list"
                        for grandchild in child.named_children)
        for child in children:
            if child.type != "return_statement":
                continue
            terminal = _node_text(child, source_bytes).strip().rstrip(";").strip()
            bounded_quote = quote[:240].rstrip()
            if (not terminal.startswith("return ") or len(terminal) > 140 or len(pattern) > 100
                    or terminal not in bounded_quote):
                continue
            results.append({"field": "business_rules", "source_kind": "parsed_switch_decision",
                "line_start": arm.start_point[0] + 1,
                "value": f"In {function}, switch on {subject_text} has case {pattern} with {terminal}. Verify its domain meaning.",
                "quote": bounded_quote, "switch_pattern": pattern,
                "switch_return": terminal.removeprefix("return").strip()})
            break
        if len(results) == before_arm:
            flow_complete = False
    if results and flow_complete:
        steps = [{"id": "check", "title": f"Switch on {subject_text}", "kind": "decision"}]
        transitions = []
        for index, item in enumerate(results):
            step_id = f"case{index}"
            steps.append({"id": step_id, "title": f"Return {item['switch_return']}", "kind": "action"})
            transitions.append({"from": "check", "to": step_id, "condition": item["switch_pattern"]})
        has_default = any(item["switch_pattern"] == "default" for item in results)
        if not has_default:
            steps.append({"id": "unmatched", "title": "No case matches", "kind": "terminal"})
            transitions.append({"from": "check", "to": "unmatched", "condition": "otherwise"})
        if len(steps) <= 16:
            quote = _node_text(statement, source_bytes)
            if 4 <= len(quote) <= 500:
                results[0]["process_flow"] = {"entry": "check", "steps": steps, "transitions": transitions}
                results[0]["process_quote"] = quote
                if _qualified_attached_decision(statement, source_bytes, rust=False):
                    results[0].update(process_publication_qualified=True,
                                      process_line_start=statement.start_point[0] + 1,
                                      process_start_byte=statement.start_byte)
    return results


def _extract_call_sequences(root: Any, source_bytes: bytes, language: str, *, limit: int = 16,
                            node_limit: int = 10000) -> list[dict[str, Any]]:
    """Observe consecutive named and member calls within a function body."""
    functions = {"function_declaration", "method_definition", "arrow_function", "function_expression",
                 "method_declaration", "local_function_statement", "function_item", "function_definition"}
    calls = {"call_expression", "function_call_expression", "invocation_expression",
             "method_invocation", "member_call_expression"}
    members = {"member_expression", "member_access_expression", "selector_expression", "field_expression"}
    named_callees = {"identifier", "name", "qualified_name", "qualified_identifier", "scoped_identifier"}
    builtin_calls = {
        "javascript": {"Array", "BigInt", "Boolean", "Date", "Error", "Map", "Number", "Object",
                       "Promise", "RegExp", "Set", "String", "alert", "clearInterval", "clearTimeout",
                       "eval", "fetch", "isFinite", "isNaN", "parseFloat", "parseInt", "print", "require",
                       "setInterval", "setTimeout"},
        "typescript": {"Array", "BigInt", "Boolean", "Date", "Error", "Map", "Number", "Object",
                       "Promise", "RegExp", "Set", "String", "alert", "clearInterval", "clearTimeout",
                       "eval", "fetch", "isFinite", "isNaN", "parseFloat", "parseInt", "print", "require",
                       "setInterval", "setTimeout"},
        "tsx": {"Array", "BigInt", "Boolean", "Date", "Error", "Map", "Number", "Object", "Promise",
                "RegExp", "Set", "String", "alert", "clearInterval", "clearTimeout", "eval", "fetch",
                "isFinite", "isNaN", "parseFloat", "parseInt", "print", "require", "setInterval", "setTimeout"},
        "go": {"append", "cap", "close", "complex", "copy", "delete", "imag", "len", "make", "new",
               "panic", "print", "println", "real", "recover"},
        "rust": {"drop"},
        "cpp": {"abort", "assert", "exit", "fclose", "fopen", "fprintf", "free", "fwrite", "malloc",
                "printf", "puts", "scanf"},
        "php": {"count", "defined", "empty", "floatval", "function_exists", "intval", "is_array", "is_bool",
                "is_float", "is_int", "is_numeric", "is_string", "print_r", "sprintf", "strlen", "strpos",
                "strval", "substr", "trigger_error", "var_dump"},
    }.get(language, set())
    results: list[dict[str, Any]] = []

    def named_target(node: Any) -> str | None:
        if node is None or node.type not in named_callees:
            return None
        name = _node_text(node, source_bytes)
        leaf = name.replace("->", ".").replace("\\", ".").split(".")[-1].split("::")[-1]
        return name if name and leaf not in builtin_calls else None

    def is_test_function(function: Any) -> bool:
        """Exclude calls inside syntactically identified test functions/scopes."""
        name_node = function.child_by_field_name("name")
        name = _node_text(name_node, source_bytes) if name_node is not None else ""
        if language == "go" and re.match(r"^Test[A-Z]", name):
            return True
        if language == "php" and re.match(r"(?i)^test[A-Z_]", name):
            return True

        prefix = source_bytes[max(0, function.start_byte - 512):function.start_byte].decode("utf-8", errors="ignore")
        declaration = source_bytes[function.start_byte:min(function.end_byte, function.start_byte + 256)].decode(
            "utf-8", errors="ignore"
        )
        attached = "\n".join(prefix.splitlines()[-8:]) + "\n" + "\n".join(declaration.splitlines()[:4])
        marker_patterns = {
            "rust": r"(?m)^\s*#\[\s*(?:(?:tokio|async_std)::)?(?:test|cfg\s*\(\s*test\s*\))\s*\]\s*$",
            "java": r"(?m)^\s*@(?:Test|ParameterizedTest|RepeatedTest|TestFactory)\b",
            "csharp": r"(?m)^\s*\[(?:Fact|Theory|Test|TestMethod)(?:\s*\(|\s*\])",
        }
        marker = marker_patterns.get(language)
        if marker is not None and re.search(marker, attached):
            return True

        ancestor = getattr(function, "parent", None)
        while ancestor is not None:
            if language == "rust" and ancestor.type == "mod_item":
                module_name = ancestor.child_by_field_name("name")
                module_header = source_bytes[max(0, ancestor.start_byte - 512):ancestor.start_byte].decode(
                    "utf-8", errors="ignore"
                )
                if ((module_name is not None and _node_text(module_name, source_bytes) == "tests")
                        or re.search(r"(?m)^\s*#\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*$",
                                     "\n".join(module_header.splitlines()[-4:]))):
                    return True
            if language in {"javascript", "typescript", "tsx"} and ancestor.type in calls:
                callee = ancestor.child_by_field_name("function")
                callee_name = _node_text(callee, source_bytes).split(".")[-1] if callee is not None else ""
                if callee_name in {"test", "it", "specify"}:
                    return True
            ancestor = getattr(ancestor, "parent", None)
        return False

    def target(statement: Any) -> str | None:
        node = statement
        if node.type in {"expression_statement", "return_statement", "await_expression"}:
            if len(node.named_children) != 1:
                return None
            node = node.named_children[0]
        if node.type == "await_expression" and len(node.named_children) == 1:
            node = node.named_children[0]
        if node.type not in calls:
            return None
        if node.type in {"method_invocation", "member_call_expression"}:
            receiver, name = node.child_by_field_name("object"), node.child_by_field_name("name")
            if receiver is not None and name is not None:
                return _node_text(receiver, source_bytes) + "." + _node_text(name, source_bytes)
            return named_target(name)
        member = node.child_by_field_name("function") or node.child_by_field_name("name")
        if member is not None and member.type in members:
            return _node_text(member, source_bytes)
        return named_target(member)

    def emit(run: list[tuple[Any, str]]) -> None:
        if len(results) >= limit or len(run) < 2 or len({name for _, name in run}) < 2:
            return
        first, last = run[0][0], run[-1][0]
        quote = source_bytes[first.start_byte:last.end_byte].decode("utf-8")
        titles = [" ".join(_node_text(node, source_bytes).split()) for node, _ in run]
        if 4 <= len(quote) <= 500 and all(0 < len(title) <= 160 for title in titles):
            results.append({"quote": quote, "line_start": first.start_point[0] + 1, "titles": titles})

    pending = [root]
    visited = 0
    while pending and visited < node_limit and len(results) < limit:
        node = pending.pop()
        visited += 1
        pending.extend(reversed(node.named_children))
        if node.type not in functions:
            continue
        if is_test_function(node):
            continue
        body = node.child_by_field_name("body")
        if body is None or body.type not in {"block", "statement_block", "compound_statement"}:
            continue
        statements = list(body.named_children)
        if len(statements) == 1 and statements[0].type == "statement_list":
            statements = list(statements[0].named_children)
        run: list[tuple[Any, str]] = []
        for statement in statements:
            name = target(statement)
            if name is None:
                emit(run)
                run = []
                continue
            run.append((statement, name))
            if len(run) == 6 or statement.type == "return_statement":
                emit(run)
                run = []
            if statement.type == "return_statement":
                break
        emit(run)
    return results


def _explicit_test_scope_filter(root: Any, source_bytes: bytes, language: str,
                                node_limit: int) -> Callable[[Any], bool] | None:
    """Recognize explicit test-only syntax, not names or runtime type resolution."""
    if language == "rust":
        def rust_test_scope(node: Any) -> bool:
            if node.type not in {"mod_item", "function_item"}:
                return False
            attached = node.prev_named_sibling
            # Rust attributes are siblings of their item. Stop at any prior
            # declaration/expression rather than borrowing another item's marker.
            for _ in range(32):
                if attached is None:
                    break
                if attached.type == "attribute_item":
                    marker = source_bytes[attached.start_byte:attached.end_byte]
                    if re.fullmatch(rb"#\[\s*cfg\s*\(\s*test\s*\)\s*\]", marker):
                        return True
                    if node.type == "function_item" and re.fullmatch(rb"#\[\s*test\s*\]", marker):
                        return True
                elif attached.type not in {"line_comment", "block_comment", "comment"}:
                    break
                attached = attached.prev_named_sibling
            return False
        return rust_test_scope
    if language != "csharp":
        return None

    markers = {b"Fact", b"FactAttribute", b"Theory", b"TheoryAttribute"}
    # Bare [Fact]/[Theory] require an explicit unaliased file import; a
    # project-wide using or a custom attribute is not inferred from the name.
    imports_xunit = any(child.type == "using_directive" and re.fullmatch(
        rb"(?:global\s+)?using\s+Xunit\s*;", source_bytes[child.start_byte:child.end_byte])
        for child in root.named_children)
    ambiguous = False
    pending = [root]
    visited = 0
    # Same-file aliases/types can shadow Xunit and its short attribute names.
    # Only declaration scopes are relevant, so skip executable bodies. If the
    # bounded inventory is incomplete, do not use unqualified marker names.
    scopes = {"compilation_unit", "namespace_declaration", "file_scoped_namespace_declaration",
              "declaration_list", "class_declaration", "struct_declaration", "record_declaration",
              "interface_declaration", "enum_declaration", "delegate_declaration"}
    while pending and visited < node_limit:
        node = pending.pop()
        visited += 1
        if node.type.startswith("preproc_"):
            # Conditional declaration scopes are not resolved here.
            ambiguous = True
            break
        if node.type in scopes or node.type == "using_directive":
            name = node.child_by_field_name("name")
            if name is not None and source_bytes[name.start_byte:name.end_byte] in markers | {b"Xunit"}:
                ambiguous = True
                break
        if node.type in scopes:
            pending.extend(reversed(node.named_children))
    complete_unshadowed = not ambiguous and not pending

    def csharp_test_scope(node: Any) -> bool:
        if node.type != "method_declaration":
            return False
        for attributes in node.named_children:
            if attributes.type != "attribute_list":
                continue
            if any(child.type == "attribute_target_specifier" and
                   re.sub(rb"\s+", b"", source_bytes[child.start_byte:child.end_byte]) != b"method:"
                   for child in attributes.named_children):
                continue
            for attribute in attributes.named_children:
                if attribute.type != "attribute":
                    continue
                name = attribute.child_by_field_name("name")
                if name is None:
                    continue
                marker = re.sub(rb"\s+", b"", source_bytes[name.start_byte:name.end_byte])
                if marker.startswith(b"global::Xunit.") and marker[len(b"global::Xunit."):] in markers:
                    return True
                if complete_unshadowed and ((marker.startswith(b"Xunit.") and marker[len(b"Xunit."):] in markers)
                            or (imports_xunit and marker in markers)):
                    return True
        return False
    return csharp_test_scope


def _extract_return_decisions(root: Any, source_bytes: bytes, *, limit: int = 16, node_limit: int = 10000,
                              skip_scope: Callable[[Any], bool] | None = None) -> list[dict[str, Any]]:
    """Observe direct comparison, logical and arithmetic return expressions."""
    results: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    functions = {"function_declaration", "method_definition", "arrow_function", "function_expression",
                 "method_declaration", "local_function_statement", "function_item", "function_definition"}
    operators = {"==", "===", "!=", "!==", "<", "<=", ">", ">=", "&&", "||", "and", "or"}
    arithmetic = {"+", "-", "*", "/", "%", "**"}
    while pending and visited < node_limit and len(results) < limit:
        node = pending.pop()
        visited += 1
        if skip_scope is not None and skip_scope(node):
            continue
        pending.extend(reversed(node.named_children))
        if node.type not in functions:
            continue
        name = node.child_by_field_name("name")
        if name is None and node.type == "function_definition":
            name = node.child_by_field_name("declarator")
            for _ in range(8):
                if name is None:
                    break
                inner = name.child_by_field_name("declarator")
                if inner is None:
                    break
                name = inner
        if name is None and node.parent is not None and node.parent.type == "variable_declarator":
            name = node.parent.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if name is None or body is None:
            continue
        statements = list(body.named_children) if body.type in {"block", "statement_block", "compound_statement"} else [body]
        if len(statements) == 1 and statements[0].type == "statement_list":
            statements = list(statements[0].named_children)
        for statement in statements:
            if statement.type == "return_statement" and len(statement.named_children) == 1:
                expression = statement.named_children[0]
                block = expression.child_by_field_name("body") if expression.type == "match_expression" else None
                if block is not None and block.type == "match_block":
                    function = _node_text(name, source_bytes)
                    # Bind every arm to this exact enclosing returned match,
                    # independently of whether a complete process is supported.
                    match_text = (
                        _node_text(statement, source_bytes) if statement.end_byte - statement.start_byte <= 2000 else ""
                    )
                    group_quote = match_text if 4 <= len(match_text) <= 500 else None
                    for arm in block.named_children[:64]:
                        if arm.type not in {"match_conditional_expression", "match_default_expression"}:
                            continue
                        conditions = arm.child_by_field_name("conditional_expressions")
                        value = arm.child_by_field_name("return_expression")
                        if value is None or (conditions is None and arm.type != "match_default_expression"):
                            continue
                        label = _node_text(conditions, source_bytes) if conditions is not None else "default"
                        returned = _node_text(value, source_bytes)
                        quote = _node_text(arm, source_bytes)
                        if (0 < len(function) <= 100 and 0 < len(label) <= 100
                                and 0 < len(returned) <= 120 and 4 <= len(quote) <= 500):
                            results.append({"field": "business_rules", "source_kind": "parsed_match_decision",
                                "line_start": arm.start_point[0] + 1,
                                "value": f"In {function}, a match arm for {label} returns {returned}. Verify its domain meaning.",
                                "quote": quote, "decision_group_quote": group_quote,
                                "decision_group_line_start": statement.start_point[0] + 1,
                                "decision_group_start_byte": statement.start_byte})
                            if len(results) >= limit:
                                return results
                    continue
            switch = statement
            if (switch.type == "expression_statement" and len(switch.named_children) == 1
                    and switch.named_children[0].type in {"switch_statement", "switch_expression"}):
                switch = switch.named_children[0]
            switch_rows = _switch_return_observations(switch, name, source_bytes)
            if switch_rows:
                results.extend(switch_rows[:limit - len(results)])
                if len(results) >= limit:
                    return results
                continue
            match = statement
            if (match.type == "expression_statement" and len(match.named_children) == 1
                    and match.named_children[0].type == "match_expression"):
                match = match.named_children[0]
            if match.type == "match_expression":
                subject = match.child_by_field_name("value")
                block = match.child_by_field_name("body")
                function = _node_text(name, source_bytes)
                subject_text = _node_text(subject, source_bytes) if subject is not None else ""
                if block is None or not 0 < len(function) <= 100 or not 0 < len(subject_text) <= 100:
                    continue
                arms = [child for child in block.named_children if child.type == "match_arm"]
                match_rows = []
                flow_complete = True
                steps = [{"id": "check", "title": f"Match on {subject_text}", "kind": "decision"}]
                transitions = []
                for index, arm in enumerate(arms):
                    pattern = arm.child_by_field_name("pattern")
                    if pattern is None:
                        flow_complete = False
                        continue
                    pattern_text = _node_text(pattern, source_bytes)
                    start = match.start_byte if index == 0 else arm.start_byte
                    end = min(arm.end_byte, start + 240)
                    quote = source_bytes[start:end].decode("utf-8", errors="ignore").rstrip()
                    if (not 0 < len(pattern_text) <= 100 or len(quote) < 4
                            or pattern_text not in quote or "=>" not in quote):
                        flow_complete = False
                        continue
                    value_node = arm.child_by_field_name("value")
                    expression = _node_text(value_node, source_bytes) if value_node is not None else ""
                    if not expression:
                        flow_complete = False
                    arm_prefix = _node_text(arm, source_bytes).split("=>", 1)[0].strip()
                    guarded_pattern = arm_prefix != pattern_text
                    detail = (f" with expression {expression}" if 0 < len(expression) <= 120
                              and "\n" not in expression and expression in quote else "")
                    row = {"field": "business_rules", "source_kind": "parsed_match_decision",
                        "line_start": match.start_point[0] + 1 if index == 0 else arm.start_point[0] + 1,
                        "value": f"In {function}, match on {subject_text} includes arm {pattern_text}{detail}. Verify its domain meaning.",
                        "quote": quote, "match_pattern": pattern_text, "match_result": expression,
                        "match_guarded": guarded_pattern}
                    match_rows.append(row)
                    step_id = f"case{len(match_rows) - 1}"
                    steps.append({"id": step_id, "title": f"Result {expression}"[:160], "kind": "action"})
                    transitions.append({"from": "check", "to": step_id, "condition": pattern_text})
                has_wildcard = any(
                    row["match_pattern"] == "_" and not row["match_guarded"] for row in match_rows
                )
                if not has_wildcard:
                    steps.append({"id": "unmatched", "title": "No arm matches", "kind": "terminal"})
                    transitions.append({"from": "check", "to": "unmatched", "condition": "otherwise"})
                whole_quote = _node_text(match, source_bytes)
                if (match_rows and flow_complete and len(match_rows) == len(arms)
                        and len(results) + len(match_rows) <= limit and len(steps) <= 16
                        and 4 <= len(whole_quote) <= 500):
                    match_rows[0]["process_flow"] = {
                        "entry": "check", "steps": steps, "transitions": transitions,
                    }
                    match_rows[0]["process_quote"] = whole_quote
                    if _qualified_attached_decision(match, source_bytes, rust=True):
                        match_rows[0].update(process_publication_qualified=True,
                                             process_line_start=match.start_point[0] + 1,
                                             process_start_byte=match.start_byte)
                results.extend(match_rows[:limit - len(results)])
                continue
            if (statement.type == "expression_statement" and len(statement.named_children) == 1
                    and statement.named_children[0].type == "if_expression"):
                statement = statement.named_children[0]
            if statement.type in {"if_statement", "if_expression"}:
                condition = statement.child_by_field_name("condition")
                branch = statement.child_by_field_name("consequence") or statement.child_by_field_name("body")
                if condition is None or branch is None:
                    continue
                children = ([child for child in branch.named_children if child.type != "comment"]
                            if branch.type in {"block", "statement_block", "compound_statement"} else [branch])
                if len(children) == 1 and children[0].type == "statement_list":
                    children = list(children[0].named_children)
                terminal = _node_text(children[0], source_bytes) if len(children) == 1 else ""
                if not re.fullmatch(r"return\s+(true|false)\s*;?", terminal):
                    continue
                function, condition_text, quote = (_node_text(part, source_bytes) for part in (name, condition, statement))
                if 0 < len(function) <= 100 and 0 < len(condition_text) <= 150 and 4 <= len(quote) <= 500:
                    results.append({"field": "business_rules", "source_kind": "parsed_return_decision",
                        "line_start": statement.start_point[0] + 1,
                        "value": f"In {function}, condition {condition_text} executes {terminal}. Verify its domain meaning.",
                        "quote": quote})
                    if len(results) >= limit:
                        return results
                continue
            expression = statement
            if statement.type in {"return_statement", "return_expression"}:
                if len(statement.named_children) != 1:
                    continue
                expression = statement.named_children[0]
            elif statement is not body and not (body.type == "block" and statement == statements[-1]):
                continue
            while expression.type in {"expression_list", "parenthesized_expression"} and len(expression.named_children) == 1:
                expression = expression.named_children[0]
            if expression.type != "binary_expression":
                continue
            left, right = expression.child_by_field_name("left"), expression.child_by_field_name("right")
            if left is None or right is None:
                continue
            operator = source_bytes[left.end_byte:right.start_byte].decode("utf-8").strip()
            if operator not in operators and operator not in arithmetic:
                continue
            function, value, quote = (_node_text(part, source_bytes) for part in (name, expression, statement))
            if 0 < len(function) <= 100 and 0 < len(value) <= 150 and 4 <= len(quote) <= 500:
                results.append({"field": "business_rules",
                    "source_kind": "parsed_return_expression" if operator in arithmetic else "parsed_return_decision",
                    "line_start": statement.start_point[0] + 1,
                    "value": f"In {function}, a return evaluates {value}. Verify its domain meaning.", "quote": quote})
                if len(results) >= limit:
                    return results
    return results


def _extract_state_transitions(root: Any, source_bytes: bytes, *, limit: int = 4, node_limit: int = 10000,
                          skip_scope: Callable[[Any], bool] | None = None) -> list[dict[str, Any]]:
    """Observe direct conditional state assignments without inferring execution."""
    results: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    functions = {"function_declaration", "method_definition", "arrow_function", "function_expression",
                 "method_declaration", "constructor_declaration", "function_item", "function_definition"}
    members = {"member_expression", "member_access_expression", "field_access", "selector_expression", "field_expression"}
    literals = {"string", "string_literal", "interpreted_string_literal"}

    def is_literal(node: Any) -> bool:
        return (node.type in literals or
                (node.type == "encapsed_string" and bool(node.named_children)
                 and all(child.type == "string_content" for child in node.named_children)))

    def branch_assignment(branch: Any, left: Any, unchanged_value: Any) -> Any:
        wrappers = {"else_clause", "else_statement"}
        while branch.type in wrappers:
            children = [child for child in branch.named_children
                        if child.type not in {"comment", "line_comment", "block_comment"}]
            if len(children) != 1:
                return None
            branch = children[0]
        statements = ([child for child in branch.named_children
                       if child.type not in {"comment", "line_comment", "block_comment"}]
                      if branch.type in {"block", "statement_block", "compound_statement"} else [branch])
        if statements and statements[0].type == "statement_list":
            statements = [child for child in statements[0].named_children
                          if child.type not in {"comment", "line_comment", "block_comment"}]
        if not statements:
            return None
        assignment = statements[0]
        if assignment.type == "expression_statement" and len(assignment.named_children) == 1:
            assignment = assignment.named_children[0]
        if assignment.type not in {"assignment_expression", "assignment_statement"}:
            return None
        target, value = assignment.child_by_field_name("left"), assignment.child_by_field_name("right")
        if target is not None and target.type == "expression_list" and len(target.named_children) == 1:
            target = target.named_children[0]
        if value is not None and value.type == "expression_list" and len(value.named_children) == 1:
            value = value.named_children[0]
        if (target is None or value is None or not is_literal(value)
                or source_bytes[target.end_byte:value.start_byte].strip() != b"="
                or _node_text(target, source_bytes) != _node_text(left, source_bytes)
                or (unchanged_value is not None
                    and _node_text(value, source_bytes) == _node_text(unchanged_value, source_bytes))):
            return None
        return assignment

    def unwrap_alternative(branch: Any) -> Any:
        wrappers = {"else_clause", "else_statement"}
        while branch is not None and branch.type in wrappers:
            children = [child for child in branch.named_children
                        if child.type not in {"comment", "line_comment", "block_comment"}]
            if len(children) != 1:
                return None
            branch = children[0]
        return branch

    def comparison_parts(if_node: Any) -> tuple[Any, Any, str] | None:
        condition = if_node.child_by_field_name("condition")
        if condition is None:
            return None
        comparison = condition
        while comparison.type in {"parenthesized_expression", "condition_clause"} and len(comparison.named_children) == 1:
            comparison = comparison.named_children[0]
        if comparison.type != "binary_expression":
            return None
        left, right = comparison.child_by_field_name("left"), comparison.child_by_field_name("right")
        operator = comparison.child_by_field_name("operator")
        if (left is None or left.type not in members or right is None or not is_literal(right)
                or operator is None or _node_text(operator, source_bytes) not in {"==", "==="}):
            return None
        name = left.child_by_field_name("property") or left.child_by_field_name("name") or left.child_by_field_name("field")
        if name is None or _node_text(name, source_bytes).casefold() not in {"state", "status", "phase"}:
            return None
        return left, right, _node_text(comparison, source_bytes)

    def collect_if_chain(root_node: Any) -> tuple[list[Any], Any, bool]:
        branch_nodes = [root_node]
        final_else = None
        current = root_node
        valid = True
        while len(branch_nodes) <= 4:
            first = current.child_by_field_name("alternative")
            alternatives = [first] if first is not None else []
            alternatives.extend(child for child in current.named_children
                                if child.type in {"else_clause", "else_statement", "else_if_clause", "elseif_clause"}
                                and child not in alternatives)
            if not alternatives:
                break
            next_nodes = []
            for alternative in alternatives:
                if alternative.type in {"else_if_clause", "elseif_clause"}:
                    next_nodes.append(alternative)
                    continue
                unwrapped = unwrap_alternative(alternative)
                if unwrapped is None:
                    valid = False
                    break
                if unwrapped.type in {"if_statement", "if_expression"}:
                    next_nodes.append(unwrapped)
                elif final_else is None:
                    final_else = unwrapped
                else:
                    valid = False
                    break
            if not valid:
                break
            if len(branch_nodes) + len(next_nodes) > 4:
                valid = False
                break
            branch_nodes.extend(next_nodes)
            if len(alternatives) > 1 or len(next_nodes) != 1:
                break
            current = next_nodes[0]
        if len(branch_nodes) > 4:
            valid = False
        return branch_nodes, final_else, valid

    while pending and visited < node_limit and len(results) < limit:
        node = pending.pop()
        visited += 1
        if skip_scope is not None and skip_scope(node):
            continue
        pending.extend(reversed(node.named_children))
        if node.type not in {"if_statement", "if_expression"}:
            continue
        parent = node.parent
        # An else-if is already included in its enclosing chain. Treating it
        # independently drops the preceding branch conditions.
        if parent is not None and (parent.type in {"else_clause", "else_statement"}
                or (parent.type in {"if_statement", "if_expression"}
                    and parent.child_by_field_name("alternative") == node)):
            continue
        for _ in range(100):
            if parent is None or parent.type in functions:
                break
            parent = parent.parent
        if parent is None or parent.type not in functions:
            continue
        observations: list[dict[str, Any]] = []
        path_conditions: list[str] = []
        branch_nodes, final_else, valid = collect_if_chain(node)
        left = None
        quote = _node_text(node, source_bytes)
        for branch_node in branch_nodes:
            parts = comparison_parts(branch_node)
            body = branch_node.child_by_field_name("consequence") or branch_node.child_by_field_name("body")
            if parts is None or body is None:
                valid = False
                break
            branch_left, right, comparison_text = parts
            if left is None:
                left = branch_left
            elif _node_text(branch_left, source_bytes) != _node_text(left, source_bytes):
                valid = False
                break
            condition_text = " and ".join(
                [*(f"not ({previous})" for previous in path_conditions), comparison_text]
            )
            assignment = branch_assignment(body, left, right)
            action = _node_text(assignment, source_bytes) if assignment is not None else ""
            if not (0 < len(condition_text) <= 180 and 0 < len(action) <= 150 and 4 <= len(quote) <= 500):
                observations = []
                valid = False
                break
            observations.append({"field": "business_rules", "value":
                f"A branch comparing {condition_text} contains {action}. Verify its domain meaning.",
                "line_start": node.start_point[0] + 1,
                "quote": quote, "condition": condition_text, "assignment": action})
            path_conditions.append(comparison_text)
        if valid and final_else is not None:
            condition_text = " and ".join(f"not ({previous})" for previous in path_conditions)
            assignment = branch_assignment(final_else, left, None)
            action = _node_text(assignment, source_bytes) if assignment is not None else ""
            if not (0 < len(condition_text) <= 180 and 0 < len(action) <= 150 and 4 <= len(quote) <= 500):
                observations = []
                valid = False
            else:
                observations.append({"field": "business_rules", "value":
                    f"A branch comparing {condition_text} contains {action}. Verify its domain meaning.",
                    "line_start": node.start_point[0] + 1,
                    "quote": quote, "condition": condition_text, "assignment": action})
        if not valid or len(results) + len(observations) > limit:
            continue
        results.extend(observations)
    return results


def _extract_failure_guards(root: Any, source_bytes: bytes, language: str, *, limit: int = 16, node_limit: int = 10000,
                          skip_scope: Callable[[Any], bool] | None = None) -> list[dict[str, Any]]:
    """Observe direct function guards with explicit failure exits when reached."""
    def children(node: Any) -> list[Any]:
        return [child for child in node.named_children if child.type not in {"comment", "line_comment", "block_comment"}]

    def unwrap(node: Any, wrapper: str) -> Any:
        items = children(node)
        return items[0] if node.type == wrapper and len(items) == 1 else node

    def simple_call(statement: Any) -> bool:
        # A separate, deliberately narrow observation for audit/log calls
        # preceding a direct exit. Do not infer the call's effect or success;
        # reject nested calls, assignment/conditional expressions, closures,
        # macros, and any unmodeled syntax inside the call.
        if statement.type != "expression_statement":
            return False
        call = unwrap(statement, "expression_statement")
        if call.type not in {
            "call_expression", "function_call_expression", "invocation_expression",
            "method_invocation", "member_call_expression", "scoped_call_expression",
        }:
            return False
        simple_parts = {
            "identifier", "name", "variable_name", "qualified_name", "namespace_name",
            "qualified_identifier", "scoped_identifier", "field_identifier",
            "this", "self", "super", "member_access_expression", "member_expression",
            "selector_expression", "field_expression", "reference_expression",
            "arguments", "argument_list", "argument",
            "string", "string_literal", "string_content", "string_fragment",
            "string_literal_content", "interpreted_string_literal", "interpreted_string_literal_content",
            "escape_sequence", "integer", "integer_literal", "int_literal", "float", "float_literal",
            "number", "real_literal", "boolean", "boolean_literal", "true", "false",
            "null", "null_literal", "nil",
        }
        pending_parts = list(call.named_children)
        visited_parts = 0
        while pending_parts and visited_parts < 64:
            part = pending_parts.pop()
            visited_parts += 1
            if part.type not in simple_parts:
                return False
            pending_parts.extend(part.named_children)
        return not pending_parts

    evidence: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    while pending and visited < node_limit and len(evidence) < limit:
        node = pending.pop()
        visited += 1
        if skip_scope is not None and skip_scope(node):
            continue
        if node.type in {"function_declaration", "method_declaration", "function_item", "function_definition",
                         "method_definition", "arrow_function", "function_expression", "constructor_declaration"}:
            name = node.child_by_field_name("name")
            if name is None and node.parent is not None and node.parent.type == "variable_declarator":
                name = node.parent.child_by_field_name("name")
            if name is None and language == "cpp":
                declarator = node.child_by_field_name("declarator")
                if declarator is not None:
                    name = declarator.child_by_field_name("declarator")
            body = node.child_by_field_name("body")
            if name is not None and body is not None:
                body = unwrap(body, "block") if language == "go" else body
                for statement in children(body):
                    guard = unwrap(statement, "expression_statement")
                    if guard.type not in {"if_statement", "if_expression"}:
                        continue
                    if guard.child_by_field_name("alternative") is not None:
                        continue
                    condition = guard.child_by_field_name("condition")
                    consequence = guard.child_by_field_name("consequence")
                    if consequence is None and language == "php":
                        consequence = guard.child_by_field_name("body")
                    if condition is None or consequence is None:
                        continue
                    consequence = unwrap(consequence, "block") if language == "go" else consequence
                    exits = children(consequence) if consequence.type in {
                        "block", "compound_statement", "statement_block", "statement_list",
                    } else [consequence]
                    # Preserve the existing single-terminal observation. A
                    # multi-statement branch is admitted only for up to three
                    # simple call statements before that same terminal.
                    if not 1 <= len(exits) <= 4 or (
                        len(exits) > 1 and (guard.end_byte - guard.start_byte > 2000
                                            or not all(simple_call(item) for item in exits[:-1]))
                    ):
                        continue
                    terminal = unwrap(exits[-1], "expression_statement")
                    outcome = _node_text(terminal, source_bytes).strip().rstrip(";").strip()
                    if language == "rust":
                        failure = bool(re.match(r"^(?:return\s+Err\s*\(|(?:panic|unreachable)!\s*\()", outcome))
                    elif language == "go":
                        failure = bool(re.match(
                            r"^return\s+(?:nil|false|err)\b|^return\s+(?:errors\.New|fmt\.Errorf)\s*\("
                            r"|^return\s+.+,\s*(?:err\b|(?:errors\.New|fmt\.Errorf)\s*\()", outcome,
                        ))
                    elif language == "cpp":
                        failure = terminal.type == "throw_statement" or outcome in {"return false", "return nullptr"}
                    elif language == "php":
                        failure = terminal.type in {"throw_expression", "throw_statement"} or outcome.lower() in {
                            "return false", "return null",
                        }
                    else:
                        failure = terminal.type == "throw_statement" or outcome in {
                            "return false", "return null", "return undefined",
                        }
                    if not failure:
                        continue
                    function = _node_text(name, source_bytes)
                    expression = _node_text(condition, source_bytes)
                    quote = _node_text(guard, source_bytes)
                    if 0 < len(function) <= 100 and 0 < len(expression) <= 180 and 4 <= len(quote) <= 500:
                        value = (
                            f"In {function}, when reached, condition {expression}: {outcome[:90]}. Verify its domain meaning."
                            if len(exits) == 1 else
                            f"In {function}, condition {expression}: the branch contains "
                            f"{len(exits) - 1} preceding call {'statement' if len(exits) == 2 else 'statements'} "
                            f"followed by {outcome[:90]}. Verify its domain meaning."
                        )
                        evidence.append({"field": "business_rules", "value": value,
                            "line_start": guard.start_point[0] + 1, "quote": quote})
                        if len(evidence) >= limit:
                            break
        pending.extend(reversed(node.named_children))
    return evidence


def _extract_entry_guards(root: Any, source_bytes: bytes, *, limit: int = 4, node_limit: int = 10000,
                          skip_scope: Callable[[Any], bool] | None = None) -> list[dict[str, Any]]:
    """Collect explicit entry guards inside the supervised parser worker."""
    evidence: list[dict[str, Any]] = []
    pending = [root]
    visited = 0
    while pending and visited < node_limit and len(evidence) < limit:
        node = pending.pop()
        visited += 1
        if skip_scope is not None and skip_scope(node):
            continue
        if node.type in {"function_declaration", "method_definition", "arrow_function", "function_expression",
                         "method_declaration", "constructor_declaration"}:
            name = node.child_by_field_name("name")
            if name is None and node.parent is not None and node.parent.type == "variable_declarator":
                name = node.parent.child_by_field_name("name")
            body = node.child_by_field_name("body")
            if name is not None and body is not None and body.type in {"statement_block", "block"}:
                function = _node_text(name, source_bytes)
                for guard in body.named_children:
                    if guard.type == "comment":
                        continue
                    if guard.type != "if_statement" or guard.child_by_field_name("alternative") is not None:
                        break
                    condition = guard.child_by_field_name("condition")
                    consequence = guard.child_by_field_name("consequence")
                    if condition is None or consequence is None:
                        break
                    statements = ([child for child in consequence.named_children if child.type != "comment"]
                                  if consequence.type in {"statement_block", "block"} else [consequence])
                    if len(statements) != 1:
                        break
                    terminal = statements[0]
                    terminal_text = _node_text(terminal, source_bytes).rstrip(";").strip()
                    if terminal.type == "throw_statement":
                        outcome = "throws"
                    elif terminal.type == "return_statement" and terminal_text in {
                        "return false", "return null", "return undefined",
                    }:
                        outcome = terminal_text
                    else:
                        break
                    expression = _node_text(condition, source_bytes)
                    quote = _node_text(guard, source_bytes)
                    if 0 < len(function) <= 100 and 0 < len(expression) <= 180 and 4 <= len(quote) <= 500:
                        evidence.append({"field": "business_rules", "value":
                            f"In {function}, condition {expression}: {outcome}. Verify its domain meaning.",
                            "line_start": guard.start_point[0] + 1,
                            "quote": quote})
                        if len(evidence) >= limit:
                            break
        pending.extend(reversed(node.named_children))
    return evidence


def _first_line_sig(node: Any, lines: list[str]) -> str:
    # Use tuple access for native Points. In tree-sitter 0.26.0 the row/column
    # property getters return borrowed references, corrupting larger row ints.
    start_row = node.start_point[0]
    if 0 <= start_row < len(lines):
        line = lines[start_row].strip()
        # strip trailing open brace
        return re.sub(r"\s*\{?\s*$", "", line)[:120]
    return ""


def _extract_csharp(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    stack: list[str] = []
    curr_namespace = ""

    def visit(node: Any) -> None:
        nonlocal curr_namespace
        ntype = node.type

        if ntype == "using_directive":
            target = ""
            for c in node.children:
                if c.type in ("qualified_name", "identifier"):
                    target = _node_text(c, source_bytes)
                    break
            if not target:
                name_node = node.child_by_field_name("name")
                if name_node:
                    target = _node_text(name_node, source_bytes)
            if target:
                edges.append({
                    "src": "<module>",
                    "dst": target,
                    "kind": "imports",
                    "line": node.start_point[0] + 1,
                })
            return

        if ntype == "namespace_declaration" or ntype == "file_scoped_namespace_declaration":
            ns_name_node = node.child_by_field_name("name")
            if ns_name_node:
                curr_namespace = _node_text(ns_name_node, source_bytes)
            for child in node.children:
                if child.type != "name":
                    visit(child)
            return

        is_type_decl = ntype in (
            "class_declaration", "interface_declaration", "struct_declaration",
            "enum_declaration", "record_declaration",
        )
        if is_type_decl:
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                kind = ntype.replace("_declaration", "")
                container = "/".join(filter(None, [curr_namespace] + stack))
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                # Inheritance
                base_list = next((c for c in node.children if c.type == "base_list"), None)
                if base_list:
                    base_str = _node_text(base_list, source_bytes).lstrip(":").strip()
                    for base_item in base_str.split(","):
                        bname = base_item.strip().split("<")[0].strip()
                        if bname:
                            edges.append({
                                "src": name_path,
                                "dst": bname,
                                "kind": "inherits",
                                "line": node.start_point[0] + 1,
                            })

                syms.append({
                    "name": name,
                    "kind": kind,
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public",
                    "docstring": "",
                })

                stack.append(name)
                for child in node.children:
                    visit(child)
                stack.pop()
                return

        if ntype in ("method_declaration", "constructor_declaration"):
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(filter(None, [curr_namespace] + stack))
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                syms.append({
                    "name": name,
                    "kind": "method" if stack else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public",
                    "docstring": "",
                })
                stack.append(name)
                for child in node.children:
                    visit(child)
                stack.pop()
                return

        if ntype == "property_declaration":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(filter(None, [curr_namespace] + stack))
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                syms.append({
                    "name": name,
                    "kind": "property",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public",
                    "docstring": "",
                })

        if ntype == "invocation_expression":
            fn_node = node.child_by_field_name("function")
            if fn_node:
                fn_text = _node_text(fn_node, source_bytes)
                leaf_name = fn_text.split(".")[-1]
                if leaf_name and leaf_name[0].isalpha():
                    refs.append({
                        "name": leaf_name,
                        "call_target": fn_text,
                        "line": node.start_point[0] + 1,
                        "kind": "call",
                    })
                    curr_scope = "/".join(filter(None, [curr_namespace] + stack)) or "<module>"
                    edges.append({
                        "src": curr_scope,
                        "dst": leaf_name,
                        "kind": "calls",
                        "line": node.start_point[0] + 1,
                    })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges


def _extract_java(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    containers: list[str] = []
    current_function = ""
    current_package = ""
    type_kinds = {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "record_declaration": "record",
    }

    def visit(node: Any) -> None:
        nonlocal current_function, current_package
        ntype = node.type

        if ntype == "package_declaration":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                name_node = next((child for child in node.children
                                  if child.type in {"identifier", "scoped_identifier"}), None)
            current_package = _node_text(name_node, source_bytes) if name_node else ""
            return

        if ntype == "import_declaration":
            import_text = _node_text(node, source_bytes).strip()
            match = re.fullmatch(r"import\s+(?P<static>static\s+)?(?P<target>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*;", import_text)
            if match:
                edges.append({
                    "src": "<module>", "dst": match.group("target"), "kind": "imports",
                    "line": node.start_point[0] + 1, "static": bool(match.group("static")),
                })
            return

        if ntype in type_kinds:
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(containers)
                name_path = f"{container}/{name}" if container else name
                syms.append({
                    "name": name,
                    "kind": type_kinds[ntype],
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "package": current_package,
                    "signature": _first_line_sig(node, lines),
                    "access": "public",
                    "docstring": "",
                })
                containers.append(name)
                for child in node.children:
                    visit(child)
                containers.pop()
                return

        if ntype in ("method_declaration", "constructor_declaration"):
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(containers)
                name_path = f"{container}/{name}" if container else name
                syms.append({
                    "name": name,
                    "kind": "constructor" if ntype == "constructor_declaration" else "method",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "package": current_package,
                    "signature": _first_line_sig(node, lines),
                    "access": "public",
                    "docstring": "",
                })
                previous_function = current_function
                current_function = name_path
                for child in node.children:
                    visit(child)
                current_function = previous_function
                return

        if ntype == "method_invocation":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name and re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                object_node = node.child_by_field_name("object")
                object_text = _node_text(object_node, source_bytes) if object_node else ""
                call_target = f"{object_text}.{name}" if object_text else name
                refs.append({"name": name, "call_target": call_target,
                             "line": node.start_point[0] + 1, "kind": "call"})
                edges.append({
                    "src": current_function or "<module>",
                    "dst": name,
                    "kind": "calls",
                    "line": node.start_point[0] + 1,
                })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges


def _extract_php(root: Any, source_bytes: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    edges: list[dict[str, Any]] = []

    def visit(node: Any) -> None:
        if node.type == "namespace_use_declaration":
            group = next((child for child in node.children if child.type == "namespace_use_group"), None)
            prefix_node = next(
                (child for child in node.children if child.type in {"namespace_name", "qualified_name"}), None
            )
            prefix = _node_text(prefix_node, source_bytes).lstrip("\\") if group and prefix_node else ""
            clauses = group.children if group is not None else node.children
            for clause in clauses:
                if clause.type != "namespace_use_clause":
                    continue
                name_node = next((part for part in clause.children if part.type in {
                    "qualified_name", "namespace_name", "name",
                }), None)
                name = _node_text(name_node, source_bytes).lstrip("\\") if name_node else ""
                if name:
                    edges.append({
                        "src": "<module>", "dst": f"{prefix}\\{name}" if prefix else name,
                        "kind": "imports", "line": node.start_point[0] + 1,
                    })
            return
        for child in node.children:
            visit(child)

    visit(root)
    return [], [], edges


def _cpp_declarator_name(node: Any, source_bytes: bytes) -> str:
    if node.type in ("identifier", "field_identifier", "operator_name"):
        return _node_text(node, source_bytes)
    if node.type == "qualified_identifier":
        name_node = node.child_by_field_name("name")
        return _cpp_declarator_name(name_node, source_bytes) if name_node else _node_text(node, source_bytes).split("::")[-1]
    declarator = node.child_by_field_name("declarator")
    if declarator:
        return _cpp_declarator_name(declarator, source_bytes)
    for child in node.children:
        name = _cpp_declarator_name(child, source_bytes)
        if name:
            return name
    return ""


def _extract_cpp(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    containers: list[str] = []
    class_containers: list[str] = []
    current_function = ""
    container_kinds = {
        "namespace_definition": "namespace",
        "class_specifier": "class",
        "struct_specifier": "struct",
        "enum_specifier": "enum",
    }

    def visit(node: Any) -> None:
        nonlocal current_function
        ntype = node.type

        if ntype in container_kinds:
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "::".join(containers)
                name_path = f"{container}::{name}" if container else name
                syms.append({
                    "name": name,
                    "kind": container_kinds[ntype],
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": _first_line_sig(node, lines),
                    "access": "public",
                    "docstring": "",
                })
                containers.append(name)
                if ntype in ("class_specifier", "struct_specifier"):
                    class_containers.append(name)
                for child in node.children:
                    visit(child)
                if ntype in ("class_specifier", "struct_specifier"):
                    class_containers.pop()
                containers.pop()
                return

        if ntype == "function_definition":
            declarator = node.child_by_field_name("declarator")
            name = _cpp_declarator_name(declarator, source_bytes) if declarator else ""
            if name:
                container = "::".join(containers)
                name_path = f"{container}::{name}" if container else name
                syms.append({
                    "name": name,
                    "kind": "method" if class_containers else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": _first_line_sig(node, lines),
                    "access": "public",
                    "docstring": "",
                })
                previous_function = current_function
                current_function = name_path
                for child in node.children:
                    visit(child)
                current_function = previous_function
                return

        if ntype == "call_expression":
            function_node = node.child_by_field_name("function")
            call_text = _node_text(function_node, source_bytes) if function_node else ""
            name = re.split(r"::|->|\.", call_text)[-1]
            if name and re.fullmatch(r"[A-Za-z_][\w]*", name):
                refs.append({"name": name, "line": node.start_point[0] + 1, "kind": "call"})
                edges.append({
                    "src": current_function or "<module>",
                    "dst": name,
                    "kind": "calls",
                    "line": node.start_point[0] + 1,
                })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges


def _extract_js_ts(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    stack: list[str] = []

    def visit(node: Any) -> None:
        ntype = node.type

        if ntype == "import_statement":
            src_node = node.child_by_field_name("source")
            if src_node:
                raw_src = _node_text(src_node, source_bytes).strip("'\"")
                edges.append({
                    "src": "<module>",
                    "dst": raw_src,
                    "kind": "imports",
                    "line": node.start_point[0] + 1,
                })
            return

        if ntype in ("class_declaration", "interface_declaration", "type_alias_declaration"):
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                kind = "class" if ntype == "class_declaration" else "interface" if ntype == "interface_declaration" else "type"
                container = "/".join(stack)
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                # Inheritance
                heritage = next((c for c in node.children if c.type == "class_heritage"), None)
                if heritage:
                    heritage_str = _node_text(heritage, source_bytes)
                    for clause in re.split(r"\b(?:extends|implements)\b", heritage_str):
                        clause = clause.strip()
                        if clause:
                            for item in clause.split(","):
                                bname = item.strip().split("<")[0].strip()
                                if bname and bname[0].isalpha():
                                    edges.append({
                                        "src": name_path,
                                        "dst": bname,
                                        "kind": "inherits",
                                        "line": node.start_point[0] + 1,
                                    })

                syms.append({
                    "name": name,
                    "kind": kind,
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public",
                    "docstring": "",
                })

                stack.append(name)
                for child in node.children:
                    visit(child)
                stack.pop()
                return

        if ntype == "variable_declarator":
            name_node = node.child_by_field_name("name")
            value_node = node.child_by_field_name("value")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name and value_node and value_node.type == "arrow_function":
                container = "/".join(stack)
                name_path = f"{container}/{name}" if container else name
                syms.append({
                    "name": name,
                    "kind": "method" if stack else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": _first_line_sig(node, lines),
                    "access": "public",
                    "docstring": "",
                })
                stack.append(name)
                for child in value_node.children:
                    visit(child)
                stack.pop()
                return

        if ntype in ("function_declaration", "method_definition"):
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(stack)
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                syms.append({
                    "name": name,
                    "kind": "method" if stack else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public",
                    "docstring": "",
                })
                stack.append(name)
                for child in node.children:
                    visit(child)
                stack.pop()
                return

        if ntype == "call_expression":
            fn_node = node.child_by_field_name("function")
            if fn_node:
                fn_text = _node_text(fn_node, source_bytes)
                leaf_name = fn_text.split(".")[-1]
                if leaf_name and leaf_name[0].isalpha():
                    refs.append({
                        "name": leaf_name,
                        "line": node.start_point[0] + 1,
                        "kind": "call",
                    })
                    edges.append({
                        "src": "/".join(stack) or "<module>",
                        "dst": leaf_name,
                        "kind": "calls",
                        "line": node.start_point[0] + 1,
                    })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges


def _extract_python(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    pending: list[tuple[Any, tuple[str, ...]]] = [(root, ())]

    while pending:
        node, scope = pending.pop()
        ntype = node.type

        if ntype in ("import_statement", "import_from_statement"):
            module = ""
            if ntype == "import_from_statement":
                mod_node = node.child_by_field_name("module_name")
                if mod_node:
                    module = _node_text(mod_node, source_bytes)
            targets = {module} if module else set()
            for imported in node.children_by_field_name("name"):
                if imported.type == "aliased_import":
                    imported = imported.child_by_field_name("name")
                if imported is None:
                    continue
                name = _node_text(imported, source_bytes)
                if not name or name == "*":
                    continue
                separator = "" if not module or module.endswith(".") else "."
                targets.add(f"{module}{separator}{name}")
            for dst in sorted(targets):
                edges.append({
                    "src": "<module>",
                    "dst": dst,
                    "kind": "imports",
                    "line": node.start_point[0] + 1,
                })
            continue

        child_scope = scope

        if ntype == "class_definition":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(scope)
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                # Inheritance
                arg_list = next((c for c in node.children if c.type == "argument_list"), None)
                if arg_list:
                    arg_str = _node_text(arg_list, source_bytes).strip("()")
                    for item in arg_str.split(","):
                        bname = item.strip().split("[")[0].strip()
                        if bname and bname[0].isalpha():
                            edges.append({
                                "src": name_path,
                                "dst": bname,
                                "kind": "inherits",
                                "line": node.start_point[0] + 1,
                            })

                syms.append({
                    "name": name,
                    "kind": "class",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public" if not name.startswith("_") else "private",
                    "docstring": "",
                })
                child_scope = (*scope, name)

        if ntype == "function_definition":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = "/".join(scope)
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)

                syms.append({
                    "name": name,
                    "kind": "method" if scope else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public" if not name.startswith("_") else "private",
                    "docstring": "",
                })
                child_scope = (*scope, name)

        if ntype == "call":
            fn_node = node.child_by_field_name("function")
            if fn_node:
                fn_text = _node_text(fn_node, source_bytes)
                leaf_name = fn_text.split(".")[-1]
                if leaf_name and leaf_name[0].isalpha():
                    refs.append({
                        "name": leaf_name,
                        "line": node.start_point[0] + 1,
                        "kind": "call",
                    })
                    edges.append({
                        "src": "/".join(scope) or "<module>",
                        "dst": leaf_name,
                        "kind": "calls",
                        "line": node.start_point[0] + 1,
                    })

        pending.extend((child, child_scope) for child in reversed(node.children))

    return syms, refs, edges


def _extract_go(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    curr_pkg = ""
    curr_func = ""

    def visit(node: Any) -> None:
        nonlocal curr_pkg, curr_func
        ntype = node.type

        if ntype == "package_clause":
            for c in node.children:
                if c.type == "package_identifier":
                    curr_pkg = _node_text(c, source_bytes)
            return

        if ntype == "import_declaration":
            for c in node.children:
                if c.type == "import_spec":
                    p_node = c.child_by_field_name("path")
                    if p_node:
                        p_text = _node_text(p_node, source_bytes).strip('"')
                        edges.append({
                            "src": "<module>",
                            "dst": p_text,
                            "kind": "imports",
                            "line": c.start_point[0] + 1,
                        })
            return

        if ntype == "type_declaration":
            for c in node.children:
                if c.type == "type_spec":
                    name_node = c.child_by_field_name("name")
                    type_node = c.child_by_field_name("type")
                    name = _node_text(name_node, source_bytes) if name_node else ""
                    if name:
                        t_type = type_node.type if type_node else ""
                        kind = "struct" if "struct" in t_type else ("interface" if "interface" in t_type else "type")
                        name_path = f"{curr_pkg}/{name}" if curr_pkg else name
                        sig = _first_line_sig(c, lines)
                        syms.append({
                            "name": name,
                            "kind": kind,
                            "line": c.start_point[0] + 1,
                            "end_line": c.end_point[0] + 1,
                            "container": curr_pkg,
                            "name_path": name_path,
                            "signature": sig,
                            "access": "public" if name[0].isupper() else "private",
                            "docstring": "",
                        })
            return

        if ntype == "function_declaration":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                name_path = f"{curr_pkg}/{name}" if curr_pkg else name
                sig = _first_line_sig(node, lines)
                syms.append({
                    "name": name,
                    "kind": "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": curr_pkg,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public" if name[0].isupper() else "private",
                    "docstring": "",
                })
                old_func = curr_func
                curr_func = name_path
                for child in node.children:
                    visit(child)
                curr_func = old_func
                return

        if ntype == "method_declaration":
            name_node = node.child_by_field_name("name")
            recv_node = node.child_by_field_name("receiver")
            name = _node_text(name_node, source_bytes) if name_node else ""
            recv_text = _node_text(recv_node, source_bytes) if recv_node else ""
            recv_clean = re.sub(r"[()*& ]", "", recv_text).split()[-1] if recv_text else ""
            if name:
                container = f"{curr_pkg}/{recv_clean}" if (curr_pkg and recv_clean) else (recv_clean or curr_pkg)
                name_path = f"{container}/{name}" if container else name
                sig = _first_line_sig(node, lines)
                syms.append({
                    "name": name,
                    "kind": "method",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "signature": sig,
                    "access": "public" if name[0].isupper() else "private",
                    "docstring": "",
                })
                old_func = curr_func
                curr_func = name_path
                for child in node.children:
                    visit(child)
                curr_func = old_func
                return

        if ntype == "call_expression":
            fn_node = node.child_by_field_name("function")
            if fn_node:
                fn_text = _node_text(fn_node, source_bytes)
                leaf_name = fn_text.split(".")[-1]
                if leaf_name and leaf_name[0].isalpha():
                    refs.append({
                        "name": leaf_name,
                        "line": node.start_point[0] + 1,
                        "kind": "call",
                    })
                    edges.append({
                        "src": curr_func or "<module>",
                        "dst": leaf_name,
                        "kind": "calls",
                        "line": node.start_point[0] + 1,
                    })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges


def _extract_rust(
    root: Any, lines: list[str], source_bytes: bytes
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    syms: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    curr_impl = ""
    curr_func = ""
    curr_modules: list[str] = []

    def visit(node: Any) -> None:
        nonlocal curr_impl, curr_func
        ntype = node.type

        if ntype == "mod_item":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            body = node.child_by_field_name("body")
            if name and body is not None:
                curr_modules.append(name)
                for child in body.children:
                    visit(child)
                curr_modules.pop()
            return

        if ntype in ("struct_item", "enum_item", "trait_item", "type_item"):
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                kind = "struct" if ntype == "struct_item" else ("enum" if ntype == "enum_item" else ("trait" if ntype == "trait_item" else "type"))
                sig = _first_line_sig(node, lines)
                syms.append({
                    "name": name,
                    "kind": kind,
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": "",
                    "name_path": name,
                    "module_path": "::".join(curr_modules),
                    "signature": sig,
                    "access": "public" if "pub" in sig.split()[:2] else "private",
                    "docstring": "",
                })

        if ntype == "impl_item":
            type_node = node.child_by_field_name("type")
            trait_node = node.child_by_field_name("trait")
            t_name = _node_text(type_node, source_bytes) if type_node else ""
            tr_name = _node_text(trait_node, source_bytes) if trait_node else ""
            if t_name and tr_name:
                edges.append({
                    "src": t_name,
                    "dst": tr_name,
                    "kind": "implements",
                    "line": node.start_point[0] + 1,
                })
            old_impl = curr_impl
            curr_impl = t_name
            for child in node.children:
                visit(child)
            curr_impl = old_impl
            return

        if ntype == "function_item":
            name_node = node.child_by_field_name("name")
            name = _node_text(name_node, source_bytes) if name_node else ""
            if name:
                container = curr_impl
                name_path = f"{container}::{name}" if container else name
                sig = _first_line_sig(node, lines)
                start_row = node.start_point[0]
                attribute_lines: list[str] = []
                for previous in reversed(lines[max(0, start_row - 8):start_row]):
                    stripped = previous.strip()
                    if not stripped or stripped.startswith("//"):
                        continue
                    if stripped.startswith("#["):
                        attribute_lines.append(stripped)
                        continue
                    break
                is_test = any(re.match(r"#\[\s*(?:[A-Za-z_][\w]*::)*test(?:\s*(?:\(|\]))", line)
                              for line in attribute_lines)
                syms.append({
                    "name": name,
                    "kind": "method" if container else "function",
                    "line": node.start_point[0] + 1,
                    "end_line": node.end_point[0] + 1,
                    "container": container,
                    "name_path": name_path,
                    "module_path": "::".join(curr_modules),
                    "is_test": is_test,
                    "signature": sig,
                    "access": "public" if "pub" in sig.split()[:2] else "private",
                    "docstring": "",
                })
                old_func = curr_func
                curr_func = name_path
                for child in node.children:
                    visit(child)
                curr_func = old_func
                return

        if ntype in ("call_expression", "macro_invocation"):
            fn_node = node.child_by_field_name("function") or node.child_by_field_name("macro")
            if fn_node:
                fn_text = _node_text(fn_node, source_bytes)
                leaf_name = fn_text.split("::")[-1].split(".")[-1].rstrip("!")
                if leaf_name and leaf_name[0].isalpha():
                    refs.append({
                        "name": leaf_name,
                        "call_target": fn_text,
                        "line": node.start_point[0] + 1,
                        "kind": "call",
                    })
                    edges.append({
                        "src": curr_func or "<module>",
                        "dst": fn_text.rstrip("!"),
                        "kind": "calls",
                        "line": node.start_point[0] + 1,
                    })

        for child in node.children:
            visit(child)

    visit(root)
    return syms, refs, edges

