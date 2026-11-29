# Verified Execution Engine Completion Specification

## Goal

Complete the acceptance criteria already recorded in
docs/VERIFIED_EXECUTION.md and the user's attached goal for PR #12.

## Global constraints

- No persistent legacy behavior or backward-compatible runtime paths.
- The only compatibility allowance is a one-time, backup-protected update
  migration that converts supported stored state before the new runtime starts.
- Current task contracts declare evidence types; criterion wording never selects
  policy.
- Work remains on feat/verified-execution-engine, integrated with current
  master, until required checks pass and repository protections allow merging
  PR #12.

## Acceptance criteria

1. Semantic dependency expansion covers supported languages and project rules;
   exclusion policy is independently approved; hierarchical plans aggregate
   beyond current bounds.
2. Problem dispositions support authorized rejection and deferral, reviewer
   authentication is independent, and cross-task/Git knowledge sharing obeys
   privacy and provenance constraints.
3. Full graph metadata steering and replay reconcile with repository-plan
   bindings and preserve CAS and receipt invariants.
4. Repository mutations invalidate only dependent receipts where evidence is
   sufficient; ambiguous impact fails conservatively. Retrieval covers each
   obligation kind with bounded, policy-checked evidence.
5. A semantic consistency guard and independent critic catch seeded defects.
   A representative evaluation reports recall, precision, net token savings,
   and runtime against a reproducible baseline.
6. Continuation hooks pass real-host acceptance. No-progress detection covers
   stagnation and drift beyond receipt age and repeated failed verification.
7. Native desktop Work Center reaches feature parity and required CI is green
   on every supported platform.
8. Migration, install/update/reinstall, integrations, CLI/API/MCP, tests,
   documentation and packaged assets contain no persistent legacy behavior.
   Historical data is converted once by the updater or rejected with a clear
   recovery instruction; the running product never guesses old schemas.

## Expanded attachment scope

The acceptance criteria above cover every requirement in the user's 928-line
goal. Implementation and evidence must include all of these areas:

- Goal contracts, requirements traceability, dynamic scope steering, work
  graph, obligations, inventory, partitions, and authoritative coverage.
- Typed evidence, lifecycle and selective invalidation; problem dispositions,
  independent review, consistency checks, critic, drift/stagnation detection,
  next-action selection, and server-authoritative completion.
- Project learning and Git-backed knowledge sharing with provenance and
  privacy; bounded per-obligation context, retrieval, cache invalidation, and
  recovery across compaction, restart, model/agent/branch changes.
- MCP, HTTP, CLI, supported agent hosts, hooks, automation, and native Rust
  Work Center parity; remove the web dashboard and its runtime-only assets,
  routes, aliases, dependencies, and configuration.
- Security, concurrency, crash/replay/rollback, scale, resource use, seeded
  defect benchmarks, reproducible baseline comparisons, packaging, docs, and
  required cross-platform CI.
- Merge PR #12 only after current-revision checks pass and repository
  protections permit it; verify post-merge master and CI.

## Test sequencing

During implementation, run only focused tests for changed behavior and direct
consumers. Run the full test suite once, after all implementation work is
complete. Keep platform, host-runtime, semantic-evaluation, packaging, and
external CI evidence distinct; a focused test is not a substitute for those
acceptance gates.

## Verification

Each criterion requires focused automated coverage plus current-revision
receipts. Native-host acceptance and supported-platform CI need their own
evidence. PR merge is allowed only after all required checks pass and GitHub
protection rules permit it.
