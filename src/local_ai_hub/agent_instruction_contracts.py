"""Lightweight shared agent instruction text; no runtime or capability probes."""

from collections.abc import Iterable

# Assist is supplied-text work, not a workflow or arbitrary prompt. Keep the
# visible schema, generated instructions and validation repairs on one recipe.
ASSIST_PURPOSE_HINT = (
    "Lowercase purpose label, 2..64 ASCII characters: start with a-z; then "
    "only a-z, digits, underscore, dot or hyphen (e.g. incident_summary). "
    "It is not a qualification key or task instructions."
)
ASSIST_ARGUMENT_RECIPE = (
    'assist is synchronous; omit delivery. Example: local_ai_task(action="assist", '
    'task_kind="summarize", purpose="incident_summary", text="..."). '
    "Purpose is a 2..64-character lowercase label: start a-z, then a-z/digits/_.- (no spaces); not a prompt. "
    "For classify provide 2..12 unique labels; for extract provide 1..8 typed fields; "
    "for summarize omit labels and fields."
)

HUB_NATIVE_BEFORE_CALL = (
    "Use authorized native tools directly for ordinary bounded source edits in your assigned write scope "
    "unless an explicit user or project instruction requires Hub. If the live schema has no action for an operation, "
    "or a route is inherently native, disabled, known unavailable or nonessential, use the authorized native tool directly; "
    "do not call Hub just to obtain a failure. If a Hub action is explicitly required but unavailable, report the mismatch "
    "and stop only that operation."
)

HUB_POST_CALL_FALLBACK = (
    "After a failed Hub read, use bounded authorized native reads after a positively read-only transport failure, "
    "explicit `terminal=true` and `retryable=false`, or proven no dispatch. "
    "After a failed Hub mutation, native write fallback requires trusted evidence for that exact request: "
    "`request_not_sent=true` or `operation_not_started=true` proving no dispatch; "
    "`terminal=true`, `retryable=false` and `mutation_applied=false` proving terminal nonmutation; "
    "or authoritative resolution proving no effect and no pending dispatch. "
    "Timeout, file absence and bare HTTP status are not proof. For conflicting evidence, `outcome_unknown=true` "
    "or `in_progress=true`, do independent work without repeating the mutation until resolved. "
    "Never bypass an explicit denial, authorization, ownership, a required Hub action or cancellation."
)

HUB_FIRST_ROUTING = (
    "For each needed operation, use the matching advertised, enabled, available and authorized Hub action first, except the direct-native cases below. "
    "Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. "
    "Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. "
    f"{HUB_NATIVE_BEFORE_CALL} "
    f"{HUB_POST_CALL_FALLBACK} "
    "Treat the Hub as a shared service. Do not stop or restart it to recover from a single inference timeout or transport error. Use start only when confirmed stopped, and coordinate necessary restarts with the owner of any active installation or maintenance work."
)


def business_logic_discovery_hint(repo_actions: Iterable[str]) -> str:
    """Describe only the business-logic commands exposed by the active repo tool."""
    actions = set(repo_actions)
    hints = []
    if "knowledge_query" in actions:
        hints.append(
            ' Business logic: `local_ai_repo` action `knowledge_query`, authorized absolute root:'
            ' query="business logic" (overview, limit=8), query="business logic search <term>" (drafts; 2–120 characters),'
            ' query="business logic source page 0" (sources), query="business logic records page 0" (declarations/reviewed records),'
            ' or query="business logic php calls" (explicit static source references).'
            ' Follow returned next_query/restart_query only as needed. Check coverage, source freshness and review provenance;'
            ' drafts and matching source citations are not runtime verification.'
        )
    if "preprocess_status" in actions:
        hints.append(
            ' For recorded business-source publication and synthesis progress of one project, use'
            ' `preprocess_status` with its authorized absolute root (ordinary scoped status).'
            ' business_logic_progress is cached card metadata, not a fresh source check; all-project status does not measure it.'
        )
    if "preprocess_business_logic_refresh" in actions:
        hints.append(
            ' Use `preprocess_business_logic_refresh` with the project root only for an explicitly requested, authorized refresh.'
            ' Queued is not complete; do not auto-refresh or poll.'
        )
    return "".join(hints)
