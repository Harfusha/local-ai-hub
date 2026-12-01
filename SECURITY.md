# Security policy

## Supported version

Security fixes target the current 8.x release line identified by
[RELEASE.json](RELEASE.json). Version metadata is not a claim that an arbitrary
`master` checkout has passed release acceptance.

## Reporting

Do not include secrets or private repository content in a public issue. Use the
repository owner's private vulnerability-reporting channel when one is
configured on the hosting platform.

## Deployment boundary

Local AI Hub is a single-owner application on one machine. The HTTP service
accepts loopback peers and has no Hub API token, authenticated user accounts or
tenant namespaces. Protect the host OS account, local processes and state files.
Loopback access is not isolation between mutually untrusted local users or
agents. Do not expose the port through a reverse proxy, tunnel or port forward.

Root confinement, task/session fencing, writer leases, explicit mutation
confirmations and signed reviewer decisions serve their respective operation
contracts. They do not turn the service into a multi-user security boundary.
Caller-provided actor or tenant labels do not create authority; retired fields
are rejected.

## Local data

Repository indexes, RAG state, artifacts, canonical project records and migration
backups may contain source-derived or private content. Detailed debug traces can
include prompts, model output and tool payloads even though ordinary request
telemetry is metadata-oriented. Diagnostic exports may contain sensitive state;
review the capture and export settings before sharing an archive.

Hub-managed model and analysis runtimes operate with the local process's access.
The internal command broker applies operation policy; it is not a general shell
sandbox. Preserve the host's command authorization and the Hub's scoped
mutation/verification rules.

The detailed source contracts and their limits are in the
[security model](docs/SECURITY_MODEL.md).
