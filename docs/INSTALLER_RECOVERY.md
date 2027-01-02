# Installer, update, reinstall, and recovery

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Operations and rollback](OPERATIONS.md)

Use tools and guides from the same revision as the installation you are changing. A documented migration or update path is a source contract, not evidence that every historical installation has passed it. The current candidate and known consolidation repairs are identified in the [main README](../README.md).

## Install or update from source

Run the platform bootstrap from a clean, verified **source checkout**, supplying its exact expected revision. Do not run Git checkout/pull commands inside an unrelated managed installation. Follow [Installation](INSTALLATION.md#choose-the-source-revision) for commands and the distinction between source and installed directories.

Use `--interactive` / `-Interactive` to open the wizard explicitly and save profile/component choices. A terminal also opens it automatically when no profile/component flags suppress it; see [setup mode selection](INSTALLATION.md#choose-the-source-revision). For scripted runs, use `--non-interactive` / `-NonInteractive` with the intended choices. Both wrappers accept `--config` / `-Config` and explicit `--setup-choices` / `-SetupChoices` JSON for non-interactive setup. Reruns preserve the installed configuration unless an explicit config imports/replaces it. Component skip flags do not erase saved preferences or disable the corresponding persistent settings; `--skip-desktop` separately persists the headless marker.

For an opted-in Ollama download, setup uses both the selected profile and detected hardware. Below the balanced tier, bulk selection skips separate models for heavy coding, reasoning, drafting and vision. You can still select a configured model explicitly in the Windows wizard or with `--ollama-model`. A shared model selected for a basic role is downloaded only once. Runtime admission remains separate.

Use Python outside the managed installation's `.venv`. Source setup stages
configuration migrations and checks paths before replacing the installed files.
Source verification also checks tracked content through a fresh temporary Git
index, including changes hidden by assume-unchanged or skip-worktree flags.
During the core update, it retains the previous Python environment, validates
the candidate dependencies with `pip check`, and migrates a working copy of the
state. A failure in this phase restores the matching environment, payload and
configuration; restarting the previous service requires confirmed restoration.
Setup makes the candidate's installed dependencies available to the migration
process; the external Python does not need Hub packages installed globally.
Optional components installed later have their own reported outcomes. Keep
enough disk space for the old environment and staged state to coexist.
Service registration, restart and readiness verification run while the
candidate payload and runtime recovery copies are retained. A failed
activation triggers rollback only after the candidate service is confirmed
stopped. The previous service is started only after state and installation
identity restoration is confirmed. If any step is unconfirmed, preserve the
recovery copies and inspect the setup report and service-manager output before
retrying. External model downloads or environment settings may remain.
Readiness requires the selected installation ID and version. During rollback
to an older runtime without that response field, the updater requires the
state owner and independently verified managed listener process to match.
Unconfirmed ownership leaves recovery unconfirmed.

Setup reuses the candidate environment when its regular `pyvenv.cfg` records
the selected external Python's major/minor version and the expected interpreter
is present and executable. A version change or incomplete environment triggers
a rebuild with the selected Python, retaining the original environment for
rollback. The selected optional components are installed again; existing Hub
state and model directories remain in place. Unverifiable interpreter links
still stop setup for recovery rather than being silently adopted.

Inspect `setup-report.json` in the installation. Agent MCP, skills and instruction results are recorded separately; `not_selected`, `configured`, `configured_with_manual_steps` and `failed_or_partial` are meaningful distinctions. `needs_repair` identifies failed components separately from routine manual client activation. Resolve `manual_actions`; generating files is not proof that the host connected or trusted them. A failed setup also records the failed stage and its error when it can write the report.

A managed desktop download needs a verified asset matching the source version and revision. Source setup records the desktop result in `setup-report.json`; the managed updater records it in the update report. For headless use, the shell/Python entrypoint accepts `--skip-desktop` and PowerShell accepts `-SkipDesktop`. Use `--with-desktop` / `-WithDesktop` to install the verified desktop and clear that preference after success. [Desktop](DESKTOP.md) explains source builds and later installation.

The Windows wizard keeps the complete log under
`%LOCALAPPDATA%\Local AI Hub\Setup logs` or its reported temporary fallback.
**Open full setup log** and **Save setup log** preserve evidence after the
window closes. Saving a copy also works while setup is writing the active log.
**Review and retry** refreshes the choices against the current
installation. Failed service readiness is an incomplete installation even if
some optional components succeeded; the readiness response must identify the
expected Hub version. Saved choices alone do not establish completion.

## Managed automatic updates

The updater uses the candidate's `tools/release-runtime-constraints.txt`
when downloading dependencies and when installing both the core requirements
and the Hub wheel offline. An existing package can move to an older or newer
version to match the release pins. The updater runs `pip check` and verifies
the Hub version before migrating state. If activation fails, check the
reported rollback outcome before retrying. A confirmed rollback restores
the previous Python environment, including its original dependency versions.

The managed updater checks for a verified stable GitHub release. Run it as the installation's owning OS user using **system Python outside the managed `.venv`**. A check without `--apply` reports availability; `--apply` authorizes the update. At the default installation path:

Windows PowerShell:

```powershell
py -3 -I -B "$HOME\.local-ai-hub\tools\auto_update.py"
py -3 -I -B "$HOME\.local-ai-hub\tools\auto_update.py" --apply
```

macOS/Linux:

```sh
python3 -I -B "$HOME/.local-ai-hub/tools/auto_update.py"
python3 -I -B "$HOME/.local-ai-hub/tools/auto_update.py" --apply
```

Replace the default installation/interpreter paths with the resolved ones. The target needs its install-ownership marker, regular configuration, managed environment and recognized state. A development Git checkout is not a managed-update target.

The updater verifies release metadata, exact source commit, wheel and smoke receipt before activation. It stages dependencies, locks the installation, stops its service, migrates a working state copy, swaps the payload and checks readiness. Keep enough free disk space for staged code/environment/state. Configuration and unrelated agent entries are preserved; a disabled service stays disabled.

Activation and recovery allow the configured service startup grace plus the readiness margin. A service that does not become ready at the expected version still fails the update.

Activation also checks the Python source fingerprint captured by the Hub at
startup against the installed package tree. A stale process with the same
version and installation ID cannot satisfy this check. Rollback to an older
runtime without a fingerprint requires independent listener ownership proof.
The fingerprint covers Python source files, excluding caches and resources.

The desktop's **Updates** flow reviews a concrete version/revision and schedules the update as a separate user task. Its status file is `auto-update-desktop.json`; ordinary scheduled/CLI results use `auto-update-report.json`. A service update and a desktop asset update have separate results. **Hub updated with incomplete components** means the runtime update committed. Review the desktop and provider details before repairing the affected component. An intentionally skipped headless desktop does not trigger this warning. If installation fails, check the rollback message, any restore error and the recovery directory before retrying.

To schedule an authorized maintenance window, run the same `--apply` command under the owning user with absolute paths. Use Task Scheduler on Windows, a systemd user timer on Linux, or a LaunchAgent on macOS. Do not schedule concurrent overlapping update attempts. No schedule is created by reading this guide.

### Unconfirmed or failed update

The updater waits up to 45 minutes for its installer result. An unconfirmed attempt can retain a sibling `.<install-name>.auto-update-attempt` directory containing installer logs, staged source and any later result. Keep it until the process outcome and installed version/service state are known; it blocks another automatic attempt.

After a failed activation, preserve a reported `.<install-name>.auto-update-recovery` directory and its `update.json`, sibling `.<install-name>.update-stage-*` files/directories, state `*.backup-v*` copies and any `.*.failed-update-*` candidate state. Report-write failure does not prove that the installer never ran; inspect `result.json`, `installer.log` and actual state before retrying.

The same payload recovery boundary is used by source setup. Its stage directory
contains `transaction.json`; an incomplete swap or an unreadable, missing or
inconsistent recovery record can block another installation. Keep that stage
and its `backup/` directory until the matching code, base/runtime TOML,
environment and state have been restored and verified. Deleting them to bypass
the check loses the evidence needed for recovery. A `staging` or `rolled_back`
stage permits retry when its `backup/` is empty or absent. A `committed` stage
can retain its backup after cleanup fails. A separate retained
`.auto-update-recovery` directory still requires attention.
For older stages without a journal, only an existing empty `backup/` directory
establishes that no payload was displaced.

The payload transaction includes shipped `browser_bridge/` assets and `docs/`
guides. Restore those together with the runtime so browser capture files and
installed recovery instructions remain on the same revision.

Interrupting the core transaction triggers its rollback path. If stopping,
restoring a backup or confirming restoration fails, setup retains the recovery
paths and reports the original error plus the recovery problem. A cleanup error
after a committed payload reports the retained directory rather than claiming
the payload was rolled back.

On Linux/macOS, stop/restart may wait for closed sockets to release the loopback port. Do not create another daemon during this interval. If rollback cannot finish, use the matched code/config/environment/state recovery procedure below rather than deleting the retained evidence.

## State migrations

### Interrupted pre-migration swap

Stop all Hub writers before recovery. When activation stopped after the
original state was renamed to `.STATE.pre-migration-<timestamp>` and the
active state is missing or empty, inspect the explicitly selected sibling.
From the matching source checkout, run the following with absolute paths.

```powershell
python tools/recover_state.py --state C:\Hub\state --original-swap C:\Hub\.state.pre-migration-123
```

The default is a read-only preview. After checking the selected paths, add
`--apply` to restore. Apply acquires both state leases, creates and verifies
a new backup, and restores only into a missing or empty target. The original
swap, backup, staging directory and empty target are retained. The command
refuses a populated target or an active lease. It does not restart the Hub.
Verify the matching runtime, configuration and state before starting it.
For `failed-update` candidates or a populated target, use the matched backup
recovery procedure above.

Runtime startup requires its current configuration/state schema. It does not silently adopt unknown or retired layouts. Setup/update validates the migration chain, preserves verified recovery copies, migrates a staged state directory and publishes the result only after the required checks. Unsupported schemas or conflicting histories must remain visible failures.

The current source declares state version **24** in [`state_lifecycle.py`](../src/local_ai_hub/state_lifecycle.py). The [migration registry](../tools/state_migrations.py) defines the registered conversions and validators.

| Step | Conversion purpose |
| --- | --- |
| 6 → 7 | Exact agent relation, embedding, preprocessing and FTS layouts. |
| 7 → 8 | Archive the exact legacy global board as `agent_board.legacy.json`; no live runtime importer. |
| 8 → 9 | Preserve basename-only endpoint statistics in a non-runtime archive. |
| 9 → 10 | Current Laya decision telemetry shape. |
| 10 → 11 | Invalidate the reserved `verified_fix="resolved"` placeholder. |
| 11 → 12 | Canonical typed work-order receipts; reopen work needing verification. |
| 12 → 13 | Preserve unsigned historical problem dispositions as unverified history. |
| 13 → 14 | Current preprocessing schema/recovery text. |
| 14 → 15 | Consolidate retired durable databases into `agent_state.sqlite`. Initialize the Git snapshot store on installations that never created it. |
| 15 → 16 | Bind Laya candidate hashes to repository/task/session identity. |
| 16 → 17 | Invalidate untyped verification receipts and reopen dependent tasks. |
| 17 → 18 | Introduce explicit execution contracts and require review for ambiguous criteria. Preserve complete event-only task histories without recreating writable task attempts. |
| 18 → 19 | Canonical blackboard JSON and validated vector clocks. |
| 19 → 20 | Retired preprocessing `serena` checkpoint becomes `lexical`. |
| 20 → 21 | External index records with the retired `skipped` status become `unavailable`. |
| 21 → 22 | Record the measurement status of queue and service timing. Positive historical samples remain measured and historical zero remains unknown. Preserve the stored durations. |
| 22 → 23 | Scope live board keys to the checkout and task or swarm. Restore a swarm section when its stored snapshot matches the recorded swarm step. Preserve unresolved sections in the offline `agent_blackboard_unscoped_archive` table. Historical events retain their original stream IDs. |
| 23 → 24 | Track changes to project business logic and file references so searches can detect stale results. Ordinary tasks can have acceptance criteria without a verified execution contract. Verified execution still requires a bound snapshot. |

The table summarizes registered intent; inspect the actual error and validator for a concrete source layout. It does not authorize skipping a step or stamping a version manually. Only recognized historical/unversioned signatures can enter the registered chain. Preserve verified migration backup paths from `backups` and `migration.backups` in reports; an empty list is not evidence of a backup.

Before restore, the updater verifies the complete backup inventory, file sizes and SHA-256 digests. Missing, extra or changed files stop recovery. Keep state writers stopped during migration and restoration. Forward embedding invalidation affects the new state, while rollback restores the original vectors with the matching code and configuration.

The consolidated state migration moves a retired `agent_state.sqlite3` into `archives/agent-state-filename-v1/` only if the database is empty or matches the updater’s one-time receipt in the canonical database. A changed source, an unproven collision or an existing archive blocks conversion. Preserve the reported backup and both histories in that case.

Source setup and automatic updates also migrate recognized project-projection
ownership records from `agent_project_projection.sqlite` into the canonical
state database. This step runs even when the numbered state schema is already
current. Failure after the cutover starts requires restoring the verified state
backup before the previous runtime can resume.

Configuration migration handles the user and runtime TOML files. Installer
previews migrate disposable copies; the base config and runtime overrides are
then published and restored together with the managed payload. Direct migration
commands retain their adjacent recovery copies. The updater converts unversioned
TOML, retired telemetry settings and the former dashboard flags. It moves
`models.model_digest` and `models.model_revision` to `models.embedding_digest`
and `models.embedding_revision`. Conflicting values in one file require an
explicit resolution before that file can be updated.

Project intelligence also has repository-backed canonical records. Preserve `.local-ai-hub/` in affected projects as well as the complete installation state; see [storage ownership](OPERATIONS.md#storage-ownership-and-backups). A migration of local databases does not replace a backup of uncommitted project records.

Migration callbacks must close database/state handles before directory publication, particularly on Windows. Never edit `state_version.json` by hand, delete a store to suppress a conflict, or start old code against newer state.

## Publish an already staged Nomic CPU runtime (local owner only)

This is a publication-only maintenance operation for Windows x64, not a
model install, qualification, activation, reindex or ordinary Hub update.
Use a clean, independently verified source checkout with its exact revision.
The owning local user must first stop the managed Hub using the supported
service control and leave it stopped. Keep the existing state and all
previous manifests, staged candidate, plan and review receipts intact.

In a local interactive terminal, run `python tools/setup.py --interactive
--expected-revision <exact-revision>` with the installed configuration
(`--config <install-root>/config.toml` if needed to select the existing
installation). When the exact candidate is present, choose `nomic-runtime`
rather than ordinary setup. Supply the reviewed plan file and independently
retained SHA-256, exact retained stage and candidate-review files, verified
pinned GitHub CLI executable, release ZIP, attestation bundle, and private
scratch outside installation/state. Review the displayed install, source
and destination, then explicitly type `PUBLISH <exact-plan-sha256>` only
if you authorize this one operation, including official publisher trust
metadata retrieval. A plan digest, saved setup choices or remote JSON
confirmation alone cannot authorize it.

A successful terminal receipt is `canonical_published_pending_qualification`.
The manager stays stopped; separate qualification/registration and activation
remain required. A failed operation does not fall through to setup or restart.
Preserve any publisher-output, intent or terminal journal and inspect recovery
before another attempt; never delete the journal or retry an uncertain rename.

## Full reinstall and data deletion

Full reinstall is a separate destructive operation, not a routine update or error workaround. The wizard or `--full-reinstall` prints deletion paths and requires the exact confirmation `DELETE <resolved state directory>` before proceeding.

For explicitly authorized non-interactive deletion, setup requires both `--non-interactive --full-reinstall` and `--confirm-full-reinstall "DELETE <resolved state directory>"`. The confirmation must match the actual resolved state path. Unsafe source/home/parent paths and redirecting links are refused.

The managed `.venv`, Hub state, Hub-owned model cache and isolated `tool-envs` are removed. `config.toml`, selected host configuration and installer preferences are retained for recreation. Independent provider model stores and third-party applications are outside this deletion scope. Preserve a complete backup first if any data is needed.

## Rollback and durable-state recovery

Follow [Operations rollback](OPERATIONS.md#rollback-and-durable-state-recovery). Stop the existing service and writers; restore the matching code, environment, configuration, complete local state and managed client configuration as one set. Preserve canonical repository records separately and record the external service identity.

`tools/rollback_snapshot.py create` and `restore` verify their selected roots; they do not infer omitted project directories or recreate external service registration. Reconcile the existing registration once using the restored version. Keep backups and failed candidate state until the recovered service and task/evidence reads pass. Cache exports alone are insufficient.

## Optional components and manual actions

- **Python:** confirm a supported interpreter and `python -m venv --help`. If bootstrap cannot install it, use the platform's supported package source and retry from the same clean source revision.
- **Models:** follow the selected provider and model-download policy in [Installation](INSTALLATION.md#backend-and-model-choices). A skipped/unavailable model remains a reported limitation.
- **Laya:** setup can verify a configured local checkpoint or obtain a pinned Hugging Face snapshot and install optional packages in `tool-envs/laya`. A missing checkpoint is downloaded only when Laya runtime is selected and the effective Laya download policy permits it. `models.allow_laya_downloads` controls that permission independently and defaults to `false` when unset. The shared `models.allow_hf_downloads` setting does not grant Laya download permission. Check the recorded checkpoint and CPU-readiness results. For cache-only use, supply the pinned files locally or verify the existing cache before retrying.
- **Accelerators:** vendor drivers and compatible optional runtimes are prerequisites, not proof supplied by a detected device. See [Configuration](CONFIGURATION.md) and [Intel SYCL](LLAMA_CPP_SYCL.md).
- **Token Economy:** after a PATH update, open a new terminal before deciding `tokcount`, `trim-run`, `repo-map` or an external helper is unavailable.
- **Agent instructions:** use the selected host's generated integration and reported manual actions. Preserve unrelated entries and edited owned blocks; do not overwrite them wholesale. See [provider integration](PROVIDER_INTEGRATION_MATRIX.md).
- **Experimental native module:** the `native` extra installs Cython only. An explicit experiment uses `tools/cython_experiment.py --help` and a separate output directory; setup does not compile it automatically.

### Optional Ponytail plugin

The companion Ponytail skills and a third-party Ponytail plugin/hooks installation are different components. Hub skill deployment does not install or automatically trust external lifecycle hooks. Install such a plugin only if independently requested, using the host's current supported plugin flow and reviewing its trust requirements. See the [Ponytail project](https://github.com/DietrichGebert/ponytail) for that separate component.

## Publish a stable release

Publishing is a distinct maintainer action. The repository's **Prepare stable release** workflow calculates the selected version bump, updates release metadata and dispatches checks on the resulting tag. Package smoke checks and native platform/signing gates must pass for the target revision. A documentation update, local build or version-file edit alone is not permission or evidence to publish a stable release.

For release mechanics, inspect [prepare-release.yml](../.github/workflows/prepare-release.yml), [ci.yml](../.github/workflows/ci.yml) and [desktop.yml](../.github/workflows/desktop.yml) on the revision being released.


### Interrupted state activation

If startup or offline migration reports interrupted state activation, stop all
state writers. Preserve the reported `.pre-migration-*` or `.failed-update-*` directory, any
`.migration-*` staging directory and the verified backup. Inspect the matching
state version and backup manifest before restoring the complete original state
with the matching runtime. Do not initialize the empty state directory or remove
the swap to bypass the check. Resume setup only after recovery is verified.

### Opting out of setup backups

By default, setup keeps its existing configuration and state-migration backups. To persistently disable those setup backups, pass `--no-backup-existing-state` to `install.sh` or `tools/setup.py`, or `-NoBackupExistingState` to `install.ps1`. This writes `setup.backup_existing_configs = false` into the installed configuration, so later updates also skip these backups. This option does not change model caches or unrelated provider data. Setup moves the old virtual environment into its transaction recovery directory (without duplicating it) until the new runtime is accepted, then removes it. State-migration and external configuration backups are disabled, so a failed migration may leave existing state data unrecoverable; use only when that risk is acceptable. The option does not bypass migration validation or transactional recovery checks.
### State backups during updates

The `setup.backup_existing_configs` preference controls optional configuration
and runtime copies. Update transactions retain a state rollback snapshot even
when that preference is disabled. State schema changes, ownership cutovers and
embedding resets can affect persistent data. Recovery needs the snapshot if
activation fails.
