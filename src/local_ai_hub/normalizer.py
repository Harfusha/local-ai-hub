from __future__ import annotations

from collections.abc import Iterable
import math
import re
import unicodedata

BOUNDARY_PUNCTUATION_CHARS = " \t\r\n-_.,:;!?¿¡'\"`~^/\\|#*+=()[]{}<>"

def _trim_boundary_punctuation(text: str) -> str:
    start = 0
    end = len(text)
    while start < end and text[start] in BOUNDARY_PUNCTUATION_CHARS:
        start += 1
    while end > start and text[end - 1] in BOUNDARY_PUNCTUATION_CHARS:
        end -= 1
    return text[start:end]

# Universal tag extractor for <think>, <thought>, <reasoning>, <scratchpad>, <plan>, <reflection>, etc.
GENERIC_TAG_NAMES = "think|thought|reasoning|scratchpad|plan|reflection|inner_monologue"
GENERIC_TAG_RE = re.compile(
    rf"<(?P<tag>{GENERIC_TAG_NAMES})>(?P<content>.*?)</(?P=tag)>",
    re.DOTALL | re.IGNORECASE,
)
UNCLOSED_TAG_RE = re.compile(
    rf"<(?P<tag>{GENERIC_TAG_NAMES})>(?P<content>.*?)\Z",
    re.DOTALL | re.IGNORECASE,
)
STRUCTURED_TAG_PREFIX_RE = re.compile(
    rf"\A\s*<(?P<tag>{GENERIC_TAG_NAMES})>(?P<content>.*?)</(?P=tag)>\s*",
    re.DOTALL | re.IGNORECASE,
)
STRUCTURED_UNCLOSED_TAG_PREFIX_RE = re.compile(
    rf"\A\s*<(?P<tag>{GENERIC_TAG_NAMES})>(?P<content>.*?)\Z",
    re.DOTALL | re.IGNORECASE,
)
ORPHANED_CLOSE_TAG_RE = re.compile(
    rf"</(?:{GENERIC_TAG_NAMES})>",
    re.IGNORECASE,
)
TRAILING_ORPHANED_CLOSE_TAG_RE = re.compile(
    rf"</(?:{GENERIC_TAG_NAMES})>\s*\Z",
    re.IGNORECASE,
)


# Chat stop tokens emitted by raw LLM runtimes
STOP_TOKENS_RE = re.compile(
    r"(?:<\|im_end\|>|<\|endoftext\|>|<\|im_start\|>|<\|fim_prefix\|>|<\|fim_suffix\|>|<\|fim_middle\|>|</s>|<\|eot_id\|>|<\|end_of_text\|>|(?:\n|\A)\[DONE\](?:\n|\Z))",
    re.IGNORECASE,
)
TRAILING_STOP_TOKENS_RE = re.compile(
    r"(?:<\|im_end\|>|<\|endoftext\|>|<\|im_start\|>|<\|fim_prefix\|>|<\|fim_suffix\|>|<\|fim_middle\|>|</s>|<\|eot_id\|>|<\|end_of_text\|>|(?:\n|\A)\[DONE\](?:\n|\Z))\s*\Z",
    re.IGNORECASE,
)

STRUCTURED_OUTPUT_ROLES = {
    "code", "patch", "diff", "json", "solve", "complete_code", "generate_tests", "scaffold",
}


def _strip_leading_format_chars(text: str) -> str:
    start = 0
    while start < len(text) and unicodedata.category(text[start]) == "Cf":
        start += 1
    return text[start:]


def _mask_fenced_code(text: str) -> tuple[str, dict[str, str], tuple[str, str] | None]:
    """Hide fenced-code bodies from model-token cleanup, then restore them exactly."""
    lines = text.splitlines(keepends=True)
    masked: list[str] = []
    blocks: dict[str, str] = {}
    unclosed_fence: tuple[str, str] | None = None
    index = 0
    line_index = 0
    while line_index < len(lines):
        line = lines[line_index]
        opener = re.match(r"^ {0,3}(?P<marker>`{3,}|~{3,})", line)
        if opener is None or (opener["marker"].startswith("`") and "`" in line[opener.end():]):
            masked.append(line)
            line_index += 1
            continue

        marker = opener.group("marker")
        closing = re.compile(rf"^ {{0,3}}{re.escape(marker[0])}{{{len(marker)},}}[ \t]*$")
        close_index = next(
            (i for i in range(line_index + 1, len(lines)) if closing.fullmatch(lines[i].rstrip("\n"))),
            None,
        )
        token = f"\uE000fenced_code_{index}\uE001"
        while token in text:
            index += 1
            token = f"\uE000fenced_code_{index}\uE001"
        index += 1

        masked.append(line)
        if close_index is None:
            blocks[token] = "".join(lines[line_index + 1 :])
            masked.append(token)
            unclosed_fence = (token, marker)
            line_index = len(lines)
        else:
            blocks[token + "\n"] = "".join(lines[line_index + 1 : close_index])
            masked.extend((token + "\n", lines[close_index]))
            line_index = close_index + 1
    return "".join(masked), blocks, unclosed_fence

# Language-agnostic structural preamble pattern:
# A short introductory line (< 140 chars) ending with a colon or newline directly preceding a code block or list
STRUCTURAL_PREAMBLE_RE = re.compile(
    r"^(?!\*{0,2}SUMMARY\*{0,2}:[ \t]*\n)[^\n`#]{1,140}:[ \t]*\n+(?=(?:```|~~~|[-*+]\s|\d+\.\s))",
    re.DOTALL,
)

# Conversational preamble pattern:
# Openers like "Sure! Here is the fix:", "Certainly, ...", "Okay, here are ...", "Hello! ..."
CONVERSATIONAL_PREAMBLE_RE = re.compile(
    r"^(?:(?:sure|certainly|of course|here is|here are|hello|hi|okay|ok)[^\n]{0,120}(?::|\.|\!)\s*\n+)+(?=(?:```|~~~|[-*+]\s|\d+\.\s|[A-Z0-9_]{2,}:))",
    re.IGNORECASE | re.DOTALL,
)

# Conversational postamble / closing pleasantries pattern:
# Closings like "Hope this helps!", "Let me know if you need any further assistance!", etc.
CONVERSATIONAL_POSTAMBLE_RE = re.compile(
    r"(?:\n+(?:hope (?:this|that) helps[^\n]*|let me know if you (?:need|have)[^\n]*|feel free to ask[^\n]*|if you have any (?:other )?questions[^\n]*))+\Z",
    re.IGNORECASE,
)


def normalize_query(
    query: str,
    *,
    strip_punctuation: bool = True,
    normalize_paths: bool = True,
    normalize_unicode: bool = True,
) -> str:
    """Universal language-agnostic query normalizer.
    
    Operates purely on structural and Unicode properties:
    1. Normalizes Unicode character representation (NFKC) so accents/diacritics and symbols are consistent.
    2. Normalizes path separators from backslashes to forward slashes.
    3. Trims boundary punctuation across all human alphabets and scripts.
    4. Collapses multiple whitespace characters (including non-breaking and CJK spaces).
    """
    if query is None or isinstance(query, bool):
        return ""

    text = str(query).replace("\x00", "").strip()
    if not text:
        return ""

    if normalize_unicode:
        # NFKC canonicalizes equivalent Unicode forms universally
        text = unicodedata.normalize("NFKC", text)

    if normalize_paths:
        text = text.replace("\\", "/")

    if strip_punctuation:
        text = _trim_boundary_punctuation(text).strip()

    # Collapse all unicode whitespace categories
    text = " ".join(text.split())
    return text


def tokenize_query_terms(
    query: str,
    min_len: int = 2,
    max_terms: int = 24,
    custom_stop_words: set[str] | Iterable[str] | None = None,
) -> list[str]:
    """Language-agnostic, code-aware token extractor.
    
    Extracts identifiers and terms using structural casing rules:
    - Splits CamelCase, PascalCase, snake_case, kebab-case, and dot-notation.
    - Preserves the full identifier alongside its component words.
    - Works identically across all programming languages and natural languages.
    """
    if isinstance(min_len, bool) or min_len is None:
        clean_min_len = 2
    else:
        try:
            if isinstance(min_len, float) and (math.isnan(min_len) or math.isinf(min_len)):
                clean_min_len = 2
            else:
                clean_min_len = max(1, int(min_len))
        except (ValueError, TypeError, OverflowError):
            clean_min_len = 2

    if isinstance(max_terms, bool) or max_terms is None:
        clean_max_terms = 24
    else:
        try:
            if isinstance(max_terms, float) and (math.isnan(max_terms) or math.isinf(max_terms)):
                clean_max_terms = 24
            else:
                clean_max_terms = max(1, min(1000, int(max_terms)))
        except (ValueError, TypeError, OverflowError):
            clean_max_terms = 24

    clean = normalize_query(query, strip_punctuation=True, normalize_paths=False)
    raw_tokens = re.findall(r"[\w$@.:/-]{2,}", clean, re.UNICODE)
    
    if custom_stop_words is None or isinstance(custom_stop_words, bool) or not isinstance(custom_stop_words, Iterable):
        stop: set[str] = set()
    else:
        stop = {str(w).strip().lower() for w in custom_stop_words}

    terms: list[str] = []
    seen: set[str] = set()

    def add(t: str) -> None:
        t_clean = t.strip("._-:/@$")
        if len(t_clean) >= clean_min_len:
            low = t_clean.lower()
            if low not in stop and low not in seen:
                seen.add(low)
                terms.append(t_clean)

    for token in raw_tokens:
        add(token)
        # Structural delimiter split (snake_case, kebab-case, paths, namespaces)
        if any(c in token for c in ("_", "-", ".", ":", "/", "\\", "@", "$")):
            for part in re.split(r"[\_\-.:/\\@$]+", token):
                add(part)
        
        # Structural case transition split (camelCase / PascalCase)
        # Only run the ASCII CamelCase splitter when an actual case boundary
        # exists. Otherwise it splits Unicode sentence words at accented chars
        # (for example ``přes`` into ``p`` and ``řes``).
        has_camel_boundary = re.search(r"[a-z0-9][A-Z]|[A-Z]{2,}[A-Z][a-z]", token) is not None
        if has_camel_boundary:
            sub_tokens = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?=[A-Z][a-z0-9]|\b)|[\w]+", token, re.UNICODE)
            if len(sub_tokens) > 1:
                for st in sub_tokens:
                    add(st)
        if len(terms) >= clean_max_terms:
            break

    return terms[:clean_max_terms]


def postprocess_model_output(
    text: str,
    *,
    role: str = "general",
    strip_preamble: bool = True,
    repair_fences: bool = True,
) -> tuple[str, str | None]:
    """Universal language-agnostic postprocessor for LLM outputs.
    
    1. Extracts and isolates <think>, <thought>, <reasoning>, <scratchpad> blocks into `thinking`.
    2. Strips raw runtime stop tokens (<|im_end|>, etc.).
    3. Structurally strips non-code introductory preambles for technical roles.
    4. Automatically balances and closes unclosed Markdown code blocks.
    5. Normalizes line endings to clean \n.
    """
    if not text:
        return "", None

    role_lower = str(role or "general").lower()
    preserve_structured_payload = role_lower in STRUCTURED_OUTPUT_ROLES
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    raw, fenced_code, unclosed_fence = _mask_fenced_code(_strip_leading_format_chars(raw))
    
    # 1. Extract generic thinking tags regardless of model architecture
    thinking_parts: list[str] = []
    if preserve_structured_payload:
        while match := STRUCTURED_TAG_PREFIX_RE.match(raw):
            content = match.group("content").strip()
            if content:
                thinking_parts.append(content)
            raw = raw[match.end() :]
        cleaned = raw.strip()
    else:
        for match in GENERIC_TAG_RE.finditer(raw):
            content = match.group("content").strip()
            if content:
                thinking_parts.append(content)

        cleaned = GENERIC_TAG_RE.sub("", raw).strip()

    # Handle unclosed thinking tags (e.g. truncated output / stream interruption)
    unclosed_match = (
        STRUCTURED_UNCLOSED_TAG_PREFIX_RE.match(cleaned)
        if preserve_structured_payload
        else UNCLOSED_TAG_RE.search(cleaned)
    )
    if unclosed_match:
        content = unclosed_match.group("content").strip()
        if content:
            thinking_parts.append(content)
        cleaned = cleaned[:unclosed_match.start()].strip()

    # Strip orphaned closing tags
    if preserve_structured_payload:
        cleaned = TRAILING_ORPHANED_CLOSE_TAG_RE.sub("", cleaned).rstrip()
    else:
        cleaned = ORPHANED_CLOSE_TAG_RE.sub("", cleaned).strip()

    thinking: str | None = "\n\n".join(thinking_parts) if thinking_parts else None

    # Some runtimes prepend BOM/zero-width format characters. They are invisible
<<<<<<< HEAD
    # in the operator UI but can break strict response-header validators.
=======
    # in clients but can break strict response-header validators.
>>>>>>> origin/feat/verified-execution-engine
    cleaned = _strip_leading_format_chars(cleaned)

    # 2. Preserve stop-token-shaped payloads in structured content; strip only a trailing runtime marker.
    if preserve_structured_payload:
        cleaned = TRAILING_STOP_TOKENS_RE.sub("", cleaned).rstrip()
    else:
        cleaned = STOP_TOKENS_RE.sub("", cleaned).strip()

    # 3. Structural and conversational preamble/postamble removal for technical roles
    is_technical_role = (
        role_lower in {"code", "review", "patch", "critic", "second-opinion", "fast", "smart", "drafter", "explorer", "reasoning", "general"}
        or "qwen-" in role_lower
        or "profile" in role_lower
    )
    if strip_preamble and is_technical_role:
        cleaned = CONVERSATIONAL_PREAMBLE_RE.sub("", cleaned).strip()
        cleaned = STRUCTURAL_PREAMBLE_RE.sub("", cleaned).strip()
        cleaned = CONVERSATIONAL_POSTAMBLE_RE.sub("", cleaned).strip()

    # 4. Deduplicate excessive consecutive newlines outside code bodies.
    if role_lower != "json":
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    closing_fence = ""
    if repair_fences and role_lower != "json" and unclosed_fence is not None:
        token, marker = unclosed_fence
        if token in cleaned:
            closing_fence = marker
    for placeholder, code in fenced_code.items():
        cleaned = cleaned.replace(placeholder, code)
        if thinking is not None:
            thinking = thinking.replace(placeholder, code)

    # 5. Close the last block with its original delimiter and keep body whitespace.
    if closing_fence:
        cleaned += ("" if cleaned.endswith("\n") else "\n") + closing_fence

    return cleaned, thinking


def postprocess_patch(diff_text: str) -> str:
    """Ensure clean unified diff headers and valid line endings."""
    if not diff_text or isinstance(diff_text, bool) or not isinstance(diff_text, str):
        return ""
    lines = str(diff_text).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").splitlines()
    start_idx = -1
    for i, line in enumerate(lines):
        if line.startswith(("diff --git", "--- ", "+++ ", "@@ ")):
            start_idx = i
            break
    if start_idx == -1:
        start_idx = 0
    cleaned_lines = lines[start_idx:]
    while cleaned_lines:
        last = cleaned_lines[-1]
        if last.startswith(("diff ", "index ", "--- ", "+++ ", "@@", " ", "+", "-", "\\")) or last == "":
            break
        cleaned_lines.pop()
    if not cleaned_lines:
        return ""
    return "\n".join(cleaned_lines).rstrip() + "\n"
