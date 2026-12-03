# Profile-aware execution strategy

**Status:** Design and acceptance criteria. Implementation is under review in draft [PR #17](https://github.com/Harfusha/local-ai-hub/pull/17). Model/task/host qualification and hardware results remain unverified.

**Date:** 2026-12-01

**Source baseline:** `master` at `58f4142b469b6bc0d85d245463ab950a38ecf1a8`

**Follow-up source check:** planning, generation, tuning, cache and scheduling
owners were checked against `master` at
`ba1551efee09f75ac27b64eded36f643c9ba9c6b` for the execution improvements below.
This is a scoped source review, not runtime validation of that revision.

**Scope:** useful task recipes, model capability qualification, capability-driven agent generation, evidence preparation, inference reuse, resource budgets and existing operator surfaces.

## 1. Decision and intended outcome

Make the performance profile influence **how the Hub solves a request**, as well
as which model names, feature flags and concurrency limits it selects.

On a weaker host, the Hub should obtain more value from exact tools, incremental
indexes, reusable preprocessing and compact evidence. Local models should still
handle short semantic tasks for which their quality and execution cost are
appropriate. On a stronger host, more substantial local analysis becomes
eligible. By `high`, the full family of advanced local workflows is available
subject to task qualification and resources; `max` expands their feasible scale
and throughput. Exact work should remain exact on every host.

The controlling rule is:

> Select a qualified execution recipe that satisfies the requested task's
> quality, scope and resource requirements. Use the caller's execution preference
> to choose among suitable recipes and spend additional work only for a concrete
> benefit. When no local execution qualifies, return useful evidence and identify
> the remaining work accurately.

Increasing available compute expands the set of useful local strategies. It does
not establish a target percentage of model calls, make a weak model competent,
or require a larger model for an already solved lookup.

This document specifies target behavior, integration points and acceptance
criteria. It is not a live task board or proof of completion. PR #16 adds the
design; implementation and current verification evidence are tracked in PR #17.

### Relationship to existing work

Use the current master as the implementation base when implementation is
authorized. Recheck overlapping changes from
[release-candidate PR #15](https://github.com/Harfusha/local-ai-hub/pull/15) and
the existing routing, preprocessing and Laya plans before editing their owners.
This proposal extends the
[high/max model-routing design](2026-11-23-high-max-model-routing-design.md)
with task strategy; it does not replace model distribution or invent a new agent
framework.

The live `local_ai_coord` planner interface is not exposed in the environment
used to prepare this PR. Existing tracked plan files were inspected but not
modified. Future work must adopt the relevant authoritative task through the
supported planner interface; the stages below are design dependencies, not a
second progress ledger.

## 2. What exists and what is missing

These observations describe the recorded source revision, not a running host.
The [current model guide](../../MODEL_CAPABILITIES.md) and
[architecture guide](../../ARCHITECTURE.md) distinguish configuration, discovery,
provider readiness and measured quality.

| Existing owner | Observed behavior | Design consequence |
| --- | --- | --- |
| [hardware.py](../../../src/local_ai_hub/hardware.py), `choose_profile` / `PROFILE_OVERRIDES` | Seven profiles already set models, context sizes, features and worker counts. Even `cpu` has configured 7B heavy-code and 9B reasoning targets. A no-GPU host with at least 16 GiB RAM can be classified as `low`. | Neither the profile name nor a configured role proves that a request should execute on that model/device. |
| [operation_contracts.py](../../../src/local_ai_hub/operation_contracts.py), `CAPABILITY_REGISTRY` | Broad semantic actions generally require `balanced`, repository `solve` requires `medium`, and bounded work requires `high`. Compression, route selection and recovery have lower ceilings. | CPU does **not** currently have unrestricted access to `reason` or `solve`. Small semantic assistance needs its own reachable, narrow contract. |
| [router.py](../../../src/local_ai_hub/router.py), `ModelRouter` | Keywords, context length and code markers produce a fast/heavy classification. Model overrides use configured role ranks. | Keep cheap signals, but distinguish task difficulty, evidence scope and measured task competence. |
| [planner.py](../../../src/local_ai_hub/planner.py), `AdaptivePlanner` | Graph confidence and evidence count influence stages. `quality` selects explorer, worker and critic. | Stage selection needs task qualification, a shared budget and evidence of usefulness. Evidence count is not answer completeness. |
| [pipeline.py](../../../src/local_ai_hub/pipeline.py), `LocalAgentPipeline` | Exact direct answers can avoid retrieval models and generation. Lower profiles reduce repeated worker passes. | Preserve these paths and generalize their strategy across entrypoints. |
| [model_policy.py](../../../src/local_ai_hub/model_policy.py), `ModelExecutionPolicy` | Owns payload context, parallelism, thinking and prompt limits. | Keep one owner of concrete inference settings. A new strategy must constrain and use it. |
| [services.py](../../../src/local_ai_hub/services.py), `_resident_optimize`; [service_generation.py](../../../src/local_ai_hub/service_generation.py), `_generate` | Residency and fallback can replace a selected model; fallback filtering uses role ranks. | Every replacement must satisfy the original task's qualification and remaining budget. |
| [model_quality.py](../../../src/local_ai_hub/model_quality.py), [work_contracts.py](../../../src/local_ai_hub/work_contracts.py) | Candidate scoring and reproducible evaluation records exist. Bounded tool work has a stronger, specific qualification contract. | Reuse the evidence infrastructure; do not interpret a tool-inspection qualification as qualification for every semantic task. |
| [prompt_contracts.py](../../../src/local_ai_hub/prompt_contracts.py), [semantic_quality.py](../../../src/local_ai_hub/semantic_quality.py) | Intended capabilities can be inferred from model names; output screening checks shape and evidence overlap. | Prompt guidance and output screening remain useful, but neither proves semantic competence. |
| [generator.py](../../../src/local_ai_hub/generator.py), [features.py](../../../src/local_ai_hub/features.py), [host_hooks.py](../../../src/local_ai_hub/repo_plan/host_hooks.py) | Generated guidance uses configuration-level availability and named-model scopes. Configuration status reports `provider_readiness="not_checked"`; some hooks inject fixed Laya advice. Installed schema metadata can contain the full registered action catalog. | Resolve actual model/task/host capabilities before generating any installed schema, description, skill, instruction, hook recommendation or plugin payload. |
| [preprocess_cards.py](../../../src/local_ai_hub/preprocess_cards.py), [preprocess_controls.py](../../../src/local_ai_hub/preprocess_controls.py) | Cached/deterministic cards precede optional enrichment. The role graph can include foreground fallback models. | Reuse existing phases; prevent small enrichment jobs from escalating into unsuitable heavy inference. |
| [scheduler.py](../../../src/local_ai_hub/scheduler.py), `AffinityScheduler` | Owns admission, queues, reservations, model residency and resource state. | Extend inputs and accounting; do not add a competing scheduler. |

The gap is a common decision about **which strategy is suitable for this task
now**, enforced across the existing pieces. A change limited to model names or
more restrictive feature flags would not meet the request.

The follow-up review also found useful existing machinery to extend:

| Existing owner | Observed mechanism | Required extension |
| --- | --- | --- |
| [autotune.py](../../../src/local_ai_hub/autotune.py), `RuntimeTuner` | Model-name EMA of elapsed/load time and throughput, persisted for residency advice | Use the exact execution identity and workload buckets; distinguish queue/load/inference and uncertainty; supply estimates to the shared planner |
| [cache.py](../../../src/local_ai_hub/cache.py), generation and pipeline caches | Exact caching and single-flight sharing already exist; cancellable generation/stages bypass sharing so one caller cannot cancel another's work | Give pure shared computation its own bounded lifetime and independently cancellable subscribers |
| Existing scheduler, [preprocess_rag.py](../../../src/local_ai_hub/preprocess_rag.py), [resilience.py](../../../src/local_ai_hub/resilience.py) and [vram_balancer.py](../../../src/local_ai_hub/vram_balancer.py) | Affinity/cooldown, resource admission, adaptive RAG batches, pressure signals and circuit-breaker recovery already exist | Coordinate useful batch size, deadlines, device contention and recovery through these owners; do not add another scheduler or global tuning loop |

## 3. Requirements that hold on every profile

1. **Same quality requirement for the same task.** A lower profile may do less
   work, return evidence, or require a caller to finish the analysis. It must not
   silently lower correctness, grounding or completeness requirements.
2. **Useful exact work first.** Reuse fresh facts and gather the smallest evidence
   set needed. Do not scan an entire repository before a one-symbol lookup.
3. **Explicit semantics remain semantics.** Raw search hits do not complete a
   request for an explanation, review or recommendation. A deterministic result
   is complete only when it actually satisfies the requested output.
4. **Model quality and machine speed are separate.** A model may be good enough
   but too slow, fast enough but inaccurate, or unavailable despite configuration.
5. **Higher profiles keep inexpensive paths.** More compute allows additional
   qualified strategies; it does not force additional inference or critic passes.
6. **One budget spans the entire request.** Routing advice, retrieval models,
   generation, nested tools, retries and fallback consume the same allowance.
7. **Permissions remain independent.** Compute capacity does not authorize file
   edits, commands, automation, reservation release or completion claims.
8. **No implicit external executor.** An evidence handoff goes back to the
   calling agent. It does not start a paid cloud request or another agent.
9. **One implementation per decision.** Reuse the existing planner, execution
   policy, scheduler, evaluation artifacts and desktop. Remove superseded
   role-rank and unconditional-stage decisions when their replacement lands.
10. **Resolve capability before promoting it.** Agent-facing installed surfaces
    must derive from one verified installation capability snapshot. Configuration,
    model size and a generic plugin template cannot promote unavailable work.

## 4. Describe the task before selecting a model

Use four workload families. These are semantic demands with bounded scope, not
another set of user-facing hardware profiles.

| Family | Examples | What establishes completion |
| --- | --- | --- |
| Exact operations | Symbol lookup, changed paths, AST relations, structured extraction from an already parsed format, test selection, schema validation | The requested facts or checks, current source identity and declared coverage |
| Bounded semantic assistance | Classify a short passage into supplied labels; extract a few fields from unstructured text; summarize supplied evidence | Qualified task-specific model output, schema/grounding checks and explicit source coverage |
| Grounded analysis | Explain one component, review a scoped diff, compare a small set of implementations, suggest a bounded patch | Qualification for that task and scope; cited evidence; unresolved questions; applicable verification remains separate |
| Complex reasoning | Cross-component invariants, architectural tradeoffs, concurrency diagnosis, broad root-cause analysis | Stronger task-specific qualification and sufficient connected evidence; otherwise an incomplete result/handoff |

Classify using the canonical action, requested output, affected files and
relationships, risk signals, source coverage and required verification. Prompt
keywords and length are advisory inputs. Treat uncertainty conservatively.

Keep these dimensions separate:

- **Reasoning difficulty:** required inference and dependency depth.
- **Evidence volume:** tokens, files, symbols and coverage gaps.
- **Impact:** consequences of an incorrect conclusion or proposed change.
- **Execution cost:** actual model/backend/device, context, queue and resource use.
- **Authority:** read-only advice, a proposal, or separately authorized execution.

A two-line locking change can demand complex reasoning. A large mechanical
rename can remain an exact operation. `complexity="fast"`, a selected small
model, or a short prompt cannot downgrade a detected requirement.

Record modality separately. Vision, transcription, embeddings and reranking
retain their own task contracts, input units and qualification envelopes. A text
classification receipt does not qualify image understanding or transcription.
They still share resource admission and request accounting when used by a
larger workflow.

### Decomposition without a false completion claim

An expensive request may contain cheap useful leaves. For example, a CPU host
can collect changed symbols, trace imports, identify relevant tests and classify
log lines before a concurrency review. It can summarize independent chunks when
each summary is qualified.

Keep the original goal and the dependency between leaves and the final
conclusion. A final cross-file synthesis does not become easy because every file
has a short summary. Return the completed leaves and missing reasoning when the
aggregation is outside local capability. Do not manufacture independence by
splitting a global invariant into disconnected prompts.

### Evidence needs and reusable task products

Make the decomposition concrete in the existing typed task/strategy contract.
For each supported purpose, define the required output, relevant evidence needs,
bounded candidate operations and completion conditions. A scoped explanation
might need an implementation, its relevant caller and the test/configuration
that controls an exceptional case. Source availability and support for a claim
are separate facts; a filled checklist is not proof of completeness.

Use current indexes, graph relations and exact slices to fill those needs before
inference. A missing item triggers a targeted lookup within the allowed scope.
A qualified small model may rank supplied candidates or extract a bounded fact;
its relevance score cannot silently exclude required source coverage, conflicting
evidence or a global dependency. Keep original evidence IDs and decisive source
text available to synthesis rather than relying only on summaries of summaries.

Each reusable leaf records its purpose/contract version, source identities,
qualified execution identity when applicable, typed output, dependencies,
validation outcome and unresolved questions. Store it in the existing evidence,
artifact and content caches. Changes invalidate the affected products and their
dependents; the whole task need not rerun when one independent source changes.
Publish valid partial products through existing progress/results with their
coverage while preserving the original task's incomplete status.

Assess each leaf by its own contract. A difficult parent task does not make a
bounded extraction inherently difficult or remove that independently useful
capability from discovery. Conversely, useful leaves do not authorize their
parent's unavailable `solve`, review or tool loop. Lower profiles reach the
permitted leaves through existing context/exact paths and bounded `assist`.

Use a small, versioned set of supported compositions in the existing planner and
canonical contracts. Qualify the complete recipe, including stopping/assembly,
when it claims a semantic final result; green leaves alone do not qualify that
claim. This is not a public workflow DSL, new DAG engine or parallel registry.

## 5. Behavior of the existing profiles

Retain `cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max`.
Treat their order as the current configuration vocabulary, not a benchmark
ranking for every workload. Actual backend/device and memory accounting always
participate in admission.

| Profile | Default strategy | Useful local AI | Automatic limits |
| --- | --- | --- | --- |
| `cpu` | Exact tools, incremental indexes, deterministic cards, compact evidence and reuse | Qualified short classification, extraction, compression or grounded summary | One bounded generative pass; no automatic heavy reasoning or explorer/worker/critic chain |
| `integrated` | Same foundation, with shared-memory and interactive-load constraints | Qualified small semantic tasks; embeddings/reranking on a genuinely usable accelerator where beneficial | Serial generation by default; shared RAM is counted once; no inference capacity inferred from advertised graphics memory |
| `low` | Deterministic preparation plus selective enrichment | Bounded assistance; broader analysis only through an already permitted action and matching qualification | A CPU-only machine classified `low` still receives CPU-aware admission; no automatic heavy path from RAM capacity alone |
| `balanced` | Exact work plus selective, qualified scoped analysis | Focused review/explanation, selective summaries and retrieval enrichment | No blanket model processing of every search result; multistage work only when useful and budgeted |
| `medium` | Qualified component analysis and repository synthesis within the available evidence envelope | Broader analysis and `solve` where its existing gates and qualification pass | No inference beyond measured context, memory or task competence |
| `high` | Full advanced local workflows within the host's qualified execution envelope | Complex grounded reasoning, cross-file review, architectural analysis, useful verification/refinement passes and separately authorized bounded/tool-assisted work | Task quality, context fit, total budget and current resource ownership control admission; no advanced task family is reserved for `max` |
| `max` | The same advanced task families, with additional measured capacity | Larger connected instances, wider model/context options and greater useful concurrency where the actual host supports them | Extra capacity does not force larger models, longer answers, additional passes or broader authority |

This is a default strategy, not a promise about any particular model tag. A high
profile with only an unqualified small model cannot complete a complex task. A
capable CPU model may be usable for a longer request when the user explicitly
selects a suitable execution budget, the action is available and all quality and
resource conditions pass. Automatic interactive routing must not start that
long-running inference by surprise.

A stronger integrated accelerator can outperform another nominal tier. An NPU
may make embeddings, classification or reranking useful without making
generative reasoning eligible. Report observed devices and providers, including
unsupported or unmeasured states; do not infer them from TOPS or model names.

### High and max share advanced capabilities

`high` is the full advanced profile. Both `high` and `max` can perform qualified
complex reasoning, review relationships across files, analyze architectural
tradeoffs, diagnose a bounded root cause and use the existing permitted tool
and bounded-work workflows. No new advanced action should require `max` merely
to create a feature distinction between the two profiles.

The difference is the size and cost of an eligible instance:

| Dimension | `high` | `max` |
| --- | --- | --- |
| Task families and quality requirements | Full advanced task families with the task's required quality | The same task families and quality requirements |
| Evidence and connected scope | Fits the qualified model/context envelope; reuse retrieval and safe decomposition | Can retain more connected evidence when a larger qualified envelope is actually available |
| Model selection | Choose a model that meets the task and fits current memory/time constraints | More capacity may admit additional qualified models; a larger model is not automatically preferable |
| Execution and concurrency | Serialize or limit concurrent work when that best uses available resources | More useful concurrency or fewer resource-induced waits, only when measured and admitted |
| Tools, bounded work and permissions | Available through the existing explicit gates and task scope | The same authority and operation boundaries |

For the same advanced task that fits qualified routes on both profiles, both
should admit the operation. `max` may process a larger instance or more work in
parallel. A failure on `high` must name the actual missing qualification,
context, time or resource capacity instead of a generic requirement to upgrade
to `max`.

This is parity of supported work, not a promise that every installed model gives
identical answers or that every task fits both machines. A qualified `high`
route can be suitable when an unqualified `max` installation is not. Memory
needed by a particular model or workload remains a real constraint.

## 6. Make small semantic tasks reachable

Add one proposed `assist` action to the existing `local_ai_task` family, backed
by a canonical `task.bounded_assistance` capability and `POST /api/assist`.
This is a future interface design, not an available command in this PR.

The initial contract has exactly three task kinds:

| Kind | Bounded input | Output and constraints |
| --- | --- | --- |
| `classify` | Supplied text and a finite caller-supplied label set | One allowed label or explicit abstention, with supporting source spans |
| `extract` | Supplied unstructured text and a small typed field specification | Requested fields with source spans; missing/ambiguous values remain explicit |
| `summarize` | Supplied text or resolved evidence slices | Short grounded summary preserving important names, numbers, negation and uncertainty; coverage metadata |

Use deterministic parsing first where a known structured format already answers
the request. Do not call a model to extract JSON fields or count matches.

The action can be discovered on any of the seven profiles, but only when the
effective installation manifest contains at least one eligible task kind.
Expose only those kinds and their enforceable scope: a qualified classifier
does not also expose extraction or summarization. Missing qualification or an
unusable host route keeps the affected inference selector out of installed
schemas and recommendations; status, evaluation and recovery remain available.

Use the existing task/context convention for this new MCP action and define its
HTTP fields explicitly in the canonical registry. Do not add aliases to old
HTTP endpoints whose fields already have a different contract. Class labels and
field specifications are bounded data, not an arbitrary prompt or tool DSL.
Ordinary assistance does not require a fabricated Agent OS task/session.

The action receives supplied evidence, never starts an agent loop, never runs
tools or applies edits, and cannot reinterpret an architectural judgment as a
classification. If the input asks for a conclusion beyond the kind's contract,
it returns the mismatch and appropriate next step. Input bounds, semantic task
requirements and output validators are enforced by the service, not just a
system prompt.

Structural validation proves bounded size, permitted effects, allowed labels
and output shape; it cannot prove that a semantic question is easy. A yes/no
label set can still encode a difficult architectural judgment. Keep the task
purpose and evidence envelope in qualification and admission. An ambiguous or
unsupported purpose abstains rather than inheriting permission from a small
schema or a caller's `classify` label.

Keep broad `reason`, `solve`, code-generation, automation and bounded-work
ceilings distinct. Do not lower all of their profile gates to enable these small
tasks. Existing `compress` uses the same admission and budget logic; it remains
compression with its existing output contract rather than a second general
assistance API. Existing recovery actions stay available after a profile change.

For a broad task on a lower profile, the caller uses the already available
`local_ai_repo(action="context")` and exact repository actions to prepare the
evidence. Extend that context result with compact strategy advice: which parts
are locally eligible, which remain unresolved and why. A context request still
returns context; it does not silently start a semantic solver. Its successful
evidence preparation is distinct from completion of the caller's larger goal.
A direct call to an unavailable `reason`/`solve` action retains its canonical
unavailable result and points to this usable evidence path.

Do not repurpose `/api/route` as a new strategy-preview API: its current owner
is the lossless token router. Shared strategy explanations belong in the
existing context, request and capability results, with the new assistance
action supplying only its explicitly bounded semantic outputs.

## 7. One strategy decision across entrypoints

Evolve `AdaptivePlanner` into the shared, inexpensive strategy decision owner,
usable without constructing a repository-solving pipeline. Keep a small typed
decision next to it. Do not leave an old stage planner and a new policy both
independently choosing the execution.

Keep the decision path bounded and inexpensive: consult the precomputed
installation projection and cached observations, then compare only the few
recipes applicable to the request. Do not scan every model/capability cell or
run a model just to choose another one on routine paths. Include planning and
validation overhead in end-to-end measurements, especially for exact and small
tasks where that overhead could erase the benefit.

| Owner | Target responsibility |
| --- | --- |
| `ModelRouter` | Describe the request and provide candidate role/model preferences; no claim that a role rank proves quality |
| `AdaptivePlanner` / shared decision | Select exact work, retrieval, semantic assistance, qualified analysis, or evidence handoff; admit candidate stages against task and budget |
| `RuntimeTuner` and existing performance records | Supply identity-scoped cost estimates and uncertainty from actual observations; never grant semantic qualification or permissions |
| Existing capability registry plus qualification/strategy resolution | Produce one effective installation capability manifest before generation; `FeatureSet` and generators consume its action/task projections without inventing another model-capability authority |
| `ModelExecutionPolicy` | Produce the concrete context, output, thinking and concurrency payload within the admitted envelope |
| `AffinityScheduler` | Atomically admit live resources and preserve queues, ownership, leases and cancellation |
| `LocalAgentPipeline` and service entrypoints | Execute the selected stages, charge the shared budget, validate results and keep coverage truthful |
| Laya | Optional ranking/advice among already eligible alternatives; no permission, quality or budget override |
| MCP, HTTP, async, SDK, CLI and Rust desktop | Translate and display the same backend decision; no independent routing rules |

The decision records the canonical action and task kind, original requested
output and coverage requirement, task family/scope, effective profile, current
policy/configuration generation, actual provider/device candidates, selected
strategy, qualified execution identity/envelope, selected/skipped stages,
reasons, remaining budget and expected result kind. It references existing
evidence/qualification artifacts rather than copying them into every response.
Resource admission is provisional until the scheduler admits execution; a
cached or persisted decision is not reusable authorization for a later call.

Keep qualification state, source coverage and resource admission as separate
fields. Do not display one heuristic `confidence` number as the probability
that the entire task is correct.

### Decision sequence

1. Resolve effective configuration, action contract and requested output.
2. Read fresh cached readiness/qualification/resource summaries. No benchmark,
   model download or large model-based router runs in this step.
3. Reuse a valid answer cache or obtain the smallest useful exact evidence. If
   it satisfies the request, return it with coverage and stop. A qualified cache
   hit is checked before readiness requirements for a new inference.
4. Establish the remaining semantic requirement and eligible task envelope.
5. Remove candidates that lack the necessary qualification, backend support,
   authorized action, context fit or feasible resource/time allowance.
6. Compare the few applicable complete recipes using qualified task outcomes,
   expected end-to-end cost, current residency and the caller's preference.
   Preserve useful completed leaves; do not choose each next model in isolation.
7. Ask the existing scheduler for final resource admission. Its status snapshot
   was advisory; recheck if state changed before execution.
8. Execute bounded stages, validate the output and retain exact evidence.
9. Return an answer, partial evidence, explicit unavailability, or cancellation
   with the remaining work and reason.

If a strong stage is already required, skip an unnecessary small-model scouting
pass. If a single qualified pass suffices, do not add a critic just because the
profile is high. A second pass by the same model is refinement, not independent
verification. Genuine verification still uses the required evidence/commands.

`fast`, `adaptive` and `quality` remain caller preferences within this policy.
`quality` requests the best eligible result within the agreed budget; it cannot
force three stages, bypass qualification or disable an exact complete answer.
Optional Laya advice must earn its cost within the same budget and fall back to
the deterministic decision if unavailable.

### Choose a complete execution recipe

Use the following internal recipe shapes for already permitted actions. Their
purpose, evidence needs, validators, stop/repair conditions and qualification
references belong to the shared contract; installed guidance derives from it.

| Recipe | Appropriate use | Completion boundary |
| --- | --- | --- |
| Exact/cache answer | Fresh facts or a valid reusable answer satisfy the output | Current source/scope and the complete requested output |
| One bounded specialist pass | A qualified small model can finish classification, extraction or another permitted narrow semantic task | Task-specific validation and qualification; no generic tool loop |
| Direct stronger pass | Connected reasoning is required or a small scout would predictably add work | Qualified grounded analysis within the connected evidence envelope |
| Useful leaves plus synthesis | Independent preparation reduces the final task's evidence/cost without losing dependencies | Valid leaves plus separately qualified connected synthesis where required |
| Targeted repair | A named missing source, unsupported claim or invalid output can be corrected | Revalidate affected claims and the original completion requirement |

`fast` minimizes expected time to a valid result, including queue, cold load and
validation. `adaptive` avoids unnecessary expected computation/switching while
meeting the same quality and acceptable latency. `quality` chooses a demonstrated
task-quality improvement within budget; absent such evidence it does not invent
an advantage for extra stages, longer answers or a bigger model. Break comparable
choices in favour of less work and a suitable resident route.

Compare a conditional cascade with a direct stronger pass. Its expected cost is
approximately `small step + P(escalation) * remaining strong-path cost`, including
retrieval, validation and any actual load/switch once. Estimate escalation from
the relevant evaluated recipe/task cases and valid observations, not a model's
self-reported confidence. When evidence is insufficient, prefer a simpler
qualified path rather than experiment on the request or claim a numerical win.

Expected cost only ranks candidates. Every reachable branch remains bounded,
and a recipe that requires stronger synthesis reserves its budget before spending
on optional small-model preparation. Tail latency and false early acceptance
must pass the full recipe's evaluation. CPU's single-call allowance cannot grow
because a cascade or repair would be convenient. Repeated unresolved evidence
or unchanged failure conditions terminate that path instead of starting a loop.

The manifest advertises usable recipe variants and positive examples of their
bounded purposes. An unavailable optional heavyweight variant must not hide a
standalone qualified light variant. The complete advanced recipe still requires
all mandatory stages, end-to-end qualification and the existing action authority.

### Enforce the decision at every inference boundary

MCP discovery is not sufficient enforcement. Direct HTTP, async execution,
pipeline stages, work steps, code assistance, critics, compression, preprocessing,
retrieval enrichment, vision/transcription, automation's model steps, Laya
inference and runtime fallback must use the shared admission result. Preserve
their modality-specific qualification and operation-permission contracts.

Refactor `_resident_optimize`, role-rank fallbacks and preprocessing role graphs
to propose candidates to this owner instead of independently changing the final
choice. Revalidate a different model, quantization, backend, device or materially
different context. A resident 3B model cannot replace a qualified reasoning
model merely because it would respond sooner.

The service creates and validates the decision; accepting a client-supplied
decision object must never bypass admission. Async jobs preserve the original
request and budget, then recheck model/resource eligibility before a new stage.
In-flight policy changes may narrow the remaining work; they do not silently
expand it or erase cancellation/status/recovery access.

## 8. Budget the real end-to-end cost

Use the estimate:

`decision + queue + evidence preparation + optional retrieval models + load/switch + prefill + generation + validation`

Include attempts that fail, same-model refinement, optional routing advice,
critic passes and delegated substeps. Tokens hidden by a provider's thinking
mode still consume generation time and, where reported, the generation budget.

Represent one server-owned request budget with a deadline, remaining model-call
allowance, aggregate input/generated-token allowances and separate resource
constraints. All nested operations charge it; concurrent stages reserve from it
atomically. Queue wait consumes time. Async persistence/restart must not reset
the original deadline or replenish consumed allowances.

Cache-only results consume elapsed time and evidence-validation work but no new
model-call or inference-token allowance. Failed or uncertain attempts still
consume their observed usage; unknown usage cannot replenish an allowance.
Work demanded by this request, including on-demand preprocessing, shares its
budget. Independently scheduled idle enrichment has its own bounded background
job budget and must not be disguised as free work on the foreground request.

The existing `latency_budget_ms` also controls sync/async delivery choices.
Preserve that documented meaning; it is not currently proof of an execution
deadline. Introduce a single documented `execution_budget` contract where
needed, then propagate it into existing timeouts instead of adding a separate
timeout at every layer. Explicit long jobs keep their task/work budgets and
still use the same aggregate accounting and stage qualification.

### Initial interactive calibration targets

The following are **proposed starting ceilings for automatic interactive text
semantic requests**, not measured capacity, promises, or changes made by this
PR. They are not floors: actual qualification, caller limits, provider context
and current resources can only reduce the admitted envelope. Tune them against
the acceptance workloads before adopting defaults.

| Profile | Whole-request time | Maximum generative calls | Maximum packed input per call | Total generated tokens across calls |
| --- | ---: | ---: | ---: | ---: |
| `cpu` | 15 s | 1 | 2,048 | 256 |
| `integrated` | 15 s | 1 | 2,048 | 384 |
| `low` | 20 s | 1 | 4,096 | 512 |
| `balanced` | 30 s | 2 | 8,192 | 1,024 |
| `medium` | 45 s | 2 | 8,192 | 1,536 |
| `high` | 60 s | 3 | 16,384 | 2,048 |
| `max` | 60 s | 3 | 16,384 | 3,072 |

The shared `high`/`max` time, call and input ceilings target a responsive default
interactive request. They are not the maximum supported context or workflow
size of either profile. Explicitly budgeted longer jobs on both profiles use
their measured execution envelope. The provisional output-token difference is
a calibration choice, not a reasoning capability boundary or a requirement for
`max` to produce more text.

These are maxima, not instructions to fill a context or spend every token.
Packed input includes all system/template text, tool schemas, evidence and
other tokens sent to the model. The initial aggregate generative-input ceiling
is the permitted call count multiplied by the per-call input ceiling, reduced
by any explicit lower total allowance. Each call and the aggregate must fit.
Vision/audio requests use their separately measured image/duration and token
envelopes; these text defaults do not silently disable or qualify them.
Account separately for non-generative embedding/reranking/Laya calls in the same
deadline and resource ledger. Bound their batches and candidate sets. Bound the
sum of input across retries as well as each prompt; a request cannot split an
oversized input into unlimited small calls.

Before generation, fit system text, supplied evidence, tool schema when relevant,
answer allowance and provider-required reserve into the **actual** context
window. If meaningful evidence does not fit, narrow the explicitly reported
scope or return partial evidence. Silent truncation is not a complete review.
Provider minimum context allocations are memory costs, not permission to fill
them or spend more tokens than admitted.
Material changes introduced by prompt packing or `ModelExecutionPolicy` require
readmission using the final payload before generation; an earlier estimate
cannot authorize a larger context, extra tool schema or different execution mode.

Short assistance should normally use non-thinking execution when supported and
qualified. Do not rely on a prompt telling the model to think less. A provider
that cannot reliably bound/disable thinking needs a measured suitable variant
or becomes ineligible for that short request. Backend adapters must enforce the
real cancellation/deadline and output limits they advertise.

`quality`, explicit model selection, `force_think` and resident optimizations
cannot raise hard bounds or remove task-quality requirements. A user can request
a longer job through the documented budget path; an `async` delivery choice by
itself is not permission for heavier reasoning.

### Advertise and use the actual execution envelope

The promised context is the intersection of the model's real limit, verified
backend/provider support, current §ModelExecutionPolicy§ and prompt packing,
task-quality qualification at that length, available RAM/VRAM including weights
and KV cache, output reserve, and the request's time/resource budget. Configured
profile targets are **not** capability certificates. In the reviewed code,
§ModelExecutionPolicy.profile()§ caps context above 65,536 tokens and identifies
Qwen2.5 Coder as a 32,768-token route even when §high§ has a 131,072-token
configuration target for its smart tier. The installation manifest and agent
guidance must report effective supported ranges, never the unreachable target.

Use measured input/output buckets, not one static advertised maximum for every
call. A short classification should not pay the memory and prefill cost of a
long-context allocation; a connected analysis can use the largest *qualified,
currently feasible* envelope, or selected exact evidence when the larger
allocation is not worthwhile. Count the system prompt, schemas, retrieval and
output reserve in that envelope. Do not silently drop decisive evidence or
assume that numerical context support proves long-context answer quality.

If a future policy/backend explicitly supports a larger context, qualify its
actual runtime/quantization and memory/latency before exposing it; do not
preserve an old 65K clamp as an unexplained permanent capability tier, and do
not remove the clamp without replacement measurements. An OOM or unexpected
offload should trigger scoped resource recovery and admission changes, not a
false semantic downgrade. Operator limits always remain effective.

### Share identical pure computation with independent cancellation

Extend existing single-flight/cache ownership for pure inference and reusable
evidence products. Share only exact input/source, purpose/output contract,
model/execution identity and compatible access scope. Every caller independently
passes eligibility and budget admission. Similar prompts, mutable tool sessions,
side effects and requested independent second opinions are not identical work.

The shared computation has its own finite admitted execution budget and lifecycle.
Each subscriber keeps its deadline, cancellation and result projection; cancelling
the original caller detaches it without cancelling other valid subscribers.
A late join cannot extend the admitted computation or reset any request budget.
When the last subscriber leaves, request cancellation through the existing
scheduler/backend path. Retain the capacity lease until completion or drain is
acknowledged; a cancellation signal does not itself free memory.

Reserve each subscriber's applicable logical call/input/output allowances and
charge its waiting/validation time. Count actual physical inference and consumed
resources once, with explicit shared-work links in telemetry. Do not turn sharing
into unlimited model calls inside one request or count a reused result as another
performance observation. Request IDs, streaming completion and task status stay
subscriber-specific. Only valid cacheable completed products enter the cache.

Use the same mechanism from generation and pure pipeline stages instead of their
current cancellable-request cache bypass. Tool dispatch, edits, operation receipts
and conversation state retain their existing execution ownership. An explicit
request for an independent assessment bypasses result reuse/coalescing for that
assessment, while still allowing reuse of its exact source evidence.

## 9. Qualify task capability and measure execution separately

Reuse [model_quality.py](../../../src/local_ai_hub/model_quality.py), existing
evaluation harnesses and the artifact store. Extend their records instead of
creating another model registry, database or per-request approval workflow.

Keep two related kinds of evidence:

| Evidence | Identity and scope | What it establishes |
| --- | --- | --- |
| Task qualification | Model digest, quantization, tokenizer/template/prompt and recipe/stop contract, materially relevant provider execution settings, task kind, language/domain, context/output envelope and versioned case set | The observed quality of this exact semantic route for the stated task envelope, including a composed recipe when it claims completion |
| Host performance | Actual device/provider/runtime, available memory limits, execution settings, context/output bucket, concurrency and cold/warm state | Expected latency/resource cost on the host, including uncertainty |

Portable reviewed task qualification may be reused for the same verified
execution identity. Host performance is calibrated locally and is not copied
from a different GPU/CPU. Backend or numerical changes that could affect quality
require requalification; unrelated source edits do not invalidate a model's
entire benchmark history.

Record correctness/grounding, task-specific accuracy or recall, schema adherence,
false positives, missing important facts, invented references and correct
abstention. Keep task-family scores and sample counts; an aggregate score cannot
hide failed concurrency reasoning behind successful easy classifications.

Measure queue, cold load, switching, prefill, generation, total time, peak
RAM/VRAM, timeout/cancellation behavior and actual token counts. Warm throughput
alone is not a latency estimate for a cold route. Do not invent energy figures
when the platform has no reliable energy measurements.

Use held-out labelled cases grouped by repository/task to avoid training or
near-duplicate leakage. Include short difficult cases, long easy cases, negative
cases and missing evidence. Report denominators and uncertainty; repeated runs
of one prompt improve timing observations, not task coverage. Too little data
remains `insufficient_evidence`, even if all observed cases pass.

Existing generic quality floors are a baseline, not proof of task adequacy.
Critical fabricated evidence, unauthorized effects and falsely completed work
are release blockers. Define the task-specific rubric before comparing models;
keep it identical across profiles. Output screening remains a runtime guard,
not a replacement for semantic evaluation.

An unmeasured model can be inspected through the existing explicit evaluation
path. Normal requests must not silently benchmark it, download another model,
or promote it from a name such as `reasoning` or `14b`. Ship reviewed small-task
qualifications where available and reuse them automatically. Offer bounded
host calibration through existing setup/evaluation surfaces rather than making
the operator manually approve every classification.

Invalidate only affected qualification/performance entries when their identity
changes. Cache exact source products independently from model results. A
semantic result cache key includes source/evidence identity, task and output
contract, model/execution identity and relevant policy version. Reuse requires
current task eligibility and the same scope; high semantic similarity alone
does not prove freshness or completeness. A valid cached answer need not load a
model, but it must retain its origin and qualification limits.

Cache eligibility still requires current action permission, valid task
qualification and fresh source/scope. It does not require running providers,
installed weights, residency or free inference memory when no inference is
needed. Changing the requested model/quality identity can invalidate reuse;
temporary provider downtime alone does not invalidate an otherwise eligible
cached result.

### Use runtime feedback through the existing tuner

Extend `RuntimeTuner` with the host-performance identity above, bounded histories
and relevant input/output, concurrency and cold/warm buckets. Persist compatible
observations by execution identity rather than treating a model-name average or
package version as sufficient. Read final packed execution settings from
`ModelExecutionPolicy`. Unsupported, stale or sparse buckets carry uncertainty;
an unmeasured large envelope does not erase a qualified measured small one.

Record queue, load/switch, prefill, generation and validation separately. A final
successful fallback's elapsed time may include earlier failed attempts; do not
attribute all of it to that model or add its load time a second time. Cached and
shared results do not create new inference samples. A timeout is a lower bound
on unfinished work, not a fast success. EMA is not a p95 estimate; keep enough
bounded observations for the tail statistic actually used by admission.

Ordinary observations update performance estimates and ordering among qualified
recipes. They cannot prove semantic correctness, promote a grey capability or
grant a new model/context/quantization qualification. Recipe stopping decisions
must come from evaluated task evidence and applicable validators, never merely
from explorer confidence or an empty model-generated `missing_evidence` list.

Use minimum evidence and hysteresis for performance adjustments within qualified,
operator-approved bounds. Restore the last accepted tuning settings on a material
regression, using the same policy implementation; this cannot restore revoked
qualification or permissions. Normal timing changes affect request-time choice,
not the installed capability generation. Regenerate only when the advertised
contract/envelope or stable compatibility actually changes.

### Model capability semaphore

Maintain a task-capability matrix for **exact model variants**, resolved before
generating installed agent surfaces. A cell represents model identity plus task
kind/purpose, modality, language/domain, evidence scope, output contract and
execution envelope. Store its evidence references and reasons, not just a colour.
The desktop may display a traffic light; machine decisions use typed states.

| State | Meaning | What the agent receives |
| --- | --- | --- |
| Green: eligible | Current qualification supports this bounded task, and an enabled compatible route is usable on this installation | The matching action/subtype, with its actual limits and suitable guidance |
| Amber: conditional or restricted | Only a narrower evaluated scope is supported, or an explicit prerequisite remains unresolved | Promote only a narrower variant whose conditions are satisfied and enforced; that resolved variant is green. Do not promote the broad action or an unmet prerequisite |
| Red: unavailable | Known unsupported task, failed relevant qualification, disabled operation, or incompatible/missing required installation component | No executable selector or recommendation for that capability; diagnostics explain the reason |
| Grey: unknown | Evidence is missing, stale, mismatched or insufficient | No automatic promotion; retain explicit evaluation, setup and diagnostics |

Keep model competence and installation feasibility separately visible so the
user can distinguish a model that cannot do the task from a model that could do
it on a different host. The **effective** green decision requires both, plus
the existing operation/profile restrictions. Model loading/residency and
momentary scheduler admission are treated separately below.

All green work has an envelope. An amber unrestricted review with a qualified
single-function variant must become an explicitly scoped review capability;
it must not rely on prose asking the agent to keep an unrestricted API small.
Missing evidence is grey, not an optimistic amber. A model's confidence in its
own answer is not evidence for changing a cell to green.

### Parameter tiers are evaluation priorities, not capabilities

Use the following **proposed conservative starting policy** to select useful
evaluations. These rows are not benchmark results or universal claims about all
models with the same parameter count. No row directly grants a green state.

| Approximate model size | Initial tasks worth qualifying | Do not promote from size alone |
| --- | --- | --- |
| 0.5B | Very short fixed-label classification, simple field extraction and tightly trained preprocessing | General explanations, broad summaries, review, root-cause analysis, architecture or agent loops |
| 1–1.5B | Specialist preprocessing/file cards, short extraction or transformations matching its training | General chat/reasoning, cross-file analysis or tool use; a preprocessing specialist remains preprocessing-only unless separately qualified |
| 3–4B | Grounded summaries, function-level explanation, bounded comparison and selected small review/test suggestions | Broad architectural review, long connected reasoning or autonomous tool work |
| 7–9B | Scoped review, component explanation, connected analysis and selected reasoning/tool-assisted tasks | Unbounded review, arbitrary long-context reasoning, unrestricted autonomy or automatic final verification |
| 12–14B | The full advanced task families within a measured connected scope; stronger local reasoning where evaluation supports it | Unlimited scope, guaranteed correctness, automatic tool/mutation permission or a requirement for the `max` profile |
| 30B and above | The same advanced task families, testing whether a larger variant improves quality or usable scope enough to justify its cost | A new exclusive feature tier, assumed superiority over a smaller specialist or inferred hardware fit |

Architecture, training, quantization, backend, prompt/template and task domain
can change the outcome. A general 1.5B model and a 1.5B file-card specialist do
not inherit each other's cells. A separately qualified small-model capability
is not permanently forbidden by this evaluation-priority table. Conversely,
calling an unknown model `14b` or assigning it to `reasoning` grants nothing.

The existing name-based `capability_for()` table can inform conservative prompt
defaults or evaluation selection, but must stop being evidence for installed
capability claims. Reuse the existing evaluation artifacts as the authority for
cells. Ship reviewed small-task records and perform bounded host calibration as
part of the supported setup/evaluation flow so useful low-tier AI remains
available without per-request approvals or an all-model benchmark at startup.

### Choose an effective model portfolio before provisioning

A hardware profile is a default preference, not an instruction to install or
keep every named role model. The current §configured_ollama_models()§ in
§tools/setup.py§ collects foreground roles, subagent models, vision and primary
preprocessing into the candidate pull list; setup can narrow it through
§_setup_ollama_models§. Treat the full list as potential routes, **not** a
qualified installation plan or mandatory downloads.

Resolve one small **portfolio of useful routes** for this installation, using
the same task qualifications and actual host measurements as the semaphore:

1. Inventory verified locally installed weights, backend compatibility,
   explicitly configured routes, and only the catalog candidates the operator
   has authorized for evaluation or provisioning. A tag or model-name match
   without verified artifact identity is not interchangeable evidence.
2. Map each supported task envelope to complete qualified routes, including
   model digest, quantization, provider, device, usable context, cold/warm cost,
   RAM/VRAM/KV requirements and any mandatory preprocessing stages. Reuse a
   qualified model for multiple roles when it meets each role's actual contract;
   do not download duplicate weights just because roles have different labels.
3. Compare a bounded candidate set by **useful task coverage and measured
   correctness first**, then total elapsed time, memory pressure, cold-load
   and switching costs, disk/download size and interference with foreground
   work. Use representative task weights or observed task mix with sample
   counts; lack of history must not make rare necessary capabilities disappear.
   Prefer non-dominated alternatives; no invented single universal quality
   score or optimization over an unbounded model catalog.
4. Produce a minimal usable default plus optional alternatives with an explicit
   reason for each: installed and qualified, installed but unqualified, eligible
   to download with consent, or unsupported. The installer and desktop use the
   same manifest; the operator can keep preferred models within their enforced
   competence and resource bounds.
5. Only after explicit download/setup approval, provision the chosen models,
   verify their identities, run bounded host calibration and regenerate
   installation-specific agent outputs. No silent download, model replacement,
   deletion, full benchmark suite or expensive inference at ordinary startup
   or request time. Preserve third-party installations and user overrides.

The portfolio is about **which models are worth having available**, not forcing
all of them resident. The existing scheduler still admits each run, respects
§max_loaded_models§, reservations and real KV-cache/scratch memory, and may use
one qualified model in several roles. On a constrained GPU, fewer well-selected
routes may provide more completed work than repeatedly swapping 3B/7B/9B/14B.
On CPU, a certified small specialist can be useful while a configured 7B/9B
heavy role stays unpromoted and unprovisioned. On §high§ and §max§, keep the same
advanced task families and let measured capacity and task qualification decide
which concrete variant fits.

Do not mistake availability of a larger quantized variant, Blackwell FP4
support, more RAM or a model advertised as long-context for improved quality.
Quantization/backend/context changes need their own applicable qualification.
A new potential model is an optional recommendation, not an immediate runtime
switch. Portfolio reconsideration runs on meaningful installation/configuration
changes or explicit offline evaluation, with hysteresis against small measured
differences; routine workload fluctuations change request-time selection only.

### Resolve one installation manifest before generation

The order is mandatory:

1. Read the effective configuration, actual hardware/backend support and
   verified installed model identities.
2. Resolve their current task qualifications and host performance envelopes.
3. Intersect these with canonical operation requirements and operator/profile
   restrictions to build one effective installation capability manifest.
4. Project that manifest for the connected provider's supported integration
   surfaces and any applicable workspace restrictions.
5. Generate and validate schemas, skills, instructions, hooks and installed
   plugin payloads from that single projection before activating them.

Generation checks installation prerequisites and publishes a bounded contract
that the host can serve for a valid future request. Supplied labels/input,
current source evidence, required task/session bindings, explicit delegation,
file/command scope and operation-specific authorization remain request-time
preconditions. Their absence before a request exists neither hides an otherwise
supported capability nor grants permission in advance. Encode these requirements
in the published contract and enforce them when the operation is called.

Generators must not trigger model downloads, broad benchmarks or speculative
inference to fill missing cells. Use existing cached evidence and bounded
readiness checks. On first setup without sufficient evidence, publish useful
deterministic/diagnostic/recovery functions; activate semantic functions after
their setup and qualification complete. Installing a named model alone does
not complete qualification.

The manifest is a derived local snapshot using existing state/artifact ownership,
not a second hand-maintained registry or a host inventory committed to Git.
Record a schema/generation identifier, relevant config/policy/contract identity,
actual model/provider/device identities, per-action/task envelopes, qualification
references, eligibility/reason and provenance/freshness. Keep transient queue
state out of this stable identity. The existing agent-host capability records
describe supported events/hooks/permissions; intersect them when needed, but do
not reinterpret those records as model qualification.

For a model-backed capability, at least one complete supported route must
satisfy its requirements. For a multistage route, every required stage must
qualify and fit a feasible combined execution budget; a collection of unrelated
green cells does not establish a viable workflow. Do not generate independent
model and task-kind lists that imply every model can execute every kind.

Apply projection to every **positive agent-facing claim**, including:

- MCP tool/action enums, task-kind enums, optional model-backed modes, live
  descriptions, examples and installed `x-operation-contract` metadata.
- `SKILL.md`, reference files, companion skills, agent profiles, workflow
  recipes and managed AGENTS/CLAUDE/GEMINI instructions.
- Session, prompt and subagent hooks that suggest actions or trigger optional
  model work, including Laya recommendations.
- Installed provider-plugin manifests, skill payloads, commands, descriptions
  and cached copies that the host actually loads.

Filtering only an enum is insufficient when a description, hook or copied
companion skill still says to call the removed action. Remove unconditional
semantic-second-pass instructions: each recommendation must match an eligible
task variant and the request strategy. A hook's ability to call the Hub does
not establish that Laya or a reasoning model is available.

Preserve useful deterministic functionality at the smallest boundary: search
without model summaries, retrieval without reranking, and task status/result/
wait/cancel without new inference submission. Remove an empty family only when
none of its actual operations remains usable. Do not disable deterministic
planner or verification hooks merely because an optional model is unavailable.
Cached semantic outputs may remain accessible through the existing artifact or
known-result paths without promoting unavailable new generation.

For example, on a hypothetical CPU installation with a qualified 0.5B
classifier, expose exact tools and the qualified `assist:classify` variant.
Do not include `assist:summarize`, `reason`, `solve` or model-review recipes
unless separate routes qualify. Adding a 1.5B preprocessing specialist can make
its file-card operation eligible without changing the reasoning surface.
`high` and `max` retain the same advanced task families when their routes qualify.

### Stable capability, live admission and publication

A green installed capability means the host can serve its stated envelope; it
does not promise a free GPU at every instant. A non-resident model with a
verified, authorized and budgeted cold-load path can remain green. Queue pressure,
temporary GPU reservations and brief provider outages belong to live status
and request admission, not repeated regeneration of all skills/plugins.
Sustained loss of a required backend or a confirmed removal/incompatibility
revokes the affected capability and requires a new installed generation.

Refresh on relevant model installation/removal/replacement, quantization,
qualification or task-envelope change, backend/device compatibility change,
operator/profile/policy restriction, or contract/generator/provider-adapter
change. Invalidate only affected decisions and outputs. Unrelated source edits
and one slow request must not trigger broad regeneration.

Stage all outputs from one manifest generation and validate cross-references,
schema variants, descriptions, hook recipes and provider size/format limits
before publication. Publish a complete managed generation within the Hub, then
activate each provider through existing installation ownership, locking and
recovery machinery. Preserve user-owned settings and custom instruction blocks.
Do not claim a filesystem transaction across unrelated external provider files;
report each provider's observed active generation or failed/pending activation.

Provider caches must include the effective generation/content identity, not
only the plugin release version. A model removal at the same Hub version must
not leave an old plugin recommending that model. Verify the payload the provider
actually loaded; an installer exit status or equal version string is insufficient.
Use a supported schema/instruction refresh where the client offers one. Otherwise
report a pending reconnect/restart accurately; already loaded instructions
cannot be assumed to have changed when a file was rewritten.

Capability withdrawal takes effect in service admission immediately, including
direct HTTP/internal paths. Stale sessions cannot authorize a revoked route,
and an error should identify the capability change and usable next action
without encouraging repeated retries. If generation fails, retain the last
complete published files but mark stale activation accurately; revoked actions
remain blocked. Existing job recovery remains available.

Keep portable repository/provider bundles reproducible and host-independent.
`tools/sync_provider_docs.py` continues to use explicit repository defaults and
the source catalog without probing the developer's PC. These are templates and
source documentation, not active claims about a user's installation. Every
installed route, including packaged plugins and companion skills, must receive
the host-filtered payload. A portable bootstrap may advertise only the verified
deterministic/discovery path until that payload exists; installing a generic
bundle must not bypass host resolution.

Reuse [generator.py](../../../src/local_ai_hub/generator.py), the canonical
capability registry and [live descriptions](../../../src/local_ai_hub/mcp_tool_descriptions.py),
[host adapters](../../../src/local_ai_hub/repo_plan/host_adapters.py),
[host hooks](../../../src/local_ai_hub/repo_plan/host_hooks.py) and
[setup](../../../tools/setup.py). Use existing
[installation ownership](../../../tools/install_ownership.py) and
[update transactions](../../../tools/update_transaction.py) for managed writes.
The generator consumes the common decision; it must not introduce another
model router or its own green/amber/red table.

## 10. Preprocessing that helps weaker machines

Increase reliance on useful prepared data, not unconditional CPU activity. Reuse
the current inventory/hash/index/card phases and content-addressed caches.

### Deterministic preparation

Prioritize changed or requested paths, source identity, AST/symbol/import facts,
lexical indexes, exact relationships, deterministic cards and compact context.
Use the existing demand/fairness scheduling to make the first useful context
available quickly. Reuse valid content and parse products across worktrees.

Avoid global invalidation, repeated full-tree hashing, redundant scans and
unbounded context materialization. Invalidate affected dependents when a relevant
source or tool/schema version changes. Missing/unsupported parse coverage stays
visible; a lexical fallback must not claim complete AST coverage.

### Optional semantic enrichment

Apply qualified models only when a semantic product is likely to be reused or
needed by the current task. Prioritize active areas, cache misses and evidence
gaps over summarizing every file. Defer broad enrichment until the existing
operating mode and resource budget allow it.

The primary/draft/refiner graph and fallback candidates must stay inside the
admitted task family, model set and budget. Failure of a small file-card model
must not automatically load a 7B/9B foreground model. Preserve the deterministic
card, mark enrichment deferred/failed and use the existing bounded retry/backoff
mechanism. Missing enrichment is not missing exact source evidence.

Generated cards retain provenance and remain advisory. They do not become
authoritative facts through repeated caching, nor may a generated summary erase
contradictory source evidence.

### Shared resource policy

Budget CPU, memory and I/O as well as GPU use. Deterministic does not mean free.
Do not increase worker counts on a weak machine merely because its strategy
uses more deterministic evidence.

Interactive work has priority. Background enrichment yields at a bounded
checkpoint and resumes without repeating completed phases. Preserve the distinct
exclusive preprocessing mode: its higher limits remain configured ceilings
subject to actual host capacity, not automatically active normal-mode defaults.

An external exclusive GPU reservation blocks new GPU work. Small deterministic
CPU work may continue only within the existing operating mode and a separately
available CPU/memory/I/O allowance. Do not globally enable
`cpu_runs_during_foreground`, release another owner's reservation, or treat CPU
inference as harmless background work.

The scheduler remains the sole resource-admission owner. For integrated/Apple
memory, avoid counting the same physical pool as both free RAM and free VRAM.
Account for weights, the KV cache at the admitted context/output size, backend
scratch space, concurrent work and measured host headroom. Do not sum multiple
GPUs as one memory pool unless this exact backend/model route supports and
qualifies that placement.
For NPU routes, verify the actual supported provider/model operation; detection
alone cannot authorize heavier generative workloads.

### Useful throughput without repeated model switching

Feed the existing scheduler the same qualified candidates, workload estimates
and remaining deadlines used by the planner. Extend its affinity, cooldown and
fairness rules with expected completion time: keeping a suitable model resident
can save loading, but must not starve a request that needs another model or miss
its feasible deadline. Preprocessing must not repeatedly evict a useful
foreground model. Respect the configured resident-model limit and actual weights,
KV cache and working-memory cost; do not assume several models fit together.

Prewarm only within an already permitted operating mode when current demand or
observed reuse justifies the load. Prioritize reusable products needed by active
tasks and retain completed leaves through preemption. Track later reuse and
unused enrichment so persistent low-value warmup loses priority without hiding
unindexed coverage. Background predictions never become a reason to run an
otherwise unavailable operation or download a speculative model.

Within existing embedding/reranker and preprocessing queues, group compatible
work by execution identity and input size. Bound batches by total tokens/length,
estimated memory and maximum hold time as well as item count. Dispatch a short
deadline request without waiting for a full batch. Preserve item identity/order,
individual errors and valid completed products. Use only supported, qualified
backend shapes; static OpenVINO/NPU batches keep their required shape/padding.
Do not concatenate unrelated generative requests into one prompt. Generative
concurrency uses independent admitted requests and supported backend execution.

Treat CPU threads, RAM, I/O and actual accelerator memory/device pools as shared
resources. Distinct CPU/GPU/NPU paths may overlap when measured contention and
the current operating mode permit it. Different device names do not prove
independent memory, driver or host-CPU capacity. Preserve explicit foreground and
exclusive-owner restrictions rather than globally enabling background work.

Use existing pressure signals, capacity leases and circuit breakers to reduce
new concurrency/batch size and defer lower-priority work before repeated failures.
A memory/resource failure constrains the affected execution shape/pool, not the
model's semantic competence or every unrelated device. An actual backend outage
is shared by callers of that backend so queued requests cannot each start their
own retry/fallback wave. Recover through existing bounded probes and sustained
successful observations before raising concurrency within approved limits.
Do not free an active lease early, silently truncate evidence or run a new tuning
loop that competes with the scheduler.

## 11. Degradation and results

Preserve the requested task when a route cannot run. Return exact evidence,
completed substeps, coverage gaps, remaining analysis and a useful next action.
An evidence package for a requested semantic review is an incomplete review.
It must not become `success=true` merely because collecting files succeeded.

Map the following distinctions into the existing result/error contract:

| Situation | Required behavior |
| --- | --- |
| No qualified task route | Explain the unmet capability; return useful evidence; do not loop through smaller models |
| Model/provider unavailable | Preserve the actual unavailable/retryable state; do not claim the model ran |
| Resource busy, reservation active or ownership unknown | Report the scheduler reason; wait only within the remaining budget; preserve useful CPU work when permitted |
| Context or deadline does not fit | Report the scope/cost limit; do not silently drop decisive evidence or reset the deadline |
| Model output invalid, unrelated or insufficiently grounded | Reject the semantic result; retain exact evidence; allow only a separately eligible bounded retry |
| User cancellation | Cancel queued and active work; never start a fallback afterward |
| Profile/configuration changed during a job | Retain recovery controls; readmit subsequent stages under the current limits |
| Unknown outcome of a mutating operation | Reconcile existing operation state under its contract; no automatic replay or native bypass |

Use existing `terminal`, `retryable`, error identity, cancellation and incomplete
semantics rather than inventing a competing status vocabulary for each adapter.
Read-only evidence preparation is useful progress, not permission to bypass a
denial on a different operation. No fallback changes an advisory result into a
verification receipt.

CPU fallback, another provider, another model or an altered quantization is a
new execution candidate. It requires matching task competence and performance
evidence within the remaining budget. If only GPU performance is known, do not
silently move a heavy request to CPU and make it take minutes.

Repeated small passes cannot stand in for a missing strong reasoning route.
Bound attempts and use the current circuit-breaker/cooldown mechanisms. Track
latency degradation with a small moving history and hysteresis; do not switch
profiles after one slow request or rebuild all indexes when a profile changes.

### Repair only the unresolved part

Map validation findings into the shared planner's next step, preserving the
existing public result/error vocabulary. A missing-evidence hint from a model is
only a candidate lookup within scope, not authority to widen the request.

| Observed finding | Suitable next step |
| --- | --- |
| Identified missing source or relationship | Fetch that exact evidence; retain already valid products |
| Safely normalizable format error | Normalize deterministically, then revalidate without changing meaning |
| Unsupported claim, wrong field or conflicting condition | Recheck original source; repair that item with a qualified route, or retain the unresolved result |
| Insufficient connected reasoning | Use a suitable stronger recipe if the remaining budget permits; do not repeat an incapable small model |
| Backend/resource failure | Use existing scoped recovery/admission; semantic critique cannot repair an OOM |

After repair, revalidate affected dependents and the original output/coverage
requirement. Preserve correct fields while checking whether the correction changes
another conclusion. The existence of a citation proves neither entailment nor
semantic truth; use qualified task evaluation and genuinely applicable checks.
Commands/tests remain actual separately authorized verification, not model claims.
No new evidence, repairable defect or suitable alternative means stop that path.
The same request budget covers all work; do not restart explorer/worker/critic
or create a second generative allowance for a CPU request.

## 12. Operator and agent experience

Use the existing native desktop Models, request-detail and preprocessing views.
The Python service owns decisions; Rust renders them. Avoid another dashboard,
parallel policy editor or mandatory wizard.

The normal controls remain an automatic/manual hardware profile, the current
execution preference and a request's time allowance. Advanced details expose
effective limits and existing explicit overrides. Do not require the user to
tune a matrix of every model, stage and task family to get useful defaults.

The useful request explanation answers:

- What was requested, what task/scope the Hub recognized and which strategy ran?
- Which exact facts/cache entries were reused, and which model/backend/device
  actually ran, if any?
- Why was a model chosen, skipped or declined? Was the issue quality, missing
  weights, budget, memory, provider support or resource ownership?
- What was completed, what remains unresolved, and what does the caller need next?
- How did estimated and observed queue/load/prefill/generation time and budget
  consumption compare?
- Which recipe and reusable leaves were selected; what named gap justified a
  lookup, repair or escalation; and what made the final output complete?
- Which physical computations were shared, which model loads were avoided, and
  did background preparation subsequently help a real request?

Show `configured`, `installed`, `qualified`, `ready` and `admitted` as distinct
states. Unknown is not zero, fast, idle or qualified. Continue existing live
request events for planning, evidence, queueing, model execution, completion and
handoff. Emit concise reasons rather than copying the entire policy into every
event. Use the existing trace/artifact stores and retention rules.

Show the model/task semaphore and the effective installation decision in the
existing Models view. Give each unavailable/unknown cell its actual reason and
the appropriate setup/evaluation path. Also show which capability generation
each provider has activated and whether a refresh is pending.

Generate installed instructions from the canonical registry projected through
the effective installation manifest. CPU instructions should recommend exact/
context tools and only eligible bounded assistance. They must not require a
hidden `solve` action or repeatedly ask an unavailable small model to finish a
complex task. Update the canonical generators and preserve the distinction
between portable provider snapshots and host-filtered installed outputs.

## 13. Implementation sequence after approval to implement

Each stage below is a coherent change with an acceptance boundary. The supported
project planner owns progress, dependencies and completion state.

Implementation was explicitly authorized on 2026-12-02. At integration revision
`9d8d09dc`, stages 1 and 4 are partial (routing/planning corrections and bounded
assistance); stage 2 adds an evidence-bound bounded-assistance matrix, but does
not yet cover the full model portfolio; stage 3 updates portable provider
guidance and static contracts, but does not yet filter every installed plugin,
hook and cache; stage 5 covers bounded-assistance admission/cache only. Stages 6
and 7 remain open. Stage 8 has no real-model or host calibration evidence, so
the implementation is not production-complete. This status is a source review,
not an acceptance receipt.

The current bounded-assistance evidence reader requires schema version 2,
matching host and output-schema identities, and a future timezone-aware
`valid_until` on both the task qualification and host measurement. Missing,
invalid or expired dates cannot enable a route. This describes the current
reader only; it does not establish a supported calibration workflow or verified
model qualification.

Reranking now has an evidence-bound route and a separate verified runtime
readiness state. Without matching evidence and a verified local load, RAG keeps
its original retrieval order. The current snapshot verification caps total
input at 2 GiB and 8,192 files; larger snapshots remain unqualified by this
implementation. The offline candidate benchmark uses an isolated labeled
source corpus and does not provide held-out generalization or measured peak
memory; its report does not qualify a model or write live evidence.

Host binding combines OS machine identity with hardware details. Cloned system
images can share OS identity, and cross-platform behavior remains to be measured.

Every bounded-assistance route also requires the current prompt contract ID in
both its qualification and host measurement. A receipt for an earlier prompt
does not qualify the current task, even when the model digest is unchanged.

Host measurements must also identify the exact task kind, purpose, language,
qualification receipt and context envelope. Measurements for a different task
or a smaller context cannot qualify the route. Older incomplete evidence stays
unknown until it is replaced by a matching measurement.

Optional repository search summaries use the bounded-assistance summary
contract with purpose `repository_search.v1`, a matching prompt contract and
explicit wildcard-language qualification. Search remains usable without the
summary. The summary is advisory; its source coverage records omissions and
truncation, and ambiguous source spans reject the summary. Qualification and
host measurements still require actual evidence; no default model is certified.

| Stage | Work and primary owners | Acceptance boundary |
| --- | --- | --- |
| 1. Shared task/decision contract | Evolve `planner.py`; use `router.py` descriptors; define task families, evidence needs, typed leaves, a small set of recipes and a shared budget | Decisions preserve scope and quality, reuse valid leaves and choose between direct and composed work rather than mandatory stage chains |
| 2. Qualification, portfolio and installation manifest | Extend `model_quality.py`, existing evaluation artifacts, runtime identity and performance records; select a bounded useful installed/download-consented model portfolio and resolve canonical action/task eligibility | Exact model/task evidence and host support produce one manifest before generated surfaces; no unqualified route, role alias, config-only context or speculative model pull grants green |
| 3. Manifest-driven generation and discovery | Wire `features.py`, `operation_contracts.py`, `generator.py`, live descriptions, host adapters/hooks and setup/plugin payload/cache publication | Every installed schema, metadata field, skill, instruction, hook and plugin recipe exposes only eligible variants; portable catalog generation stays host-independent |
| 4. Narrow semantic assistance | Add `assist` capability/action, HTTP/service path and adapter projection using the common manifest | CPU can complete qualified small tasks; only eligible task kinds are advertised; unrestricted reasoning and work remain separately gated |
| 5. Unified runtime enforcement and reuse | Wire all model-bearing service/pipeline/work/retrieval/modality/Laya paths, `model_policy.py`, async/fallback and existing pure computation caches | Current eligibility and shared budgets govern every stage; named-gap repair, safe subscriber cancellation and truthful completion replace local bypasses and unconditional repeats |
| 6. Preprocessing and resource integration | Constrain role graphs; extend existing `RuntimeTuner`, scheduler, cache/batch and recovery owners | Identity-scoped estimates, useful residency, deadline-aware batches and measured device contention improve throughput while protecting foreground work and bounded recovery |
| 7. Operator surfaces | Extend existing Models/request/preprocessing views and telemetry with semaphore reasons and provider-generation activation | UI/CLI/MCP/HTTP describe the same decision, qualification limits and actual activation state |
| 8. Qualification-driven default rollout | Run the scoped matrix below on actual target hosts; tune provisional limits and portfolio choices; migrate superseded settings once | All seven profiles have evidence status; useful CPU assistance, advanced `high` work, real context bounds, host calibration, effective provisioning and unnecessary handoffs are measured; `high`/`max` retain capability parity |

Rollout must include at least one supported, recommended CPU assistance route
that passes real task-quality and host-latency acceptance. Shipping only
`unqualified` responses on every lower-profile default does not satisfy this
design. Reuse reviewed task evidence and perform bounded host calibration once
per relevant identity through existing setup/evaluation surfaces; do not add
per-request approval or a new mandatory setup wizard.

Stages 1 and 2 establish the capability snapshot before stage 3 generates any
installed semantic surface. Stages 3, 4 and 5 ship together for a usable,
consistently advertised bounded-assistance path. Preprocessing integration
precedes changing its automatic enrichment defaults. Operator surfaces and
generated guidance ship with the behavior they describe, not in a later cleanup
that leaves users with inconsistent instructions.

Preserve existing configuration precedence and explicit operator restrictions.
Keep physical profile defaults in `hardware.py`, inference payload limits in
`ModelExecutionPolicy` and live resource ownership in the scheduler. Consolidate
obsolete stage, role-rank and fallback policy at cutover. If persisted settings
need conversion, use a one-time migration and one canonical reader afterward;
do not keep permanent legacy branches or dual policy engines.

Do not turn an explicit old preference into a qualification bypass. Preserve
model choices as preferences subject to task eligibility and explain any newly
ineligible choice. Migrate only affected settings/state; retain unrelated exact
indexes, canonical project data and ongoing recovery records.

## 14. Acceptance matrix

These are future tests/measurements, not claims that they ran for this PR.

| ID | Scenario | Required observation |
| --- | --- | --- |
| A01 | CPU exact symbol lookup with a fresh index and a reasoning model installed | Correct exact answer; zero generative, embedding, reranking or Laya calls for this fully solved exact path |
| A02 | Qualified short classification/extraction on CPU | Valid grounded result within the declared input/output/deadline envelope; no heavy model load |
| A03 | CPU semantic task with no backend or qualification | Exact evidence remains available; semantic work is explicitly incomplete/unavailable |
| A04 | No GPU, 32 GiB RAM, auto profile `low` | Actual CPU admission still prevents accidental heavy inference; profile-name checks cannot bypass it |
| A05 | CPU request for broad concurrency diagnosis | Exact diff/dependencies/tests are collected within budget; unresolved global reasoning is handed back |
| A06 | Strong GPU exact query | Same facts and coverage as A01; no extra model calls merely because the profile is higher |
| A07 | High/max host with a weak or unqualified installed model | Complex reasoning remains ineligible despite memory capacity or the configured role name |
| A08 | Qualified high-tier component analysis | Appropriate stronger local analysis runs and meets the task rubric within measured resources |
| A09 | Resident small model is faster than the required qualified route | It substitutes only if independently eligible for the original task; otherwise no quality downgrade |
| A10 | `quality`, explicit model, `force_think` or `complexity="fast"` on a weak host | None bypasses task eligibility, aggregate budgets or current resource bounds |
| A11 | Long mechanical input versus short migration/locking question | Cost and reasoning demand are distinguished; no classification based solely on token count |
| A12 | Small preprocessing model fails | Deterministic card survives; bounded retry/defer; no automatic heavy foreground fallback |
| A13 | Repeat preprocessing on unchanged content | Valid parse/index/card products are reused; no redundant model enrichment of already-complete work |
| A14 | A dependency, model identity or prompt contract changes | Only affected products/qualifications become stale; unrelated exact products remain reusable |
| A15 | Foreground load arrives during enrichment | Background work yields within the documented checkpoint bound and resumes without restarting completed phases |
| A16 | External exclusive GPU owner or uncertain resource ownership | No unauthorized GPU activity/release; separately admitted exact CPU preparation remains possible |
| A17 | Shared-memory pressure or stale device telemetry | Conservative admission; no double-counted capacity, false readiness or silent evidence truncation |
| A18 | Deadline exhausted during queueing, retry, critic or async restart | No budget reset or new inference; explicit incomplete result with reusable evidence |
| A19 | Cancellation during generation or queued execution | Work stops according to the backend contract; no subsequent fallback/enrichment starts for that request |
| A20 | Worker and critic use the same model | Additional pass is reported as refinement; it does not create independent verification evidence |
| A21 | Laya unavailable or suggesting an ineligible candidate | Deterministic strategy stays controlling; no extra permissions, budget or model qualification |
| A22 | Equivalent MCP, HTTP, async, SDK/CLI/desktop and internal requests | Same canonical task/quality admission and reasons; direct/internal paths cannot bypass discovery ceilings |
| A23 | Profile downgrade during an existing work order | Recovery/cancel remains usable; each new inference stage is readmitted without expanding scope |
| A24 | Invalid/unrelated model output or successful partial leaves | Original semantic goal remains incomplete; no fabricated successful review or global conclusion |
| A25 | First-use model is unmeasured; NPU is present but unsupported | No silent benchmark/download or claimed NPU inference; bounded explicit qualification remains available |
| A26 | Explicit longer CPU request with a suitable qualified model | Admitted only if the action, user budget, quality envelope and actual resources all permit it |
| A27 | Cached semantic result from stale source or incompatible identity | Cache cannot bypass freshness, task scope or qualification; a valid exact-match result can return without loading a model |
| A28 | A timed-out mutation has unknown outcome | Existing reconciliation contract is preserved; no performance fallback replays the operation |
| A29 | Vision, transcription or retrieval route is offered a text-task qualification | Qualification is rejected for the wrong modality/task; genuine modality-specific routes retain their permissions and shared resource budgets |
| A30 | An advanced task fits qualified routes on both `high` and `max` | Both admit the same operation family and required quality; `max` may admit larger instances or useful concurrency, but `high` is not rejected solely to reserve advanced features for `max` |
| A31 | CPU with only a qualified 0.5B classification route | Exact tools and only the eligible `assist:classify` variant are promoted; summary/reasoning/review recipes are absent from every installed surface |
| A32 | A 1.5B preprocessing specialist or an unknown model named `14b` | Only exact qualified tasks become eligible; parameter count, assigned role and another model's records cannot grant green |
| A33 | Configured heavy model is missing or incompatible with this PC | No matching inference selector, description, installed metadata, skill, example, hook recommendation or plugin recipe promotes it |
| A34 | Amber broad capability with a qualified constrained variant | Only the enforceable green variant is advertised; unsupported model/task combinations and out-of-envelope requests remain rejected |
| A35 | Laya unavailable or unqualified while Hub MCP is available | Hooks and companion skills do not mandate Laya/model work; deterministic planning and useful recovery hooks remain available |
| A36 | Compare all installed outputs for one manifest generation | Schemas, live descriptions, `x-operation-contract`, skills, managed instructions, hooks and actual plugin payloads agree on eligible action/subtype envelopes |
| A37 | Model/profile/qualification changes without a package-version change | Effective manifest and provider caches refresh by generation identity; stale loaded instructions are detected and cannot authorize revoked inference |
| A38 | Generation or one provider activation fails midway | Last complete managed files and user-owned settings survive; actual per-provider activation is reported; revoked work stays blocked |
| A39 | GPU busy or a qualified model cold but startable | Live status/admission reflects the constraint without regenerating skills/plugins on each queue/residency transition |
| A40 | Portable provider snapshots generated on different development hosts | Outputs remain reproducible without host probes; installed plugins still receive their own host-filtered payload |
| A41 | No qualification snapshot at first setup, then a supported small route is qualified | Initial exact/diagnostic/recovery surface works; the next coherent generation adds only the newly eligible assistance; no all-model startup benchmark or fabricated green |
| A42 | Direct HTTP, internal call or stale MCP client requests a revoked/hidden capability | Service enforces current eligibility and reports a meaningful capability-change result; existing-job recovery remains usable |
| A43 | Installed route qualifies, but a future request's labels, task binding or operation scope do not exist yet | The supported constrained capability remains discoverable with required fields/preconditions; each call validates them and receives no advance operation permission |
| A44 | Release evaluation across `cpu`, `integrated`, `low`, `balanced`, `medium`, `high` and `max` | Each profile has an explicit reference configuration and evidence status for its supported work; contract simulation is distinguished from actual host measurements; untested rows remain unverified |
| A45 | Two materially different hosts share a profile, with workloads crossing their measured feasibility boundary | Host-specific calibration changes the feasible envelope or route where required; performance is not borrowed from the other host and explicit operator limits remain respected |
| A46 | A qualified alternative can complete the original task within the same scope and budget | Paired measurements expose avoidable hiding, rejection, handoff or inferior selection; the policy selects according to `fast`, `adaptive` or `quality`, accounting for cold/warm costs and uncertainty |
| A47 | A scoped explanation lacks the test/configuration showing an exceptional condition | A targeted exact lookup supplies the missing source; a qualified explanation preserves the exception without a broad scan or unnecessary model escalation |
| A48 | Several independent semantic leaves are reused, then one source changes | Only the affected leaf and dependent synthesis are invalidated; original evidence and global dependencies survive; completed leaves alone cannot complete an unqualified global diagnosis |
| A49 | A useful small specialist task and a connected task with frequent cascade escalation run on the same host | The first can use the specialist; the second can go directly to the stronger route; recipe choice respects preference, full quality evidence, remaining budget and high/max parity |
| A50 | An otherwise useful result contains one unsupported claim or reversed condition | Applicable validation identifies the issue; bounded repair targets it and rechecks dependents; repeated unresolved defects stop without replaying the whole pipeline or inventing a verification receipt |
| A51 | Ten identical pure inference requests include cancellation of the original caller and expiry of other subscribers | One physical computation serves the remaining eligible subscribers with independent limits/status; a separate all-subscribers-cancel case drains through the backend without early lease release or budget extension |
| A52 | Requests differ in source/execution identity, include mutable tool state, or explicitly require separate assessments | Incompatible or effectful work is not coalesced; an assessment requiring a new run does not reuse a previous answer; same-model repetition remains refinement rather than independent verification |
| A53 | Runtime observations mix cold/warm runs, input sizes, queue delays, failures, shared results and a changed backend | Correct identity/bucket attribution avoids double-counted load and fictitious throughput; uncertainty stays visible; timing samples cannot promote semantic qualification or trigger per-request manifest regeneration |
| A54 | Mixed short/long retrieval and preprocessing inputs compete with interactive requests, including a static-shape backend | Size/deadline-aware supported batches preserve item identity, output coverage and errors; useful throughput improves without violating memory, foreground p95 or the original deadline |
| A55 | Alternating workloads need two qualified models while background enrichment is pending | Measured affinity reduces unnecessary load/switch work; required models and feasible deadlines are not starved; prewarm and residency remain inside permitted capacity and operating mode |
| A56 | Memory pressure or backend outage affects many queued jobs while another independent eligible path remains usable | Shared scoped admission/recovery prevents duplicate fallback waves, reduces new concurrency and preserves unrelated work; bounded probes restore progress after stability without granting new quality claims or permissions |

| A57 | CPU or constrained-GPU setup with many configured role/subagent models but only a few useful qualified routes | A bounded portfolio provides useful certified local tasks and deterministic coverage without downloading all named heavy models; downloads require operator consent and user-owned models are preserved |
| A58 | Several roles share one eligible digest while an alternate quantization/provider has different measured quality or cost | The portfolio deduplicates identical weights, retains only actually qualified variants for each task, and chooses a suitable route within disk/memory/load budgets; model-name or FP4 support alone never upgrades qualification |
| A59 | A §high§ 16-GB GPU has a smart-tier 131,072-token target but the selected Qwen2.5 route has a lower effective limit | Generated instructions and runtime both use the same validated context bound including KV and output reserve; no unreachable 131K claim, hidden truncation, or unmeasured offload |
| A60 | Representative coding-agent tasks are compared with and without eligible Hub assistance under an explicit offline evaluation budget | Final correctness, coverage, wall time, external token use, local resource cost and corrections are reported; higher local token count alone cannot qualify a supposed improvement |

### Tests and live measurements

Extend existing focused tests rather than create another test framework:

- Profile/action/adapter contracts: `test_config_hardware.py`,
  `test_features.py`, `test_operation_contracts.py`,
  `test_feature_surface_parity.py`, `test_async_feature_gate.py`.
- Planning, routing and output: `test_planner.py`, `test_model_routing.py`,
  `test_pipeline.py`, `test_model_quality.py`, `test_semantic_quality.py`,
  `test_bounded_tool_qualification.py`, existing model-policy and Laya gate tests;
  include named-gap completion/repair and recipe qualification cases.
- Preprocessing and scheduling: deterministic-card/draft-cascade, demand,
  active-priority, fairness, cache-identity, operational-mode and mixed-scheduler
  tests, plus current cancellation/reservation cases. Extend `test_autotune.py`
  and existing single-flight/cache tests for execution identity, subscribers,
  physical/logical accounting and bounded recovery.
- Operator and generation contracts: existing desktop observability/operational
  tests, profile-prompt parity, `test_generator.py`,
  `test_generator_action_descriptions.py`, `test_provider_plugin_bundles.py`,
  `test_provider_setup_integrity.py`, `test_managed_host_hooks.py`, relevant
  installed-plugin cache tests and provider-documentation synchronization.

Use `tools/benchmark_preprocess_demand.py` and
`tools/benchmark_preprocess_pending.py` for their actual deterministic scheduling
scope. `tools/profile_evidence_collector.py` collects particular CPU/database
evidence; its name is not proof of end-to-end model qualification. The current
`tools/qualify_local_tool_model.py` persists a narrow reviewed tool-inspection
qualification and does not itself run a general semantic benchmark.

Compare three strategies on the same corpus and host: exact/preprocessing only,
the current profile behavior, and the proposed policy. Report task success and
coverage, helpful abstention, unsupported claims, p50/p95 total latency,
time-to-first-useful-evidence, cold/warm costs, memory, switches, retries and
cache reuse. Keep useful completed tasks separate from fast abstentions.

Also compare the policy with a bounded, declared set of qualified alternatives
on the same task, host, resource allowance, cache state and caller preference.
Include pairs where small assistance is useful, where an advanced route fits,
and where an exact answer is already complete. Record unnecessary handoffs and
rejections, completed useful work per budget and the gap to the best measured
eligible alternative. Count a route hidden by the generated surface even though
it meets the canonical qualification and installation requirements as a missed
capability; do not exclude it from the comparison merely because it was hidden.

Add ablations of the proposed recipes and execution improvements: direct versus
conditional cascade, targeted versus full repair, pure-work sharing, measured
residency and size-aware batching. Report useful local completion/coverage at the
same quality, duplicate computations, false early acceptance, extra repairs,
switch/load time and the later reuse of prepared products. Do not infer saved
main-agent work or improved correctness merely from local token generation.
Non-executing replay of recorded descriptors may check policy choices first;
counterfactual timing and quality still need actual relevant measurements. This
does not authorize a second live inference or hidden experiments on user tasks.

Measure the **calling agent's final useful outcome**, not merely the number of
local-model tokens. On a reproducible, opt-in held-out task set, compare
agent-only versus the same agent using the Hub under comparable goals and
permissions. Report final correctness/coverage, interventions, total wall time,
actual cloud input/output/cache tokens where measurable, local resource cost,
failed requests and how much additional agent work was needed to repair a
misleading local result. Model-generated text is not automatically saved cloud
context; a fast local subtask that causes more downstream correction is not a
win. Do not trigger paid cloud comparisons from ordinary installations or user
requests; run them only under an explicitly approved evaluation budget and
record which provider measurements are unavailable.

For `fast`, compare end-to-end latency among routes meeting the required quality;
for `quality`, compare the task rubric within the agreed budget. For `adaptive`,
assess the documented quality/cost tradeoff rather than rewarding raw model use.
Set material-regression tolerances before evaluation and account for measurement
uncertainty. An unexplained avoidable handoff or materially inferior choice is a
rollout failure. The comparison establishes the best observed suitable strategy
among tested candidates, not a universal optimum over every possible model.

Keep one release-evidence row for each of the seven profiles. Each row identifies
the actual host, OS/provider/runtime, model and quantization, task envelopes,
configured limits, qualified default routes and measured results. Nominate
representative CPU-only, shared-memory, constrained-GPU, intermediate, high and
max configurations covering those rows. Include the CPU-only machine classified
as `low`, and at least two materially different hosts within one profile. On
workloads chosen to cross their measured feasibility boundary, demonstrate that
local calibration affects the effective envelope or selection without raising
explicit operator limits or granting new permissions.

Run parametrized decision/generation contracts for every profile, but do not
treat forcing a profile name on one workstation as performance evidence for a
different physical host. Missing live measurements remain explicitly unverified
and prevent a claim of complete tier coverage. The owner's Ryzen 7 7800X3D /
RTX 5070 Ti 16 GB machine is a relevant high-tier target when available; enforce
its actual configured resource allowance rather than assuming all VRAM belongs
to the Hub. Validate adapter/provider behavior on the supported Windows, Linux
and macOS paths and state which combinations were actually tested.

Use a proposed foreground protection gate of **no more than 20% interactive p95
regression with background preparation enabled**, on the same host, workload,
arrival pattern and cache state. Also require the task's absolute deadline and
quality rubric; a relative improvement over an unusably slow baseline is
insufficient. Collect enough independent observations to make p95 informative
and disclose sample counts. These are release targets to measure, not current
results.

During the same mixed-load measurements, also report completed useful background
units and time spent with queued, eligible work waiting despite an admissible
resource opportunity. Explain waits caused by reservations, memory, affinity,
foreground priority or the current operating mode. Meeting foreground p95 by
indefinitely starving permitted background work does not pass; bounded yielding
and resumed progress must both be demonstrated. These measurements use the
existing scheduler and calibration owners, not another optimizer or policy loop.

Success on higher profiles means more useful qualified local work, or better
quality/latency for the same work. Success on lower profiles means useful small
inference and better evidence with bounded resource cost. Neither is measured
by maximizing the percentage of requests that use AI.

## 15. Design and implementation boundary

This specification remains the acceptance contract; its future scenarios are
not evidence that they passed. The implementation is being integrated on top
of the current `master` baseline recorded above. The Local AI Hub planner MCP
actions are not available in the implementing host, and no matching live plan
was found in the tracked plan directory. Plan JSON was therefore left intact.

Current admission uses fresh host RAM pressure and CPU counter deltas to reduce
scheduler concurrency. Missing or stale host measurements do not impose a new
limit; native Linux and macOS CPU sampling still needs target-host validation. A
managed llama.cpp CPU route may bypass GPU telemetry only when its model,
device, process and connected endpoint are verified. If listener ownership
cannot be established, the route remains unavailable. These checks do not
constitute model qualification or measured hardware performance.

Code completion, scaffold, speculative drafts and model-generated tests stay
grey while the configured generation backend cannot bind inference to the
qualified model digest. An explicit deterministic test template remains
available; it is incomplete and requires review. This is a current limitation,
not evidence that any code-generation model has been evaluated.

Bounded assistance and semantic model steps also remain grey while the serving
backend cannot pin and attest the evaluated digest. Deterministic direct
answers remain available. The retained bounded-assistance execution flow is
not enabled until the shared generation path implements that contract.

Vision operations and transcription also stay unavailable without their own
task, language or purpose, model and host evidence and an enforceable artifact
pin. Image modality declarations and verified Whisper download hashes alone
do not establish task quality. No model or transcription benchmark is claimed.

MCP host inventory expires after five minutes and becomes unavailable while a
coalesced background refresh runs. Machine identity changes invalidate it on
the next refresh. Hardware hotplug without an identity signal may remain
undetected until expiry; a failed or stuck probe leaves capabilities grey.

Embedding retrieval and similarity cache use remain unavailable until their
own evaluated model and immutable serving identity can be established. Exact
cache and lexical search remain available. Existing vector indexes are kept
when they cannot be safely updated; project scope and deletion policy still
apply. Raw generation proxy and model-backed bounded-work exploration are
also unavailable until the serving backend can pin the qualified digest.

Run the maintained documentation checker, direct link/anchor validation,
focused tests and `git diff --check` on the resulting revision. Report each
actual result and keep hardware, model-quality, desktop and end-to-end
measurements explicitly unverified until run on their target hosts.
