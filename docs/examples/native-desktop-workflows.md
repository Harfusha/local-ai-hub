# Native desktop workflow examples

[Documentation index](../README.md) · [Desktop operator guide](../DESKTOP.md) · [Desktop parity and acceptance](../DESKTOP_PARITY.md)

These short walkthroughs use the native desktop's visible labels. They distinguish
what was exercised in a Windows development candidate from workflows that are
documented but still need visual acceptance on the exact installed candidate.

## Select a registered project and open Knowledge

1. Open the project chooser from the toolbar or press **Ctrl+L**.
2. Filter by repository name. When names repeat, choose the entry with the
   matching folder suffix. This chooser lists registered projects; use the
   separate folder-opening workflow to open an unregistered path.
3. Select the project. Confirm the toolbar and Home overview show the selected
   project before opening project-scoped tools.
4. Open **Project knowledge**. Use **Search project knowledge** for indexed
   repository content. **Index inventory** reports index metadata; it is not a
   content search.
5. If preprocessing is stale or degraded, treat its state as stale until a new
   observation arrives. Show retained error details only when current status
   still reports an error; a recovered healthy or paused project must not show
   an old error as current.

**Observed on the Windows development candidate:** the registered-project
chooser filtered duplicate `WoodTycoon` registrations by folder suffix, selected
the exact registered root, and updated the toolbar. Home then showed the current
project and its **Project knowledge** destination. The installed 8.2.1 build,
Knowledge search results and preprocessing recovery display were not part of
that visual check.

## Follow a request into its trace and service logs

1. Open **Request history** and choose a retained request. The history is global
   retained HTTP telemetry; selecting a project does not filter these rows.
2. Review the request detail, then choose **Search trace events for this
   request**.
3. Open the matching trace. Confirm its request-ID filter is still applied and
   inspect the captured events and input/output details.
4. Return to the request detail and choose **Filter service logs by request
   ID** to open the corresponding log view.
5. Use **Back** to return to the request and verify the prior selection and
   filters remain available.

**Observed on the Windows development candidate:** an HTTP 200 request opened
its detail; the trace action preserved the exact request ID, returned one
matching trace, and opened its events and captured JSON. The service-log action
is present in request detail; its end-to-end live log result still needs
candidate-specific acceptance.

## Inspect installed and loaded models

1. Open **Models overview** and choose **Installed models** to find available
   model packages. Use **Loaded models** to inspect models resident in the
   active runtime.
2. Open a model detail and base runtime, memory, GPU share and context
   conclusions only on values the active backend actually reports.
3. Open the relevant benchmark result from **Results**. Distinguish a recorded
   result from a benchmark that has not run.
4. Keep the hardware profile separate from **Activity mode**. A profile
   describes hardware capability; activity mode is the observed or proposed
   workload policy. A feasible High or Max option must not be hidden by an
   artificial feature lock.

**Acceptance status:** this is a documentation-guided route, not a visual
acceptance claim. Verify it against the exact Windows candidate, current backend
and qualified model before treating any model capability or benchmark as
available.

## Evidence boundary

Project selection and request-to-trace navigation were manually exercised on
the Windows development candidate built from source revision `d61bcf0` with
desktop SHA-256
`FE51C31F877A6F36D6B342B112B7F3A7B933A9708FFD6E52F55CEFB6C6D98713`.
This does not prove installed-build behavior, tray visuals, Knowledge search
content, service-log results, model availability or cross-platform acceptance.
See [desktop parity and acceptance](../DESKTOP_PARITY.md) for remaining gates.
