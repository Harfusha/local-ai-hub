# Git Change Intelligence and commit orchestration

Git Change Intelligence (GCI) observes a repository's Git-visible worktree,
produces bounded change evidence and supports explicit staging and ordered
local commit publication. A summary, model grouping, review declaration or green
test alone is not commit authority. Publication requires the exact reviewed
sequence and matching tree-verification receipts for any configured or requested checks.

The [historical implementation snapshot](history/2026-12-01-git-change-intelligence.md)
preserves earlier PR status, test receipts, measurements and remaining-work notes.
Those describe older revisions; they are not a current task board or acceptance
for this branch.

## Where to verify the design

The [design](superpowers/specs/2026-11-27-git-change-intelligence-commit-orchestration.md)
defines the numbered requirements. The [execution map](superpowers/plans/2026-11-27-git-change-intelligence-completion.md)
identifies the single Hub plan that tracks acceptance. Use these checks when
reviewing a candidate. Each row describes the limit of the evidence.

| Sections | Implementation and checks | Further evidence needed |
| --- | --- | --- |
| 1–5 | [Project policy](../AGENTS.md), [observation contract](../src/local_ai_hub/service_repository.py), [updater](../tools/update_install.py) | Use the existing master. A successful migration alone cannot establish that every runtime path uses the current format. |
| 6–7 | [Snapshot sessions](../tests/test_change_snapshot_sessions.py), [ledger](../tests/test_change_ledger.py), [task scope](../tests/test_change_task_scope_snapshot.py) | Check completeness across pages and preserve unknown authorship for unattributed work. |
| 8–10 | [Semantics](../src/local_ai_hub/change_semantics.py), [dependency coverage](../tests/test_change_dependency_coverage.py), [projection](../tests/test_change_plan_projection.py), [delta](../src/local_ai_hub/change_plan_delta.py) | Check each language and workload separately. Matching bytes alone cannot verify a semantic grouping. |
| 11–13 | [Preflight](../tests/test_change_commit_preflight.py), [partial staging](../tests/test_change_stage_execution.py), [publication](../tests/test_change_commit_execution.py), [task context](../tests/test_change_task_context.py) | Check receipts and recovery against actual Git state. An isolated commit provides no approval for the working checkout. |
| 14–17 | [CLI validation](../tests/test_hubctl_changes_validation.py), [desktop](DESKTOP.md), [update migration](../tests/test_update_install.py), [project policy](../AGENTS.md) | Check live transport, native controls, preservation of user files and Git-managed knowledge on the installed candidate. |
| 18–21 | [Context benchmark](../tools/benchmark_git_change_context.py), [paired evaluation](../tools/benchmark_git_change_evaluation.py), [regressions](../tests/test_git_change_benchmark.py) | Retain workload identity, omissions and failures. Actual usage and quality need matched provider records and independent judgments. |
| 22–28 | [Testing](TESTING.md), [execution map](superpowers/plans/2026-11-27-git-change-intelligence-completion.md) | Bind CI, packaging, installation and platform results to the reviewed candidate. Record missing evidence before any publication decision. |

## Evidence and authority

| Result | What it establishes | What it does not establish |
| --- | --- | --- |
| Observed snapshot | Git identity and bounded content/patch evidence for observed paths. | Whole-repository semantic completeness or authorship. |
| Candidate groups | Paths/hunks grouped using available facts and explicit dependency evidence. | User intent, a verified review or permission to stage. |
| Hard dependency | Supported source facts can guide suggested ordering or grouping. | Complete dependency coverage across every language/consumer. |
| Soft/uncertain relation | A heuristic or index/model-backed lead with its freshness and coverage limits. | Verified ordering, permission to skip tests or proof of correctness. |
| Stage preview | Exact selection and expected index-tree identity for review. | Applied staging. |
| Sequence preview | Reviewed ordered commit plan and digest for its exact input. | Passing verification or a published commit. |
| Tree receipt | Verification evidence tied to the preview, intermediate tree, command and environment. | Evidence for a different tree, sequence or environment. |
| Publication journal | Durable result/recovery state for a specific local transaction. | A push, pull-request merge or release. |

The public dependency coverage remains explicit. Indexed consumers, tests,
configuration keys, package/lockfiles, migration ordering, Markdown references
and semantic similarity may be returned as candidates. Do not upgrade them to
complete semantic dependencies because their source files are fresh. Hard edges can guide suggested ordering; all dependency candidates remain
advisory. Exact staged content and explicit approval govern publication.

## Observe and inspect

Use the advertised `local_ai_repo(action="split_changes", root=..., mode="summary")`
or HTTP `POST /api/repo/split_changes` with the same canonical fields. The source
contract is in [service_repository.py](../src/local_ai_hub/service_repository.py),
[change_snapshot_sessions.py](../src/local_ai_hub/change_snapshot_sessions.py) and
[operation_contracts.py](../src/local_ai_hub/operation_contracts.py).

Retain `observed_change_set_id`, inspect completeness/truncation and continue
using the returned cursor. A bounded first response is not proof that only those
paths changed. Summary/details pages bind to `expected_revision`; cursor replay
must use the same observation. Missing or changed content invalidates mutation
preconditions rather than silently accepting a partial view.

Use canonical `changed_paths` where a scoped path selection is supported.
Retired `paths`/`changed_files` aliases are not the current request contract.
Semantic projections are advisory and require their configured model route;
exact snapshots and source remain authoritative.

### Compare observations

Delta mode needs both the prior `expected_revision` and the completed current
summary's `current_observed_change_set_id`. Its first page verifies current Git
content against the server session. Without such a session, bounded recomputation
is permitted only for worktrees with at most eight changed paths; larger
worktrees require a new summary. Later delta pages use the returned opaque
`continuation_revision` and offset. Missing/stale cursors require restarting at
offset zero. `current_observed_change_set_id` is a delta-only input.

For CLI delta requests, use the two observation IDs without path or branch
filters. Supply `--continuation-revision` for a nonzero delta offset. A
summary's `--continuation-token` resumes snapshot construction and cannot
be combined with a nonzero page offset. Historical comparisons require
`--base` when you supply `--head`.

## Stage and publish

Sequence suggestions can include a staged version of a file with additional
unstaged edits or an untracked replacement after a staged deletion. The proposal
reports `requires_allow_mixed_staged` when explicit
mixed-staged approval is needed. The unstaged edits remain outside the tree.

1. Inspect the current observed revision, exact changed paths and unavailable scope.
2. Preview staging for the exact paths or supported hunks; review the result.
3. Apply that selection with its expected revision/tree. Reobserve after staging.
4. Prepare and review the ordered commit sequence, including a one-step sequence.
5. If the project configures git_commit checks or you request exact-tree
   verification, verify each intermediate tree and inspect its receipts.
6. Apply the same sequence with the matching preview digest. Configured or
   explicitly requested checks require current receipts; ordinary local
   commits need no verification manifest.
7. Inspect journal and Git state after an uncertain result before retrying.

CLI examples use real IDs, tree hashes and reviewed JSON files returned by your
own preceding operations; placeholders below are not ready-made receipts:

```text
python tools/hubctl.py changes summary --root <repo>
python tools/hubctl.py changes stage-preview --root <repo> --expected-revision <id> --changed-path <path>
python tools/hubctl.py changes stage-apply --root <repo> --expected-revision <id> --expected-tree <tree> --changed-path <path> --apply
python tools/hubctl.py changes sequence-preview --root <repo> --expected-revision <id> --expected-tree <tree> --changed-path <path> --record-file <sequence.json>
python tools/hubctl.py changes sequence-verify --root <repo> --expected-revision <id> --expected-tree <tree> --changed-path <path> --record-file <sequence.json>
python tools/hubctl.py changes sequence-apply --root <repo> --expected-revision <id> --expected-tree <tree> --changed-path <path> --record-file <sequence.json> --preview-digest <digest> --apply
python tools/hubctl.py changes delta --root <repo> --expected-revision <prior-id> --current-observation-revision <summary-id>
python tools/hubctl.py changes delta --root <repo> --expected-revision <prior-id> --current-observation-revision <summary-id> --change-offset 8 --continuation-revision <cursor>
```

The parser in [tools/hubctl.py](../tools/hubctl.py) defines the exact required
options for each subcommand. Native desktop change controls use the same
operation/preview contracts; see [desktop documentation](DESKTOP.md). Publication
is local only: it does not push a branch or merge a pull request.

## Verification and invalidation

Tree receipts bind the selected sequence and verification environment, not just
a textual command or task name. Selected patches, tree identity or command and
environment policy can invalidate a preview or receipt. Inferred dependency
graph changes remain diagnostic and do not invalidate an identical tree.

For a configured git_commit policy, sequence-verify uses its declared commands.
The observed local environment is fingerprinted automatically. Supply
--verification-file only for an explicitly selected manifest or external
environment identity.
Agent OS receipts provide task evidence but cannot substitute for a required
exact intermediate-tree receipt. Incomplete snapshots and unsupported Git states
remain blockers.

Source authorities:

- [Dependency facts and coverage](../src/local_ai_hub/change_dependencies.py).
- [Staging transaction](../src/local_ai_hub/change_stage_execution.py).
- [Sequence planning](../src/local_ai_hub/change_commit_sequence.py) and
  [tree verification](../src/local_ai_hub/change_tree_verification.py).
- [Commit preflight](../src/local_ai_hub/change_commit_preflight.py),
  [execution](../src/local_ai_hub/change_commit_execution.py) and
  [journal](../src/local_ai_hub/change_commit_journal.py).

GCI does not claim every binary, rename, symlink, submodule, sparse/split-index or
unmerged state is publishable. Inspect and preserve the explicit refusal/coverage
reason. Any workflow outside GCI must satisfy the host authorization and current
[fallback policy](../AGENTS.md); a denial, timeout or unknown outcome is not
permission to bypass a gate. A refusal is not evidence that those changes are
absent.

## Interruption and local state

If staging stops before atomic index replacement, Git may leave `index.lock`.
Check actual process ownership and Git state before standard stale-lock recovery;
GCI does not automatically remove an existing lock. If replacement completed,
the selection is already staged and must be reobserved. Never rerun publication
blindly after a timeout or `outcome_unknown`.

Snapshot sessions, change ledgers and publication journals are local execution
data. Keep their recovery state intact. Schema conversion belongs to the
versioned updater; opening old state at runtime is not a migration mechanism.
Git-managed project plans and knowledge remain separate canonical project data.

## Measuring quality and performance

`tools/benchmark_git_change_context.py` runs synthetic/local Git measurements.
For synthetic runs, the compact estimate includes the initial paginated
summary, the current observation required to pin the delta (`summary_refresh`),
snapshot continuations, delta pages and one targeted diff. The separate
unchanged-cache probe is outside this scenario. Above 16 fixture files the
benchmark skips sequence planning and returns `commit_plan_ms: null`.
For smaller fixtures, staging observation and sequence planning are timed
separately. The compact timing fields measure transport accounting work.

Report its observed scope, omissions, Git calls, memory and timing for the exact
revision/environment. Byte-based token estimates are not provider billing or
measured agent savings; grouping candidates are not a verified semantic review.
`tools/benchmark_git_change_evaluation.py` accepts paired results in schema 3.
Each raw and compact run carries an `identity` containing the case ID, task
digest, revision, provider model and provider settings digest. Both must match
the case header. The evaluator checks the pinned corpus and reports signed
token differences. Provider counters and adjudications still require independent
evidence from the actual runs.
Dated benchmark/test results are in the [historical snapshot](history/2026-12-01-git-change-intelligence.md).
Current runtime, interruption, installation, desktop and cross-platform
acceptance requires fresh candidate-bound evidence.
### Paired billing comparison

The offline paired evaluator accepts an optional `--billing` JSON file with
schema 1 and a `charges` array. Supply one charge per case and arm. Each charge
contains the exact run `identity`, `arm` (`raw` or `compact`), `currency` (three
uppercase letters), integer `amount_microunits`, total `calls`, and
`source: provider_reported`. Include retries and detail follow-ups in totals.
Mixed currencies, mismatched identities and incomplete pairs are rejected.
The report includes signed differences for each case as well as the aggregate.
The signed difference may be negative. Supplied charges remain unauthenticated
until checked against independent provider billing evidence.
