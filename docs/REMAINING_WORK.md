# Remaining work — 2026-12-07

## Current checkpoint

This checkpoint was prepared from local `master` at `f5ec8e58ec4bb5473313d862ceb1b7af73247065`; `origin/master` pointed to the same revision before consolidation. The master worktree contained desktop, plan, and audit changes. The separate `desktop-pr20` worktree was detached at `8abe0dc64852debcfabb8c136ac401a0fb3bc206` with a dirty `desktop/src/records.rs`. Its degraded/unavailable state change is already present in this master baseline, so it is duplicate work and must not be cherry-picked over newer source.

The current source diff adds aggregate-scope restoration and draft protection, accessible names for numeric controls, expanded offline view coverage across locales/themes/layouts, tray-thread error handling and localized lifecycle prompts, and Czech copy for a runtime-unavailable state. Source review and whitespace checks are not runtime or test receipts. Prior agent-reported focused results target earlier revisions and do not prove this candidate.

The battery context-limit implementation is already in the baseline commit. The untracked battery task checkpoint still says to port that work; reconcile that stale task state through the supported task interface. Keep task records and plan state intact until the owner confirms the supported synchronization path.

## Branch and PR inventory after code push

GitHub REST was checked after pushing `609d2752`: there are 0 open PRs and 28 total. PRs #1, #4–#9, #11–#26 except #27, and #28 are merged. PRs #2, #3, #10, and #27 are closed unmerged. PR #10 and #27 heads have zero commits ahead of current master. PR #2 and #3 are old divergent snapshots (269 and 283 commits ahead, 5,139 behind; the compare API returned at most 250 commits), so do not merge them wholesale. Review still-relevant runtime-recovery or dashboard behavior by exact path before closing those two dispositions.

Four non-master remote branches were listed; each is behind current master with zero commits ahead. Six local refs are not ancestors of master:

| Local ref | Observed delta | Disposition |
| --- | --- | --- |
| `codex/master-bounded-deadline-coldstart` | 2 branch commits; four-file diff | Current master has the timeout behavior and named regression tests. No cherry-pick needed. |
| `codex/desktop-history-fed5-bench` | 3 branch commits; two-file diff | Current source has the benchmark symbol and docs have the recorded timing. The duplicate timing section was removed in the follow-up cleanup. |
| `codex/adaptive-local-ai-hub` | 1 branch commit; nine-file battery overlay | Current master contains battery sensing, scheduler/context limits, preprocessor pause ownership, and platform fixtures. No overlay cherry-pick needed. |
| `archived/codex/preserve-original-history-20261201` | 75 branch commits; 485-file diff | Old divergent snapshot. Its `7a12f2e9` response-reconciliation patch was intentionally removed by `58e6e54a`; current tests require interrupted rows to remain unknown. Do not merge wholesale or restore that patch. |
| `archived/codex/pr9-v4-completion` | 27 branch commits; 237-file diff | PR #9 is merged, but the archived completion snapshot remains divergent. Review only specific missing acceptance behavior. |
| `archived/codex/pr10-preserve-history-fde90376` | 48 branch commits; 544-file diff | PR #10 is closed and its native-desktop snapshot is stale. Review only specific missing acceptance behavior. |

The remote master matched local master at code commit `609d2752f76091b71a1b9ae2dc5cf11d768e3981`. Its Documentation run `47887392855` was in progress and CI run `47887393405` was pending when queried. The documentation-only follow-up changes the exact SHA; check workflows again for that final SHA.

## Open work and acceptance

1. **Validate the exact consolidated revision.** After test/build authorization, run formatting checks, the focused desktop tests, and the complete native Rust suite. Resolve every failure on that exact SHA. In particular, rerun the expanded offline destination/accessibility test; an earlier revision reported unnamed Semaphores spin controls before the current labelled controls were added. Attach fresh results to the exact candidate.
2. **Exercise the actual desktop.** On supported Windows, Linux, and macOS hosts, cover every destination in compact and standard windows, English and Czech, light and dark themes, and loaded, empty, offline, stale, and error states. Verify keyboard-only navigation, native dialogs, screen-reader/AccessKit names, focus/restore, tray actions, single-instance behavior, draft protection, and project switching. Headless rendering alone does not close this item.
3. **Close the reported Windows discovery failure.** Recheck the previously observed case where the original desktop could not locate the Hub installation while the Hub HTTP endpoint returned 200; an instance launched with an explicit root and its virtual-environment Python worked. Verify default discovery, choose-folder/retry guidance, technical details, and duplicate-error suppression on the installed candidate.
4. **Prove dashboard workflow parity with real data.** Finish the current source crosswalk in `DESKTOP_PARITY.md`: Home must distinguish canonical repositories from worktrees and show useful project priority without raw endpoint names; Projects must handle registered, missing, duplicate, degraded, and unavailable roots; Tasks, Knowledge, Models, Requests, Activity, Coordination, Transfers, Settings, and Diagnostics need their real empty/loading/error paths and keyboard workflows. Recheck every historical dashboard action against its current native/API contract.
5. **Run live Hub, GPU, and model acceptance.** With explicit runtime authorization, verify actual installed models, load/inference/unload, GPU admission and recovery, Laya routing/evaluation, and the tray/desktop bridge against the real Hub. Synthetic tests and configuration do not prove hardware or model behavior. Keep the existing Hub/data freeze until the owner releases it.
6. **Finish selective PR #2/#3 review.** Current open PRs are empty; remote branches are all behind master. The two closed, divergent historical snapshots still need a targeted check for any current runtime-recovery or dashboard behavior that is neither present nor intentionally retired. Preserve their refs and worktrees; never merge either snapshot wholesale.
7. **Complete package and upgrade acceptance.** Verify clean install, upgrade, interrupted-update recovery/rollback, offline migration with disposable data, launchers, and ownership-safe uninstall on supported platforms. The signed Windows Setup.exe, checksum/SBOM, and required Windows/macOS signing or notarization evidence remain release-owner gates; source builds are not a signed release.
8. **Reconcile durable task state.** The canonical planner remains authoritative. Update its revision and receipts through the supported planner/Agent OS interface after the final documentation and source revisions are known; do not hand-edit plan/task JSON to make it appear complete.
9. **Close exact-revision CI and acceptance records.** For the final pushed SHA, inspect required CI and documentation checks, attach only fresh exact-SHA receipts, and keep every unrun or host-dependent item marked unverified. Do not equate merge, a green subset, or a button's presence with completion.

## Not verified at this checkpoint

No tests, builds, installer runs, live Hub actions, physical GPU/model/Laya runs, or current native GUI journeys were performed for this candidate. PR/branch inventory is refreshed above; final exact-SHA CI remains outstanding. The detailed historical controls and platform acceptance matrix remain in [Desktop parity](DESKTOP_PARITY.md) and [the completion plan](FINAL_COMPLETION_PLAN.md); dated evidence in those files must be revalidated against the final revision.
