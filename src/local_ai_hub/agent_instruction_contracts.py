"""Lightweight shared agent instruction text; no runtime or capability probes."""

HUB_FIRST_ROUTING = (
    "For each needed operation, use the matching advertised, enabled, available and authorized Hub action first. "
    "Prefer indexed/deterministic evidence; reuse sufficient fresh results. No unrelated calls, duplicates or mandatory model/check rituals. "
    "Use permitted cheap actions in gaming, preprocessing and eco/power-saving modes. "
    "Use authorized native tools for inherently native, absent, or known disabled or unavailable before dispatch routes. "
    "After a Hub call, native fallback requires explicit `terminal=true` and `retryable=false`, except a bounded native read after read-only transport failure or an explicit mode rejection with `operation_not_started=true` and `outcome_unknown=false`; never bypass authorization or repeat an unresolved mutation. "
    "Treat the Hub as a shared service. Do not stop or restart it to recover from a single inference timeout or transport error. Use start only when confirmed stopped, and coordinate necessary restarts with the owner of any active installation or maintenance work."
)
