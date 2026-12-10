# Remaining work — current checkpoint 2026-12-10

## Current checkpoint (2026-12-10)

Repository: `C:\Users\Adam\.local-ai-hub`, local branch `master` at `5576f3d745f4ab108f7787615cca384a52d2e68d`; published `origin/master` is `3229e43e457d9baf4d8fecdd3b312bc934fc42a2`. The local branch is 81 commits ahead by ancestry because local-only archive merge commits preserve old branch histories. Do not push local `master`: its ancestry contains downloaded WinApp CLI EXE/PDB/ZIP artifacts from `ae16ad0b`. The source tree at `3229e43e` is published. Active plan `plan_764751f56a60`, task `task_pr9_complete`, remains in progress; preserve plan/task state through the supported Agent OS interface and do not edit task JSON directly.

The working tree also contains a modified `docs/REMAINING_WORK.md` checkpoint, modified generated report `docs/agent-surface-audit.json`, untracked `.local-ai-hub/agent-os/memory/`, and these untracked task records. Preserve private Agent OS/runtime state and the generated report outside Git; reconcile task state through Agent OS because stored statuses/checkpoints can be stale:

| Task record | Stored state | Unfinished work / next action |
| --- | --- | --- |
| `task_2ff8e54f800e` | planned | Add a focused regression for `models.allow_hf_downloads` propagation in trained preprocessing Ollama provisioning, then fix only if it fails. |
| `task_58073f449590` | planned | Review project switching (toolbar and Ctrl/Cmd+L), root accuracy, draft/navigation guards, error-state freshness, and affected docs. Its checkpoint is empty. |
| `task_current_app_errors_preprocessing_20261209` | active | Resolve reported app/API errors and preprocessing state; retrieval qualification is blocked until an operator confirms the corpus is held out. Then run its bounded BGE benchmark/reviewer flow and verify live pages against server routes. |
| `task_current_errors_20261209_attempt2` | planned | Classify root-scoped endpoint failures against current runtime evidence and fix confirmed preprocessing defects without damaging the existing vector index or bypassing semantic qualification. Its checkpoint is empty. |
| `task_model_compare_mimo_qwen_20261210` | planned | Reconcile stale checkpoint: it says model pulls and paired MiMo 9B vs Qwen3-VL 4B / Qwen3.5 9B benchmarks are pending, but current session evidence reports those comparisons completed and MiMo routed. Record exact receipts/status through Agent OS; do not repeat pulls or benchmarks until current installed tags and receipts are checked. |

The current session also reports that MiMo-V2.6-Distill-Qwen 9B Q4 is configured in default profiles and the current installation. The live API readback previously showed MiMo on reasoning, general, heavy-code, and vision routes after a supervisor restart. Confirm/reconcile this against current exact config and runtime evidence before treating the rollout as fully accepted. Commit `3229e43e` raised bounded-work exploration allowance. Focused validation passed: native release build `cargo build --manifest-path desktop/Cargo.toml --release --locked`; `tests/test_bounded_tool_qualification.py` (35 passed); and the targeted operational-log, desktop-observability, daemon, swarm-pagination, and resource-backpressure set (436 passed, 1 POSIX FIFO test skipped). A separate 97-file pytest run was interrupted at 98% after failures appeared; it produced no final summary and is not a pass. Do not equate configuration or an API readback with quality/performance acceptance.

### Carry-over acceptance work (last recorded 2026-12-07; revalidate before calling it open)

The following items were explicitly unfinished or unverified in the historical checkpoint below. Their live status is unknown; inspect current evidence and close only what remains:

1. Validate the exact consolidated revision with required formatting, focused desktop tests, and native Rust suite; attach fresh exact-revision CI/test evidence.
2. Exercise the installed desktop on supported Windows, Linux, and macOS across destinations, locales, themes, window sizes, empty/offline/stale/error states, keyboard and screen-reader access, tray, single-instance, draft protection, and project switching.
3. Recheck the reported Windows Hub discovery failure, default discovery and retry guidance, diagnostics, and duplicate-error suppression on the installed candidate.
4. Finish the real-data dashboard parity crosswalk in `DESKTOP_PARITY.md`, including project/task/knowledge/model/request/activity/coordination/transfer/settings/diagnostics loading and error flows, keyboard paths, and current API contracts.
5. With runtime authorization, verify installed models, load/inference/unload, GPU admission/recovery, Laya routing/evaluation, and tray/desktop bridge on real hardware. Respect the Hub/data freeze until its owner releases it.
6. Selectively review historical PR #2/#3 for behavior absent from current runtime or intentionally retired. Preserve refs/worktrees; never wholesale merge these divergent snapshots.
7. Verify clean install, upgrade, interrupted-update recovery/rollback, offline migration with disposable data, launchers, and ownership-safe uninstall on supported platforms; release signing/notarization and signed Windows artifacts remain release-owner evidence.
8. Reconcile durable task/plan status and receipts through supported Agent OS/planner actions after the final source revision is known.
9. Inspect required CI and documentation checks for the final pushed SHA and attach only fresh exact-SHA receipts.
10. Refresh `tests/test_preprocess_draft_cascade.py` regression expectations for qualified post-claim drafting, source grounding, and the `llm_draft` label; run its focused check when validation is authorized.

No installer runs, runtime probes, model pulls, or GPU work were performed for this checkpoint. The local-only archive merge commits were not pushed because they would publish the historical downloaded binary artifacts; no open PRs were found, and both linked worktrees had clean tracked state with only generated test artifacts.

---

## Historical checkpoint — 2026-12-07

## Current checkpoint

After cleanup, `master` and `origin/master` were both at `eba61c94ad7a`. The root is clean. Two untracked-output worktrees remain and were preserved. This run removed the two clean detached worktrees that were still registered; the seven other entries from the prior 12-worktree snapshot were already absent from the registry before cleanup began. No branches were deleted.

The consolidated tree at `4d74069f` contains aggregate-scope restoration and draft protection, accessible names for numeric controls, expanded offline view coverage across locales/themes/layouts, tray-thread error handling and localized lifecycle prompts, and Czech copy for a runtime-unavailable state. The later `535f0b44` commit changes plan status only. No tests, builds, formatter, install, or GUI acceptance were performed in this documentation follow-up; required CI for the consolidated changes remains unverified.

The battery context-limit implementation is already in the baseline. The battery task record was committed with `609d2752` and still describes porting that work; reconcile its stale state through the supported task interface. Do not edit task JSON directly.

## Branch, PR, and worktree inventory

The public [GitHub pull-request page](https://github.com/Harfusha/local-ai-hub/pulls) was refreshed during this inventory and reports 0 open and 28 closed PRs. `gh pr list` and `gh run list` still fail without host authentication, so individual PR state and exact-SHA checks are not authenticated. The last authenticated REST snapshot listed PRs #1, #4–#9, #11–#26 except #27, and #28 as merged; #2, #3, #10, and #27 as closed unmerged; and #10/#27 at zero commits ahead. PRs #2/#3 are divergent historical snapshots (269/283 ahead, 5,139 behind; compare API capped at 250 commits). Preserve #2/#3 and review any current behavior by exact path; do not merge either wholesale.

The local repository had 60 local refs and 7 remote refs. `master` matches `origin/master`; six other remote refs are behind master by ancestry. Five local refs remain non-ancestral: `archived/codex/pr10-preserve-history-fde90376`, `archived/codex/pr9-v4-completion`, `archived/codex/preserve-original-history-20261201`, `codex/adaptive-local-ai-hub`, and `codex/master-bounded-deadline-coldstart`; their dispositions are below. Individual PR status is still based on the last authenticated snapshot. No branch refs were deleted.

| Registered worktree | Branch / HEAD | Current state |
| --- | --- | --- |
| `<repository root>` | `master` / `eba61c94ad7a` | Clean canonical checkout at inventory time. |
| `completion-ci-fix` | `codex/ci-completion-qualification-fix` / `aeafbb4eeb60` | Only untracked `.pytest-tmp/`; preserved. |
| `runtime-pr18-integration` | `codex/response-budget-output` / `b2668faceeaf` | Only untracked `.tmp-test-profile/` and `.tmp-test/`; preserved. |

Removed by this cleanup: clean detached worktrees `checkout-id-probe-7dcaa` (`1942b8b174a6`) and `macos-setup-7dcaa` (`95ee333cbc66`). Their fixture changes were already present in master. Before this cleanup began, seven paths from the prior inventory had already disappeared from registration; six were absent on disk, while `desktop-history-fed5-bench/.local-ai-hub` remained empty and locked. `pr21-budget-lineage/.local-ai-hub` was also empty and locked; both remain untouched. The empty `desktop-pr20/.local-ai-hub` leaf was removed. Dirty temp outputs were not cleaned.

| Local ref | Observed delta | Disposition |
| --- | --- | --- |
| `codex/master-bounded-deadline-coldstart` | 2 branch commits; four-file diff | Current master has the timeout behavior and named regression tests. No cherry-pick needed. |
| `codex/adaptive-local-ai-hub` | 1 branch commit; nine-file battery overlay | Current master contains battery sensing, scheduler/context limits, preprocessor pause ownership, and platform fixtures. No overlay cherry-pick needed. |
| `archived/codex/preserve-original-history-20261201` | 75 branch commits; 485-file diff | Old divergent snapshot. Its `7a12f2e9` response-reconciliation patch was intentionally removed by `58e6e54a`; current tests require interrupted rows to remain unknown. Do not merge wholesale or restore that patch. |
| `archived/codex/pr9-v4-completion` | 27 branch commits; 237-file diff | PR #9 is merged, but the archived completion snapshot remains divergent. Review only specific missing acceptance behavior. |
| `archived/codex/pr10-preserve-history-fde90376` | 48 branch commits; 544-file diff | PR #10 is closed and its native-desktop snapshot is stale. Review only specific missing acceptance behavior. |

`codex/desktop-history-fed5-bench` and its three commits are integrated through merge `05f9ed68`; its synthetic benchmark code matches master, and its historical timing note is retained. Documentation run `47887392855` and CI run `47887393405` were for `609d2752`; they do not validate the current code tree. At the last exact-head check for `4d74069f`, Documentation was in progress and CI was pending; inspect current workflows before claiming validation.

## Stash cleanup and worktree overlays

- At the user's request, both stashes were dropped; `git stash list` is empty. `stash@{0}` (`643a60c3018e1070393f31de7042f357b264fdf3`, WIP `a509c040`) held 4 paths, 65 insertions/42 deletions: `repo_agent_state.py` snapshot-once, Git identity probes in `repo_knowledge.py` and `repo_plan/storage.py`, and a one-subprocess checkout test. Snapshot-once is in master; the identity resolver is superseded by the shared checkout-generation resolver; the test does not replace current checkout fencing.
- Dropped `stash@{1}` (`c8f09da9cb91d697072cf1a7eff6f7ec37b5b8d2`, WIP `e2c7f9db`) held 3 paths, 85 insertions/82 deletions: older `/api/repair-priorities` code/docs in `http_server.py` and `HTTP_API.md`, plus a generated-policy clarification in `generator.py`. The route/docs are superseded by current `http_admin.py` and `HTTP_API.md`; the generator clarification is in master at `873845da`.
- Local battery overlay `codex/adaptive-local-ai-hub` still points at `9d3259c7`. Its telemetry, scheduler and battery policy are already in master. The requested draft-card behavior is integrated at `5dbaee471745` as a qualified, budgeted pass after the durable claim. Draft output stays `llm_draft`, source-checked, and explicitly unverified in the primary prompt. Other battery-branch changes that remove epistemic labels or present generated project cards as facts remain excluded; the branch remains preserved.
- Preserve the remaining dirty worktree output: `completion-ci-fix/.pytest-tmp/`, and `runtime-pr18-integration/.tmp-test-profile/` plus `.tmp-test/`. They are untracked temporary outputs; do not commit or delete them.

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
