# Operations

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Troubleshooting](TROUBLESHOOTING.md)

Use the active installation and its Python environment for operator commands. This guide describes the source contracts; platform and deployment acceptance must be established on the revision actually running. Current candidate limitations are listed in the [main README](../README.md).

## Changes during preprocessing

“Index complete” describes the last completed pass. Check `content_coverage`
separately for evidence of subsequent changes. File progress uses exact
counts. Near either endpoint, the detail shows `<0.1%` or `>99.9%` and
the numeric phase percentage keeps extra precision so a partial count
cannot round to zero or completion.

If a source disappears or becomes a directory while the Hub hashes files or updates the deterministic index, the current snapshot can no longer be published. The Hub queues a new inventory for the same project registration and records `source_path_missing`. If a batch also contains readable files, the Hub keeps their verified hashes. A temporary permission error alone follows the retry policy. It cannot mask a missing path in the same batch. A pending watcher request covers the missing path without an extra scan generation.

When a code index batch processes fewer files than expected, the Hub checks the attempted paths against the inventory, including files that disappeared from the pending list. A confirmed change returns the project to inventory with `code_index_inventory_stale`. Unchanged files with no indexing progress and temporarily inaccessible paths retain a retry delay. Files deferred by the storage budget remain deferred.

Before writing lexical search results, the Hub checks the source again, including cached reads. If the filesystem cannot provide a reliable change signature, the Hub verifies the content digest. Removed files are pruned and changed files return to hashing. The filesystem and SQLite do not share a transaction, so later edits still rely on watcher notifications or a subsequent scan.

While background work is suspended, a late watcher event confined to ignored directories such as `.serena` and `.local-ai-hub` does not request another scan. Moves into tracked paths and lost notifications still require reconciliation. Reattaching a watcher after an unobserved interval also triggers a check.

When a source needs hashing during RAG processing, the scheduler can send
the project back through hashing and code indexing before the remaining
embedding batches finish. When GPU work is blocked, the scheduler gives
this repair the same slot priority as other CPU indexing work. A held
project slot, pause or retry deadline still takes precedence. The CPU
indexing worker cannot run an embedding batch. Replacing the project
prevents the old step from changing the phase.

A newer inventory request normally waits for the current snapshot to
publish. If GPU admission explicitly rejects a batch before it starts and
a content recheck is pending, the scheduler saves the retry deadline and
resumes at inventory. This lets the CPU refresh source hashes and the code
graph. The rejected batch contributes no embedding progress. An uncertain
outcome still requires inspection.
Check semantic coverage separately after the code graph updates.

When a missing file reappears during RAG cleanup, the Hub requests a new
hash only for the content version it originally checked. Each batch of
preprocessing reference changes checks the project registration inside
its write transaction. Removing and registering the same root again stops
the old cleanup even if a path and its digest are identical. The RAG phase
rechecks registration after reading coverage, before pruning, before
invalidating stale lexical entries and before advancing to lexical repair
or file cards. A delayed cleanup preserves newly published search results.
A changed project generation or completed inventory restarts the paged
coverage audit at the first file. A watcher request alone keeps the page
cursor and the completed registration intact. The next inventory consumes
that request.

An unchanged inventory can finish or schedule RAG repair only for the
registration and scan request it checked. A replacement keeps its own
file references and phase, even when it uses the same root. An ordinary
full scan commits file references and the transition to hashing together.
Incremental watcher batches check the same registration before updating
file references and again before publishing progress. If ownership changes,
the old worker leaves the next full scan to the current registration.
The scheduler checks registration and completed inventory again inside
the claim transaction, before interpreting a damaged checkpoint or
advancing a disabled phase. A stale selection cannot pause the replacement
project. An idle database maintenance pass also checks the selected
registration before queuing the next scan, preserving a replacement's
error and retry deadline. A queued watcher request still allows the
current publication to finish.
At the end of a worker step, success, failure and retry updates belong
to the registration that ran the step. An uncertain write still blocks
further work for that root pending recovery, even when its old error
cannot be written to a replacement registration.
File-card workers recheck pending hashes and inventory identity before
linking cached results or recording oversized files. The final oversized
cards and the move to optional external indexing commit together. A forced
refresh arriving during lookup remains pending for the next scan.
New deterministic cards, drafts and enriched results also recheck the project
registration, inventory request and source hash in the write transaction.
A pending rehash invalidates the old digest immediately. Rejected results
cannot complete an enrichment claim or trigger training capture.
Module summaries, project cards and business scan checkpoints also require
the same registration, phase and inventory generation. A replacement project
with identical files cannot inherit a late worker's phase transition.
The same check covers frequent-query results and diagnostic baselines.
The query marker and its cached evidence commit together. Idle diagnostic
commands remain disabled by default. When explicitly enabled, a stale worker
checks registration before dispatch and discards results if registration
changed during execution. Unconfirmed process cleanup still raises an error.
Saved inventory pages from an older registration or from a version that
tracked only the policy are collected again. After a process restart,
matching pages still require a fresh verification pass before publication.

For `tools/audit_preprocess_inventory.py --stored-vector-witness`, the
registered root selects a workspace. Scoring samples one stored embedding
space there. Standalone documents and other roots can share that workspace.
The result leaves project coverage and source ownership unverified even
when all sampled vectors score successfully.

Each code index keeps a separate in-memory cache of parsed files with
a 32 MiB retention budget and a 2 MiB limit per entry. A result above
the entry limit can still be indexed without being kept in that cache.
Process memory also includes the parser, SQLite and other caches.

The native Windows IOCP watcher can receive file events without the
optional watchdog package. Other watcher configurations use watchdog
handlers. After the watcher stops, the Hub clears its active coverage
and releases the reference to the IOCP observer.

### Optional Serena indexing

Recovery checks the current code intelligence and Serena settings before
probing the backend. Disabling `code_intelligence.preprocess_serena` keeps
completed projects out of the optional retry queue. Direct agent access
has a separate setting. For a new index run, the Hub checks background
capacity before reading the revision, after checking cached results and
after Serena acquires the operation lock and detects the project language.
A denied first launch preserves the previous revision and the open session.
The project keeps its checkpoint and retries after 60 seconds with
`external_index_background_deferred`. A waiting project reports “Serena
indexing deferred by background scheduler” during the retry delay. This
describes the last admission decision. After the retry delay expires, a
project waiting for a slot shows the prior scheduler or GPU admission
decision as historical. A recovery attempt also requires
fresh admission. If that retry is denied after a failed attempt, the first
failure still counts and built-in processing continues. A matching ready revision
can advance to modules without launching Serena again. Only an explicit
successful completion can mark that revision ready. A skipped or incomplete
response leaves the built-in indexes available without counting a Serena success.

## Reading live project status

Polling `/api/live/status` uses the background worker's current routes.
It can check an owned server, but it does not search for newly installed
preprocessing artifacts or adopt a provider. The worker retains its
normal discovery and retry checks when evaluating work.

For the dedicated Qwen 4B CUDA route, the target filename and SHA-256
in the selected DFlash preset must match the registered local asset.
A mismatch or an additional cascade stage blocks that route, including
during late discovery. Inventory checks metadata only. The loader still
has to verify the files before use. If a draft filename is lost while the
profile or draft settings remain, the worker refuses target-only sizing,
partial placement and target-only reductions of the GPU reservation.

In `/api/live/status?light=1`, `preprocessing.scope_complete` describes
the authorized registration list. A slow status read can leave this list
complete while `preprocessing.status_read_complete` is false. Affected rows
carry `status_read_complete: false` and an unknown status. Use the registration
count, but treat null queue totals and absent file counts as unknown.

When `filesystem_identity_state` is `deferred`, the live reader skipped a
folder check. Current overall progress is unknown. Use
`recorded_overall_progress_pct` for the last recorded pass. Request a
project page to verify current folder access.

If the live reader defers every folder check and reads every registration,
`queue_summary.recorded_status_counts` groups the last saved states within
the authorized scope. A saved `running` state does not establish current
execution. Check `activity_snapshot` for executing and reserved steps.
During deferred checks, current queue counts are null. A complete registry
read still supplies pause and timer counts.

## Compare project registrations with retained RAG data

Run `python -m tools.audit_preprocess_inventory --reconcile-pages` with one UTF-8
JSON object on standard input (up to 8 MiB). Put all authorized
`preprocess_status` responses for `mode="all_projects"` in `project_pages` and
all `local_ai_rag` list responses in `rag_pages`. Start each array at offset
zero and follow `next_offset` through the final null. Pass the first project
page's `inventory_revision` as `expected_revision` on subsequent requests.
Summary pages can truncate project details while retaining every registration.

The command reads neither databases nor project files. It reports workspace IDs
and retained counts for missing or uninspectable roots, metadata-only aliases
and unregistered RAG workspaces. It rejects incomplete pages and conflicting
registrations. In `roster_review` each workspace appears once. Missing or
unknown root availability takes precedence over a metadata-only alias.
Check the groups ending in `_without_rag` against the registry before
requesting a whole-index build. Preserve `unregistered_with_rag` entries
and aliases that still have data until their owners verify the source.
A listing alone cannot establish that the database has a file for every ID.

The revision covers registrations only. Live status and RAG
counts can change between pages. Use this comparison for triage only. It
cannot verify source coverage, authorize cleanup or activate a new index.

For an offline check of project-owned vector metadata, run
`python -m tools.audit_preprocess_inventory <preprocess.sqlite3> --rag-database <rag.sqlite3> --vector-metadata`.
`vector_metadata_mixed_spaces` is true if two distinct space labels occur
within or across files for one root. It is false for one observed label and
null without usable labels or a complete observation. Each file counts as
complete only if its chunks have one valid label and nonempty vector
storage (float32-aligned bytes or a JSON array). These counts cannot prove
vector values, dimensions, model identity or eligibility for cutover.
Use a quiescent copy for comparisons between databases.

For a separate scoring check, use `--stored-vector-witness --root <root>`
with both databases. It samples up to 32 rows in one workspace and exact
space. Only normalizable vectors with matching dimensions count as valid.
The check accepts float32 bytes or flat numeric JSON arrays, up to 8,192
coordinates and 512 KiB per value. It does not verify project ownership,
model inference or retrieval quality.

For a local operator count of standalone submissions, run
`python -m tools.audit_preprocess_inventory <preprocess.sqlite3> --rag-database <rag.sqlite3> --standalone-inventory`.
Use the selected retained database and its matching registry. Prefer quiescent
snapshots. The tool reads committed WAL data when both sidecars exist. A
WAL-format file without sidecars must be quiescent. Detected file changes or
incomplete sidecars invalidate the observation.

The report counts document keys without a project file owner, including those
outside the registry. It emits no paths, workspace names or document text.
`missing_origin_documents` counts missing receipt keys. Even a matching key
requires a separate check of the original text, generation and hashes.
Unknown counts are null with exit code 2. Exit 0 means the counts were
observed. Neither result authorizes a migration or reconstruction from chunks.

Background migration of legacy document vectors runs in single-language
batches. It skips project-owned documents and stops if ownership, chunk
numbering or model identity changes during embedding. An incomplete document
or a vector of the wrong dimension leaves the target pending. For Nomic, use
the [separate candidate index](NOMIC_HELDOUT_CANDIDATE.md#preparing-a-separate-nomic-candidate-index).
Recover missing original submissions from their owners before staging. Stored
fragments can lose whitespace and cannot prove the original bytes.

## Oversized files during preprocessing

If an oversized file prevents a safe inventory update, the Hub keeps the previous file references and reports `inventory_incomplete:oversized_file`. The project waits for a change or an explicit scan. At startup, the Hub schedules one check for changes made while it was offline. That check is immediate with filesystem watching disabled. Otherwise a new watcher attachment can resume work before the five-minute fallback. Reduce the file size or adjust the project limits, then refresh the project. A filesystem notification can also trigger a new scan. When a partial scan is safe, eligible files can still be indexed. During this work, `inventory_size_gap=true` marks the partial project. The `files` count describes retained references. The coverage summary reports `inventory_state=unknown` and excludes that count from `observed_inventory_files`. Project synthesis waits for a complete inventory. After the eligible files are processed, the Hub schedules a new scan in five minutes. A relevant watcher event or a newer inventory request can start that scan sooner. If the watcher is unavailable, refresh the project after correcting the file size and check that the size gap clears.

## Everyday commands

```sh
python tools/hubctl.py status --json
python tools/hubctl.py service-status
python tools/doctor.py --json
python tools/hubctl.py desktop
```

`doctor` inspects the installation without starting the Hub. `/health` reports lightweight liveness; `/ready` reports readiness for application requests. At the default port they are `http://127.0.0.1:11435/health` and `http://127.0.0.1:11435/ready`. Use the configured port when it differs.

A ready Hub returns HTTP 200 with both `ready` and `success` set to true.
A timeout or a failed readiness check does not establish that the service
stopped. After the service controller confirms shutdown, `hubctl stop`
also requires the configured port to refuse the connection.

For a managed installation, `hubctl start` checks the running package
fingerprint both when reusing an existing listener and after a cold start.
On `runtime_source_mismatch`, review the installed revision and local changes
before coordinating a restart. The command leaves the listener in place.

Start, stop or restart the existing installation explicitly:

```sh
python tools/hubctl.py start
python tools/hubctl.py stop
python tools/hubctl.py restart
```

Use `python tools/hubctl.py logs --follow` for retained service output or the desktop's **Diagnostics → Observability** for logs, traces, tasks, requests, model and hardware views. Closing the desktop does not stop the Hub. The root HTTP route is not an operator web dashboard.

## One shared service

One per-user supervisor/daemon serves every enabled coding client, project and worktree under that OS account. Each active stdio MCP session can own one lightweight adapter process running `python -m local_ai_hub.mcp_server`. On Windows, the plugin launcher places its adapter in a kill-on-close Job Object, so terminating the launcher also terminates its MCP child. By default, the same supervisor owns a loopback HTTP MCP listener shared by setup-managed Codex sessions; set `mcp_http.enabled = false` to use stdio. Multiple stdio adapters do not prove duplicate Hub daemons; inspect their role and the service-manager identity before diagnosing duplication.

For stdio routes, setup generates global entries with `cwd=install_dir`. That is the adapter's working directory, not the caller's project root. The Codex HTTP route has a URL instead, and setup checks a real MCP handshake before replacing a standalone entry. Portable/project-local manifests use their own generation target. Repository-scoped repo/RAG MCP actions require explicit absolute roots; task and memory requests must also retain the actual repository/task/session identity. Never infer a project root from the Hub installation, process cwd or transport.

| Platform | Normal service identity | Read-only platform check |
| --- | --- | --- |
| Windows | Task Scheduler `LocalAIHubSupervisor` | `schtasks /Query /TN LocalAIHubSupervisor /FO LIST` |
| Windows fallback | Per-user Run entry `LocalAIHubSupervisor` | Inspect `HKCU:\Software\Microsoft\Windows\CurrentVersion\Run` for that value. |
| macOS | LaunchAgent `com.localai.hub` | `launchctl print "gui/$(id -u)/com.localai.hub"` |
| Linux | User unit `local-ai-hub.service` | `systemctl --user show local-ai-hub.service --property=LoadState,ActiveState,UnitFileState` |

The actual setup report and service status decide which registration exists. A session-only detached process is not proof of reboot persistence. `--skip-service` skips registration and setup's restart; it does not unregister an existing service. The update can still stop a running Hub before replacing its payload. If service management was skipped, inspect the existing registration and start the intended installation explicitly when ready. Do not add a second service for another agent or worktree.

For an acceptance check, verify one service after clean install, after an update, and after logon/reboot; then connect two clients with distinct explicit roots and verify both use the same daemon. Record version, service identity, configuration and actual results. This checklist is not an executed receipt.

## Transport and local access

The Hub binds to `127.0.0.1`, accepts loopback peers and needs no Hub API credential. Host/origin checks, typed request validation, root containment, revision/lease checks and operation-specific confirmation still apply. No remote-bind override is supported. See [Security model](SECURITY_MODEL.md).

A repository root must be absolute, existing and free of redirecting symlink/junction components. In the current source, omitted `security.allowed_roots` uses the single local owner's scope; an explicitly configured empty list denies all roots, and a nonempty list confines operations to its valid roots. Do not confuse an absent setting with an explicit deny-all list.

Offline clients return structured transport errors. `request_not_sent` means the request body was not sent; `outcome_unknown` means delivery may have occurred and must never be replayed automatically. Inspect current task/job/state before retrying a mutation. The per-user supervisor owns managed restart; a client may use only the bounded autostart path when no managed supervisor or listener already owns the installation.

## Activity modes

```sh
python tools/hubctl.py mode
python tools/hubctl.py mode preprocessing
python tools/hubctl.py mode active
```

| Mode | Purpose |
| --- | --- |
| `active` | Normal service work. |
| `gaming` | Restrict heavy model work while retaining permitted lightweight operations. |
| `maintenance` | Block ordinary agent work while operator recovery controls remain available. |
| `preprocessing` | Prioritize registered-project preprocessing and reject ordinary work during the selected mode. |

Modes persist in machine-local `operational_mode.json`. Missing persisted state defaults to `active`; invalid/unreadable mode state degrades to `maintenance`. For preprocessing, inspect `GET /api/mode` and `preprocessing_ready`; a selected mode alone does not prove that entry/drain succeeded. Resolve the reported issue before reselecting it. Agents should not silently change mode to make a request run.

### Interpreting the preprocessing queue

A queued project retains its next phase and any measured progress. Its
`active_detail` describes the wait. Check `step_activity` for current execution
and `external_indexes.serena` for the last reported Serena state. A phase name
alone cannot confirm that an external indexer is running.

A recent request can move a queued or waiting project ahead of older work.
Once the project records a later update, that request loses its initial
priority. Projects waiting at least five minutes can then take the next
available slot, even when the configured limit is one. After 30 minutes
without an update, both slot admission and worker selection prefer the
oldest eligible project over repeated ordinary requests. This threshold
changes queue order. It does not interrupt a running step, bypass resource
limits or guarantee a start time.

During retry backoff, queued or running checkpoints return to `waiting`
once the current step releases its lock and the scheduler rebalances.
The original retry deadline stays in effect while another project uses the slot.
A failed project keeps its error state until the retry is due and the
scheduler grants a slot. The error message and consecutive failure count
remain available until progress resumes. A damaged retry timestamp pauses
only the affected project for inspection and manual rescan.

Completed projects can use spare capacity for file card enrichment after
the scheduler admits runnable work. Missing checkouts, metadata-only worktree
folders and projects awaiting root recovery keep their registrations without
reserving that capacity. Periodic inventory, RAG integrity checks and card
updates skip unavailable checkouts, projects with a running step and projects
with an unconfirmed write. Skipped projects retain their due times.

If registration, workspace or inventory changes during a RAG integrity
check, the scheduler discards the old result. A stale check cannot queue
repairs, clear file hashes or postpone the new registration's next check.
Changing the workspace, registration timestamp, index database path or
index fingerprint restarts the file audit at its first page and invalidates
the cached inventory check, even when both indexes report identical counts.

During normal background admission the CPU worker honors a selected optional
Serena or diagnostics step even when another checkout has hashing work.
Neither phase can run on the GPU worker. Foreground CPU indexing admission
still allows only the restricted indexing phases and pending inventory scans.

## Storage ownership and backups

| Data | Owner and location | Recovery boundary |
| --- | --- | --- |
| Project identity, plans and reviewed knowledge | Repository `.local-ai-hub/project.json`, `plans/`, `knowledge/` | Preserve in Git and include uncommitted changes in a backup. |
| Portable Agent OS tasks, memory, incidents, questions, handoffs and verification records | Repository `.local-ai-hub/agent-os/` | Read/publish through supported interfaces; a historical record is not current execution proof. |
| Query projections and derived indexes | SQLite/index files under `server.state_dir` | Rebuild only the documented derived portions from canonical sources. |
| Live attempts, leases, raw events, local receipts/jobs and logs | Machine-local state and telemetry | These are not all recoverable from a Git clone; preserve matched installation state. |
| Runtime settings | Active `config.toml` and adjacent `config.runtime.toml` | Preserve the exact compatible configuration with the code/state snapshot. |

`agent_state.sqlite` mixes derived projection tables with local operational state. Do not delete the whole database because a project projection is rebuildable. Use supported reconciliation/cleanup operations, preserve canonical project records, and do not publish active leases or credentials into Git. The [architecture decision](adr/0001-canonical-git-first-ownership.md) explains ownership; [Verified execution](VERIFIED_EXECUTION.md) describes task evidence.

A populated RAG workspace without a recorded repository binding cannot be assigned to a root safely. Keep its rows untouched. To rebuild from current repository files, call `local_ai_rag(action="index", root="<absolute-repository-root>", workspace="<new-workspace-id>")` with a fresh workspace ID. This creates a separate derived index; it does not recover the old index contents.

Repository state bundles move their supported project-derived records. They are not complete source, installation or disaster-recovery backups. Registered migrations run during setup/update, not as permissive runtime compatibility fallbacks. [Installer recovery](INSTALLER_RECOVERY.md) covers version handling and preserved migration evidence.

## Inference provider policy

Ollama is disabled by default. Enabling it selects the Ollama provider; installer provisioning additionally requires its explicit startup/fallback opt-ins. With Ollama disabled, `llama_cpp.mode = "on"` selects a managed pinned runtime/model, `"auto"` probes an existing eligible endpoint, and `"off"` disables llama.cpp. An absent selected provider is a visible availability problem, not permission to substitute another provider. The explicitly configured experimental [mixed CUDA/Ollama route](LLAMA_CPP_SYCL.md) is a separate choice with residency and admission checks.

The hardware profile and explicit overrides choose model roles; installed/loaded inventories and a real bounded inference check establish readiness. Embeddings (Nomic v2 MoE 256d), preprocessing, foreground generation and Laya have separate settings. See [Configuration](CONFIGURATION.md) and [Model capabilities](MODEL_CAPABILITIES.md).

On Windows, background inference checks both available physical RAM and the
process's remaining [memory commitment capacity](https://learn.microsoft.com/en-us/windows/win32/api/sysinfoapi/ns-sysinfoapi-memorystatusex).
If either falls below the larger of 256 MiB and 10% of physical RAM, new work
is deferred with `system_memory_pressure`. Running calls continue. A failed
memory reading produces `system_memory_telemetry_unavailable`.

### Generation cache

Only a fresh, completed answer from the requested model can populate the
exact, semantic and stale-on-error caches. Reusing an answer does not extend
its stale-on-error lifetime. A semantic match or a stale answer stays labeled
with its origin. After updating from a version that could store reused answers
as fresh ones, the first request can miss the old generation cache. No manual
cache purge or repository reindex is needed.

The semantic cache checks the committed SQLite entry before reusing a
decoded answer in memory. Other workers see replacements, evictions and
deletions on their next lookup. Reuse preserves the original expiry.
Clearing one scope removes its entries in the current embedding space.
Approximate matches never become exact matches for another query.

If another writer holds the database, optional hit updates and cache writes
wait up to 50 ms for the SQLite lock without a second attempt. A skipped
write leaves the previous committed entry intact. The request keeps the
model's answer or its original failure.

## Logs, traces and support archives

The desktop's service-log catalog covers Hub-managed logs and the configured agent recorder destination. Separate MCP processes can have different recorder destinations; the desktop does not scan unrelated directories. OS event logs and external-provider dashboards are outside this catalog. Retention, disabled recording and uncaptured fields remain visible limits.

`telemetry.mode` controls Hub detail. Captured request, response and model-thinking fields can contain private project data. An installation-wide encrypted diagnostics ZIP includes Hub source, redacted effective configuration, retained operational databases and logs across projects; it can still contain sensitive content. Export does not retroactively enable capture. Preserve the generated password separately; do not treat redacted configuration as proof that every database row or log line is sanitized.

Laya training candidate text is excluded from the regular export. Its explicit snapshot export requires the matching repository/task/session provenance and verified train split. Archive limits are declared in configuration; temporary disk space is required. See [Configuration](CONFIGURATION.md#diagnostics-support-archive).

With `telemetry.mode="off"`, operator actions remain available without telemetry audit receipts. With the sink enabled, a rejected authorization audit stops the action. A rejected result audit reports an unknown outcome because the action may already have completed. Re-enabling telemetry cannot reconstruct events during the opt-out.

## Latency, overload and derived-state failures

Automatic delivery uses latency samples from completed synchronous work.
Replaying a stored HTTP response does not contribute a new sample. If history
is unavailable, automatic delivery uses the endpoint's cold-start policy.
The default review queue limit applies only to review operations. An explicit
request queue limit takes precedence over cold-start selection.

If indexing publishes a new revision during a RAG search, the search can
read again once within the original deadline. A second publication returns
`index_changed_during_search` (409) with no matches. A later search can use
the current revision. Cancellation, an uncertain outcome or a definitive
rejection stops the search without another attempt.

If a search reaches the RAG store already cancelled or past its deadline,
the store skips the index read and reports zero retrieval computations.
A cached or shared result that arrives after the caller's deadline cannot
supply matches for that caller. A later request can still use a valid
cache entry. An uncertain shared operation keeps its original outcome.
The store checks the caller's budget again after reading the revision,
during cache validation and before returning cached evidence. A cancelled
or expired search cannot start a new rebuild request after route validation.
This check does not undo a rebuild already recorded by an earlier request.

When semantic retrieval is unavailable, `/api/rag/search` can use the
remaining time for lexical search. A completed lexical search can return
zero matches. Check `semantic_fallback_used` and `degraded` before treating
that result as evidence of semantic coverage. If lexical search fails, the
response reports that failure. An empty lexical page preserves matches
from a completed semantic search. A failed or interrupted search discards
unverified matches. A permission denial or revision conflict stops both
RAG and hybrid repository search.

For asynchronous submissions, save the returned `job_id` and use it to inspect
the current status or result. Reusing the same HTTP request ID can return the
original submission acknowledgement from the recovery journal. A queued
acknowledgement alone does not establish that the job succeeded.

When the job manager matches the same payload and job request ID, only a
queued or running job counts as `coalesced`. A terminal match returns
`idempotent_replay=true`, `admission_state=replayed` and the existing job ID.
Failed, cancelled and uncertain jobs retain their specific error status or
return HTTP 409. Expired results return 410. If the stored result or its
artifact is unavailable, inspect the original operation before deciding
whether to retry. The replay itself starts no work.

With detailed diagnostics enabled, job status reports elapsed time since
creation in `job_age_ms`. Only a job
still waiting for its first attempt has a measurable `queue_age_ms`. The
original creation time cannot tell how long a retry has been waiting.

Inspect service and queue timings before changing deadlines. `server.max_concurrent_requests` bounds HTTP admission; overloaded calls report retryable unavailability. Model wait/preparation deadlines, repository Git budgets and SQLite busy/retry limits are separate. Back off after retryable failures rather than duplicating active requests.

Use current process telemetry after an update, then compare a sufficiently sampled retained window. Missing/partial measurements are not zeros. A context budget or cache hit does not by itself prove cloud-token savings; those require the corresponding measured baseline.

If Serena is degraded, inspect its executable/environment and code-intelligence status. Built-in indexed paths may still work; a failed optional backend does not justify repeated full reindexing. Before clearing any cache, distinguish derived index data from canonical project records and local operational history.

## Rollback and durable-state recovery

Before an upgrade, stop the Hub service (the single per-user registration) and confirm no Hub process has state databases open. Copy the active installation, its `config.toml`, the complete configured `server.state_dir`, and every agent MCP config file that setup manages to one dated backup set. Those agent files contain the stdio proxy registrations and must match the daemon release. Keep SQLite database files together with any `-wal` and `-shm` files. The state directory contains operational task attempts, local receipts, async jobs, leases, projections and other machine-local records; cache-only backups do not cover them. Also preserve each affected repository's canonical `.local-ai-hub/` records (including uncommitted updates); these project records are not all stored in the installation state directory. Record the platform service-manager identity and enabled state separately; service registration is external to this file snapshot and must not become a per-agent/worktree service.

Create and verify a complete matched snapshot with `tools/rollback_snapshot.py` while the service is stopped. Give each non-overlapping source a stable label, and use the same labels and paths when restoring. Pass `--covers code config state` only after confirming the selected roots jointly contain the active installation, `config.toml`, and complete `server.state_dir`. Add each separately stored managed agent MCP config as another `--root` (for example `agent-codex`); do not add those labels to `--covers`, which tracks only the required Hub code/config/state set. If the configuration or state directory is inside the installation root, include it through that enclosing root and do not pass overlapping roots. Replace the example paths with the resolved paths for this Hub installation:

```powershell
python tools/rollback_snapshot.py create --output "D:\HubBackups\pre-upgrade-2026-09-28" `
  --root code="C:\Path\To\Hub" `
  --root config="C:\Path\To\config.toml" `
  --root state="C:\Path\To\state" `
  --root agent-codex="C:\Path\To\.codex\config.toml" `
  --covers code config state `
  --service-stopped
```

The command records the SHA-256 digest of each source before copying begins. After the last copy, it checks every payload and source against those original digests before publishing the manifest. Keep all writers stopped throughout the operation. These checks detect incomplete copies and changes visible at verification time. They cannot provide an atomic snapshot of running services. Keep the snapshot directory outside the source roots. Do not start the upgraded service until the snapshot command reports success.

If the upgraded service fails or reports an incompatible database schema, stop it and preserve its current state directory for investigation. Restore the previous installation, matching Hub configuration, matching state directory, and matching agent MCP config files from the same backup set. Reconcile the existing single user-service registration with the matching restored release before restarting it; never add a second registration for another agent, chat, or worktree. Do not run older code against state written by a newer release. Keep the backup until doctor checks and task/evidence lookups pass on the restored release.

Restore using the same root labels and resolved paths:

```powershell
python tools/rollback_snapshot.py restore --snapshot "D:\HubBackups\pre-upgrade-2026-09-28" `
  --root code="C:\Path\To\Hub" `
  --root config="C:\Path\To\config.toml" `
  --root state="C:\Path\To\state" `
  --root agent-codex="C:\Path\To\.codex\config.toml" `
  --covers code config state `
  --service-stopped
```

Restore verifies the snapshot before changing targets, stages each root before replacing it, and preserves the pre-rollback files beside their original paths with a `.pre-rollback-<id>` suffix. Keep those copies until recovery checks pass.

Run the restore command from outside all target directories. Keep a trusted copy of the matching standalone `tools/rollback_snapshot.py` and a Python interpreter outside those directories so the command remains available even if the code directory is missing.

A process crash between renames can leave a root missing or a mix of versions on disk. Keep all writers stopped. Preserve the snapshot, `.pre-rollback-<id>` copies and any `.<name>.restore-<id>` staging directories. After resolving the interruption, repeat the restore command against the same snapshot with exactly the same labels, paths and coverage. If verification fails, keep the service stopped and investigate before retrying. Check all restored roots together before restarting.

The snapshot tool rejects Windows junctions in source roots and restore payload trees before hashing or copying their targets. A junction inside a payload must not redirect restore outside the snapshot directory.

The installer does not create a Hub code/configuration/state rollback snapshot. Confirm the dated backup exists before upgrade. If no matching state backup exists, preserve the current database files and logs; do not delete them or start an older release against them.

### Telemetry storage availability

If telemetry storage temporarily cannot be opened, the Hub can start with telemetry marked unavailable. Reports distinguish unavailable data from zero events. The process makes at most three delayed recovery attempts for transient storage errors. Unsupported schemas and corruption are not automatically repaired. Recovery preserves the original process session start when it is still active.

A transient failure while registering the process session also uses this recovery path. The existing writer is reused.

Light status reads use only an immediately available cached historical summary. When no summary is available, data_available is false. A cached summary can be stale. Light reads never start or wait for a historical telemetry scan.
