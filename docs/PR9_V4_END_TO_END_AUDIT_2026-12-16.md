# PR #9 / Unified Project Intelligence V4: end-to-end status audit

**Audit date:** 2026-12-16  
**Repository checkout:** `<HUB_ROOT>`  
**Observed `HEAD`:** `16de6a6789aee29580cbcae319bbc15db3881e35` (`master`)  
**Question answered:** Is the planned Local AI Hub feature that derives and presents a project's business logic complete end to end?

## Verdict

**No. The feature is not end-to-end complete.** PR #9 is merged, and Local AI Hub contains a substantial Git-first project-knowledge slice, including knowledge records, limited process/topology handling, queries, review/edit paths, and Projects UI. The repository's own current V4 specification still marks the great majority of its acceptance ledger partial or not implemented. Its implementation plan still has all four task groups unchecked. Practical acceptance explicitly says it does not prove completion of the broader V4 backlog.

The main product gap is the one the operator expected: a dependable, evidence-grounded, readable business-logic model generated from an arbitrary project's source and documents, then kept fresh and usable through the whole Hub. Some candidate and declaration flows exist. Full process/rule extraction, evidence-backed answers, complete diagrams and source inspection, agent workflow integration, and broad end-to-end proof remain open. A merged PR or a passing focused test group must not be reported as “everything is done.”

## Evidence and confidence

Reviewed sources:

- [V4 specification and acceptance ledger](superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md), including §§19, 26, 29, 37–40 and appended implementation notes through 2026-11-30. This is the detailed feature backlog and status source.
- [V4 implementation plan](superpowers/plans/2026-11-25-git-first-unified-project-intelligence-v4.md), four task groups and completion gates.
- [PR #9 practical business acceptance](superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md), which defines realistic Git, Agent OS, migration, and CLI/HTTP/MCP scenarios and expressly excludes the broader V4 backlog.
- [PR #9 on GitHub](https://github.com/Harfusha/local-ai-hub/pull/9), its scope/status, final merge, and follow-up commit note.
- Existing Agent OS plan `.local-ai-hub/plans/plan_764751f56a60.plan.json`, task `task_pr9_complete`, read through the Hub plan interface.
- Source slices for [candidate discovery](../src/local_ai_hub/repo_knowledge_discovery.py#L53), [process candidates](../src/local_ai_hub/repo_knowledge_discovery.py#L181), [declared process validation](../src/local_ai_hub/repo_knowledge_graph.py#L88), [knowledge query/context](../src/local_ai_hub/repo_knowledge.py#L650), [impact analysis](../src/local_ai_hub/repo_knowledge_quality.py#L29), [knowledge management](../src/local_ai_hub/repo_knowledge_management.py#L52), [sync diagnostics](../src/local_ai_hub/repo_knowledge_sync.py#L119), [handoff flow](../src/local_ai_hub/repo_task_handoff.py#L160), and the native [Knowledge view](../desktop/src/views/knowledge.rs#L1).

Source identity observed during this audit:

| Source | SHA-256 / revision |
| --- | --- |
| V4 specification | `eeca64ef70bfd76ed9f63ba84858f0307ed3a354138a4cc91a49ad4f667f3e33` |
| V4 implementation plan | `efaf4aaa6628866d679523ea876fa14c38fcd80a30ae11c5db86b8cbcea56dfe` |
| Practical acceptance | `fe725caadb6b89251db1d9eba452c6332872bee184976f71741db41b76536e09` |
| Active Agent OS plan | `b465a9c353e0cc8e3d70667a30253e83771991becdf9e15b3434dac90b591ba7` |

The local V4 ledger reports **72 backlog IDs: 58 partial, 13 not done, and 1 done only as a narrow contract**. This is the specification's recorded status, not a fresh independent execution of all 72 acceptance items. Latest appended evidence is dated 2026-11-30. No tests, builds, live providers, or browser acceptance were run for this audit. Findings below distinguish repository-recorded evidence from live verification.

The checkout was already dirty before this audit: Hub `git_status` reported 334 modified paths, 42 untracked paths, and no staged paths. The three reviewed V4 specification/plan/acceptance files were clean. This audit adds one new document only; it does not claim that unrelated dirty work was inspected or clean.

## Explicitly not implemented in the V4 ledger

The specification marks these IDs `NEHOTOVO`:

| Area | IDs | Recorded gap |
| --- | --- | --- |
| Business intelligence and product depth | KI-101, KI-201, KI-202, KI-204, KI-206–KI-210 | V4-specific Laya decision categories/evaluation; interactive graph explorer; runtime trace correlation; shared cross-project business graph; derived onboarding/runbooks; integrated document import/OCR/vision; scenario generation with traceable coverage; evaluated curation and category rollout. |
| Agent OS / decision authority | UPS-005, UPS-016, GIT-006, GIT-016 | Durable project memory/incident/decision authority cutover; new evaluated decision categories; Git-first Agent OS cutover beyond the existing SQLite authority; V4-specific evaluated corpus. |

One item, KI-010, is marked **HOTOVO (úzký kontrakt)** only: CAS edit, intended/observed/interpretation records, preview and review. The same row says full lifecycle, merge and human-provenance behavior remains open under GIT-013/KI-107. This is not a completed business-logic editor lifecycle.

## Partially implemented: material end-to-end gaps

The spec marks all remaining IDs partial. Most consequential gaps:

### Business-logic extraction and graph

- Current source confirms a narrow candidate path, not a complete project-wide extractor. `candidate_from_file_card` considers only `purpose`, `side_effects`, and `risks`, the business-relevant fields in the current generic file-card schema (`purpose`, `symbols`, `dependencies`, `side_effects`, `risks`, `tests`, `keywords`); it requires exact source-matching quotes. Quote verification scans the source document up to the 4 MiB read bound; it does not cap this candidate path at 200 lines. A regression publishes a source-card quote on line 206 and verifies its path, digest, and exact line range. `process_candidate_from_file_card` requires a preexisting `process_flow` in the card and exact matching evidence from the same bounded source document. The separate `read_source_slice` API caps each returned excerpt at 200 lines, but that limit does not apply to these candidate checks. The generic file-card schema contains no business-rule or process fields, so broader discovery must come from source-specific extraction rather than treating generic dependencies or keywords as business logic. Neither candidate path establishes that all real business processes were found.
- `validate_process_flow` validates explicit `entry`/`steps`/`transitions` structure and limits its size. Its source comment explicitly says it checks declarations without inferring actual execution. It does not prove that the declared process matches runtime behavior.
- KI-003/004/105/202/208: full deterministic extraction, language/framework coverage, process state machines, guards, business rules/invariants, code/runtime correlation, and complete process cards are not accepted. The ledger says no V4 runtime extraction is proven for trace correlation; the declared-flow graph does not yet generate scenarios and traceable test coverage.
- KI-001/002/009 and UPS-001/002/003/008/009: implementation inventory, schema evolution, canonical source/evidence references, rebuildable projections, watcher invalidation, worktree/custom-path coverage, and sync/merge lifecycle are incomplete. The specification calls its physical-owner inventory non-exhaustive.
- Candidate publishing now reuses the repository's existing `security.allowed_roots` authorization instead of a separate per-feature allowlist. It still requires a shared project manifest, exact source evidence, preserves human edits, and does not auto-approve or trigger another model run. Valid candidates can be published during ordinary file-card enrichment; this does not produce a complete business model merely by opening or indexing a project.
- The bounded process extractor now recognizes standalone named calls in Python and the eight Tree-sitter business languages, alongside existing member calls. C (`.c`) and header (`.h`) sources route through the existing C++ grammar; C-specific grammar fidelity is unproven. Python process flows preserve nested `if`/`elif` paths up to four total decisions when each nested condition is terminal within its branch, terminal `while`/`for` loops with explicit loop-back edges, and bounded literal `match`/`case` paths with ordered fallthrough. Loop `else`, `break`/`continue`, nested control inside loops, guarded or structural match patterns, and unsupported statements remain fail-closed. It filters Python built-ins and selected common built-ins in JavaScript/TypeScript, Go, Rust, C++, and PHP; requires distinct calls for linear sequences; and retains exact source quotes. This remains static, human-reviewable evidence. Other languages, broader control flow, built-in catalogs, runtime behavior, semantic precision, and project-wide completeness remain open.

### Answers, context and impact

- Source inspection confirms `query_declared_knowledge` is bounded lexical discovery over curated records, with limited lexicon expansion and at most one graph-edge expansion; its docstring says it is not a semantic verifier. `build_knowledge_context` reads a bounded catalog, selects up to four records, and verifies at most two evidence references per selected record on the hot path. Therefore it cannot claim dependency-complete freshness for every record; unknown/partial coverage must stay visible and request revalidation.
- `knowledge_impact` performs bounded reverse traversal over declared relations. It does not provide the full hypothetical impact analysis, executable requirement-to-test traceability, or runtime proof required by the V4 acceptance ledger.
- KI-005/006/102/103: full deterministic/graph/RAG fusion, bounded semantic answers with source citations, ordinary task context, risk adaptation, direct/indirect/hypothetical impact, requirement-to-code/test traceability, and real runtime-test gates are incomplete.
- Retrieval is bounded. The ledger records a catalog cap of 128 and explicit incomplete/partial status for larger results. That is honest fail-closed behavior, but it does not meet complete-coverage expectations for large projects.
- KI-108/109/114 and UPS-016/GIT-016: Czech/English retrieval has lexicon reuse but lacks a measured multilingual/exact-identifier evaluation; provider/CLI parity and V4-specific Laya categories, abstention baselines, and outcome evaluation remain open.

### Human workflow and UI

- The current knowledge UI is a native Rust view at `desktop/src/views/knowledge.rs`; the older PR file list also includes dashboard work. Record browsing/query, source display, and editor paths exist, but the view's presence does not close the ledger's remaining chat, graph-diagram, history, merge, drift, and workflow requirements.
- KI-007/106/107/113 and UPS-010/012/013: Projects knowledge browsing/editing and some review flows exist, but the full KB experience is partial: persistent private chat, interactive process/state diagrams, source inspector/history, complete feedback and approval lifecycle, semantic merge editing, documentation drift, detector health, durable finding occurrences, and verified resolution/reopen behavior remain incomplete.
- Recorded live browser evidence covers a bounded dashboard query in a disposable repository. It does not prove all browser journeys, all adapters, or full dashboard accessibility and history.
- KI-111 and UPS-011: remediation contracts and corrective-task creation exist in part; canonical links, verified fixes, and full close/reopen behavior are not proven end to end.

### Git-first state and Agent OS

- The V4/UPS ledger says SQLite remains authoritative for task state and lists durable memory/incident/decision/question/coordination migration as incomplete. Later entries add meaningful Git-owned memory and handoff behavior, including rejecting SQLite-only durable-memory fallback, but explicitly say the broader authority cutover and full task/workflow contract are still missing. Do not treat a handoff export/preview as canonical task authority.
- UPS-004/006/007 and GIT-001–005/007–015/017–018 remain partial: task/receipt lineage, portable evidence versus local execution state, migration of all record types, projection rebuild, branch/worktree freshness, conflict handling and full multi-clone lifecycle need completion and acceptance.
- Offline clone claims are advisory, not a global lock. Competing claims are reconciled after Git synchronization; there is no fabricated global lock across disconnected clones.

## Fail-closed behavior and accepted compromises

These are intentional safeguards, but they reduce automation or require operator action:

- Stale, partial, missing, malformed, ambiguous, untrusted, or unsupported evidence must stay explicitly partial/unverified. Query results backed only by declarations must not be presented as source-verified business logic. A source change should reopen/revalidate dependent claims.
- Repository content is data, never authority. Writes require scoped authorization and root boundaries; symlinks/junctions and unsafe sources fail closed. No dynamic code execution is used to “prove” business behavior.
- Model-generated candidates are not approval or evidence. Human review, source provenance, revision checks, and explicit operator saves remain necessary for authoritative records.
- Multi-clone concurrency has no live global lock. Local leases/fences are local; Git synchronization can reveal a conflict later. The recorded local publication barrier is cooperative, not a Git-wide transaction; external edits/commits and another clone do not share that fence.
- Migration intentionally stops when project identity or source attribution cannot be established. Path-only legacy rows cannot safely be imported when the old checkout cannot be verified. Divergent SQLite authorities require explicit operator reconciliation; the system does not merge them automatically.
- Platform-specific symlink rollback coverage is recorded as skipped without Windows privilege. Fault-injection tests are not physical disk-exhaustion tests. These are known proof limits, not passing evidence.

These safeguards are preferable to false “verified” claims. They do not satisfy the product goal of a complete, low-friction business-logic model until the missing extraction, review, freshness, and end-to-end paths exist.

## Acceptance and release evidence are not complete

- The V4 spec says the complete E2E-UPS-01–14 and V4-E01–18 matrices have **not** passed. Some individual scenarios pass; partial scenarios do not count as release acceptance. E07 remains partial because linked-worktree async work and the full authorized MCP path are not covered.
- The practical acceptance document tests realistic project tasks, memory, incidents, clone/projection lifecycle, migration, and CLI/HTTP/MCP boundaries. It explicitly states that it does **not** establish completion of the wider V4 business-intelligence backlog.
- The spec records a full Ubuntu run with 17,844 passed, 574 failed, 231 skipped, and 66 errors; critical coverage baseline validation also failed. Causes were not fully established. Some focused tests and CI subsets passed later, but the latest recorded full-suite/release gate remains **BLOCKED**; no latest-head full CI pass is established by the reviewed evidence.
- Recorded focused tests prove selected contracts only. The ledger specifically says they do not prove all V4 E2E, physical multi-host behavior, full crash/disk-full matrices, live installed-provider parity, complete Laya parity, performance/churn targets, or full browser workflows.
- No measured latency/churn, reviewer-burden, quality, or downstream business-correctness acceptance closes the V4 performance/quality requirements.

## Plans, PR and status-reporting mismatch

- PR #9 is merged. Its description says the V4 work was an incomplete implementation and lists full semantic business-process/invariant extraction and complete KB answer/chat/graph experience among remaining acceptance. The later merge commit note [a7cd456](https://github.com/Harfusha/local-ai-hub/commit/a7cd456) uses a “complete implementation” title and lists Git-backed Agent OS, migration, projection, and HTTP/MCP/CLI work. The same PR page still records remaining V4 acceptance, and the local V4 ledger remains open. The completion wording and the acceptance ledger are not reconciled.
- The V4 implementation plan still has all four task groups unchecked: canonical storage/Agent OS authority; business intelligence/human workflow; full E2E acceptance and repairs; master integration/verification.
- The local Agent OS plan `plan_764751f56a60` remains `in_progress`; its task `task_pr9_complete` has broad PR #9 acceptance criteria. Its `next_action` still refers to a 2026-12-11 steering and its blocker includes unassembled candidate / unverified CI and live acceptance. This plan state is not a fresh completion receipt and may be stale; refresh before using it as current runtime truth.
- Therefore, “PR merged,” “focused tests passed,” and “all done” are three different claims. The report that should have been given is: **the foundational slice is merged; the V4 feature and its end-to-end acceptance remain incomplete unless newer, candidate-bound evidence closes the listed gaps.**

## Current checkout changes touching feature paths

The checkout contains uncommitted edits in five paths that intersect this feature. They were read, preserved, and not treated as accepted V4 completion evidence:

| Path | Observed working-tree change | Audit treatment |
| --- | --- | --- |
| `src/local_ai_hub/preprocess_cards.py` | Adds model deferral/circuit-open pause behavior and adjusts preprocessing control flow. | Could improve enrichment resilience; does not itself close process/rule extraction or candidate completeness. Not tested here. |
| `src/local_ai_hub/repo_knowledge_management.py` | Rechecks task list, repository snapshot, and knowledge manifest after a quality report is computed. | Adds a stale-read guard; not proof of full finding lifecycle. Not tested here. |
| `src/local_ai_hub/service_context.py` | Adds request-budget decorators to repository delegation, solve, and context routing. | Resource boundary only; no proof of business-context quality/coverage. Not tested here. |
| `src/local_ai_hub/service_review.py` | Adds bounded review/model handling and advisory semantic-quality metadata. | Reviews remain advisory and need external verification; does not make project findings authoritative. Not tested here. |
| `src/local_ai_hub/mcp_tools_repo.py` | Removes a feature-disabled fallback that used to suppress `summarize_results` and report it unavailable. | Potential contract change in the dirty tree; not validated or counted as a V4 capability. |

These are already-present working-tree changes; this audit did not create or alter them. Their ownership and task association were not established here.

## What would make “done” defensible

1. Reconcile this audit against current `master` and refresh the plan/acceptance ledger with evidence bound to that exact HEAD. Keep the existing dirty work protected.
2. Complete canonical Git/SQLite authority boundaries, migration/recovery, identity, projection, privacy, conflict, watcher and linked-worktree acceptance.
3. Finish business-process/rule/invariant extraction with explicit unknowns and source/test/runtime evidence; support meaningful project languages and frameworks without claiming runtime truth from static guesses.
4. Complete query/context/impact, requirement-to-code/test mapping, findings/review/remediation, human correction, source inspector, history and interactive process UI across supported CLI/HTTP/MCP/dashboard entrypoints.
5. Pass every required V4-E01–18 and UPS-01–14 scenario on the final candidate, plus security, migration, performance/churn, provider, browser and release gates. Attach results to the exact candidate; document any intentionally unsupported environment as a remaining limitation.

## Audit limits

This document synthesizes committed repository specifications, plans and their recorded test results, the active Hub plan, PR #9's public summary, and bounded source inspection of the feature's discovery, graph, query/context, impact, management, sync, handoff, and native UI paths. It is not a line-by-line review of all 141 PR commits, a fresh execution of the recorded tests, or proof of the installed runtime's current behavior. The V4 ledger itself says its owner inventory is non-exhaustive. The exact unresolved status of any feature may have changed after the ledger's latest 2026-11-30 entry; current-head verification is still required before treating an item as fixed.


## 2026-12-19 Bounded Python process loops and match branches

- [x] Deterministic Python source extraction now emits bounded process graphs for terminal dynamic `for` loops and supported literal `match`/`case` branches. Loop graphs expose availability, exit, and back-edge paths. Match graphs preserve ordered case fallthrough and optional wildcard default. Guarded, structural, duplicate, or otherwise unsupported patterns fail closed. These extend earlier bounded nested `if`/`elif` and terminal `while` support.

Five focused source-business test files passed 109 tests; Ruff passed. Tests cover publication, source verification, projection, and process graph findings. This proves selected static graph paths only. Arbitrary-project precision/recall, runtime correlation, broader language control flow, generated-project candidate evidence, semantic quality, live desktop acceptance, and full V4 end-to-end gates remain open. Local model review hit its output limit and was not counted as evidence.
## 2026-12-19 Bounded Python async-for extraction

- [x] Python process extraction now handles terminal `async for` loops with the same bounded item-available/no-more-items branches and loop-back path as terminal `for`. Async call statements retain exact source evidence. Nested control, loop `else`, `break`/`continue`, unsupported statements, and graph size violations remain fail-closed.

`tests/test_source_business_sequences.py` passed 50 tests; Ruff passed. The async-loop fixture passed deterministic extraction, publication, projection, provenance, source matching, and graph validation. This is static source evidence only; runtime execution and arbitrary-project quality remain open.
Follow-up combined validation after async-for support: all five source-business suites passed 111 tests; Ruff passed for the parser, source-business modules, and focused tests. The Hub `review_diff` request was accepted asynchronously as job `cfeb09b5e9e54290bc9f3e6ef2302c26`; no review result was available at this checkpoint, so it is not acceptance evidence.
## 2026-12-19 Async review outcome

The previously queued Hub `review_diff` job `cfeb09b5e9e54290bc9f3e6ef2302c26` reached terminal `context_budget_exceeded` before review began (`operation_not_started=true`, `retryable=false`). A separate bounded semantic review of only the async-for shape reached terminal `model_output_truncated`. Neither produced review findings or acceptance evidence; do not retry unchanged requests. Deterministic tests and manual source inspection remain the available evidence. This does not close semantic quality or E2E acceptance.
## 2026-12-19 Tree-sitter if/else state-transition extraction

- [x] Deterministic state-transition extraction now retains both literal assignments in supported `if/else` branches. It emits one source-cited transition per branch, with the alternate condition represented as `not (<source condition>)`. Supported grammars: JavaScript, TypeScript, TSX, C#, Java, Go, Rust, C++, and PHP. Both branches must be bounded and source-verifiable; dynamic/non-literal assignment, nested `else if`, malformed wrappers, or pairs exceeding the observation cap fail closed.

Nine language fixtures passed through extraction, deterministic candidate publication, projection, provenance and process-graph validation. Two unsupported-else fixtures confirmed fail-closed behavior. Combined source-business and Tree-sitter parser/thread-safety suites: **128 passed, 1 skipped**; Ruff passed. This remains static source evidence and does not prove runtime state transitions, arbitrary-project recall, business correctness, current generated-project completion, or full V4 acceptance. A separate semantic review request was not sent because its input budget was exhausted; no model review evidence exists.
## 2026-12-19 Bounded else-if state-transition chains

- [x] Tree-sitter now preserves ordered literal state assignments across `if` / `else if` / `else` chains in JavaScript, TypeScript, TSX, C#, Java, Go, Rust, and C++. Each transition cites the full source construct and carries the prior-false conditions needed to reach later branches. All branches must be parseable, assign the same state member, and stay within the four-observation and text bounds.
- [x] PHP `elseif` syntax remains explicitly unsupported by this chain parser and now fails closed as a whole; it cannot publish a misleading partial transition. Ordinary PHP `if/else` remains covered.

Eight grammar fixtures passed the complete source transition publication/projection path and graph validation; PHP `elseif` fails closed. Combined source-business and Tree-sitter parser/thread-safety suites: **137 passed, 1 skipped**; Ruff and `git diff --check` passed. This does not establish runtime semantics, arbitrary-project recall, or generated-project/full V4 acceptance. A separate semantic review request was not sent because its input budget was exhausted.
## 2026-12-19 PHP elseif transition recovery

Supersedes the preceding checkpoint that treated PHP `elseif` as unsupported. The Tree-sitter extractor now collects PHP's ordered sibling `elseif` and `else` clauses as one bounded chain, preserving each prior-false condition and the final default branch. Other supported grammars retain nested `else if` handling. Unsupported wrappers or branches still fail the complete candidate closed.

PHP `if/elseif/else` passed source transition extraction, deterministic publication, projection, provenance and graph validation; a four-path PHP chain also retained all assignments. The complete focused source-business and Tree-sitter parser/thread-safety suite passed **138 tests, 1 skipped**; Ruff and `git diff --check` passed. This closes the PHP `elseif` parser limitation only. Runtime truth, arbitrary-project recall, current generated-project completion, semantic quality, live desktop and full V4 acceptance remain open. No model-review result is claimed.
Follow-up impact note: the current Hub `impact` request for `treesitter_parser.py` summarized unrelated `.gitattributes`, CI, and desktop localization changes from the pre-existing dirty tree (index confidence 0.404). It did not establish dependency impact for this parser edit and was not used as evidence. Focused source/parser tests remain the relevant validation; broad candidate-bound impact is still open.