# Local AI Hub completion steering — 2026-12-11

## Scope

Finish all still-valid implementation and acceptance work referenced by the
canonical Local AI Hub plan, linked plans, specifications, audits, handoffs,
and the current completion roadmap. Preserve completed evidence and unique
source work. Reconcile stale and overlapping plans through the supported plan
API; do not create a competing task board.

Work only in the existing `C:\Users\Adam\.local-ai-hub` checkout on `master`.
Do not create branches, worktrees, stashes, or pull requests. The primary agent
owns shared files, review, integration, commits, and publication. GPT-6 Luna
subagents may implement independent bounded scopes with one writer per file.

Run only targeted tests with normal pytest caching and resource-aware worker
limits. Do not run a local full suite. Keep acceptance thresholds and
fail-closed behavior intact; never claim an unverified result.

Commit verified source changes on `master`. Because the existing unpublished
history contains generated or downloaded blobs, do not push that history as
is. Prepare a clean source candidate over current `origin/master` in this same
checkout, verify all approved source changes and the exact tree, and preserve
an independently recoverable local reference to the original history before
redirecting `master`. Publish only with an ordinary fast-forward push; never
bypass hooks or force-push.

Install and configure the published commit. Preserve user data and a rollback
path. Restart Hub or clients when needed for acceptance. Verify the running
version, Hub/backend, MCP from a real client, available model functions,
scheduled workflows, and native desktop behavior: close to tray, restore the
same process, minimize, and explicit exit.

## Acceptance

1. Every still-valid planned item is verified, or has an explicit `NOT_VERIFIED`
   state with evidence, impact, owner, and a concrete resolution condition.
2. All source changes remain on the existing `master` checkout. Targeted cached
   tests cover changed behavior; no local full suite is run.
3. Current candidate CI passes on the exact published commit, or each remaining
   CI failure has a precise, independently verified blocker.
4. The clean candidate preserves approved source changes, excludes generated
   and downloaded artifacts, has a recoverable original-history reference, and
   publishes by normal fast-forward only.
5. The published version is installed and configured. Live runtime, MCP,
   model, workflow, and native desktop acceptance are recorded against that
   candidate, including data-preserving rollback evidence.

## Superseded steering

This 2026-12-11 user instruction supersedes older restrictions in linked plans
that prohibited merge/publication, Hub/client restart, or live client
acceptance. It does not authorize inventing factual evidence, weakening
quality/provenance checks, or treating an unavailable external dependency as
verified. Continue independent work and report exact blockers.
