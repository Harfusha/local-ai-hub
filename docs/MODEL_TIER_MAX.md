# Max task/model tier

`Max` is a model tier above `Heavy`. It is independent of
`hardware.profile="max"`, which remains a hardware capability class. A device
can run the Max tier whenever its actual model/runtime requirements and the
Magnitude scheduler admission are satisfied; the hardware profile name alone
does not grant or deny that route.

## Registered identity and use

- Role key: `models.max`.
- Only identity: `magnitude:nemochonk-nano-95b-a7b-iq2-xxs` with the pinned
  IQ2_XXS GGUF revision and SHA-256 in
  [the selected candidate profile](MAGNITUDE_SELECTED_CANDIDATE.md).
- Intended use: hardest tasks, explicit escalation and direct OpenCode model
  selection after qualification.
- `models.max` is absent from defaults. Heavy stays standard route. Max does
  not become a general default or an OpenCode auto model.
- Automatic Max selection requires explicit `routing.max_tier_enabled=true`
  and task score at or above `routing.max_min_score`, which must exceed both
  Heavy thresholds. No hardware profile check is part of model-tier selection.
- Max route requires `[magnitude].enabled=true`, exact model identity,
  `qualification_status="qualified"`, a non-empty quality receipt ID and
  Magnitude's existing runtime/resource preflight. The repo must keep these
  fields absent/false until the exact quality gate is passed.

The role registry rejects every alternate Max model/quantization. OpenCode
model selection accepts the Max alias only after the same route qualification.
Provider install/discovery remains owned by the package maintainer; this repo
does not install or activate a runtime.

## Fallback behavior

If an explicitly enabled Max request is eligible but its exact route is not
qualified, routing may fall back only to the registered Heavy reference
`basalt:qwen4-35b-a3b-stq3`. Existing local common27 evidence for that reference
is 20/27 strict and 26/27 completed at 128K, so the fallback explanation
reports that limited scope. Any other Heavy model is rejected as an unqualified
fallback. If the known Heavy model is not configured, routing returns no model
instead of silently substituting primary/fast.

Routing records selected model tier, threshold, reason and fallback flag.
Below the Max threshold, normal Heavy/Fast routing continues. `Max` is not
eligible for startup prewarm or default benchmark enumeration.

## Magnitude 0.3.60 handoff

The package owner reports isolated 0.3.60 version/signature PASS and a
read-only plain continuation plan for the exact existing IQ2 artifact. That
plan is not inference or quality evidence. Its `--plain` arm disables embedded
MTP. A later matched MTP arm must omit `--plain` and select the embedded
`Reference` drafter; compare it with `None` while holding workload, context,
model, runtime, budgets and guards fixed. Capture draft and accepted token
counters separately. Do not fetch another quantization or a standalone draft.

No Max model route or production activation is qualified by this design
document. Acceptance remains exact frozen27 completion plus safe native
admission and measured Max configuration.
