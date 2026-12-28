"""Parse the public commands for browsing generated business logic."""

import re

_SEARCH = re.compile(
    r"(?:business logic search|hledat obchodní logiku|hledat obchodni logiku) (.{2,120})", re.IGNORECASE,
)
_PAGE = re.compile(
    r"(?:business logic source page|stránka zdrojů obchodní logiky|stranka zdroju obchodni logiky) "
    r"([0-9]{1,8})(?: ([a-f0-9]{64}))?",
    re.IGNORECASE,
)
_DRAFT_PAGE = re.compile(
    r"(?:business logic draft page|stránka návrhu obchodní logiky|stranka navrhu obchodni logiky) "
    r"([0-9]{1,8})(?: ([a-f0-9]{64}))?",
    re.IGNORECASE,
)
_SCENARIO_LINKS = re.compile(
    r"(?:business logic scenario links|vazby scénářů obchodní logiky|vazby scenaru obchodni logiky) "
    r"([0-9]{1,8}) ([0-9]{1,8}) ([0-9]{1,8})(?: ([a-f0-9]{64}))?", re.IGNORECASE,
)
_SOURCE_CLAIMS = re.compile(
    r"(?:business logic source claims|nároky zdroje obchodní logiky|naroky zdroje obchodni logiky) "
    r"([0-9]{1,8}) ([0-9]{1,8}) ([a-f0-9]{64}) ([a-f0-9]{64})", re.IGNORECASE,
)
_SEARCH_PAGE = re.compile(
    r"(?:business logic search page|stránka hledání obchodní logiky|stranka hledani obchodni logiky) "
    r"([0-9]{1,8}) ([a-f0-9]{64}) (.{2,120})", re.IGNORECASE,
)
_SQL_GRAPH = re.compile(
    r"(?:business logic sql graph|SQL graf obchodní logiky|SQL graf obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_PYTHON_GRAPH = re.compile(
    r"(?:business logic python calls|Python volání obchodní logiky|Python volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_JAVASCRIPT_GRAPH = re.compile(
    r"(?:business logic javascript calls|JavaScript volání obchodní logiky|JavaScript volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_CSHARP_GRAPH = re.compile(
    r"(?:business logic csharp calls|C# volání obchodní logiky|C# volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_RUST_GRAPH = re.compile(
    r"(?:business logic rust calls|Rust volání obchodní logiky|Rust volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_PHP_GRAPH = re.compile(
    r"(?:business logic php calls|PHP volání obchodní logiky|PHP volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)
_GO_GRAPH = re.compile(
    r"(?:business logic go calls|Go volání obchodní logiky|Go volani obchodni logiky)"
    r"(?: page ([0-9]{1,8}) ([a-f0-9]{64}))?", re.IGNORECASE,
)


def business_logic_command(query: str) -> tuple[str, object] | None:
    """Return the same command identity for English and Czech requests."""
    query = query.strip()
    if match := _PHP_GRAPH.fullmatch(query):
        return "php_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _GO_GRAPH.fullmatch(query):
        return "go_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _RUST_GRAPH.fullmatch(query):
        return "rust_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _CSHARP_GRAPH.fullmatch(query):
        return "csharp_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _JAVASCRIPT_GRAPH.fullmatch(query):
        return "javascript_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _PYTHON_GRAPH.fullmatch(query):
        return "python_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _SQL_GRAPH.fullmatch(query):
        return "sql_graph", (int(match.group(1) or 0), (match.group(2) or "").lower() or None)
    if match := _SEARCH_PAGE.fullmatch(query):
        offset, revision, terms = match.groups()
        return "search_page", (int(offset), revision.lower(), terms)
    if match := _SOURCE_CLAIMS.fullmatch(query):
        page, offset, catalog, draft = match.groups()
        return "source_claims", (int(page), int(offset), catalog.lower(), draft.lower())
    if match := _SCENARIO_LINKS.fullmatch(query):
        page, batch, offset, revision = match.groups()
        return "scenario_links", (int(page), int(batch), int(offset), revision.lower() if revision else None)
    if match := _DRAFT_PAGE.fullmatch(query):
        revision = match.group(2)
        if revision is None:
            raise ValueError("Invalid business logic draft page: revision is required")
        return "draft_page", (int(match.group(1)), revision.lower())
    if match := _SEARCH.fullmatch(query):
        return "search", match.group(1).strip()
    if match := _PAGE.fullmatch(query):
        page = int(match.group(1))
        revision = match.group(2)
        if page and revision is None:
            raise ValueError("A source catalog revision is required after the first page")
        return "page", (page, revision)
    return None
