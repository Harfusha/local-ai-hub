# Verified execution

Verified execution defines the completion contract for every new Agent OS task.
It uses the existing task store and supports audits, implementation, refactoring,
migrations, debugging and other tasks with explicit evidence-backed criteria.
Every contract requires a nonempty `slo_profile.verified_execution` graph, explicit
`version: 1`, and an `evidence_type` for every criterion. Older persisted tasks receive one
updater migration, and runtime rejects missing or unsupported versions.
Persisted task contracts must use the complete canonical field set; only the
updater migration normalizes older stored shapes. Request parsers do not accept
legacy field aliases.

Use the existing `local_ai_coord(action="task_create")` with a goal contract
containing `slo_profile.verified_execution`:

```json
{
  "goal": "Review a change and verify affected consumers",
  "acceptance_criteria": ["review API contract", "consumer integration test", "review documentation"],
  "slo_profile": {
    "verified_execution": {
      "version": 1,
      "profile": "change_review",
      "require_independent_critic": true,
      "required_dimensions": ["contract", "integration", "documentation"],
      "units": {
        "review API contract": {"dimension": "contract", "evidence_type": "source_review", "priority": 80, "risk": 70, "verification_cost": 20},
        "consumer integration test": {"dimension": "integration", "evidence_type": "test", "depends_on": ["review API contract"], "priority": 90},
        "review documentation": {"dimension": "documentation", "evidence_type": "source_review"}
      }
    }
  }
}
```

All acceptance criteria are mandatory obligations with explicit unit metadata
and an evidence type. An omitted dimension defaults to `general`; omitted
dependencies make the unit independent. No status can be submitted
in unit metadata. Criteria are unique canonical strings (up to 512 units);
dependencies must reference exact criteria, be acyclic and nonduplicated.
Required dimensions must have at least one criterion. Profiles are labels,
not assurances that the agent has exhaustively planned the task.

Use existing checkpoints and verification receipts, then call
`local_ai_coord(action="verify_completion", root=..., task_id=...)`.
Run the configured critic explicitly with
`python tools/hubctl.py execution --task-id <id> --root <repo> --critic-review`.
The completion result includes `execution` with exact coverage counts,
per-dimension counts, a bounded remaining preview and the highest-priority
unblocked next obligation. Open blocking problems and their prerequisites are
preferred first, then priority and dependent fanout. Within those groups, the
optional contract-declared `risk` score (integer 1–100; higher first) precedes
the `verification_cost` estimate (integer 1–100; lower first; missing scores
sort last). Both are planning metadata, not measured runtime values. Status comes from the persisted receipt evaluator,
not agent-reported progress. Stale prerequisites prevent dependents from
counting toward coverage. A new prerequisite receipt also supersedes any older
receipt of a dependent obligation; reverify the affected chain in dependency
order. An open blocking problem promotes its unresolved criterion and graph
prerequisites ahead of unrelated obligations; ordinary priority, dependent
fanout and verification-cost ordering applies within the remaining choices.
Independent valid receipts remain counted, subject to the existing
repository revision and mutation-generation gates. Project-configured verification obligations are
included when the evaluator applies project rules. Receipt IDs are informational.

Use authorized contract steering to add newly discovered obligations with
explicit evidence types. The graph cannot silently
refer to removed criteria. Existing task state, receipts and Git plan bindings
remain authoritative. Unresolved checkpoint blockers stop completion,
including through the receipt-waiver path. Preview is not authorization:
the lifecycle gate rechecks conditions before transition.

Canonical Git task records preserve the verification graph, including evidence
types, dependencies and declared inventory. A clean local database rebuild keeps
those requirements and starts without local verification receipts. Reviewed
handoffs also preserve explicit and declared-inventory graphs, so a new checkout
can create a fresh attempt with the same requirements. Server-checked repository
and change inventories must be compiled again in the destination checkout.
Historical handoffs without a graph remain readable, but their resume preview
reports `explicit_verification_graph_required` and does not allow creation until
the contract has been explicitly converted. Task and handoff JSON records are
bounded to 1 MiB; oversized graphs are rejected without truncation. Other
repository knowledge records retain their existing size bounds.

`require_independent_critic` is opt-in per task. When true, completion also
requires a current reviewer invocation with a Hub-verified local model digest
and bound task session. Missing model identity, missing session, stale review,
or unavailable critic blocks completion. The reviewer receives task criteria
and cited source evidence and has no mutation tools. Each grounded finding carries
an exact criterion when it matches the bounded focus. On tasks requiring the
critic, a verified finding mapped to a current criterion opens a blocking
problem; only a fresh canonical receipt after that finding resolves it. Unmapped
findings and findings from optional reviews remain advisory.
Configure the dedicated `models.semantic_critic_model` explicitly; the critic
does not fall back to the reasoning or general model routes.

## Generic declared inventory compiler

For a finite collection of files, features, documents, experimental scenarios
or other resources, give the contract a resource/check matrix instead of
manually writing one criterion per combination. For example:

```json
{
  "goal": "Review both modules for correctness and consistency",
  "slo_profile": {
    "verified_execution": {
      "version": 1,
      "profile": "audit",
      "inventory": {
        "resources": ["module-a", "module-b"],
        "checks": [
          {"name": "review correctness", "dimension": "correctness", "evidence_type": "source_review", "priority": 80},
          {"name": "review consistency", "dimension": "consistency", "evidence_type": "source_review"}
        ]
      },
      "required_dimensions": ["correctness", "consistency"]
    }
  }
}
```

The server expands all four combinations into acceptance criteria and keeps
the original matrix in the persisted goal contract. Additional explicit
criteria are additive. An oversized matrix is rejected, never silently
truncated; partition large inventories into scoped tasks using existing
repository plans. The resource list is **declared**, not a server-attested
complete repository inventory. Use the existing authorized inventory tools to
obtain resources and record exclusions. A receipt validates its criterion
only; it cannot establish that omitted resources do not exist.

## Server-checked repository scope

For a bounded read-only repository review, set the inventory's
`scope` to `repository` and omit `resources` on HTTP/MCP task creation.
The server enumerates the authorized checkout with the existing confined
security inventory, fixed default ignore policy, a five-second deadline
and 8,000-file inventory bound (512 obligations per task). It refuses incomplete inventory, links, oversized
files, mismatched supplied resources, and an expanded matrix exceeding the
obligation limit. The same scope is rechecked at completion; newly added
or deleted resources block completion, even with a receipt waiver.
Use the declared scope for explicit subsets or a task that intentionally
changes inventory. A repository scope is bounded by the inventory's
default exclusions (ignored directories/extensions/archives); it does not
attest to excluded files. Auto-worktree and portable handoff creation are
not supported for this scope yet.

For larger projects add `"partition": {"index": 0, "size": 100}` to
the inventory and keep the same check matrix and size across tasks. The
server sorts the full inventory, slices it without overlaps, and persists
the manifest hash, resource count and partition count. Read the returned
contract to obtain the remaining partition indices. Each task's obligations
remain bounded (size × checks ≤ 512). All partitions recheck the entire
manifest; even a change outside a partition invalidates its scope. The
caller must create and verify every partition. Bind the tasks to a shared
repository plan, then call `local_ai_coord(action="plan_validate", root=...,
plan_id=..., include=["execution"])` for a read-only plan-wide preview.
It checks current task bindings, criteria, receipt gates, completed status,
pending deliveries and missing or duplicate partitions of each manifest/check
matrix. A changed snapshot, missing binding, or ambiguous attempt prevents an
all-complete claim. The preview scans the full validated task graph and
aggregates coverage across all local tasks and recursively referenced
dependencies. Task detail rows are returned in bounded pages (`task_offset`,
`task_limit`; maximum page size 128). Every page includes full-scan totals plus
`task_page` metadata. Detail pages include the root plan and all recursively
referenced dependency tasks. Compare `execution_snapshot_id` while reading
successive pages; restart at offset zero if it changes. The preview does not
mutate plan or task state.
Partition presence and verified completion are reported separately. The
`obligation_coverage` projection sums the observed canonical task coverage
and dimensions; `partial` is true if any task lacks coverage, the scan is
truncated, or the snapshot changed. Do not extrapolate partial coverage to
the entire plan. Counts describe task obligations, not unique source files.

Structured contract steering is additive: existing mandatory obligations
cannot disappear in an ordinary criteria revision. This is deliberately
more restrictive than unstructured task steering.

Each inventory check may also specify `depends_on` with the exact names of
other checks in the matrix. The compiler expands those prerequisites separately
for every resource, rejects cycles, and prevents explicit unit metadata from
removing them. For example, `verify` can depend on `inspect` and `repair`.
Checks and individual units may declare `risk` and `verification_cost`, each
from 1 to 100. The server considers risk after priority and dependent fanout,
then lower verification cost, when choosing the next unblocked obligation;
omitted scores sort after declared values. The Work Center labels both as
declared planning metadata.

The verification preview includes advisory evidence age. An active incomplete
task without a recently validated receipt for 15 minutes is flagged
`no_recent_verified_evidence`. This does not prove inactivity (long tests or
research may take longer), does not block cancellation, and does not force an
external agent to keep running. The next actionable obligation is also flagged
`repeated_failed_verification` when at least three consecutive failed receipts
exist within the last 15 minutes in the same repository revision, mutation
generation and authorized owner lineage (bounded to the newest 128 receipts).
A passing receipt breaks the sequence. This is advisory and may miss older
attempts; the Stop hook permits exit rather than repeating the same failure.

For Verified Execution tasks, the authoritative completion endpoint records a
metadata-only attempt event before running the completion gate. Three attempts
within 15 minutes against the same owner, contract revision, receipt mapping,
repository revision and mutation generation raise an advisory
`repeated_completion_attempts` status. New evidence or a changed revision starts
a new epoch. The count reads at most the newest 128 task events; incomplete event
history is reported as `completion_attempt_history_unavailable`, and the Stop
hook permits exit for either status. These warnings do not change completion
authority.

Every inventory check and explicit unit must declare `evidence_type` as
`source_review`, `test`, or `benchmark`. This is persisted in the contract
and used by the canonical receipt gate, avoiding accidental classification
from a resource path such as `tests/test_file.py`. Test and benchmark kinds
still require command evidence. Project-mandated command rules retain their
classification and proof requirements. A requirement without a declared kind
is rejected. Every receipt creator and HTTP receipt payload must also explicitly
provide `evidence_type`; the server never fills
it from criterion text or the contract. The receipt gate rejects a type that
does not match the contract. Criterion wording never changes evidence policy.
When `include_kinds` requests `execution_source`, context includes a bounded
preview of the next obligation's resource and targeted repository search across
its declared dependencies, indexed consumers, and suggested tests. The related
search is capped at 64 candidate paths, 12 excerpts, and 1,600 estimated tokens;
the repository policy rechecks each read. Excerpts carry path, line range, and
content hash, remain untrusted context, and never count as verification evidence.
Adaptive context delivery also requires a complete repository diff at the
current revision. An unavailable, truncated or explicitly incomplete diff stops
the request with `context_diff_incomplete`; no context or evidence is returned.
The caller must obtain a complete diff before proceeding.
The updater's one-time state migration preserves canonical receipts and their
recorded history, then removes noncanonical receipts from the active receipt
table. Task receipt mappings are scrubbed; completed tasks that depended on
invalidated evidence reopen as `active` and receive an audit event. Migration
fails with the original state intact when receipt history cannot be preserved.
Runtime startup never converts old receipt shapes.
The VEE contract migration is staged behind a verified backup; an injected
transaction failure regression verifies every backup file hash, confirms the
original database remains byte-identical at version 17, then exercises a safe
retry.
Legacy tasks with no acceptance criteria stay visible and receive an explicit
recontract blocker; every completion entry point rejects them before preflight
until an owner supplies a canonical `verified_execution` contract.
The same updater-only migration converts old preprocessing FTS tables to the
canonical shared schema before service startup; runtime readers and writers
reject noncanonical layouts and do not dual-read or dual-write.

Reusable versioned examples are in `docs/examples/verified-execution-profiles.json`.

## Git change scope

Use inventory `"scope": "changes"` to enumerate staged, unstaged, deleted
and untracked paths in the authorized checkout. An optional `base_revision`
must be a full commit ID and adds committed changes since that base.
Rename detection is disabled so both deleted and added paths are included.
The server checks the scope again at verification and completion. Empty,
oversized, timed-out or unsupported inventories fail closed. This is a
path inventory, not semantic dependency analysis; add affected consumers
as explicit criteria. Ignored untracked paths and changes inside submodules
are not expanded; submodule entries are obligations at their own path.

### Explicit scope exclusions

Server-checked repository and changes inventories accept an optional
`"exclusions": [{"path": "generated/example.py", "reason": "Generated fixture; reviewed generator separately"}]`
in the inventory object. Each path and reason must exactly match a signed
`verified_execution_exclusions` entry in the tracked, unchanged root
`.local-ai.toml`: `{path, reason, approved_by, signature}`. The reviewer ID must
name a distinct authenticated reviewer configured in Hub's
`[agent_state.problem_reviewers]` as a base64 raw 32-byte Ed25519 public key.
The base64 64-byte signature covers the canonical UTF-8 JSON payload produced
by `execution_exclusion_signing_payload(root, path=..., reason=...,
reviewer_id=...)`: domain `local-ai-hub.verified-execution-exclusion.v1`,
canonical repository identity, exact path, reason and reviewer ID. The private
key stays outside Hub and the repository. The server verifies approval at task
creation and scope recheck, and binds the resolved policy digest to the task;
policy edits require a newly reviewed task. Old unsigned `{path, reason}`
entries are rejected. Globs, directory prefixes, duplicate or absent paths,
policy-file exclusions, and exclusions that remove the entire inventory are
rejected. The original inventory must be complete before exclusions apply;
disappearing excluded paths fail scope recheck. Partition coverage never
combines different exclusion lists or rationales. Completion attests only to
included resources, not exclusions or default inventory ignores. Existing
tasks cannot remove obligations by ordinary criteria steering.

### Static Python import impact

For Git changes scope, set `"include_python_imports": true` to expand the
inventory using the standard-library Python AST. The server analyzes ordinary
absolute and relative imports in the repository root and conventional
`src/` layout, includes deleted modules as dependency targets and walks reverse
import edges transitively. Package initializers and ambiguous local module
names are treated conservatively. When combined with `include_mapped_tests`,
both import and project-declared rules are expanded to a fixed point.
The setting is persisted, rechecked at completion and included in partition
identity; it is never a client-supplied list of impacted files.

The scan uses the existing bounded repository inventory and rejects
unreadable, changed-during-read, oversized, lossy or syntactically invalid
Python sources. Dynamic import APIs (`__import__`, `importlib.import_module`,
and `find_spec`) and dynamic execution (`eval` / `exec`) require
whole-repository scope. Additional limits: 512,000 bytes per source, 32 MB
overall, 250,000 import edges and a five-second expansion deadline after
inventory. The scanner does not import or execute project code. Custom module
roots, generated code, runtime dispatch, other languages and excluded files
are not modeled. This is a conservative static import approximation, not an
exhaustive semantic dependency analysis.

For broader static imports, Git changes scope may set
`"include_language_imports": true`. The bounded scanner resolves literal local
imports for JavaScript/TypeScript, Go module packages, Rust `mod` declarations
and local `crate` paths, Java/Kotlin package imports, C# namespaces, PHP literal
includes, Ruby literal `require`/`require_relative`, and C/C++ quoted includes.
Strict-JSON `tsconfig.json`/`jsconfig.json` baseUrl and paths mappings resolve
within the repository; extended or conflicting projects fail closed.
Ruby `load`, autoloading, dynamic evaluation/requires and unresolved local imports require
whole-repository scope; Ruby Gemfile/lockfile, gemspec, Rakefile and version
inputs are bound in source-review closures. It never executes repository code.
Dynamic or unresolved local references, ambiguous targets, unreadable files,
or scan-limit failures expand the obligation set to the whole repository.
Package aliases and runtime-loaded
modules trigger whole-repository scope; use that scope when other dynamic
resolution applies.
The flag and resulting resource set are rechecked before completion.

### Semantic impact candidates

When a changes inventory requests `include_semantic_impact`, the existing
CodeIndex contributes bounded candidate paths and typed static edge evidence
for calls, imports, inheritance and interface implementation. Each edge record
contains the indexed source, target and source line. These records are candidate
provenance only: partial index coverage, dynamic dispatch and unindexed sources
prevent a completeness claim. The contract therefore records the graph as
incomplete and inventories the entire repository. A candidate is emitted only
when hash verification covers every changed path and in-inventory dependency or
test endpoint. Stale, unknown, inconsistent or budget-limited freshness results
emit no candidates. Completion rechecks both the candidate evidence and
complete resource set; candidate counts never replace resource coverage or test
receipts.

### Git-managed impact policy

For changes scope, set `include_mapped_tests: true`. Hub resolves the existing
`.local-ai.toml` / worktree project settings and expands matching
`affected_tests_mapping` target patterns against its confined repository
inventory. All matched allowed test paths become resources in the same check
matrix. A missing target or invalid config is an error, not a skipped check.
Matching rules are evaluated transitively until no new affected paths appear.
Cycles terminate; missing targets and an exceeded expansion deadline fail closed.
The effective project configuration digest is bound to the contract and
checked again before completion, including partition aggregation. This uses
explicit project-maintained dependency knowledge; it does not claim exhaustive
semantic consumer discovery or automatic execution of each test.

## Durable problem reports

Report a discovered issue with the existing `task_checkpoint` operation by
including a single `execution_problem_report` object in checkpoint state_data:

```json
{
  "id": "F-001",
  "title": "Consumer expects a different response schema",
  "criterion": "review API contract",
  "blocking": true,
  "evidence_ids": []
}
```

The task must be opted in, owned by the caller and nonterminal. The registry
is server-managed, append-only, bounded to 64 reports per task, preserved
across ordinary checkpoints and rollback. Repeated IDs with different
content are rejected. A blocking report requires a current criterion; add
an obligation through authorized steering first if needed. Nonblocking
observations may be unlinked and remain visible in audit output.
Reported evidence references are leads, not verified evidence. A blocking
problem remains open until a different, fresh canonically validated receipt
for its linked criterion is recorded after reporting. Stale verification
reopens it. Open blocking reports also invalidate the corresponding
obligation in the work graph and its dependent coverage, so the next action
cannot disappear behind an older passing receipt. The completion preview
includes problem counts and open reports; a receipt waiver does not close a
blocking report. Resolution is not proof
of independent expert review: the criterion and actual evidence still
must adequately cover the reported problem.

For stronger confirmation, add a distinct mandatory acceptance criterion for
verifying the repair, then set `resolution_criterion` to its exact name in
the problem report. A blocking report adds a server-derived dependency from
the primary criterion to confirmation; impossible or cyclic ordering across
reports and the declared graph is rejected. Both receipts must be currently
valid, and the confirmation must be recorded no earlier than the new primary
receipt and use a different receipt ID and evidence artifact. This supports,
for example, a source review followed by a command-backed regression test.
Confirmation reopens if its evidence or prerequisite becomes stale. A nonblocking
report does not add a mandatory graph edge. Set `require_distinct_owner: true` on a report with a resolution criterion to
also require a different authorized receipt owner. The existing authorized task
claim/adoption flow preserves the previous owner's evidence and permits a new
owner to submit confirmation. The projection identifies pending owner handoffs;
the context and Stop hook do not force the current owner to repeat impossible
confirmation work. This is separation of Hub receipt identities on a single-owner
installation, not cryptographic proof of different humans, models or security
principals. Choose appropriate criteria and evidence types. An operator receipt waiver still cannot bypass an open blocking report.

## Context recovery

The existing Agent OS context compiler emits a compact structured execution
handoff rather than repeating every criterion and old passing receipt. It
preserves the goal, constraints and non-goals; includes counts, blockers,
scope drift and the next obligation (exact matrix resource, check and required
evidence type when available); and directs the agent to the existing
task_get and verify_completion actions. This snapshot is advisory because
the request revision may be stale. The authoritative completion endpoint
rechecks the actual revision and project rules. Both direct contract
revision and repository plan steering reject removal of mandatory criteria
before mutating the plan.

## CLI and automation

Run `python tools/hubctl.py execution --root /absolute/repository --task-id TASK_ID`
to retrieve authoritative coverage, next obligation and blockers without
mutating task state. Add `--json` for the exact API result. Exit code 0 means
the current verification preview is ready, 2 means incomplete, and 1 means
the request failed or is not a structured execution. The CLI is not a
replacement for task_complete, which still revalidates completion.

## Obligation-specific source context

For an explicit server-checked repository review, request `context_compile`
with `include_kinds: ["task_goal", "execution_source"]`. If the next actionable
obligation is a `source_review` of an inventoried code file, the context
compiler can include up to 40 initial lines and 1,600 characters, with the
full source SHA-256, range, total lines and pagination information in provenance.
The request and trusted task repository must match, current inventory must be
matched, and project search policy must allow the file. Symlinks, unlisted paths,
non-source extensions and changing files are rejected. Change inventories and
declared resource names are intentionally not auto-read. Source content is
untrusted data, never a verification receipt; use the existing exact source
slice action for further ranges. Context budget selection may omit the preview.

## Native desktop Work Center

In the desktop application choose Tasks → Work Center, select the explicit
repository and enter an Agent OS task ID. Load / refresh queries the same
verification endpoint as the CLI. The view shows verified coverage,
dimensions, and the complete obligation hierarchy in bounded 12-item pages,
including verified receipt IDs, required evidence types, parent obligations
and dependencies. A changed or missing snapshot identity rejects a continuation
page and asks for a refresh from page one. The view also shows stale and
dependent obligations, scope, next action and problem reports. Tasks → Plan execution requests the existing read-only plan
validation projection. The plan preview reports observed obligation totals and
verified partition coverage, separately from partition presence. On stable,
exhaustive snapshots it recommends a next actionable task only when local
plan dependencies are currently verified. Referenced tasks in other plans of
this same repository are resolved transitively using current canonical receipts,
not plan status alone. Dependency closure traverses every reachable same-repository
plan task without a total plan or task count cap. Each plan still obeys the plan
validator's 1 MiB file and 1,000 task limits. Detail rows are paged in groups of
at most 128 while aggregate coverage uses the full graph. Missing references,
cycles, binding conflicts, blocked tasks and incomplete scans cannot authorize
completion. All observed plan revisions, bindings, task states and repository
revision are rechecked.
Only the requested plan contributes to its aggregate obligation denominator;
referenced task coverage is separate. The preview does not authorize execution.
Repository-plan creation and edits reject `done` or `completed` for tasks with
a Verified Execution contract, and plan APIs cannot delete those obligations;
only the receipt-gated Agent OS projection may publish terminal plan states.
Checkpoint projection accepts only the canonical Agent OS terminal status
`completed`. Workspace, binding and execution regressions: 64 passed, 1 Windows
symlink skip.
Work Center also offers a confirmed additive graph amendment for standalone
tasks. It uses the displayed contract revision as a compare-and-swap guard; the
Hub validates the patch and invalidates affected receipts. Plan-bound tasks
must use plan reconciliation. The desktop form submits the complete updated
specification, criteria, stable steering ID and current plan/spec SHA-256 values
to the canonical reconciliation route; the Hub enforces persisted task/session
binding, replay idempotency and both revision checks. The form does not create
or repair task bindings. The view supports owner problem reports, optional
historical sharing, and signed reviewer dispositions. Git knowledge publication
requires an explicit Hub preview, reviewer approval, operator-authorized apply,
privacy checks and digest/revision CAS; the Hub never commits it. A ready preview
never marks a task complete.

## Opt-in host continuation

Set `host_continuation: true` in the verified execution contract to permit
one bounded follow-up at a natural Stop event in Codex or Claude Code
with the managed hook installed and trusted. The hook uses authenticated
Hub reads, requires one exact active non-stale task in the same host session
and repository, and rechecks the canonical verification preview. It never
injects arbitrary task text into the continuation prompt, starts the Hub,
or blocks if status is unavailable, the scope drifted, the task is blocked,
evidence age is excessive, background work exists, or the host is already
continuing from a stop hook. Normal user interrupts remain host-owned.
Other hosts retain the durable completion gate and advisory guidance.

Host contracts: [Codex hooks](https://learn.chatgpt.com/docs/hooks),
[Claude Code hooks](https://code.claude.com/docs/en/hooks). Native host
acceptance is still required; hook registration is not proof of enforcement.

## Agent behavior

Define measurable criteria for the intended scope. Use repository inventory
and impact tools to identify affected units. Request verification status after
material work or context recovery. Follow the next obligation or explain why
another independent unit is necessary. Record blockers. Use native command
receipts, source review evidence and existing memory operations. An opened
file, generated summary or model opinion is not proof of correctness.
Re-evaluate after revision/mutation changes. Audit findings are not necessarily
blocking for audit completion.

## Reproducible graph benchmark

Run `python tools/benchmark_verified_execution.py --seed 17 --trials 32 --obligations 128`
in an installed development checkout. This generates acyclic dependency graphs,
injects missing and superseded receipt observations, and compares the graph
projection and a receipt-only baseline with a separate reference oracle. It
reports invalid-obligation precision/recall (parts per million), graph projection
runtime and estimated full-contract versus compact-resume payload tokens.
This is a deterministic synthetic graph correctness benchmark, not a test of
LLM semantic defect detection or actual end-to-end agent token savings.
The separate seeded semantic critic benchmark runs with
`python tools/benchmark_semantic_consistency.py --critic-model <installed-model>`.
It scores findings only when the Hub verifies the reviewer model digest and
reports generation success separately from identity-verified critic cases.

## Scope and follow-up

Implemented: bounded repository and Git change inventories, configured affected
test mapping (bound to policy digest), Ed25519-signed reasoned scope exclusions,
partition manifests, per-resource check
dependencies, explicit evidence types, receipt-derived coverage, deterministic
next action, durable problem reports, additive and plan-bound steering, compact context recovery,
CLI, native Work Center and bounded plan previews. Signed reject/defer/resume
decisions, separate reviewer approval, and opt-in privacy-redacted cross-task/Git
knowledge sharing are implemented. Opt-in Codex and Claude Stop hooks request one
follow-up when the same active task has an actionable obligation; evidence age is
advisory. A configured local reasoning-model critic now reviews bounded,
secret-redacted evidence during guarded review and emits citation-checked
findings. On critic-required tasks, findings mapped to exact current criteria
become blocking problem reports until fresh receipts resolve them.
Reviews page criteria in groups of 16; every page must succeed under the same
server-verified reviewer digest. A failed page discards partial findings and
stops later requests, discards partial findings and leaves the review blocked,
so later criteria cannot be silently skipped.
More than 12 total findings also degrades the review rather than dropping
excess findings.
Stored critic records that fail the current schema are rejected with an
completion blocker that instructs the operator to request a fresh independent
review.


Remaining acceptance work (not claimed complete):

1. Semantic dependency edges beyond static/project analysis remain open.
   CodeIndex dependents/tests persist as typed, inventory-scoped candidate links
   with symbols, counts and scan coverage; the Work Center shows a bounded
   preview labeled unverified. A bounded content-hash check now records whether
   the changed and candidate source files match the current CodeIndex (64 paths
   maximum); stale, unknown and over-budget results remain explicit. Freshness
   proves only that the indexed source bytes are current, not that the relation
   is complete or semantically correct. Candidates therefore remain unverified
   and force full-repository receipts because the dependency graph is incomplete.
   The desktop Work Center shows freshness counts while stating that the
   dependency relation remains unverified.
   A live TypeScript import/call edge regression confirms a fresh candidate is
   added while every repository resource remains in the inventory. Affected-test
   selection now accepts CodeIndex expansion only with explicit complete-graph,
   complete-coverage, non-truncated, verified-current hash evidence; current
   `not_checked` results fall back to the complete test matrix. Focused impact
   and fallback regressions: 27 passed.
   Exclusions require exact committed `{path, reason, approved_by, signature}`
   entries in `.local-ai.toml`. `approved_by` resolves to an authenticated
   reviewer key under Hub config `[agent_state.problem_reviewers]`; reviewer
   signs the canonical payload from `execution_exclusion_signing_payload` with
   an Ed25519 private key held outside Hub. The signer must differ from task
   requester. Hub verifies signature at creation/recheck and pins policy digest.
    Hierarchical aggregation covers paged plans up to the 1,000-task plan limit,
    partition manifests and transitive cross-plan dependencies. A focused
    1,001-reference regression aggregates dependencies across two child plans
    while returning only a bounded task page. Existing tests cover 1,000 tasks,
    a 32-plan dependency chain, duplicate/missing partitions and policy changes:
    49 passed, 1 symlink test skipped because creation was unavailable.
    Each preview now scans at most 4,096 cross-plan task references, holds at most
   4,096 pending dependency edges and stops cross-plan evaluation after 15 s.
   The response exposes scanned references and limits. Limit hits return
   explicit truncation with pending/omitted previews and withhold actionability;
   the bounded preview never claims closure completeness.
    Verified dependency closure walks reverse edges in O(V+E); the prior
    512-task lookup-count regression passed. The current 4,096-reference change
    has a separate six-test targeted receipt below; the full module was not rerun.
2. The native Work Center now submits full plan-bound graph metadata through
   revision-checked steering with stable replay identity. Live desktop acceptance
   still needs to verify persisted task/session binding, replay, and stale CAS
   rejection in the configured Hub. `tests/test_plan_reconcile_steering.py`:
   50 passed, 1 POSIX FIFO skip; this is source-level server coverage, not live
   desktop acceptance.
3. For supported repository/change inventory reviews, source-review receipts now
   retain exact input hashes per obligation. An unchanged obligation may remain
   valid across a repository revision change only when its explicit obligation
   dependencies, supported static import closure, Markdown links, and global
   impact configuration inputs are all resolved and unchanged. Directly changed
   inputs and every unresolved or unsupported scope fail closed. Test and
   benchmark command receipts use the same exact input closure only when the
   executed command explicitly names that inventory resource and the closure's
   pre-run and post-run hashes match; broad commands, concurrent input changes
   and unresolved scopes remain revision-bound. This does not prove semantic
   dependency edges.
   Related-context retrieval also includes prerequisite source files when the
   execution graph maps them exactly to declared inventory resources, including
   inventories whose wider static closure is unsupported. Unlisted paths remain
   excluded. Source and related-context retrieval covers all receipt kinds and
   mapped-test scopes also admit declared project-rule and dependency-manifest
   paths (including extensionless manifests); explicit exclusions and project
   path policy still apply. These candidates remain bounded context, not evidence.
   rejects project-policy exclusions; targeted retrieval tests passed 11 cases.
   Related context now labels CodeIndex relation coverage incomplete or
   unavailable and tells the agent to retrieve missing relations before relying
   on the preview. CodeIndex paths and dependent symbols are restricted to the
   verified inventory; returned excerpt provenance is checked against that
   same list. Related-context retrieval also searches a bounded, query-ranked
   candidate set from that inventory under project path policy; it reports
   lexical coverage as complete, incomplete, or unavailable. Excerpts remain
   untrusted and do not prove coverage. Broader semantic relationship recall
   beyond static relations and lexical candidates remains open.
  4. Seeded-defect evaluation has historical measurements but is not accepted
     as complete. The Qwen 3.5 9B NVFP4 run (seed 17, recorded repository
     revision `f89bdb4ca44e7901d8f49db67cff29c181dac8bd`, model digest
     `646b3c2dbeba660702268ce7fd9033a8d6756ddbbdc9889b1dca6c1d6d2e581f`,
     artifact `docs/agent-evaluation/vee-semantic-live-20261128-v2.json`) measured
    28 true positives, 13 false positives and 4 false negatives: precision
    682,927 ppm, recall 875,000 ppm. All 13 false positives came from cases
    without an explicit source relationship. The critic returned valid output
    for 56/64 cases; eight returned `invalid_model_output`. Those 56 paired
    cases used 25,793 baseline tokens and 27,122 critic tokens, adding 27,122
    tokens to the ordinary workflow; baseline review took 302.25 seconds, critic
    calls 272.66 seconds, and the combined workflow 574.91 seconds. This measures
    synthetic detection and overhead, not end-to-end agent rework or completion
    safety. The artifact's recorded source hashes do not match current `HEAD`
     or this worktree, so they do not prove which exact implementation produced
     those results. The prompt/critic contract is now version 10. Cross-file
     findings require a source-linked route, operation ID, DTO, type reference,
     or import before claim postprocessing; unrelated evidence pairs are dropped.
     A focused regression rejects mismatched unlinked routes while retaining a
     linked contract finding. The operator reports that
     the FP4 model is installed, but no current server-verified digest is
     available. No fresh version-10 seeded-defect benchmark is recorded. Do not treat v2
     results as current-contract acceptance. No current-contract live quality result
     is available. The v2 benchmark harness now defines 24 synthetic cases
     across 12 required defect families with a positive and negative control
     per family; its focused file tests pass, but it has not been run against a
     model and provides no measured critic quality. Exact criterion-bound findings now block required reviews;
     unmapped findings and optional reviews remain advisory.
     A 2026-11-29 attempt to run the prior version-9 benchmark with
     `qwen3.5:9b-nvfp4` stopped before inference because the configured Hub
     runtime returned no verified installed digest. The local `ollama list`
     command then timed out while starting its server. No benchmark artifact
     was produced; current model availability and live critic quality remain
     unverified. A subsequent version-10 attempt on 2026-11-29 also stopped
     before inference: the runtime could not obtain a verified digest for
     `qwen3.5:9b-nvfp4`. The `ollama serve` process later began listening on
     port 11434, but that endpoint and `ollama list` returned no installed
     models. The reported model may belong to another endpoint; no pull was
     attempted and no artifact was written.
     A 2026-11-29 attempt using the configured baseline name `qwen3.5:9b`
     also stopped before inference: the isolated Hub runtime returned no
     verified installed digest. No output artifact was written and no pull was
     attempted.
5. Real-host acceptance of continuation hooks and broader drift detection. The
   advisory progress projection now reports checkpoint blockers as an explicit
   waiting state even when they make a task non-active, repeated checkpoint
   cycles, open blocking problems, actual repository inventory changes (`scope_drift`),
   and changes outside the intersection of the request path scope and the
   verified execution inventory when both scopes are present,
   repeated checkpoint churn without new verified evidence (six varied
   checkpoints among the latest eight within 15 minutes),
   unavailable or incomplete scope, and incomplete knowledge checks with a
   recovery action. Compact context explicitly tells agents to resolve or wait
   on recorded checkpoint blockers. Repeated completion attempts are now counted from durable
   task events for the same evidence epoch; the counter and hook guard have
   focused coverage, but real-host acceptance remains open. The consistency
   guard now checks changed paths against both the request scope and declared
   VEE inventory. Raw string diffs are rejected; an unavailable, malformed, or
   incomplete diff emits `scope_unverified` with no asserted changed paths
   instead of looking like a clean drift check. Caller-supplied paths must
   match complete `changed_paths`; narrower `changed_files` may only be a
   subset. Disagreement emits approval-required `scope_unverified` with no
   asserted paths. `tests/test_agent_consistency.py`: 75 passed, including
   regressions for conflicting and valid superset path sets; context-delivery
   approval transition passed. Prior context
   delivery and audit regressions: 74 passed. The drift
   guard reports `evidence_unverified` when verification fails, omits rows,
   disagrees with row freshness/count, or returns paths out of order. Boundary
   warnings now move the task to waiting and withhold context before relevance
   and critic calls; explicit approval resumes delivery. `tests/test_context_delivery.py`:
   56 passed. Progress projection consults the server-owned async job registry
   by task ID and reports `active_operation` while a bound job is queued or
   running, ahead of checkpoint churn and evidence-age warnings. The owner is
   directed to inspect or wait for that job; checkpoint text alone cannot claim
   an operation exists. Targeted progress and task-bound integration
   regressions passed. Compact task context now names server-projected blocking
   problem IDs and criteria and withholds the next-obligation recommendation
   until those blockers are resolved; the focused progress/context selection
   passed 68 tests. For `inventory.scope=changes`, added source lines now
   require an explicit per-unit `{path, name_path}` mapping to the narrowest
   covering CodeIndex symbol. The mapping is accepted only when changed-symbol
   coverage is complete and current content hashes verify; missing, stale,
   truncated, malformed, or unsupported evidence emits approval-required
   `goal_drift_unverified`. A focused regression covers wrong mapping, correct
   mapping, and stale index evidence. This does not establish that every edit
   inside a mapped symbol is necessary, and CodeIndex dependency edges remain
   incomplete candidates. Model text is not authoritative proof of relevance.
   A detected `scope_drift`
   now requires approval, stopping guarded context delivery until the scope is
   reconciled; two focused regressions passed. No fresh host session with a
   bound VEE task was available for live Stop acceptance. The mocked Stop tests
   are unit evidence only. Close this gate from a fresh Codex session using
   this checkout's configured Stop hook, an online Hub, and a task uniquely
   bound to that session with `host_continuation=true`, no blockers, and a
   pending obligation. Capture the actual host's one-time continuation, then
   verify that a repeated Stop does not loop and that Hub uncertainty allows
   exit; retain host output and Hub task/session identity as the receipt.
   Runtime config validation now rejects a missing schema version; only the
   installer/updater migrates unversioned config. Config validation passed 50
   tests and config migration passed 12. State version 19 added an updater-only
   v18→v19 blackboard migration: old plain-text content becomes a JSON string;
   invalid vector clocks stop migration with the verified backup and offline
   repair instruction. Runtime rejects malformed persisted JSON. State
   registry/blackboard edge tests passed 40, updater/state-path tests 15, and
   blackboard CRDT/contract tests 31. The current AST surface inventory found
   zero MCP action aliases with no surface drift; canonical-action and retired
   route regressions passed 9 tests. Provider skill bundles no longer advertise
   the retired `plan_adopt_legacy_board` action; the generator falls back to the
   canonical Codex skill when the shared skill directory has no `SKILL.md`.
   Focused provider, canonical MCP/HTTP, and updater migration checks passed 435
   tests. Repository-wide legacy audit remains open.
   Fresh state initializes directly at the current version; runtime version
   mismatch is read-only and fails closed. VEE task conversion stays in the
   installer/update migration chain. Lifecycle and VEE recontract regressions:
   5 passed.
6. Full desktop parity and green CI on every supported platform.
7. Measure recall, precision, net tokens and runtime against a baseline.

The focused no-legacy audit found no VEE HTTP/MCP/CLI compatibility path: unknown
HTTP routes are rejected before body parsing, retired MCP fields are rejected,
and the removed dashboard paths/CLI alias are absent. Unextracted POST operations
still execute their canonical operation branch in the same handler; this is an
incomplete handler extraction, not an old request format fallback. Runtime
preprocessing rejects a preexisting retired FTS schema; conversion runs through
the installer/update migration. Targeted route/MCP alias, dashboard-route, and
FTS rejection checks passed. This source audit does not replace live host or
cross-platform acceptance. Runtime task-state deserialization now requires the
exact canonical event shape and rejects title/task aliases and unknown fields;
projection rows use typed construction from their canonical columns. Old task
contracts are converted only by the updater migration.

The two vision POST aliases (`/api/vision` and `/api/vision/review`) are removed;
the browser preflight, auth/body validation, desktop upload client and inventory
now use `/api/task/vision`. Old paths are unregistered. Route, vision-origin and
route-registry regressions: 487 passed; generated API registry/client checks: 8
passed. The agent-surface audit classifies `local_ai_coord.critic_review` and
tracks the current live-status and code-intelligence response contracts.

The Work Center now explicitly labels task-bound active operations and counts
repeated completion attempts, surfaces unavailable attempt history, and labels
repeated verification failures, repeated checkpoint patterns, and stale evidence.
Focused Rust progress and freshness projection tests passed; host-session
acceptance remains separate. It now withholds a next obligation unrelated to an
open blocking problem while preserving an obligation that resolves that problem;
the focused `execution::tests` module passed 13 tests.

The canonical completion gate does not prove that user intent was translated
into complete criteria or that a model found every defect. No external host
can be forced to continue indefinitely through MCP.

### Current targeted verification snapshot (2026-11-29)

- PR #12 platform-smoke failure reproductions plus VEE regressions: 162 passed.
  Follow-up diagnostic projection caller regressions: 6 passed. The fixes update
  the automation fixture to a canonical VEE contract, set config schema version
  in the GPU-fence fixture, reject unsafe request IDs, and suppress only a
  standalone successful budget without recovery context. These local receipts
  do not replace fresh cross-platform CI on the candidate head.
- Native VEE projection and desktop adapter: `cargo test --manifest-path
  desktop/Cargo.toml execution::tests` (17 passed) and
  `python -m pytest tests/test_desktop_control.py -q` (102 passed). These are
  focused source/bridge checks, not live desktop or Hub acceptance.
- Canonical persisted-contract boundaries: bound consistency loading, portable
  task handoff, strict task-state projection, provenance guards, and updater
  recontract migration: 208 passed. Migration alone normalizes incomplete old
  stored contracts; request parsing and persisted runtime reads stay distinct.
- Synthetic graph benchmark (seed 17, 32 trials × 128 obligations): graph
  projection 1,856 TP, 0 FP, 0 FN (1,000,000 ppm precision/recall) in 0.058924 s;
  receipt-only baseline 256 TP, 1,600 FN (137,931 ppm recall). Estimated full
  contract 155,709 tokens versus compact resume 2,307. Synthetic invalidity
  results do not establish semantic-defect detection or end-to-end savings. The
  documented CLI command also runs from an uninstalled source checkout without
  `PYTHONPATH`; focused CLI and graph benchmark checks passed.
- Obligation context and inventory/plan consumers: 159 passed, 1 Windows
  symlink skip. Declared `AGENTS.md` project rules, manifests (including
  extensionless files and `.gemspec`), and `.rst` resources are retrieved within
  the bounded inventory; explicit exclusions still apply. This is bounded
  retrieval coverage, not semantic dependency proof.
- Current deterministic contract detector (seed 17, 64 synthetic cases): 32 TP,
  0 FP, 0 FN, 32/32 required-scope cases covered; 1,000,000 ppm precision and
  recall in 0.011928 s. Source SHA-256 for `agent_consistency.py`:
  `125f1c457116ba9d05bd01529bb452e3160ee175b5da9ef02060d1fa472c2221`.
  No model call; this does not verify independent critic quality, token savings,
  completion safety, or ordinary workflow performance.
- Current worktree revalidation: consistency 66 passed; context delivery and
  audit regressions 74 passed; inventory/import/VEE contract tests 125 passed,
  1 symlink test skipped (Windows privilege). This includes Ruby local
  `require`/`require_relative`, dynamic-loader fail-closed behavior and source
  previews for additional supported language suffixes, TypeScript paths aliases,
  selective Ruby importer invalidation and Ruby manifest/config closure. Config migration 12,
  blackboard/state migration registry 40, updater/state-path migrations 15,
  and blackboard CRDT/contract tests 31 passed; retired CLI/MCP aliases and web
  routes 8 passed; Rust unknown-progress and plan-steering tests 4 passed.
  Desktop cutover source/import guard passed. The V18→V19 failure-path test
  confirms a verified backup remains and the original version/data stay intact.
- Current candidate field-contract and VEE/desktop revalidation (2026-11-29):
  canonical `sender`/`filter_payload` plus task projection tests 117 passed;
  VEE lifecycle, graph, consistency, memory, task, Stop-unit and plan execution
  cohort 452 passed; Rust execution UI 22 passed; desktop-control bridge 102
  passed; graph-steering/state-migration focus 96 passed with 1 POSIX FIFO skip;
  canonical HTTP route regressions 405 passed; schema-version/automation/task
  binding CI regressions 219 passed; context delivery, repository knowledge and
  CodeIndex relation regressions 83 passed; direct client `filter` rejection and
  canonical wait-event loopback 12 passed; task-state/e2e/completion waiver
  regressions 57 passed; adapter pyflakes passed.
  `surface_inventory.py --write-doc` refreshed
  API coverage to 673 rows with no source drift. These are focused source tests,
  not full-suite, live-host, or cross-platform CI acceptance.
- Import-graph and inventory regression suite after adding literal TypeScript
  dynamic-import edges: 81 passed, 1 symlink test skipped (Windows privilege).
- VEE contract and critic API/endpoint unit tests: 65 passed.
- Cross-file semantic critic source-link regressions and benchmark contract tests:
  22 passed. Live Qwen 3.5 quality remains unmeasured against contract version 10.
- Canonical Laya decision dispatch and source-provenance regressions: 46 passed;
  removed the private context-source compatibility wrapper. External candidate
  path extraction regressions: 2 passed; callers use the canonical parser.
- Signed disposition/authentication unit tests: 17 passed; signed reviewer
  lifecycle recovery: 1 passed; Git knowledge privacy/CAS/recovery focus:
  4 passed.
- Plan execution and completion/critic focused tests: 46 passed, 92 deselected.
- Problem lifecycle and completion revision pin tests: 35 passed.
- Update state and embedding migrations now always create a verified backup
  before changing existing state; the unbacked operator path was removed.
  Focused migration/setup/reset regressions: 62 passed, 129 deselected.
- Goal, active finding, and scoped project-memory context regressions: 9 passed.
- Rust Work Center execution tests: 15 passed.
- Native desktop task creation now requires explicit evidence types and binds
  session-scoped tasks to the entered session ID; `tests/test_desktop_control.py`
  passed 88 tests and the desktop Rust target passed `cargo check`.
- Continuation host-hook/Stop contract tests: 69 passed, 1 symlink test skipped
  (Windows privilege); real-host acceptance remains separate and open.
- Current progress/drift focus: progress contract 4 passed; repository inventory
  and checkpoint churn 2 passed; consistency drift 5 passed. These checks cover
  recorded scope and checkpoint patterns, not subtle semantic goal drift.
- Plan execution hierarchy and schema checks: 39 passed, including paged task
  totals and transitive cross-plan prerequisite verification.
- Current plan-execution regressions after widening the hierarchy bound: 6 passed,
  including 1,001 external references across two child plans, 4,096-reference
  truncation, the deadline, 32-plan traversal and 1,000-task pagination. The full
  module was not rerun after this change.
- Canonical MCP actions, retired HTTP aliases and removed web routes: 9 passed.
- Dashboard cutover source/import guard passed.
- State 19→20 now migrates retired preprocessing `serena` checkpoints to
  `lexical` in the updater only; scheduler and runtime reject unsupported phases.
- Learned preprocessing priority now requires migrated `file_refs_revision`
  tracking; the runtime aggregate-signature fallback is removed. Current-schema
  FTS fixtures and demand benchmark: 103 focused scheduler, freshness,
  migration, and demand-priority tests passed.
- Missing FTS storage is created only for a fresh preprocessing database or
  inside the updater migration. Runtime open of an existing database now fails
  closed. Focused FTS and migration-registry tests: 42 passed.
- Runtime FTS writes now allocate canonical row IDs only; old row-ID preservation
  exists only in the updater migration copier. `tests/unit/test_preprocess_shared_fts.py`:
  8 passed, including multi-batch migration and legacy-layout rejection.
- Live-status scope now accepts only `process|window`; the desktop requests
  `process` explicitly. Invalid scopes no longer silently fall back. HTTP,
  desktop bridge, and scope regressions: 114 passed.
- Native telemetry reporting now selects a validated 1–365 day window.
  Desktop bridge tests: 102 passed; the Rust request test passed.
- The native Commands view requests full status for broker details and displays
  bounded execution IDs, classes, ages and blocked counts without raw command
  labels. Desktop bridge tests: 102 passed; the Rust summary test passed. This
  does not verify live UI behavior or broker actions.
- 2026-11-29 remote merge-state check: `origin/master` at
  `8fa0dbf3c411618bb1b01ea86f007ea400e52fbc` is an ancestor of local `HEAD`
  `f89bdb4ca44e7901d8f49db67cff29c181dac8bd` (231 commits ahead). The remote
  PR branch remains at `653454ce497c25e9a6e50655f3894a45c7804426`; local HEAD
  is 34 commits ahead, with 368 tracked paths changed and additional
  untracked files. GitHub reports no checks, reviews, or review threads for
  that PR head. No push or merge was attempted.

After the criterion-bound critic gate and source-prompt-injection guard were
added, focused critic/context checks passed (16), completion/benchmark checks
passed (8), long criterion identity passed (1), and the Rust Work Center checks
passed again (15). Criterion paging, partial-page rejection, and reviewer
identity consistency, strict prior-schema rejection, finding overflow, and
invalid stored-review recovery passed in 16 focused critic API/gate tests.

These targeted checks do not close live runtime, full desktop parity,
cross-platform acceptance, current-head CI, or the full-suite gates.
The retired dashboard/compatibility alias checks passed 6 targeted cases, the
web-route removal tests passed 2, and the desktop cutover source/import guard
passed. This is targeted evidence only; the repository-wide no-legacy audit
remains open.

Identified POST/GET payload and query aliases across repository analysis,
code-symbol, benchmark, embedding, RAG, coordination and code-intelligence
routes now fail closed; dispatch uses canonical fields only. A targeted scan
found no nested request-field fallback in the HTTP auth/GET/POST dispatch files.
Canonical input and retired-alias tests, route tests, backend action checks, and
adjacent authorization/search checks passed 453 tests. Full HTTP/API and repository-wide
legacy audits remain open.

The current continuation also rejects the nested incident-record aliases
`paths`, `description`, `reason`, `fix`, and `error_class` at MCP, SDK, and HTTP
boundaries, and rejects the vision inline aliases `html`,
`accessibility_snapshot`, `computed_style_data`, and `runtime_context` before
dispatch. Verified Execution previews and related context now include declared
JSON API schemas, SQL schemas, reStructuredText, and TOML/YAML/XML/INI/properties resources under
the same inventory, path-policy, and output bounds. The focused incident,
vision, and execution-inventory checks passed 264 tests; one symlink test was
skipped because Windows denied symlink creation. This does not close the
repository-wide no-legacy audit or broader retrieval acceptance.

Current continuation removed stale legacy route references from repository
scope guards and telemetry, corrected the API coverage row to the canonical
rename endpoint, and added explicit rejection coverage for the retired
`/api/hotspots` GET path. Canonical-route and API-documentation tests passed
422 cases; state migration registry, resilience, update-path, and agent-state
migration tests passed 55 cases after updating the durable-state fixture to a
typed VEE contract. `surface_inventory.py --check` reported 675 rows with no
drift, and the desktop cutover guard passed. Live `hubctl status` reports the
Hub offline; `service.py status` reports a degraded supervisor with `hub failed
health check`, and the bounded `hubctl start` attempt failed. No model digest
or critic benchmark is available from this runtime.

The Work Center execution snapshot now exposes `migration_recovery` when the
one-time updater had to assign placeholder evidence types. It tells the owner
to review every criterion and set an explicit `source_review`, `test`, or
`benchmark` type through revision-checked graph steering; the placeholder is
not treated as proof. Compact context carries the same recovery instruction.
The migration/recontract API and resume tests passed 2 cases, and the focused
Rust Work Center recovery label test passed 1 case. This does not replace live
Work Center acceptance.


### Audited problem dispositions

Use `task_checkpoint` with `state_data.execution_problem_disposition` and a
reviewer signature:

```json
{"id":"issue-1","decision_id":"review-1","action":"defer","reason":"Awaiting reproduction","reviewer_id":"reviewer-1","signature":"BASE64_ED25519_SIGNATURE"}
```

Allowed actions are `defer`, `reject`, `resume` and `publish`. A valid configured reviewer
may submit the signed decision for a nonterminal task. The reviewer ID
must be configured in `[agent_state.problem_reviewers]`; the Ed25519 signature
binds the task, repository, problem, action, reason, reviewer and decision ID.
The reporter cannot review their own report. A caller-supplied actor name alone
does not authorize a decision. The server stores up to 16 decisions per report,
with server timestamps, signature verification evidence and idempotent decision
IDs. `publish` approves only a repository knowledge candidate; it does not
change defer, reject or completion state. Git publication also requires the
explicit repository privacy flag and a separate authorized preview/apply. The
Git record carries only a stable hash reference to the signed reviewer receipt;
it omits task identity, session metadata, private evidence IDs and the signature.
Historical unsigned decisions are retained as unverified audit history by the
one-time updater migration and never affect execution state.
A disposition is not a waiver and does not remove mandatory graph nodes.
Rejection is only classified as verified when the original resolution gate
is satisfied and the relevant fresh receipt belongs to the deciding owner
and postdates the rejection decision. Later stale evidence reopens the report.
A deferred blocking report remains blocking. A rejection without proof remains
pending; a repaired issue can still resolve independently of its rejection
classification. Inspect the full task registry for the decision history.

The signer constructs the canonical UTF-8 JSON payload with sorted keys and
compact separators using domain `local-ai-hub.execution-problem-disposition.v1`,
then signs those bytes with the reviewer's Ed25519 private key. The matching
raw 32-byte public key is base64-encoded in `[agent_state.problem_reviewers]`.
Keep private keys outside Hub configuration and task state; rotate by changing
the configured reviewer key and use a new reviewer ID for a new identity.


### Repeated checkpoint patterns

For active or verifying structured tasks, owned checkpoints maintain a
server-managed trace of the last eight checkpoint signatures within 15 minutes.
The signature hashes phase, next action, affected paths and blockers; claimed
checkpoint evidence IDs are excluded because they are not verified receipts.
It stores no source or checkpoint prose. The epoch includes owner, contract
revision, repository revision, mutation generation and current receipt mapping.
Duplicate idempotency keys do not add samples. Four occurrences of the latest
pattern, an alternating pattern, or six varied checkpoint updates without new
verified evidence trigger an advisory warning. Long-running operations and
approval waits remain valid; the recommendation asks agents to check for them
before changing strategy. None of these signals waive obligations or change
completion authority. Receipt, owner, contract or repository mutation changes
reset the epoch. Trace version 2 discards old fingerprint samples instead of
reinterpreting them under the new digest rules. The host Stop hook allows exit
rather than forcing another automatic iteration. This bounded heuristic can
still miss subtle semantic goal drift and does not prove stalled execution.


### Graph steering and receipt retirement

An owned, nonterminal task that is not bound to a repository plan supports a
standalone `task_checkpoint` command with these checkpoint fields:

```json
{
  "phase": "graph_revision",
  "next_action": "reload_contract",
  "affected_paths": [],
  "evidence_ids": [],
  "blockers": [],
  "state_data": {
    "execution_graph_revision": {
      "expected_revision": 1,
      "reason": "New integration dependency discovered",
      "patch": {
        "add_criteria": ["verify new dependency"],
        "units": {
          "existing integration criterion": {
            "depends_on": ["verify new dependency"]
          },
          "verify new dependency": {
            "dimension": "integration",
            "evidence_type": "test",
            "priority": 90
          }
        }
      }
    }
  }
}
```

Use the exact current criterion names and revision. The complete prerequisites
of an existing criterion must be retained. The server checks the normalized
graph including problem-confirmation edges, rejects cycles, validates bounded
metadata, and preserves inventory membership and repository policy. A `units`
amendment may change an obligation's `dimension` or `evidence_type`; its receipt
and receipts for downstream obligations are retired. Priority, risk, and
verification cost estimate changes do not retire receipts. For inventory-generated
obligations, a `checks` amendment maps an existing check name to `dimension`,
`evidence_type`, `priority`, `risk`, or `verification_cost` updates applied to each
resource for that check. Check names, resources, scope,
exclusions, policy digests, and semantic impact manifests cannot change through
graph steering. New required dimensions must retain all old required dimensions
and be represented by obligations.

The revision is committed by CAS with the prior full contract and receipt
mapping in durable history. The event contains the resulting full contract,
retired criteria and retained mappings. Added prerequisites retire the affected
criteria and their transitive dependents, including problem-confirmation edges.
Independent unchanged mappings remain subject to the existing owner, evidence,
expiry, repository revision and mutation generation checks. Freshness floors
prevent remapping a pre-revision receipt to satisfy a retired criterion.
Priority-only changes preserve evidence. A stale revision is rejected; reload
the current task before retrying. Contract history cannot be overwritten through
ordinary checkpoints or rollback. Plan-bound graph edits go through revision-
checked plan reconciliation with replay and pending-operation recovery; direct
task-level amendments are rejected without plan-reconciliation authority.
Repository mutations still use the existing strict global revision gate.

Explicit source previews now also support Git change inventories, provided the
resource still exists in the independently checked repository source inventory
and satisfies the existing project policy, root and regular-file fences.
Deleted or excluded paths do not receive source previews.


### Explicit historical problem sharing

A report can include `"share_repository": true` to allow its title and exact
criterion to appear as a historical lead in another task. The default is
private. Request `execution_related` in context compilation to retrieve at most
eight deduplicated leads from the latest 32 tasks. The current task and the
source task must share the exact authorized checkout root and repository,
clone, worktree and branch identities; task-only context never includes these
leads. Only overlapping obligation names are selected. Artifact references,
disposition reasons and private checkpoint data are not shared. Leads are
explicitly marked historical and unverified and never count as receipts or
alter the completion gate. This local lead view reads only the Hub state store.
The next section documents the separate opt-in workflow for publishing
redacted observations through the existing repository knowledge project.


### Git-backed historical problem publication

Use the existing knowledge project, not a separate execution database or Git
namespace. A task problem explicitly marked `share_repository: true` can be
published as a content-addressed `observation` in
`.local-ai-hub/knowledge/observations/`. Only the exact criterion and observation
text are transferred; no local task IDs, artifact IDs, receipts, owner or
session metadata, disposition history or checkpoint contents are exported.
Recognizable private values and invalid knowledge records are rejected.
Privacy scanning is not a guarantee; the operator must review the candidate.

Local operator workflow (initialize the knowledge project first):

```sh
python tools/hubctl.py knowledge execution-publish --root /path/to/repo --task-id task_123 --problem-id issue --expected-revision ""
```

Review the returned record and preview digest, then repeat with
`--apply --preview-digest <reviewed-digest> --operation-id <unique-operation-id>`.
For an existing record provide its exact file revision instead of the empty
create revision. The operation uses the normal knowledge-store journal, CAS,
manifest and local-operator checks. The HTTP knowledge management actions
`preview_execution_problem` and `save_execution_problem` use the same preview
and explicit apply fields, subject to the existing operator authorization.
Commit the resulting observation with normal Git tooling; the Hub never
commits or pushes it automatically. An initialized clone can retrieve exact
overlapping criterion observations with the opt-in `execution_git_leads`
context kind; `execution_publication` provides unpublished candidates.
Portable observations are historical and unverified even in the originating
checkout. They cannot satisfy a receipt or suppress a live problem.

### Required deterministic knowledge consistency

Set `"knowledge_guard": true` in the verified execution profile to require
the existing repository knowledge model to be consistent before completion.
The task must have an authorized initialized repository and a trusted current
revision. The guard checks explicitly modeled intended/observed claim
contradictions, stale or unverified modeled claims, source literal mismatches
or unavailable assertions, and missing or unknown declared verification
targets. It rejects an incomplete catalog, an unstable read epoch, a changed
snapshot or an unavailable revision. A Git review disposition alone cannot
waive a contradiction. Historical interpretation-only problem leads do not
become blocking claims merely because they were published.

The completion projection exposes `knowledge_check` with bounded finding
identifiers. The task gate cannot waive this required check using an operator
receipt waiver. Native Work Center and host continuation expose the status.
The implementation uses the default repository fingerprint configuration;
a differently configured tracker can fail closed on a revision mismatch.
It performs two bounded knowledge catalog reads when enabled, and is therefore
opt-in. It is a deterministic check of the declared model, not a general semantic
proof. A separate local reasoning-model critic runs during guarded review.
Criterion-bound findings block when the task requires that critic; unmapped
findings remain advisory. Representative seeded-defect evaluation remains open.
