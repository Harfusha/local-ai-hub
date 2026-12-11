# Git Change Intelligence completion execution map

This map links the design to the authoritative Local AI Hub task plan. It carries
no independent task status or acceptance decisions. Current user steering
supersedes publication instructions embedded in the dated design: work only on
the existing `master` checkout, create no branches, worktrees, stashes or PRs,
and use only targeted tests with the normal cache.

- Design: [`2026-11-27-git-change-intelligence-commit-orchestration.md`](../specs/2026-11-27-git-change-intelligence-commit-orchestration.md)
- Authoritative plan: `.local-ai-hub/plans/plan_7022c137eeae.plan.json`
- Scope: all 28 sections of the design, including the no-legacy rule and its single update-migration exception.

## Execution gates

1. Audit every requirement against current source, tests, CI history and platform contracts; record source-backed findings in `docs/GIT_CHANGE_INTELLIGENCE.md`.
2. Implement verified gaps in the existing canonical Hub architecture. Keep ordinary runtime on the new contracts; retain old-format conversion only inside the one-time update migration.
3. Validate each affected slice with targeted cached tests. Track current-head CI, performance checks, local deterministic evaluations and required platform acceptance separately; mark unavailable evidence `NOT_VERIFIED` with its cause.
4. Commit and push only an exact reviewed safe fast-forward to the existing `master`. Do not create or update a PR. Install and verify the resulting local candidate after required build and CI gates pass.

The Hub plan owns task status, blockers, dependencies and completion evidence. This document is only the stable specification-to-execution link required by project traceability.
