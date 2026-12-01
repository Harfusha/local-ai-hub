# Native Local AI Hub desktop

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Parity and acceptance](DESKTOP_PARITY.md)

This guide describes the native application's checked-in UI and operation contracts. Use the exact revision's build, bridge and installed-runtime results before deploying it. Historical repairs and their evidence are recorded in the [December 1 audit](audits/2026-12-01-public-master-audit.md); the guide itself is not a passing end-to-end receipt.

The Rust/egui desktop is a separate local operator application. The Hub continues to provide the existing Python service, HTTP and MCP APIs. Closing the desktop does not stop the Hub; use explicit Start, Stop or Restart controls. Reads never start the Hub implicitly.

When the window is focused and the Hub is online, the desktop prepares the first page of Projects, Search indexes, Tasks and Run history one at a time. Opening a prepared page reuses its data. Desktop writes invalidate cached inventories immediately. The desktop checks local Hub data files for changes every two seconds and refreshes the affected open inventory. After 30 seconds, reopening a cached view checks for updates even when no file change was observed. Refresh requests a new read or joins a matching read already in flight. Changing projects or installations clears prepared data.

## Build and launch

Install a stable Rust toolchain satisfying the minimum declared in [Cargo.toml](../desktop/Cargo.toml), currently Rust 1.95, and the platform OpenGL development/runtime libraries. On Ubuntu 22.04 CI installs libgl1-mesa-dev, libxkbcommon-dev, libxkbcommon-x11-0, libxkbcommon-x11-dev, libwayland-dev, libx11-dev, libxi-dev, libxcursor-dev and libxrandr-dev. Linux X11 installations also require the XKB X11 runtime (`libxkbcommon-x11-0` on Debian/Ubuntu) and working OpenGL/EGL drivers. The configured Glow renderer also needs a working platform graphics runtime on Windows and macOS; CI software-rendering smoke does not prove physical GPU behavior.

```sh
cargo build --manifest-path desktop/Cargo.toml --release --locked
python tools/hubctl.py desktop
```

The `desktop` CLI command launches the application, as do an installed platform launcher or the native binary itself. There is no web fallback. The wider Hub control surface also includes CLI and MCP. A stopped Hub can be started from the desktop. Configure the existing Hub installation and Python executable in the app if automatic discovery is unsuitable. The CLI searches `bin/desktop/<package-version>/local-ai-hub-desktop` (with `.exe` on Windows), then `desktop/target/release/` under its own Hub root. It does not find a binary built in an unrelated checkout. `pip install` alone does not supply the desktop.

For a local verified binary, `tools/install_desktop.py` requires the binary path, its SHA-256 and matching `--version`; official release installation instead requires `--from-release`, exact `--version` and `--revision`. Inspect `python tools/install_desktop.py --help` before selecting either route. Setup's `--skip-desktop` option is available through `tools/setup.py`; not every bootstrap wrapper forwards it.

## Find your work

The desktop has seven sections in one sidebar, which switches to icons in narrow windows. Use the toolbar toggle to show the section names. In an expanded sidebar with enough height, the section's complete list stays visible below the main navigation, grouped by purpose. **Find in this section** narrows that list; selecting a destination elsewhere reveals it and clears a conflicting section filter. Frequently used views also appear as tabs at the top. **More views** retains the complete grouped list in compact windows. When an additional view is active, the menu shows its name.

| Section | Main workflows |
| --- | --- |
| Home | Connection status, project entry points, unsaved work, current workload, activity and available telemetry |
| Projects | Choose a repository, inspect project/worktree status and edit project configuration |
| Work | Tasks, plans and the plan board; runs, verification, incidents, requests and coordination |
| Knowledge | Search sources, edit supported declarations, review records and transfer task context |
| Models | Configured routes, installed/loaded models, embeddings and reranking, adaptive optimization, hardware and evaluation |
| Diagnostics | Health, logs, recovery, storage, maintenance and exports |
| Settings | Appearance, runtime preferences, activity mode, updates and client integrations |

Use **Find a view** (**Ctrl/Cmd+K**) to search by name or by what you want to do, such as “restore archive”. Use **Ctrl/Cmd+L** to choose a project, **Ctrl/Cmd+F** to filter the current inventory, and **F5** to refresh the current view. In Tasks, **Ctrl/Cmd+F** focuses the project task search. Press **Enter** to submit it. **Back / Forward** and **Alt+Left / Alt+Right** revisit this project's views and restore their filters, selected records and drafts. In the project chooser, paste a folder path and press **Enter**, use **Browse…** to pick a folder, or choose a recent project. **Browse projects** opens the registered repository list with indexing progress and search counts. Next to the list, **Search indexes** opens the complete search workspace inventory. Both views work with detailed diagnostics off. A missing project folder stays in the inventory, marked **Folder missing**. In **Search indexes**, registered indexes show their project and its folder availability. The chooser retains up to eight recent paths and shows the full path when project names repeat.

Projects, knowledge, settings, asynchronous jobs and other full workflows open in a dedicated **Workspace**. **Results** opens the last response, and **View result** highlights an operation that has returned new data. Projects, project settings and Knowledge place this secondary action beside Refresh; **Workspace** returns to the preserved form. Other full workflows retain the Workspace/Results tabs. Inventory filters stay visible above their records. **Expand workspace** gives longer controls the main content area; **Back to results** or **Escape** returns without discarding their text. Record details show the title, status, purpose, criteria and available evidence; identifiers and technical fields are secondary. On the plan board, select a card and choose **Edit details in workspace**. The editor keeps **Review changes** in view while you scroll. Confirm the review to save the edited fields.

### Read the visual workspace

The unified sidebar uses native vector icons and shows section names when expanded. Open Sans body text, semibold neutral headings and blue action accents establish a shared hierarchy across light, dark and system appearance. Cards, semantic status badges, aligned records and consistent spacing help distinguish actions from information. Status text remains visible alongside color.

Home offers one primary action suited to the current state: continue a draft, choose a project, start the Hub, check the connection or open tasks. Project tools sit on the left and **At a glance** on the right in a wide workspace; narrow windows stack them. Entire tool cards and workload metrics are clickable, with keyboard focus outlines. At a glance shows the connection state, loaded workload counts and available latency observations. An empty latency history uses a compact explanation until actual samples arrive. **Performance & health** opens detailed workload, request latency, hardware, token-efficiency and live-sample summaries; **Back to overview** returns to the entry screen.

Home also shows the reported hardware profile and any observed health warnings. **Monitor & troubleshoot** opens live requests, request traces, service logs and Changes & commits directly. Missing measurements stay separate from a reported zero.

Comparison bars show recorded counts; capacity gauges require a valid reported percentage. Live curves retain missing samples as gaps, and a missing latest observation is labeled separately from the last reported value. Latency summaries describe only the loaded valid samples. No chart substitutes zero for unavailable data. Narrow windows stack panels, while larger windows show related metrics side by side.

The plan board uses flat status columns with a distribution of the loaded tasks. Record details lead with the title, next steps and acceptance criteria; contextual facts and full-width repository paths follow, while identifiers and technical data remain secondary. Project cards show repository state and measured preprocessing progress; settings use distinct editing groups. The command palette, navigation history, drafts and technical record access remain available.

Projects place **Open workspace**, **Settings**, and the project's other destinations directly on each card. Use search, status filters and **Sort & group** when the list contains repositories. The indexing badge reports whether indexing is enabled, paused, disabled or unknown. **Indexing controls** contains global and selected-project maintenance. **Indexing details** shows the recorded metadata. **Project settings** leads with its save state and groups indexing scope, model settings and file handling. Revision checks and confirmation apply to changed settings.

**Models overview** groups inventories, routing, retrieval, benchmarks, machine capacity, agent runtime and efficiency into navigable cards. Its **Results** tab retains the recorded analytics. **Settings → Activity mode** shows the observed mode separately from a proposed choice; applying a choice uses the Hub's existing operation review.

**Installed models** and **Loaded models** have searchable cards and bounded pages, with copy, detail and exact-model benchmark actions. Loaded models show reported memory, GPU share and context size. Installed availability, loaded residency and configured routes are separate observations. **Ollama** lets you select an installed model or enter a model identifier before reviewing a download or removal. Removal explains its blocker until the exact installed model has a fresh, successful, nonresident observation.

**Embeddings & reranker** shows each runtime's configured and active backend/device, loading state, errors, cache reuse and batching, plus reported memory pressure and background-work policy. **Adaptive optimization** shows runtime tuning, retained learning, evidence reuse and lossless token-routing measurements. Its per-model timings describe observed speed, not task quality. Disabled, unavailable, stale, warming and unreported sources keep their own labels; opening these views never starts inference.

In **Benchmark**, **Compare model routes** runs the same reviewed prompt through the automatic and high-complexity routes in sequence. **Results** displays both recorded responses, model names, elapsed times, token counts, cache state and any measured generation rate. A failed or uncertain route preserves the other route's response. Unknown outcomes are labeled explicitly and are never automatically retried; a cached response is not a fresh generation benchmark.

**Evaluation report** in Benchmark displays matched Hub-on/Hub-off task cohorts, the actual server time window, measured quality/test denominators, mean durations and the server's gate verdict. Unevaluated tasks do not become failed or successful measurements. **Laya capture** shows the independent training collector's process totals, pending queue, decision samples, preference pairs and retrieval triplets before the existing capture reasons and stages. Collection does not imply a trained model or measured quality improvement.

In **Settings → Updates**, confirm **Check for updates** and use **Refresh** to read an in-progress check. When a release is available, **Review installation** shows the exact release and asks for confirmation before scheduling the restart. In **Diagnostics → Export & restore**, choose a ZIP path. Select a project for import or project export. Encrypted diagnostics use the selected ZIP path and show the password in the result.

The project export card reads the selected project's indexing status, available file/card/RAG counts and measured progress. An incomplete index remains exportable after review, with a clear partial-index label. Missing, stale, unregistered or unavailable data does not become a readiness claim. **Refresh index status** reads only the selected project; **Project indexing** opens its indexing controls. Diagnostic export remains available without choosing a project.

### Interface previews

These examples render the native egui interface with simulated observations. They illustrate light/dark appearance and compact layouts; they are not live-model measurements or installed-platform acceptance evidence.

| Workspace | Preview |
| --- | --- |
| Home and section navigation | [Light appearance](images/desktop-completeness/overview-light.png) |
| Embeddings, reranker and memory policy | [Dark appearance](images/desktop-completeness/search-runtimes-dark.png) |
| Independent route-comparison results | [Side-by-side output](images/desktop-completeness/route-comparison-light.png) |
| Live request output | [Compact dark layout](images/desktop-completeness/trace-output-compact.png) |
| Matched Hub on/off evaluation | [Measured samples and gate](images/desktop-completeness/evaluation-light.png) |
| Project export contents | [Partial indexing state](images/desktop-completeness/export-readiness-light.png) |

### Inspect the Hub from one place

**Diagnostics → Observability** is the entry point for operational inspection. It combines the reported Hub state, degraded dependencies, recording availability and current workload with direct **Logs**, **Request traces** and **Recent errors** cards. While focused, the existing 30-second status cycle refreshes this health overview. A searchable directory groups diagnostic destinations into **Requests & logs**, **Work & agents**, **Models & resources**, and **Health & recovery**. Each card opens the existing native workspace and preserves normal Back/Forward navigation and draft protection.

| What to inspect | Native destination |
| --- | --- |
| Hub availability, dependencies, open circuit breakers and recording state | Observability |
| Hub, Hub stderr, supervisor, llama.cpp output and configured agent telemetry | Service logs |
| Request history, recorded input/output/thinking, tool calls, timings and failures | Request history and Request traces |
| Endpoint traffic, failures, latency and retained telemetry | Endpoint analytics, Telemetry history and Process sessions |
| Pending/running work and background outcomes | Scheduler queue, Scheduler running, Async jobs and Work orders |
| Task contracts, events, verification and shared agent state | Tasks, Run history, Task blackboard, Agent swarms and Managed processes |
| Model, route, cache, agent and token measurements | Models overview and its utilization workspaces |
| Hardware and accelerator capacity, telemetry and reservations | Hardware and Accelerators |
| Recorded failures, recovery, repair suggestions and support evidence | Recent errors, Recovery journal, Repair priorities, Diagnostics, Audit and Export & restore |
| Configured capabilities and seven-day workflow adoption | Hub capabilities and Workflow usage |

**Service logs** has a fixed source picker, including retained archives when present. Choose 100, 250 or 500 physical lines per page; **Older**, **Newer** and **Latest** navigate retained history. Severity and text filters apply to the loaded page and preserve multiline exception context. Copy actions retain the visible original log text. **Follow** refreshes the latest bounded page every five seconds while focused. It pauses when browsing older pages, after a failed read, or after leaving the view. Returning to logs performs a fresh read rather than reusing an old file cursor.

When detailed telemetry is off, **Open telemetry settings** takes you to the controls that enable new log reads. Detailed telemetry can retain request content.

Log source states distinguish files not yet created from unavailable files and empty files. Pages identify missing data, byte limits and fragmented oversized lines. A cursor belongs to one source and file snapshot; rotation or truncation asks for a fresh latest page. Retained archives are separate sources, not a claimed continuous stream. Reads are bounded to 512 KiB per page, with at most 64 numbered Hub archives, three Hub stderr archives and three supervisor archives. A configured or observed retention beyond that catalog is reported explicitly.

**Agent telemetry** shows recorded MCP/hook JSONL events from the recorder destination configured for the Hub process. Structured rows show the recorded agent, tool, action, outcome, duration and token estimates; copying preserves the original JSON. The source reports whether file recording is enabled. Existing retained events remain readable when recording is off or minimal. Minimal mode only retains counters inside its producing process. Separate MCP/hook processes using another working directory or environment can write another file; the app does not search unrelated directories. The **Audit** workspace is a separate source: the Hub's SQLite telemetry events.

**Workflow usage** shows recorded daily outcomes, routing adoption, blocks, failures and measured latency/output-size distributions. These are outcome events, not unique task counts: one workflow can produce several events. Missing measurements remain unknown or gaps. **Hub capabilities** describes configuration availability, which is distinct from runtime health. **Repair priorities** shows the evidence, confidence, suggested next action and coverage behind each recommendation. Error evidence is paged; an empty recommendation list does not certify unobserved routes or disabled diagnostics as healthy.

From a task detail, use **Inspect → Shared blackboard** or **Inspect → Managed processes & output** to carry the exact selected task into its diagnostic view. Blackboard sections retain author/version context. Process inspection shows task-owned process state and the latest retained output, bounded by the source to 30 lines / 8 KiB. Process lists and swarm lists have 100-record pages; **All swarms** or **All processes** returns from a selected detail to the preserved inventory page. Swarm filters stay bound to the selected repository. These live inventories can change between page requests, and the explicit 100000 offset safety limit is reported if reached.

The app exposes the Hub's available data under its existing authorization and recording policy. Detailed logs, captured trace content and process output require detailed diagnostics to be enabled; the app does not enable recording implicitly. The service-log catalog covers files managed by the Hub. Operating-system event logs, external provider dashboards and independent Ollama/service-manager logs are not imported. Retention and recording limits cannot reconstruct data that was never captured or has expired. The active-request summary is a reported sample capped at 24; scheduler pending/running counters are reported totals.

### Follow a request

Open a trace from a request, run or trace inventory. **Overview**, **Output**, **Thinking**, **Tools**, **Input**, **Events** and **Raw** separate the recorded content. Local input, output and thinking are displayed as captured; an empty or uncaptured field is labeled explicitly. Thinking is shown only when the backend actually records it.

**Active requests** shows measured elapsed time and keeps the complete request identifier. **Find recorded trace for this request** from an active or historical request uses that exact ID and clears unrelated saved trace filters. The global active list remains a sample of at most 24 requests; it does not invent a project or completion state for rows that do not report one. In the trace inventory, **All**, **Running** and **Failed** provide direct state filters, and **Open trace** opens the selected trace.

**Input** keeps the original captured request separate from the effective model payload. New tool events do not replace the request with their arguments. If both payloads are identical, the content is shown once with an explicit explanation.

Active traces update about once a second while the window is focused and no competing operation is running. **Pause live updates** freezes polling without losing the result. **Refresh trace** reads the selected trace again. A failed update preserves the last captured content and pauses automatic reads; it never retries a write. Late responses from a different trace, project or view do not replace the selected result.

**Follow output** controls the output reader separately from polling. Following stays at the latest received text; scrolling up lets you inspect earlier content, and re-enabling Follow returns to the end. The live reader shows the bounded latest output and thinking with explicit offsets when earlier captured content exists. **Trace tools** provides exact content paging for the full retained output. The update indicator reports whether data is live, waiting, updating or paused, and when the last successful observation arrived.

The event list deduplicates sequence numbers and keeps at most 500 events within a 2 MiB display buffer. Gaps, server truncation and omitted desktop events are visible. **Next event page** follows the returned forward cursor; a backward page opened through **Trace tools** instead offers **Older event page** and pauses live updates. **First event page** reloads the start of retained history. **Trace tools** retains explicit cursor controls, content paging, metrics and redacted export. Raw/local inspection and sanitized export remain distinct operations.

### Understand a task

**New task** is the first action above the inventory filters. It opens the full editor; **Close editor** returns to the inventory and **Resume task draft** restores unfinished work. The editor follows three steps: **Define the outcome**, **Set the acceptance criteria**, and **Add boundaries & context**. In a wide editor, outcome and acceptance occupy the main column while optional context sits on the right; narrow windows stack the steps. Identifiers and other administrative metadata stay secondary to the requested outcome and its checks.

The task inventory uses whole-card selection, with the goal first, followed by reported status, owner, update time and an available next step or blocker. It displays two columns when space permits and one in compact windows. The search field submits on **Enter**; the state selector reloads immediately. **More filters → Filter loaded tasks** narrows only the current page and shows its active filter above the cards. Server search, local filtering and page size keep their separate meanings. **Contract** shows the next step, blockers, goal, criteria and scope. **Run history** shows recorded events from current and earlier revisions in the selected repository, with explicit paging and retention limits. Task contracts and mutations still require the current source snapshot. **Verification** reports the completion gate and individual evidence; reported task status is separate from verified completion. Missing observations remain unknown.

The task title and section controls stay together above the result, including in compact windows. **Edit contract** opens the full editor; **More actions** exposes task search, status transitions and the remaining controls. **Back to task list** reloads the normal inventory and retains edited fields. **Technical data** remains an explicit secondary view. Recorded trace/request links use the exact identities supplied by the Hub; no link is inferred from arbitrary event text.

Read-only task inspection does not need a mutation confirmation. Contract revisions, state changes, failure and completion still require explicit confirmation and the applicable scope, revision and evidence checks.

**Open task** from an asynchronous job or work order opens the recorded task directly, regardless of saved inventory filters. To connect a plan task to execution, select the clean plan task, choose **Choose execution task from Tasks**, select its execution task, then use **Link to plan task**. The confirmation retains the exact plan, task and observed revision. Existing unsaved work is preserved; a stale plan revision requires returning to the plan and reloading it.

The plan board offers **All**, **Open**, **Blocked** and **Completed** filters. Depending on workspace width, it shows one, two or three status columns at a time. **Previous columns** and **Next columns** reveal the remaining columns, with the visible range shown above the board. The whole task card opens its record; **Compact cards** shortens cards while retaining a next step or blocker. Search matches words across task/plan titles, identifiers, descriptions, next steps, blockers and acceptance criteria. Counts describe the loaded inventory; any display limit is explicit. Completed and verified are separate observations. Cancelled tasks remain visible in All and do not appear as open work. **Clear filters** restores the loaded board without another server request.

### Continue safely

Home's **Continue working** cards and the status bar's **Unsaved work** button lead directly to edited plans, task contracts, project/Hub settings, knowledge records and new plan/task forms. **Resume** restores the original editor and selected identity. The list contains actual changed forms rather than inferred recent activity.

Normal navigation, including task and trace links, preserves each view's selection and drafts in a bounded session cache. Dirty entries are retained; reaching the draft limit asks you to save or discard work before leaving the current view. Changing project or Hub installation, or closing the native window with unsaved work, offers **Keep working**, **Review drafts**, and an explicit discard action. Selecting the current project does not reset its forms. Drafts are kept only in the current window, not persisted across exits or crashes.

Refreshing a task or project configuration preserves edited fields. Failed writes retain the text; revision conflicts require review and a fresh observation. A confirmed write clears only its exact submitted draft, including a cached form when you navigated away while it was saving. Text entered after submission stays unsaved. New plan/task forms have individual discard controls. Closing the GUI still leaves the Hub service running.

The status bar's **Operations** button opens running operations and retained background results. Use search and **All / Running / Needs attention / Completed** to locate a result. **Current workspace only** excludes earlier project or installation scopes. Cards distinguish success, failure and unknown or missing outcomes. Dismissing a result removes it from this session's list. **Dismiss shown completed** clears visible results with a reported success. An unknown outcome requires a fresh check before repeating the operation.

Failed requests and unknown outcomes also appear on the affected page, including Home, with a concise explanation and expandable details. **Reload current view** reads fresh state; it never repeats the failed write. Navigation preserves the scoped error until fresh state replaces it.

Repository knowledge has **Browse**, **Declarations**, **Task handoffs**, and **Advanced** tabs. Browse starts with a compact search field (**Enter** to submit), **Browse all** and immediately readable results. Declarations follows **Write → Review → Save**; supported records use title, statement, kind and evidence-layer fields. **Advanced → Repository changes** retains revision/path comparison and impact operations. Switching a dirty declaration or choosing **New declaration** preserves the current text and preview until you choose **Keep editing** or **Discard and continue**. Confirmation rechecks the exact selected record and revision; catalog reordering does not change the target, and an unknown save outcome keeps its recovery context. Handoffs are selected by task goals and reviewed before publication or resumption; historical context never substitutes for current execution or verification evidence.

## Portable build

The Native desktop CI workflow builds locked Rust dependencies and produces portable ZIPs for Linux x64, Windows x64, macOS Intel and macOS Apple Silicon. Stable tagged releases require Windows Authenticode signing and a Developer ID-signed, notarized macOS app bundle; missing signing or notarization credentials fail the tag workflow. Configure these repository secrets: `WINDOWS_SIGNING_CERTIFICATE_PFX` (base64 PFX) and `WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; `APPLE_SIGNING_CERTIFICATE_P12` (base64 PKCS#12), `APPLE_SIGNING_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. Those builds emit signer/notarization receipts bound to the exact release binaries. Linux remains checksum-verified and is not described as code-signed. Pull request and untagged CI artifacts are unsigned and cannot pass the release gate. Verify the archive and install it with `tools/install_desktop.py` using its documented required arguments (`python tools/install_desktop.py --help`). The installer uses version-specific binary paths and creates a per-user Windows Start Menu shortcut, Linux application entry, or macOS application bundle. Official macOS release installs use the verified notarized app archive. The service lifecycle remains separate. Uninstall removes only launcher entries owned by the same Hub installation. If an existing installation has the retired unversioned executable, update writes an atomic `pending` migration marker before removal and a `complete` marker after; rerunning update resumes pending cleanup or completion. A clean install writes no migration marker. Incomplete migration returns an installation error and stays visible in the update report, even though the versioned binary may already be installed; the Hub update remains independent. No launch fallback uses the retired path. For headless installs use `tools/setup.py --skip-desktop`; the `.desktop-disabled` marker prevents subsequent automatic downloads. To opt back in, remove this marker from the trusted installation and install the verified release asset manually. The previous versioned desktop process is not overwritten while running. A failed desktop download does not invalidate a successful independent service update; consult the desktop result in the update report.

## Operation and privacy

Select a repository for scoped operations. The typed CLI operation catalog supplies the relevant knowledge, client setup, generation, inventory and maintenance forms. Reads are bounded and do not implicitly start the Hub. Settings → Instruction compression stages candidates without changing sources, then reviews an exact manifest and shows the source and candidate before use. Apply and restore require a matching manifest digest, repository/staging scope, and explicit confirmation; they do not rerun inference. Direct compression `--apply` was removed. Trace detail supports event cursors, metrics, content pages and server-redacted export. Refresh views explicitly; the focused 30-second cycle refreshes Observability, performs a lightweight health probe on other views and adds a bounded in-session telemetry sample on Overview. Activity combines live service status and cursor events; optional one-second follow pauses when unfocused. Mutations use named, validated operations and confirmation. The local trace workspace displays captured content literally; server-redacted export keeps its separate sanitization contract.

Models → Routing & configuration shows allowlisted values from the redacted Hub configuration: configured role defaults, provider/fallback preferences, and execution-profile settings. Hardware overlays may change the active route; installed and loaded inventories and live runtime profiles are separate views.

Home's **At a glance** shows the connection state, active and queued work, and available request observations; **Performance & health** provides the detailed summaries. **Models → Hardware** opens a dedicated summary that leads with detected processor capacity, memory and graphics inventory. Live usage is secondary and appears only when the platform provider reports it. Detected accelerator identities are visible; **Reported hardware details** contains the bounded inventory and measurement descriptions, and **Technical data** retains the underlying response. **Models → Accelerators** also exposes the reported reservation state. RAM use is estimated from the sampled available-memory value. Unsupported sensors, stale readings, and inventory-only devices are identified instead of treated as zero or live measurements.

Instruction Compression uses the configured staging directory by default. An optional override is applied consistently to staging, review, apply, and restore; staging may create it beneath an existing non-link parent, while manifest operations require an existing non-link directory. The selected path is included in confirmations.

Settings → **Preferences** edits the hardware profile and the supported preprocessing, code-intelligence and Hub feature switches with typed controls. Appearance offers system, light and dark themes. The view reports each available default, effective value and source without exposing host paths or secrets. Save writes only changed fields; reset removes runtime overrides. Save, telemetry changes and reset are bound to the loaded runtime-override revision and require a reload after a concurrent edit. Restart-required results are shown explicitly. Telemetry mode is a separate control because it can change sensitive-content retention.

## Changes & commits

Select a repository root and open **Changes & commits** for summary, details, local-model advisory commit messages, PR and release comparisons. Page through groups with the observed revision; after edits refresh the plan. These summary and comparison views are read-only; separately confirmed local Git transaction actions are described below. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md).

## Release status

On a Git checkout, **Updates** compares the current branch with its last fetched upstream. Install release packages from a managed installation.

See [architecture and acceptance](DESKTOP_PARITY.md) for capability coverage and platform requirements, and the [current audit](audits/2026-12-01-public-master-audit.md) for observed findings and verification results. Release acceptance requires supported-platform CI, installed runtime checks and required repository protections. Passing builds alone do not establish complete behavioral parity.

The native desktop workflow defines bridge tests against a real loopback HTTP server in an isolated installation with model startup disabled, including one-shot bridge dispatch, scoped statistics and offline behavior. Their presence is not a passing result on the current commit. Graphical interaction, managed service startup, model inference and signed release acceptance require their own evidence.

### Reviewed Git transactions

**Changes & commits** exposes staging preview/apply and an **Ordered staged commit sequence** panel. Supply explicit paths, the observed revision and exact staged tree; re-observe after staging. The panel can suggest a sequence, preview it, inspect receipt status, run the configured `git_commit` verification policy and confirm a matching verified sequence. Other exact-tree verification commands use `hubctl changes sequence-verify`. There is no standalone single-commit bypass: publication requires current receipts and the matching preview digest. Recovery list/inspection/reconciliation remains explicit. These are local Git operations; they do not authorize a remote push. The bridge accepts typed operations, not an arbitrary shell command.

## Verified execution

Tasks → Create task requires each acceptance criterion on its own line with an explicit `source_review:`, `test:`, or `benchmark:` evidence type. Session-scoped tasks also require a session ID and bind it to task context. Tasks → Work Center shows the canonical verification projection for a scoped Agent OS task, pages the full obligation hierarchy and newest-first receipt history separately, opens that task's event history in Activity, and runs its independent critic review. Receipt history classifies current verified, stale or failed receipts and marks older evidence superseded. Required critic review blocks completion until current reviewer identity and task binding are verified. Tasks → Plan execution retrieves the bounded plan-level execution validation. Completion remains gated by Agent OS. See [Verified execution](VERIFIED_EXECUTION.md).

When creating a plan task, use the same typed acceptance criteria. **Create execution task from this plan** prepares a task draft from the saved criteria and execution graph, including its dependencies and other verification metadata. Review and create that task, then bind its exact task/session identity to the observed plan revision. Save or discard plan edits before binding; an edited draft cannot replace the saved contract used for the binding check.
