# Remaining work — 2026-12-07

## Current checkpoint

Inventory was captured after source commit `5dbaee471745`, with `origin/master` still at `dc22aa361a53`. This update records the verified worktree/stash state and the safe battery draft-card integration. The 12 registered worktrees are listed below: 9 non-root worktrees are clean; `completion-ci-fix` and `runtime-pr18-integration` contain only untracked temporary output. Two previously known paths (`desktop-pr20` and `pr21-budget-lineage`) still exist as empty directories without a Git marker; neither is a registered worktree. No additional worktree or stash was deleted during this update.

The consolidated tree at `4d74069f` contains aggregate-scope restoration and draft protection, accessible names for numeric controls, expanded offline view coverage across locales/themes/layouts, tray-thread error handling and localized lifecycle prompts, and Czech copy for a runtime-unavailable state. The later `535f0b44` commit changes plan status only. No tests, builds, formatter, install, or GUI acceptance were performed in this documentation follow-up; required CI for the consolidated changes remains unverified.

The battery context-limit implementation is already in the baseline. The battery task record was committed with `609d2752` and still describes porting that work; reconcile its stale state through the supported task interface. Do not edit task JSON directly.

## Branch, PR, and worktree inventory

The public [GitHub pull-request page](https://github.com/Harfusha/local-ai-hub/pulls) was refreshed during this inventory and reports 0 open and 28 closed PRs. `gh pr list` and `gh run list` still fail without host authentication, so individual PR state and exact-SHA checks are not authenticated. The last authenticated REST snapshot listed PRs #1, #4–#9, #11–#26 except #27, and #28 as merged; #2, #3, #10, and #27 as closed unmerged; and #10/#27 at zero commits ahead. PRs #2/#3 are divergent historical snapshots (269/283 ahead, 5,139 behind; compare API capped at 250 commits). Preserve #2/#3 and review any current behavior by exact path; do not merge either wholesale.

At source commit `5dbaee471745`, the local repository had 60 local refs and 7 remote refs. All 7 remote refs were behind master by ancestry; the local master was one commit ahead of `origin/master`. Five local refs remain non-ancestral: `archived/codex/pr10-preserve-history-fde90376`, `archived/codex/pr9-v4-completion`, `archived/codex/preserve-original-history-20261201`, `codex/adaptive-local-ai-hub`, and `codex/master-bounded-deadline-coldstart`; their dispositions are below. Individual PR status is still based on the last authenticated snapshot. No refs or worktrees were removed.

| Registered worktree | Branch / HEAD | Current state vs master |
| --- | --- | --- |
| `C:\Users\Adam\.local-ai-hub` | `master` / `5dbaee471745` | Backlog doc modified for this checkpoint. |
| `checkout-id-probe-7dcaa` | detached / `1942b8b174a6` | Clean; its reranker fixture initialization is already present in master. |
| `completion-ci-fix` | `codex/ci-completion-qualification-fix` / `aeafbb4eeb60` | Only untracked `.pytest-tmp/`; preserved. |
| `desktop-history-fed5-bench` | `codex/desktop-history-fed5-bench` / `bb2744e6db9e` | Clean; all worktree commits are in master. |
| `desktop-master-polish` | detached / `b4d6ea50d2ed` | Clean; its commits are in master. |
| `macos-setup-7dcaa` | detached / `95ee333cbc66` | Clean; its subprocess-mock isolation changes are already present in master. |
| `pr21-batch-fixture-fix` | `codex/pr21-batch-fixture-postmerge` / `284af54f445e` | Clean; its fixture behavior is already present in master. |
| `pr9-v4-publish` | `codex/pr9-v4-clean-publish` / `2ba9fd4f0ee2` | Clean; no unique commit content beyond master. |
| `pr9-v4-snapshot` | `codex/pr9-v4-snapshot` / `07c626fada23` | Clean; no unique commit content beyond master. |
| `runtime-capability-review` | `codex/pr17-on-desktop-combined` / `b3984cd1032c` | Clean; no unique commit content beyond master. |
| `runtime-combined-candidate` | `codex/package-verify-f082922` / `f082922d0436` | Clean; no unique commit content beyond master. |
| `runtime-pr18-integration` | `codex/response-budget-output` / `b2668faceeaf` | Only untracked `.tmp-test-profile/` and `.tmp-test/`; preserved. |

The two detached fixture commits above are not ancestors of master, but their actual fixture changes are already present in the current master tree, so no cherry-pick is needed. The two empty unregistered directories are not Git worktrees and were left untouched.

| Local ref | Observed delta | Disposition |
| --- | --- | --- |
| `codex/master-bounded-deadline-coldstart` | 2 branch commits; four-file diff | Current master has the timeout behavior and named regression tests. No cherry-pick needed. |
| `codex/adaptive-local-ai-hub` | 1 branch commit; nine-file battery overlay | Current master contains battery sensing, scheduler/context limits, preprocessor pause ownership, and platform fixtures. No overlay cherry-pick needed. |
| `archived/codex/preserve-original-history-20261201` | 75 branch commits; 485-file diff | Old divergent snapshot. Its `7a12f2e9` response-reconciliation patch was intentionally removed by `58e6e54a`; current tests require interrupted rows to remain unknown. Do not merge wholesale or restore that patch. |
| `archived/codex/pr9-v4-completion` | 27 branch commits; 237-file diff | PR #9 is merged, but the archived completion snapshot remains divergent. Review only specific missing acceptance behavior. |
| `archived/codex/pr10-preserve-history-fde90376` | 48 branch commits; 544-file diff | PR #10 is closed and its native-desktop snapshot is stale. Review only specific missing acceptance behavior. |

`codex/desktop-history-fed5-bench` and its three commits are integrated through merge `05f9ed68`; its synthetic benchmark code matches master, and its historical timing note is retained. Documentation run `47887392855` and CI run `47887393405` were for `609d2752`; they do not validate the current code tree. At the last exact-head check for `4d74069f`, Documentation was in progress and CI was pending; inspect current workflows before claiming validation.

## Preserved stashes and worktree overlays

- `stash@{0}` (`643a60c3018e1070393f31de7042f357b264fdf3`, WIP `a509c040`) remains preserved: 4 paths, 65 insertions/42 deletions. It changes `repo_agent_state.py` (snapshot once), `repo_knowledge.py` (combine Git identity probes), `repo_plan/storage.py` (one branch/HEAD probe plus explicit unborn-branch handling), and adds a one-subprocess checkout test. Snapshot-once is already in master. The identity-probe changes are superseded by the shared stricter checkout-generation resolver; the old test is not a drop-in replacement for current checkout fencing. No stash data was dropped.
- `stash@{1}` (`c8f09da9cb91d697072cf1a7eff6f7ec37b5b8d2`, WIP `e2c7f9db`) remains preserved: 3 paths, 85 insertions/82 deletions. It contains an older `/api/repair-priorities` HTTP implementation and docs in `http_server.py`/`HTTP_API.md`, plus a generated-policy clarification in `generator.py`. Current `http_admin.py` and `HTTP_API.md` contain the newer route contract; the useful generator clarification is in master at `873845da`. Neither stash was applied or dropped.
- Local battery overlay `codex/adaptive-local-ai-hub` still points at `9d3259c7`. Its telemetry, scheduler and battery policy are already in master. The requested draft-card behavior is integrated at `5dbaee471745` as a qualified, budgeted pass after the durable claim. Draft output stays `llm_draft`, source-checked, and explicitly unverified in the primary prompt. Other battery-branch changes that remove epistemic labels or present generated project cards as facts remain excluded; the branch remains preserved.
- Preserve the remaining dirty worktree output: `completion-ci-fix/.pytest-tmp/`, and `runtime-pr18-integration/.tmp-test-profile/` plus `.tmp-test/`. They are untracked temporary outputs; do not commit or delete them. The old `desktop-pr20` checkout is no longer registered and its directory is empty.

## Open work and acceptance

1. **Validate the exact consolidated revision.** After test/build authorization, run formatting checks, the focused desktop tests, and the complete native Rust suite. Resolve every failure on that exact SHA. In particular, rerun the expanded offline destination/accessibility test; an earlier revision reported unnamed Semaphores spin controls before the current labelled controls were added. Attach fresh results to the exact candidate.
2. **Exercise the actual desktop.** On supported Windows, Linux, and macOS hosts, cover every destination in compact and standard windows, English and Czech, light and dark themes, and loaded, empty, offline, stale, and error states. Verify keyboard-only navigation, native dialogs, screen-reader/AccessKit names, focus/restore, tray actions, single-instance behavior, draft protection, and project switching. Headless rendering alone does not close this item.
3. **Close the reported Windows discovery failure.** Recheck the previously observed case where the original desktop could not locate the Hub installation while the Hub HTTP endpoint returned 200; an instance launched with an explicit root and its virtual-environment Python worked. Verify default discovery, choose-folder/retry guidance, technical details, and duplicate-error suppression on the installed candidate.
4. **Prove dashboard workflow parity with real data.** Finish the current source crosswalk in `DESKTOP_PARITY.md`: Home must distinguish canonical repositories from worktrees and show useful project priority without raw endpoint names; Projects must handle registered, missing, duplicate, degraded, and unavailable roots; Tasks, Knowledge, Models, Requests, Activity, Coordination, Transfers, Settings, and Diagnostics need their real empty/loading/error paths and keyboard workflows. Recheck every historical dashboard action against its current native/API contract.
5. **Run live Hub, GPU, and model acceptance.** With explicit runtime authorization, verify actual installed models, load/inference/unload, GPU admission and recovery, Laya routing/evaluation, and the tray/desktop bridge against the real Hub. Synthetic tests and configuration do not prove hardware or model behavior. Keep the existing Hub/data freeze until the owner releases it.
6. **Finish selective PR #2/#3 review.** The last authenticated PR snapshot reported no open PRs; current PR status is unverified. The two closed, divergent historical snapshots still need a targeted check for any current runtime-recovery or dashboard behavior that is neither present nor intentionally retired. Preserve their refs and worktrees; never merge either snapshot wholesale.
7. **Complete package and upgrade acceptance.** Verify clean install, upgrade, interrupted-update recovery/rollback, offline migration with disposable data, launchers, and ownership-safe uninstall on supported platforms. The signed Windows Setup.exe, checksum/SBOM, and required Windows/macOS signing or notarization evidence remain release-owner gates; source builds are not a signed release.
8. **Reconcile durable task state.** The canonical planner remains authoritative. Update its revision and receipts through the supported planner/Agent OS interface after the final documentation and source revisions are known; do not hand-edit plan/task JSON to make it appear complete.
9. **Close exact-revision CI and acceptance records.** Inspect required CI and documentation checks for the final pushed SHA after this inventory update, attach only fresh exact-SHA receipts, and keep every unrun or host-dependent item marked unverified. Do not equate merge, a green subset, or a button's presence with completion.
10. **Refresh the draft-card regression contract.** `tests/test_preprocess_draft_cascade.py` still asserts that no draft call occurs. Update that assertion to cover the qualified post-claim draft, source-grounding, and `llm_draft` label, then run its focused check when tests are authorized.

## Not verified at this checkpoint

No tests, builds, formatter, installer runs, live Hub actions, Hub restart, physical GPU/model/Laya runs, or current native GUI journeys were performed during this integration, per user instruction. Exact-head CI and authenticated individual PR details remain unverified. The draft-card source change was reviewed statically; its existing no-draft assertion is now stale and is listed above. The detailed historical controls and platform acceptance matrix remain in [Desktop parity](DESKTOP_PARITY.md) and [the completion plan](FINAL_COMPLETION_PLAN.md); dated evidence in those files must be revalidated against the final revision.
