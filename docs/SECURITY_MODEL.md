# Security model

## One local owner

The service binds to `127.0.0.1` and rejects non-loopback peers before normal
routing. There is no Hub bearer token, user-account database or tenant namespace.
All processes able to reach the service are inside the trusted local-machine
boundary. Loopback TCP does not identify the calling OS user or isolate mutually
untrusted agents. Do not describe task owner labels or leases as authenticated
user identities.

The current boundary is implemented in
[http_api_auth.py](../src/local_ai_hub/http_api_auth.py),
[http_api_identity.py](../src/local_ai_hub/http_api_identity.py) and
[repository_scope.py](../src/local_ai_hub/repository_scope.py).
The internal permission labels used to classify routes are not a configurable
HTTP role/token system. Retired `security.api_token`, `security.supervisor_token`,
`security.action_tokens`, `security.api_token_permissions` and tenancy settings
reject by presence.

## Browser and transport checks

HTTP validates the socket peer, `Host` and any supplied `Origin`. A local origin
must have valid HTTP(S) syntax without credentials, path, query or fragment;
explicit ports must match the Host port. Browser metadata cannot impersonate the
native desktop control channel. Configured extension origins apply only to the
Browser Bridge, which uses a separate explicit capture capability.

`X-LocalAI-Tenant`, `X-Tenant-ID`, and caller-supplied role/permission/privilege
headers are rejected. DNS names and text labels never change the peer trust
boundary. OpenCode's provider-session credential is specific to that bridge; it
is not a Hub authentication token. See [OpenCode](OPENCODE.md) and
[browser automation](BROWSER_AUTOMATION.md).

## Repository scope and concurrent work

Repository operations use an explicit absolute root resolved by server-side
path policy. When `security.allowed_roots` is absent, valid roots accessible to the local
owner are permitted; an explicitly empty list denies all roots, and a nonempty
list confines operations to its entries. Root containment and action-specific
file checks apply independently of logical project/worktree identity. Source
and diagram reads cannot use a path hint to escape the authorized root.

Task/session ownership, attempt fences, revision checks and leases prevent
conflicting workflow mutations. Preserve the exact identities returned by the
server; do not fabricate a session, fence, lease owner or completion receipt.
These are coordination and integrity controls inside one trusted installation,
not proof of distinct humans or security principals.

Project task, memory, incident and verification records use the Git-backed
[ownership model](ARCHITECTURE.md). Local projections and artifact access are
repository/task scoped; there is no tenant-label hash namespace. Workspace memos
are shared by canonical workspace/key and support per-key expected-version
checks. Check the action's current contract instead of using retired `memo_*`
coordination actions.

Destructive operations enforce their own input and confirmation rules. For
example, trace purge requires `confirm=true`; file mutations and commit
publication require their respective scoped previews/receipts. A successful
loopback request does not waive those operation checks.

## Independent reviewer decisions

Verified-execution problem dispositions and repository inventory exclusions use
configured Ed25519 reviewer public keys under `[agent_state.problem_reviewers]`.
Signatures bind the exact repository/task/problem or path decision, rationale
and reviewer identity. Keep private keys outside Hub state and the repository.
A caller-provided actor name cannot replace a signature. Historical unsigned
records are audit history only; updater migrations do not grant them current
verification authority. See [verified execution](VERIFIED_EXECUTION.md) and
[project configuration](PROJECT_CONFIGURATION.md).

## Data capture, storage and exports

Ordinary telemetry and detailed trace capture are different surfaces. A detailed
trace can contain the original request, effective model prompt, streamed output,
tool arguments/results and final response. Local trace data is not automatically
redacted. Retention and response paging are bounded, but operators must treat
traces, RAG/index databases, artifacts, canonical records, logs and migration
backups as potentially sensitive.

Trace export redacts recognized credentials and local paths; that is not a
proof that all private content has been removed. Diagnostic archives include
configured local state and logs and are encrypted with a per-export password.
Review archive contents before sharing. The [HTTP API](HTTP_API.md) describes
capture, purge and export contracts.

The command broker applies an allowlist and scoped operation rules; it is not a
shell sandbox. Model runtimes and managed Serena processes use local-machine
access, bounded sessions and timeouts. CodeGraphContext is external standalone
tooling, not a Hub dependency or backend.

Report vulnerabilities according to [SECURITY.md](../SECURITY.md). Source checks
and a documentation review do not establish deployed security acceptance.
