from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import __version__
from .budget import estimate_tokens
from .cache import SQLiteCache, TieredCache, _completed_cache_result, stable_hash
from .normalizer import tokenize_query_terms
from .model_retirement import is_retired_model_on_host
from .model_policy import explicit_relevance_model


def _safe_int(val: Any, default: int, min_val: int | None = None, max_val: int | None = None) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        res = int(val)
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _safe_float(val: Any, default: float, min_val: float | None = None, max_val: float | None = None) -> float:
    if isinstance(val, bool) or val is None:
        return default
    try:
        res = float(val)
        if not math.isfinite(res):
            return default
    except (ValueError, TypeError, OverflowError):
        return default
    if min_val is not None and res < min_val:
        return min_val
    if max_val is not None and res > max_val:
        return max_val
    return res


def _strict_bool(val: Any, default: bool) -> bool:
    return val if type(val) is bool else default


class LosslessTokenRouter:
    """Route oversized text/file context into exact raw line slices.

    The local model is allowed to choose line coordinates, but never to rewrite the
    evidence. If parsing/model inference fails, a deterministic lexical router is
    used. This mirrors the useful separation from token-router: cheap local triage,
    original evidence for the stronger agent.
    """

    def __init__(self, config: dict[str, Any], services: Any):
        config = config if isinstance(config, dict) else {}
        self.config = config
        self.services = services
        cfg = config.get("lossless_router", {}) if isinstance(config.get("lossless_router"), dict) else {}
        self.enabled = _strict_bool(cfg.get("enabled", True), False)
        self.max_ranges = _safe_int(cfg.get("max_ranges"), 8, min_val=1)
        self.context_lines = _safe_int(cfg.get("context_lines"), 4, min_val=0)
        self.max_output_tokens = _safe_int(cfg.get("selector_output_tokens"), 450, min_val=128)
        self.local_threshold_tokens = _safe_int(cfg.get("threshold_tokens"), 1400, min_val=256)
        self.deterministic_skip_score = _safe_float(cfg.get("deterministic_skip_score"), 4.5, min_val=0.0)
        self.deterministic_skip_min_terms = _safe_int(cfg.get("deterministic_skip_min_terms"), 1, min_val=1)
        self.max_scan_lines = _safe_int(cfg.get("max_scan_lines"), 12000, min_val=200)
        self.max_selector_chars = _safe_int(cfg.get("max_selector_chars"), 100000, min_val=8000)
        self.max_output_lines = _safe_int(cfg.get("max_output_lines"), 140, min_val=20)
        from .state_paths import configured_state_dir

        state_dir = configured_state_dir(config)
        ttl = _safe_int(cfg.get("ttl_seconds"), 604800, min_val=0)
        max_entries = _safe_int(cfg.get("max_entries"), 10000, min_val=1)
        l1_entries = _safe_int(cfg.get("l1_entries"), 256, min_val=1)
        l1_ttl = _safe_int(cfg.get("l1_ttl_seconds"), 1800, min_val=0)
        self.cache = TieredCache(
            SQLiteCache(state_dir / "cache.sqlite", "lossless-router", ttl, max_entries),
            l1_entries, l1_ttl,
        )
        self.hits = 0
        self.misses = 0
        self.fallbacks = 0

    def is_enabled(self) -> bool:
        return bool(self.enabled)

    def cache_clear(self) -> None:
        self.cache.clear()

    @staticmethod
    def _terms(query: str) -> list[str]:
        if not isinstance(query, str) or not query.strip():
            return []
        return [t.lower() for t in tokenize_query_terms(query, min_len=2, max_terms=24)]

    @staticmethod
    def _infer_mode(text: str, path: str | None) -> str:
        if not isinstance(text, str):
            text = ""
        suffix = ""
        if path and isinstance(path, str) and "\x00" not in path:
            try:
                suffix = Path(path).suffix.lower()
            except Exception:
                suffix = ""
        lower = text[:12000].lower()
        if suffix in {".log", ".out"} or any(x in lower for x in ("traceback", "stack trace", "fatal:", "exception:", "error:")):
            return "error_log"
        if path and isinstance(path, str) and Path(path).name.lower() in {"agents.md", "claude.md", "gemini.md", "instructions.md"}:
            return "agent_context"
        return "heavy_code"

    def _deterministic_ranges(self, lines: list[str], query: str, mode: str) -> list[tuple[int, int, float]]:
        terms = self._terms(query)
        scored: list[tuple[float, int]] = []
        if len(lines) <= self.max_scan_lines:
            scan_positions = range(len(lines))
        else:
            # Preserve a small header sample while always including newest log data.
            head = max(1, self.max_scan_lines // 4)
            tail = self.max_scan_lines - head
            scan_positions = [*range(head), *range(len(lines) - tail, len(lines))]
        for position in scan_positions:
            idx = position + 1
            line = lines[position]
            lower = line.lower()
            score = sum(3.0 if re.search(rf"\b{re.escape(t)}\b", lower) else 1.0 for t in terms if t in lower)
            if mode == "error_log":
                if any(x in lower for x in ("error", "fatal", "exception", "traceback", "failed", "timeout", "panic", "segfault")):
                    score += 2.5
                # Recent log evidence gets a gentle boost.
                score += 0.5 * (idx / max(1, len(lines)))
            elif mode == "agent_context":
                if line.lstrip().startswith("#") or any(x in lower for x in ("must", "never", "required", "security", "test", "workflow", "tool", "do not")):
                    score += 1.8
            else:
                if any(x in lower for x in ("todo", "fixme", "raise ", "assert ", "throw ", "except ", "catch ", "unsafe", "lock", "transaction")):
                    score += 1.2
                if re.match(r"^\s*(class|def|function|func|fn|interface|type|public|private|protected)\b", lower):
                    score += 0.5
            if score:
                scored.append((score, idx))
        if not scored:
            # Preserve a tiny beginning/end sample rather than inventing relevance.
            n = len(lines)
            ranges = [(1, min(n, 20), 0.0)]
            if n > 40:
                ranges.append((max(1, n - 19), n, 0.0))
            return ranges[: self.max_ranges]
        scored.sort(key=lambda x: (-x[0], x[1]))
        ranges: list[tuple[int, int, float]] = []
        for score, line_no in scored:
            start = max(1, line_no - self.context_lines)
            end = min(len(lines), line_no + self.context_lines)
            if any(not (end < a - 2 or start > b + 2) for a, b, _ in ranges):
                continue
            ranges.append((start, end, score))
            if len(ranges) >= self.max_ranges:
                break
        ordered = sorted(ranges, key=lambda x: x[0])
        bounded: list[tuple[int, int, float]] = []
        used = 0
        # In log mode keep stronger/newer ranges when the cloud-visible line cap is hit.
        candidates = sorted(ordered, key=lambda r: (r[2], r[1]), reverse=True) if mode == "error_log" else sorted(ordered, key=lambda r: r[2], reverse=True)
        for item in candidates:
            span = item[1] - item[0] + 1
            if used + span > self.max_output_lines:
                continue
            bounded.append(item); used += span
        return sorted(bounded or ordered[:1], key=lambda x: x[0])

    @staticmethod
    def _parse_ranges(text: str, max_line: int, max_ranges: int, context_lines: int) -> list[tuple[int, int, float]]:
        # Accept only a JSON object/array with integer start/end coordinates.
        match = re.search(r"(?:```json\s*)?(\{.*\}|\[.*\])(?:\s*```)?", text, flags=re.S)
        if not match:
            return []
        try:
            obj = json.loads(match.group(1))
        except Exception:
            return []
        items = obj.get("ranges", []) if isinstance(obj, dict) else obj
        out: list[tuple[int, int, float]] = []
        if not isinstance(items, list):
            return []
        for item in items:
            if not isinstance(item, dict):
                continue
            start_raw = item.get("start")
            end_raw = item.get("end")
            if isinstance(start_raw, bool) or isinstance(end_raw, bool):
                continue
            try:
                start = max(1, min(max_line, int(start_raw)))
                end = max(start, min(max_line, int(end_raw)))
            except Exception:
                continue
            start = max(1, start - context_lines)
            end = min(max_line, end + context_lines)
            # Older minimal model outputs sometimes omit confidence while
            # providing valid line coordinates. Admit only that omission with
            # an explicitly neutral score; explicit null remains invalid.
            raw_score = item.get("score", 0.5)
            if raw_score is None:
                continue
            elif isinstance(raw_score, bool):
                continue
            else:
                try:
                    score_val = float(raw_score)
                except (ValueError, TypeError, OverflowError):
                    continue
                if not math.isfinite(score_val) or not 0.0 <= score_val <= 1.0:
                    continue
            out.append((start, end, score_val))
            if len(out) >= max_ranges:
                break
        return out

    @classmethod
    def _normalize_ranges(
        cls,
        ranges: list[tuple[int, int, float]],
        max_output_lines: int,
        max_line: int,
    ) -> list[tuple[int, int, float]]:
        if not ranges:
            return []
        valid: list[tuple[int, int, float]] = []
        for start, end, score in ranges:
            s = max(1, min(max_line, int(start)))
            e = max(s, min(max_line, int(end)))
            valid.append((s, e, float(score)))

        valid.sort(key=lambda r: (r[0], r[1]))

        merged: list[tuple[int, int, float]] = []
        for s, e, score in valid:
            if not merged:
                merged.append((s, e, score))
            else:
                last_s, last_e, last_score = merged[-1]
                if s <= last_e + 1:
                    merged[-1] = (last_s, max(last_e, e), max(last_score, score))
                else:
                    merged.append((s, e, score))

        by_score = sorted(merged, key=lambda r: r[2], reverse=True)
        selected: list[tuple[int, int, float]] = []
        lines_used = 0
        for s, e, score in by_score:
            span = e - s + 1
            if lines_used + span <= max_output_lines:
                selected.append((s, e, score))
                lines_used += span
            elif lines_used < max_output_lines:
                remaining = max_output_lines - lines_used
                if remaining > 0:
                    selected.append((s, s + remaining - 1, score))
                    lines_used += remaining
                break

        return sorted(selected, key=lambda r: r[0])

    @staticmethod
    def _render(lines: list[str], ranges: list[tuple[int, int, float]], path: str | None = None) -> tuple[str, list[dict[str, Any]]]:
        pieces: list[str] = []
        evidence: list[dict[str, Any]] = []
        total_lines = len(lines)
        if total_lines == 0:
            return "", []
        for start, end, score in ranges:
            safe_start = max(1, min(total_lines, start))
            safe_end = max(safe_start, min(total_lines, end))
            raw = "\n".join(f"{i}: {lines[i - 1]}" for i in range(safe_start, safe_end + 1))
            header = f"--- {path or 'input'}:{safe_start}-{safe_end} ---"
            pieces.append(header + "\n" + raw)
            evidence.append({"path": path or "input", "start_line": safe_start, "end_line": safe_end, "score": round(score, 3), "raw": raw})
        return "\n\n".join(pieces), evidence

    def route_text(
        self, text: str, query: str, *, path: str | None = None, force_local: bool = False
    ) -> dict[str, Any]:
        return self._route_text(text, query, path=path, force_local=force_local)

    def _route_text(
        self, text: str, query: str, *, path: str | None,
        force_local: bool = False, cache_namespace: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(text, str):
            return {"success": False, "context": "", "evidence": [], "routed": False, "estimated_tokens": 0, "error": "text must be a string"}
        if isinstance(query, bool) or not isinstance(query, str):
            query = ""
        if path is not None and (isinstance(path, bool) or not isinstance(path, str) or "\x00" in path):
            path = None
        clean_text = text.replace("\x00", "")
        lines = clean_text.splitlines()
        if not self.enabled or not lines:
            return {"success": True, "context": clean_text, "evidence": [], "routed": False, "estimated_tokens": estimate_tokens(clean_text)}
        mode = self._infer_mode(text, path)
        models = self.config.get("models", {})
        fast_model = explicit_relevance_model(self.config) or (
            (models.get("primary") or models.get("fast_code")) if isinstance(models, dict) else None
        )
        features = self.config.get("features", {})
        models_disabled = isinstance(features, dict) and features.get("local_models") is False
        state_dir = self.config.get("server", {}).get("state_dir")
        mode_blocked = False
        if state_dir is not None:
            from .operational_mode import load_operational_mode, operational_mode_gate_error
            mode_blocked = operational_mode_gate_error(load_operational_mode(state_dir), "route_selector") is not None
        retired = isinstance(fast_model, str) and is_retired_model_on_host(fast_model)
        from .request_budget import current_execution_budget
        budget = current_execution_budget()
        selector_budget = budget is None or (
            budget.snapshot()["usage"]["model_calls"] < budget.limits["max_model_calls"]
            and budget.limits["max_output_tokens"] > 0
        )
        has_selector_model = (not mode_blocked and not models_disabled and not retired and selector_budget
                              and isinstance(fast_model, str) and bool(fast_model.strip()))
        scope = stable_hash({
            "text": stable_hash(text), "query": query, "path": path,
            "cache_namespace": cache_namespace,
            "mode": mode, "model": fast_model, "force_local": force_local, "models_disabled": models_disabled,
            "retired": retired, "mode_blocked": mode_blocked, "selector_budget": selector_budget, "selector_contract": 3,
            "selector_profile": {
                "max_ranges": self.max_ranges,
                "context_lines": self.context_lines,
                "max_output_tokens": self.max_output_tokens,
                "max_output_lines": self.max_output_lines,
                "max_scan_lines": self.max_scan_lines,
                "max_selector_chars": self.max_selector_chars,
                "threshold": self.local_threshold_tokens,
                "skip_score": self.deterministic_skip_score,
                "skip_min_terms": self.deterministic_skip_min_terms,
            },
            "app_version": __version__,
        })
        cached = self.cache.get(scope)
        if isinstance(cached, dict):
            self.hits += 1
            result = dict(cached); result["cache_hit"] = True
            return result
        self.misses += 1

        baseline = self._deterministic_ranges(lines, query, mode)
        ranges = baseline
        local_used = False
        selector_attempted = False
        terms = self._terms(query)
        top_score = max((float(x[2]) for x in baseline), default=0.0)
        deterministic_sufficient = len(terms) >= self.deterministic_skip_min_terms and top_score >= self.deterministic_skip_score
        wants_selector = force_local or (estimate_tokens(text) >= self.local_threshold_tokens and not deterministic_sufficient)
        if wants_selector and has_selector_model:
            # Send a numbered, bounded view to the cheap local selector. For huge input,
            # deterministic candidates are expanded into windows first to keep selector context bounded.
            if len(lines) > self.max_scan_lines or len(text) > self.max_selector_chars:
                candidate_ranges = baseline
                selector_parts = []
                for start, end, _ in candidate_ranges:
                    expand = max(20, self.context_lines * 4)
                    a = max(1, start - expand); b = min(len(lines), end + expand)
                    selector_parts.append("\n".join(f"{i}: {lines[i-1]}" for i in range(a, b + 1)))
                numbered = "\n...\n".join(selector_parts)[: self.max_selector_chars]
            else:
                numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(lines, start=1))[: self.max_selector_chars]
            selector_prompt = (
                "Select only exact line ranges needed to answer TASK. Do not answer the task and do not summarize. "
                f"Return JSON only: {{\"ranges\":[{{\"start\":N,\"end\":N,\"score\":0-1}}]}}; max {self.max_ranges} ranges.\n\n"
                f"TASK:\n{query}\n\nNUMBERED INPUT:\n{numbered}"
            )
            selector_attempted = True
            local = self.services._generate(
                fast_model, selector_prompt,
                "You are a lossless context router. Your sole job is selecting relevant original line coordinates. JSON only.",
                self.max_output_tokens, 0.0, source="lossless-route", priority=7,
                semantic_query="", semantic_context_fingerprint="", internal=True,
            )
            from .client import CURRENT_REQUEST_CANCEL_EVENT
            cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
            if (isinstance(local, dict) and local.get("cancelled") is True) or (cancel_event is not None and cancel_event.is_set()):
                return {"success": False, "cancelled": True, "reason": "cancelled"}
            if isinstance(local, dict) and _completed_cache_result(local):
                parsed = self._parse_ranges(str(local.get("text", "")), len(lines), self.max_ranges, self.context_lines)
                if parsed:
                    ranges = self._normalize_ranges(parsed, self.max_output_lines, len(lines))
                    local_used = True
                else:
                    self.fallbacks += 1
            else:
                self.fallbacks += 1

        ranges = self._normalize_ranges(ranges, self.max_output_lines, len(lines))
        context, evidence = self._render(lines, ranges, path)
        result = {
            "success": True, "context": context, "evidence": evidence, "routed": True, "mode": mode,
            "local_selector_used": local_used, "deterministic_selector_sufficient": deterministic_sufficient, "input_tokens_est": estimate_tokens(text),
            "estimated_tokens": estimate_tokens(context), "reduction_ratio": round(1.0 - min(1.0, len(context) / max(1, len(text))), 5),
            "cache_hit": False,
            **({"degraded": True, "selector_unavailable": "operational_mode_blocked" if mode_blocked else "local_models_disabled" if models_disabled else "model_retired" if retired else "execution_budget_exhausted" if not selector_budget else "model_not_configured"}
               if wants_selector and not has_selector_model else {}),
            **({"degraded": True, "selector_fallback": True} if selector_attempted and not local_used else {}),
        }
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        cancel_event = CURRENT_REQUEST_CANCEL_EVENT.get()
        if cancel_event is not None and cancel_event.is_set():
            return {"success": False, "cancelled": True, "reason": "cancelled"}
        if not selector_attempted or local_used:
            self.cache.set(scope, result)
        return result

    def route_file(
        self, root: str, path: str, query: str, *, force_local: bool = False
    ) -> dict[str, Any]:
        if not isinstance(root, str) or not isinstance(path, str) or not path or "\x00" in root or "\x00" in path:
            return {"success": False, "error": "invalid root or path", "status_code": 400}
        try:
            repo = Path(root).resolve()
            candidate = (repo / path).resolve()
        except (OSError, RuntimeError, ValueError):
            return {"success": False, "error": "invalid root or path", "status_code": 400}
        try:
            candidate.relative_to(repo)
        except ValueError:
            return {"success": False, "error": "path escapes root", "status_code": 403}
        if not candidate.is_file():
            return {"success": False, "error": f"file not found: {path}", "status_code": 404}
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        relative = str(candidate.relative_to(repo)).replace("\\", "/")
        return self._route_text(
            text, query, path=relative, force_local=force_local,
            cache_namespace=str(repo),
        )

    def stats(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "hits": self.hits, "misses": self.misses, "fallbacks": self.fallbacks, "cache": self.cache.stats()}


LICENSE_RE = re.compile(
    r"^\s*(?://|#|/\*|\*)\s*.*?(?:copyright|license|all rights reserved|spdx-license-identifier|mit license|apache license|mozilla public license|author:).*?(?:\r?\n|$)",
    re.IGNORECASE | re.MULTILINE,
)
AUTOGEN_RE = re.compile(
    r"^\s*(?://|#|/\*|\*)\s*.*?(?:auto-generated|autogenerated|generated by|do not edit|code generated).*?(?:\r?\n|$)",
    re.IGNORECASE | re.MULTILINE,
)

def strip_boilerplate(text: str) -> str:
    """Strip license headers, copyright notices and autogenerated headers from the beginning of a source file."""
    if not text or len(text) < 40:
        return text
    head = text[:2000]
    tail = text[2000:]
    cleaned_head = AUTOGEN_RE.sub("", head)
    cleaned_head = LICENSE_RE.sub("", cleaned_head)
    cleaned_head = cleaned_head.lstrip()
    return cleaned_head + tail


BANNER_COMMENT_RE = re.compile(
    r"^\s*(?://|#|/\*)\s*[-=~*#]{5,}\s*(?:\*/)?\s*$",
    re.MULTILINE,
)
MULTI_NEWLINE_RE = re.compile(r"\n{3,}")

def compact_whitespace(text: str) -> str:
    """Strip banner comments and compress multi-line blank gaps to save prompt tokens."""
    if not text:
        return ""
    cleaned = BANNER_COMMENT_RE.sub("", text)
    cleaned = MULTI_NEWLINE_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def shrink_signatures(text: str, language: str = "csharp") -> str:
    """Replace method/function bodies with concise summaries for reference context."""
    if not text:
        return text
    
    lang = language.lower()
    if lang in ("csharp", "cs", "ts", "typescript", "js", "javascript", "java", "cpp", "c"):
        out: list[str] = []
        i = 0
        n = len(text)
        while i < n:
            if text[i] == '{':
                start = i
                depth = 1
                j = i + 1
                in_str: str | None = None
                in_line_comment = False
                in_block_comment = False
                while j < n and depth > 0:
                    ch = text[j]
                    if in_line_comment:
                        if ch == '\n':
                            in_line_comment = False
                        j += 1
                        continue
                    if in_block_comment:
                        if ch == '*' and j + 1 < n and text[j + 1] == '/':
                            in_block_comment = False
                            j += 2
                            continue
                        j += 1
                        continue
                    if in_str:
                        if ch == '\\' and j + 1 < n:
                            j += 2
                            continue
                        if ch == in_str:
                            in_str = None
                        j += 1
                        continue
                    if ch == '/' and j + 1 < n:
                        next_ch = text[j + 1]
                        if next_ch == '/':
                            in_line_comment = True
                            j += 2
                            continue
                        if next_ch == '*':
                            in_block_comment = True
                            j += 2
                            continue
                    if ch in ('"', "'", '`'):
                        in_str = ch
                    elif ch == '{':
                        depth += 1
                    elif ch == '}':
                        depth -= 1
                    j += 1
                if depth == 0 and (j - start) > 100:
                    body = text[start:j]
                    if "class " not in body and "namespace " not in body and "interface " not in body:
                        out.append("{\n    /* ... implementation ... */\n  }")
                        i = j
                        continue
            out.append(text[i])
            i += 1
        return "".join(out)
    
    if lang in ("py", "python"):
        lines = text.splitlines(keepends=True)
        out_lines: list[str] = []
        idx = 0
        num_lines = len(lines)
        def_re = re.compile(r"^([ \t]*)def\s+[A-Za-z0-9_]+\s*\([^)]*\)\s*(?:->\s*[^:]+)?:\s*$")
        while idx < num_lines:
            line = lines[idx]
            m = def_re.match(line.rstrip("\r\n"))
            if m:
                base_indent = len(m.group(1).expandtabs(4))
                out_lines.append(line)
                idx += 1
                body_lines: list[str] = []
                while idx < num_lines:
                    next_line = lines[idx]
                    stripped = next_line.strip()
                    if not stripped:
                        body_lines.append(next_line)
                        idx += 1
                        continue
                    line_indent = len(next_line[: len(next_line) - len(next_line.lstrip())].expandtabs(4))
                    if line_indent > base_indent:
                        body_lines.append(next_line)
                        idx += 1
                    else:
                        break
                content_count = sum(1 for b in body_lines if b.strip())
                if content_count >= 3:
                    indent_str = m.group(1) + "    "
                    out_lines.append(f"{indent_str}...\n")
                    trailing_blanks: list[str] = []
                    while body_lines and not body_lines[-1].strip():
                        trailing_blanks.append(body_lines.pop())
                    out_lines.extend(reversed(trailing_blanks))
                else:
                    out_lines.extend(body_lines)
                continue
            out_lines.append(line)
            idx += 1
        return "".join(out_lines)
        
    return text


BINARY_ASSET_EXTENSIONS = {
    ".dll", ".exe", ".so", ".dylib", ".bin", ".fbx", ".obj", ".blend", ".max", ".3ds",
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".tga", ".psd", ".tif", ".tiff",
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".mp4", ".mov", ".avi", ".webm",
    ".asset", ".prefab", ".mat", ".unity", ".meta", ".anim", ".controller", ".mask",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".pdf", ".ttf", ".otf", ".woff", ".woff2",
}

def is_binary_or_asset_file(path_or_name: str) -> bool:
    """Return True if the target path is a non-code binary, multimedia, or serialized engine asset."""
    suffix = Path(path_or_name).suffix.lower()
    return suffix in BINARY_ASSET_EXTENSIONS

def asset_metadata_card(path: str, size_bytes: int = 0) -> str:
    """Return a token-efficient 1-line metadata card for assets instead of dumping raw/binary content."""
    p = Path(path)
    ext = p.suffix.lower()
    size_kb = size_bytes // 1024 if size_bytes > 0 else 0
    return f"/* [Binary/Asset Shield] {p.name} ({ext}, {size_kb} KB) — content omitted to conserve prompt tokens. */"

def prune_symbol_context(code: str, keep_symbols: list[str], language: str = "csharp") -> str:
    """Extract only classes/functions relevant to keep_symbols, pruning other top-level blocks."""
    if not code or not keep_symbols:
        return code
    
    clean_keep = {s.lower() for s in keep_symbols if s}
    lang = language.lower()
    
    if lang in ("csharp", "cs", "java", "ts", "typescript", "cpp"):
        def _filter_class(m: re.Match[str]) -> str:
            cls_name = m.group(1)
            body = m.group(0)
            if cls_name.lower() in clean_keep or any(k in cls_name.lower() for k in clean_keep):
                return body
            return f"class {cls_name} {{ /* [Context Pruned: unused in query] */ }}"
            
        pattern = re.compile(r"\bclass\s+([A-Za-z0-9_]+)[^{]*\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", re.DOTALL)
        return pattern.sub(_filter_class, code)
        
    return code
