# Security model

<<<<<<< HEAD
The Hub binds to `127.0.0.1` and rejects non-loopback peers before routing. Loopback HTTP/MCP calls need no Hub API token; the Hub has no bearer-token authentication system. Command authorization, capabilities, root confinement, approvals, leases, rate limits, and audit records remain enforced across client surfaces.

HTTP requests reject non-local `Host` names and malformed authorities. A supplied `Origin` must be a valid local HTTP(S) origin without credentials, path, query, or fragment; explicit ports must match the request Host port. Configured browser-extension origins apply only to browser bridge routes. DNS names supplied by callers do not change the socket peer trust decision.

Debug traces can contain complete prompts, model output, tool arguments, and results. Detailed capture increases that exposure. Local trace retention is bounded by configured TTL, byte, session, event, and text limits. Admin purge requires exact confirmation; exports are bounded and redact common credentials and local paths, while local trace records remain unredacted.
=======
The Hub binds to `127.0.0.1` and rejects non-loopback peers before routing. Loopback HTTP/MCP calls need no Hub API token; the Hub has no bearer-token authentication system. Host and Origin validation reject cross-origin requests. Command authorization, capabilities, root confinement, approvals, leases, rate limits, and audit records remain enforced.

HTTP requests reject non-local `Host` names and malformed authorities. A supplied `Origin` must be a valid local HTTP(S) origin without credentials, path, query, or fragment; explicit ports must match the request Host port. Configured browser-extension origins apply only to browser bridge routes. DNS names supplied by callers do not change the socket peer trust decision.

Debug traces can contain complete prompts, model output, tool arguments, and results. Desktop warns before detailed capture is enabled. Local trace retention is bounded by configured TTL, byte, session, event, and text limits. Admin purge requires exact confirmation; exports are bounded and redact common credentials and local paths, while local trace records remain unredacted.
>>>>>>> origin/feat/verified-execution-engine

Retired `security.api_token`, `security.supervisor_token`, `security.action_tokens`, and `security.api_token_permissions` keys reject by presence. Retired user, tenant, and principal fields also reject by presence. OpenCode's separate nonce-scoped provider-session credential authenticates only that provider bridge; it is not a Hub credential.

## Identity, local process trust boundaries, and shared state

The Hub's single-owner loopback architecture assumes that all processes with access to local network sockets belong to the host operator. The network boundary strictly rejects non-loopback socket peers before request routing. However, within the local operating system, loopback TCP sockets do not provide kernel-level process or user isolation without additional OS controls (such as Unix domain socket permissions or Windows Named Pipe ACLs). 

To prevent privilege escalation across concurrent agents or local processes:
- **Server-side ownership and fencing:** Agent tasks, worktrees, and write leases are tracked by durable server-side ownership. An agent cannot complete, mutate, or clean up another agent's task without explicit adoption or ownership transfer.
- **Denial of text-claimed privilege:** Caller-supplied headers such as `X-LocalAI-Actor`, `X-LocalAI-Role`, `X-LocalAI-Permissions`, or `X-LocalAI-Privilege` are rejected as spoofed headers. Payload fields asserting administrative or reserved identities (`actor: "admin"`, `"system"`, `"root"`, `"*"`) are rejected by server-side state machines and cannot bypass ownership or authorization fences.
- **Admin and destructive operation boundaries:** Destructive actions (trace purges, configuration changes, model removals, migration resets, worktree purges) require explicit owner confirmation, same-origin validation, and audit recording.

Repository/RAG MCP actions reject omitted or `.` roots at the adapter boundary, and preprocessing requires an explicit absolute root. Configured `allowed_roots` confines repository roots; the root is a physical path boundary, separate from logical coordination IDs. Source behavior does not establish installed-runtime acceptance.

The HTTP server rejects retired `X-LocalAI-Tenant` and `X-Tenant-ID` headers, spoofed authorization headers, and retired tenant fields in bodies and queries reject by presence. Loopback is the network trust boundary; caller-supplied headers do not grant authority.

Workspace memos are shared by canonical workspace and key. A later write replaces the earlier value when no expected version is supplied; writers may provide the per-key generation they read to reject a stale overwrite. Deletion retains and advances that generation to prevent stale delete-and-recreate writes. Agent leases use explicit actual writer owners and preserve conflict and fencing checks.

`allowed_roots` limits repository paths. Loopback access does not remove command authorization, capabilities, approval gates, writer leases, rate limits, or audit requirements.

`HubClient` and the HTTP server preserve explicit root, task, and session identities; none derives a tenant from credentials or workspace labels. Client-side checks do not replace server authorization. Source integration and offline data conversion are distinct from installed-runtime acceptance.

Verified execution problem dispositions use configured Ed25519 reviewer keys.
The signature binds the decision to its task, repository, problem, action,
reason, reviewer ID and decision ID; caller-supplied actor text alone grants no
review authority. Public keys are configured under
`[agent_state.problem_reviewers]`; private keys must remain outside Hub state.
Historical unsigned decisions are retained only as unverified audit records by
the one-time state update migration and do not influence execution status.

Repository inventory exclusions use the same configured reviewer keys. Their
signatures bind the canonical repository identity, exact path, reason and
reviewer ID; the requester must differ from that reviewer. Unsigned legacy
exclusion entries are rejected, and policy digest remains bound to the task.

Repository paths, RAG/index databases and exported bundles may contain sensitive source-derived information. Telemetry intentionally excludes prompts, source and model output, but operational logs can still contain paths and error metadata.

The command broker is allowlist/fail-closed and is not a general shell sandbox. Desktop and CLI use the same policy. Hub-managed Serena processes are constrained by project roots, timeouts, bounded sessions and process-tree termination. CodeGraphContext is standalone external CLI/MCP tooling and follows its own process and security controls.

Report vulnerabilities according to `SECURITY.md`.
