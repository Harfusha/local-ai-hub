---
name: ponytail-gain
description: >
  Report ponytail's measured savings only when benchmark evidence is available.
  One-shot display. Use for /ponytail-gain, "what does ponytail save",
  "ponytail impact".
---

# Ponytail Gain

## Quick start

- Trigger: User asks for measured Ponytail savings or impact.
- Skip: User asks for code changes or shortcut counts.
- Example: `Report Ponytail savings from this benchmark: <report path>.`
- Expected: Only metrics supported by that report and its baseline.
- On failure: State that no verified measurement is available; invent no percentage.

One-shot report: do NOT change mode, write flag files, or persist anything.
The Hub companion-skill bundle contains no Ponytail benchmark dataset or local
`benchmarks/results/2026-10-07-agentic.md`. The earlier fixed scoreboard referred
to an upstream benchmark, not measurements produced by this Hub or repository.
Do not present those copied numbers as verified results.

## Scoreboard

Use a supplied or retrieved benchmark report with an identifiable source,
revision, model, task set, repetitions and baseline. Report only the metrics
that report actually measures, preserving its correctness and safety results
alongside cost, speed or code-size changes. Attribute upstream observations to
that benchmark and retain its limitations.

Without that evidence, say that the bundled skill has no verified savings
measurement available. Point to `ponytail-debt` for counted shortcut markers
or `ponytail-audit` for concrete findings; do not substitute invented percentages.

## Honesty boundary

Upstream benchmark averages do not measure this repo. NEVER print a per-repo savings
number ("you saved X lines/tokens here"): the unbuilt version was never
written, so there is no real baseline to subtract from in a live repo. The
only real per-repo figures come from `/ponytail-debt` (a counted ledger), and
this card points there instead of inventing one.

## Boundaries

One-shot display. Edits nothing, changes no mode.
