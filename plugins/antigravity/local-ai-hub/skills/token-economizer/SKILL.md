---
name: token-economizer
description: Reduce repetitive agent context and tool output while preserving verification, source citations and critical details.
---

# Token Economizer

## Quick start

- Trigger: Reduce repeated context for a large evidence request.
- Skip: Self-contained questions.
- Example: `local_ai_repo(action="search", root="/repo", query="parse_config", limit=1)`
- Expected: At most one matching result with its evidence identity.
- On failure: Fetch a missing bounded slice; if search is unavailable, use an authorized bounded read.

## Procedure

1. State the concrete task and current constraints. For already tracked work,
   check its repository revision, acceptance criteria and last checkpoint; do
   not create formal tracking for routine solo work.
2. Use a targeted search for file names and symbols before opening entire files.
   Prefer a bounded source slice with a line range and stable root identity to
   dumping a whole repository or huge command logs.
3. Reuse fresh, commit-matched RAG evidence. If its revision, file hash,
   provenance or freshness is unknown, inspect the actual source rather than
   silently trusting a summary.
4. For work already tracked in an Agent OS task, retain decisions, errors,
   failing tests, tool arguments and exact next steps in its checkpoint. For
   routine solo work, keep a concise local note only when useful; do not create
   a task or checkpoint just to save context. Avoid repeating unaffected
   diagnostics in each subsequent conversation.
5. For code edits, quote only the context needed for a precise patch. Inspect
   affected APIs and run focused checks when they answer a concrete question.
6. Collapse successful repetitive output into a count and reference. Preserve
   complete failure details when needed for diagnosis, including file names,
   relevant traces, and reproducible commands.
7. Do not omit security checks, critical warnings, uncertainty, exact citations,
   or evidence needed to prove acceptance in order to reduce token use.
8. If current data differs from stored evidence, invalidate the stored summary
   and redo the relevant verification.

## Use only needed context

Use matching advertised Hub search and bounded source slices first when they answer the task.
Use authorized native reads only when the matching route is unavailable or inherently native.
Read wider context or the full file when needed to understand behavior. Keep
relevant evidence, errors, uncertainty, and validation details; token use is a
constraint to manage, not a task outcome to optimize.

## Integration with Local AI Hub

Use only actions exposed by the live schema.
- Locate paths first, then request exact source with provenance.
- Check freshness before using semantic results.
- For tracked work, checkpoint when useful. Record verification receipts for formal acceptance; do not write
  canonical Git task/receipt records or disposable database projections directly.

Do not claim that a task or test passed based on cached narrative alone.
Do not enable an autonomous workflow or download a model without permission.
