# Native Local AI Hub desktop

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Parity and acceptance](DESKTOP_PARITY.md)

This guide describes the native application's checked-in UI and operation contracts. Use the exact revision's build, bridge and installed-runtime results before deploying it. Historical repairs and their evidence are recorded in the [December 1 audit](audits/2026-12-01-public-master-audit.md); the guide itself is not a passing end-to-end receipt.

The Rust/egui desktop is a separate local operator application. The Hub continues to provide the existing Python service, HTTP and MCP APIs. Closing the desktop does not stop the Hub; use explicit Start, Stop or Restart controls. Reads never start the Hub implicitly.

When the window is focused and the Hub is online, the desktop prepares the first page of Projects, then Run history, Index inventory and Tasks one at a time. Opening a prepared page reuses its data. Desktop writes invalidate cached inventories immediately. The desktop checks local Hub data files for changes every two seconds and refreshes the affected open inventory. After 30 seconds, reopening a cached view checks for updates even when no file change was observed. Refresh requests a new read or joins a matching read already in flight. Changing projects or installations clears prepared data.

## Build and launch

Install a stable Rust toolchain satisfying the minimum declared in [Cargo.toml](../desktop/Cargo.toml), currently Rust 1.95, and the platform OpenGL development/runtime libraries. On Ubuntu 22.04 CI installs libgl1-mesa-dev, libxkbcommon-dev, libxkbcommon-x11-0, libxkbcommon-x11-dev, libwayland-dev, libx11-dev, libxi-dev, libxcursor-dev and libxrandr-dev. Linux X11 installations also require the XKB X11 runtime (`libxkbcommon-x11-0` on Debian/Ubuntu) and working OpenGL/EGL drivers. The configured Glow renderer also needs a working platform graphics runtime on Windows and macOS; CI software-rendering smoke does not prove physical GPU behavior.

```sh
cargo build --manifest-path desktop/Cargo.toml --release --locked
python tools/hubctl.py desktop
```

The `desktop` CLI command launches the application, as do an installed platform launcher or the native binary itself. There is no web fallback. The wider Hub control surface also includes CLI and MCP. A stopped Hub can be started from the desktop. Configure the existing Hub installation and Python executable in the app if automatic discovery is unsuitable. The CLI searches `bin/desktop/<package-version>/local-ai-hub-desktop` (with `.exe` on Windows), then `desktop/target/release/` under its own Hub root. It does not find a binary built in an unrelated checkout. `pip install` alone does not supply the desktop.

Choose **Exit desktop** in the status menu in the app toolbar or in the tray menu to quit the desktop and leave the Hub service running. The app checks for unsaved work before quitting.

For an isolated desktop check, the [native smoke tool](../tools/desktop_smoke.py) uses a temporary settings file. The app associates that file with its own window instance, so the check can open beside the installed desktop. The tool also supports an isolated Hub configured with a separate state directory and loopback port.

For a local verified binary, `tools/install_desktop.py` requires the binary path, its SHA-256 and matching `--version`; official release installation instead requires `--from-release`, exact `--version` and `--revision`. Inspect `python tools/install_desktop.py --help` before selecting either route. Setup's `--skip-desktop` option is available through `tools/setup.py`; not every bootstrap wrapper forwards it.

## Find your work

The desktop has seven primary sections in one sidebar. Selecting a section opens its default view. The expanded sidebar shows the current section’s views by workflow. In compact mode, section icons stay in the sidebar and the quick tabs and **More views** menu appear above the content. Use **Find in this section** in the expanded sidebar or in the compact menu to search by name or purpose. The toolbar toggle switches layouts.

| Section | Main workflows |
| --- | --- |
| Home | Connection status, project entry points, unsaved work, current workload, activity and available telemetry |
| Projects | Choose a repository, inspect project/worktree status and edit project configuration |
| Work | Tasks, plans and the plan board; runs, verification, incidents, requests and coordination |
| Knowledge | Search sources, edit supported declarations, review records and transfer task context |
| Models | Configured routes, installed/loaded models, embeddings and reranking, adaptive optimization, hardware and evaluation |
| Diagnostics | Health, logs, recovery, storage, maintenance and exports |
| Settings | Language and appearance, runtime preferences, activity mode, updates and client integrations |

The interface starts in English regardless of the operating-system language. Choose **Čeština** under **Settings → Appearance** to switch to Czech; the choice is saved on this device. Translation changes presentation only: project paths, model/provider names, operation IDs, backend values and user-authored content remain unchanged.

Use **Find a view** (**Ctrl/Cmd+K**) to search by name or by what you want to do, such as “restore archive”. Use **Ctrl/Cmd+L** or the toolbar project button to open the registered-project selector. Search project names and choose from **Registered project**; duplicate names show the shortest distinguishing folder name. **All projects** returns to aggregate scope. The selector does not ask you to enter a folder path. To open a new folder, go to **Projects** and choose **Open folder…**; register it there if it should appear in the selector and receive indexing. Use **Ctrl/Cmd+F** to filter the current inventory and **F5** to refresh the current view. In Tasks, **Ctrl/Cmd+F** focuses the project task search. Press **Enter** to submit it. **Back / Forward** and **Alt+Left / Alt+Right** revisit this project's views and restore their filters, selected records and drafts. The Projects inventory shows indexing progress and search counts. Project cards, Home and archive readiness show status details for the current state only: historical indexing errors disappear when healthy, and stale or degraded preprocessing snapshots hide old error details until refresh; waiting reasons appear only while waiting, and paused projects do not repeat stale waiting text. A missing project folder stays in the inventory, marked **Folder missing**. In **Index inventory**, registered indexes show their project and its folder availability.

**Example:** To switch projects, press **Ctrl/Cmd+L**, filter by project name, then choose from **Registered project**. Press **Enter** to open a single filtered match. Projects with the same name show the shortest distinguishing folder name. Hover over a choice to see the full root. To add another project, open **Projects → Open folder…** and choose **Indexing controls → Register** if it should join the list. Choose **All projects** to return to aggregate scope.

The selector focuses the registered-project filter when the list is ready, including when the Hub reconnects while the selector is open. After a successful registration or removal, the desktop refreshes the open **Projects** inventory and reloads the selector from that inventory. The write result is available under **Operations**. If the list is unavailable, choose **Browse registered projects** to open the inventory. A cached list is marked as the last loaded list.

The Requests view shows up to eight recent background results. Open **Operations** in the status bar to review more results and running operations; its filters control which entries are visible. In **Export & restore**, **Choose project…** and **Change project…** open the project chooser, with registered choices first and folder entry available for archive destinations.

Choose **Project knowledge** on a project card to open Knowledge for that exact registered folder. When the actions are still loading, wait for **Browse** to appear. If the catalog load fails, **Reload current view** retries in the same project. Open **Index inventory** from the Projects navigation to filter index metadata on the current page. This inventory does not search indexed source contents. If it is empty, the page shows that state without filters or page controls. Choose **Search project knowledge** to open Knowledge for the selected project and search its records; on aggregate scope, select a registered project in the toolbar first.

Projects, knowledge, settings, asynchronous jobs and other full workflows open in a dedicated **Workspace**. **Results** opens the last response, and **View result** highlights an operation that has returned new data. Projects, project settings and Knowledge place this secondary action beside Refresh; **Workspace** returns to the preserved form. Other full workflows retain the Workspace/Results tabs. Inventory filters stay visible above their records. **Expand workspace** gives longer controls the main content area; **Back to results** or **Escape** returns without discarding their text. Record details show the title, status, purpose, criteria and available evidence; identifiers and technical fields are secondary. On the plan board, select a card and choose **Edit details in workspace**. The editor keeps **Review changes** in view while you scroll. Confirm the review to save the edited fields.

### Read the visual workspace

The unified sidebar uses native vector icons and shows section names when expanded. Open Sans body text, semibold neutral headings and blue action accents establish a shared hierarchy across light, dark and system appearance. Cards, semantic status badges, aligned records and consistent spacing help distinguish actions from information. Status text remains visible alongside color.

Home offers one primary action suited to the current state: continue a draft, start the Hub, check the connection, view all requests or open the selected project's tasks. With **All projects** selected, **Project overview** shows project counts and opens the full registry through **Browse projects**. The next card shows active requests for the current process and the scheduler's running and queued jobs. Use **Previous projects** and **Next projects** to browse up to eight loaded project groups per page. **View all requests** opens unfiltered request history. Exact project paths distinguish duplicate names, and trace links retain the complete request identity. Project cards mark missing folders when the Hub reports their availability. Missing, partial, warming and stale observations retain explicit labels. Home also indicates when indexing is disabled. Browsing the loaded project cards requires no additional requests.

With a project selected, project tools sit on the left and **At a glance** on the right in a wide workspace; narrow windows stack them. Entire tool cards and workload metrics are clickable, with keyboard focus outlines. At a glance shows the connection state, loaded workload counts and available latency observations. An empty latency history uses a compact explanation until actual samples arrive. **Performance & health** opens detailed workload, request latency, hardware, token-efficiency and live-sample summaries; **Back to overview** returns to the entry screen.

Home also shows the reported hardware profile and any observed health warnings. **Monitor & troubleshoot** opens live requests, request traces, service logs and Changes & commits directly. Missing measurements stay separate from a reported zero.

Comparison bars show recorded counts; capacity gauges require a valid reported percentage. Live curves retain missing samples as gaps, and a missing latest observation is labeled separately from the last reported value. Latency summaries describe only the loaded valid samples. No chart substitutes zero for unavailable data. Narrow windows stack panels, while larger windows show related metrics side by side.

The plan board uses flat status columns with a distribution of the loaded tasks. Record details show the selected record's title and status above its actions. Next steps and acceptance criteria appear before contextual facts and full-width repository paths. Identifiers and technical data are available in their own sections. Project cards show repository state and measured preprocessing progress. Settings use distinct editing groups. The command palette, navigation history, drafts and technical record access remain available.

Projects place **Open workspace**, **Settings**, and the project's other destinations directly on each card. The active root has a **Current** badge. If a confirmation or draft prompt blocks a scope change, project-opening actions are disabled until that prompt is resolved. Use search, status filters and **Sort & group** when the list contains repositories. The indexing badge reports whether indexing is enabled, paused, disabled or unknown. **Indexing controls** contains global and selected-project maintenance. **Indexing details** shows the recorded metadata. **Project settings** leads with its save state and groups indexing scope, model settings and file handling. Revision checks and confirmation apply to changed settings.

### Models and benchmarks

**Models overview** groups inventories, routing, retrieval, benchmarks, machine capacity, agent runtime and efficiency into navigable cards. Its **Results** tab retains the recorded analytics. **Settings → Activity mode** shows the observed mode separately from a proposed choice. Applying a choice uses the Hub's existing operation review.

**Installed models** and **Loaded models** have searchable cards and bounded pages. Loaded model cards and details show the reported runtime, memory, GPU share and context size. If some runtimes cannot be checked, **Loaded models** shows the confirmed rows and marks the list incomplete. **Routing & configuration** shows configured routes. **Task qualification** opens the Hub capability view, where task evidence and host measurements determine which routes qualify. **Ollama** lets you select an installed model or enter a model identifier before reviewing a download or removal. Removal explains its blocker until the exact installed model has a fresh, successful, nonresident observation. [Model capabilities](MODEL_CAPABILITIES.md)

For example, open **Installed models**, find a model by name, and choose **Benchmark…** on its card or from **Details**. The form carries the exact selected model and puts the run button beside the token and context limits. Review the prompt and limits before confirming. Benchmark runs and history use the Hub's detailed telemetry setting. In **Loaded models**, the model actions appear before the memory and context figures. In Settings, **Hardware profile** controls resource defaults and routing, while **Activity mode** controls how the running Hub shares the machine.

**Loaded models** uses the read-only `GET /api/models/resident` inventory and works with detailed diagnostics off. A fresh empty inventory says **No models in memory**; an unavailable or stale inventory says **Model inventory unavailable** and never implies an empty result. Individual models display only the memory and context measurements the backend supplied.

**Embeddings & reranker** shows each runtime's configured and active backend/device, loading state, errors, cache reuse and batching, plus reported memory pressure and background-work policy. **Adaptive optimization** shows runtime tuning, retained learning, evidence reuse and lossless token-routing measurements. Its per-model timings describe observed speed, not task quality. Disabled, unavailable, stale, warming and unreported sources keep their own labels; opening these views never starts inference.

In **Benchmark**, **Compare model routes** runs the same reviewed prompt through the automatic and high-complexity routes in sequence. **Results** displays both recorded responses, model names, elapsed times, token counts, cache state and any measured generation rate. A failed or uncertain route preserves the other route's response. Unknown outcomes are labeled explicitly and are never automatically retried; a cached response is not a fresh generation benchmark.

The benchmark operation chooser explains the work each option performs. **Model speed measurement** separates streamed first-token latency, complete call latency, output rate and the token-count basis. Its detail card retains queue/load timing, requested versus observed context, reported context recovery and model versus device-wide memory measurements. Estimated counts keep an estimate label. **Model quality check** shows the actual case denominator, expected-text and style-quality outcomes, execution failures and captured case output; search and the attention filter reach cases beyond the visible card limit. A successful suite response does not imply that every case passed. **Prompt preview** expands template variables and estimates size without claiming model inference. **Regression check** shows the reported baseline/current rates and changes in percentage points; it does not invent a previous sample count when the service did not supply one.

**Evaluation report** in Benchmark displays matched Hub-on/Hub-off task cohorts, the actual server time window, measured quality/test denominators, mean durations and the server's gate verdict. Unevaluated tasks do not become failed or successful measurements. **Laya capture** shows the independent training collector's process totals, pending queue, decision samples, preference pairs and retrieval triplets before the existing capture reasons and stages. Collection does not imply a trained model or measured quality improvement.

### Updates and transfers

In **Settings → Updates**, confirm **Check for updates** and use **Refresh** to read an in-progress check. **Review installation** shows the version and source revision before asking for approval to restart the Hub. This workspace also displays the last installation result, including a reported reason or recovery location. When the Hub receives a newer installation report, check again before reviewing another release. On a Git checkout, the workspace compares the branch with its last fetched upstream.

After an interrupted update, check the last installation result for confirmation that the previous service is ready. If the result reports a retained recovery location or an asset ownership conflict, keep the reported files available for recovery.

Verified updates can replace original bundled skills and plugins using the recorded file hashes. For installs without that record, the updater recognizes the original LF and CRLF files from releases 8.0.0 through 8.2.1. A local edit that conflicts with the incoming file stops the update, and files you added at separate paths are carried forward.

The project export card reads the selected project's indexing status, available file/card/RAG counts and measured progress. An incomplete index remains exportable after review, with a clear partial-index label. The workspace keeps a recent index observation for the selected project when an export receipt arrives. **Refresh index status** reads only the selected project. **View project indexing** opens its indexing controls. Diagnostic export remains available without choosing a project.

Export, import and diagnostic actions stay together above the indexing details, with their required inputs visible. **Results** shows the exact source or destination ZIP, reviewed project, reported restored counts and transfer outcome. An incomplete import retains its recovery and cleanup state; unknown outcomes do not offer automatic replay. **Back to archive actions** preserves the current inputs. Diagnostic passwords stay behind explicit reveal/copy controls even when technical view is selected.

**Example:** Choose the registered source project and open **Diagnostics → Export & restore**. Use **Choose export destination…** or enter a new ZIP path, then choose **Export project** and confirm the project and file. Check **View result** for the saved archive. To restore its indexed data into a different project, select that project, choose the saved ZIP and confirm **Import project**. Check the reported destination and restored counts in **Results**.

### Interface previews

These examples render the native egui interface with simulated observations. They illustrate light/dark appearance and compact layouts; they are not live-model measurements or installed-platform acceptance evidence.

The Home and section-navigation images are older snapshots from before `c5b82298` removed duplicate section destinations from the sidebar. The current navigation keeps primary sections in the sidebar and exposes section views through the quick links and searchable **More views** menu; do not use the older sidebar list in these images as current UI evidence.

| Workspace | Preview |
| --- | --- |
| Home and section navigation | [Light appearance](images/desktop-completeness/overview-light.png) |
| All-project Home | [Workspace overview](images/desktop-completeness/overview-all-projects-light.png) · [Compact overview](images/desktop-completeness/overview-all-projects-compact.png) |
| Embeddings, reranker and memory policy | [Dark appearance](images/desktop-completeness/search-runtimes-dark.png) |
| Independent route-comparison results | [Side-by-side output](images/desktop-completeness/route-comparison-light.png) |
| Live request output | [Compact dark layout](images/desktop-completeness/trace-output-compact.png) |
| Retained request output | [Compact content reader](images/desktop-completeness/trace-retained-compact.png) |
| Model speed measurement | [Hardware result](images/desktop-completeness/benchmark-hardware-light.png) |
| Evaluation cases | [Full result](images/desktop-completeness/benchmark-suite-light.png) · [Compact result](images/desktop-completeness/benchmark-suite-compact.png) |
| Dependency checks | [Diagnostic report](images/desktop-completeness/diagnostic-report-light.png) |
| Incomplete import | [Recovery receipt](images/desktop-completeness/archive-receipt-light.png) |
| Matched Hub on/off evaluation | [Measured samples and gate](images/desktop-completeness/evaluation-light.png) |
| Project export contents | [Partial indexing state](images/desktop-completeness/export-readiness-light.png) |

### Inspect the Hub from one place

**Diagnostics → Observability** combines Hub health, degraded dependencies, recording availability and workload with direct links to **Logs**, **Request traces** and **Recent errors**. Stale recording status is labeled as last reported. Unavailable sources appear as unknown. The active-request count covers the current Hub process. Open **Active requests** to inspect individual requests in pages of up to 24. While focused, the 30-second status cycle refreshes this health overview. A searchable directory groups diagnostic destinations into **Requests & logs**, **Work & agents**, **Models & resources**, and **Health & recovery**. Each card preserves Back/Forward navigation and draft protection.

In **Requests**, search and status, action and time filters apply immediately to the loaded page. Choose **Older** or **Newer** to browse retained pages; **Newest** returns to the latest page. **Reset filters** clears filters and returns to newest. The page shows its loaded and matching row counts, so a filter with no matches does not mean history is empty.

**Diagnostics** presents the completed dependency check report as readable cards. Failed and warning checks appear first; disabled components and missing verdicts retain their own states. The filter searches component names, reported statuses and details without changing the report totals. Each known component links to the relevant inspection workspace, **Open service logs** goes to logs, and **Open diagnostics export** opens the encrypted support export workflow. **Run checks again** obtains a new report. Successful delivery of a report does not mean every check passed, and an empty report does not establish health.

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

**Service logs** has a fixed source picker, including retained archives when present. Choose 100, 250 or 500 physical lines per page. **Latest** opens at the newest entry, and **Older** and **Newer** navigate retained history. Severity and text filters apply to the loaded page and preserve multiline exception context. Copy actions retain the visible original log text. **Follow** refreshes the latest bounded page every five seconds while focused. If a read fails, the last successful page stays visible with an error and **Follow** pauses. A stale cursor requires **Latest** before paging again. Returning to logs performs a fresh read.

When detailed telemetry is off, **Open telemetry settings** takes you to the controls that enable new log reads. Detailed telemetry can retain request content.

Log source states distinguish files not yet created from unavailable files and empty files. Pages identify missing data, byte limits and fragmented oversized lines. A cursor belongs to one source and file snapshot; rotation or truncation asks for a fresh latest page. Retained archives are separate sources, not a claimed continuous stream. Reads are bounded to 512 KiB per page, with at most 64 numbered Hub archives, three Hub stderr archives and three supervisor archives. A configured or observed retention beyond that catalog is reported explicitly.

**Agent telemetry** shows recorded MCP/hook JSONL events from the recorder destination configured for the Hub process. Structured rows show the recorded agent, tool, action, outcome, duration and token estimates; copying preserves the original JSON. The source reports whether file recording is enabled. Existing retained events remain readable when recording is off or minimal. Minimal mode only retains counters inside its producing process. Separate MCP/hook processes using another working directory or environment can write another file; the app does not search unrelated directories. The **Audit** workspace is a separate source: the Hub's SQLite telemetry events.

**Workflow usage** shows recorded daily outcomes, routing adoption, blocks, failures and measured latency/output-size distributions. These are outcome events, not unique task counts: one workflow can produce several events. Missing measurements remain unknown or gaps. **Hub capabilities** describes configuration availability, which is distinct from runtime health. **Repair priorities** shows the evidence, confidence, suggested next action and coverage behind each recommendation. Error evidence is paged; an empty recommendation list does not certify unobserved routes or disabled diagnostics as healthy.

From a task detail, use **Inspect → Shared blackboard** or **Inspect → Managed processes & output** to carry the exact selected task into its diagnostic view. Blackboard sections retain author/version context. Process inspection shows task-owned process state and the latest retained output, bounded by the source to 30 lines / 8 KiB. Process lists and swarm lists have 100-record pages; **All swarms** or **All processes** returns from a selected detail to the preserved inventory page. Swarm filters stay bound to the selected repository. These live inventories can change between page requests, and the explicit 100000 offset safety limit is reported if reached.

Detailed logs, captured trace content and process output require detailed diagnostics. The service-log catalog covers files managed by the Hub, and recorded data is available within its retention window. The active-request count covers the current process. Scheduler pending and running counters are reported totals.

### Follow a request

Open a trace from a request, run or trace inventory. **Overview**, **Output**, **Thinking**, **Tools**, **Input**, **Events** and **Raw** separate the recorded content. Local input, output and thinking are displayed as captured; an empty or uncaptured field is labeled explicitly. Thinking is shown only when the backend actually records it.

For example, open a row in **Active requests**, choose **Search trace events for this request** and open the matching trace. In **Output**, **Follow output** tracks the latest captured text. When the loaded trace has an exact recorded request ID, choose **Service logs** in the trace toolbar. This opens the latest Hub log page with that ID in the text filter. Turn on **Follow** to refresh the latest page, or clear the filter to see nearby entries. Use **Back** to return to the same trace. The shortcut is unavailable when the ID is missing, redacted, clipped or not marked exact.

**Active requests** shows elapsed time at the last refresh and verified request identifiers, including when detailed diagnostics are off. Long IDs show their beginning and end. Hover to read the full ID. **Search trace events for this request** uses the stored ID and clears saved trace filters. Redaction, missing provenance or possible truncation can prevent an exact link. Historical matches by stored ID carry unverified correlation. The active list shows the number loaded and the current-process total when fresh data is available. **Previous** and **Next** appear when there are more pages to browse or a previous page to return to. Each page holds up to 24 requests. Requests can move between pages as activity changes. The filter searches the loaded page. In the trace inventory, **All**, **Running** and **Failed** filter by state. Select a row to open its trace directly.

For a client inspecting the same live list, this requests its second page:

```sh
curl --fail "http://127.0.0.1:11435/api/live/status?light=1&scope=process&active_offset=24&active_limit=24"
```

`active_limit` accepts 1–24 and `active_offset` accepts 0–1,000,000. The response's `observability` object includes `active_request_count`, `active_requests_offset`, `active_requests_limit` and `active_requests_has_more` when fresh page data is available. Disabled, minimal or stale telemetry may not provide page metadata. Results describe the current process and can shift between calls as requests start and finish.

**Input** keeps the original captured request separate from the effective model payload. New tool events do not replace the request with their arguments. If both payloads are identical, the content is shown once with an explicit explanation.

Active traces update about once a second while the window is focused and no competing operation is running. **Pause live updates** freezes polling without losing the result. Choose **Refresh trace** or press **F5** to reload the selected trace. A failed update preserves the last captured content and pauses automatic reads. Late responses from a different trace, project or view do not replace the selected result. **Back to traces** returns to the list, where **Vision review** opens an image review in the same project.

**Follow output** keeps the reader at the latest received text. Scrolling away pauses following and live updates so a new tail does not remove the text being read. **Jump to latest** returns to the latest output and resumes updates. The live reader shows bounded output and thinking with explicit offsets when earlier captured content exists. **Earlier output**, **Read output from beginning** and the input/thinking/event content links open a retained-content reader inside the same trace workspace. **Earlier**, **Newer** and **Beginning** navigate character ranges; **Latest output** or **Back to trace** returns to the live workspace. The reader retains at most one 262,144-character server page and displays 8,192-character windows, with copy for the displayed window. Missing content, storage truncation and read failures stay explicit. A late or failed content read cannot replace the selected trace or a newer page. **Trace tools** also retains reviewed numeric field/offset access. The update indicator reports whether data is live, waiting, updating or paused, and when the last successful observation arrived.

The event list deduplicates sequence numbers and keeps at most 500 events within a 2 MiB display buffer. Gaps, server truncation and omitted desktop events are visible. **Next event page** follows the returned forward cursor; a backward page opened through **Trace tools** instead offers **Older event page** and pauses live updates. **First event page** reloads the start of retained history. **Trace tools** retains explicit cursor controls, content paging, metrics and redacted export. Raw/local inspection and sanitized export remain distinct operations.

In a compact window, an open retained-content reader keeps the action, state and full trace ID visible while secondary metadata and tabs move into **Trace details**. Event paging stays out of the reader, and bounded error details open separately so the captured text and read controls remain usable.

### Understand a task

In **Activity**, open a task event and choose **Find retained task content** when the event has a verified request ID. If the search finds one matching trace, choose **Read retained input** or **Read retained output** and confirm the field you want. If several traces match, open the relevant trace by its full ID. The reader reports when the selected field was never retained.

Open the full trace to see the effective model input alongside output in **Overview**. In **Input**, compare **Original request** with **Effective model input** side by side when there is room. Choose **Read full** in the heading of either preview to open its retained content. When the trace retained only event data, **Recorded input preview** identifies that preview. Use **Output** for the recorded response and **Events** to page through captured events.

When detailed telemetry is off, **Request traces** explains why access to retained content is unavailable. **Open telemetry settings** takes you directly to the recording controls. Detailed telemetry enables reading previously retained traces and recording future requests.

**New task** is the first action above the inventory filters. It opens the full editor; **Close editor** returns to the inventory and **Resume task draft** restores unfinished work. The editor follows three steps: **Define the outcome**, **Set the acceptance criteria**, and **Add boundaries & context**. In a wide editor, outcome and acceptance occupy the main column while optional context sits on the right; narrow windows stack the steps. Identifiers and other administrative metadata stay secondary to the requested outcome and its checks.

The task inventory uses whole-card selection, with the goal first, followed by reported status, owner, update time and an available next step or blocker. It displays two columns when space permits and one in compact windows. The search field submits on **Enter**; the state selector reloads immediately. **More filters → Filter loaded tasks** narrows only the current page and shows its active filter above the cards. Server search, local filtering and page size keep their separate meanings. **Contract** shows the next step, blockers, goal, criteria and scope. **Run history** shows recorded events from current and earlier revisions in the selected repository, with explicit paging and retention limits. Task contracts and mutations still require the current source snapshot. **Verification** reports the completion gate and individual evidence; reported task status is separate from verified completion. Missing observations remain unknown.

The task title and section controls stay together above the result, including in compact windows. **Edit contract** opens the full editor; **More actions** exposes task search, status transitions and the remaining controls. **Back to task list** reloads the normal inventory and retains edited fields. **Technical data** remains an explicit secondary view. Recorded trace/request links use the exact identities supplied by the Hub; no link is inferred from arbitrary event text.

Read-only task inspection does not need a mutation confirmation. Contract revisions, state changes, failure and completion still require explicit confirmation and the applicable scope, revision and evidence checks.

**Open task** from an asynchronous job or work order opens the recorded task directly, regardless of saved inventory filters. To connect a plan task to execution, select the clean plan task, choose **Choose execution task from Tasks**, select its execution task, then use **Link to plan task**. The confirmation retains the exact plan, task and observed revision. Existing unsaved work is preserved; a stale plan revision requires returning to the plan and reloading it.

The plan board offers **All**, **Open**, **Blocked** and **Completed** filters. Depending on workspace width, it shows one, two or three status columns at a time. **Previous columns** and **Next columns** reveal the remaining columns, with the visible range shown above the board. The whole task card opens its record; **Compact cards** shortens cards while retaining a next step or blocker. Search matches words across task/plan titles, identifiers, descriptions, next steps, blockers and acceptance criteria. Counts describe the loaded inventory; any display limit is explicit. Completed and verified are separate observations. Cancelled tasks remain visible in All and do not appear as open work. **Clear filters** restores the loaded board without another server request.

To edit a planned task, select its project, open **Work → Plan board** and open the task card. **Edit details in workspace** opens the draft for that exact card. Use **Review changes** and confirm the edit. Once the Hub confirms the card and its revision, continue with **Choose execution task from Tasks**. If the save response cannot be verified, reload the card and review your draft. In a compact window, scroll down in the task chooser to reach the execution cards.

### Continue safely

Home's **Continue working** cards and the status bar's **Unsaved work** button lead directly to edited plans, task contracts, project/Hub settings, knowledge records and new plan/task forms. **Resume** restores the original editor and selected identity. The list contains actual changed forms rather than inferred recent activity.

Normal navigation, including task and trace links, preserves each view's selection and drafts in a bounded session cache. Dirty entries are retained; reaching the draft limit asks you to save or discard work before leaving the current view. Changing project or Hub installation, or closing the native window with unsaved work, offers **Keep working**, **Review drafts**, and an explicit discard action. Selecting the current project does not reset its forms. Drafts are kept only in the current window, not persisted across exits or crashes.

Refreshing a task or project configuration preserves edited fields. Failed writes retain the text; revision conflicts require review and a fresh observation. A confirmed write clears only its exact submitted draft, including a cached form when you navigated away while it was saving. Text entered after submission stays unsaved. New plan/task forms have individual discard controls. Closing the GUI still leaves the Hub service running.

The status bar's **Operations** button opens running operations and retained background results. Use search and **All / Running / Needs attention / Completed** to locate a result. **Current workspace only** excludes earlier project or installation scopes. Cards distinguish success, failure and unknown or missing outcomes. Dismissing a result removes it from this session's list. **Dismiss shown completed** clears visible results with a reported success. An unknown outcome requires a fresh check before repeating the operation.

Failed requests and unknown outcomes also appear on the affected page, including Home, with a concise explanation and expandable details. **Reload current view** reads fresh state; it never repeats the failed write. Navigation preserves the scoped error until fresh state replaces it.

### Knowledge

For example, find a declaration about authentication by selecting its registered project and opening **Project knowledge → Browse**. Enter `authentication` and press **Enter**. While the search runs, the results area shows progress. A failed search shows its reason when available. Choose **Browse all** to read the project catalog, or **Read full statement** to expand a long result.

On an editable result, choose **Edit this declaration** to open its exact revision without loading the catalog first. Change the statement, choose **Review changes**, then confirm the save. Supported records use title, statement, kind and evidence-layer fields. Switching a dirty declaration or choosing **New declaration** preserves the current text and preview until you choose **Keep editing** or **Discard and continue**. Confirmation rechecks the exact selected record and revision. Catalog reordering preserves that target, and an unknown save outcome keeps its recovery context.

**Advanced → Repository changes** provides revision/path comparison and impact operations. **Task handoffs** are selected by task goals and reviewed before publication or resumption. Verify the resumed task with current evidence.

## Portable build

The Native desktop CI workflow builds locked Rust dependencies and produces portable ZIPs for Linux x64, Windows x64, macOS Intel and macOS Apple Silicon. Stable tagged releases require Windows Authenticode signing and a Developer ID-signed, notarized macOS app bundle; missing signing or notarization credentials fail the tag workflow. Configure these repository secrets: `WINDOWS_SIGNING_CERTIFICATE_PFX` (base64 PFX) and `WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; `APPLE_SIGNING_CERTIFICATE_P12` (base64 PKCS#12), `APPLE_SIGNING_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. Those builds emit signer/notarization receipts bound to the exact release binaries. Linux remains checksum-verified and is not described as code-signed. Pull request and untagged CI artifacts are unsigned and cannot pass the release gate. Verify the archive and install it with `tools/install_desktop.py` using its documented required arguments (`python tools/install_desktop.py --help`). The installer uses version-specific binary paths and creates a per-user Windows Start Menu shortcut, Linux application entry, or macOS application bundle. Official macOS release installs use the verified notarized app archive. The service lifecycle remains separate. Uninstall removes only launcher entries owned by the same Hub installation. If an existing installation has the retired unversioned executable, update writes an atomic `pending` migration marker before removal and a `complete` marker after; rerunning update resumes pending cleanup or completion. A clean install writes no migration marker. Incomplete migration returns an installation error and stays visible in the update report, even though the versioned binary may already be installed; the Hub update remains independent. No launch fallback uses the retired path. For headless installs use `tools/setup.py --skip-desktop`; the `.desktop-disabled` marker prevents subsequent automatic downloads. To opt back in, remove this marker from the trusted installation and install the verified release asset manually. The previous versioned desktop process is not overwritten while running. A failed desktop download does not invalidate a successful independent service update; consult the desktop result in the update report.

## Operation and privacy

Select a repository for scoped operations. The typed CLI operation catalog supplies the relevant knowledge, client setup, generation, inventory and maintenance forms. Reads are bounded and do not implicitly start the Hub. Settings → Instruction compression stages candidates without changing sources, then reviews an exact manifest and shows the source and candidate before use. Apply and restore require a matching manifest digest, repository/staging scope, and explicit confirmation; they do not rerun inference. Direct compression `--apply` was removed. Trace detail supports event cursors, metrics, content pages and server-redacted export. Refresh views explicitly; the focused 30-second cycle refreshes Observability, performs a lightweight health probe on other views and adds a bounded in-session telemetry sample on Overview. Activity combines live service status and cursor events; optional one-second follow pauses when unfocused. Mutations use named, validated operations and confirmation. The local trace workspace displays captured content literally; server-redacted export keeps its separate sanitization contract.

Models → Routing & configuration shows allowlisted values from the redacted Hub configuration: configured role defaults, provider/fallback preferences, and execution-profile settings. Hardware overlays may change the active route; installed and loaded inventories and live runtime profiles are separate views.

Home's **At a glance** shows the connection state, active and queued work, and available request observations; **Performance & health** provides the detailed summaries. **Models → Hardware** opens a dedicated summary that leads with detected processor capacity, memory and graphics inventory. Live usage is secondary and appears only when the platform provider reports it. Detected accelerator identities are visible; **Reported hardware details** contains the bounded inventory and measurement descriptions, and **Technical data** retains the underlying response. **Models → Accelerators** also exposes the reported reservation state. RAM use is estimated from the sampled available-memory value. Unsupported sensors, stale readings, and inventory-only devices are identified instead of treated as zero or live measurements.

Instruction Compression uses the configured staging directory by default. An optional override is applied consistently to staging, review, apply, and restore; staging may create it beneath an existing non-link parent, while manifest operations require an existing non-link directory. The selected path is included in confirmations.

**Settings** opens on **Hub configuration**. The hardware profile and feature switches show the values you can edit, with saved overrides filled in. **Defaults and active sources** lists the reported active values and their sources. For example, after saving `cpu`, the selector shows `cpu` while the running Hub can still report `auto`. The workspace shows when the Hub requests a restart. **Appearance** controls the desktop theme and language. **Activity mode** controls how the running Hub shares the machine.

**Review and save overrides** writes only changed fields against the loaded revision. Successful saves update the draft's baseline, keeping any edits made during the save. After a load failure or conflicting revision, reload Settings to recover a current revision. If the underlying values changed, review and discard the old draft, then reload before making a new edit. **Reset configuration overrides** and the separate live telemetry controls also require a reviewed revision. After a reset, choose **Refresh** to load the values from the remaining configuration sources.

**Example:** Choose `cpu` in **Hardware profile**, select **Review and save overrides**, and confirm the displayed change to `hardware.profile`. When the Hub reports that a restart is required, **Refresh** and open **Defaults and active sources** to verify the saved override and the active profile before deciding when to restart.

## Changes & commits

Select a repository root and open **Changes & commits** for summary, details, local-model advisory commit messages, PR and release comparisons. Page through groups with the observed revision; after edits refresh the plan. These summary and comparison views are read-only; separately confirmed local Git transaction actions are described below. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md).

## Release status

Install release packages from a managed installation. See [Updates and transfers](#updates-and-transfers) for the desktop workflow.

See [architecture and acceptance](DESKTOP_PARITY.md) for capability coverage and platform requirements, and the [current audit](audits/2026-12-01-public-master-audit.md) for observed findings and verification results. Release acceptance requires supported-platform CI, installed runtime checks and required repository protections. Passing builds alone do not establish complete behavioral parity.

The native desktop workflow defines bridge tests against a real loopback HTTP server in an isolated installation with model startup disabled, including one-shot bridge dispatch, scoped statistics and offline behavior. Their presence is not a passing result on the current commit. Graphical interaction, managed service startup, model inference and signed release acceptance require their own evidence.

### Reviewed Git transactions

**Changes & commits** exposes staging preview/apply and an **Ordered staged commit sequence** panel. Supply explicit paths, the observed revision and exact staged tree; re-observe after staging. The panel can suggest a sequence, preview it, inspect receipt status, run the configured `git_commit` verification policy and confirm a matching verified sequence. Other exact-tree verification commands use `hubctl changes sequence-verify`. There is no standalone single-commit bypass: publication requires current receipts and the matching preview digest. Recovery list/inspection/reconciliation remains explicit. These are local Git operations; they do not authorize a remote push. The bridge accepts typed operations, not an arbitrary shell command.

## Verified execution

Tasks → Create task requires each acceptance criterion on its own line with an explicit `source_review:`, `test:`, or `benchmark:` evidence type. Session-scoped tasks also require a session ID and bind it to task context. Tasks → Work Center shows the canonical verification projection for a scoped Agent OS task, pages the full obligation hierarchy and newest-first receipt history separately, opens that task's event history in Activity, and runs its independent critic review. Receipt history classifies current verified, stale or failed receipts and marks older evidence superseded. Required critic review blocks completion until current reviewer identity and task binding are verified. Tasks → Plan execution retrieves the bounded plan-level execution validation. Completion remains gated by Agent OS. See [Verified execution](VERIFIED_EXECUTION.md).

When creating a plan task, use the same typed acceptance criteria. **Create execution task from this plan** prepares a task draft from the saved criteria and execution graph, including its dependencies and other verification metadata. Review and create that task, then bind its exact task/session identity to the observed plan revision. Save or discard plan edits before binding; an edited draft cannot replace the saved contract used for the binding check.
