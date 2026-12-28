"""Lightweight shared agent instruction text; no runtime or capability probes."""

from collections.abc import Iterable

HUB_POST_CALL_FALLBACK = (
    "After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`; never bypass authorization or repeat an unresolved mutation."
)

HUB_FIRST_ROUTING = (
    "For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. "
    "Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. "
    "Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. "
    "Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. "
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
