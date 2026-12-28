# Project configuration

The canonical schema and resolver are in [project_config.py](../src/local_ai_hub/project_config.py). Hub-wide runtime settings are documented separately in [configuration](CONFIGURATION.md). Local AI Hub reads optional project settings from five layers, low to high:

1. Built-in defaults.
2. Primary repository root `.local-ai.toml`, inherited by linked worktrees.
3. Current worktree root `.local-ai.toml`, when distinct from primary root.
4. Git common directory `info/local-ai.toml`, shared by linked worktrees.
5. Current worktree root `.local-ai.worktree.toml`.

The resolver finds the primary worktree through Git's common directory and bounded `git worktree list --porcelain` fallback. The current worktree's project file can override inherited keys; its worktree file remains the highest local layer.

Single-developer deployments may keep settings durably in local config sources. These files are never required for Hub startup. Config files must resolve within their project or Git common source root; escaping links are rejected. Invalid configuration rejects the complete overlay and returns built-in defaults with a safe error code.

Saving changed project settings through the project configuration API requests a full inventory for registered projects, even when the file watcher is unavailable. Paused projects remain paused and unregistered projects are not automatically registered. The response reports whether the inventory request was accepted or could not be scheduled. A successful configuration write remains committed if scheduling is unavailable; refresh preprocessing manually when needed.

## Agent first-contact setup

Before registering a repository for preprocessing, an agent should inspect its existing `.local-ai.toml` and any applicable worktree override. Add only settings supported by current repository evidence: explicit generated/vendor exclusions, uncommon text or binary extensions, key documentation in `pinned_context`, and executable/project entry points in `entry_points`. Preserve existing settings and use built-in Hub defaults when they already cover the repository. Then call `local_ai_repo(action="preprocess", root=ABSOLUTE_GIT_ROOT)` once; this idempotently registers the project. Do not force-refresh or poll asynchronous preprocessing.

## Inheritance

Maps merge by key. A higher layer replaces values for keys it names while unrelated lower-layer keys remain. Lists replace as a whole; a worktree's `exclude_paths` or `force_include_paths` therefore replaces that list from lower layers. `path_overrides` keys normalize separators before merging; Windows also folds case. Equivalent keys in higher layers replace lower values. Duplicate equivalent keys in one layer reject that overlay.

## Supported settings

- `exclude_paths`, `force_include_paths`, `path_overrides`, and `[preprocess].exclude_paths` control path policy. Explicit excludes and hard boundaries beat force includes.
- `[preprocess.document_languages]` supplies natural-language identifiers for exact, case-preserving, root-relative paths during RAG indexing and background preprocessing. Explicit language data in an indexing request takes precedence for that run. Existing lexical entries can be reindexed when their declared language has a qualified route. Files with neither a declaration nor stored language metadata remain eligible for lexical indexing. Removing a declaration retains any language already recorded in the index.
- `[custom_extensions].text`, `[custom_extensions].binary`, and `[file_limits].max_file_size_bytes` configure file classification and size policy. `custom_extension_kind(path, settings, language=...)` returns `text`, `binary`, or `None`; matching is case-insensitive and supports compound extensions such as `.tar.gz`. `path_is_allowed(...)` rejects configured binary extensions. Readers and indexers must call `custom_extension_kind(...)` before interpreting content; each consumer is responsible for applying that policy at its read boundary. A configured size cap rejects missing or malformed size evidence and files larger than the cap.
- `skip_phases` accepts `rag`, `call_graph`, and `modules`. `phase_is_allowed(settings, phase)` denies unknown phase names before an optional phase starts; `path_is_allowed(...)` and `may_descend(...)` deny unknown path phases and candidates in skipped optional phases. Known path phases include `search`, `repository_search`, `preprocess`, and `test`; optional phases use the names above. Task-facing settings also include `commands`, `affected_tests_mapping`, `env`, and additive `verification_rules`. Verification rule values accept only `true` or a non-empty array of non-blank strings; `false`, empty arrays, and malformed entries reject the overlay. Rule keys match exact task acceptance criteria; `true` requires configured `lint` and `test` receipts; arrays list exact command aliases. Root `verification_rules.py` and the persisted `VerificationStore.completion()` gate are integrated. Completion binds receipts to task owner, repository revision, mutation generation and proof artifacts; see [verified execution](VERIFIED_EXECUTION.md) for the current gate and its evidence requirements. Command aliases are a separate `commands` mapping from `_KEY` names to shell strings or typed `argv` definitions.
- Literal repo-relative `pinned_context` files (no glob syntax), literal `entry_points` (files or directories; no glob syntax), and `[retrieval_weights]` provide retrieval inputs. `resolve_pinned_context(...)` returns existing repo-contained pinned candidates after `path_is_allowed`; `resolve_entry_points(...)` does the same for files and directories, using `may_descend(...)` for directories. These are candidates, not read authorization: consumers must reapply policy with actual soft-ignore/hard-deny state before reading pinned files and during every directory traversal. `project_type`, `solution_path`, and `[language_overrides]` provide project and language context; `model_profile` accepts `integrated`, `balanced`, `medium`, `high`, or `max`; an absent setting defaults to `balanced`. The resolver validates the name but does not check runtime model availability. The request-scoped [model-policy adapter](../src/local_ai_hub/model_policy.py) can remap foreground role defaults for `integrated`, `balanced`, `high` and `max` when the request still uses the installation default; explicit model overrides stay authoritative. Its current remapping list omits `medium`, even though the project schema accepts it. Do not assume setting `medium` changes a model route. `system_prompt_prefix` is optional untrusted text limited to 4000 characters; an absent setting is `None`. The model-policy adapter adds it to the request system payload as an explicitly untrusted project-context block subordinate to system policy. Consumers must pass the project settings into that adapter; the resolver alone does not apply it. There is no separate `task_profile` key.
- `shared_namespace` shares hints across linked worktrees under the same Git common directory and partitions them by namespace; different common directories remain isolated. `ProjectContext.coordination_id` exposes the existing server-derived common-directory/namespace identity without replacing the physical root. Invalid configuration yields `None`. Memory, retrieval and lease adapters use this server-derived identity at their integration boundaries; the property does not authorize paths or make every local store shared. Git-owned project records and local projections retain their distinct ownership described in [architecture](ARCHITECTURE.md). Top-level `[env]` keys must use portable environment identifier syntax (`[A-Za-z_][A-Za-z0-9_]*`). It accepts literal project values such as `PYTHONPATH = "."` and `NODE_ENV = "test"`; values written as `${NAME}` remain host-environment references in `env_references`. Keep secrets in host variables, not literal config values.

Example project or worktree file:

```toml
project_type = "python"
model_profile = "balanced"
shared_namespace = "widget"
exclude_paths = ["vendor/**"]
force_include_paths = ["build/generated/keep.py"]
skip_phases = ["call_graph"]
pinned_context = ["README.md"]
entry_points = ["src/main.py"]

[preprocess]
exclude_paths = ["generated/**"]

[preprocess.document_languages]
"README.md" = "en"
"docs/guide-cs.md" = "cs"

[file_limits]
max_file_size_bytes = 1048576

[commands.check]
argv = ["python", "-m", "pytest", "-q", "tests/test_test_environment_isolation.py"]

[commands.check.env]
CI_TOKEN = "${HOST_CI_TOKEN}"

[env]
PYTHONPATH = "."
NODE_ENV = "test"
API_TOKEN = "${HOST_API_TOKEN}"

[verification_rules]
tests = ["check"]

[[verified_execution_exclusions]]
path = "generated/fixture.json"
reason = "Generated by the external fixture exporter and not a maintained source"
approved_by = "release-reviewer"
signature = "<base64 Ed25519 signature>"

[retrieval_weights]
lexical = 0.6

[language_overrides.python]
text_extensions = [".py"]

```

Command values are data; resolver does not execute them. Host variable names resolve only in the owning command adapter. The `verification_rules` table maps exact task acceptance-criterion names to receipt requirements; each array names configured command aliases required for that criterion.

`verified_execution_exclusions` is an optional list of exact `{path, reason, approved_by, signature}` entries. `approved_by` must name a configured `[agent_state.problem_reviewers]` Ed25519 public key. The signature binds canonical repository identity, path, reason and reviewer ID; the task requester must differ from the reviewer. Generate its bytes with `execution_exclusion_signing_payload(root, path=..., reason=..., reviewer_id=...)`, sign them with the reviewer's private key held outside Hub, then base64-encode the 64-byte signature. With an `origin` remote, identity is stable across clones; without one, it is local-path scoped. The root `.local-ai.toml` must be tracked and unchanged in Git, the inventory request must match path and reason exactly, and the server pins resolved policy digest into the task. Policy edits invalidate scope and require a newly reviewed task. Old unsigned `{path, reason}` entries are rejected. Policy files themselves cannot be excluded.

```python
import base64
from local_ai_hub.execution_inventory import execution_exclusion_signing_payload

payload = execution_exclusion_signing_payload(
    ABSOLUTE_GIT_ROOT,
    path="generated/fixture.json",
    reason="Generated by the external fixture exporter and not a maintained source",
    reviewer_id="release-reviewer",
)
signature = base64.b64encode(reviewer_private_key.sign(payload)).decode("ascii")
```

`reviewer_private_key` is the independently controlled Ed25519 private key object. Never store it in Hub config, repository policy, task state or this checkout.

The `verification_rules` table maps exact task acceptance-criterion names to receipt requirements. In the example, the task criterion must be `tests`; the array names configured command aliases. `required_commands` is not a built-in global switch: that key only applies to a task criterion with that exact name. To require both configured aliases for a criterion named `test`, use `test = ["test", "lint"]` in this table.

Root `verification_rules.py::evaluate_project_completion(...)` forwards repository revision, mutation generation, project rules and command aliases to the persisted verification store. The HTTP completion route uses `complete_task_with_project_rules(...)`, which rejects invalid project configuration and incomplete verification before checkpointing the trusted project root/revision and completing the task. The evaluator does not execute commands; the completion wrapper intentionally mutates task state only after the gate succeeds. These are source contracts, not a claim that a particular installation or revision passed release acceptance. Use focused tests and fresh receipts for the actual repository revision; historical reports cannot supply those receipts.

## Path patterns and overrides

Path patterns are repository-relative, use `/`, reject control characters, and cannot contain `.` or `..` path segments. `*`, `?`, and character classes match within one path segment. A segment exactly equal to `**` matches zero or more segments.

`exclude_paths` marks project exclusions. Each exclude glob is checked against both the normalized repository-relative lexical path (before following symlinks) and the resolved target path. A match on either path excludes the candidate, even when reached through a symlink alias. Exclusions win over both `path_overrides` and `force_include_paths`. Force includes can override inherited standard ignore state only. `path_overrides` provides per-pattern decisions for paths not covered by `exclude_paths`:

```toml
exclude_paths = ["vendor/**"]
force_include_paths = ["build/generated/keep.py"]

[path_overrides]
"build/**" = "exclude"
"build/generated/keep.py" = "include"
"build/local/**" = "default"
```

Allowed actions are `include`, `exclude`, and `default`; schema accepts at most 512 override patterns per merged configuration. Same-pattern values from higher layers replace lower-layer values; unrelated patterns remain inherited. At runtime, the most-specific matching pattern wins across lexical alias and resolved target. More literal segments and characters increase specificity; fewer `**` segments and fewer wildcards break remaining ties. Equal-specificity conflict resolves to `exclude`. A winning `default` falls through to `force_include_paths` and inherited ignore state; explicit `exclude_paths` still denies it.

Project path decisions remain bounded by root containment, hard denial, binary policy, configured maximum file size, and preprocessing-only exclusions. Symlinks resolving outside the project root are hard denied. `force_include_paths` and `path_overrides` cannot bypass containment or hard denial. A missing size measurement denies a file when a maximum size is configured. No override can bypass those boundaries.

Directory walkers must call `may_descend(...)` before pruning a directory. A soft-ignored parent remains traversable if a `force_include_paths` pattern or `path_overrides` `include`/`default` may match the directory or a descendant. Each file must still pass `path_is_allowed(...)`.

## Local-only config

`.local-ai.toml` and `.local-ai.worktree.toml` are resolver inputs and are excluded from normal project scans, pinned context, and entry-point candidates. The worktree override should remain untracked. The Git common-directory file is outside the worktree and is not committed with the repository.

Hub-wide configuration is separate: `config.py::load_config` merges installation defaults, user `config.toml`, and its adjacent `config.runtime.toml`. The project resolver does not read or write those files. Within this resolver, `state_dir` holds derived, bounded path hints rather than project configuration. Other Hub components use the same state directory for operational databases, jobs and logs; those are not all disposable caches.

## Core API for retrieval

`resolve_project_context(root, state_dir)` returns immutable effective settings and a `config_digest`. It keeps config in the project or Git common directory; the state directory stores only bounded, evidence-bound path hints.

Call `ProjectContext.prioritize_paths(candidates, purpose, scope, repository_revision, path_hints=())` to rank the complete candidate list in this order: configured literal `entry_points`, per-call `path_hints`, then saved hints matching current scope, revision, and config digest. The optional `path_hints` argument is a tuple of `PathHint` records; it is request-scoped and is not persisted. Ranking preserves every candidate and returns `PathHintUsage`. `hint_helped` remains unknown until a consumer measures usefulness; `telemetry_metadata()` exposes only `hint_used`, `fallback_used`, and `hint_helped`, without candidate paths. Consumers use the normal broader fallback when no hint helps. Save only verified hints through `ProjectContext.save_path_hint(...)`.

Search-oriented requests use typed `path_hints` objects to rank repository candidates. The search HTTP path is `/api/search`; `HubClient.post` normalizes typed hints for that path and removes them for other generic POST paths. This convenience behavior differs from the adaptive-context path controls described below. Contract: closed hint objects, at most 64 records, required string fields `path` (1–1024 characters), `purpose`, and `scope`, optional string fields `evidence_id`, `provenance`, `repository_revision`, `config_digest`, and `expires_at`; wrapper normalizes slash variants and rejects escapes. Do not add a `paths` alias. Keep hints separate from command argument paths, changed paths, focus text, and durable `entry_points`. Request hints may omit evidence metadata; learned/persisted hints require evidence ID, provenance, matching repository revision and config digest. `POST /api/context/pack` separately accepts `path_hints`, `directory_hints`, `exclude_paths` and `force_include_paths` lists in `mode="adaptive"`; fast mode rejects them. Context path controls are validated by [ConsistencyRequest](../src/local_ai_hub/agent_consistency.py), and the [HTTP handler](../src/local_ai_hub/http_post_context.py) resolves the project configuration digest rather than trusting a supplied one. Do not send these through generic `HubClient.post` expecting its search-hint adapter to preserve them; use explicit `request` transport with the context schema. `context_pack(..., **options)` also delegates to `post`, so its `path_hints` option currently encounters the same stripping behavior.

Resolve hints beneath the trusted project root and reject absolute, drive/UNC, traversal, glob, missing, and symlink/junction escape paths. Saved hints are reused only for exact project identity, purpose, scope, repository revision, and config digest; expired rows are excluded and paths are revalidated on every read. Rows for older contexts may remain for linked worktrees and revision rollback, but never match a different current context; normal cap pruning may evict them. Storage caps retention at 256 hints per project/purpose/scope/revision/digest and 4096 per project. A hint can reorder candidates only: it cannot choose the root, authorize a path, narrow recall, bypass exclusions or trust checks, or change security scope. Consumers still apply `path_is_allowed(...)` to each file and `may_descend(...)` to each directory. Never write raw paths or hint contents to telemetry.

Retrieval adapters must call this API at their owned integration seam. The core API does not change HTTP, MCP, search, preprocessing, RAG, or command behavior by itself.

`path_matches_pattern(path, pattern)` exposes the same validated repository-relative glob matching for consumers. The [affected-tests adapter](../src/local_ai_hub/service_affected_tests.py) uses project mapping, entry points and hints before reapplying path policy. Search, preprocessing and adaptive-context adapters have their own integration boundaries. Inspect and test the relevant consumer when changing policy; schema acceptance alone does not prove complete adoption.
