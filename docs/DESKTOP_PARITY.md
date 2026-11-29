# Native desktop acceptance

Status: PR #11 remains a draft. This register records current native desktop evidence and open acceptance gates; it does not claim release readiness.

## Supported surface

The Rust/egui application is a standalone local operator UI. The Hub service remains separate. Closing the desktop does not stop the service, and reads do not start it implicitly. Launch with `python tools/hubctl.py desktop` or run the platform binary from the Hub root.

The desktop exposes typed operations through its adapter. It does not provide arbitrary shell or command execution. See [Native desktop operation](DESKTOP.md) for build, installation and privacy details.

## Git Change Intelligence

**Changes & commits** provides repository selection, bounded summary and detail pages, review declarations, staging preview/apply, ordered commit-sequence preview and exact-tree verification, publication, recovery inspection and read-only PR/release drafts. Hunk choices are tied to observed atom identities. Operations require current observation and preview revisions; incomplete snapshots and missing receipts block publication. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md) for API contracts, limits and evidence.

## Implementation evidence

The current source implements typed status and staging controls, exact-tree receipts, sequence controls, recent commit inspection and publication reconciliation. The GCI traceability record documents 19 focused server/process tests, 4 desktop/client bridge tests and 8 Rust sequence tests. A local Windows binary remained alive with a native window handle for five seconds; this proves launch only.

Published-head CI is stale relative to the current uncommitted candidate. It is not acceptance evidence for this tree.

## Open acceptance gates

- Interactive workflows and assistive-technology behavior.
- Current candidate CI on Linux, Windows and macOS.
- Portable package install, update and recovery on supported platforms.
- Desktop responsiveness and resource use under representative repositories.
- End-to-end operator review of repository switching, staging, exact-tree verification, publication and interrupted-publication recovery.

A passing source test or build does not establish these runtime gates. Keep PR #11 in draft until required candidate-bound evidence exists.