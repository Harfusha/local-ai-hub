# Local AI Hub canonical cleanup design

**Status:** Approved by user on 2026-11-24.

## Goal

Unify Local AI Hub around one current contract, remove obsolete runtime compatibility behavior and repository ballast, and keep upgrades safe through explicit versioned migrations. MCP, skills, instructions, and documentation must describe the same active capabilities and contracts.

## User direction

- Clean up the whole Local AI Hub, including code, MCP/skill/instruction generators, generated surfaces, and documentation.
- Do not retain legacy runtime behavior or backward-compatible aliases and fallbacks.
- Handle previous persisted formats through migrations during update.
- Work in bounded stages against one canonical contract.

## Design

1. **Inventory before removal.** Classify each legacy path, alias, fallback, duplicate generator, stale instruction, unused module, dependency, and historical artifact by actual caller, persistence boundary, and evidence. Treat the current working tree and active plans as owned work; preserve their edits and record overlaps before changing shared files.
2. **One current runtime contract.** Each public API, MCP action, SDK method, configuration value, and persisted current schema has one canonical name and shape. Runtime entrypoints reject retired aliases and incompatible versions with a precise error. Remove compatibility reads, writes, adapters, duplicate routes, and silent fallback behavior when they exist only to support an older contract. Keep domain behavior fallbacks that are current product behavior, not compatibility shims.
3. **Migration is the only old-format reader.** Update runs explicit, ordered, versioned migrations before the new runtime opens state. Each migration declares source and destination versions, preserves authoritative data, and validates the result. Use an atomic or recoverable boundary when the store needs it to prevent data loss or ambiguous state; do not require a separate manual backup rehearsal or receipt. Stop with an actionable report only when conversion is ambiguous or required integrity cannot be established. Runtime modules do not dual-read old and new formats after migration. Retain only migration code and fixtures needed for supported upgrade paths.
4. **Canonical generation.** MCP schemas, provider capability lists, skills, generated instructions, and machine-readable API coverage derive from the current contract and active profile. Eliminate hand-maintained copies where generation is feasible. Generated output must omit disabled actions and retired aliases. Provider-specific packaging remains explicit where host layouts differ.
5. **Documentation follows shipped behavior.** Replace stale compatibility guidance with current contracts and migration instructions. Mark historical evidence as historical; keep it only when it is required by a migration, a maintained test oracle, or an explicitly linked audit record. Do not present unverified, retired, or unsupported behavior as current.
6. **Evidence-based ballast removal.** Remove code, dependencies, fixtures, generated copies, and docs only when source/reference analysis shows they are unused or misleading and no supported update path, security property, test oracle, or audit record depends on them. Avoid broad deletion by keyword.

## Invariants

- Evaluate every permission, consent, quality, receipt, lease, timeout, backup, rollback, and validation gate against a named concrete risk and minimum sufficient evidence. Keep a gate only when it prevents material harm such as unauthorized external dispatch, sensitive-data exposure, authoritative-data corruption, irreversible publication/update, resource exhaustion, or correctness failure in a supported operation. Remove duplicate, stale, routine, or broad gates that add no such protection. Routine local work and ordinary configured local inference need no task, receipt, benchmark, manual pin/hash, backup rehearsal, review, or model-quality approval ritual unless requested by the user or required by a concrete operation-specific risk.
- Keep external-dispatch consent only when data or action crosses the local trust boundary; do not infer consent for that boundary. Do not trigger model downloads, silently broaden permissions, or rewrite runtime data outside a declared migration.
- Keep migration atomicity, recovery, validation, and fail-closed handling only to the extent needed to prevent loss or ambiguous interpretation of authoritative state; avoid redundant manual steps.
- Do not change current product behavior merely because a code path contains the word “legacy” or “fallback”; classify semantics first.
- Do not discard user modifications, untracked work, active plans, or authoritative state.

## Acceptance criteria

1. A reviewed inventory maps each retained gate to a concrete material risk and minimum sufficient evidence; duplicate, stale, routine, and broad gates are removed. Routine local work and ordinary configured local inference have no mandatory task, receipt, benchmark, manual pin/hash, backup rehearsal, review, or model-quality approval ritual unless the user requests it or an operation-specific risk requires it.
2. A reviewed inventory maps every retained compatibility path to a supported migration, historical oracle, security boundary, or current product behavior; all unsupported runtime compatibility paths have an owner task for removal.
3. Supported updates convert old configuration and persisted state before new runtime startup, preserve authoritative records, and report failures without silently opening mixed-format state.
4. Current runtime contracts reject retired aliases and incompatible shapes; no dual-read/dual-write remains outside explicit migration code.
5. MCP schemas, provider packages, generated skills/instructions, and API coverage agree with active capability/action definitions for every supported provider and profile.
6. Current documentation matches generated and observed behavior; historical-only material is clearly labeled and retained only with a traceable purpose.
7. Dead code, duplicate generators, unused dependencies, and unreferenced artifacts are removed only with reference evidence and focused validation. Validation is proportional to changed behavior; routine edits do not inherit broad acceptance, benchmark, or quality-qualification suites.
8. Repository validation and migration/provider checks pass for the final integrated revision; live runtime/provider claims are reported separately from static checks.

## Work decomposition

- Inventory and classify compatibility, generator duplication, document drift, dead code, and dependency residue.
- Establish canonical contract ownership and explicit migration boundary.
- Remove runtime compatibility paths in dependency-ordered slices.
- Consolidate MCP, provider, skill, and instruction generation.
- Reconcile documentation and retire unsupported historic guidance.
- Remove proven ballast, then verify integrated contract, migration, package, and runtime behavior.

## Initial evidence and limits

- The current checkout already has extensive uncommitted work across 128 paths and three active Hub plans. These are not presumed disposable and must be reconciled before overlapping edits.
- Existing source and documentation contain examples requiring audit, including a historical board endpoint, phase/report aliases, old telemetry configuration reads, and a migration guide that still describes a compatibility/degraded runtime path. Search results alone do not establish that each is safe to remove.
- MCP plan tools are not exposed in this session; the repository-supported `tools/hubctl.py plans` / `HubClient` project-plan interface is available and returned the active plan inventory.
