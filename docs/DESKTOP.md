# Native Local AI Hub desktop

[Documentation index](README.md) · [Installation](INSTALLATION.md) · [Parity and acceptance](DESKTOP_PARITY.md)

This guide describes the native application's checked-in UI and operation contracts. Use the exact revision's build, bridge and installed-runtime results before deploying it. Historical repairs and their evidence are recorded in the [December 1 audit](audits/2026-12-01-public-master-audit.md); the guide itself is not a passing end-to-end receipt.

The Rust/egui desktop is a separate local operator application. The Hub continues to provide the existing Python service, HTTP and MCP APIs. Closing the desktop does not stop the Hub; use explicit Start, Stop or Restart controls. Reads never start the Hub implicitly.

Run dependency checks such as `python -m pip check` while the Hub is online. Desktop-only replacements also leave the backend running. Coordinate a single restart for changes that actually need a new backend process. In `state/supervisor.log`, a service request records the action, controller and parent process IDs and recognized caller. A subsequent `disabled_marker` stop indicates a requested shutdown. Check the preceding request before diagnosing a crash.

On a normal launch, **Home → Overview** opens across all projects. Check the Hub status at the top before opening a project. If the service is offline, you can still open **Projects** from the sidebar. Starting the service requires a separate action.

On workspace pages, open **Data → Results** for the last ordinary read. **View result** opens a new operation result directly. Choose **Workspace** to return to the controls and your edits. In **Installed models**, select a model name to copy the exact name or inspect reported parameters. **Benchmark…** prepares the selected model for review without starting inference.

When the window is focused and the Hub is online, the desktop prepares Run history, Projects, Tasks and Index inventory one at a time. The project chooser, the all-projects overview and the archives view prioritize Projects. Opening a prepared page reuses its data when the project, filters and page match. Desktop writes invalidate cached inventories immediately. The desktop checks local Hub data files for changes every two seconds and refreshes the affected open inventory. After 30 seconds, reopening a cached view checks for updates even when no file change was observed. Refresh requests a new read or joins a matching read already in flight. Changing projects or installations clears prepared data.

## Build and launch

Install a stable Rust toolchain satisfying the minimum declared in [Cargo.toml](../desktop/Cargo.toml), currently Rust 1.95, and the platform OpenGL development/runtime libraries. On Ubuntu 22.04 CI installs libgl1-mesa-dev, libxkbcommon-dev, libxkbcommon-x11-0, libxkbcommon-x11-dev, libwayland-dev, libx11-dev, libxi-dev, libxcursor-dev and libxrandr-dev. Linux X11 installations also require the XKB X11 runtime (`libxkbcommon-x11-0` on Debian/Ubuntu) and working OpenGL/EGL drivers. The configured Glow renderer also needs a working platform graphics runtime on Windows and macOS; CI software-rendering smoke does not prove physical GPU behavior.

```sh
python tools/desktop_cargo.py
```

Run the build helper from the source checkout. It builds the existing release profile with the locked dependency graph; use `--debug` for the debug profile or `--offline` to require cached dependencies. It does not launch, install or replace the desktop.

For a configured shared adaptive Cargo launcher, set both `ADAPTIVE_CARGO_PYTHON` and `ADAPTIVE_CARGO_LAUNCHER` in the current process to its approved absolute regular-file paths. The helper uses the shared `hub` project, retains the existing target/cache and requests at most four jobs; explicit lower job counts, such as the knowledge-wheel bridge check's `-j 1`, remain in effect. A resource HOLD (exit 75), invalid/partial configuration or other launcher failure is terminal for this invocation; do not retry directly and defeat the admission decision. `--probe` on the shared launcher is advisory, not a reservation. With both variables unset the build uses local Cargo with a one-job default unless the operator supplied an explicit Cargo job setting; that direct path is not host-managed. The adapter does not enable a shared cache wrapper or change global Cargo configuration.

The `desktop` CLI command launches the application, as do an installed platform launcher or the native binary itself. There is no web fallback. The wider Hub control surface also includes CLI and MCP. A stopped Hub can be started from the desktop. Configure the existing Hub installation and Python executable in the app if automatic discovery is unsuitable. The CLI searches `bin/desktop/<package-version>/local-ai-hub-desktop` (with `.exe` on Windows), then `desktop/target/release/` under its own Hub root. The installed binary takes precedence over a fresh local source build; use the exact candidate binary path for isolated source smoke or separately install a verified candidate. It does not find a binary built in an unrelated checkout. `pip install` alone does not supply the desktop.

Choose **Exit desktop** in **Settings → Preferences → Desktop**, the toolbar status menu or the tray menu to quit the desktop and leave the Hub service running. The app checks for unsaved work before quitting.

For an isolated desktop check, the [native smoke tool](../tools/desktop_smoke.py) uses a temporary settings file. The app associates that file with its own window instance, so the check can open beside the installed desktop. The tool also supports an isolated Hub configured with a separate state directory and loopback port.

The smoke report records `desktop_binary_sha256` and `desktop_binary_layout`.
Pass `--expected-binary-sha256 <digest>` from the trusted build to verify the
executable before launch. The runner checks it again after measurement and
rejects a changed executable. Check `expected_binary_sha256_verified` to see
whether a reference digest was supplied. The installation path alone cannot
establish which revision produced the executable.

For a local verified binary, `tools/install_desktop.py` requires the binary path, its SHA-256 and matching `--version`; official release installation instead requires `--from-release`, exact `--version` and `--revision`. Inspect `python tools/install_desktop.py --help` before selecting either route. Setup's `--skip-desktop` option is available through `tools/setup.py`; not every bootstrap wrapper forwards it.
For a local verified binary, `tools/install_desktop.py` requires the binary path, its SHA-256 and matching `--version`; official release installation instead requires `--from-release`, exact `--version` and `--revision`. Inspect `python tools/install_desktop.py --help` before selecting either route. Normal local installation copies and verifies the candidate bytes. `--consume-built-binary` is an explicit move of the local release artifact over an existing installation, not a build or a copy: only use it with exclusive ownership of the source target and an independently verified receipt, never while a compiler may replace that artifact. Setup's `--skip-desktop` option is available through `tools/setup.py`; not every bootstrap wrapper forwards it.

## Find your work

Select a section in the sidebar to open its default view. The seven main sections stay at the top. Short lists such as **Home** show their views directly below. Longer lists have a **Find in this section** filter. In the expanded sidebar, press Enter to open a single match. Press Escape while typing to clear the filter. Filtering temporarily opens matching groups and preserves your previous group choices.

Open **Ctrl/Cmd+K** with an empty search to revisit up to five recent views in this project. Switching projects clears this list. Type a view name, a section and view together, or a term like `git`, `vram` or `logy`. Czech searches work without accents. Use the arrow keys to select a result, Enter to open it and Esc to dismiss the list.

Use **Views** beside the page title to switch within a section. **Find a view** or **Ctrl/Cmd+K** searches across the application. Search by symptom with “Hub offline”, “slow responses”, “stuck queue” or “timeout”. The search also understands Czech without accents, for example “pomalé odpovědi” or “co opravit”. If no views match, use a suggested shortcut to open health, latency or recent errors. Open **Details → Technical data** to inspect the response. Press **Ctrl/Cmd+F** to filter the fields, then **Clear search** to see all rows again. **Close technical data** returns to the workspace, which keeps its own scroll position.

| Section | Main workflows |
| --- | --- |
| Home | Connection status, project entry points, unsaved work, current workload, activity and available telemetry |
| Projects | Choose a repository, inspect project/worktree status and edit project configuration |
| Work | Tasks, plans and the plan board; runs, verification, incidents, requests and coordination |
| Knowledge | Search sources, edit supported declarations, review records and transfer task context |
| Models | Configured routes, installed/loaded models, embeddings and reranking, adaptive optimization, hardware and evaluation |
| Diagnostics | Health, logs, recovery, storage, maintenance and exports |
| Settings | Language and appearance, runtime preferences, activity mode, updates and client integrations |

The desktop starts in English. Choose **Settings → Desktop → Čeština** to save Czech on this device. Changing the language preserves paths, model names, IDs, backend values and your text.

| To do this | Use |
| --- | --- |
| Find a view by name or purpose | **Ctrl/Cmd+K** and a phrase such as “restore archive” |
| Switch projects | **Ctrl/Cmd+L** or the project button in the toolbar |
| Search the current list | **Ctrl/Cmd+F**. In Tasks, press **Enter** to submit the search. |
| Refresh the current view | **F5** |
| Return to a previous view or go forward | **Back / Forward** or **Alt+Left / Alt+Right**. History keeps filters, selection and drafts within the current project. |

**Projects** shows indexing progress and search counts. A missing folder remains listed as **Folder missing**. In **Index inventory**, check which project owns a registered index and whether its folder is available.

Project cards, Home and archive readiness show current problems. Waiting reasons disappear when waiting ends. Healthy, stale or degraded snapshots hide previous indexing errors. Refresh to see the latest status.

To switch projects, press **Ctrl/Cmd+L** and type part of a project name.
Matching folders appear below the search field. Press **Enter** for a
single match. If several folders share a name, check the path beside
the name and choose the correct row. Hover over it for the full path.
Choose **All projects** to return to the global view.

To add another project, open **Projects → Open folder…** and choose
**Indexing controls → Register** if it should join the list.

The selector focuses the registered-project filter when the list is ready, including when the Hub reconnects while the selector is open. After a successful registration or removal, the desktop refreshes the open **Projects** inventory and reloads the selector from that inventory. The write result is available under **Operations**. If the list is unavailable, choose **Browse registered projects** to open the inventory. A cached list is marked as the last loaded list.

The Requests view shows up to eight recent background results. Open **Operations** in the status bar to review more results and running operations. Its filters control which entries are visible.

Choose **Project knowledge** on a project card to open Knowledge for that exact registered folder. Choose **Declarations** for records or **Indexed files** for file contents. If the catalog load fails, **Reload current view** retries in the same project. Open **Index inventory** from the Projects navigation to filter project names and index metadata on the current page. The matching count is limited to rows returned on that page; root availability, last verification and index status are shown separately. If the Hub does not report a verification time, the inventory says so instead of displaying a fabricated date. This inventory does not search indexed source contents. If it is empty, the page shows that state without filters or page controls. Choose **Search project knowledge** to open Knowledge for the selected project and search its records; on aggregate scope, select a registered project in the toolbar first.

Inventory filters stay above the records. **Expand workspace** gives longer forms the main content area. **Back to results** or **Escape** returns without discarding the text. On the plan board, select a card and choose **Edit details in workspace**. The editor keeps **Review changes** in view while you scroll. Confirm the review to save the edited fields.

### Read the visual workspace

The expanded navigation groups views by section. On wide windows the heading
also offers a related view, keeping the selected project. Use the view search
or sidebar when the window is too narrow for that shortcut.

Record tables truncate long identifiers to keep columns aligned. Hover over a
value or open its detail to inspect the full identifier. In Changes & commits,
resetting the filters clears both the file search and status selection.

On **Task blackboard** and **Managed processes**, use **Choose from Tasks**
beside the current task ID to switch tasks. Expand the manual entry only
when you want to enter an ID directly. In wide **Telemetry history** rows,
a dash marks a missing duration or agent. A measured zero still shows as zero.

Tasks and Run history initially request 25 records. Use the next page or
choose a larger page size under the additional filters. Changing the page
size returns to the first page.

When several views open Tasks together, the Hub shares the work of rebuilding
the local task index. The first read after a checkout or record change may take
longer. Tasks managed in another worktree keep their original owner. The Hub
checks those records again before reusing the index.

The unified sidebar uses native vector icons and shows section names when expanded. Open Sans body text, semibold neutral headings and blue action accents establish a shared hierarchy across light, dark and system appearance. Cards, semantic status badges, aligned records and consistent spacing help distinguish actions from information. Status text remains visible alongside color.

With **All projects** selected, use the five tabs on **Overview**. They share the same loaded snapshot.

- **Right now** shows active requests for this Hub process and running and queued scheduler jobs. A request can also have a scheduler job. Read each count separately. Select a count to inspect its list. A loaded model can be idle. Check the reported model use before attributing a request to it.
- **Usage & estimates** shows cache activity and estimates for the selected period and pricing profile. When prices are incomplete, you can still compare input and output tokens. Open the telemetry report for details.
- **Recent requests** shows the latest retained HTTP records. Choose **Details** for the recorded action and project path, or **Trace** to look up a request with an ID. **View all requests** opens unfiltered history.
- **Project summary** shows registered folders, grouped counts and their indexing state. For projects with the same name, expand the group and compare folder paths. Hover over a shortened path to see the full location. **Previous projects** and **Next projects** page through the loaded groups. **Browse projects** opens the full inventory.
- **Diagnostic tools** groups shortcuts for investigating the Hub.

On **Right now**, select a request with an ID to find its trace. Below endpoint usage, open **Sample history** to compare earlier observations by age. **Performance & health** opens detailed summaries.

In **Project summary**, the first read can take a moment. Press **F5** to refresh. During a refresh of the same view, previously reported counts can remain visible. Check freshness warnings before acting. A missing count means the source did not report it. If the Hub is offline, use the connection action at the top.

With a project selected, workspace links appear below its name. **At a glance** uses the full width for current work, model use and measured trends. The top bar shows the Hub connection. Select a workload count for details. An empty latency history explains when samples will appear. **Performance & health** opens detailed workload, request latency, hardware, token-efficiency and live-sample summaries. **Back to overview** returns to the entry screen.

Home also shows the reported hardware profile and any observed health warnings. **Monitor & troubleshoot** opens live requests, request traces, service logs and Changes & commits directly. Missing measurements stay separate from a reported zero.

Comparison bars show recorded counts; capacity gauges require a valid reported percentage. Live curves retain missing samples as gaps, and a missing latest observation is labeled separately from the last reported value. Latency summaries describe only the loaded valid samples. No chart substitutes zero for unavailable data. Narrow windows stack panels, while larger windows show related metrics side by side.
The plan board groups loaded tasks by status. Select a record to read the next step and acceptance criteria. Identifiers and technical details have their own sections.

### Read project progress

In **Projects**, the percentage ring represents the whole job. The bar below
the phase name uses that phase's own measured file count. Open
**Preprocessing details** for coverage and timing. The highlighted dot
identifies the configured step. Steps can take different amounts of time.

The file bars compare each reported count with the inventory. They overlap.
A hashed file can also have a summary and indexed symbols. RAG file references
and documents available in search are separate measurements. Expand
**Not reported** for missing fields. A stale snapshot hides live rates and
phase progress. **Measure stored vectors** checks stored chunks separately.

On **Plan board**, the segments show how tasks are distributed across states.
In endpoint analytics, the marks on filters compare each count with the total.
An endpoint can be both slow and failing.

### Choose the right project

In **Projects**, compare the path under each name before choosing **Open project** or **Knowledge**. The **Current** badge identifies the selected folder. If two copies have the same name, use the differing folders in their paths. A missing folder cannot be opened. Choose an available copy or restore the original folder and refresh. Resolve any pending confirmation or draft prompt before switching projects.

Use search, status filters and **Sort & group** to narrow the list. The indexing badge reports whether indexing is enabled, paused, disabled or unknown. A percentage appears only for measured progress. **Indexing controls** contains global and selected-project maintenance. **Indexing details** shows recorded metadata.

Open the project's menu for **Settings**. Check the save state before changing indexing scope, model settings or file handling. Review the changes and confirm the save. The Hub checks the revision before applying changes.

### Preferences and project archives

Under **Settings → Client integrations**, select a project and choose the client by name. **Preview client configuration** shows the proposed configuration. Select **VS Code** to see **Apply VS Code configuration**. Changing the selection alone does not write client files.

In **Settings → Preferences**, select **Desktop** for language, theme and startup. Language and theme change immediately. Startup registration is a separate system change. Closing the window hides it when the tray is available. **Telemetry** controls the detail retained for requests. Read the notice about sensitive content before confirming detailed recording. **Hub settings** keeps edits in a draft until you review and confirm the save.

Use **Diagnostics → Export & restore** to create a new archive or restore an existing one. Each tab keeps its own file choice within a project. If you change the target in **Restore**, the tab stays open and the old ZIP selection clears. Choose the archive again for the new target. Cancelling the file picker leaves that choice untouched. Project archives carry indexes and cards. Bring the source files separately. Before importing, compare the full project path with the folder containing your source files. You can export encrypted diagnostics without selecting a project. A full progress bar means the bytes have transferred. Wait for the Hub's result before relying on the restored index. **Maintenance** opens the separate cleanup tools.

On **Export**, use **Choose project…** or **Change project…** to compare registered folders. Check the parent folder when names match. If the list is unavailable, choose **Refresh project list**. **Use for export** selects that project and keeps your ZIP destination. **Back to export** leaves both choices unchanged. Use **Choose another folder…** for a project outside the list.

### From a service issue to a log

Open **Diagnostics → Observability**. **Status** lists critical problems first. Expand the remaining issues to inspect a different one. **Trends** shows recorded work over time. **Tools** contains recording settings and the diagnostics directory.

In the **Diagnostic report**, check the time and the failed components first. **Open service logs** lets you choose the log source alongside the failure and warning counts. Check the source and timestamp before attributing an entry to a failed check. For an encrypted diagnostic archive, choose **Open diagnostics export**, select a new destination and review the confirmation. Opening the export screen leaves files unchanged.

On **Error groups**, choose a group by component, operation, count and last occurrence. **Error records** opens individual entries. **Choose log source** opens the catalogue. Select a current log or archive to read its latest page. The error group does not identify a file, so check the source and time before drawing conclusions. **Back to errors** returns to the groups.

Use **Search** to narrow the current page and choose a severity. Open **Display options** to change the page size or wrap long lines. **Reset filters** restores the whole loaded page.

**Export visible…** saves the filtered entries on the displayed page to a new JSON file, including continuation lines, page-local line numbers and the source page range. Existing files are left untouched. Recognized credentials are masked. Review the file for private content before sharing. Clipboard actions still copy the original text.

### Models and benchmarks

Open **Routing & configuration** and press **Ctrl/Cmd+F** to find a model, profile, setting or displayed value. **Clear filters** restores all groups. This view is read-only and hides sensitive values.

**Inference attempts** counts observed runs, including failures. **Events** can also include cache hits and shared responses. A recent event alone cannot establish the last model run. The overview lists observed attempts first. Inventory rows use the full model name and the same reporting period when showing activity from the last loaded summary.

In **Search runtimes**, choose embeddings, reranking, GPU memory or managed profiles. Compare the configured device with the active device and check any fallback reason. **Optimization** separates runtime tuning from individual model observations.

Speed measurements, prompt templates and route comparisons keep separate drafts. Before comparing speeds, check that inputs, actual contexts, token units and runtime settings match. A regression report compares summaries saved under the same label. It cannot verify the previous inputs or settings.

In **Models overview**, start with the status summary and loaded-model preview. **Installed models** is the primary action for browsing exact tags. The sidebar groups related views under **Models**, **Hardware**, **Telemetry** and **Laya / search**. In a narrow window, open **Views** to see those groups. The last ordinary response is under **Data → Results**.

Search the inventory by name. Select the exact tag to inspect its details or copy the name. Loaded models show the runtime, memory, GPU share and context size when reported. If only some runtimes respond, the list marks the confirmed rows as incomplete. A model in the library may be idle or unavailable.

**Models overview** links directly to **Installed models** and **Loaded models**. A list marked **Last known from Loaded models** comes from an earlier read in the same scope. Open **Loaded models** and refresh to check what is in memory now.

Choose **Benchmark…** on the row or in the detail to prepare that tag. Check the prompt and limits before confirming. Benchmark runs and history use detailed telemetry.

**Model management** in the library opens the Ollama download and removal controls. Removal requires a fresh, successful observation confirming the exact installed model is no longer resident. [Model capabilities](MODEL_CAPABILITIES.md) is under **Diagnostics → Capabilities**. In Settings, **Hardware profile** controls resource defaults and routing. **Activity mode** shows the observed mode separately from your proposed choice. Review the change before applying it.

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

Choose **Export** for project or encrypted diagnostic archives. Use **Restore** to import a project archive. **Results** shows the exact source or destination ZIP, reviewed project, reported restored counts and transfer outcome. Cancel in the file picker or during review to stop before transfer. Once started, the transfer cannot be stopped from this window. If recovery is pending, the Hub attempts recovery at startup. Check the destination before retrying an uncertain import. **Back to archive actions** preserves the current inputs. Diagnostic passwords stay behind explicit reveal/copy controls even when technical view is selected.

Choose the registered source project and open **Diagnostics → Export & restore**. Use **Choose export destination…** or enter a new ZIP path, then choose **Export project** and confirm the project and file. Check **Archive saved**, the ZIP path and the number of bytes written. The app checks the download length and ZIP signature in a temporary file before publishing the archive. An interrupted download leaves any existing destination untouched. Choose a new name if a file already exists.

To restore an archive, choose **Back to archive actions** and **Restore**. Check **Restore target**. Use **Change project…** to select another folder. Choose the saved ZIP and review both paths before confirming **Import project**. Check the destination and restored counts in the result. If the import outcome is unknown, check the recovery record before taking further action.

Keep the original source files in the target folder. The ZIP contains saved index data. When the result says indexing is queued, choose **Verify indexing in Projects** and check for paused or failed work. Wait for indexing to finish, then try a known symbol.

### Interface previews

These examples render the native egui interface with simulated observations. They illustrate light/dark appearance and compact layouts; they are not live-model measurements or installed-platform acceptance evidence.

The Home and section-navigation screenshots show an earlier layout. Follow the navigation instructions above for the current sidebar.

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

In **Work → Endpoint analytics**, switch between the list and rankings for the same period. In narrow windows, open **Filter & sort** to select a source or change the order. **Reset filters** restores the full list and default ordering.

**Diagnostics → Observability** combines Hub health, degraded dependencies, recording availability and workload with direct links to **Logs**, **Request traces** and **Recent errors**. Stale recording status is labeled as last reported. Unavailable sources appear as unknown. The active-request count covers the current Hub process. Open **Active requests** to inspect individual requests in pages of up to 24. While focused, the 30-second status cycle refreshes this health overview. A searchable directory groups diagnostic destinations into **Requests & logs**, **Work & agents**, **Models & resources**, and **Health & recovery**. Each card preserves Back/Forward navigation and draft protection.

In **Request history**, press **Ctrl+F** to search the loaded page. History covers all projects even when a project is selected in the toolbar. Choose **Failures** to isolate failed operations, including failures delivered over HTTP 200. **All HTTP statuses** leaves the transport status unrestricted. Select an action name to inspect the request. **Reset filters** clears the active filters. **Trace** looks up traces for its exact ID.

Search, status, action and time filters apply immediately to the loaded page. Open **More filters** to narrow results by part of a model name, project name or path, agent, route or action. Matching ignores case. Each filled field must match the same row.

Open **Sort & page** to change the order or page size, specify an exact action, or find traces by request ID. Switching between these two groups keeps the filters. Select the open group again to close it and give the results more space.

Choose **Older** or **Newer** to browse retained pages. **Newest** returns to the latest page. **Reset filters** clears all filters and returns to the newest page. Compare the matching count with the loaded count before concluding that history is empty. A trace link is available only when the record provides a usable request ID.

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

**Async jobs** lets you filter by state, action and period. Open **List options** to change the sort order or page size. A cancellation request can remain pending while a job runs. Check its reported state before starting another job.

**Worktrees** shows the last folders of each path to distinguish copies. Hover over the folder name to check the full path before opening it.

**Commands** opens on **All runs** with up to 24 running commands followed by up to 24 recent results. Choose **Running** or **Recent executions** to focus on one list. The command name excludes arguments. The execution class appears when the name is unavailable. **Details** shows the full working directory, execution ID, exact times in milliseconds, time limit and exit code when reported. The retained history flags truncated output when known and omits the output itself. An unavailable exit code does not imply zero. **Blocked** groups denials by reported reason. The server may return only the most frequent reasons.

The lightweight status response omits command history when detailed diagnostics are off. Unavailable history does not mean that no commands ran.

Open **Approved actions** and type in the operation picker. You can search by the original catalog name or its translated label. Selecting a result shows its fields. Check the selected project and complete the required fields before choosing **Run approved action**. Only named operations from the catalog can run. Command text and arguments remain hidden. Use **Command history** to return to the broker activity list.

**Service logs** has a fixed source picker, including retained archives when present. Choose 100, 250 or 500 physical lines per page. **Latest** opens at the newest entry, and **Older** and **Newer** navigate retained history. Severity and text filters apply to the loaded page and preserve multiline exception context. Copy actions retain the visible original log text. **Follow** refreshes the latest bounded page every five seconds while focused. If a read fails, the last successful page stays visible with an error and **Follow** pauses. A stale cursor requires **Latest** before paging again. Returning to logs performs a fresh read.

When detailed telemetry is off, **Open telemetry settings** takes you to the controls that enable new log reads. Detailed telemetry can retain request content.

Log source states distinguish files not yet created from unavailable files and empty files. Pages identify missing data, byte limits and fragmented oversized lines. A cursor belongs to one source and file snapshot; rotation or truncation asks for a fresh latest page. Retained archives are separate sources, not a claimed continuous stream. Reads are bounded to 512 KiB per page, with at most 64 numbered Hub archives, three Hub stderr archives and three supervisor archives. A configured or observed retention beyond that catalog is reported explicitly.

**Agent telemetry** shows recorded MCP/hook JSONL events from the recorder destination configured for the Hub process. Structured rows show the recorded agent, tool, action, outcome, duration and token estimates; copying preserves the original JSON. The source reports whether file recording is enabled. Existing retained events remain readable when recording is off or minimal. Minimal mode only retains counters inside its producing process. Separate MCP/hook processes using another working directory or environment can write another file; the app does not search unrelated directories. The **Audit** workspace is a separate source: the Hub's SQLite telemetry events.

**Workflow usage** shows recorded daily outcomes, routing adoption, blocks, failures and measured latency/output-size distributions. These are outcome events, not unique task counts: one workflow can produce several events. Missing measurements remain unknown or gaps. **Hub capabilities** describes configuration availability, which is distinct from runtime health. **Repair priorities** shows the evidence, confidence, suggested next action and coverage behind each recommendation. Error evidence is paged; an empty recommendation list does not certify unobserved routes or disabled diagnostics as healthy.

From a task detail, use **Inspect → Shared blackboard** or **Inspect → Managed processes & output** to carry the exact selected task into its diagnostic view. Blackboard sections retain author/version context. Process inspection shows task-owned process state and the latest retained output, bounded by the source to 30 lines / 8 KiB. Process lists and swarm lists have 100-record pages; **All swarms** or **All processes** returns from a selected detail to the preserved inventory page. Swarm filters stay bound to the selected repository. These live inventories can change between page requests, and the explicit 100000 offset safety limit is reported if reached.

From **Run history**, choose **Task processes** to see processes tracked for the selected task. Check the PID when names repeat. **Inspect process & output** opens the selected process by its Hub ID. **Process details** contains the command label, identifiers and process tree information. A missing output sample is shown separately from an empty buffer.

Detailed logs, captured trace content and process output require detailed diagnostics. The service-log catalog covers files managed by the Hub, and recorded data is available within its retention window. The active-request count covers the current process. Scheduler pending and running counters are reported totals.

### Follow a request

Open **Work → Request history**. History covers all projects, even when
you have selected a workspace in the top bar. To filter the loaded
records by project name or path, use
**More filters**. Check the parent folder when projects share a name.
**Reset filters** keeps the selected workspace.

Choose **Failures** to include operations
that failed even when the server returned HTTP 200. A status-code filter
answers a different question. For example, **4xx** shows only requests
whose HTTP status is between 400 and 499. **Reset filters** clears the
search and filters. Check the number of loaded entries before drawing
conclusions about older pages.

Select the action name to see the operation result, reported HTTP status and
elapsed time together. If the operation failed, check **Cause** for the
recorded explanation. **Escape** returns to the list. In an active request,
the elapsed time reflects the last refresh. The detail stays fixed while
you read it.

Use **Trace** on the row to search by request ID. In the detail, **Trace**
opens the linked trace when available. In that case **Find traces** also
offers a search by request ID. With only a request ID, **Trace** runs that
search directly. **Logs** filters service logs by request ID. Compare the time and
action before attributing an error to a particular request. A trace can
contain an HTTP status without any captured output. The **Raw** tab retains
the recorded response metadata.

In **Request traces**, **Filters** shows the full request ID and other
search criteria. **Clear ID filter** removes that ID from the search and
keeps your other filters. It leaves the stored request intact. **Trace tools**
opens the controls for an exact trace ID, event ranges and export.

Open a trace from a request, run or trace inventory. Read the result, model and duration at the top. Check whether the trace confirms actual use or only identifies an attempted or reported model. A failed operation may have a short explanation even when the HTTP request succeeded. Expand the technical details for the full recorded error, HTTP status, identifiers and measurements.

**Overview** shows output before input. Use **Output**, **Thinking**, **Tools**, **Input**, **Events** and **Raw** to inspect the recorded content. Empty or uncaptured fields are labeled. Thinking is available only when the backend recorded it.

For example, open a row in **Active requests**, choose **Trace** and open the matching trace. In **Output**, **Follow output** tracks the latest captured text. When the loaded trace has an exact recorded request ID, choose **Service logs** in the trace toolbar. This opens the latest Hub log page with that ID in the text filter. Turn on **Follow** to refresh the latest page, or clear the filter to see nearby entries. Use **Back** to return to the same trace. The shortcut is unavailable when the ID is missing, redacted, clipped or not marked exact.

**Active requests** shows elapsed time at the last refresh and verified request identifiers, including when detailed diagnostics are off. Long IDs show their beginning and end. Hover to read the full ID. Searching for traces uses the stored request ID and clears saved trace filters. Redaction, missing provenance or possible truncation can prevent an exact link. Historical matches by stored ID carry unverified correlation. The active list shows the number loaded and the current-process total when fresh data is available. **Previous** and **Next** appear when there are more pages to browse or a previous page to return to. Each page holds up to 24 requests. Requests can move between pages as activity changes. The filter searches the loaded page. In the trace inventory, **All**, **Running** and **Failed** filter by state. Select a row to open its trace directly.

For a client inspecting the same live list, this requests its second page:

```sh
curl --fail "http://127.0.0.1:11435/api/live/status?light=1&scope=process&active_offset=24&active_limit=24"
```

`active_limit` accepts 1–24 and `active_offset` accepts 0–1,000,000. The response's `observability` object includes `active_request_count`, `active_requests_offset`, `active_requests_limit` and `active_requests_has_more` when fresh page data is available. Disabled, minimal or stale telemetry may not provide page metadata. Results describe the current process and can shift between calls as requests start and finish.

For a ZIP export, check **Server write** beside **HTTP status** when available. HTTP 200 can accompany an interrupted transfer. Even a completed server write leaves **Client delivery** unconfirmed. Check the export result and destination before relying on the file.

**Input** keeps the original captured request separate from the effective model payload. New tool events do not replace the request with their arguments. If both payloads are identical, the content is shown once with an explicit explanation.

Active traces update about once a second while the window is focused and no competing operation is running. **Pause** stops live updates. **Resume** restarts them. **Waiting for focus** means updates are enabled and will continue when the window is active. Choose **Refresh trace** or press **F5** to reload the selected trace. A failed update preserves the last captured content and pauses automatic reads. Late responses from a different trace, project or view do not replace the selected result. **Back to traces** returns to the list, where **Vision review** opens an image review in the same project.

**Follow output** keeps the reader at the latest received text. Scrolling away pauses following and live updates so a new tail does not remove the text being read. **Latest** returns to the newest output and resumes updates. The live reader shows bounded output and thinking with explicit offsets when earlier captured content exists. **Earlier output**, **Read output from beginning** and the input/thinking/event content links open a retained-content reader inside the same trace workspace. **Earlier**, **Newer** and **Beginning** navigate character ranges; **Latest output** or **Back to trace** returns to the live workspace. The reader retains at most one 262,144-character server page and displays 8,192-character windows, with copy for the displayed window. Missing content, storage truncation and read failures stay explicit. A late or failed content read cannot replace the selected trace or a newer page. **Trace tools** also retains reviewed numeric field/offset access. The update indicator reports whether data is live, waiting, updating or paused, and when the last successful observation arrived.

The event list deduplicates sequence numbers and keeps at most 500 events within a 2 MiB display buffer. Gaps, server truncation and omitted desktop events are visible. **Next event page** follows the returned forward cursor; a backward page opened through **Trace tools** instead offers **Older event page** and pauses live updates. **First event page** reloads the start of retained history. **Trace tools** retains explicit cursor controls, content paging, metrics and redacted export. Raw/local inspection and sanitized export remain distinct operations.

In a short window, select the abbreviated trace ID to see the full ID, the original action and technical details. The tabs remain visible until you open a retained-content reader. While reading stored content, use the same ID menu to switch tabs. Event paging stays out of the reader, and bounded error details open separately so the captured text and read controls remain usable.

### Read telemetry history

Open **Telemetry history** for events across all projects. The filter
searches the loaded page. Choose **Older** or **Newer** to change pages
and **Latest** to return to the most recent events.

Select an event to inspect it. For a model attempt, the connection and the
model can have different outcomes. A timeout means the Hub did not receive
a response in time. The model's result can still be unknown.

### Compare endpoint activity

On **Overview**, select **Used**, **Unused**, **Slow** or **Failing** under
**API and MCP usage**. The list opens for the same repository, or for all
projects when no repository is selected. Each shortcut clears earlier text
and type filters. These counters cover the period since statistics were
reset, independent of the runtime chart period. Opening or refreshing
**Loaded models** counts as a manual read. The tray checks resources and
resident models in the background without adding those checks to workload
counts. Earlier records remain until reset. Use request details to identify
the caller before attributing activity to an agent.

An item can be both slow and failing. The Hub assigns those groups from
current issues. A past failed call alone does not place an item in Failing.
The shortcut opens **List**. Choose **Rankings** to compare up to five
matches for each metric using the same group, type and text filters.
Switch back to **List** to see all matching entries in the selected order.
**Unused** has no traffic to rank, so only the list is available.

On narrow screens, open **Filters** to choose HTTP endpoints or MCP tools
and change the list order. Select a name to compare failed calls with total
calls and inspect response times. **Esc** returns to the filtered list.
To reset counters, open **Manage statistics** (under **Filters** on narrow
screens). Check the project scope before confirming.

### Read live activity

Open **Home → Activity**. Select **Follow latest** to receive updates while
the window has focus. Open an event to read a snapshot. **Back to Activity**
or **Escape** closes the detail and resumes following only if it was on
when you opened the event.

Choose **Pause updates** to keep the list still. Scrolling down or choosing
**Older events** also pauses following. Resume with **Follow latest**.
Your severity, time, source and event type filters stay in place.

Open **Service status** beside the follow controls to inspect the live
connection. Use **Source and event type** beside the time filter to narrow
the list. Closing these controls keeps the selected filters.

The count compares matches with loaded events. **Older events** requests
the preceding page even when the current filter matches nothing. A gap
warning remains until the missing sequences have actually been retained.
The desktop keeps up to 500 events. Large entries can fill the local buffer
sooner. A local limit message means older events may still exist on the
server. The current view can no longer load them into this list.
Open **Service status** for scheduler and indexing information. Select an
event title to inspect its details and press Escape to return to the list.

### Understand a task

In **Work Center**, use **Choose a task** to open the project's task list. In **Plan execution**, use **Choose a plan** to browse the project's plans. Both views also accept an exact ID.

In **Activity**, open a task event and choose **Find retained task content** when the event has a verified request ID. If the search finds one matching trace, choose **Read retained input** or **Read retained output** and confirm the field you want. If several traces match, open the relevant trace by its full ID. The reader reports when the selected field was never retained.

Open the full trace to see the effective model input alongside output in **Overview**. In **Input**, compare **Original request** with **Effective model input** side by side when there is room. Choose **Read full** in the heading of either preview to open its retained content. When the trace retained only event data, **Recorded input preview** identifies that preview. Use **Output** for the recorded response and **Events** to page through captured events.

When detailed telemetry is off, **Request traces** explains why access to retained content is unavailable. **Open telemetry settings** takes you directly to the recording controls. Detailed telemetry enables reading previously retained traces and recording future requests.

**New task** opens the editor above the inventory filters. Enter the goal and acceptance criteria first. Expand **Task settings** to edit the description, scope, risk, constraints, non-goals, session or SLO profile. The heading shows the current scope and risk even when closed. The settings appear on the right in a wide window and below the criteria in a narrow window. **Close editor** returns to the previous view. **Resume task draft** restores unfinished work.

Each **Tasks** row starts with the goal and its reported state. Check the blocker or next step, then the owner and update time. If two goals match, compare the short ID fragments when available. Select a row to open the full task.

**Tasks** and **Run history** both start with 25 items. The desktop prepares the same page size in the background so opening either view can reuse the first response. In **More filters**, change **Tasks per page** to 25, 50, 100 or 250. Changing the page size returns to the first page.

Search with **Enter**. Changing the state selector reloads immediately. **More filters → Filter loaded tasks** narrows only the current page. The active filter appears above the rows.

**Contract** shows the next step, blockers, goal, criteria and scope. **Run history** shows recorded events from current and earlier revisions in the selected repository, with explicit paging and retention limits. Editing requires a current source snapshot. Check **Verification** for the completion gate and its evidence. A reported task state alone does not establish verified completion.

The task title and section controls stay together above the result, including in compact windows. **Edit contract** opens the full editor; **More actions** exposes task search, status transitions and the remaining controls. **Back to task list** reloads the normal inventory and retains edited fields. **Technical data** remains an explicit secondary view. Recorded trace/request links use the exact identities supplied by the Hub; no link is inferred from arbitrary event text.

Read-only task inspection does not need a mutation confirmation. Contract revisions, state changes, failure and completion still require explicit confirmation and the applicable scope, revision and evidence checks.

### Review incidents

Incident lists and searches use the selected project. The Hub requires its exact registered root and does not provide a global incident listing. If no project is selected, choose one with **Ctrl/Cmd+L** or the toolbar project button before listing incidents or searching negative knowledge. Incident edits remain bound to that same project.

Choose a status and a limit, then select **List incidents**. The desktop
checks the status within that batch. The text filter searches the loaded
rows. **Search prior failures and lessons** sends a separate query to the
Hub and ignores the list status. A blank result can therefore mean that
the current batch contains no matching incident. Select an incident to read
the full message and check its ID. Two incidents can share an error class.

To report a failure, open **Record repository incident** and check the
target folder. Enter an error class and a description without secrets
or raw logs. Mark it resolved only if you have a verified fix. Use
**Preview incident record**, check the ID and choose **Save reviewed
incident**. After confirmation, **Reload this incident** checks the saved
record by ID. If the check cannot find it, inspect the list before trying
another save.

If the preview reports that project knowledge is unavailable, open the
project's knowledge page from the error and check the selected folder.
Try **Browse all** to check the catalog. If the project needs a new catalog,
open the initialization form, select the mode and verify the folder before
confirming. Leave optional IDs blank for a new operation. Return with
**Back** and preview the retained draft again before saving it.

**Open task** from an asynchronous job or work order opens the recorded task directly, regardless of saved inventory filters. To connect a plan task to execution, select the clean plan task, choose **Choose execution task from Tasks**, select its execution task, then use **Link to plan task**. The confirmation retains the exact plan, task and observed revision. Existing unsaved work is preserved; a stale plan revision requires returning to the plan and reloading it.

Use **Open details** on a job or work order to check its status, retrieve a result or request cancellation. **Open by ID** accepts an exact identifier. A work order answer stays attached to the selected ID. Use **Continue** to review sending it, or **Discard answer** to change the selection. Only failed reviews that the Hub explicitly marks safe after queue rejection offer **Retry safe review**.

Use **All**, **Open**, **Blocked** or **Completed** to filter the plan board. Search across task and plan titles, identifiers, descriptions, next steps, blockers and acceptance criteria. **Clear filters** restores the loaded board without another server request.

In a narrow window, choose a status by name to jump straight to its column. Wider windows show two or three columns together. Use **Previous columns** and **Next columns** to change groups. Only populated columns appear. Select a task card to open it. **Compact cards** retains a next step or blocker.

Counts describe the loaded inventory. A task marked completed may still need verification. Cancelled tasks appear in **All** and are excluded from **Open**.

In **Work → Plans**, open the selected plan's details to see its reported progress. Blocked tasks appear first. The summary starts with three tasks at most. Expand the remaining tasks to inspect the rest. **Technical identities** pairs each visible task with its ID. Validation and archiving are under **Plan maintenance**.

To edit a planned task, select its project, open **Work → Plan board** and open the task card. **Edit details in workspace** opens the draft for that exact card. Use **Review changes** and confirm the edit. Once the Hub confirms the card and its revision, continue with **Choose execution task from Tasks**. If the save response cannot be verified, reload the card and review your draft. In a compact window, scroll down in the task chooser to reach the execution cards.

If another editor saved changes first, choose **Read latest plan details**. Your draft stays in the editor even if the read fails. Compare the saved details with your draft. Choose **Discard draft and use loaded revision** only if you want to replace your local edits. This action does not write to the Hub.

### Continue safely

Home's **Continue working** cards and the status bar's **Unsaved work** button lead directly to edited plans, task contracts, project/Hub settings, knowledge records and new plan/task forms. **Resume** restores the original editor and selected identity. The list contains actual changed forms rather than inferred recent activity.

Normal navigation, including task and trace links, preserves each view's selection and drafts in a bounded session cache. Dirty entries are retained; reaching the draft limit asks you to save or discard work before leaving the current view. Changing project or Hub installation, or closing the native window with unsaved work, offers **Keep working**, **Review drafts**, and an explicit discard action. Selecting the current project does not reset its forms. Drafts are kept only in the current window, not persisted across exits or crashes.

Refreshing a task or project configuration preserves edited fields. Failed writes retain the text; revision conflicts require review and a fresh observation. A confirmed write clears only its exact submitted draft, including a cached form when you navigated away while it was saving. Text entered after submission stays unsaved. New plan/task forms have individual discard controls. Closing the GUI still leaves the Hub service running.

The status bar's **Operations** button opens running operations and retained background results. Use search and **All / Running / Needs attention / Completed** to locate a result. **Current workspace only** excludes earlier project or installation scopes. Cards distinguish success, failure and unknown or missing outcomes. Dismissing a result removes it from this session's list. **Dismiss shown completed** clears visible results with a reported success. An unknown outcome requires a fresh check before repeating the operation.

Failed requests and unknown outcomes also appear on the affected page, including Home, with a concise explanation and expandable details. **Reload current view** reads fresh state; it never repeats the failed write. Navigation preserves the scoped error until fresh state replaces it.

### Knowledge

Choose **Project business logic** in Knowledge under **Declarations** to
open the selected project's business overview. The generated draft appears
when preprocessing has produced source evidence. If no draft is available,
check the project's preprocessing status. Draft claims require review and
remain incomplete.

When two projects share a name, type part of the folder path in the
project selector, such as `beta/Shared`. Both slash directions work.
Check the folder in the toolbar before searching. When declaration titles
repeat, compare the record IDs under the results. **Review changes** shows
the full project folder and record ID alongside the proposed change.

If the Hub rejects a save because someone changed the revision, choose **Refresh catalog**. Compare the current values with your reviewed draft. After a complete read of the same editable record, select the reviewed fields you still want. **Start a new draft from current revision** keeps the catalog values for the other fields. Review the new draft and confirm a separate save.

If the save result is unknown, a different value in the catalog cannot tell you whether the first write succeeded. Keep the original operation and use **Recover the reviewed save** to resolve it before preparing another change.

For example, find a declaration about authentication by selecting its registered project and opening **Project knowledge → Search**. Under **Search in**, choose **Declarations**, enter `authentication`, then press **Enter** or choose **Run search**. Switching the source keeps the query and does not submit it. Results show progress while the selected search runs. A failed search shows its reason when available. **Browse all**, the result limit and index tools are available only for declarations. Choose **Read full statement** to expand a long result.

Choose **Browse all** to read the selected project's **Project business logic overview** above the declarations. It groups loaded processes, business rules, entities, features and integrations with their source references. For a process with a declared flow, it lists the entry step, transitions and conditions. Choose **Review this declaration** to open that exact record in the editor. If the catalog is incomplete, the overview says it covers only loaded records. Source matches and model-generated interpretations do not establish runtime behavior.

For authorized shared projects, preprocessing also scans indexed source files in
bounded batches to publish reviewable rule and process candidates. Existing
projects resume this scan after an analysis-version refresh. Publication pauses
if authorization is unavailable and resumes on a subsequent project refresh
when access is restored. Publication or parser failures preserve the cursor
and show an incomplete status. Refresh retries the affected path after recovery.
An index revision change starts a fresh scan. Files over the analysis size
limit and files reaching the observation limit are counted separately and leave
the scan partial. Repeated source quotes are resolved using digest-verified line
locations. Human edits remain protected.

SQL table declarations can appear as entity candidates, and constraints as
source observations, including checks, keys, uniqueness, nullability and
references in CREATE and supported ALTER statements. Explicit table-level and
inline column references can link exactly named declared table candidates.
Unresolved names remain observations.
Unsupported SQL forms are
skipped. Test-source observations remain available as labeled fallback
evidence. New automatic domain declarations exclude conventional test code.

In **Search → Declarations**, queries such as `business logic`, `business rules`, `workflow`, or `obchodní logika` return a grouped overview of loaded project declarations. **Source-backed answer** extracts selected declarations with current source locators and their intended, observed or interpretation layer. Conflicting explicit claims in the selection are withheld and flagged. Incomplete source checks are excluded. The answer does not verify runtime behavior or completeness beyond the selected records. When preprocessing has a generated project draft, the search also displays its summary, process/rule claims, exact source quotes, line references, and source-file coverage. Explicit entry guards in Python, JavaScript, TypeScript, Java and C# can appear as source observations when their parsers are available. The view warns when the parsed-source sample or evidence limit is reached. Choose **Review and correct this claim** on an observation or claim to seed an interpretation-layer declaration with portable source locators. Edit it in the existing Records editor and use its preview/save flow. The draft stays labeled as incomplete AI output. Claims with stale or unavailable citations are hidden individually. Results preserve catalog completeness and truncation status.

PHP source can also provide bounded failure guards, returned comparisons and
explicit state transitions when the optional PHP grammar is available.
Interpolated strings are excluded from literal state transitions.

 Use **Browse business records** in the overview to page through declared
processes, rules, entities, features, integrations and requirements. The query
`business logic records page 0` starts browsing. Subsequent queries bind to
the catalog revision and request a restart if declarations change. Source
freshness is checked on each page. An incomplete catalog remains marked as such.

Expand **Interactive process diagram** on a declared flow or a source-backed
process candidate. Select a step to inspect its incoming and outgoing
transitions and conditions. The text flow remains available alongside the
diagram. Disconnected steps are shown as separate nodes.

On narrow or short screens, open **Search options** for **Project business logic**.

**Refresh project business logic** rebuilds the draft from indexed file cards.
After editing a source file, wait for project preprocessing to finish before
requesting a refresh. A queued response only confirms scheduling. Check that
the project returns to **Complete** with a newer completion time, then reopen
the overview and check the source references. The draft can still have partial
coverage after a successful refresh.

Open the **Chat** tab in Knowledge to save local conversations and ask
follow-up questions. Answers use current indexed project declarations and
freshly checked generated drafts where available. Drafts are labeled for
review and remain interpretations. Answers include source references.
Follow-ups include the previous
question in the lexical search. Answers do not establish runtime behavior.
Conversations are stored in the local Hub state directory, outside Git, and
are scoped to the project root and identity. The local operator can delete
them. To share a statement, open its review in Records, edit it and explicitly
save it. The private question is excluded from that draft. Up to 128 chats per
project and 100 turns per chat are supported.

In the Records editor, intended business rules and requirements can declare
up to four Python test mappings using a relative file path and test symbol.
An optional assertion digest selects a specific static assertion. The search
view shows discovered assertions, explicit skip or expected-failure markers,
and planned placeholders. A selected assertion must be unique in the test.
Static inspection does not establish relevance or a runtime test result.
Test call candidates identify calls inside assertions when available.
Expand **Inspect business test receipt** on a mapped rule or requirement.
Enter the task and command IDs from a verification receipt to inspect the
matching test outcomes. Results are accepted only for the current repository
revision, task owner and mutation generation. A missing test remains unknown.
The receipt does not establish that a specific assertion executed.

Search generated drafts with `business logic search <terms>` or
`hledat obchodní logiku <terms>`. Browse a source page with
`business logic source page <number>` or `stránka zdrojů obchodní logiky <number>`.
Follow the returned claim navigation to browse all claims from that source.
The continuation binds both catalog and draft revisions and requests a restart
when either changes.
Search removes common English and Czech question words. Matching remains
lexical and requires the remaining terms to occur in the indexed draft or path.
Use **Open matching source** to browse the complete source draft. This link is
available when the source catalog can be inspected within the search budget.
Use **Next business search results** to continue past earlier matches or stale
candidates. A changed search index requires restarting the search. If the
revision scan exceeds its budget, browse sources directly.
Generated drafts can also show domain entities with their source references.
Use **Review and correct this claim** to open an entity interpretation in Records.
Relationships between listed entities show their citations and can be reviewed
as observations. Link approved declarations through the Records editor.

Search for `history: business_rule/RECORD_ID` to view the record path's local Git
commit history. The panel reports uncommitted changes and unavailable history.
It follows Git-detected renames in the current HEAD ancestry with a 50% similarity
threshold. It shows commit IDs and Unix times. **Record changes** compares up to
eight validated historical records against their first parents at the current
path, including changed titles, statements, layers, provenance fields and
bounded source-locator and relation additions and removals. Invalid or privacy-rejected records and unavailable
baselines are omitted from comparisons. Full Git file contents and commit messages
are excluded. To inspect another local branch, use
`history: business_rule/RECORD_ID@feature/branch`. The history panel identifies
the branch and warns when its revision differs from the checkout. Records that
exist only on that branch can still show commit metadata. Remote branches and
undetected renames are outside this view.

Search for `graph: business_rule/RECORD_ID` to inspect typed declared relations
in both directions. The graph shows node depths, relation types and target revision
status. It stops at the search limit, depth three or 128 edges, and reports
truncation. Source freshness appears on the selected records below the graph.

Under the same **Search** page, switch **Search in** to **Indexed files**, then press **Enter** or choose **Run search** to query the selected project's index. Results show the retrieval mode and provider when reported, score, indexed chunk and an expandable excerpt. The list shows at most eight rows and reports the total returned when more exist. Keyword fallback and an index that needs updating are called out separately. When the Hub reports why semantic retrieval was unavailable, the desktop gives a short explanation for an unavailable embedding runtime, an unqualified query or stored vector, or a mismatch between vector spaces. Update only the selected project's index through **Projects → Indexing controls** when the index itself needs updating.

On an editable result, choose **Edit this declaration** to open its exact revision without loading the catalog first. In **Editor**, change the statement and choose **Review changes**. Check the project and compare the old and new text. **Back to editing** keeps the draft. To publish it, choose **Save reviewed record**, confirm, then **Refresh catalog** before editing again. Supported records use title, statement, kind and evidence-layer fields. Switching a dirty declaration or choosing **New declaration** preserves the current text and preview until you choose **Keep editing** or **Discard and continue**. Confirmation rechecks the exact selected record and revision. Catalog reordering preserves that target, and an unknown save outcome keeps its recovery context.

In **Advanced → Repository changes**, compare revisions or enter changed paths to inspect their impact.

### Hand off a task

In **Task handoffs**, choose the direction first.

- **Hand off** — find the source task, check its goal and next action, then review the preview before publishing. Include historical verification summaries only when useful.
- **Take over** — load shared handoffs, choose the exact entry, then preview the local task before creating it. Verify the resumed task in this checkout. Previous results are historical context.

Choosing a direction does not publish or create a task.

### Find or manage agent memory

Open **Knowledge → Agent memory** and check the scope. A global record is shared across projects. For a task, session, clone, worktree or branch, enter the exact identifier for that scope.

| View | What you can do |
| --- | --- |
| **Search** | Enter a query and press **Enter**. Use the search options to match an exact key, select a status or change the result limit. Results may cover only part of the scope. |
| **Add** | Choose a kind and enter the key and value. For repository facts, follow the link to the Knowledge editor to preview and save a versioned change. |
| **Manage** | Check the selected record ID or enter the exact ID and load the record. Quarantine requires a reason. Review the target before confirming quarantine or deletion. |

Changing views leaves a draft in its original scope. Finish or discard that draft before changing its scope. Worktree memory is read-only here.

## Portable build

The Native desktop CI workflow builds locked Rust dependencies and produces portable ZIPs for Linux x64, Windows x64, macOS Intel and macOS Apple Silicon. Stable tagged releases require Windows Authenticode signing and a Developer ID-signed, notarized macOS app bundle; missing signing or notarization credentials fail the tag workflow. Configure these repository secrets: `WINDOWS_SIGNING_CERTIFICATE_PFX` (base64 PFX) and `WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; `APPLE_SIGNING_CERTIFICATE_P12` (base64 PKCS#12), `APPLE_SIGNING_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. Those builds emit signer/notarization receipts bound to the exact release binaries. Linux remains checksum-verified and is not described as code-signed. Pull request and untagged CI artifacts are unsigned and cannot pass the release gate. Verify the archive and install it with `tools/install_desktop.py` using its documented required arguments (`python tools/install_desktop.py --help`). The installer uses version-specific binary paths and creates a per-user Windows Start Menu shortcut, Linux application entry, or macOS application bundle. Official macOS release installs use the verified notarized app archive. The service lifecycle remains separate. Uninstall removes only launcher entries owned by the same Hub installation. If an existing installation has the retired unversioned executable, update writes an atomic `pending` migration marker before removal and a `complete` marker after; rerunning update resumes pending cleanup or completion. A clean install writes no migration marker. Incomplete migration returns an installation error and stays visible in the update report, even though the versioned binary may already be installed; the Hub update remains independent. No launch fallback uses the retired path. For headless installs use `tools/setup.py --skip-desktop`; the `.desktop-disabled` marker prevents subsequent automatic downloads. To opt back in, remove this marker from the trusted installation and install the verified release asset manually. The previous versioned desktop process is not overwritten while running. A failed desktop download does not invalidate a successful independent service update; consult the desktop result in the update report.

## Operation and privacy

Select a repository for scoped operations. The typed CLI operation catalog supplies the relevant knowledge, client setup, generation, inventory and maintenance forms. Reads are bounded and do not implicitly start the Hub. Settings → Instruction compression stages candidates without changing sources, then reviews an exact manifest and shows the source and candidate before use. Apply and restore require a matching manifest digest, repository/staging scope, and explicit confirmation; they do not rerun inference. Direct compression `--apply` was removed. Trace detail supports event cursors, metrics, content pages and server-redacted export. Refresh views explicitly; the focused 30-second cycle refreshes Observability, performs a lightweight health probe on other views and adds a bounded in-session telemetry sample on Overview. Activity combines live service status and cursor events; optional one-second follow pauses when unfocused. Mutations use named, validated operations and confirmation. The local trace workspace displays captured content literally; server-redacted export keeps its separate sanitization contract.

Models → Routing & configuration shows allowlisted values from the redacted Hub configuration: configured role defaults, provider/fallback preferences, and execution-profile settings. Hardware overlays may change the active route; installed and loaded inventories and live runtime profiles are separate views.

For the five **All projects** tabs, see [Read the visual workspace](#read-the-visual-workspace).

**Models → Hardware** opens a dedicated summary that leads with detected processor capacity, memory and graphics inventory. Live usage is secondary and appears only when the platform provider reports it. Detected accelerator identities are visible; **Reported hardware details** contains the bounded inventory and measurement descriptions, and **Technical data** retains the underlying response. **Models → Accelerators** also exposes the reported reservation state. RAM use is estimated from the sampled available-memory value. Unsupported sensors, stale readings, and inventory-only devices are identified instead of treated as zero or live measurements.

Instruction Compression uses the configured staging directory by default. An override in **Advanced options** applies to staging, review, apply, and restore. Staging may create it beneath an existing non-link parent. Manifest operations require an existing non-link directory. The selected path appears in confirmations.

For plain instructions such as “Please make sure that you always run tests”,
the compressor can shorten the introduction to “Always run tests”. The local
reviewer still sees both full documents. For this exact edit, Qwen2.5 Coder
7B returns a single classification. Other models and free-form rewrites use
the full issue lists. Detected omissions, changed conditions and uncertain
reviews block staging. Inspect the proposed text before applying it.

For Qwen2.5 Coder 7B, rejection messages use stable descriptions of the
review categories. If the compressor changes a recognized mandatory action,
the message identifies up to three lines in the original file. Check the
action, timing and conditions on those lines before editing the source.

If a model reports `gpu_capacity_unknown` with `expired_internal_reservation`,
check `gpu_reservation_status`. An expired scheduler reservation may still
protect running provider work. Verify the owner and blocking leases before
authorizing release of that exact generation. Restarting the Hub preserves
this protection.

On Windows, managed CUDA runners can use up to 4 GiB of disk for the driver
cache. Existing driver cache settings take precedence. Keep the same user
profile when comparing launches. For a cold model test, unload the model
between runs and record whether the driver cache was reused.

Review the candidate before applying it. The compressor preserves a leading Markdown title and checks short English clauses beginning with “always”, “never”, “must” or “do not”. The reviewer must return a verdict and all four issue lists. An incomplete review blocks staging. Restore uses the original backup and the reviewed manifest digest.

In **Changes & commits → Recovery**, select a recent operation or paste its 32-character ID. Inspect it before reconciling. Reconciliation records an already published commit when the candidate still matches the branch tip. Releasing a worktree requires both its path and the worktree ID from the lease receipt.

The telemetry settings show the running level separately from any saved level awaiting a restart. Trace capture can change immediately. Restart the Hub to change the collector mode fully. Hardware benchmarks require detailed telemetry.

**Settings** opens on **Desktop**. Theme and language change immediately and persist when you exit. Choose **Hub settings** to edit the Hub configuration. The hardware profile and feature switches show the values you can edit, with saved overrides filled in. **Defaults and active sources** lists the reported active values and their sources. For example, after saving `cpu`, the selector shows `cpu` while the running Hub can still report `auto`. The workspace shows when the Hub requests a restart. **Activity mode** controls how the running Hub shares the machine.

**Review and save overrides** writes only changed fields against the loaded revision. Successful saves update the draft's baseline, keeping any edits made during the save. After a load failure or conflicting revision, reload Settings to recover a current revision. If the underlying values changed, review and discard the old draft, then reload before making a new edit. **Reset configuration overrides** and the separate live telemetry controls also require a reviewed revision. After a reset, choose **Refresh** to load the values from the remaining configuration sources.

**Example:** Choose `cpu` in **Hardware profile**, select **Review and save overrides**, and confirm the displayed change to `hardware.profile`. When the Hub reports that a restart is required, **Refresh** and open **Defaults and active sources** to verify the saved override and the active profile before deciding when to restart.

## Vision review

Choose **Browser captures** for a saved Browser Bridge capture. Select a ready capture, check its identity and privacy setting, then enter your question. **Back to saved captures** returns to the list.

Choose **Local image** for a PNG, JPEG or WebP up to 8 MiB. **Browse…** loads a local preview. If you type a path, choose **Inspect local image**. Check the preview and original dimensions. **Remove image** clears the file without sending it. Switching sources keeps your question.

**Review local image** asks for confirmation before sending the original image and question to the configured vision route. If the file has changed, inspect it again. The local thumbnail is excluded from the general result history.

## Changes & commits

Select your repository and open **Changes & commits**.

1. **Files** starts with a working tree overview. Filter by Git status or search for a file or folder. Files with both staged and unstaged edits appear in both filters. The preview shows up to 10,000 paths within its size limit and flags partial results. Select a tracked file to inspect its diff. On a narrow window use **Back to changed files** to return. **Review options** contains change groups, suggested commit messages and comparisons.
2. Choose **Analyze for staging** to load the full review with line counts and hunks. The initial file list cannot authorize staging. Select files with the checkboxes, then open **Staging**. For partial staging, choose hunks from one file. **Preview selected changes** prepares a review. Changing the selection invalidates the preview. Only **Stage reviewed selection** asks you to confirm updating the Git index.
3. Refresh the files after staging. **Commits** groups assignment, ordered commit preparation and verification. See [Git Change Intelligence](GIT_CHANGE_INTELLIGENCE.md).
4. If the outcome is uncertain, use **Recovery** to inspect the recorded operation before deciding what to do next.

## Release status

Install release packages from a managed installation. See [Updates and transfers](#updates-and-transfers) for the desktop workflow.

See [architecture and acceptance](DESKTOP_PARITY.md) for capability coverage and platform requirements, and the [current audit](audits/2026-12-01-public-master-audit.md) for observed findings and verification results. Release acceptance requires supported-platform CI, installed runtime checks and required repository protections. Passing builds alone do not establish complete behavioral parity.

The native desktop workflow defines bridge tests against a real loopback HTTP server in an isolated installation with model startup disabled, including one-shot bridge dispatch, scoped statistics and offline behavior. Their presence is not a passing result on the current commit. Graphical interaction, managed service startup, model inference and signed release acceptance require their own evidence.

### Reviewed Git transactions

**Changes & commits** exposes staging preview/apply and an **Ordered staged commit sequence** panel. Supply explicit paths, the observed revision and exact staged tree; re-observe after staging. The panel can suggest a sequence, preview it, inspect receipt status, run the configured `git_commit` verification policy and confirm a matching verified sequence. Other exact-tree verification commands use `hubctl changes sequence-verify`. There is no standalone single-commit bypass: publication requires current receipts and the matching preview digest. Recovery list/inspection/reconciliation remains explicit. These are local Git operations; they do not authorize a remote push. The bridge accepts typed operations, not an arbitrary shell command.

## Verified execution

In **Tasks → New task**, enter one observable result per line. Use **Apply type to untyped lines** and select **Source review**, **Test** or **Benchmark**. Lines already assigned a type keep it. For different types, use **Add criterion** for individual lines. An explicit execution graph supplies its own evidence types.

If the project needs an identity, open the Knowledge initialization form from the error. Check the project folder and mode before confirming. This creates project metadata and can update the repository’s local Git configuration. Return to the draft with **Back** and review the task before submitting it.

From **Home → Agent events**, select the project and choose **Choose a task**. Open the task by its goal, then choose **Live events**. Check the selected stream and project. Select a sequence number to see details. **Follow live** starts collection while this window is focused. **Advanced stream options** provides a manual stream ID, filters, a starting position and a single five-second listen.

Open **Work Center** from the selected task’s contract, run history or verification result. **View task history** loads recorded events for that task. **Live events** opens its event stream. **Status** pages requirements and verification receipts separately, newest receipts first. It also offers independent critic review. A required review blocks completion until the reviewer identity and task binding are verified.

Use **Problems** to report or resolve a blocker, **Contract** to change requirements, **Publication** to review knowledge for publication and **Finish task** to record an outcome. Switching tabs keeps edits. **Discard draft** asks before clearing edits across all tabs for the selected task. Completion remains gated by Agent OS. **Plan execution** shows plan-level validation. See [Verified execution](VERIFIED_EXECUTION.md).

When creating a plan task, use the same typed acceptance criteria. **Create execution task from this plan** prepares a task draft from the saved criteria and execution graph, including its dependencies and other verification metadata. Review and create that task, then bind its exact task/session identity to the observed plan revision. Save or discard plan edits before binding; an edited draft cannot replace the saved contract used for the binding check.
