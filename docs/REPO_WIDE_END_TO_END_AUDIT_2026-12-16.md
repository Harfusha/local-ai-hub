<!-- historical-document -->

# Local AI Hub: repo-wide end-to-end completeness audit

## CI collection and native fixture evidence — 27 December

The CPU-only CI selector validator collected 4,613 tests across 195 selectors
and 184 files without executing them. The checkout changed only in a test and
a document during the fingerprinted collection, from
`e33d3beab7cde12144f7598ef8c9d158d448df7bfedfed87db34e29020a1a357`
to `2cac0656ba2503eff2a107909104d1c647af4d67ae66afec5807721386cefd92`.
The generation recovery regression passed 31 tests. On stable candidate
`070a1358ac6cf880e47c59f04f37785983281d0e48a5caa310d2658a10a38726`,
all release source checks except production status passed. Ruff and Pyflakes
also passed repository-wide with only the audit document changing during
that combined run.

The native fixture build rendered 73 routes and passed the pointer sweep.
Thirty-two desktop paths changed during that verification, so the results
apply to the built binary. The contact sheet is in
`desktop/target/route-acceptance-0998c4e185e9447c97936a3f08fe7b7f/`.
Thumbnail inspection found no obvious clipping. Current-source native
acceptance remains open while other builds and source edits are active.

## Repository CI lint and Magnitude routing — 27 December

Unchanged Git-visible candidate
`bc7237d9770ce1d96cbb7ecd94e4731c0de17ed644e985c0c2dcfaf705bba921`
passed repository-wide Ruff and Pyflakes and 74 focused tests covering
Magnitude scheduling, provider transport, release snapshots and schema.
The release snapshot verified 4,478 files. Its sole failed check was the
production-ready status, since RELEASE.json remains release-candidate.

Magnitude now checks revoked grants before returning cached identity,
keeps its provider in the fast tier and supports explicitly selected
background admission with a bound native grant. The disabled configuration
example records the supplied model identity. No live inference or installed
qualification was performed. The source checks do not prove GPU placement.

## HTTP listener startup and cold-start acceptance — 27 December

A readiness probe could connect to the listening socket before the Hub served
requests. The server now binds early to reserve its address and activates
listening only after successful initialization. Startup failure still closes
the socket and application without starting the stop watcher or serving.

Lifecycle tests and the isolated MCP cold-start test passed on unchanged
candidate `d07ccf9e6fcc37d7217c46ee2f31aa079f6db3e128b0462aae0a0de9c2421e8f`.
The broader focused suite passed 236 tests, but an external Magnitude test
changed during that run. Release source checks again failed only the
production-status gate; the checkout changed during that check as well.
The successful isolated cold start does not establish installed acceptance.

## Integrated recovery regression check — 27 December

On unchanged Git-visible candidate
`86cd35e78138ac97f5308dff461032db448d76a100ddec6180f2298c2b9a1a57`,
233 focused tests passed across schema scanning, Agent OS replay, MCP
cancellation, RAG freshness, setup rollback ownership and settings. The release
source snapshot copied 4,477 files on the same candidate. All source checks
except the production-ready release-status gate passed. No installation,
service restart or live inference was performed. A separate combined MCP
cold-start run failed once; an isolated run passed, and the cause remains
unconfirmed.

## Scheduler and provider integration check — 27 December

The focused scheduler, resident blocker and Magnitude provider suites passed
86 tests with source candidate
`06bd3342413d73f1fc870b0c9d0ad5afeae7ae2b137829ba68c3ada84fc83646`.
The checkout changed during the run in desktop requests and settings views.
This is scoped Python test evidence, with live inference and whole-candidate
acceptance still open.

## Requirement reconciliation

The existing [plan reconciliation](PLAN_TASK_RECONCILIATION_2026-12-16.md)
now includes a crosswalk for HUB-001 through HUB-140. Historical titles and
grouped references are distinguished from unmapped IDs. Current acceptance
remains open wherever candidate-bound evidence is missing.

The combined model, scheduler, configuration and release regression run passed
67 tests and 2 subtests on unchanged candidate
`5302dde6f8cce142dd0a8a606b4238bbe0e250c57c9d40f286173f525af9ab44`.
A later model and scheduler integration run passed 45 tests on unchanged candidate
`11d01c2f8fc845231bcbb69a837c56bec889fc6747cb8693332c346e7f75614e`.
Subsequent documentation and plan updates change the current fingerprint.


## Current coordination

Native subagents own preprocessing, Home, Projects, Knowledge, models, GPU,
benchmarks, Agent OS, APIs, desktop, Git, diagnostics, settings, Laya, release
and independent acceptance respectively. The primary agent coordinates
integration and the existing plan. Shared UI and API files require explicit
ownership coordination. Native builds share a single verification slot.
Live GPU benchmarks remain with their existing owner. No deployment,
application shutdown or deletion is authorized by this coordination.


## Stable native pointer sweep

The exhaustive fixture pointer sweep passed in 289.01 s on unchanged candidate
`6577e71be738e171748e9750a0ca3e201774924aae625b124ddd597c9cb2860d`.
The all-route native screenshot test separately passed for 73 views on
`0c03c2fb8494236677fca2790afed9e600c9310e6fa18141a9ae8890bcdf6573`.
These tests use isolated fixtures. Installed upgrade/rollback, hosted CI and
live inference remain unverified. Plan and documentation edits alter the
current fingerprint.


## Native desktop rendering and interaction

The Windows desktop test binary compiled offline with one build job. Native
fixture capture passed for all 73 registered routes on unchanged candidate
`0c03c2fb8494236677fca2790afed9e600c9310e6fa18141a9ae8890bcdf6573`.
Screenshots and contact sheet are under
`desktop/target/current-native-verification` (ignored). Global plans and
operations plus seven wide/compact section captures also passed on stable
candidates. The exhaustive pointer sweep passed in 327.55 s, while the plan,
practical verification document and Python acceptance test changed. The sweep
is not a whole-checkout stable result. Installed-service behavior, upgrade and
rollback, hosted CI and live model inference remain unverified here.


## Focused candidate and release validation

The Magnitude, GGUF and release-source suites passed 74 tests on unchanged
Git-visible candidate `09d84b3da57da6f3f9c51e3a3931a75a50948185d657036ace3002a0180855df`.
The release source check copied 4457 files on unchanged candidate
`f5ba16f7d1900b57e3f09ed3e0a4125fb63e104155fe2eb2362666c58c2c22dd`.
All source checks except production-ready status passed. The desktop
`cargo fmt --check` returned 1 with formatting differences in 72 files.
No formatting was applied to shared work. Native compilation and rendering
remain unverified. These documentation and plan changes alter the fingerprint.


## Magnitude model-store containment

Configuration and preflight reject model paths resolving outside the configured
model store, including direct route construction. The focused Magnitude suites
passed 27 tests on unchanged candidate
`4acef213a40a937d49d56943099e43e1309e2f2fe99aea07a02e6c3ffa25ebe3`.
This check did not run inference. Plan and documentation edits change the
current fingerprint.


## Magnitude candidate cache validation

Cached candidate identity now covers the model, executable and installation
manifest. A changed input triggers verification before GPU admission. The
focused Magnitude and release snapshot suites passed 38 tests on unchanged
Git-visible candidate `17538f24173a89dbe6f435572e2b661beeda0705634a683877bfb29271d54063`.
No GPU inference was run in this check. The benchmark owner handles live
qualification. This documentation and plan update change the current fingerprint.


## Release snapshot execution validation

The release source check now runs the checker from the verified snapshot and
rejects invalid reports, timeouts and inconsistent success signals. The focused
regression suite passed 12 tests. A real source check copied 4457 files with
unchanged candidate `367366def6fba3478b90ac39a5d088678f31bde0aa4647d83ac873675dad9da0`.
Only the production-ready release status gate failed. Production success remains
false. This documentation and plan update change the current fingerprint.


## Cross-surface lifecycle candidate check

`tests/acceptance/test_preprocess_cross_surface_lifecycle.py::test_project_lifecycle_agrees_across_http_mcp_and_desktop` passed (1 test, 43.29 s). The Git-visible candidate fingerprint was `fbdd3ae273ba6ff5dd6feeb1f75d59b3b17b50ff67c45566d22764888b3e286b` both before and after the test, at HEAD `5f0815c118c82ab9d8c35633adbb6687b8921372`. This covers the desktop adapter. Native rendering and installed upgrade/rollback remain unverified. This documentation change and the plan update change the current fingerprint.

## Release source snapshot diagnostics

The source checker reports whether every strict check except the
release-candidate status passed. Its exit code and `success` still fail the
production gate. A copy interrupted by a changing source now returns a
structured failure.

The first current run detected a concurrent edit to
`tests/test_mcp_live_wire_schema.py` during copying. After adding failure
reporting, a stable snapshot copied 4,456 files and failed only the
`release-status` check. Its candidate SHA-256 was
`6490a114a7b1a9cb7bc0e1a5cbf482dae419bcabf2f16725f0c8b0d0d834b1a0`.
Subsequent documentation and plan updates change the candidate identity.
Seven focused classification and failure tests passed. Production release,
hosted CI and installed upgrade/rollback remain unverified.

## GGUF tokenizer metadata read performance

The bounded GGUF reader now hashes string arrays in blocks. It retains the
same length limits, deadline checks, byte order and metadata digest. A local
metadata-only comparison on the supplied NemoChonk 95B GGUF read 19,182,851
bytes and 262,144 vocabulary entries. The scalar path took 2.425 s and the
block path 0.514 s in this single paired observation. Both produced tokenizer
metadata SHA-256 `c42dd34d87a1cd4a46ffdb7d70f8d4b1e307da746aeefc466325cf73310e4570`
and identical full metadata hashes. File identity was unchanged. This is
not a full GGUF SHA-256 verification or an inference benchmark.

The focused GGUF, backend identity, Magnitude provider and qualification
selection passed 138 tests. Source SHA-256
`508eca78f53bf9c0ba8521af47ec28c33d88291ee775185b724cd666bf13bfd8`
and new test SHA-256
`1efe2a969963dce80ab3a2c22d670131baac6bdc227b74244d03e5da33c6fe1c`.
GPU placement and live qualification remain unverified.

## Magnitude preflight before GPU admission

Qualification now verifies the candidate before acquiring a GPU lease and
reuses the result while the file identity is unchanged. Hashing observes the
deadline and cancellation. The owned runtime still checks executable and
manifest identity before launch. This avoids holding GPU capacity during
the initial large-file read.

At master HEAD `5f0815c118c82ab9d8c35633adbb6687b8921372`, the Magnitude
and task-qualification selections passed 140 tests in 11.93 s with unchanged
selected source/test hashes. Current SHA-256 values are
`magnitude_candidate.py` `b2cc19e4ce028f734e287c0d94aaf133c5334d59357bffa8883ba55694fc4940`,
`magnitude_provider.py` `3fb898aaa03f7c9a80dcc0964ac23b7969e91c1dd4a402fc3f2cb1c557c72425`,
and `task_qualification.py` `45a181728af1103750b4075335756d58ac8e80031d8eb9c741179eb666c29fcd`.
Cancellation and cache reuse use fixtures. No live GPU qualification ran.

## Magnitude task qualification

The explicit task qualification CLI now accepts `--provider magnitude` for the
configured exact model. It uses cold scheduler-owned jobs, captures native
execution identity before and after each request, and rechecks artifact
identity after the run. RSS sampling follows the retained process identity.
Native GPU allocation is reported only when the ready instance identifies
the matching memory domain. Missing measurements prevent promotion evidence.
No live model qualification or automatic promotion was performed here.

On master HEAD `5f0815c118c82ab9d8c35633adbb6687b8921372`, the combined
Magnitude, scheduler, admission, Basalt, model-policy and task-qualification
regressions passed 451 tests in 28.21 s. Selected source and test hashes
matched before and after the run. SHA-256 values were
`task_qualification.py` `17b3431fe5a6ec8c054429708ecc39396247910f84b0f4e6ff700f2142aae1b5`,
`qualify_task_model.py` `cf30f2a672f0e364bb7ebc2c8135858fe6ee260fc68168b0088c372cf7607ccc`,
`magnitude_provider.py` `de03160984c5cc4553dec0ca21f163d5111e35528fd4ac06dc7f54d09ca15e0c`
and `test_task_qualification.py` `5464da0f79d488e1a47b7c92d672bfe64f5391990102ffcae158d96021139c1d`.
The new qualification cases use synthetic providers and do not prove GPU
placement, throughput, model quality or installed-service behavior.

## Magnitude structured text and policy boundary

The native OpenAPI schema advertises JSON object and JSON schema response
formats. The adapter now preserves those formats and thinking budgets.
The model policy no longer injects the unsupported `repeat_last_n` option
for this route. Explicit unsupported options still fail before dispatch.
Native schema compliance and quality remain unverified.

On master HEAD `5f0815c118c82ab9d8c35633adbb6687b8921372`, the Magnitude,
native shared-fit, resource-backpressure, execution-admission, CPU policy,
Basalt provider/transport, backend identity and model-policy selections passed
371 tests in 21.85 s. Selected source/test hashes matched before and after.
`magnitude_transport.py` SHA-256
`a16ee5b7f9f629c69ea0d459c6ab3fcbe894bbef80b694def832ab1b03f2dd6d`,
`model_policy.py` `dee0d756c66ee11bcf7849c439e97102717fac8eaf8b1a3d67ec0253a0e996d8`,
and `test_magnitude_transport.py`
`d8f17019afbf677633ca7c0d60f383c132515a5696a721fd60845392ee088912`.
These checks use synthetic inference and do not qualify a live model.

## Magnitude scheduler integration — 27 December

The opt-in text route now resolves the selected local GGUF, configures its
fixed context, requests the native bodyless load plan and binds the CUDA
device and full budget to a live scheduler lease before creating an instance.
Only the owning job closes its retained service. Inventory and listing expose
the route and observed ownership separately. Unsupported capabilities fail
before dispatch. Qualification identity reads native template properties and
the verified GGUF tokenizer metadata from the owned ready instance.
The route remains disabled without explicit configuration.

An isolated native metadata-only probe recorded OpenAPI SHA-256
`707d9aa802b9b266710c2109a4c294324f6260369996eb4b5de225cd87f9c904`
under `C:/AI/benchmarks/lah-magnitude-protocol-767c49cbd99b40f1a375a964b2dacd7e/`.
The installed native build reports `0.1.0+src.40d214fdc00320312e69c4de`.
The probe stopped its owned tree and did not load a model or send inference.

At master HEAD `5f0815c118c82ab9d8c35633adbb6687b8921372`, the Magnitude,
native shared-fit, resource-backpressure, execution-admission, CPU policy and
Basalt provider/transport and backend identity selections passed 330 tests in
20.85 s. Selected
source and test hashes were identical before and after the run. The async
queue test now verifies deferred capacity checks at dispatch, matching the
existing queue contract. Relevant source SHA-256 values are
`magnitude_candidate.py` `eba6a500dd5f9b64e10158262fff9b2bf49007429cc633842dbc432fbd730f34`,
`magnitude_provider.py` `2b27e82915ab7a3396a4bd9bb4cee1faa876e81ee177aae4ade6c6d789f0a642`,
`magnitude_service.py` `ba85ba268180bdedfd8e50f024cb76adbf43712d395f3087d791d1bb42219676`,
`magnitude_transport.py` `dd232e7fd9ee60ed27854deaf25d3bca7b5e7b2380cc0a60274e837150676542`,
`scheduler.py` `757800f620827d3250ae4eda868f762a1fead42ad84b71ad778faf98c749d796`,
`ollama.py` `1ca73f59f4b8dd3f5329dd368569eab472ed575fe065ed5d2948198853cdef83`
and `ollama_models.py` `b2358366212e0f393e4799ed62cec9e04d4b0011b5b3981cbfbdc55d6b29485f`.
Load, placement and stream tests use synthetic fixtures. Real scheduler-bound
Mistral95 inference, quality, throughput, installed service and native UI
acceptance remain unverified. The separate benchmark owner controls GPU use.

## Test discovery and Antigravity ownership — 27 December

Pytest now uses importlib discovery to distinguish test modules with identical
basenames. Test helper paths remain available for existing imports. Antigravity
setup fixtures now represent verified bundles and check that unowned or edited
hook entries survive cleanup, while unchanged owned entries are retired.

The focused Antigravity suite passed 38/38. Critical-suite collection succeeded;
execution was interrupted at 2% because the broad run was excessively slow.
This does not establish a passing critical suite or installed-host acceptance.
SHA-256 of `pyproject.toml` was
`269a3f630d975aec5fded58a580f806320a8ac0aa526493332fb914766fbaac0`
and of `tests/test_antigravity_setup.py` was
`00c870f48052796b11878e61036af1fed8c5ae9ef1de105b50a492e73cb1577a`.

The offline Magnitude identity inspector passed 5/5 synthetic tests, including
input changes during inspection. Its source SHA-256 was
`7b7d7c2d43d45f8b3ba21d742745833ad7d6a88f23aba3b5f26a127f107d19f0`
and test SHA-256 was
`73a89901cddad38a6e293b74f8d8e2179aef29a2299b9fd9d198615a9ace5aeb`.
The combined inspector, Antigravity and Windows watcher selection passed
62/62. No model was loaded. Magnitude routing and runtime acceptance remain open.

The Magnitude text stream adapter and existing Basalt transport/provider
regressions passed 52/52 on synthetic streams. The adapter rejects unsupported
capabilities and uncertain or mismatched streams. Source SHA-256
`249a30bf59d8e38fb201f79e493caa07e80ea64d4c3fecb8da9d9a56808d7be0`,
test SHA-256 `dc7fd3c098ba3f7535d2753c3ad97d6c50ece54f6396b3cb9adc2a08b8978895`,
shared parser SHA-256 `d6a6a5df8d69e6e03973a370203b5a42b9f7f09b2c39ec390e98e65d78ae053b`.
The caller must supply an admitted owner-bound stream opener. No active runtime
route or live model qualification is established by this check.

The adapter now includes a literal-loopback HTTP opener with a mandatory
peer/owner/admission guard and no redirects. Synthetic loopback tests verify
guard refusal before sending, successful SSE, refusal to follow redirects,
and cancellation of a blocked read. The expanded Magnitude/Basalt selection
passed 60/60. Shared llama.cpp transport
regressions passed 53/53. SHA-256 for `magnitude_transport.py` was
`3b741da59f101b253aa2a4d5979f0bd9c2d29493e7af24d42d99aed7339dcd5e`,
for its test `f446fcb38c81b4d752c9444087f791ed81ee5fd24d4e8b5dd34811dddff32847`,
and for `llama_cpp.py` `9642d17d7ea99da8b6e71571838914349b6984a99a43f4b692ef38a0d3fc9aeb`.
The guard is supplied by the future runtime owner. No real Magnitude process
identity, load plan, scheduler lease or model response was verified.

The owned-service component now retains the launched child, checks executable
and manifest digests, fences the listener by PID, creation time, executable,
invocation and current admission, and invalidates the guard before shutdown.
It can inspect health/OpenAPI and request an advertised load plan after
validating options against a local-reference-only schema. A plan grants no
load permission. The expanded selection passed 70/70. A real isolated helper
process tree exposed an asynchronous Windows job termination/reaping gap.
The service now uses managed process trees and waits for the retained child.
SHA-256 for
`magnitude_service.py` was
`c19228667e6109227728b0330fb1366d5a752ce2036db3c7d28a62b2b794e8ff`
and for `magnitude_owner.py` was
`d1c168c04a0dd072ce919a8e354bc2e7f5fdc516d770e0b7fbb17c6e3d61caa7`.
Their test hashes were
`381e6b79c3e4595b45281c177fed80ab050ddfc036aeb9ca89de3eb1ad64cadb`
and `51612ac23a7ea3e8185cc959e7e842f3c244622f7feba1ea20561bc7ea74a13a`.
The listener guard was also tested against a real isolated helper listener.
The real service protocol, model load, scheduler wiring and qualification
remain unverified.

## Retired model provider boundary — 27 December

The Ollama request boundary rejects the host-retired model before dispatch for
chat, generation and both embedding endpoints. Previously the embedding paths
could bypass the stream-only retirement check. Explicit unload remains allowed.
The focused preparation, proxy, pull and admission suites passed 69/69 in
21.29 s. Tests used no live inference or model downloads.


## Per-capability profile enforcement — 27 December

Operation admission now reads the registered minimum hardware profile for both
repository and task actions. Previously registered non-task actions and known
task actions always resolved to CPU, even if the registry specified a higher
minimum. Unknown or invalid registered minima fail closed. Existing CPU-tier
operations remain available. A focused registry override regression and profile
suite passed 21/21. No model was dispatched or profile changed.


## Native Projects render coverage — 27 December

A compiled egui render test now checks the invalid-only inventory title and
registration count at compact and wide sizes in English and Czech. It passed
1/1. This is a headless candidate render. The installed 8.2.1 window was visible,
but a Windows firewall prompt intercepted input before Projects could be opened.
No firewall permissions or installation were changed. Interactive acceptance
remains unverified.


## Cross-surface interrupted preprocessing — 27 December

The temporary-project HTTP, MCP stdio and desktop bridge lifecycle test now
compares error codes and recovery actions as well as status, phase and pause.
It seeds a durable unknown checkpoint outcome after cancellation and verifies
that all three surfaces recommend inspection. The complete isolated lifecycle
passed 1/1 in 33.23 s. This uses a synthetic interruption and no model inference.
Installed runtime and interactive UI remain unverified.


## Page-local scheduler observations — 27 December

Desktop inventory assembly now marks scheduler activity unknown when it spans
multiple HTTP pages. Independent samples cannot establish a simultaneous global
snapshot. Queue aggregation is limited to known count fields; page-local
metadata is not added as a count. The focused desktop page suite passed 8/8.
Per-project observations remain in their rows. Installed UI remains unverified.


## Desktop inventory page consistency — 27 December

The desktop now rejects changes in global registration counts or revision scope
between pages even when the server repeats the same revision. It preserves
legacy responses when those fields are consistently absent. The focused page
and loopback HTTP suites passed 8/8 in 30.07 s. Installed visual acceptance
remains unverified.


## Offline registration validation — 27 December

The desktop offline registry reader now applies the same root and registration
timestamp validation as the live inventory. Corrupt records cannot appear as
valid offline projects. Invalid counts are withheld for scoped configurations.
The focused offline transport, page privacy and inventory budget suites passed
15/15 in 11.08 s. The regression compares live and offline SQLite results.
Scoped diff checks passed. Ruff was unavailable in the active Python environment.
Installed UI behavior remains unverified.


## Empty All Projects with invalid registrations — 27 December

The desktop distinguishes a registry containing only invalid entries from
an empty page or an unregistered workspace. It directs the operator to Hub
diagnostics for invalid-only inventories. Stale or inconsistent counts do
not establish that state. The focused Rust test
`empty_inventory_distinguishes_invalid_registrations_from_paging` passed 1/1.
Compilation emitted eight existing warnings outside this change. Installed
interactive behavior remains unverified.


## Desktop invalid registration visibility — 27 December

All Projects now displays the authorized invalid registration count alongside
registered totals when the counts agree with the total project count. Missing
legacy counts remain unknown and inconsistent counts are not displayed.
English and Czech labels are covered by the focused native Rust test
`passive_content_coverage_uses_loaded_rows_and_not_raw_ready_counts` (1/1).
The test compiled with eight existing warnings outside this change. Scoped
`git diff --check` passed. This exercises the rendering helper, and installed
interactive display remains unverified.


## Current focused candidate checks — 27 December

On HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`, the named
reachability and git_change_evidence checks passed 25/25 and 5/5.
The runner confirmed unchanged physical/index candidate
`4d94db2a4542892af5f81bc248dee77d6b37643c76851a78c8dc766b3c21bc7f`.
This document and plan edits change the whole-checkout identity afterward.
The result covers local focused checks only. Hosted CI and installed
acceptance remain unverified.


## Named candidate checks — 27 December

The candidate runner now includes reachability and paired Git evidence
checks. Both passed 25 and 5 tests respectively on unchanged snapshot
`88eca224fbf536729d8ae4d5e977a0d0add4708c26a5266b16d42ae83d0900a9`.
The check-registration regression passed 1/1 and Ruff passed. Subsequent
plan and audit edits change the whole-checkout identity. These are local
focused checks, with no hosted CI or provider billing evidence.

## F3 reachability traversal — 27 December

The file-level call graph now expands each file once with a deduplicated
queue. A 500-symbol regression previously iterated the same edges 501 times.
The focused reachability suites passed 25/25 and Ruff passed. This preserves
the existing conservative dynamic-dispatch uncertainty. Source SHA-256
`CE1213D09FB1EB4132D76FCB64C0A9227B2A0DC5F62B9A4BB0F782559355F228`,
test `E6DFEE76E097ACC4204B30384F9A41C2A9B0F54531D99AA3AE004A5C9AD46151`.

## F8 deleted-file evidence — 27 December

Historical corpus validation now reads deleted paths from the pinned base
and other changed paths from the pinned head. It rejects evidence attributed
to the wrong revision. A disposable Git repository exercises both cases.
Three focused tests and Ruff passed. Evaluator SHA-256
`A5066B0E798BDC0CED75BC9D5F8A0BB917C5DA9EF7200E6C9CD329F0796A2ECA`, test
`A36E0F886F78A3B8BA84E9F03E06B5BDA9B33678CEDD95E623C8D1EE6E0DAFD5`.

## F8 paired source verification — 27 December

The Python paired-corpus API now requires a repository root and verifies
pinned fixture bytes and historical Git ranges before returning corpus
provenance. The CLI uses the same path. A tampered fixture is rejected.
Two focused tests passed and Ruff passed. SHA-256 evaluator
`30FE2BB41F777C84F1D5D2171007D5BB97C0EC2B3636D94ABC34CB49DA4059EF`, test
`27F42E2D312553DF19BAC92C208DEF837F023757C1953A030340A8EA3CCB1F3F`.
Provider usage and independent adjudication remain externally unverified.

## Diagnostics export preflight — 27 December

The desktop export screen now visibly identifies installation-wide scope and
warns of private traces, paths, tasks and memories before confirmation. The
receipt retains its warning and separate password controls. The compiled egui
accessibility test passed 1/1 for English and Czech. Cargo emitted eight
existing warnings. Source SHA-256 `9054B4D97C9DC7DECD2BA3658EDD21111918F08187DC34E2CE9E20B971E0B9E1`
and `0B59B1D8B7FFEEA4F1C50C681E8999CC16AA12518042B053287F28F5009A9239`.
Installed interactive acceptance remains unverified.

## Business evaluator unavailable-file metrics — 27 December

When any source cannot be evaluated, whole-manifest precision and recall
are unknown. Metrics for evaluated files remain available with an explicit
file count and scope. The focused evaluator suite passed 6/6 in 0.52 s and
Ruff passed. SHA-256 evaluator `FF5335A23F4A3B5FE90B9DD73F5997C0E8B06FC771C7428042098EC67EA759BA`,
test `561979FF57D035E2261763A62A834BA1E46A9FD5640B50948A3CB8303DCD9540`.
Independent representative labels are still required.

## Business evaluator unsupported input — 27 December

Unsupported source suffixes now produce an unavailable-file result instead of
an apparently complete evaluation with zero predictions. The final source
verification read is bounded by the same 8 MiB limit as the initial read.
Five focused evaluator tests and Ruff passed. Evaluator SHA-256
`3317BEB127CB46B4D25DC4F55F625F35DD048B0FE0BA1C52E3E3AEF81B1C484C`, test SHA-256
`AC4F8FF7D4DBE0BBFD9EFBA7CFB69C670E3C0F79D0246F600E14BBC4A297B60E`.
Independent representative labels remain unavailable.

## Projects diagnosis desktop test — 27 December

The serial offline desktop test build succeeded with eight warnings. Its
initial exact filter selected zero tests. Running the compiled executable with
`views::projects::project_context_tests::indexing_errors_explain_unsafe_resume_in_both_languages`
passed 1/1, exit 0. Source hashes are `83BA3526ED7A925070CEBE5FEC15D0A1DA49E0DA70778AEA3A7A61F02D099D2B`
and `A865201AB10C80FC8D7CF01279095B47FA645EE04E7CDB0BE591D3058CC21E8B`.
The executable SHA-256 is `A3915E2A998580C0402D9377B7A06DF9B39ACC5E7C66767BD520E9B2C3B60CF7`.
Installed visual acceptance remains unverified.

## Cold RAG cohort reconciliation — 27 December

The six-path candidate is already present in commit `757e5748`. Current HEAD
`c2f0d64a` also contains later policy-prune and nonblocking route safeguards.
The original exact-preimage verifier correctly rejected the changed baseline;
no candidate was reapplied. `rag_workspaces.py` has retained dirty changes.

Focused serial pytest passed 10/10 in 9.74 s (exit 0) across structural status
batching, passive root binding, nonblocking metadata and workspace routing.
This is isolated source evidence. Installed runtime, native UI and warm model
qualification remain unverified. No deployment or restart was performed.

## Isolated Rust checkpoint diagnosis — 27 December

Both Projects Rust files parse with rustfmt. An isolated rustc executable
compiled the exact source explanation function with the actual shared
translation lookup and Projects catalog. English/Czech assertions and unknown
code rejection passed. One unused-function warning came from the catalog.
The full desktop unit test remains unrun because other Cargo builds were
active with low free memory. This does not verify native rendering.
Source hashes remain `83BA3526ED7A925070CEBE5FEC15D0A1DA49E0DA70778AEA3A7A61F02D099D2B`
and `A865201AB10C80FC8D7CF01279095B47FA645EE04E7CDB0BE591D3058CC21E8B`.


## Desktop checkpoint diagnosis — 27 December

The Projects view now explains invalid retry timestamps and unreadable
checkpoints in English and Czech. Exact source-to-catalog mapping checks
passed for both codes and scoped diff checks passed. The focused Rust test
was extended but not compiled or run because other Cargo builds were active.
Projects source SHA-256 `83BA3526ED7A925070CEBE5FEC15D0A1DA49E0DA70778AEA3A7A61F02D099D2B`;
catalog SHA-256 `A865201AB10C80FC8D7CF01279095B47FA645EE04E7CDB0BE591D3058CC21E8B`.
Native rendering remains unverified.


## Desktop inventory listener loss — 27 December

If the Hub disappears between inventory pages, the desktop discards partial
pages and can read a complete authorized local snapshot. A pre-dispatch
refusal or independently confirmed absent listener is required. Timeouts
without absence evidence, authorization failures and changed revisions remain
errors. A real loopback listener-loss test and focused paging/readiness tests
passed 9/9 in 3.47 s. Scoped diff check passed.
Desktop source SHA-256 `C12DD9A1518EABADD3B0285BB3FD95645517A5F6578CD751D50636E12FB9AF25`,
paging source `F042483E5CDF8BA64930A0432E972B6D86626DAA2933E83B329DFAD8FF65D6F5`,
acceptance test `4E24042AB843EA7498F72D00097F3A00281ABD654770AE052DFF3551DE13CFFF`.
Installed native window behavior remains unverified.


## Preprocessing retry recovery — 27 December

Automatic battery recovery now preserves damaged retry timestamps and keeps
affected projects paused. An explicit manual resume rechecks inventory before
continuing. Both scoped and global resume paths were exercised using temporary
SQLite. Seven focused tests passed in 3.50 s. Scoped diff check passed.
Registry SHA-256 `ED9DB2E2AEFBB3F42A958C94E2D39A5BC377609834AB1ED606F753A0CD2FF5BA`;
test SHA-256 `C1A053E8840107AA0BC25B78D0D0BE6D87B60F6C55A0498D6F071918CA3007FA`.
Installed service behavior remains unverified.


## Preprocessing retry state isolation — 27 December

Malformed, nonfinite or negative retry timestamps now produce a per-project
unknown-state diagnosis. Other projects remain visible and JSON stays finite.
The scheduler rechecks the retry timestamp at claim time, pauses a damaged
row without erasing its evidence, and respects a newer future cooldown.
Three SQLite corruption variants and the existing retry tests passed 5/5.
Scoped diff check passed.
Source SHA-256 `92849BBCB4EDC5AA363DF9D9671DA5F33D65F1580210BEC42154281D76253FA1`
and `988403AE9846FB97C57108B25A5EF86F83B74C3BB4480C69C8C8B046DAD8E75B`;
test SHA-256 `96F623659DFC441D4902BCD2043E822B37F73C1C5ABC7A45F7CF4B8480F7CA6F`.
Installed service behavior remains unverified.


## Existing warm Ollama identity gate — 27 December

An opt-in native metadata test now verifies execution identity against an
already resident artifact and its observed context, with a final tag and
residency fence. It performs no load, unload, retag or inference.
The current native run skipped 1/1 because the selected model was not
resident with a known context. AST and scoped diff checks passed.
Test SHA-256 `22893B9A795E898DF87780FBC5DCE723F8D71EE9BD4E466ACFC054473A46D4B5`.
Warm execution remains unverified until the opt-in test actually passes
on an already resident model.


## Basalt STQ3 local artifact reconciliation — 27 December

The configured STQ3 pack now exists at the runtime-configured path,
with size 28,511,192,485 bytes. The existing receipt passes
`valid_basalt_artifact_proof` and both file-receipt checks. Its pack
and engine SHA-256 values match the pinned STQ3 and v0.11.0 references.
The native Qwen4 encoder bundle also passes the receipt validation.
Receipt SHA-256 `27ee384cf10d9677619672feaac9c515ac9b74001a7855eb7f88fb142cb4c1d8`.
Source basalt_identity.py SHA-256
`3a34d95bd1fa2056a8cfb55bcb6141dcf1272e01e7e576d680c454c3e6eb50ca`.

This checks previously verified identities against current file metadata.
No 28 GB rehash, inference, model load, runtime restart or deployment
was performed. Physical qualification and actual warm execution remain
unverified. Do not substitute STQ4 or infer readiness from the receipt.


## Native Ollama tag ambiguity — 27 December

Native tag identity now canonicalizes implicit latest tags and rejects
conflicting or missing digests for duplicate normalized names, independent
of response order. The focused native identity, dispatch and alias-rebind
tests passed 16/16 in 5.53 s. Scoped diff check passed.
Source SHA-256 `AED6F661D6687F6FA865956DA2FA181F6568D4E03C65386D686E0237F0AB1842`;
test SHA-256 `CF4EEE29366586964F614FA79EFFADB7B7D42AA19318E453D244968B2EABF3AB`.
This is isolated HTTP/contract evidence, not proof of a live warm model
or an installed runtime update.


## Projection watcher disappearance — 27 December

A missing or unsafe metadata directory now retires its previous watcher
outside the global registry lock. Recreating the directory binds a new
watcher. The synthetic replacement regression covers both observed and
unobserved disappearance. The cold-task module passed 16/16 in 20.01 s.
Scoped diff check passed. Ruff was unavailable in the active Python environment.
Source SHA-256 `7548F7E502A5556AAAD3A062E649728A73AD71BB34EDFF3E23AE7D341FCB1A23`;
test SHA-256 `87ABB2FEE5BFE0719CF65866E97981717A5FADBEBBE729E766F2591ADBC7F067`.
This is isolated source evidence, with no installed-runtime verification.

The proposed cold-six transfer was not applied. Three current files match
its output exactly and three have newer changes. Reconcile those changes as
one coherent candidate before any further integration.


## Missing RAG source recovery — 27 December

Preprocessing now sends absent, escaped and directory-replaced paths through
the indexed deletion transaction. The transaction rechecks classification,
stored provenance and foreign ownership before deleting. A reappearing file
keeps its index and is queued for hashing. A real temporary SQLite RAG test
covers directory-to-file replacement and conflicting ownership. The focused
preprocessing and RAG cases passed 6/6 in 4.24 s. Ruff and scoped diff checks
passed. Installed recovery remains unverified.

Source SHA-256 `9E84C8C656F22B624836C9FF525FE36733F147182915025D034A7B9A67E79AF4`
and `4A0E571630C1BDC44994A521264BF1B44C74AB336A298EC7A76F83242F47FFAD`.
Test SHA-256 `C4A7BAFECB7E2D51F9D1430B5A73810228E713AA25348ABEBBCFA6958ADC0247`
and `5029151C359C38DB142DAE9ACE61330C88622153041B29B254F7F8D5CAEF3D86`.

### Real preprocessing and RAG deletion — 27 December

Four isolated cases now run the preprocessing step against a real temporary
RAG SQLite store. Missing and directory-replaced files are removed when the
source remains invalid. If the file reappears before deletion, the stored
index is preserved and the reference is queued for hashing. All four passed
in 3.61 s. Ruff and scoped diff checks passed. Test SHA-256
`2A8522C501BD4BA04F6CF2257988F93B8E3C6D424D1150DCC3C999B9C33B6528`.
This does not prove installed recovery or physical symlink behavior.

### Reference cleanup source recheck — 27 December

Reference cleanup rechecks the source classification inside its bounded
SQLite write transaction. A file that reappears after the earlier inventory
observation retains its reference and source index and is queued for hashing.
The new regression failed before the fix. Eight focused cases passed in
3.92 s, with Ruff and scoped diff checks passing. Source SHA-256
`54C83EF736BD055318F20AD9BC89C2830E2B939392ACE7AC73E4FE83A637139B`,
test SHA-256 `33B9A889ECBB9018437567FE981266952016E7AE4FC5081CA105BA877772DD72`.
Filesystem changes after the final check remain possible.

### Global resume preserves recovery fences — 27 December

Global resume now retains unconfirmed-write fences for unreadable checkpoints
and pending cleanup, matching the scoped resume restriction. Confirmed card
failures are reset only for eligible projects, in batches of at most 500 roots.
The new real SQLite regression reproduced the lost fences before the fix.
Eight focused cases passed in 3.53 s. Ruff and scoped diff checks passed.
Source SHA-256 `22061DF371C99429F81194ABD00B7BD7C2E400A7CD706A27D036F2AEDA1D3210`,
test SHA-256 `37FF69A4E278EB29EEB3C04F6280FCCD167399E8397E25A8CEC4527C2B43C537`.
Installed service behavior remains unverified.

### Candidate-bound cross-surface preprocessing — 27 December

The real temporary HTTP, MCP stdio and desktop bridge lifecycle passed 1/1
in 28.68 s. Git-visible candidate identity was unchanged before and after the
test, HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`, SHA-256
`2a1628b91e3c4b692f792a876a45399fc8ec9adbc1f0e6a5875817f04a67a0b8`.
This identity predates this documentation and plan update. The test exercises
two projects, registration, pause, removal and file changes. Desktop bridge
coverage does not establish native UI or installed-service behavior.

### Candidate-bound registered lifecycle — 27 December

The first registered-lifecycle check failed 11/12 because the watcher
test adapter omitted the CPU wakeup event initialized by the real
constructor. The adapter now initializes that event. The repeated named
check passed 12/12 in 20.399 s with no skips. Receipt verification passed
against the unchanged candidate `129887394bef9e1e84362bf41a87b3b3efe58fa8ff4535da360c40e692738dec`
at HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`.
Receipt `C:/AI/benchmarks/hub-registered-lifecycle-20261227-resume-02.json`
is local and unauthenticated. This document and plan update change the
candidate identity. Native UI and installed behavior remain unverified.

### Candidate-bound project status — 27 December

The named project-status check passed 45/45, with no skips or failures,
in 27.025 s. Receipt verification matched the unchanged Git-visible
candidate `7a5cf30559472bec4ed847065b82390d844ad481abedf7f6637fe96adb919b14`
at HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`.
Receipt `C:/AI/benchmarks/hub-project-status-20261227-resume-01.json` is
local and unauthenticated. The audit and plan update change candidate
identity. This check covers source and isolated status projections only.

### Candidate-bound registered catalog wire — 27 December

The named `all_projects_wire` check passed 39/39 without skips in 40.974 s.
The local receipt matched unchanged candidate
`e12aeb68758fedb5e462e41eaa465d609f96600fc7ea0a37ee41756bff7ef79a`
at HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`.
Receipt `C:/AI/benchmarks/hub-all-projects-wire-20261227-resume-01.json`
is unauthenticated. The check covers registered catalog and operation
contracts. It does not by itself prove the native preprocessing Projects
screen. The following audit and plan updates change candidate identity.

### Basalt and installed status readback — 27 December

The current source config resolves the STQ3 logical route and its
28,511,192,485-byte pack. The existing stat-bound artifact proof validates
without hashing weight contents or starting a runtime. Hardware probing was
disabled for this check. STQ4 was not substituted.

One live MCP status response reported Hub 8.2.1 online, high profile,
no active model and GPU admission state available. VRAM pressure was unknown
with telemetry sampling pending. This does not establish available capacity,
STQ3 residency or successful inference. No model was loaded or pulled.

### Generated surface inventory — 27 December

Source inventory passed with 682 rows and no drift. The initial full check
failed because the ignored local reports contained 670 rows. The prior
reports were copied and hash-verified at
`C:/AI/benchmarks/hub-api-coverage-prior-20261227-16ef6919f62b43e9b1864eaf2a6c6427`.
The supported report writer regenerated the ignored outputs. The subsequent
full check passed with both reports matching. Markdown SHA-256
`B64AB334A692B46CAF6741BB7EC5089CECF343DCC035F4C2ED560F7A21178634`,
JSON SHA-256 `76DDBCD671C6EBB7A5446E10C3961641CEDE608F00D122CE02D8CF60AADEEC4B`.
This establishes static inventory parity only. External host acceptance
remains open.

### Installed desktop accessibility readback — 27 December

The existing 8.2.1 desktop window exposed Projects, Index inventory and
“Projects: response received” through Windows accessibility. Screenshot capture
failed twice with 0x80070057 after refreshing the window selection. This is
installed accessibility evidence only. Visual acceptance of the current source
remains unverified. No UI input, restart or installation was performed.

### CPU and integrated preprocessing qualification — 27 December

Hardware profiles retain Qwen 3.5 4B Q4 for capable GPU routes. CPU and
integrated profiles, and insufficient-CUDA-capacity fallbacks, select the
smaller Gemma E2B QAT Q4_0 route. Explicit user configuration takes precedence.
The separate NTB CPU/SYCL measurement used 12 synthetic cases and found 9/12
fully safe, grounded cards on each route, with 32/35 grounded criteria. This is
measured performance and limited quality evidence, not full qualification.
Do not replace the capacity-aware fallback blindly or claim full quality.
Qualification against the selected Qwen route and representative CPU/iGPU
workloads remains open. No model was loaded or downloaded for this review.

### Native plan identity validation — 27 December

The all-project plan catalog now rejects IDs outside the backend's
`plan_[A-Za-z0-9][A-Za-z0-9_-]{0,79}` format and revisions other than lowercase
SHA-256 before offering an open action. The regression covers malformed IDs
and revisions and uses realistic catalog fixtures. Rustfmt parsed the file and scoped diff checks passed. After the other
Cargo build finished, the focused native regression passed 1/1 with one
build job. Source SHA-256 remained
`4368810A8BCEC6A0DA8DDA22E68AFD882263A3E3887F6615EE5ACD93D02838AC`
before and after. Eight warnings came from other files. Native visual
acceptance remains open.

### Native operation inventory validation — 27 December

The global operations view now rejects control characters and oversized
identities, malformed availability and continuation fields, and pages whose
returned rows exceed the reported total. The focused native regression passed
1/1 after the other Cargo build finished, using one build job. Source SHA-256
`9023B519BB1F5C31E3D377BA076F0EB0B1E2E2F77C5BBCE1AF8C846E3142A965`
was unchanged before and after. Eight warnings came from other files. This is
native unit-test evidence, with installed visual acceptance still open.

### Native plan pagination fence — 27 December

The desktop now rejects a continuation that skips past the observed root
window or assigns a plan continuation to a different root. Fixtures reflect the
backend's actual one-root continuation. All eight global-scope native tests
passed, including the click and render fixtures. Source SHA-256
`2241FE0ECD0B6B130DD2AEC587A3B23DE4453D4229139468D76F880E98BD5486`
was unchanged before and after the serial build. Eight unrelated warnings
remain. This does not establish installed interactive rendering.

### Native plan continuation progress — 27 December

A same-root plan continuation must now advance its offset and retain the
original directory revision. Repeated, backward and changed-revision cursors
are rejected before replacing the displayed snapshot. Nine global-scope Rust
tests passed on unchanged source SHA-256
`56F47542D1520F6F3199CBC8A194D35876BBFF6CF0E94B60C6C04E68C93B0D16`.
The serial build reported eight unrelated warnings. Installed interactive
behavior remains unverified.

### Current All Projects wire candidate — 27 December

The named All Projects wire check passed 39/39 without skips in 36.278 s.
It includes the real loopback HTTP, desktop bridge and MCP stdio catalog
acceptance, operation inventory and focused pagination tests. Receipt verification
matched unchanged Git-visible candidate
`8abf8fbc9158789f995c6e1ae7f5b4a2908aa7e26391fe78f351cb0ed33440dc`
at HEAD `c2f0d64aafa1f0a922d1b839801615cec411c49f`.
The local unauthenticated receipt is
`C:/AI/benchmarks/hub-all-projects-wire-20261227-continuation-02.json`.
The following audit and plan updates change candidate identity. Native UI unit
checks are separate from installed interactive acceptance.

### Business evidence review seed — 27 December

A source-read, agent-authored partial draft labels three task-binding decisions
in `tests/fixtures/business_evidence_review_seed.json`. Labels were written
before inspecting extractor output. The first evaluation found two of three;
the missing case was a bare Python return, semantically equivalent to
`return None`. Guard extraction now handles both. The focused regression
passed 1/1 and the draft evaluation now observes 3/3 labels. Unlabelled
observations remain unadjudicated. The seed binds raw checkout bytes and may
need a separately reviewed digest on a different line-ending checkout.
The guard, multilingual holdout and source-quality matrix suites then passed
84/84 in 40.54 s. Source SHA-256 remained
`A46CCFFA8DAC45F8933B328B45949B2DEBF1D15E884FF34221E0E0DAADC9949E`
before and after. This is scoped source evidence, with no independent human
review or representative quality benchmark.

### Projection watcher directory replacement — 27 December

When the metadata directory identity changes, the cached watcher is detached
and a new watcher is bound to the replacement directory. Native worker stop
runs outside the global watcher lock. A regression replaces the directory,
checks old-watcher retirement and verifies invalidation on the new watcher.
The first suite run exposed an existing test expecting two scan attempts while
source already allowed four for startup notifications. The expectation now
matches the bounded four-attempt behavior. The focused cold-task suite passed
15/15 in 18.55 s; Ruff passed. Source SHA-256 remained
`ECDDE17A58F8968A85FF51DB3FBD4B8070A6D432599DC6AD4B992369878B832E`.
The replacement test uses a simulated watcher, not installed-service recovery.

## Current acceptance scope

Retain the original HUB-001–140 audit and existing plan task. For the
Dot/Miguel handoff, track these additional acceptance boundaries:

- All Projects must enumerate every authorized project across HTTP, MCP and
  desktop, including pagination, explicit unavailable data and scoped fallback.
  Verify preprocessing from registration through progress, cancellation,
  recovery and cleanup. Cheap permitted features must remain available in
  restricted modes and the native client must handle Hub unavailability.
- Check effective role routing against the active hardware profile. MiniCPM5
  15B Q4 serves fast, draft, background and context relevance roles, Qwen4 35B
  Basalt STQ3 serves the remaining foreground roles, Qwen9B NVFP4 serves vision,
  and Qwen3.5 4B Q4 serves preprocessing. Verify suitable CPU/iGPU fallbacks
  and NPU-first embedding/reranking routes against actual capability evidence.
- Reject retired implicit and benchmark routes. Qualify the actual Basalt STQ3
  artifact before changing its configured path. Preserve fine-tuned embedding
  and reranking weights. Check weight identity on startup or replacement.
- Keep source, isolated transport tests, native UI, installed runtime and
  production evidence separate. A missing runtime or UI proof stays open.
  Do not deploy, restart, pull models or apply partial Plan/Operations cohorts
  automatically. Retain the existing master and all unrelated work.

## F2 — session-bound resume replay

A repeated resume with an exact session binding now enters the serialized transition replay check, including the binding revision. Previously the retry attempted a checkpoint with the transition's idempotency key and was rejected. The real isolated MCP-to-HTTP session-bound resume regression failed before the fix and passed afterward (1/1, 27.13 s). Ruff and scoped diff checks passed. Source SHA-256 4C4A7B103262B73CE0D86853ACB68978EE1492B2F9325D8743A154C396CECB07, test 1832A12A7F8FFD699AF1734E754CBCE9A9E7E98ECC82BF34FEF2EB0E9C7C3475. Source contains other work. Installed service acceptance remains open.

## F2 — checkpoint digest replay

A retry with the original checkpoint digest and idempotency key can now reach the transactional event comparison after a lost response. Different payloads and new keys with stale digests remain rejected. The isolated store regression failed before the fix. Store CAS and real loopback session-bound HTTP replay checks passed 3/3 in 16.07 s, with Ruff and scoped diff checks passing. Source SHA-256 257EE61D12D7DF45B714D57EED76AC62E913213DBE8E4BC8BAEED615CB8D7185, CAS test A91E7C4D0C50616EECBBB1FBF4669067CCBB62716570B15AFD950CEEAAC429BF, HTTP test 972E8686AAFF9EB029FA671452F355EA1A3798E8C0E96E5CBE9467909705469C. Installed migration and cross-clone acceptance remain open. The source file contains other work.

## F4 — advisory role across repository delegation

Repository advisory selection now passes its selected role to delegation through an internal argument. Delegation resolves the role against current project settings and rejects a changed model instead of accepting an arbitrary override. This also preserves project-only model identities. The isolated delegation and Laya entrypoint suites passed 47/47; Ruff and scoped diff checks passed. No live model was loaded.

## F4 — role identity through delegation

Project profile application and Laya advisory selection now resolve the same task role across fast and heavy reasoning depths. Review uses heavy_code and reasoning uses reasoning. Explicit resident and advisory selections retain their selected role. Previously the delegate could apply a different role than the router selected. Focused delegation, routing and advisory regressions passed 70/70; Ruff and scoped diff checks passed. The service_context.py file also contains unrelated work. Installed routing and physical model qualification remain unverified.

## F4 — explicit model override policy

The router now rejects retired host models and malformed configured identities in explicit overrides, matching role resolution before dispatch. The focused router suite passed 37/37. Source SHA-256 42F17159AD35AE8D6C11461754E2813EC3EAD3D427C59D35D996351C1341AD8F, test SHA-256 E79E028CD36F84076543600E3C606EFE7D32EBD194B4190D3B67B0B74B870E9C. Physical model qualification remains open.

## F4 — native Ollama origin, 27 December

Read-only native metadata at 127.0.0.1:11434 returned Ollama 0.40.16, 14 tags and the configured MiniCPM digest e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026. Show returned template SHA-256 cc945752db555d60949b16989df4ccfeb52a313d6b4b5c5229dd786e2e9fcf1c. The resident inventory was empty. The source execution_identity call with num_ctx=4096 returned unverified, as required without residency; source SHA-256 B591A64382202FD76B572309651D5E247B3B77CEB9F82F875F920C36958CE839 matched before and after the call. No inference was dispatched. This is native metadata and source-adapter evidence only. A warm alias, context match and installed Hub admission still require an authorized live workload.

## F3 — mutated importlib

Literal dynamic imports no longer establish reachability after an explicit assignment, deletion, setattr or delattr of importlib.import_module. The analyzer retains incomplete status for these cases. The focused reachability suite passed 24/24. Source SHA-256 9DF17AE81D4643A069F6E861951099B153275231F93BC6D4FA2E01638FE63B91, test SHA-256 D2BD2475C4A28C137AC86BA98EE069F71081A053BAD6A545B9A8CAA878285337. Dynamic behavior outside the supported static patterns remains unproven.

## F7 — protected transaction manifests

Caller-supplied replacements and retirements now reject transaction ownership and release baseline manifests, including protected runtime directories. This prevents a caller target from colliding with files generated after preflight. The isolated installer recovery suite passed 58/58, including both manifest operations. SHA-256 tools/update_transaction.py 5FB0DBC58DCE1AC7873CE629B7CF92A9BD080AAF3C49938A88AAF5508876BDB8; tests/test_installer_recovery.py 139BAC83AA4B5E7AEA8B0AD3420004C12EBB23DDB5D97669250736EE61B8D8BC. Installed upgrade and rollback remain unverified.

## F7 — duplicate install targets

The staged installer now rejects duplicate replacement/retirement targets before stopping the runtime. Reusing a backup name could otherwise overwrite the original payload during rollback. The isolated installer recovery suite passed 54/54, including repeated file, retired config and repeated retirement cases. Scoped diff check passed. SHA-256 tools/update_transaction.py 1E9638C10172E14240857A12613B53EA7415AC0441A3EA524A58881C740BDDC0; tests/test_installer_recovery.py 90ADD62B69CEF892E3B613911BB46349D01C4645563B1DADDC94178885C6233E. Installed upgrade and service rollback remain unverified.

## Startup model role resolution — 27 December

Startup prewarm now rejects missing role identities and malformed values
instead of treating a role name or a coerced value as a model name. Explicit
model names and configured valid roles remain supported. No model was loaded.
Named ollama_native_identity passed 153/153 on unchanged candidate
`d0901772ca44e62af125ee59d1becad5a3fa7854b2f33c292b16c3a04859fc81`.
Receipt `C:/AI/benchmarks/hub-startup-model-role-20261227-01.json`.
Later metadata edits change the full candidate identity. Real model/device
qualification and installed runtime acceptance remain open.

## Diagnostic download identity — 27 December

The HTTP download opens the completed archive with a nonblocking, no-follow
where supported, read-only handle. Before sending the password it verifies
the opened path, regular-file identity, size and modification time against the
completed archive. A same-size replacement is rejected in the HTTP test.
The named diagnostics check passed 32 tests with one skip on unchanged
candidate `3b4a00b540b74a74b3a34a4ee4bde22835a0be884ee28e161f16a739e5bc45e1`.
Receipt `C:/AI/benchmarks/hub-diagnostic-download-identity-20261227-01.json`.
Later metadata edits change the full candidate identity. Installed UI and
authenticated-session privacy acceptance remain unverified.

## All Projects light status projection — 27 December

The live light endpoint omitted passive content_coverage and the registered
content summary, preventing the desktop project inventory from displaying
typed coverage. Both fields now survive the HTTP projection. A real isolated
HTTP regression failed before the fix. Named project_status passed 45/45 on
unchanged candidate `5081f0644617c2df6be34fefdbfa95464602a6df7c9c20a27362b0f7515b97c9`.
Receipt `C:/AI/benchmarks/hub-all-projects-light-20261227-01.json`.
Later metadata edits change the full candidate identity. Native rendering
and installed runtime remain unverified for this change.

## Business review source opening — 27 December

The independent review source collector now uses the bounded stable source
reader. Redirected opens, noncanonical paths and credential files are rejected.
A synthetic redirected-open and credential regression covers the collector.
The named business_flow_review check passed 64/64 on unchanged candidate
`89fec51cfd627e66ee343b70f2f469cbb1155292fd4e00ed64e020dfea70e509`.
Receipt `C:/AI/benchmarks/hub-business-source-open-20261227-01.json`.
Later metadata edits change the full candidate identity. Independent signed
labels and installed arbitrary-project acceptance remain open.

## Passive structural RAG regression coverage — 27 December

Added permanent tests for passive metadata while the embedding route lock is
held and for exact existing workspace binding without database mutation.
The two focused modules passed 24 tests; one physical symlink test skipped
because Windows denied symlink creation (WinError 1314). Ruff and scoped
diff checks passed. Test SHA-256 values
`8365AB5F823224D089209A2F4E91D3E6451906F5D972AC9EA1F156D311B9F2E0` and
`F8983E67D65F8AADD6C685A9C13FB5CE5F9A73D4E800DA9BF2EFC11D90BE7B69`.
The named project_status check passed 44/44 on unchanged candidate
`8b760cfb9ba7a6ca472b910a6143eed096923c34eb9bba09f718745a99ebb42c`.
Receipt `C:/AI/benchmarks/hub-passive-structural-status-20261227-01.json`.
Later audit and plan edits change the full candidate identity.
This covers isolated source behavior. Physical symlink and installed
runtime acceptance remain unverified.

## Business rule publication identity — 27 December

Repeated identical guards at different source lines now retain distinct
candidate IDs, including across publication pages. The first occurrence keeps
the legacy ID. Regression failed before the fix; the focused candidate
coverage module passed 21/21, Ruff and scoped diff checks passed. Source and
test SHA-256 respectively
`B830CAF1BBC15EB947A8C33109CABCA1867B7394505F43B3E8A4455BDA7DDDCB` and
`08CC0C741FC654F0149D80C2E2AC53CD9929D49B6293A87A8A9714B7465B0FEB`.
The named business_evidence check passed 135/135 on unchanged candidate
`742534b04f0da8aaddaedf3162a907d48641b28965012633be5055d8bc5deb18`.
Receipt `C:/AI/benchmarks/hub-business-rule-lines-20261227-01.json`.
Later audit and plan metadata edits change the full candidate identity.
This is isolated source validation. Installed and independent semantic
acceptance remain open.

## Cold RAG transfer reconciliation

The supplied cold-six transfer no longer matches the current checkout.
Three paths match its candidate and three have diverged. Of 24 literal
replacement results, 22 already occur in current source; the remaining two
are evolved methods in rag_index.py and services.py. No transfer was applied.
Review those methods against the current contracts before claiming equivalent
behavior. No partial apply or deployment was performed.

## Business process citation locations — 27 December

Publication and preprocessing now suppress a duplicate process only when both
its quote and source location match. Identical transitions elsewhere remain
available. A focused regression failed before the publication fix. The
candidate, sequence and query projection tests passed 70/70 in 44.60 s.
Ruff and scoped diff checks passed. The existing preprocessing model-routing
edits were retained. Independent semantic review remains open.


## Business evidence location preservation — 27 December

Identical guard text at different source locations was deduplicated.
Evidence now retains source locations, including when suppressing a decision
already represented by a guard. A two-location regression failed before
the fix. The evaluator, guard and source-quality files passed 83 tests in
45.47 s. Ruff and scoped diff checks passed. The named `business_evidence`
check covers this path. This is citation preservation, not independent
semantic precision or recall qualification.


## Candidate test execution evidence — 27 December

Candidate checks now parse a bounded pytest JUnit report. A zero exit code
with only skipped tests, or without a valid report, cannot produce a receipt.
Schema version 2 requires positive passed counts and no failures or errors.
Older version 1 receipts lack this execution evidence and are not accepted
by the new verifier. Focused checker tests passed 16/16, with Ruff and scoped
diff checks passing. A fresh named check is needed for the new receipt format.


## Basalt renderer receipt reuse — 27 December

Repeated qualification now reuses stat-bound renderer receipts. Only changed
renderer files are rehashed. The Qwen encoder bundle is rechecked after
qualification so a concurrent replacement cannot publish a mixed receipt.
Synthetic tests verify no rehash on reuse, one rehash on replacement, and
switching without reopening weights. The three focused files passed 14/14.
Ruff and scoped diff checks passed. No model files or running services changed.
The named `basalt_identity` check covers these regressions. Real native
qualification remains unverified. Missing STQ3 is still a blocker.


## Diagnostic import opened-path fence — 27 December

The offline importer checks the actual opened output handle path and
rechecks owned parent identities before writing archive bytes. A redirected
handle or replaced directory is rejected without claiming the foreign file.
An empty unconfirmed file may remain for operator inspection.
Synthetic redirected-handle and real directory-replacement regressions passed
with the focused import and desktop/HTTP roundtrips, 14 passed and one
platform-specific FIFO test skipped. Ruff and scoped diff checks passed.
Source SHA-256 BB2E2024A5D21A82EAAEC91C267F10253028DAE6088FAD31384938942FCBDC9E.
Test SHA-256 D7020D479EC5BA41156A35A7BEC2E0B211121D976F9346BD1D051AA68871000D.
The named diagnostics check now includes offline import and real HTTP export.
Installed download and interactive acceptance remain unverified.


## All Projects candidate coverage — 27 December

The named `all_projects_wire` candidate check now includes the catalog
continuation regressions and the real loopback HTTP/MCP catalog test.
The checker regression suite passed 15/15, with Ruff and scoped diff checks
passing. Run the named check after plan updates to capture a current-tree
receipt in the benchmark evidence directory. Installed UI behavior remains unverified.


## Plan catalog read-generation fence — 27 December

A plan could change while a catalog page was being read. The catalog now
rechecks the directory revision after reading the page. A changed directory
returns a catalog conflict, and an incomplete recheck returns unavailable.
The new race regression failed before the fix. The two focused catalog files
passed 32/32 in 7.26 s. Ruff and scoped diff checks passed.
Source SHA-256 2D332589DE545D36C896AFFF2A3DB7926C75E4505EDBCA4E67C977AD3F1AD174.
Test SHA-256 B4A666390877656E2120D0305C2C5BCFF1E88628AB1583D65D2DDEE80F9CB300.
This verifies temporary source fixtures. Installed UI behavior is unverified.


## Cold RAG candidate reconciliation — 27 December

At master `c2f0d64a`, the six source paths in the cold-six transfer are
clean. The transfer's original preimage verifier rejects this newer tree.
Three paths match the candidate exactly after CRLF normalization
(`preprocess_rag_routes.py`, `rag_structural_store.py`,
`rag_workspace_router.py`). The other three contain subsequent changes in
`757e5748`, `d3f26a03`, `f261821d` and `42a76912`, including route-status,
vector retention and ownership-fenced pruning. No transfer was applied over
these changes. The donor's Windows synthetic proof was 8/9 with symlink
creation blocked by WinError 1314; its Cloud 9/9 result is not proof of this
current tree. Current integrated runtime and native acceptance remain open.


## Candidate-bound project transport and recovery check — 27 December

The named `project_transport_lifecycle` check binds focused privacy, real
MCP HTTP, desktop bridge and checkpoint recovery cases to the Git-visible
candidate. The first run passed with zero changed paths, HEAD
`c2f0d64aafa1f0a922d1b839801615cec411c49f` and candidate SHA-256
`5a93659b0bdea996e534a558358843925ad26f3f469e85796cb0ceaa25ce06db`.
Its receipt is `C:/AI/benchmarks/hub-project-lifecycle-20261227-01.json`.
This documentation and the subsequent plan update change the candidate
identity. A fresh run is required for a receipt on the resulting tree.
The check does not cover installed native UI or live inference.

## Support export URL redaction — 27 December

Effective configuration export now redacts URL fragment credentials and
signed URL parameters, including signature and sig. Four regression cases
failed before the fix. The redaction cases and encrypted archive fixture
passed 20/20 in 3.99 s. Ruff and scoped diff checks passed.
Source SHA-256 `239F1526CE50CBE4985553C6B432B37E2B2AE8FAB48E7B19A8BE10A4BC002754`.
Test SHA-256 `A6EB3424E79368B63AAECDC3F6626D480A4FF61F97F75DA0D0AD6A4F3940F62B`.
This covers synthetic configuration values and an isolated archive.

## Offline project metadata redaction — 27 December

The offline desktop bridge previously returned arbitrary recorded status,
phase and timestamp values from SQLite. It now allows known status and
phase values and finite nonnegative numeric timestamps. Unrecognized
metadata becomes unknown or null. A real SQLite fixture verifies that
secret-like values do not appear in the response. The offline transport
module passed 4/4 in 3.52 s. Ruff and scoped diff checks passed.
Source SHA-256 `0C3273AD493427F6D8C4C6068BF8D69526094F3E6F7E9DF2B650F7EE9546A7C0`.
Test SHA-256 `80588EC6065EC1D4F6788ED94F594067408DB1EC8CFE2E8AA747077BF121EC86`.
Installed native UI behavior remains unverified.

## Real Basalt file admission and scheduler fallback — 27 December

A focused test now connects the actual Basalt router and Ollama preparation
path to the real affinity scheduler. A missing temporary pack is rejected
before native start. Only the configured fallback reaches the simulated
generation boundary. Hardware inventory and fallback execution are fixtures.
The test passed 1/1 in 1.93 s. Ruff and scoped diff checks passed.
Test SHA-256 `3EBB7764FF8ED88CF4FC375DFF3F024E4700C3D36EC33910CE767B40F65AAB46`.
No GPU, model load or installed-service execution was used.

## Contradictory retryable pack rejection — 27 December

Direct generation could retry an explicitly retryable missing-pack error
even when dispatch evidence contradicted its unstarted admission. Four
focused cases reproduced the extra dispatch. Unverified missing-pack
admission now returns an unresolved, non-retryable result before switching
models. Confirmed missing-pack fallback remains supported.

The four contradiction cases, real-scheduler recovery and HTTP regression
passed 6/6 in 8.61 s. Ruff and scoped diff checks passed.
Source SHA-256 `EF466A3FBE79964306A845CDB4397169C49995273EFB9D308E31C465A30120C7`.
Test SHA-256 `4F6F9D4D9F480AAB35B66DE66CD3E5D368BC5CA9B19EA7C5DE69010B9EABDF85`.
All provider outcomes are synthetic.

## Basalt missing-pack dispatch fence — 27 December

The HTTP regression also exercises the structured missing-pack rejection.
A contradictory request-sent flag was lost during error projection, allowing
a later check to mistake the result for an unstarted request. The projection
now retains dispatch and partial-result evidence. Confirmed missing packs can
fall back to an explicitly configured model; contradictory evidence blocks it.
The HTTP test and eight contradictory-evidence cases passed 9/9 in 17.44 s.
Ruff and scoped diff checks passed. Source SHA-256
`9F8DFE41686AA8030D7D5B409389FBDA853F080A80A83C28611B1260E39AABF5`.
Test SHA-256 `B396A318DADA0198E772727108FAD58C8C3C2F1FFE8EEEFC84C7F02DDE327809`.
Provider outcomes are synthetic. No pack was downloaded or model run.

## Shared model-load fallback over HTTP — 27 December

A real loopback /api/reason request exposed a source bug. Shared generation
discarded the confirmed model-load failure when projecting the final error,
so the configured fallback was never admitted. The projection now retains
that bounded signal for a single failed attempt. Each subscriber still
admits its own fallback. Explicit model selection and contradictory dispatch
evidence suppress the replacement. No real model was loaded.

The HTTP regression covers recovery, explicit selection and contradictory
request-sent evidence. It and four focused scheduler/admission cases passed
5/5 in 9.26 s. Ruff and scoped diff checks passed.
Source SHA-256 `997965DBD93B8EAD918A15D69862A518C52923734EB8D009F444870E34D1D6C6`.
Test SHA-256 `E44067839D5B9C8784AC433FE52526D71097B0A612FC51FD7A907FA05C298781`.
Installed runtime and actual inference remain unverified.

## Shadow link metadata regression — 27 December

Four focused cases now verify directory and SQLite file rejection for
symlink mode and Windows reparse attributes. They exercise the real shadow
path validator with simulated lstat metadata and preserve the fixture bytes.
All four passed in 0.41 s. Ruff and scoped diff checks passed.
Test SHA-256 `500BAB68C05974CCA4A6E0C6CD998443E1A386698E88B1511D1C86EA83EC01B9`.
Physical symlink creation and race behavior remain unverified on this host.

## Cold RAG cohort reconciliation — 27 December

The cold-six transfer was based on an older clean tree. At HEAD
`c2f0d64a`, three files match the proposed normalized candidate exactly.
The other three contain later changes to policy pruning, vector retention,
and passive route status. No old patch was applied. A synthetic proof against
the six current source files passed 8 of 9 tests. The remaining test reached
Windows symlink creation and failed with WinError 1314. Symlink refusal
therefore remains unverified on this host. The proof observed one read-only
target open and two registry reads for 61 roots, with no model or owner
access. Lock contention returned unavailable in 1.957 ms. This is isolated
source evidence, with no installed runtime or deployment claim.

Working-file SHA-256 values at verification

- `preprocess_rag_routes.py` `7F99121BD0EBA188602EB2A39DAA5A74DD2E118FC876A25FAB8173F181F00CF7`
- `rag_index.py` `5EE42D9CB2822457A0737F9D71E13EF09915368E4D40F4F3A4CFD8670D4C244B`
- `rag_structural_store.py` `D3AD4731BC592B063AB8B7A760F200F413D0F00F47D4237728A4B48247F0FE8C`
- `rag_workspace_router.py` `524E8E1FF57363B92D46D46C0B3AFB17144047143CF0D1E2D57F582FD7A5517D`
- `rag_workspaces.py` `76A958FDDAF39DF3AF5FBD468D4399749F1DE3327CFA727B321F4E03188C386`
- `services.py` `33F14C9EBD5851B2A71477802893DCAED6AEA80E0AA7D623AF0D28D8F5F6A3A8`

## Native Ollama metadata observation — 27 December

At 01:12 UTC, HEAD `c2f0d64a`, read-only native loopback requests to
`127.0.0.1:11434` observed `minicpm5:15b-a2.5b-q4-k-m` in tags with
digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`.
The second tags read matched. Show returned a template and declared
`minicpm5_moe.context_length=524288`; show supplied no digest.
The ps snapshot contained no resident entry with that digest. The declared
model context is not a resident context or proof of warm alias rebinding.
No inference, model load, pull or service restart was requested.
Source `ollama.py` SHA-256
`17BEDF08E867774F38691EC11403969AF12EED03B8146A1449733D765172D20C`.
Warm native execution identity remains unverified.


## All projects compact progress follow-up

The MCP response budget can require a compact project row. That projection now
preserves `index_progress_pct`, `rag_indexed_files`, `rag_chunked_files` and
`rag_chunks` so clients can display observed indexing progress and RAG counts.
Changes are in `src/local_ai_hub/mcp_wire.py` and
`tests/test_mcp_preprocess_projects.py`. The complete test module passed 7/7
in 7.02 seconds with a temporary HTTP/MCP fixture. Scoped `git diff --check`
passed. Source SHA-256 values were
`900c2798ff1318dcfb480c19e8666f8685d51a23b453e8534e9e008bca0ec206`
and `55709b3992666c95f6dd1d3d11318667ee0a9f6e3ac6c1d45c03aebeb9b9dc7e`.
Installed UI rendering and live preprocessing remain unverified.

## Current goal scope — 26 December

The existing `plan_e2840d6c5f47 / task_audits` remains the authoritative
tracking task. The native goal API cannot edit its objective, so the expanded
acceptance scope is recorded here and in the task's next action.

- Verify All projects across backend, desktop transport and MCP, including
  pagination and explicit unavailable-provider fallback. Separate native
  interactive UI evidence from transport and isolated tests.
- Verify preprocessing from discovery through indexing, retries, deletion,
  recreation and watcher recovery. Preserve inexpensive allowed functions in
  restricted profiles and surface unknown outcomes without claiming success.
- Verify native Ollama tags/show/ps identity, alias rebinding with matching
  fresh digest and context, and provider-specific digest checks before
  dispatch. Prevent implicit retired-model selection on AdamPC while retaining
  capability-appropriate routes on other hardware.
- Keep configured model roles distinct. The exact STQ3 pack is missing and
  STQ4 is unqualified. Do not substitute or download it automatically.
  Preserve fine-tuned embeddings, reranker and preprocessing configuration.
  Verify static model hashes at startup or actual same-role weight replacement,
  not ordinary switching between models.
- Keep source, isolated test, native UI, installed runtime and production
  evidence separate. No automatic deployment, restart or destructive cleanup.
  Preserve other owners' dirty changes in the master checkout.

## Installed artifact presence — 26 December

Read-only file checks found the configured STQ3 pack missing at its configured
path. The Basalt executable and identity-proof file exist. File presence does
not verify hashes, runtime admission or inference. No alternative pack was
selected or downloaded. Plan edit `req_9d543a4b6efb` and readback
`req_9a8604dc2ca0` confirmed revision
`efaa49dfb15ffeca016a7a0b3f25e2659e31f666be85e1a2b5171fe977c655b1`.

## Paged dependency verification — 26 December

Paged records now resolve pinned transitive dependencies up to 64 nodes,
verify source freshness and recheck observed record revisions. Missing,
unpinned, changed-during-read and over-budget dependencies stay unknown.
Revision drift and stale sources propagate through the existing graph logic.
Real-store and synthetic checks passed. The candidate check exited 1 after
concurrent changes to VALIDATION.md, config.py, router.py and
test_config_hardware.py. SHA changed from
`414959b6c93ee44277d2ea006de4e187ae2fbe8bb6fa3abeffc8cd658d00d2ef`
to `243ccd4d6df2dcada71760476bfff560038a1002820234be35b3b4adfc4f37b3`.
Plan edit `req_d9b8e991b21b` and readback `req_0789bf96b959` confirmed
revision `d35af3622d0a4990679569cee77ce5b5b2d84f5abe2711f12187a63720a6b584`.

## Paged source freshness — 26 December

Business records without dependency relations now retain their verified
source freshness. Records with dependencies remain unknown until their
dependencies are verified. The focused check passed, but the candidate
changed in `docs/DEVELOPMENT_STATUS.md` during verification. SHA changed from
`17161d235ab42cc7011a2ccea5ac6ad23adcf2e9c5c7530a66bad6ea54476549`
to `f75b19f62e1bd747d75126688ab5d5346f72de09f59b1e1f4d01d0f28ff5e98a`.
Plan edit `req_418ee10de813` and readback `req_373df2b69805` confirmed
revision `ae62bb74b2f3bb6bab5a6289424d9ee1d7ab1fe96f8542dbf5dc15f5328dbd56`.

## Configured vision prompt scope — 26 December

The configured Qwen 9B NVFP4 vision identity now has a distinct visual-only
advisory scope. Policy summary and prompt regression passed 1/1.
Real inference remains unverified. The plan edit returned a transport error
without a confirmed mutation result. Subsequent board read confirmed the old
revision. A new edit and readback `req_8bffca6d2202`, `req_fa9966b9c083`
confirmed revision `003dd8cba14463bd28e8a6db53347c2eb5bf3cbcc8915d0d0307bb5936f98c19`.

## Watcher fingerprint invalidation — 26 December

File events now advance the watcher revision even without an ingest cache.
Database read failures defer root reconciliation. The registered lifecycle
and watcher admission checks passed on unchanged local candidate
`5d5ed81bd23b5de8b7109a65d7552f4b6538170f6abf6289286d321b5d14a83a`.
This is focused local evidence, without installed runtime acceptance.
Plan edit `req_814e52dc098f` and readback `req_439c57ba1222` confirmed
revision `5dee719f09860a98273f9f4d02eadfd4e20f375cfeb286d0c9e38d85016df9f2`.

## Pinned Basalt prompt scope — 26 December

The configured STQ3 logical identity now has an explicit advisory prompt scope.
Unknown STQ4 identities do not inherit it. The focused regression passed 1/1.
This does not establish artifact presence, inference quality or runtime admission.
Plan edit `req_29db2713dbcb` and readback `req_40c1c8cb8042` confirmed
revision `4942da732990e3af25e047cfbf8d90288b91ba57ef6a69a815f9880835854c3b`.

## Watch admission race — 26 December

Watcher dispatch can lose a mutation if admission changes between the
handler's check and notification. Both file and directory notification paths
now mark the root for reconciliation when denied, invalidating watcher
coverage until the existing reconciliation path runs.
The registered lifecycle and admission regressions passed. The candidate check
exited 1 because `docs/DEVELOPMENT_STATUS.md` changed concurrently, from
`88bd4c2e8f1b638cfd1d04ebf4b430ef787bc1aceb5aae35142612ea887a1639`
to `613344a4e97aff242fa29eadaf9bda0884ef19e94dfa2d18366b8f68d4e7b4f4`.
Plan edit `req_7aae4e9eeae1` and readback `req_cba37e53b7dc` confirmed
revision `0f6e3f1ae6030a9eba5e5bf9eeb43fbbcd5f0910305eb8b6990c91fc737f5581`.

The public MCP tool regression now navigates a 131-record fixture and checks
small-budget behavior. Its focused candidate check passed the tests but exited
1 because `src/local_ai_hub/registered_plan_catalog.py` changed concurrently.
Candidate SHA changed from
`33d2280f4bf934909ee9c7aae271f8f94c6f7dd04a38f12027ae3688bf3c456d`
to `9aa16b6e6ca53d2c361d16c93088ac0e1a44a5ee803e872015252e816a91613c`.
The MCP test uses a local query-client adapter, not an installed HTTP server.
Plan edit `req_08b28b0d90ba` and readback `req_ba2cfc799aee` confirmed
revision `5734b825192f90ee58f8cd9cd365ef054068aa91b7647d4050ca9d3d3a100821`.

The large-record fast path now avoids parsing the first 128 records for each
page. Its focused check passed, but the candidate check exited 1 because
`tests/unit/test_registered_plan_catalog.py` changed concurrently. SHA changed
from `60f9e6a4263dc97deb8bbaf324f98a0cadb98f34c804c4fcf782a8c747001e26`
to `5faf1c83e56d141d2dba9f629046cf5c20128809a8a1181e06afef51319ea1e0`.
The earlier stable receipt below does not cover this optimization. Plan edit
`req_f0ab3f3a2da6` and readback `req_3adff69bb7df` confirmed revision
`b162870149aa5a6517f0681360471b6129159f2180d7ecf4a9761aceec9574eb`.

## Large business record navigation — 26 December

Explicit business record pages now enumerate up to 4096 candidate files in
stable order, reading records for the requested page. File identity changes
invalidate continuation cursors. Candidate counts can include non-business
observations and invalid records. Dependency completeness remains unknown.
Above the inventory bound the existing partial response remains in effect.
The 129-record fixture verifies navigation past 128 and stale-cursor rejection.
`business_record_pages` passed on unchanged local candidate
`1a1f5241767e5d7d1328c07e1eed9c0896fb898d148bc4314c056b93ce9a9053`.
Plan edit `req_c264f9f7f040` and readback `req_437b95908156` confirmed
revision `79ff832902a3371e87d73ee2bc9d26a42b6820262a845831b5553601671f8ba6`.
This does not establish installed UI or full graph verification.

The subsequent `registered_wire` candidate check passed, exit 0, with zero
changed paths at SHA-256
`952d3d150dd79e58557f5ae199f5a28fc42cdce349a182a9a6ed824e94b2502b`
and HEAD `421fd3f0d7757264973fef6969a32633f302094c`. This is local focused
evidence before the following documentation and plan updates. Plan edit
`req_656d53ae356f` and readback `req_1f8f50e479ad` confirmed revision
`e2f2e006f1585a9c8be870de46806910cf3f762ac3e971048f233b75f465a0e5`.

## MCP inventory response budgets — 26 December

Fixed source-level pagination when an MCP response budget cuts an operations
inventory page. The continuation now points to the first unreturned row and
scope and completeness metadata remain available. Oversized plan catalog
pages return an explicit error rather than inconsistent nested cursors.
The focused `test_registered_inventory_budget.py` run passed 2/2 (exit 0).
This is an isolated source regression, not installed-runtime acceptance.
The subsequent `registered_wire` candidate check passed as recorded above.
Plan edit `req_316eff1b9007` and readback `req_efaf04b8fab8` confirmed
revision `5cfbe37cc611413bb78fb43fad8fa5a4343e44a1bf6cb4c322e0c98f050aa9b5`.

## Combined wire and lifecycle candidate — 26 December

Both `registered_wire` and `registered_lifecycle` passed in the combined run.
The candidate check exited 1: `VALIDATION.md`, practical verification and a
benchmark test changed during the run. SHA changed from
`e405913bbb6b4f2627df9a361457f7464b624f0a9e3a00961d586671a4a76587` to
`1ea219797608a8ba041bf49372ee19d519793df66008fb4a5675e70d4c4463ad`.
The earlier stable wire result remains scoped to its recorded snapshot.
Plan edit `req_10a7a2f3e053` and readback `req_d61d6ac658b0` confirmed revision
`4325794b69e1b6fb90435bdce1290bb6c9325d4208905b2242609f348584036a`.

## Registered wire candidate — 26 December

`python -B -m tools.candidate_check --check registered_wire` passed with
zero changed paths on local candidate
`44d360ea4eec688be1ae7a5a8ae8ea98d0eb76144ef8015627763c8256ef591d`,
HEAD `421fd3f0d7757264973fef6969a32633f302094c`. Both isolated
HTTP/desktop bridge/MCP checks passed. This is scoped local evidence, and later
documentation and plan changes produce a different candidate. Installed native
UI and production acceptance remain unverified. Plan edit `req_090d21d06480`
and readback `req_bfb0a52ac3bb` confirmed revision
`13c612138f4e2f4198026ae42ce8ac5b4c20b4fb6dfad87d3154719104bb72d1`.

## Lifecycle candidate attempt — 26 December

The named `registered_lifecycle` check passed both RAG variants, including scoped
resume preserving unknown and unrelated terminal outcomes. Candidate check
exited 1 because `docs/DEVELOPMENT_STATUS.md` changed during verification.
Candidate SHA changed from `164f591e202aeb17f80ea1f1533d3d1404fc01ce30ead38e1f77c17efa05e128`
to `bd668f20fc7d3c1a7bc5e90a41f81220fb394ddec9844fdd610e731fba235f44`.
No unchanged-candidate receipt. Plan edit `req_fde1448f2085` and readback
`req_731a7fd86e57` confirmed revision
`fa37e6bc8d4f4b83f30f836d03484158aa50cfb08ef101dd9deae90808d7181c`.

## Registered RAG lifecycle — 26 December

The two-root lifecycle test also runs the real SQLite RAG index with a stub
embedding provider. After a source edit it checks current deterministic hashes
and lexical retrieval of each root's expected marker. RAG-enabled and disabled
variants passed 2/2. This does not verify real embedding inference or installed
runtime. Plan edit `req_980961f109d3` and readback `req_57ca57c2445d` confirmed
revision `81d87afbb8772d25b58f908330dbace600a7a836995a1caa7cba1fe056a94779`.

## Registered preprocessing lifecycle — 26 December

An isolated two-project test drives the real bounded scheduler from inventory
through completion, edits one source, resumes it, and verifies both stored and
deterministic-index hashes against current files. Test passed 1/1. RAG and model
inference are disabled in this fixture; their complete lifecycle and installed
runtime remain unverified. Plan edit `req_cc5343b0b756` and readback
`req_c93fd05cbc7c` confirmed revision
`9f689f00cc85cc8292a6c73501c315089e5ea2ed529c84b14adda80a57b95d9f`.

## Large business catalog fixture — 26 December

An isolated 129-record repository now verifies the API returns a browsable
partial page with `inventory_incomplete` and an incomplete total. Test passed
1/1. This verifies disclosure of the limit, not full enumeration. Native warning
remains source-only. Plan edit `req_8ab639f8debe` and readback
`req_2e8d39a59428` confirmed revision
`805f4754588a67ca11b65b3224606ab966ef3fb2fa1f36d5a532c432648173c6`.

## Business inventory completeness — 26 December

Business record pages now mark bounded or invalid inventories
`inventory_incomplete`, retain browsable known rows, and keep `truncated=true`
even on the last known page. `total_is_complete=false` prevents treating the
sample count as the full project count. A changed revision still rejects stale
continuations. Two focused pagination tests passed. Native UI now has a specific
localized incomplete-inventory warning and a source regression test. Native
test execution remains pending. Scalable inventory beyond the 128-record bound
remains open. No full candidate
or installed UI acceptance is claimed. Plan edit `req_1f0af060baa7` and
readback `req_9c17c43ebe38` confirmed revision
`9a2ca631b786eee8bfe9fefce2aea50d8d5dea822cf35b7c2de6d29e8104037d`.

## Current goal scope — 26 December

Existing goal remains active. Native goal API cannot edit its objective. Existing
plan `plan_e2840d6c5f47`, task `task_audits`, carries updated scope through
`plan_task_edit` (`req_690dcb81f15c`), read back by `req_7691e3175918`.
Work stays in the shared master checkout. Preserve other owners' changes.

Acceptance remains split by evidence level.

- All projects must expose Plan and Operations across backend, desktop and MCP,
  including pagination, registered-root scope and explicit native fallback.
  Isolated registered-wire coverage passed; current installed native UI remains
  unverified. Do not merge a partial version of the pending Plan+Operations packet.
- Preprocessing must distinguish queued, running, completed and unknown work,
  expose measured progress and honest ETA, and recover without duplicating
  unknown outcomes. Verify the complete lifecycle across projects separately
  from source fixtures and the installed runtime.
- Restricted profiles must retain permitted cheap features. Verify benchmark
  and explicit selection cannot dispatch retired AdamPC models. A resident
  Ollama alias is acceptable only with a fresh matching digest and matching
  context. Source and isolated transport checks do not prove live inference.
- Missing STQ3 is a blocker for that route. STQ4 is unqualified as replacement.
  Preserve fine-tuned embeddings, reranker and preprocessing configuration.
  Verify hardware-specific routes only on suitable authorized hardware.
- No automatic deployment, restart, model substitution or destructive cleanup.
  Record candidate-bound evidence, remaining blockers and next action in the
  existing plan. Runtime and interactive UI acceptance require their own evidence.

## Business flow review checkpoint — 26 December

Acceptance extraction now scores cited process steps, entry and conditional transitions individually, rejecting malformed flows. Real source-state and duplicate-reference regressions passed. `business_flow_review` tests passed, but candidate verification exited 1 because shared files changed. Earlier fixture failures exposed invalid pause/resume simulation and missing hash/model setup; fixtures now follow the current lifecycle. Independent semantic review remains unverified. Plan edit `req_25cad0381db1` and readback `req_81242a0d68d1` confirmed revision `681a8f83eb9391199a07d2a0c11fc1ca4b0a8703000fe9a749f4404f4c95c06e`.

## Stable registered wire candidate — 26 December

The second `registered_wire` candidate check passed with zero changed paths, SHA-256 `67339eeabfbd9ae79c52f33c837c26648c69dd0cf1da97b7d13261c3bfefe946`. This binds the two focused wire tests to that local Git-visible snapshot only. Subsequent plan and documentation updates change the candidate. Installed UI and production scope remain unverified. Plan edit `req_c286157a906a` and readback `req_89a6c3e41272` confirmed revision `d94dae0fa122a80c50371c333866aa047c407eb65583ab66fa99803fe883613c`.

## Registered wire candidate check — 26 December

`python -B -m tools.candidate_check --check registered_wire` passed both wire tests, but exited 1 because the candidate changed from `46a75efb00eebaff4721a62b9612aea4a395dd8148e320f4432869f1345e03dc` to `83387e294c1c1687b62b994ea77ff0f9c99652b5ea2654e04df4e45537c7668f`. The changed path was `tests/test_model_policy_prompt_budget.py`. No stable-candidate acceptance is claimed. Plan edit `req_221bc3144a8d` and readback `req_68082295d552` confirmed revision `18ae9bd22ea0e62217a1162195323cbecc1afb0e7f5048ba6c9a6df4c2944d9b`.

## Registered operation wire coverage — 26 December

The isolated HTTP, desktop bridge and MCP test now covers paginated async jobs, work orders and swarms across two registered roots, excluding an unregistered root and private payloads. `tests/test_registered_operations_wire.py` passed 1/1. This complements LAH-164 source catalog coverage and LAH-165–167 live read-only traversal. Installed native UI remains unverified. Plan edit `req_c2f42089bf08` and readback `req_ed4b7e48232c` confirmed revision `8a552eee58e02f699940f04c847c1acc62b58eac4291ca3034542cb770383562`.

## Scoped resume checkpoint — 26 December

Scoped resume preserves an already-running phase and its scheduling timestamps. Paused projects still resume into inventory when appropriate. Focused lifecycle tests passed 8/8. Plan edit `req_5c238cb2152f` and readback `req_b4281cfff627` confirmed revision `ebb1858b0c0dd284899c307e227732c93508847a806bc73798abd2f701137ef0`.

## Snapshot invalidation — 26 December

Changed plan snapshots now return no proof rows or next action. Restricted responses report their actual external verification budgets. Focused Python tests passed 30/30, including external revision changes. Plan edit `req_e66700a47c18` and readback `req_4afee92d6478` confirmed revision `376e1f041e8ddf35b6ceaba746e855db23f1b0c4008bb19252cc960ada19328a`. Native warning awaits a serialized build.

## Bounded cross-plan verification — 26 December

Restricted pages now verify bounded external dependencies and leave unresolved or over-budget obligations unchecked. Global actionability remains unavailable for partial pages. Focused Python tests passed 30/30, including budget exhaustion. Native warning remains source-only pending a serialized build. Plan edit `req_5342e38f2512` and readback confirmed revision `e62f11e0a5fa22d168a798e1406349572333fe718dd129b269723b1198f596a9`.

## Restricted page verification — 26 December

Large bound plans verify at most 64 attempts per page. Structural continuation identity fences plan, binding and repository changes; page receipts are sampled anew. Cross-plan proofs and graph actionability remain unchecked. Focused Python tests passed 30/30. Native warning is source-only. Plan edit `req_e8aeb3b1ef0c` and readback confirmed revision `015bc96c5d7b11ed67341c4968f38c8cc0d69879a9afcdc75de9feabe94a9bc1`.

## Restricted execution cost — 26 December

Unbound previews and over-budget rejections skip repository fingerprinting. Focused plan execution tests passed 24/24. Large bound and cross-plan incremental verification remains open. Plan edit `req_b456cf2fcda5` and readback confirmed revision `f735ae51628c73806e7e24cc811f76c9b44898574819b61ae051f71989ba5498`.

## Native catalog and guidance verification — 26 December

The failed catalog refresh and localized preprocessing guidance tests passed 1/1 each. Five existing `retrieval_review` warnings remain. Installed interactive UI is unverified. Plan edit `req_46f06863aea2` and readback confirmed revision `7de4b31122f3b53845ed07443d93188e8d3434011b5ab2d8a621da9cdfb54a84`.

## Plan catalog refresh recovery — 26 December

Failed or invalid catalog responses retain the previous page with a stale warning and no pagination. Rust syntax parsed; native regression awaits validation. Plan edit `req_217c02dd7921` and readback confirmed revision `bac8a1091b0139e5c3d4ee19151ed58799a4b5007b7e9a52718f57fcac266ced`.

## Light preprocessing projection — 26 December

Light live status preserves the project route error used by native recovery guidance. Focused projection test passed 1/1; native guidance test remains pending. Plan edit `req_92cf0f886fe3` and readback confirmed revision `fa75d05325457195b1f38b3bffdc579d78c54f7eb9e68500095ae1319f896649`.

## Project preprocessing guidance — 26 December

Waiting project rows carry a bounded route error and native Projects shows localized recovery guidance. The isolated status test passed 1/1; native guidance validation awaits a Cargo slot. Plan edit `req_090b97e84955` and readback confirmed revision `5ccde8b4ede3d2139333f3d6a3e0cea4364455f719732b3317a2d93b0ead4a7b`.

## Native task regressions — 26 December

Current-source `global_tasks::tests::` passed 6/6, including window navigation and failed-refresh preservation. Five existing `retrieval_review` warnings remain. Installed interactive UI is unverified. Plan edit `req_66d998e6ac9e` and readback confirmed revision `d6e92bc3f7f3c21ce9d78054d6934fd26dee4fda5fc42f89edbf772c7b935fd8`.

## Waiting guidance verification — 26 December

The isolated status and waiting guidance regressions passed 2/2. Plan edit `req_b0be7d717284` and readback confirmed revision `72143d795fb48cbc33433c6d3e3f78e0b5292839d7cc8547b59339fbacea2a5e`.

## Preprocessing route diagnostics — 26 December

Status exposes a bounded registered CPU route error and actionable diagnostic for waiting model work. Focused status regression passed 1/1; native task tests remain pending. Plan edit `req_98e9316295b8` and readback confirmed revision `f09b809dafb32e2787af9acdffe02603fd05efaa74dcfd54b5fe5addab43cd40`.

## All-project refresh recovery — 26 December

Failed inventory refresh retains previous task results and their filter identity, marks them stale and blocks pagination until refresh succeeds. Two native regressions are added; syntax parsed, Cargo validation remains pending. Plan edit `req_262c7f21ea22` and readback confirmed revision `e81b532c86ac3d9d4e688f89d3658788ad5d3a44e33e29e2ebeb060e75cbf0db`.

## All-project task windows — 26 December

Task browsing advances past the 250-row memory window and supports previous pages. Rust syntax parsed, but the new regression awaits a Cargo slot. Plan edit `req_ffc7c7d80273` and board readback confirmed revision `750a4a631dc663a6c8019ab8a9560c76d36d9e4115d6db5ace01f74f59f963cb`.

## Preprocessing GPU recovery — 26 December

Eligible GPU configuration is restored alongside the CPU route after local artifact provisioning. Two synthetic recovery regressions passed 2/2; no provider was started. Plan edit `req_7f80eaf7d1e0` and board readback confirmed revision `76205fc0bf9741106aa1d4b5301df36268a71546ef38cd14bc058d46626892fa`.

## Preprocessing route recovery — 26 December

The isolated CPU route rechecks missing registered artifacts at a bounded interval and rebuilds its provider configuration without starting it. Synthetic missing-to-present regression passed 1/1. Plan edit `req_8f0c559f197a` and board readback confirmed revision `3275218cc9e80f9682cfea4507348efc9c04a4422bfd9c959ff08d0a8e2fd5aa`. Live inference remains unverified.

## Registered preprocessing CPU admission — 26 December

Missing registered CPU routes reject before provider startup and expose a bounded status reason. Focused synthetic test passed 1/1. Native inference remains unverified. Plan edit `req_26dba8a3fb6c` and board readback confirmed revision `a16e92e3dc8b43277429bc5790382af6b622e5ccf59ff9329e2abcb7b421afa3`.

## Retired model runtime boundary — 26 December

Internal chat and generation dispatch reject retired AdamPC models before provider access. Empty unload remains available. Focused checks passed 28/28. Plan edit `req_a4a707ac3933` and readback `req_430da5088408` confirmed revision `b8669357a134d0d5c0ebc918fa6a539bb25c5941260a45cd4f3915c07666ce4b`. The earlier STQ3 plan update was reconciled by `req_bba50b45f560` and `req_11d36cf4980a`.

STQ3 plan reconciliation completed after the transport outage. Edit `req_bba50b45f560` and readback `req_11d36cf4980a` confirmed revision `0423047635d328b966e0cda76a39bd296cd3be340d5d43369b9309d8a1c68630`.

## STQ3 native identity admission — 26 December

Read-only file metadata confirmed the configured STQ3 pack is absent. STQ4 exists under a different filename and was not substituted. STQ3 admission checks the pinned pack, engine and runtime identity before eviction or startup. Focused Basalt tests passed 61/61, followed by 34/34 including rejection before eviction. Plan edit `req_d855443a6954` was not sent due to transport failure. Reconcile `task_audits` via the plan API when available. No weights were downloaded or loaded.

## Unknown Ollama identity — 26 December

Preparation stops before unloading when requested or resident digest/context evidence is unavailable. Focused checks passed 30/30. Plan edit `req_8cf12b4a7603` and readback `req_0dc5d37842db` confirmed revision `7e5da4df5a6161eea287987db4e7b7c948d3a43989d45492a2ff3c8f7ac19def`.

## Ordinary Ollama preparation — 26 December

Ordinary preparation verifies warm aliases and post-load residency using fresh requested digest and exact context. Placement checks remain enforced. A stale same-name runner requires confirmed unload. Focused checks passed 27/27, followed by preparation 10/10 including stale rejection. Plan edit `req_0e7894c6070d` and readback `req_5ec1608eacef` confirmed revision `9f11605723b7172e97e086e35555500218b6afda8bc01cdf4a976f638ad28fa5`. Live inference remains unverified.

## Ollama warm alias preparation — 26 December

Fallback preparation and dispatch reuse a resident alias only with a fresh requested tag digest match and exact context. Focused tests passed 74, plus 2 subtests. A broader attempted run stopped at an unrelated MoE test mock missing `allow_download` after 120 passes. No live inference was run. Plan edit `req_0eb8f8a4113b` and readback `req_9328b5fad8c6` confirmed revision `ef7f838c8f2a4bfd4844d5853f37351d00bc92c846b6a8f7493e10b8814bd28a`.

## Large unbound execution previews — 26 December

Restricted execution can project larger unbound single-plan graphs without per-task verification. Isolated HTTP verified 40 tasks and pagination. The focused run passed 7/7. Bound large and cross-plan graphs still require active mode. Restricted stability checks now use catalog hints without scanning. Plan edit `req_2c4ccb371c4e` and readback `req_dc758bcde8de` confirmed revision `b5d2273be47cce3d7285a9dd3e930ef1cc0642e2f79edbf28892a27efcc61cc6`.

## Restricted execution preview — 26 December

Exact execution previews return real snapshots for bounded single-plan graphs in gaming and preprocessing. Larger graphs and cross-plan dependencies report the restricted budget. Focused tests passed 7/7, including an isolated HTTP snapshot. The native warning is source-only and uncompiled. Plan edit `req_68804471822f` and readback `req_0253a09cfbd1` confirmed revision `1fae8d3dcb84ee75f627c08f2907f0dc09c5755baeb1b426f2cf8fd1463d5dde`. Incremental evaluation of larger graphs remains open.

## Restricted catalog navigation — 26 December

Exact plan board pages can be opened without a task search in restricted modes. Catalog-verified alternate filenames use bounded process-local hints, with identity checked on read. A missing hint after restart requires reopening the catalog. Focused HTTP and catalog checks passed 12/12. Plan edit `req_d90cda235f9a` and readback `req_bf94964045c7` confirmed revision `89732bb91a620cd2c2a0f99d8745ca036a61f9bc5a35a768c301a8348ad45151`. Restricted execution preview and installed interactive behavior remain unverified.

## All projects catalog read budget — 26 December

Alternate-name index reads count against the shared catalog budget. Incomplete index resolution resumes on a later page. Focused checks passed 19/19. Plan edit `req_b14b8cc4e41f` and readback `req_0b04101a3f5f` confirmed revision `df7dbc929524607f43a5b160d972105f66141c0efd118ac22647f24c4c1e8215`. Installed UI remains unverified.

## Restricted plan board reads — 26 December

Exact plan/task board lookups remain available in gaming and preprocessing through MCP and HTTP. Unscoped reads and mutations remain blocked. Focused policy, client and isolated HTTP tests passed 4/4. Plan edit `req_a2e6e72af2b3` and readback `req_82fa2d535837` confirmed revision `3fbde1a986982b178c25d2aa4d2f48fbb76db5b226b57a8a0c3edda67a7b3a6e`.

## Registration preserves scheduling state — 26 December

Ordinary registration preserves status, retry deadlines and original ownership. SQLite and isolated HTTP lifecycle tests passed 2/2. Plan edit `req_233ab807aff1` and readback `req_000655f35d4a` confirmed revision `85297707a0346e2126d86d7c0e0e5bdee82b31dc66d15a23dfb43e5422868a76`.

## HTTP pause lifecycle — 26 December

An isolated real HTTP test passed 1/1 for two-project registration, pause, re-registration, battery recovery, status and explicit resume. Workers and inference were disabled in this fixture. Plan edit `req_7de8e6266e29` and readback `req_a1697b0bc1ac` confirmed revision `ba43301ae87f56fec58ea7b68b57f9e1b920c755e23a4d3e4cad02ddb06d1525`.

## Global status coalescing — 26 December

Concurrent global status reads share one cached computation. Scoped reads remain independent. The isolated eight-reader and in-flight invalidation test passed 1/1. This does not measure production latency. After transport recovery, edit `req_b168d336df20` and readback `req_baa92255c030` confirmed revision `ca32d0d267c335d318f321f186fff87ff59357437e32b070be5c4736ac651a77`.

## Automatic registration and pause — 26 December

Non-forced registration preserves a project pause until explicit resume. Routine re-registration skips a full rebalance when no scheduling transition occurred. Worktree discovery preserves explicit registration ownership. The isolated SQLite lifecycle passed 1/1 after correcting the scheduler fixture. Initial MCP requests failed before sending. The later plan update is confirmed above.

## Battery recovery and project pauses — 26 December

Battery recovery preserves individual project pauses, including across restart. Focused SQLite and battery ownership tests passed 3/3. OpenCode retired model selection passed 6/6. Plan edit `req_66b24d59e020` and readback `req_4497a1f4d245` confirmed revision `17b36f530e9e55ef226dd775a0dd98c46d122046ca919ce8d4f6183a0a5caed1`. Installed behavior remains unverified.

## OpenCode retired model selection — 26 December

Automatic OpenCode selection skips retired AdamPC models, including installed ones. Explicit retired requests fail before inventory access. Focused tests passed 6/6. Plan edit `req_febd6d4826eb` failed and readback `req_dac09c1b1a64` was not sent. Plan reconciliation remains pending.

## Projects recovery native render — 26 December

The focused headless native Projects render test passed 1/1 with English and Czech recovery labels. Compilation emitted five warnings. This is native test rendering, not installed interactive acceptance. Read-only Ollama metadata on `127.0.0.1:11434` returned 14 tags and no resident models. MiniCPM5 show returned Q4_K_M and a template; the preprocessing tag returned 404 on that origin. Warm execution remains unverified. The existing audit task remains in progress at revision `cbb3e4fe26da2f5dca88f01584ef4da77cb5aeec03efd6e1e59b4c96e1274980`, confirmed by board readback `req_e8adc9c553c6` after edit `req_04300c91b601`. Remaining acceptance boundaries are listed in [development status](DEVELOPMENT_STATUS.md).

Model preparation and chat/generate proxy reject retired AdamPC Qwen2.5-Coder 3B. Unit tests passed 4/4 and the isolated real HTTP proxy test passed 1/1 without inference. The initial HTTP assertion counted metadata access on an unrestricted mock. The corrected spy checks inference methods. The first plan edit lost transport. Readback confirmed the old revision unchanged, then edit `req_d3dfebccf7fe` and readback `req_768554105572` confirmed revision `4a3dfd74334467151920bb86a0c9c03cd8c0cbe6191514eb8168270ec8422f01`.

## Project status integration — 26 December

The isolated project status regression passed 1/1 with a stored private error, confirming only its bounded category is exposed. Root and packaged defaults have identical SHA-256. Plan edit `req_d04908ace1cf` and readback `req_ea77951bea0a` confirmed revision `9543381eae65b8a49a42d38fedcceb88da06a8a8e8fd62de65c127a1dc7a0acd`. Native compilation and installed UI remain unverified.

## Card failure categories — 26 December

Preprocessing status reports bounded failure categories without stored error text, including unknown outcomes. SQLite redaction and terminal/retryable integration tests passed 3/3. Plan edit `req_d141a472a37a` and readback `req_dce19200eb56` confirmed revision `80bb9bed1b588ca2c0ce37ab5081e4d7c17585fe626bc44f1ea8c460b04df61a`. Native compilation and installed UI remain unverified.

## Project recovery guidance — 26 December

Full and light preprocessing status now expose recovery guidance without raw error messages. Native project rows localize guidance and show safe error classes. Status tests passed 30/30 and targeted projection/recovery tests 2/2. Rust parsing passed; native compilation and installed UI remain unverified. Plan edit `req_278c034b2533` and readback `req_b777d619f23d` confirmed revision `3dbbb56ba156c0e6f24a74771fed9e8ff3cfd1cb53e7af57032e534eef2a1e4f`.

## Basalt route failure isolation — 26 December

Namespaced Basalt identities now fail before preparation or dispatch if their native route is unavailable, including forced Ollama fallback. Focused dispatch regressions passed 10/10. Plan edit `req_663cb2e4fd14` and readback `req_1629e447bd9f` confirmed revision `aca017a8675815b6b938809988b6be12a209f76fc3f94392431617a6228417bc`. STQ3 physical qualification remains unverified.

## Explicit managed model routes — 26 December

Shipped llama.cpp defaults no longer map retired models or accept a built-in legacy weight digest. Managed routes require configuration. Routing tests passed 50/50 plus 37 subtests, and provisioning checks passed 3/3. Plan edit `req_b64544d068c6` and readback `req_5ec9e97ac814` confirmed revision `91a7554c1d3f895e1b0b19e16e5ad1c39ded7943ca18a523bc3845887d5efac7`. Basalt artifact and live inference remain unverified.

## Watcher admission pause recovery — 26 December

Mutations ignored during short admission pauses are retained for inventory reconciliation before watcher coverage is reused. Focused pause and scheduler tests passed 2/2; the real CPU watcher lifecycle passed 1/1. Plan edit `req_82ee7e24eaca` and readback `req_50315ba3e16a` confirmed revision `86bfab4c8d0b7b97489fe3e94a9ac1c1b47833f7a756485b13580ab77f7a9be6`.

## Watcher reattachment reconciliation — 26 December

Newly attached watches request inventory before exposing coverage, so edits made while detached are reconciled. The real CPU worker and OS watcher restart lifecycle passed 1/1. Plan edit `req_5f80e22b6d1e` and readback `req_69e26344396e` confirmed revision `d1d532528ff6823f99bf05ecdbfd0836582502bfeaa1d898338fcd4e94ccfd73`. Installed UI and GPU remain unverified.

## Inventory cache regression follow-up — 26 December

The focused inventory cache identity suite passed 14/14. Plan edit `req_aaaa511663cc` and readback `req_173539f61aad` confirmed revision `be993eebab23732161c2d7895cb5b629fc5a83f325f0bd13e3130db8ce54327d`. Installed UI and GPU execution remain unverified.

## Full inventory cache invalidation — 26 December

Full inventory requests invalidate watcher fingerprints, including lost-event recovery. Fingerprints remain unavailable during reconciliation or pending requests. The isolated SQLite lifecycle regression passed 1/1. Plan edit `req_0f36d7e5cd74` and readback `req_28721d5ebef1` confirmed revision `94bfe32bb7c1551b26b92bb77a28eae039c1079a2106c63c51025d6ddd0e8433`.

## Concurrent directory reconciliation — 26 December

Missing deterministic batch paths now request re-inventory. The overlapping watcher rename/move-out test passed 1/1 and forced disappearance before batch reads passed 2/2 across RAG configurations. The directory boundary test passed 1/1. Plan edit `req_c9266586a540` and readback `req_27ec7e41b7ad` confirmed revision `72c5799462583b8e7931b12e6106b997ce5cf196d2eb00e8d4925dff129dcc87`. Installed UI and GPU execution remain unverified.

## Directory watcher reconciliation — 26 December

Relevant directory events now request inventory and invalidate watcher fingerprints. Missing-reference cleanup also tracks completed inventory generation. The real watcher rename/move-out fixture passed 1/1 with reconciliation between moves; the boundary test passed 1/1 and synthetic RAG lifecycle 2/2. An initial overlapping-move attempt timed out, but the later deterministic inventory-barrier regression `tests/unit/test_preprocess_lifecycle_isolated.py::test_overlapping_directory_moves_during_inventory_reconcile_latest_tree` passed 1/1 at HEAD `4215c889` (source SHA-256 `25AEEDC5A6B463680D4D4985878A186055895A6A4078355DC061B714177DCE01`; test SHA-256 `0169280FBEBF0EC668AB6788060214AA6213DEFB1A419DE9AC0B777984ED557B`). An additional isolated Windows OS-watcher test now performs both directory renames while inventory is held and verifies only the final tree remains indexed; it passed twice at the same HEAD (source `preprocess_scheduler.py` SHA-256 `9D83C20951BFFD57FF21EE7EB0DB2E62B83ABBAD9CB85020D96214549AEA63B4`; test SHA-256 `A2DE743DBA7409258D8CF0B85010F36B13955DC039A7B186285B476131F9C3CB`). Installed-service lifecycle remains unverified. Plan edit `req_32b4a0ac40d0` and readback `req_e5a1827f86be` confirmed revision `c4026aca097a561a65001dd7d2c16331552ecc67d0a4454d4f018c48e11b7711`.

## Automatic preprocessing deletion — 26 December

The isolated real CPU scheduler and OS watcher automatically reindexed an edit and pruned a deletion after persisted resume. Focused test passed 1/1 without GPU execution. Plan edit `req_967b70608162` and readback `req_d3442457ce1c` confirmed revision `7ab9ee1bc890011c02acfb60309aed5c661660759504e678e60e9581471751f4`.

## Preprocessing OS watcher validation — 26 December

The isolated CPU worker and real OS watcher passed persisted resume, automatic edit reindex and explicit deletion inventory, 1/1. GPU execution was disabled. Plan edit `req_587823799400` and readback `req_3b7ed7644e84` confirmed revision `16425262e85e3686175bb57e6ea3390e0b9a8598bc1040ce823dd3a06bd9846e`.

## Preprocessing CPU worker lifecycle — 26 December

The isolated real CPU scheduler passed pause, close, reopen, resume, completion and deleted-file re-inventory, 1/1. GPU and filesystem watcher workers were disabled. This does not verify installed GPU execution. Plan edit `req_f7a2c4aad70e` and readback `req_11fea169dcfd` confirmed revision `f964672aef1fc018273ed7d3c03bc11fcbaccd1b2e76d628edd15d6c92801e93`.

## Global operation navigation validation — 26 December

The current desktop test executable passed the exact project-item transition and headless global Operations rendering tests, 1/1 each. Test executable SHA-256 `9e25f08d283a6396d8685ba01c0087d92af797716fa3fa649495003e3765d08a`. This is scoped headless evidence. Plan edit `req_73b8259ba27f` and readback `req_5c719cda0188` confirmed revision `e51e13be0dcf52bd6b498588676a0ecc2e667cc8eac129c7c4f6318a0e6b3512`. Installed interaction remains unverified.

## Swarm inventory indexes — 26 December

Root/date indexes are created by swarm store initialization. The isolated SQLite query-plan test passed 1/1 for date sorts and the registered multi-root query. Production latency remains unmeasured. Plan edit `req_5ed2cab5471d` and readback `req_42d403df3e9d` confirmed revision `9a45dbba4542ddfcd937f5fc5e0023b01ff77d2836adb864e19e4a9fc8ea5de9`.

## Global operation detail navigation — 26 December

The global Operations action now carries the operation ID through the existing guarded project transition. Async jobs and work orders open the exact detail panel and request status; swarms open their selected detail. Rust parsing and scoped diff checks pass. The new navigation fixture has not yet been compiled or run. Plan edit `req_b65208c99324` and readback `req_aeb9e7c844db` confirmed revision `c4281f9cc626ed4042e00622375e0c82dbb104f05359bdc1fc20c8c777e4f11c`. Installed interaction remains unverified.

## Preprocessing deletion lifecycle — 26 December

The isolated lifecycle checks removal of an indexed file from declarations, deterministic records, file references and lexical RAG results. An initial run failed 1/2 due to competing fixture workers; the fixture now drives steps explicitly. Final run passed 2/2 with synthetic embeddings. `task_audits` edit `req_9e1988e815db` and readback `req_d1fa5eb4916b` confirmed revision `476e67e0c92c87747052e9a389112762bf94941ee2d08af842911d9169d0501a`. Live execution and installed UI remain unverified.

## Managed preprocessing artifact selection — 26 December

With hardware probing disabled, source configuration selected the isolated CPU lane for `qwen3.5:4b-q4_K_M`. Its managed GGUF exists at the registered size (3,032,091,584 bytes) under `C:/AI/models/local-ai-hub/preprocessing`. The lane disables Ollama fallback. The default Ollama origin lacks the tag, which does not establish absence of the managed artifact. No checksum or execution was verified. Plan edit `req_db8d65c6796b` succeeded; two readbacks failed before send, then `req_7483f24ee9e1` confirmed revision `d9c91148e78f9b3d9d2afe835f2bd04e7de296c45e43626a79be23cea963312f`.

## Preprocessing symbol lifecycle — 26 December

The isolated lifecycle now verifies real code-index symbol extraction and removal of stale declarations after re-inventory, alongside deterministic and SQLite RAG indexes. Both configurations passed 2/2 with synthetic embeddings. `task_audits` mutation `req_311a46ef9572` and readback `req_ae4551b6ae2c` confirmed revision `1df046f3c6673cf76d724e8e187e7fa82d717dc26cbeeb2fcc53d1679a1b4d18`.

## Preprocessing RAG lifecycle — 26 December

The isolated lifecycle now exercises real SQLite RAG with synthetic embeddings. Lexical retrieval and updated RAG/deterministic hashes passed, 2/2 configurations. No real model was loaded. `task_audits` mutation `req_8b42d81cf5d3` and readback `req_59923a14f817` confirmed revision `4f1a4703516aab4b0bbbffe13d6445e17882d096726c9eacdc4238daa3057b9d`.

## Isolated preprocessing lifecycle — 26 December

Registration, pause, reopen, resume, completion and changed-file re-inventory passed in one isolated test using the real deterministic index. Stored file hashes match. RAG and model enrichment were disabled; installed behavior remains unverified. `task_audits` mutation `req_5bf5efe65f8f` and readback `req_e35a3a18dd4c` confirmed revision `81e948baea17f123d8cee8f6524b3cb29b7d391ac232970c76642a72b3bcb002`.

## Preprocessing completion status — 26 December

Reaching the complete phase no longer overrides paused, error, queued or running status. The isolated status scaling suite passed 24/24. `task_audits` mutation `req_62c176961b58` and readback `req_3ac1bf2c4f48` confirmed revision `d34140349c18d6e639f07106a2842bd7f1f0906b577f34f6ba565be66bdf07fb`. Installed behavior remains unverified.

## Alternate plan filename resolution — 26 December

Unique alternate filenames remain navigable after bounded secure resolution. Ambiguous IDs and canonical conflicts are rejected. Oversized or incomplete scans remain incomplete. Catalog tests passed 18/18. `task_audits` mutation `req_6e7f80815838` and readback `req_4ddd2fa36cbd` confirmed revision `b172527db63a6799035d1ae270b057736070f4d1140e3582b98ebef2347205e8`.

## Global plan navigation identity — 26 December

Mismatched plan filenames are reported invalid instead of exposing an actionable row that could open another file with the same ID across pages. Noncanonical files remain incomplete. Focused catalog tests passed 17/17. `task_audits` mutation `req_aaae8a8e0911` and readback `req_0773640da127` confirmed revision `3af849cfc7589160abc57a7575aa16b0c67917d7d86c7fa8497b60f09711c93e`.

## Native read fallback — 26 December

Non-monitor GETs proven never dispatched return a terminal, non-retryable result after bounded recovery, allowing a separately authorized native read. Ambiguous transport and monitoring retain their existing restrictions. Focused tests passed 9/9. `task_audits` mutation `req_2b11e5ec540c` and readback `req_418a9d3237d1` confirmed revision `f1bbfc65a91f8fba52317ac33c2e6e73d5210e22dbd15ab6ffc28f1e38b90261`.

## Ollama identity observation fence — 26 December

The requested tag is rechecked after show, version and resident inventory. Different resident aliases require matching digest and explicit context. Malformed options and unnamed residents are rejected. The isolated HTTP and identity suite passed 25/25. No inference was started. `task_audits` mutation `req_7027b8a32e64` and readback `req_adacaf507d66` confirmed revision `fe62426a991fd988d71c7f0975255bbbfbb3e5f2fe753e26b08cdbceb5eed6ce`.

## Preprocessing phase admission — 26 December

An operator pause between selection and phase claim previously allowed new work to start. Phase admission now atomically checks the unpaused state and selected phase. Already claimed work can finish its checkpoint. Isolated pause/mode suites passed 17/17; adjacent dispatch and scheduler checks passed 12/12 and the corrected missing-root cleanup fixture passed 1/1. Installed runtime remains unverified.

`task_audits` remains in verification. Mutation `req_88271fb81e8e` and readback `req_e2b0f6f0f844` confirmed plan revision `364328bb06c4f8963afe9b205dda78fa88436744313d23b11e8cb69bf5b4810c`.

## Registered catalog wire acceptance — 26 December

The isolated HTTP/desktop bridge fixture now also calls the actual MCP tool. It compares plan pages across 26 plans in two projects and checks work-order metadata and private-field exclusion. The expanded test passed 1/1. Interactive desktop and installed runtime acceptance remain open.

`task_audits` mutation `req_246a2298da52` and readback `req_1ccb4b32d40f` confirmed revision `17be80000d131ab029e6d1a76d4e344199add129f4f7b08b3e92f1626df98f87`.

## Inventory pause and recovery — 26 December

Full inventory completion preserves an operator pause. Registry repair restores paused running rows to paused, and optional index recovery excludes paused projects and checks each backend once per pass. The focused isolated regression module passed 4/4. Installed behavior remains unverified.

## Preprocessing pause checkpoint — 26 December

Checkpoint writes now preserve an existing operator pause in the same SQL update. Completion requeue excludes paused projects. A focused isolated test covers stale completion and failure writes followed by explicit resume. Together with inventory requeue and gaming-to-active resume, 3/3 tests passed. Installed behavior remains unverified.

## All projects source integration — 26 December

Registered plan and operation summaries now have bounded, authorized HTTP, MCP and desktop routes. Plan continuation checks both registry and directory revisions; actions open the owning project. Missing or excluded roots and incomplete results are reported explicitly.

Focused Python checks passed 29/29 and continuation checks 8/8. Serial offline desktop `global_` tests passed 26/26, with five compiler warnings. These are source and synthetic native test results. Installed UI interaction, live all-project coverage and release parity remain unverified. No deployment or restart was performed. See [development status](DEVELOPMENT_STATUS.md) for remaining work and plan-update limitations.

An isolated real HTTP server and desktop bridge subprocess roundtrip passed 1/1 against two temporary projects. It checked plan metadata, a work order and private-field exclusion.

A focused 31/31 run covered native fallback transport, enrichment cooldown, persisted inventory requeue, gaming-to-active resume and Ollama execution identity. It used isolated fixtures and does not prove installed preprocessing or warm inference.

The existing `task_audits` remains in verification. Supported `plan_task_edit` returned mutation receipt `req_bd453b1e9fdd`; board readback `req_0b2e6ccacd08` confirmed revision `dee9b6c1d47bb550ce29e65fd2d5c9a6ec9393b6ecdb5d008d0d1006779ef471`. The focused 31/31 run covered native fallback transport, enrichment cooldown, persisted inventory requeue, gaming-to-active resume and Ollama execution identity. The post-test scoped fingerprint is recorded in [development status](DEVELOPMENT_STATUS.md).

## Practical validation checkpoint — 2026-12-21

This checkpoint records bounded hands-on checks against the current dirty
`master` checkout. It is not candidate-bound acceptance: the worktree contains
unrelated concurrent changes, and no stable source revision was captured.

**Confirmed checks:**

- Live Hub status and bounded MCP coordination, RAG, and artifact reads worked.
  RAG pagination returned 3 requested rows from offset 20 of 70 workspaces;
  lexical search reported embedding backend unavailable. CLI `--help` and
  `--version` returned successfully (`8.2.1`). A disposable generated install
  produced 21 files and its temporary directory was removed.
- Focused suites passed: 208 artifact/dispatch/coord tests; 28 artifact
  contract tests; 62 MCP recovery/transport/catalog tests; 161 autostart and
  adapter tests; 62 benchmark/browser/Laya/diagnostic tests; 737 surface
  inventory tests; and 55 task qualification tests. These runs overlap and
  must not be summed as unique coverage.
- The first `python -m pytest --run-all -q` run stopped at 4,482 passed,
  4 skipped, and a failure in
  `test_patch_git_preapply_timeout_returns_structured_failure[metadata]`.
  Its test double patched `subprocess.run`, but metadata actually runs through
  `run_hidden`. Correcting the test injection in
  `tests/test_command_concurrency_contract.py` made all 83 tests in that
  module pass (17 skipped). No product fix was justified by that failure.
- `python -m pytest -m mcp -q` completed with 2,475 passed, 4 skipped, and one
  failure in `test_daemon_off_concurrent_mcp_clients_share_cold_start`: both
  concurrent reads returned 503 although the shared startup launch completed.
  The isolated test passed three times, its six-test module passed under
  xdist, and 101 adjacent startup/recovery tests passed under xdist. A second
  test process was concurrently active in the same checkout during this
  period, so the failure was not established as a product regression. A fresh
  complete run with no other pytest processes active passed **2,476 passed,
  4 skipped**, with 4 Starlette/httpx deprecation warnings in 320.46 seconds.
  The earlier failure remains an observed load-sensitive/interference event,
  but it did not reproduce under the isolated full MCP run.

**Limits observed:** the default full pytest invocation refuses to collect the
17,500+ case suite without `--run-all`; the opted-in full run has not completed.
The live Hub state changed during this checkpoint. The earlier MCP/full-suite
tests observed no active model, degraded preprocessing, and unavailable RAG
embeddings while GPU capacity was reserved. A later fresh status reported
`mimo-v2.6:9b-q4_K_M`, no degradation, available GPU admission, and nominal
VRAM. A real `assist` summarize request then completed successfully with that
model and a 128-token output limit. The same request at 64 tokens returned
`422 model_output_truncated`; this is an observed output-budget boundary. The
bundled MCP tool description advertised `reason`, but the live action schema
rejected it as unsupported. The supported `assist` action required its exact
`purpose`, `task_kind`, and `text` contract.

RAG workspace listing returned 43 workspaces. A read-only semantic search
against the registered checkout workspace timed out in reranker completion
with `outcome_unknown=true` and `cleanup_unconfirmed=true`; it was not retried.
Therefore successful inference does not establish embedding or reranker
completion. Preprocessing, embedding generation, GPU scheduling behavior under
load, Laya quality, installed desktop interactions, and release/hosted CI
remain unvalidated. Passing synthetic/local checks do not close those gates.

The repository test-matrix inventory does not recognize the OpenCode plugin's
JavaScript test file. Its native Node test suite was run directly with
`node --test plugins/opencode/local-ai-hub/index.test.js`: **20 passed, 0
failed**. Coverage includes live tool catalog selection, stdio MCP transport
and cancellation, model routing, root validation, managed MCP pipe recovery,
and static context hooks. This is plugin unit evidence, not acceptance inside
an installed OpenCode host.

A focused current-checkout Rust desktop test also passed:
`cargo test --manifest-path desktop/Cargo.toml
content_summary_distinguishes_empty_aliases_and_unknown_counts` (**1 passed,
1,325 filtered out**). This checks one Projects summary projection in the
desktop binary; interactive rendering, installed-host behavior, accessibility,
and the rest of the 1,326-test Rust binary remain unverified.

The ignored simulated UI conditional-control sweep was explicitly run with
`cargo test --manifest-path desktop/Cargo.toml conditional_controls --
--ignored --nocapture`: **1 passed** (68 configured control cases, 13.74 s).
The sweep verifies each case produced a UI response, a new operation, or a
confirmation and prints captured bridge payloads. It does not independently
compare each payload against a separate expected operation signature; this is
coverage of click/dispatch reachability, not full per-control contract proof.
The native file-chooser case remains ignored because it requires operator
cancellation. Two sweep source files are untracked in this checkout and were
left untouched.

One serial `http and fast` pytest run emitted a failure marker around 33% and
later terminated with exit code 1 without a retained terminal summary or
node ID. A verbose `-x` diagnostic rerun was interrupted during collection
after a concurrent-process warning. A later logged rerun was stopped after a
process review raised an out-of-root Git concern. Subsequent ownership review
identified the observed Git child as belonging to the Hub HTTP server, not the
pytest PID; the external Git access was therefore not established as part of
the pytest cohort. The cohort remains unresolved because its failure node and
traceback were not retained, not because an out-of-root test command was
proven.

One directly scoped HTTP case was then verified independently:
`python -m pytest -n 0 -q
tests/test_http_route_operation_acceptance.py::test_http_run_history_preserves_old_snapshot_events_in_their_repository`
passed (**1 passed, 11.10 s**). Its fixture's allowed root is `tmp_path`, and
the Git repository is created beneath that temporary directory. This is safe
route-specific evidence; it does not resolve the wider marker cohort.
The same node ID passed again serially (**1 passed, 9.98 s**) on the subsequent
verification run.
Two additional GET contracts in that same fixture passed serially:
`test_http_get_config_contains_no_retired_token_setting` and
`test_http_get_capabilities_returns_surface_and_features` (**2 passed**).
Three more scoped HTTP node IDs passed serially (**4 passed, 25.05 s**,
including two `root_changes` parameter cases):
`test_http_get_agent_state_events_forwards_stream_cursor_and_limit`,
`test_http_get_agent_state_tasks_can_skip_count_queries`, and
`test_scoped_task_list_reuses_the_validated_request_root`.
Another serial scoped HTTP group passed (**5 passed, 29.30 s**): task filter
serialization, swarm dispatch/state/detail, and coord plan route acceptance
(`test_http_get_agent_state_tasks_forwards_filters_and_serializes`,
`test_http_post_agent_state_swarm_dispatch_forwards_explicit_scope`, both
`test_http_get_agent_state_swarm_*` cases, and
`test_http_post_coord_plan_routes_acceptance`).

**Snapshot:** 2026-12-16
**Checkout:** `<HUB_ROOT>`, branch `master`
**Observed `HEAD`:** `16de6a6789aee29580cbcae319bbc15db3881e35`
**Purpose:** Identify work that is incomplete, fail-closed, deliberately bounded, compromised, stale, or not proven end to end. This is an evidence register, not a claim that every feature is broken and not a replacement task board.

## Executive conclusion

The repository is **not demonstrated end to end complete** at this snapshot. There is substantial implemented functionality and meaningful test/CI evidence for earlier exact candidates. However, the current checkout is newer than the dated completion checkpoints, the authoritative plan still contains open and blocked work, and multiple merged PR descriptions themselves say that final acceptance was pending. A merged PR, a passing focused suite, a successful synthetic fixture, or a feature being present in source does not prove the integrated current `HEAD`, installed runtime, supported hosts, models, and user workflows all pass together.

The most visible product gap is the one that prompted this audit: Local AI Hub has a **partial, evidence-grounded project/business knowledge workflow**, but the V4 specification does not claim complete automatic understanding or generation of a project's business logic. It expressly leaves broad semantic business-process/invariant extraction, richer synthesis/chat/graph, and practical cross-clone acceptance open. Existing candidate extraction and declared graphs must not be presented as complete automatic business-logic generation.

## Confidence labels

- **OPEN / PARTIAL:** a maintained plan or specification explicitly leaves work open, or code/workflow implements only a stated slice.
- **FAIL-CLOSED BY DESIGN:** behavior safely refuses work when prerequisites or evidence are missing. This is a security/quality property, but it means the user journey is unavailable until prerequisites are met.
- **COMPROMISE / BOUNDARY:** a deliberate limit (for example, static literals only, local-only state, or no dynamic execution) that narrows product capability.
- **NOT VERIFIED:** no current, exact-candidate evidence was found for the stated runtime/platform/model/workflow.
- **STALE / CONFLICTING:** documentary checkpoint or plan counts disagree with later evidence or observed source revision.

## What was inspected

- Local Git metadata and the current worktree were read without changing existing files. The checkout is `master` at the `HEAD` above and is already dirty; existing plan JSON, source, desktop, docs and other user changes were preserved.
- The tracked `docs/` inventory contains **393 files**: 40 files under `docs/superpowers/specs/`, 28 under `docs/superpowers/plans/`, 6 under `docs/audits/`, 1 under `docs/handoffs/`, and 288 other docs/fixtures/assets. The specs/plans/audits/handoffs and named top-level audit/completion/handoff documents were indexed and checked for open checkboxes and status terms. This includes historical/archived records; a marker is not automatically a current defect.
- Read and compared the current completion roadmap, remaining-work handoff, the PR #9 V4 specification and practical acceptance, the V4 implementation plan, completion steering, and the Dec 1 and Dec 2 audit records. Older audit rounds and dated handoffs were treated as historical inputs, not current acceptance.
- Queried the full GitHub PR list (all **29** records, #1–#29) and checked title/state; examined descriptions and acceptance claims for #9–#29. The review did not re-review every changed line of every historical PR commit.
- Used the existing unified plan `plan_e2840d6c5f47` as the planning authority identified by the repo docs. Existing plans/tasks and their JSON files were not edited by this audit.
- No tests, builds, installs, live client operations, migrations, or model/GPU workloads were run for this documentation-only audit.

## Findings

## Implementation tracker

This table follows the audit findings without replacing their evidence or the canonical Hub plan. **Unchecked means open**; only mark a row complete after its current source change and requirement-sized verification are recorded in the owning plan/task. Current plan state was re-read on 2026-12-16: `plan_e2840d6c5f47` is active with seven tasks in progress; `task_audits` remains in verification. Its latest checkpoint says candidate `f6b4216139bc665523595fa8597ad48c3bf36e64` still has Documentation run `49050709465` in progress and CI run `49050709420` pending, and instructs keeping host/Laya/runtime/installed GUI unverified until candidate-bound evidence arrives.

| Finding | Work status | Owning plan area | Closure evidence |
| --- | --- | --- | --- |
| F1 Business intelligence | [ ] In progress — source-cited drafts, declared requirements, graph and record history are accessible through Knowledge. Process publication reuses extracted cards per batch and rechecks source freshness. Focused suites passed 130 and 116 tests. | `task_pr9_complete` / project intelligence; `task_audits` | Independently reviewed semantic precision/recall and installed arbitrary-project acceptance |
| F2 Canonical state/migration | [ ] In progress — disposable installed wheel passed 96 migration, clone and projection tests on an unchanged candidate. Service upgrade/rollback and independent authenticated-human acceptance remain open. | `task_runtime`, project intelligence | Installed update/restart, rollback/fault injection, authenticated-principal acceptance |
| F3 VEE/GCI proof | [ ] In progress — 194 focused VEE/GCI/host-stop tests pass on the current checkout (2 platform-specific skips); exact-tree host receipts, semantic-defect recall, and live authorization/replay acceptance remain open. | `task_audits`, GCI, VEE | Exact-tree receipts, host handoff and bounded semantic coverage |
| F4 Profile/model qualification | [ ] In progress — warm-route admission now includes cold-load overhead in the latency budget. 106 capability-matrix tests pass. Live model/device qualification remains open. | `task_runtime`, model/profile plans | Exact candidate CI plus real qualified model/device evidence |
| F5 Laya/provider learning | [ ] In progress — Ollama inventory confirms local models, including `mimo-v2.6:9b-q4_K_M` and `qwen3.5:9b-q4_K_M`; the Hub brief still reports `active_model=null`. Installed weights do not prove a qualified route. Shared singleflight contract passes 13 tests; model-review response requires source verification and gives no quality verdict. Live provider/runtime, reviewed labels, paired evaluation, measured idle unload and promotion remain open. | `task_laya` | Live provider/runtime, reviewed labels and paired evaluation |
| F6 Native desktop/diagnostics | [ ] In progress — metadata-only aliases are stale at zero progress; empty projects remain distinct. Models distinguishes unknown from zero and respects complete-list fallback. Focused status and native metric tests passed. | `task_host`, `task_runtime` | Installed accessibility, platform and telemetry-source acceptance |
| F7 Installer/recovery | [ ] Open | `task_ops_release` | Current package, migration, rollback and installed-upgrade evidence |
| F8 GCI economics/orchestration | [ ] Open | GCI plans, `task_ops_release` | Reconciled owner gates, exact-tree safety and authorized matched measurements |
| F9 Encrypted support export | [ ] In progress — offline verification and isolated import implemented, with bounded archive validation and identity-safe cleanup; live download and bound-session privacy review remain open. | Encrypted diagnostics plan | Download/import/redaction/privacy and bound-session receipts |
| F10 Plan/audit reconciliation | [ ] In progress — inventory covers 45 plans, 202 tasks and 23 source-task links. V4 E01–E18 map to concrete tests and remaining acceptance; the map regression passed. Requirement-level acceptance remains open. | `task_inventory`, `task_audits` | Supported-API reconciled plan/task inventory and working boards |
| F11 Current-head evidence | [ ] In progress — focused knowledge and migration checks passed on an unchanged captured snapshot, with checkout identity recorded. Subsequent plan and documentation edits change that identity. Hosted CI and installed runtime evidence remain open. | `task_audits`, release task | Candidate-bound CI, source/tree and installed runtime evidence for current candidate |
| F12 Generated/legacy/package parity | [ ] In progress — generated surface checks passed; the disposable wheel launched all five console wrappers and passed 96 migration/clone tests on an unchanged candidate. Full dynamic reachability, migration origins, historical references and external host contracts remain open. | `task_canonical_cleanup` | Complete current generated/package/entrypoint audit and focused regression evidence |

### F1 — Project/business intelligence does not yet meet “generate any project's business logic”

**Source quality regression matrix.** Curated Python, SQL, Markdown and
TypeScript cases cover positive and negative source observations. Adjacent
complete Markdown requirements now retain separate source lines; wrapped
sentences remain intact. The matrix is included in the knowledge candidate
check. Focused source suites passed 78 tests, followed by 19 tests covering
the final matrix, document and candidate-check changes. This is developer
regression evidence, not independent semantic evaluation.

**Declared requirements in the overview.** The broad business overview omitted
requirements already present in the paginated business record view. Both
now use the same record kinds and include declared requirements. The new
regression reproduced the omission before the fix. Record-page, projection
and knowledge suites passed 116 tests. Installed acceptance remains open.

**Process publication efficiency.** Source process cards are extracted once
per publication batch instead of once per card. Each candidate still checks
the current source digest and publication authorization. The regression
changes the source after extraction and confirms no cards are published.
Discovery, sequence and guard suites passed 130 tests. Live arbitrary-project
generation and independently reviewed semantic quality remain unverified.

**Graph history follow-up.** `graph-history:` now reconstructs validated declared
graphs from local Git snapshots, including removed relations and deleted roots.
First-parent pages expose a continuation cursor and observed HEAD. The focused
history test covers branch selection, deletion and pagination. The repository
knowledge suite passed 68 tests before pagination; the focused test passed
afterward. Historical source behavior and live generated-project acceptance remain open.
The native Knowledge graph view now opens history and renders nodes, relations
and older pages in Czech and English. The focused desktop test passed 1/1 after
the final change. Installed UI acceptance remains open.
Ordinary Knowledge record cards also open the declared graph and local record
history. The focused bilingual card-rendering test passed 1/1 on this checkout.

**Independent source scope.** Business acceptance extraction now requires an
independently selected source-file bundle. The blind packet includes uncited
files, and cited digests and line quotes must match the supplied contents.
Claim details are preserved for mapping review. The offline extractor can read
explicitly selected source paths within an absolute root, preserving bytes and
rejecting oversized or out-of-root files. The acceptance and evaluation tests
passed 12/12, including the CLI path. Source selection independence and actual reviewer labels
still require operator evidence. No semantic quality verdict follows from tests.

**Lookup-table follow-up.** Python source observations now recognize direct
lookups in nearby literal dictionaries, including local tables and module
constants. The quote includes the declaration and lookup. Small tables also
show their literal entries in the readable observation. Shadowed, rebound
and visibly mutated module tables are excluded. The scan version is 20.
The query regression includes a watched project changing from a refund
condition to a rate table and retrieving its citation. Query, preprocessing
and critic benchmark suites passed 219 tests.
Dynamic tables and broader semantic interpretation remain unverified.

**Lookup mutation follow-up.** Module tables are excluded when assigned to an
alias, returned, passed to a call or used as a default argument, since each
can expose them to mutation. Direct writes and dictionary unpack aliases are
also excluded. Scan version 23 requeues affected inventories. The business
query suite passed 35 tests. Static analysis cannot resolve every reflective
or interprocedural mutation.

**Match-flow follow-up.** Simple Python `match` functions whose cases end
with a direct return now expose a cited branching process fragment. Each case
can include up to three preceding assignments or expression statements.
Patterns, guards, actions and returns form ordered paths. Scan version 21
requeues older inventories. A 16-step cap keeps wide flows bounded, and scan
version 27 requeues inventories from earlier versions. Match functions
without an unguarded catch-all show an explicit unmatched-input terminal path.
Guarded wildcards remain partial because their condition can fail. The
project-query regression verifies a source-derived multi-step flow in cited
overview evidence. The serial query suite passed 37 tests in 14.22 seconds.
Dynamic control flow and semantic completeness remain open.

**Boolean decision follow-up.** Source scanning now records both explicit
boolean return branches of a simple Python decision, including an immediate
fallthrough return. The observation cites the complete decision and leaves
domain interpretation for review. Scan version 18 requeues older inventories.
The project-query regression changed a refund function and verified the new
rule and both return branches through the overview. The query suite passed
32 tests and the source/record suites passed 71. Broader semantic coverage
and independent real-project quality remain open.

**Parsed switch and Rust match process follow-up.** JavaScript, TypeScript,
C#, Java, Go, C++ and PHP switch decisions plus Rust match expressions carry
bounded process graphs into project evidence, including unmatched-input
paths when there is no catch-all. Graphs are emitted only when every parsed
case has a direct returned result, so fallthrough and non-returning cases do
not look complete. Grouped switch labels suppress graph creation until every
input label has a represented edge. Guarded Rust wildcards keep an unmatched
path. Unit-valued arms remain explicit result steps. Version 33 requeues older
inventories. The Rust match, cross-language switch and project-query suites
passed 61 tests. Broader parsed-language flow shapes and live installed
behavior remain open.

**Numeric grounding follow-up.** Generated summaries and claims now reject
explicit numeric literals absent from the cited excerpts. Project prompt
version 29 queues older drafts for regeneration. The query projection suite
passed 32 tests, including a refund threshold changed from 10 to 45 days.
This conservative check does not establish semantic equivalence or validate
numbers expressed in words. Real-project quality evaluation remains open.

**Literal return branches.** Python process extraction now records direct
literal and named returns in explicit branches and a terminating `if` followed
by a final return. Nonterminating branches are excluded from this transformation.
Source scan version 36 requests reanalysis of older project cards. A disposable
project test verifies source citation, publication, graph validation and business
overview projection. The combined focused run passed 75 tests. Installed
arbitrary-project behavior and independent semantic quality remain unverified.
The final scoped regression passed 103 tests with matching before/after SHA-256
`258636e3f69efd2b371bf33f7cfbd05dc5daeb19e714a937314be7063f4c863a`.
This covers the three changed Python modules and six focused test files only.
The removed-symbol test also uses a real disposable code index.
A disposable publication using the actual `change_task_context.py` source
also produced one validated process and one overview process. This sample
does not establish coverage for the whole repository or another project.

**Conditional expressions and calculations.** Python process extraction now
records bounded conditional return expressions, including nested expressions,
and simple local assignments before or within branches. Source scan version 37
requests reanalysis of older cards. A disposable project exercises publication
and business overview projection. The focused run passed 65 tests with scoped
SHA-256 `7737f113872631f7e3889fbbd25a5dcc2648a11391d621f314ccd3f6086aacdb`
unchanged before and after. Installed arbitrary-project behavior and independent
semantic quality remain unverified.

**JavaScript and TypeScript conditional returns.** Source-backed process graphs
now include bounded ternary returns in named functions, methods and assigned
arrow functions, including nested expressions. Parsing rejects malformed input
and verifies the source digest. Scan version 38 requests reanalysis of older
cards. Disposable project publication and overview projection are covered.
The focused regression passed 303 tests with scoped SHA-256
`654c0ad70beaa042ccd849e623363b0672961346c109ec0e9da8f200b942038a`
stable before and after. The test expectation for the current file-card prompt
identity was updated to v13. Other languages and general control flow remain
partially covered. Independent semantic and installed-runtime acceptance remain
unverified. Hub diff review transport failed without a terminal receipt.

**Explicit JavaScript and TypeScript branches.** Source-backed process graphs
now cover bounded `if`/ `else if`/ `else` return paths and early returns
followed by a fallback return. Nested ternaries remain supported. Incomplete,
unsupported and unreachable paths are omitted. Scan version 39 requests
reanalysis. Disposable publication and overview projection are tested.
The focused regression passed 310 tests with scoped SHA-256
`8ae40f03cb3ccb290befd7a23b5c82990021f1de096c8f73e4ce85f8646f3321`
stable before and after. General control flow and installed arbitrary-project
semantic quality remain unverified.

**Classification:** OPEN / PARTIAL / COMPROMISE
**Impact:** High — user-facing capability can be mistaken for automatic business-logic discovery when the implemented slice is narrower.

PR #9 and the V4 specification describe a Git-first, evidence-bound knowledge workflow: declared knowledge, source-backed candidates, process-flow/topology declarations, queries and impact views, reviews, and bounded business context. They also explicitly say broad semantic business-process/invariant extraction, richer KB answer synthesis/chat/complete graph history, and complete business test relationships remain open. The practical acceptance document says it does not claim completion of the broader V4 backlog. The V4 plan still has all four task groups unchecked in its tracked copy; the Hub plan inventory separately records the project-intelligence task as in progress.

The product therefore supports a **partial business-knowledge workflow**, not a proven end-to-end generator that reads an arbitrary project and produces a complete, trustworthy business-logic model. Manual declarations, reviewed records, static evidence limits, and fail-closed behavior are part of the current contract. A knowledge browser/UI or a query route alone does not close the extraction, correctness, provenance, update, and acceptance gaps.

**Evidence:** [V4 specification](superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md), [V4 implementation plan](superpowers/plans/2026-11-25-git-first-unified-project-intelligence-v4.md), [PR #9 practical acceptance](superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md), [PR #9](https://github.com/Harfusha/local-ai-hub/pull/9), [PR #9 focused audit](PR9_V4_END_TO_END_AUDIT_2026-12-16.md).

**Incremental closure:**

- [x] Business overview reads the project draft directly from the bounded
  read-only preprocessing store. It no longer loads unrelated file/module
  context cards. A regression reads a genuinely stored draft, verifies source
  freshness, and rejects oversized project cards. Six focused tests passed.
  The API now distinguishes missing cards, invalid or oversized cards and
  unavailable storage. Desktop shows a corresponding recovery message.

- [x] When project synthesis has no claims or is deferred, source-backed
  rule and process candidates remain available through the business overview.
  They retain citation IDs and pending/error state, and the desktop labels
  them for domain review. Model drafts replace these candidates when available.
  Project prompt version 5 queues older cards for refresh. Preprocessing and
  query tests passed 108, and the focused desktop candidate display test passed.

- [x] Desktop Knowledge queries now use the live query API. The previous
  offline CLI path omitted preprocessing drafts and source-checked answers.
  The desktop operator contract enforces the API's 1–8 limit. Bridge,
  operator catalog and query projection suites passed 460 tests.
  A loopback HTTP regression also exercises the desktop dispatcher through
  the real Hub route with a fixture draft and verifies stale-source removal.
  The model output in that test is supplied by the fixture.

- [x] Desktop Knowledge now defaults to and enforces the API's 1–8 query
  result limit. The previous default of 100 also affected the business-logic
  shortcut and exceeded the server contract. Desktop Knowledge passed 48
  tests, including the shortcut's submitted fields.

- [x] Knowledge now offers a direct **Project business logic** action.
  An authorized overview can display a source-checked preprocessing draft
  before a declarations store exists. Missing stores remain explicitly
  incomplete, and malformed manifests still fail closed. The desktop explains
  when no draft exists. Knowledge desktop tests passed 47 plus the new
  no-draft check, and query/repository tests passed 59. Live generation and
  domain accuracy remain unverified.

- [x] Stale business-evidence candidates now have a bounded source recheck
  budget. Coverage reports when this limit prevents further checks, and
  retains the truncation warning. A regression covers 100 stale candidates
  with a 64-check limit. Native Knowledge distinguishes this limit in Czech
  and English. Preprocessing and query suites passed 105 tests; four focused
  desktop business-logic tests passed.

- [x] GPU deferral now persists source observations and a pending-synthesis
  marker even when navigation generation is unavailable. Inventory requeues
  synthesis when admission returns. Context cache identity includes the project
  card update time, so later synthesis replaces the pending view. The focused
  integration test passed; desktop Knowledge passed 42. A broader Python run
  had one Windows `MemoryError` importing NumPy, and its isolated rerun passed.
- [x] The scheduler now wakes due pending synthesis even with a healthy file
  watcher, which otherwise skips periodic inventory. The regression exercises
  blocked and available GPU admission through the actual scheduler selection.

- [x] Project evidence inventory now includes bounded Python guard observations
  from deterministic file cards. The desktop displays them with source citations
  and an incomplete/unverified warning. Prompt version 4 queues older project
  cards for refresh. Focused Python suites passed 103 tests and desktop Knowledge
  passed 42. Domain interpretation and real model synthesis remain unverified.

- [x] Authorized shared projects can publish bounded Python function-entry guard
  observations without a model. Each candidate states the exact condition and
  exception, cites the current source, and requests human domain review. This
  provides code observations, with business meaning still unverified. The focused
  preprocessing, query and candidate suites passed 105 tests.

- [x] Query projection retains independently supported claims when other source
  citations become stale. Claims requiring any stale citation are hidden, and
  the desktop warns about partial evidence. The focused Python suites passed
  100 tests and desktop Knowledge tests passed 42. Model quality remains open.
- [x] The business overview interleaves domain groups and prefers reviewed
  records within each group. A focused regression covers process-heavy catalogs.
  The combined query suite had one Git-context failure; its isolated rerun passed.
- [x] Exact `history: kind/record_id` queries expose bounded local Git commit
  metadata and working-tree divergence in MCP/HTTP and desktop. No historical
  content or rationale is inferred. Focused history/query tests and 42 desktop
  Knowledge tests passed. The combined knowledge/candidate/query suites passed
  57 tests on rerun. Cross-branch and rename history remain outside this slice.
- [x] A business-logic scoring CLI now computes precision, recall and no-match
  counts from independently reviewed one-to-one mappings, separated by language.
  Unreviewed cases stay unscored. Scorer and MCP history regressions passed.
  No independently reviewed real-project dataset or model qualification is proven.

- [x] Source-quoted rule candidates, loaded-project overview, exact-record review, incomplete-catalog warning, and broad English/Czech overview retrieval are implemented and covered by focused regressions.
- [x] Project-card preprocessing now generates and stores a separate business-logic draft from current file-card evidence; each retained claim must cite supplied evidence IDs, output remains `llm_draft`, and completeness stays false.
- [x] Before persistence, preprocessing rechecks the card/module revision and revalidates exact source evidence IDs; changed inputs leave the project card uncommitted for a later pass.
- [x] The bounded project evidence inventory samples paths across the sorted project path range before taking second claims from a file, preventing the alphabetical prefix from consuming the full evidence budget.
- [x] Coverage reports `truncated=true` only when unique candidates remain unexamined because of the evidence cap or per-file bound; stale source quotes no longer look like output truncation.
- [x] Project generation now builds bounded, valid JSON with source evidence before optional navigation context. Claims are checked against the IDs actually supplied to the model. Oversized context no longer cuts off evidence or JSON mid-string. Regression suite passed 89 tests. The independent model review exceeded its deadline without producing a review.
- [x] Existing project cards with an older prompt version are queued for project synthesis during inventory recheck. Explicit transient backend failures defer the step instead of permanently caching an error card. Unknown outcomes are not retried by this path.
- [x] When deterministic navigation is available, project generation uses a dedicated business logic output schema and a separate 1,400 token default budget. The deterministic navigation remains intact. Prompt version 3 queues older cards for regeneration. A scoped indexed review was queued, so its result is not yet evidence.
- [x] The preprocessing, query projection and inventory identity suites passed 97 tests on the final run. An earlier run had one business-context publication failure; its isolated rerun and the full rerun passed. The intermittent failure remains unexplained.
- [x] Broad `knowledge_query` requests can include the current preprocessing draft, after source quote freshness revalidation; Native Knowledge search displays its AI-draft label, summary, claims, exact file/line citations, and source-file coverage in English and Czech.
- [x] Each cited process/rule draft can seed an interpretation-layer knowledge record; the user can correct it and review portable evidence locators through the existing preview/save workflow. Generated claims are not saved automatically.
- [x] Code-assist test generation, including generation from Git diffs, can include bounded fresh project drafts with complete source citations. Diff requests now retain the project root; regression failed before the fix and the focused code-assist/delivery tests passed 6 cases. Broader context integration passed 21 cases on the current dirty checkout.
- [ ] Project-wide semantic precision/recall, representative real-project coverage, complete graph/history, bilingual model quality, and V4 multi-clone/worktree/security acceptance remain open.

**Implementation checkpoint (2026-12-16):** File-card preprocessing now asks for domain-neutral, explicit `business_rules` with exact source quotes. Each distinct matched rule becomes its own `business_rule` interpretation record, so review and source evidence remain independently addressable. Grounding and schema validation retain only rule claims with source evidence. The publisher verifies source digest and quote locations, respects repository authorization/shared-manifest checks, and preserves human-edited or reviewed records. Task context includes only matching-source business-rule interpretations that intersect changed paths; unrelated and stale rules are omitted. The native Knowledge page now adds a collapsible project overview from loaded process, rule, entity, feature, and integration records, preserving each record's source display and marking an incomplete catalog. Declared process flows include their entry step, transitions and conditions. **Review this declaration** opens the exact source record in the existing editor. MCP/Desktop `knowledge_query` recognizes broad English and Czech business-logic overview requests and returns these groups with `query_mode=business_logic_overview`; MCP defaults such requests to its maximum eight records, while catalog completeness and result truncation remain explicit and answer status remains `declarations_only`. `docs/DESKTOP.md` and `docs/MCP_AND_AGENTS.md` document browse and query use. Focused regressions confirm source edits change generated records to `stale` freshness. Verification: `tests/test_preprocessing_enrichment.py` — **80 passed**, including preprocessing-to-knowledge/context/stale-source/Git-clone integration using a stubbed model response; `tests/test_repo_knowledge_business_generation.py` + `tests/test_repo_knowledge_discovery.py` — **12 passed**, including non-commerce rules in Rust, C#, and TypeScript source fixtures; `tests/test_repo_knowledge.py` — **47 passed** on current checkout; `tests/test_mcp_execution_budget_contract.py::test_business_logic_overview_query_uses_wide_default_but_keeps_explicit_limit` — **1 passed**; selected prompt/qualification regressions — **5 passed**; native desktop `views::knowledge::tests` — **41 passed**, including overview filtering, declared-flow display, exact-record review navigation, Czech/English rendering, incomplete-catalog warning, and exclusion from search-result views; `python tools/check_docs.py` — **132 maintained Markdown files checked, 0 errors** after the query documentation update. These prove pipeline/UI wiring and bounded fixtures, not model quality or arbitrary-project coverage. The overview and MCP query summarize loaded declarations; they are not semantic answer synthesis, a complete model, or runtime proof. Ruff was unavailable (`No module named ruff`); targeted `rustfmt --check` reported pre-existing formatting differences across the large view file, so it was not applied wholesale. Broader model qualification, model quality, language/framework coverage, synthesis/chat/diagram/history and V4 multi-clone/worktree/security acceptance remain unverified or incomplete; F1 stays open.

**Incremental implementation checkpoint (2026-12-16, current dirty checkout):** Project-card preprocessing derives a bounded evidence inventory from current file cards, discards private or stale/unmatched quotes, and asks the configured background model for summary/process/rule drafts that cite those evidence IDs. It stores only claims with known IDs, labels the result `llm_draft`/`generated_draft`, and leaves coverage incomplete. Before storing, it rechecks the input card/module revision and revalidates current source evidence IDs; changed inputs make that pass return without committing a stale project card. Broad knowledge queries can append the draft after rechecking every cited source quote; stale/unavailable citations suppress generated claims. Native Knowledge search renders the draft, exact file/line citations, coverage, and the incomplete/unverified label in English/Czech. Documentation describes this optional output. Verification: `python -m pytest -q -n 0 tests/test_preprocessing_enrichment.py tests/test_business_logic_query_projection.py` — **87 passed**; `python -m pytest -q -n 0 tests/test_mcp_execution_budget_contract.py::test_business_logic_overview_query_uses_wide_default_but_keeps_explicit_limit` — **1 passed**, including projection of `business_logic_draft`; `cargo test --manifest-path desktop/Cargo.toml views::knowledge::tests` — **42 passed**, including the claim-to-review flow; `python tools/check_docs.py` — **132 maintained Markdown files, 0 errors**; `git diff --check` — passed with existing LF-to-CRLF notices. The initial default xdist run exhausted Windows resources during collection; one serial run had a non-reproducible scheduler eligibility failure, and both its isolated rerun and the final full serial module passed. F1 remains open: the desktop now seeds an interpretation record from cited process/rule claims and routes it through the human edit/preview/save workflow without auto-saving. Hub readiness was online, but the active `qwen2.5-coder:3b` model is not yet qualified for business-logic precision/recall. Representative real-project precision/recall and bilingual model-quality qualification, full graph/history, language/framework coverage and V4 multi-clone/worktree/security acceptance remain unverified. The independent `local_ai_task(action="review")` request expired after 120 seconds before any model call (`terminal=true`, `retryable=false`); no semantic reviewer receipt was produced, and it was not retried. These dirty-tree focused checks do not establish candidate-wide CI or installed-runtime acceptance.

**Model-quality probe (2026-12-16):** `local_ai_task(action="assist")` accepts only configured fast/general models, so the installed high-profile preprocessing model `qwen2.5-coder-prep-v4:3b` is not a valid candidate for that distinct assist route; its `503`/`operation_not_started` result is not evidence that project-card preprocessing cannot invoke its model. A direct localhost Ollama diagnostic for that preprocessing model returned an empty string (`done=true`, `eval_count=1`), even for a one-word `OK` prompt, so that local diagnostic did not qualify it. A bounded assist extraction using the active fast model `qwen2.5-coder:3b` exceeded the worker's monotonic deadline (`terminal=true`, `retryable=false`); it was not retried. No predictions were available to score. Model precision/recall and real-project quality therefore remain **NOT VERIFIED**; model installation or route configuration alone does not qualify business-logic extraction.

**Live preprocessing snapshot (2026-12-16):** `local_ai_repo(action="preprocess_status")` for this checkout reported 2,199 files, 1,780 file cards, 1,753 pending file-card enrichments, zero failed enrichments, and project phase `rag` waiting with `GPU admission is unavailable`. `local_ai_status` separately reported GPU admission available and `gpu_reservation_status` reported no active reservation. These signals do not prove a contradiction: the source scheduler also blocks background work while foreground inference is active or within its idle grace. A broad live `knowledge_query` for the same project returned `answer_status=declarations_only`, `complete=true`, and zero records or evidence IDs. No live project-card generation result was available in this snapshot. Real preprocessing completion remains **NOT VERIFIED**; do not treat an idle/admission summary or the static inventory as generation evidence.

**Incremental implementation checkpoint (2026-12-16):** The evidence cap previously walked file paths alphabetically and could spend the full allowance on one early file. It now takes first-round candidates from evenly spaced paths, then cycles to later claims; every included candidate still requires current card identity, matching source digest, and exact quote location. Coverage now measures truncation against unique candidates actually considered, not against valid citations, so a stale quote is rejected without falsely setting `truncated=true`. Regression fixtures use ten paths with cap three and a stale-source case. Verification: `python -m pytest -q -n 0 tests/test_preprocessing_enrichment.py tests/test_business_logic_query_projection.py` — **88 passed**. These checks cover source-evidence selection and query projection on the dirty checkout; they do not qualify model precision/recall, arbitrary-project coverage, candidate-wide CI, or installed runtime. F1 remains open.

**Guard coverage follow-up:** Python source observations now also capture explicit
function-entry guards returning `False` or `None`. They retain exact source
quotes and digest checks and remain unreviewed interpretations. The focused
business-generation, preprocessing and query suites passed 107 tests. This
does not establish semantic accuracy or arbitrary-project coverage.

Function-entry `assert` conditions are now also captured with exact source quotes.
The observation explicitly notes that assertions may be disabled. Digest drift
still suppresses the result. The focused guard, preprocessing and query suites
passed 102 tests.

JavaScript, TypeScript, Java and C# entry guards now use the existing supervised
Tree-sitter parser. Explicit throws and false/null/undefined returns become
source-cited review candidates. Syntax errors or unavailable grammars yield no
observations. Project inventory samples at most 64 parsed-language paths and reports
when this scan is truncated. The focused guard, preprocessing and query
tests passed 108. A prior parser/worker run passed 148 before Java/C# support.
The indexed security audit returned an unknown transport outcome
(`req_94e141ae0e8f`); no security result was inferred or retried.
Framework semantics and model quality remain unverified.
Native Knowledge now displays parsed-language guard observations as well as
Python observations. A guard can open the same source-bound interpretation
editor used for generated claims, with the existing unsaved-work protections.
Desktop Knowledge passed 43 tests, including Czech/English review interaction
for both guard observations and generated claims.
The desktop also displays warnings when the parsed-source sample or evidence
candidate limit is reached. The same 43-test suite covers both localized warnings.
A separate regression verifies that a 70-file input samples 64 paths across
the range and reports the scan limit.

**Test mapping follow-up:** Change-context test candidates now include bounded
static references for explicit Python imports and calls to changed symbols.
Each reference carries the test file digest, test symbol and call line. Shadowed
local imports are excluded. The mapping remains advisory and does not establish
business-rule coverage or a successful test run. The focused change-context and
projection suites passed 46 tests.

**Rule/test navigation follow-up:** Knowledge queries now connect selected
source-bound Python rules to indexed test candidates when the test directly
calls the enclosing source function. The desktop displays test paths and call
lines in Czech and English. Source digest drift suppresses the connection.
The bounded lookup covers Python functions, class methods and direct imports;
dynamic dispatch, instance method resolution and indirect calls remain open.
The lookup does not establish semantic coverage or execution. Focused Python suites
passed 81 tests and desktop Knowledge passed 43 tests.

Class-method follow-up adds source class methods, imported class aliases and
test class methods to the static lookup. The focused change-context and rule
query regressions passed 28 tests.

Direct Python instance calls now link to indexed class methods when a single
top-level assignment constructs an explicitly imported class. Reassigned,
modified, shadowed, fixture-provided and global instances remain unresolved.
These links are static candidates and do not establish execution or coverage.
The focused reference, business query and change-context suites passed 88 tests.
The source and new regression test retained SHA-256
`0730b8a3dda9eeebd206a30f03225e812e26d77d83316a9b4090c0acaace3743` and
`656b3e4cb7085f9888f30f39381834310e92c4f53803fdefb79df5d8aab68fd2`
throughout the run.

**Declared graph and history follow-up:** Exact `graph: kind/id` queries now
traverse typed relations in both directions, with depth, node and edge limits,
cycle handling and revision-pin status. Selected records receive source checks
and dependency freshness is recomputed within the selected graph. Missing or
unselected dependencies remain unknown. MCP preserves graph and history fields;
desktop displays graph relations and limits in Czech and English. Local history
follows Git's 50% similarity rename detection within HEAD ancestry. Other
branches, undetected renames and historical contents remain outside this view.
The focused graph/history/repository/MCP suite passed 137 tests and desktop
Knowledge passed 44. Semantic graph completeness remains unverified.
History can also explicitly select a local branch with `@branch`, including
records absent from the current checkout. The UI identifies differing revisions.
The branch-only and invalid-ref regressions passed. Remote refs and undetected
renames remain outside the history contract.

Record comparisons now validate historical records and compare each commit
against its own first parent at the current path. The view shows changes to
titles, statements, layers, provenance, source locators and relations, with
bounded additions and removals. Missing baselines, renamed prior paths and
privacy-rejected records remain unavailable. Raw Git contents and commit
messages are excluded. Focused Python checks passed 139 tests and desktop
Knowledge passed 45 tests. Semantic history across renames and complete
business-model acceptance remain open.

The knowledge query now returns an extractive source-backed answer for normal
and overview searches. It includes checked source locators, declaration layers
and revisions, excludes incomplete or stale checks, and flags conflicting
explicit claims within the selection. MCP and desktop expose the projection.
Focused Python checks passed 139 tests and desktop Knowledge passed 46.
Selection conflicts outside the returned records, semantic synthesis and
runtime behavior remain unverified.

Python source inventory also identifies explicit literal state/status/phase
assignments under equality conditions. Each observation cites the exact source
and requires domain review. Changed source digests and mismatched assignment
targets are excluded. The focused preprocessing and answer suites passed
104 tests. This covers the supported syntax, and broader workflow extraction
remains open.

**On-demand refresh checkpoint:** Knowledge → Search options → Index tools
can queue business-logic synthesis for the selected registered project using
existing cards. The request preserves the current card and index, checks project
ownership and pause state, and uses the existing background admission path.
MCP exposes `preprocess_business_logic_refresh` under the same mutation
contract. Focused Python suites passed 109 and 457 tests, and desktop Knowledge
passed 102 tests. Queue acceptance does not prove synthesis completion or
model quality. Live installation and DRD-OS results remain unverified.

**Source browsing checkpoint:** The business overview now opens a file-by-file
source browser, including files outside the sampled project summary. Each page
revalidates card identity and source quotes, and exposes the next file when
available. MCP/HTTP callers can query `business logic source page N` using
zero-based N. Pages reflect the current index and may change during indexing.
Files without current evidence remain visible as such. This exposes indexed
source candidates, with semantic interpretation of unindexed code still open.
The focused Python suites passed 110 tests and desktop Knowledge passed 102.

**Background source synthesis checkpoint:** Project prompt version 6 queues
bounded synthesis of each indexed file with current business evidence after
the overview. Results are source-bound, cached by input digest, and available
in the source browser. Multi-batch progress survives preemption and restart.
Changed sources reject publication. A failed or uncertain backend stops the
scan with a partial status for explicit refresh. Disabled synthesis is honored.
The desktop shows processing and failure counts. Focused preprocessing,
query and scheduler suites passed 162 tests and desktop Knowledge passed 103.
These tests use simulated model responses. Real model quality, unindexed
sources and installed DRD-OS acceptance remain unverified.

**Generated draft search:** Knowledge can search source-bound generated drafts
across files using `business logic search <terms>`. A local term index limits
candidate retrieval and matching files are revalidated before returning claims.
The response reports stale candidates, truncation and scan status. Uncited
evidence and per-file evidence limits leave scan coverage partial.

**Claim-page continuation checkpoint (2026-12-19):** The project business-logic
overview now pages claims by offset across rules, processes, entities, and
relationships. Each page carries only the evidence referenced by its displayed
claims, a SHA-256 revision of the source-verified draft, and explicit previous
and next queries. A changed draft or out-of-range cursor stops traversal and
offers a fresh overview; a claim that cannot fit with its citations is marked
incomplete instead of being displayed without sources or skipped silently.
Native Knowledge renders page counts, citations, navigation, stale-cursor
restarts, and overlarge-claim warnings in English and Czech. Verification on
this dirty checkout: `python -m pytest -q -n 0
tests/test_business_logic_query_projection.py` — **16 passed**, including a
1,800-token MCP envelope fixture retaining the full claim and citation;
`cargo test --manifest-path desktop/Cargo.toml business_logic_draft -j 1` —
**2 passed**; `python -m tools/candidate_check --check knowledge` — passed for
the exact local candidate with zero paths changing during the check. The
candidate check is focused local evidence, not candidate-wide CI or installed-
runtime acceptance. Real arbitrary-project generation remains unverified; F1
and V4 remain open.

**Ordinary task-context integration checkpoint (2026-12-19):** The adaptive
repository context now searches up to four current, source-rechecked generated
draft matches using at most eight terms selected from the task query. It passes
the matches through the privacy/citation validator, then appends only complete
claims with their relative source path, line range, and full source digest when
the entire block fits the existing context-token budget. The model context
labels these as unverified AI drafts and instructs the agent to inspect each
source before relying on it. Solve/delegate results report inclusion and
omission status. Focused Python checks: `tests/test_knowledge_private_chat.py`,
`tests/test_pipeline.py`, `tests/test_context_pack_quality_e2e.py`, and
`tests/test_context_pack_budget_e2e.py` — **21 passed**. Bounded cited drafts
now also feed code-assist test generation; the prompt labels them unverified,
keeps source code authoritative, omits claims whose full citations exceed the
640-token addition budget, and returns inclusion metadata. Focused integration
coverage passed **21 tests** on the current dirty checkout. Candidate-bound
validation, live project generation, and model-quality evaluation remain open.
The live preprocessing status for this
checkout currently reports `error/paused`, a project-generation outcome that
is unknown, 3,583 pending file-card enrichments, and no active model; generation
was not resumed.

**Diff-based test generation follow-up (2026-12-19):** The standard code-assist
test-generation path included fresh, cited project drafts, but the diff-based
entrypoint omitted the project root when calling the shared generator. A
regression test reproduced the omission. The diff path now passes its root, so
the same bounded search, citation recheck, unverified-draft labeling, token
limit, and inclusion metadata apply to generated test prompts. Verification:
the new regression failed before the fix (`searched == []`) and then passed;
the related code-assist and delivery tests passed **6 tests**. This closes the
diff-path wiring gap only; candidate-wide validation, live project generation,
and model-quality evaluation remain open.

**Writer latency and source freshness follow-up (2026-12-19):** The per-file
business-logic page persistence callback re-read and parsed source evidence
inside the single-writer SQLite transaction. A regression reproduced this by
asserting evidence collection stays outside the writer callback. Source and
card evidence are now revalidated before writing; the writer callback checks
that the indexed path, content hash, card key, card JSON, model, and project
revision still match. The existing source-change-during-generation path also
remains covered. `python -m pytest -q -o addopts=
tests/test_preprocessing_enrichment.py tests/test_business_logic_query_projection.py`
passed **181 tests**. F1 remains open: Hub readiness had no active model, so
real project-level synthesis, arbitrary-project coverage, bilingual quality,
and V4 multi-clone/worktree/security acceptance remain unverified.

**Citation exhaustion follow-up (2026-12-19):** A real 17-rule fixture exposed
that page drafts could remain `generated_draft` after two citation retries with
13 of 17 evidence items uncited. Finalization now preserves retry progress,
then returns `partial_evidence` or `evidence_only` with
`citation_coverage_incomplete` when the retry limit is exhausted. The fixture
now asserts the partial status and stop reason. The focused preprocessing and
business-logic query suites passed **184 tests**. A fresh Hub status showed
`mimo-v2.6:9b-q4_K_M` active and GPU admission available, but the project's
preprocessing status was waiting for a worker slot with 3,574 pending file
enrichments; no live business-logic generation ran. Arbitrary-project quality,
bilingual quality, and V4 multi-clone/worktree/security acceptance remain open.

### F2 — Canonical task/memory migration and cross-clone lifecycle remain acceptance-critical

**Installed clone and projection check.** The disposable wheel migration check
now includes the multi-clone Git-first scenarios and projection rebuild suite.
At candidate `f07591bbf8a3db38a13fba7387eacba5e03c839e94f1e42908346e104cc7ef01`,
`python -B tools/knowledge_wheel_check.py --migration` passed 96 tests,
including five console wrappers, with zero changed paths. Wheel SHA-256
`75127f64626032ee121df4086a9d83745b7a5272edc67cb65b55fecb2628e2d1`.
This uses isolated test repositories and an installed package in a temporary
directory. It does not update the running Hub or establish an installed
service upgrade/rollback or independent authenticated-user acceptance.

**Current disposable-wheel rerun.** `python tools/knowledge_wheel_check.py
--migration` built wheel SHA-256
`3fa03b55d1f8efe8fbc97b306d33005d70772be2502eee8e24aa323003f42954`.
The installed-package migration suite passed 61 tests and found 461 installed
modules. The wrapper rejected the run because this audit document changed
during verification. Candidate fingerprints were
`5b9e950403a785650d78758a001912966ad2044aed310f152bd4f49eaa6d606d` and
`56cb010b92cdaf1e2b0f71f2dd4c5b76abc16d344ddb396bb92c22ad2a786080`.
This is test evidence for the staged wheel, not an accepted stable-candidate
receipt. Installed service update and rollback remain unverified.

**Legacy reader boundary follow-up.** Added a source-tree AST regression that
rejects imports of the archived planner reader anywhere except the canonical
state migration module. The only allowed runtime import remains the one-time
migration path. The consolidation and state-migration suites passed 82 tests.
This statically guards the current tree; installed cutover, update and rollback
remain unverified.

**Backup and process restart follow-up.** The disposable-wheel migration run
passed 55 tests, including restoring a verified SQLite backup and reading the
task, memory, event and receipt after starting a fresh Python process. The
failed state was retained. Wheel SHA-256
`311617744576110d7bb0ca4337f9add09a9e74afb5fd1213a8179023626f17d8`.
The wrapper exited 1 because the feature probe implementation and its test
changed during the run. The first attempt exhausted space on C. The successful
test run used temporary storage on D. Installed service update and rollback
remain unverified.

**Installed package check.** `python tools/knowledge_wheel_check.py --migration`
ran 50 passing tests, including task scope migration and conflicting and
disjoint offline clone updates, against a disposable wheel. Wheel SHA-256
`010358a79f1f66fb12a23ec92f269cd15d0fe1c7a0b96e5653993ffcc6a39764`.
The wrapper exited 1 because three files changed during the run, including
the cache implementation and its tests. The installed-package tests passed
for the staged inputs. A stable current candidate and installed service
restart and rollback across separate state directories remain unverified.

**Recovery checkpoint:** Offline migration and preflight now refuse to initialize
an absent or recreated state root when a sibling original swap exists without
a valid current marker. Default setup backups are enabled consistently with the
recovery guide; explicit opt out remains supported. The migration and recovery
regression suites passed 127 tests. Installed multi-clone acceptance remains open.

**Restore interruption follow-up:** Backup restoration now handles exceptions
and interrupts after either rename, checking directory identity before restoring
the original. Offline preflight also refuses initialization when a failed-update
directory survives without a valid active state version. Tests inject failures
after both renames with and without a state lease. The focused migration suites
passed 115 tests. A real installed multi-clone recovery remains unverified.

**Classification:** OPEN / NOT VERIFIED
**Impact:** High — portable state, project identity, stale writers, interrupted migration, and recovery can affect durable user work.

The practical acceptance contract requires two independent clones and linked worktrees, distinct local state, relocation, branch changes during work, stale and disjoint concurrent writes, offline competing claims, interrupted/restarted one-time migration, and rejection of legacy runtime entrypoints after cutover. The V4 implementation plan still calls for full storage ownership/schema/CAS/recovery, Agent OS migration coverage, crash/security regressions, and authentic receipts. The canonical completion plan further requires exact Git/SQLite, restart, fault-injection, and rollback evidence.

Later PRs report repairs and targeted clone/authorization tests, but these do not establish every required migration, recovery, cross-clone and live-runtime scenario at the current `HEAD`. PR #12 also makes explicit that same-checkout cross-task problem leads are local Hub storage rather than Git-backed sharing, and that distinct Hub identities are not independent authenticated human/security principals.

**Evidence:** [practical acceptance](superpowers/specs/2026-11-26-pr9-practical-business-acceptance.md), [V4 implementation plan](superpowers/plans/2026-11-25-git-first-unified-project-intelligence-v4.md), [completion plan](FINAL_COMPLETION_PLAN.md), [PR #12](https://github.com/Harfusha/local-ai-hub/pull/12), [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13).

**Implementation checkpoint (2026-12-16):** Reviewed the current migration and its existing regression coverage before changing code; no new production defect was demonstrated, so no migration behavior was changed in this checkpoint. Current-candidate focused verification: `tests/test_agent_state_migration_records.py`, `tests/test_git_first_task_scope_migration.py`, `tests/test_repo_knowledge_sync.py`, and `tests/test_agent_t08_migration_recovery.py` — **52 passed in 51.06s**. These tests exercise restart after a blocker, concurrent/duplicate publication, clone and linked-worktree identity, relocation, conflicting offline task edits, disjoint task merges, stale branch writers, and migration recovery. They remain automated repository tests; they do not prove an installed update across two independent Hub state directories, a real restart/rollback, or distinct authenticated human principals. F2 remains open pending those acceptance gates.

**Installed-wheel migration rerun.** The disposable wheel
`69caad2edd6305474a5036097103b7fcfaff22fb04bdd8bc02f935260722a9e9`
passed 96 tests and exposed 470 installed modules and five console scripts.
The wrapper exited 1 because the candidate changed during the run, from
`13afe006356debaff4972b221934fd90c8816959239325cf8cec12dce051e8d2` to
`c0059f5385aa00db4ce5a4281565836ad263e4ede93ba126c913c41e57ff2412`.
Changed paths were `src/local_ai_hub/code_index_compact_graph.py`,
`tests/unit/test_code_index_compact_migration.py` and
`tools/migrate_compact_code_graph.py`. The wheel test result remains valid
for its own artifact. Current-checkout acceptance remains unverified.

**Verified staging follow-up.** The wheel checker now verifies each copied
package and test input against its captured content hash before building.
The next `python -B tools/knowledge_wheel_check.py --migration` run passed
96 tests, 470 installed-module checks and five console-script smokes. Wheel
SHA-256 was `1818fe40fb7aa39fcb311ee59ca04cca5aec1fcf821df0078b6aa200071976d3`.
The Git-visible candidate fingerprint was
`d68b97bf975930125a8ce5e5c20e237546aef9a40b1b1711ec39cd0a82e681fa`
both before and after the run. This audit and plan were updated afterward,
so the fingerprint identifies the tested state. Installed service upgrade and
rollback remain unverified.

**Preprocessing project projection follow-up.** A completed database row can
outlive its checkout. Metadata-only Codex worktree folders are projected as
stale with zero progress, while missing or inaccessible folders now also
discard the stored completion percentage. Empty directories remain eligible
for normal processing. The focused projection and status-scaling tests passed
(18 tests). This is source-level evidence only. Existing live registrations
were left untouched and the running Hub was not restarted.

**Business logic JSON Schema follow-up.** Explicit JSON Schema constraints
now enter the project evidence projection and authorized draft publication with
source digests and line citations. Nested properties, definitions and conditional
branches retain their schema paths. The extractor does not resolve references or
prove runtime enforcement. Reads and traversal are bounded, and malformed or
ambiguous JSON is rejected. Ordinary JSON is not treated as a rule.
The focused business extraction, publication and projection suite passed
160 tests. The four edited source/test files had identical SHA-256 values before
and after the run. Their identities, in order, were
`28a678655675ec8d28d5d8ebac5ccd10e9aab4a5266699773d2aa61cd230f311`,
`ea6fbfe5118f6195a32d1bc657a567d9a298ffc3f55d3c91bc90ec090847480e`,
`4794fc0573a64baaa73cf9e5139d91f8f25321bb321925db597969e414515777` and
`8d2d6c206f2378a4a1e1237a4a267de4fda70f2e9a9511d7afdeeab6bba469d0`.
Scan limits are disclosed in the coverage projection.
This verifies the scoped source changes, not the installed Hub or the full
checkout.

### F3 — VEE/Git Change Intelligence proof is richer than before, but not a whole-goal or semantic correctness proof

**Critic evaluation follow-up.** The seeded dataset now includes refund
boundaries, invoice rounding, cancellation idempotency and discount/tax
ordering, each with a matching control. Benchmark v3 excludes unverified
reviewer identities from quality metrics and reports unverified case counts.
No verified cases produces an unavailable metric. The benchmark labels
same-model refinement, reports bounded generation failure codes, and rejects
source, revision or model-digest drift. Seven benchmark tests passed.
A two-case local pilot with `mimo-v2.6:9b-q4_K_M` produced zero verified
reviews. The observed codes were `shared_subscriber_timeout` and
`gpu_outcome_unknown`; no quality or token conclusion is available.
Live paired quality, time and token measurements remain open.

**Candidate check follow-up.** `python -m tools.candidate_check --check execution`
passed its focused execution checks in 195.153 seconds. The wrapper exited 1
because four files changed during the run, including pipeline and registry
sources. The before/after candidate hashes were
`e5acb074bb3b338f89230fda5a697a4eba270717f117c8ca0409abadf93aabf2` and
`ee322467b6aca798242f27ce03cf850e43be9cd5ee2a654f407cf5e06ad2e651`.
This run provides focused test evidence only. Current-candidate acceptance
and semantic correctness remain open.

**Classification:** PARTIAL / COMPROMISE / NOT VERIFIED
**Impact:** High — declared graphs and receipts can prove only the declared/checkable contract, not that the whole project or business behavior is correct.

The VEE and GCI designs provide bounded inventories, typed obligations, receipt-derived coverage, source/revision fences, plan previews, and selected dependency/impact closures. PR #12 explicitly characterizes project-maintained dependency knowledge as declared knowledge, not semantic discovery; its synthetic benchmark does not measure semantic defect recall or end-to-end LLM cost. Its optional deterministic knowledge guard fails closed on partial/unavailable knowledge, but does not establish general semantic correctness or independent model review. Some behavior is explicitly limited to non-plan-bound tasks or bounded scan/deadline limits. PR #11's own description left graph/dependency coverage, exact-tree receipt interoperability, keyboard/screen-reader and cross-platform gates, provider-usage measurement, final full suite, and fresh current-head CI open.

The Dec 11 completion roadmap says live Work Center authorization, task/session binding, steering, replay, stale revision, one-shot host Stop handoff, semantic dependency coverage, seeded-defect critic evaluation, and matched quality/cost baselines still need real acceptance. This audit found no candidate-bound evidence closing all of these for `16de6a6`.

**Evidence:** [VEE design](superpowers/specs/2026-11-27-verified-execution-engine-design.md), [GCI commit orchestration specification](superpowers/specs/2026-11-27-git-change-intelligence-commit-orchestration.md), [completion plan](FINAL_COMPLETION_PLAN.md), [PR #11](https://github.com/Harfusha/local-ai-hub/pull/11), [PR #12](https://github.com/Harfusha/local-ai-hub/pull/12).

**Implementation checkpoint (2026-12-16):** Current-checkout focused verification: `tests/test_git_first_verified_execution.py`, `tests/unit/test_verified_execution.py`, `tests/test_verified_execution_handoff.py`, `tests/unit/test_verified_execution_host_stop.py`, and `tests/test_git_change_intelligence.py` — **194 passed, 2 skipped in 153.26s**. Skips are Windows restrictions on control-character filenames and POSIX executable-bit transitions. The exercised code paths include durable graph/receipt invalidation, bounded inventories, handoff portability, exact-session one-shot host Stop, Git snapshot/conflict handling, and offline task merge flows. This confirms substantial source-level behavior, not semantic defect recall or current installed Work Center authorization, replay, host receipts, cross-platform runs, or exact-tree end-to-end acceptance. F3 remains open.

**Dependency ordering follow-up:** Dependent proof now requires a finite, positive observation time strictly later than every prerequisite. Missing or equal timestamps leave the dependent stale. `tests/unit/test_verified_execution.py` passed 79 tests and the Git-first and handoff suites passed 19 tests. Graph-only fixtures now explicitly supply ordered observation times. Live host acceptance remains open.

### F4 — Profile-aware execution was planned, implemented in stages, but the latest integrated acceptance is not closed

**Qualification identity follow-up.** A completed run now rechecks the
installed model digest, template, runtime version and model metadata before
it can supply qualification evidence. Native runs recheck their observed
server identity and settings. Changed or unavailable identity leaves the run
incomplete and removes host measurements. Evaluation also rejects older runs
without a matching final check. The qualification and harness suites passed
54 tests, followed by a focused test of the missing-check case. The live Hub
status was stale with no active model, so physical inference remains unverified.

**Admission follow-up:** Warm routes now enforce the same conservative latency bound used in the published route, including measured cold-load overhead. Added a regression for over-budget warm routes. The capability-matrix suite passed 106 tests. The live Hub status returned a stale snapshot with no active model, so it cannot establish current qualification.

**Classification:** PARTIAL / NOT VERIFIED
**Impact:** High — a configured model/profile is not proof of quality, capability, actual device placement, or safe operation on a given host.

PR #16 is explicitly planning-only. PR #17 describes an incomplete draft, candidate-only reranker benchmark, unexplained earlier test failure, and no current green CI or real hardware qualification. PR #21 adds substantial qualification, budgets, cancellation, CPU/GPU admission, provider generation and task products; PR #24 integrates adaptive execution and capability routing. Yet PR #24's own exact-head record left Windows 3.11/3.14 suite and migration-finalization pending, and its active-install, live migration/restart, real performance, signing, notarization and live-host checks unverified. PR #28 later says exact-head CI and native desktop checks were cancelled and live Hub/MCP, GPU/model and GUI acceptance remained open. PR #29, the latest merged PR, explicitly leaves hosted CI and installed-platform acceptance open. The repo's Dec 11 completion document also says ONNX export/scoring on local weights was not performed, availability depends on the environment, and cited cached/synthetic tests do not establish a real CrossEncoder request.

Fresh physical inference, memory/placement, unload and recovery evidence is machine/model/backend specific. The remaining-work handoff's 2026-12-11 snapshot reports no qualified model route and stale/critical GPU telemetry; that statement is historical as of Dec 11, not a measurement of the present machine. The current state is **not verified by this audit**.

**Evidence:** [profile-aware policy](superpowers/specs/2026-12-01-profile-aware-execution-policy.md), [PR #16](https://github.com/Harfusha/local-ai-hub/pull/16), [PR #17](https://github.com/Harfusha/local-ai-hub/pull/17), [PR #21](https://github.com/Harfusha/local-ai-hub/pull/21), [PR #24](https://github.com/Harfusha/local-ai-hub/pull/24), [PR #28](https://github.com/Harfusha/local-ai-hub/pull/28), [PR #29](https://github.com/Harfusha/local-ai-hub/pull/29), [completion plan](FINAL_COMPLETION_PLAN.md), [remaining-work handoff](REMAINING_WORK.md).

Embedding retrieval qualification now includes measured cold-load overhead
for warm routes. Missing load state or cold measurement leaves the report
unqualified. The focused embedding and capability suites passed 120 tests.
Physical model/device qualification remains unverified.

**Residency and placement follow-up.** Cold calibration now dispatches with
`keep_alive=0` after applying model policy. Qualification reads a fresh,
complete backend inventory before dispatch and preserves unknown residency
when inventory fails. Ollama placement requires explicit valid size fields;
missing or invalid VRAM data cannot establish CPU/GPU placement. A unique
observed model and matching physical GPU telemetry are required for host
qualification. The focused qualification, Ollama transport and benchmark
regressions passed 87 tests. These use controlled backends. Live hardware
qualification remains open; an active scheduler GPU lease was left untouched.

**Admission explanation follow-up.** Unknown GPU capacity now carries a bounded
reason for an unreadable reservation, mismatched internal identity, unreadable
lease ledger, generation mismatch or unconfirmed cleanup. Model admission
messages and Laya logs expose only recognized reason codes. Admission remains
rejected when accounting is unknown. The focused scheduler and Laya suites
passed 207 tests with stable scoped SHA-256
`d13eea0e6a166abfe114f6812a5a3bf921699eb66340fd7ef61a8af6578015f3`.
No live reservation was changed. The cause of the earlier live rejection and
physical model qualification remain unverified.

### F5 — Laya/provider learning and multilingual quality still have hard evidence gates

**Required-language follow-up.** A predeclared evaluation policy can now
include `required_languages`, for example `["cs", "en"]`. Each category
must meet the existing thresholds for every required language. Missing
languages are reported explicitly and prevent a threshold pass. Language
tags in the report are normalized to lowercase. A policy without this field
makes no multilingual coverage claim. The focused policy, candidate and MCP
suites passed 144 tests. Independent bilingual labels and live model quality
remain unverified.

**Evaluation checkpoint:** Paired snapshot reports now expose coverage and
exclusion reasons, per-category coverage, paired correctness counts and counts
of available measurements. Missing token measurements return null. These metrics
remain descriptive until independent labels and predeclared thresholds exist.

**Frozen evaluation follow-up:** New snapshots bind test runtime events and
their metadata hashes into the snapshot identity. Evaluation reuses those
events and rejects changed or missing bound events. Later runtime outputs leave
the snapshot result unchanged. Reports also separate checkpoint/tokenizer digest
and execution-route groups and disclose rows without complete identity. Older
snapshots require preparation again for evaluation. The focused Laya candidate
and runtime suites passed 139 tests. Live qualification remains open.
Each runtime identity group now also reports paired correctness counts.
The focused paired snapshot regression passed two cases. Promotion remains
unevaluated until independent labels and predeclared thresholds are available.

Paired reports now expose language-specific coverage, group counts, accuracy,
confusion counts and explicit runtime abstentions. Unknown languages remain
`und`. The Laya and optional-assessment regressions passed 136 tests.
These are controlled fixtures; independent labels, sealed holdouts and
predeclared thresholds are still missing. No promotion was performed.

**Cross-language runtime consistency.** Promotion review now rejects mixed
runtime identities across categories or languages, even when individual groups
meet their thresholds. The Laya candidate suite passed 108 tests with unchanged
scoped source and test files. This is a policy regression check. Independent
labels and real multilingual model qualification remain unavailable.

**Classification:** OPEN / FAIL-CLOSED BY DESIGN / NOT VERIFIED
**Impact:** Medium–high — Laya remains advisory and model-quality or learning claims cannot be promoted from configured routes or synthetic tests.

The active-plan inventory in the Dec 11 handoff records six Laya tasks open: qualified model route, natural capture, labels, paired evaluation, and real idle unload evidence are absent there. It also lists multilingual embedding qualification and live provider receipts as blocked in related plans. The repository's completion/steering contract correctly forbids fabricating model authority, labels, training outcomes, or provider measurements. PR #9 likewise states Laya cannot approve or elevate evidence. These are safe limits, but leave the end-user capability partial until qualified data and evaluation exist.

**Evidence:** [Laya/provider integration plan](superpowers/plans/2026-11-23-laya-full-provider-integration.md), [Laya integration specification](superpowers/specs/2026-11-23-laya-full-provider-integration.md), [remaining-work handoff](REMAINING_WORK.md), [PR #9](https://github.com/Harfusha/local-ai-hub/pull/9).

### F6 — Native desktop, setup, and diagnostics have real implemented paths but incomplete universal host acceptance

**Status projection follow-up.** Metadata-only Codex worktree aliases now
remain stale with zero progress in the preprocessing projection. Newly
registered empty projects remain distinct. The focused status tests passed
15/15. Models now treats disabled or degraded components as unknown, keeps
explicit zero, and falls back to queued when the total is null. The focused
native metric test also covers complete and truncated pending-job lists and
passed 1/1. Installed runtime remains unchanged and unverified.

**Keyboard follow-up.** A native headless egui test now tabs to the
Sources and relationships disclosure and opens it with Enter in both
English and Czech. It checks that the cited path appears in the AccessKit
tree. The focused Rust test passed. Installed screen-reader operation and
other host platforms remain unverified.

The source-backed knowledge answer now exposes omitted-declaration counts
in both locales. A focused AccessKit tree test checks answer text, source
locations and incomplete-selection warnings in English and Czech. It passed
on the current checkout. Native screen-reader and installed-host journeys
remain unverified.

**Knowledge checkpoint:** The generated business summary now displays its own
source citations and quotes, alongside the citations on individual rules and
processes. The English and Czech rendering regression passed. The native test
compiled with two unrelated dead-code warnings. Installed accessibility and
keyboard journeys remain unverified.

**Trace telemetry follow-up:** The native trace view now displays estimated
input/output counts and cache metrics. It suppresses unpaired cloud-savings
claims and treats default-zero token counts as unavailable. The focused trace
suite passed 27 tests, including accessibility labels and missing values.

**Classification:** PARTIAL / NOT VERIFIED / BOUNDED
**Impact:** Medium–high — source tests and one host run do not cover every supported OS, installed state, accessibility flow, or data source.

**Desktop verification:** The native layout audit passed both tests across
English/Czech and compact/wide sizes. A focused keyboard regression also
passed for empty and oversized indexed searches. These checks use the egui
accessibility tree and rendered shapes. Installed screen-reader operation
and native-window visual acceptance remain unverified. Two unrelated
dead-code warnings remain in the desktop test build.

A broader Python run also exposed internal exception text entering debug
trace storage. Trace completion now retains the user-facing response error
and uses a generic failure when none exists. The focused privacy regression
passed. The broader run stopped after six failures and 2,491 passes, so it
does not establish full-suite acceptance.

PR #10 is closed with zero commits, so it is not the landed native desktop change. Later PR #12 integrated desktop work, PR #15 reports a Windows install/MCP roundtrip and real Windows bridge lifecycle, PR #19 reports Linux/Windows/macOS CI, and PR #20 adds native observability/model/trace workflows. PR #23 additionally reports a real Windows CUDA/Laya run and idle unload on an RTX 5070 Ti, while explicitly excluding Windows native-window click-through and clean CUDA wheel installation. PR #25 reports Rust tests and exact-head desktop/docs CI but says interactive product review was unverified and its exact-head CI was still in progress. PR #28's exact-head CI/native runs were cancelled. PR #29 includes accessibility and English/Czech improvements, but says hosted CI and installed-platform acceptance are open. These are material evidence, but they are candidate/revision-specific. The current completion roadmap still lists keyboard/screen-reader, accessibility, native workflow parity, installed-service and live host acceptance as separate gates.

Diagnostic coverage is intentionally limited: PR #10's description states it does not cover OS event logs, independent Ollama/service-manager logs, external provider dashboards, independent MCP/hook processes with different environments, expired/disabled/never-recorded data, or every editor/development command. Missing telemetry must remain unavailable rather than fabricated. That is an explicit product boundary, not a bug to erase.

**Evidence:** [PR #10](https://github.com/Harfusha/local-ai-hub/pull/10), [PR #12](https://github.com/Harfusha/local-ai-hub/pull/12), [PR #15](https://github.com/Harfusha/local-ai-hub/pull/15), [PR #19](https://github.com/Harfusha/local-ai-hub/pull/19), [PR #20](https://github.com/Harfusha/local-ai-hub/pull/20), [PR #23](https://github.com/Harfusha/local-ai-hub/pull/23), [PR #25](https://github.com/Harfusha/local-ai-hub/pull/25), [PR #28](https://github.com/Harfusha/local-ai-hub/pull/28), [PR #29](https://github.com/Harfusha/local-ai-hub/pull/29), [desktop parity guide](DESKTOP_PARITY.md), [remaining-work handoff](REMAINING_WORK.md).

### F7 — Installer/recovery has strong candidate checks; current installed update/rollback is not proven here

**Isolated runtime rollback follow-up.** A real temporary virtual environment
exposed stale Python bytecode after a same-size, same-timestamp source update.
The installed-runtime identity probe now uses a fresh bytecode cache location
and does not write bytecode. The new regression exercises the runtime
transaction, candidate verification, rollback, restored interpreter and cleanup
with real virtual environments and synthetic payloads. It passed. The full
installer, service restart and production rollback remain unverified.

Update transactions now request state and embedding rollback backups even
when optional configuration backups are disabled. Focused preference tests
passed. The managed-copy test failed staging verification in a combined run
and passed in isolation. The cause of the intermittent mismatch remains open.
Staging now rechecks source identity after each copy and distinguishes source
changes from copy mismatches. A fault-injection regression verifies that a
changed source leaves the installation untouched. A subsequent combined run
reported a source change in the desktop tree during staging, so the full
managed-copy test remains sensitive to concurrent source changes.
Source-change errors now include up to eight relative paths differing from
the stage. A subsequent recovery suite passed 51 tests. The earlier writer
was not identified conclusively.

**Runtime identity follow-up:** Setup now probes the candidate interpreter in
isolated mode after installation and `pip check`, before state migration. It
requires the candidate version, managed virtual environment and installed
source path to match. A mismatch enters the existing rollback path. Runtime
transaction tests passed 23 with 7 platform skips; a focused setup test passed.
An actual installed upgrade and service rollback remain unverified.

**Source verification follow-up:** Setup now compares the physical checkout
against the expected commit using a temporary fresh Git index. This catches
tracked modifications hidden by assume-unchanged or skip-worktree flags without
changing the operator's index. Three focused tests passed. The source revision
is checked again after verification. Service registration and restart still occur
after the core transaction commits, so a failure there requires recovery review.
Their failure reports now explicitly record the committed core, unconfirmed
service readiness and absence of automatic rollback, with preservation guidance.
The focused suite passed four tests including this report contract.

Windows iGPU setup now checks the PowerShell exit status before publishing
`OLLAMA_VULKAN` to the process or reporting success. Setup/runtime regression
checks passed 34 tests with 7 host-specific skips. Actual Windows service
registration, restart and installed rollback remain unverified.

Setup now probes the configured Hub's `/ready` endpoint after restart and
requires the installed version before configuring agents. A failed probe
records a distinct `hub_readiness` failure with committed-core recovery
guidance. The setup/runtime tests passed 34 with 7 platform skips. The probe
checks readiness and version; same-version process ownership and a real
installed upgrade/rollback remain unverified.

The readiness response now includes the installation ID captured at startup.
Setup and updates require the selected ID. For rollback to an older runtime
without that field, the updater checks the state owner and the live listener's
recorded process identity. Twenty-one focused checks passed, including a real
loopback response and simulated ownership failures. A real installed
upgrade/rollback remains unverified.

**Same-version activation follow-up:** Managed startup captures a fingerprint
of the Python source tree. Setup and update compare it with the installed tree
before accepting readiness, including when version and installation ID match.
Rollback to older runtimes without a fingerprint requires listener ownership
proof. The runtime/status suites passed 165 tests with 8 platform skips, followed
by the new HTTP fingerprint regression. The fingerprint excludes resources and
dependencies. An actual installed upgrade and rollback remain unverified.

An isolated managed supervisor and real HTTP Hub now pass a smoke test across
three starts. The test rejects the old process after a same-version source
change, accepts the restarted candidate, then restores the original source and
verifies its original fingerprint. Models and shared state are disabled.
The smoke now uses the real payload replacement transaction. An injected
activation failure restores the payload and a verified state backup. A separate
legacy fixture migrates state version 6 to the current version and restores the
original SQLite schema, rows and integrity. The final focused run passed 5
tests with one symlink-permission skip. At that checkpoint, full installed
package/dependency upgrade and operating-system service registration remained
unverified.

**Current-candidate setup rollback checkpoint (2026-12-16):** Setup now keeps
payload/runtime recovery copies through state migration, configured-model
provisioning, service registration, restart, and readiness. Activation failure
stops the candidate and restores state, install identity, payload, and runtime.
Rollback now confirms both the prior service start exit code and its readiness
before reporting recovery complete. The failure report explicitly says
configured Ollama/runtime downloads or user environment
settings may remain. Focused setup/runtime/state-recovery suites passed 241
tests with 7 skips before the prior-service regression was added; the expanded
suites then passed 297 tests with 7 skips. Managed update/transaction recovery passed 88 tests. A
temporary installed-wheel smoke with a real isolated Hub HTTP process passed 3
tests. This does not prove rollback of an operator-installed prior version,
operating-system service-manager registration, or hosted CI. No production
service was changed and no model was downloaded.

**Versioned isolated rollback follow-up.** The managed-runtime smoke now builds
and installs a distinct fixture version into a fresh virtual environment. It
starts that version, injects an activation failure, restores the prior payload
and virtual environment through the real transactions, then starts and checks
the prior version. The legacy state migration/restore test also passed.
Two integration tests passed. The second run's Git-visible fingerprint changed
from `15e5eb9e8a72653e31554bcfb01c106ee86f2496a7515aacd9452c542a1b37a8`
to `5df59c1621432a30705287c93787116ad780b64ffac8795f5f74e0eddf99c539`
because the code-index navigation source and two code-index tests changed.
The installed fixture shares host test dependencies. This does not establish
an operator-installed upgrade, dependency resolution or OS service registration.

**Dependency resolution follow-up.** The update installer now resolves and
installs the hash-locked bootstrap separately from the application wheel.
Combining them activated pip hash mode for the unpinned application and failed.
An offline real-pip regression checks successful resolution and rejection of a
wrong bootstrap hash. The focused update suites passed 72 tests.

A disposable Windows Python 3.13 environment then installed the actual wheel
and declared dependencies through the production update functions. Pip check
passed and the installed CLI reported the expected version. The 48-wheel
download set and wheel `3fbda2dd616c215b6c9c42cefffa3f03d96c42bdef6a5e1b4c783113dcc9e295`
were tested with stable candidate
`210870ad945f5723cf102ac695a6a9ea648c7e0212f2b881ff8fe7502047b3b5`.
The reusable opt-in command is `python -B tools/knowledge_wheel_check.py --dependencies`.
Its run passed 50 tests and dependency installation, but its wrapper rejected
the whole candidate after an unrelated code-index test changed. No working
installation or service was modified.

The combined `python -B tools/knowledge_wheel_check.py --migration --dependencies`
then passed on a stable Git-visible candidate
`1efea94663cd8f48989a818452614e28c162f3e0dfbd800a5e8e0f4f8ef61f78`.
The wheel `c3c5ca14db6c748fc790a37dc48ab0072c76637c8f99f362473c3d650cff0249`
passed 96 installed migration tests, five console-script smokes and a clean
48-wheel dependency installation with `pip check`. The candidate fingerprint
matched before and after the run. The audit and plan were updated afterward.

**Pre-migration rollback follow-up.** With backups disabled, a core runtime
failure before state migration previously refused rollback as though state had
already changed. Setup now restores the runtime and payload when migration was
never attempted. Failures after a migration attempt retain the existing
unverified-state protection. Regression tests also confirm the prior service
restarts only after its original payload and runtime are restored. Focused
setup/recovery suites passed 255 tests with 7 skips, scoped SHA-256
`3f8655c671f6e3ec8fe981786ee001431c58483824b729a204b67d39153d43ce`.
The isolated `knowledge_wheel_check.py --migration --dependencies` run passed
96 tests, five console-script smokes and a 48-wheel installation with
`pip check`. Wheel SHA-256 was
`ae2fd120b123e8e50400fdef62f15b25a5ef09bcb49ca8c5941728ca7d90b395`.
Its Git-visible candidate fingerprint remained
`71c7a04bf9ab8bc870b62d9f2e0eae31c9d4b718d3c199cc6fd904a1626d4eb6`
before and after the check. Documentation and plan edits follow that run.
An operator-installed upgrade, OS service registration and production rollback
remain unverified.
The local semantic review could not run because both model routes rejected
admission with `gpu_capacity_unknown`. No independent review receipt exists.

**Classification:** PARTIAL / NOT VERIFIED
**Impact:** High for existing installations — preserving configuration/data and recovering partial upgrades must be proven on the actual source and migration chain.

PR #19 describes safer source install, repair, auto-update, recovery evidence, projection ownership migration and Windows setup, with Linux/Windows test suites, package checks and cross-platform native desktop CI passing on its cited candidate. That is strong historical evidence. PR #24 still left active installation/live migration/restart and signing/notarization unverified. PR #28 did not run exact-head tests or native desktop CI and left platform/installed-product acceptance open; PR #29 also says installed-platform acceptance is open. The completion plan still requires current-candidate package/runtime checks, dependency-equipped install, versioned migration fixtures, data-preserving rollback and target-specific actual upgrade evidence. The checks above use the current dirty checkout and disposable fixtures; no operator-managed installation, migration, service restart or rollback was performed, and hosted CI for this candidate remains absent.

**Evidence:** [deterministic installer design](superpowers/specs/2026-11-12-deterministic-installer-design.md), [managed updates design](superpowers/specs/2026-11-19-managed-autoupdates-design.md), [PR #19](https://github.com/Harfusha/local-ai-hub/pull/19), [PR #24](https://github.com/Harfusha/local-ai-hub/pull/24), [PR #28](https://github.com/Harfusha/local-ai-hub/pull/28), [PR #29](https://github.com/Harfusha/local-ai-hub/pull/29), [completion plan](FINAL_COMPLETION_PLAN.md), [installer recovery](INSTALLER_RECOVERY.md).

### F8 — GCI provider economics, semantic coverage, and commit orchestration remain bounded or unverified

**Dependency coverage follow-up.** The graph previously listed every supported
import edge class as observed even when no such evidence was returned. It now
derives the list from the returned relation evidence in both graph paths.
Empty graphs report no observed classes. The focused Git change and coverage
tests passed 80 with two Windows platform skips. Complete semantic impact
coverage and authenticated paired provider costs remain unverified.

**Implementation checkpoint:** Paired evaluation schema 3 checks each arm's
case, task, revision, model and settings identity against the shared case.
Mismatched identities are rejected and negative token differences remain visible.
Two paired regression tests passed and pinned corpus sources verified locally.
The synthetic 8-file context benchmark estimated a difference of 11,915 tokens
under its specified transport scenario. It made no inference calls and does not
measure provider usage or billing. Real paired provider evaluation remains open.

**Receipt integrity follow-up:** The offline paired evaluator accepts an
optional evidence root and checks local normalized receipt hashes and exact
record fields. Linked or escaping paths, mismatches and oversized receipts are
rejected. The CLI and focused evaluator suite passed 41 tests. Receipt origin,
provider billing and independent review still require external evidence.

The evaluator now optionally compares explicit provider-reported charge
totals for both arms, bound to the exact case identity and call count.
Currency mismatches, missing arms and duplicate charges are rejected.
Seven focused tests passed. Charges remain caller-supplied and their
authenticity and actual provider billing remain unverified.
The evaluation regression fixture now uses schema 3 and binds each arm to
the case identity. Fourteen focused evaluation/corpus tests passed.
The broader benchmark run was interrupted during a long local workload.

**Local regression evidence (2026-12-16):** The focused GCI and verified-
execution regression set passed with HEAD `8649e5b73ab141836330957a65d64410159c2baa`
in the existing dirty master worktree:
`python -m pytest -q -o addopts= tests/test_git_change_intelligence.py tests/test_git_first_verified_execution.py tests/unit/test_verified_execution.py tests/unit/test_verified_execution_host_stop.py tests/test_verified_execution_handoff.py`
reported **193 passed, 2 skipped**. This is local offline regression evidence;
no exact-tree receipt was captured. It does not establish exact-head hosted CI,
installed desktop workflow, authenticated provider charges, independently
adjudicated quality, or real provider savings; those acceptance gates remain
open.

**Classification:** OPEN / NOT VERIFIED / FAIL-CLOSED BY DESIGN
**Impact:** Medium–high — missing authorization or evidence intentionally prevents publication, and provider cost/savings cannot be claimed without authorized measurements.

The GCI plan family is split across active plans, including a completion plan and a separate push/CI plan. The dated handoff warns of duplicate push/exact-head tasks that must be reconciled with the unified publication gate; it records external provider measurement as prohibited in the relevant task. The canonical completion guide requires semantic dependency/graph acceptance, exact tree/receipt interoperability, provider usage/billing/savings matched against baseline, and current CI before publication. Do not equate Git diagnostics or bounded declared dependency traversal with complete semantic change impact. No provider API was invoked for this audit.

**Evidence:** [GCI plans](superpowers/plans/2026-11-27-git-change-intelligence-completion.md), [GCI commit orchestration](superpowers/specs/2026-11-27-git-change-intelligence-commit-orchestration.md), [remaining-work handoff](REMAINING_WORK.md), [PR #11](https://github.com/Harfusha/local-ai-hub/pull/11).

**Removed declaration follow-up.** The change plan now exposes bounded name matches
for unchanged consumers of removed declarations, including declarations absent from
the current symbol index. Matches remain uncertain, unordered and freshness
unchecked. At most eight names and sixteen candidates are returned; lookup failures
and truncation remain visible. The focused change-context and Git regression run
reported 109 passed and 2 platform skips. This does not establish semantic identity,
complete dependency coverage or hosted publication acceptance.

**Python AST consumer follow-up.** Python changes use `python_ast_v2` summaries,
whose declarations carry source ranges instead of `fact_kind`. The consumer
lookup now accepts these validated ranges and preserves qualified names while
matching indexed leaf names. A disposable Git diff, real code index and change
plan exercise the complete path. The focused run passed 114 tests with two
platform skips and stable scoped SHA-256
`f1618e9110a5ddf212c6a9b2913e144d42f5ea522994e6956865b253d988c67a`.
Name matches remain uncertain and freshness remains unchecked.

**Python rename follow-up.** `python_ast_v3` retains the previous qualified
name for renames and scope moves. Old and new hunk ranges show their respective
names, and consumer hints search the previous name. Cached v2 summaries are
recomputed. Disposable Git-to-index tests cover removal and rename. The focused
regression passed 116 tests with two platform skips, with stable scoped SHA-256
`e2c5dd1075a0b6a56a49b0cf7c6c374f8ed7304b137821f750ea934066731a60`.
Name matches remain candidates pending binding and freshness verification.

**Python import evidence follow-up.** Direct module-level imports are now checked
against bounded current consumer source and unambiguous repository module paths.
Unshadowed names include import and reference lines plus the consumer SHA-256.
Conflicting roots, shadowing, stale lines and oversized files remain unbound.
The focused suite passed 52 tests, including a real index, with stable scoped
SHA-256 `42c10e82ec3763e20e6aa3d9ee0f9400221a818e006b2c5a8075f0585f9217b5`.
Runtime binding, dynamic imports and complete semantic impact remain unproven.
The indexed review transport failed with an unknown outcome and was not repeated.

**Preprocessing status follow-up.** Source status distinguishes metadata-only
Codex worktree folders from empty registered projects. Three focused tests passed
for stale aliases, ordinary Serena metadata and inaccessible folders. The running
installation was left unchanged.

### F9 — Encrypted diagnostics/support export is not end-to-end accepted

**Desktop transport follow-up.** `python tools/knowledge_wheel_check.py --diagnostics`
passed 38 tests against a disposable wheel. The new test streamed an encrypted
synthetic archive over loopback HTTP through the desktop download transport,
then verified and extracted it into a new directory. The overall check exited
1 because three files changed during the run. The HTTP handler is a fixture.
The installed service authorization and native password display still require
acceptance on the installed candidate.

An isolated loopback HTTP regression now streams a real encrypted archive
through the export handler, checks no-store and password separation, and
verifies the downloaded archive offline. The HTTP and desktop receipt tests
passed 17 cases. This uses synthetic state and a minimal handler host.
The same loopback test now exercises the desktop transfer and verifies its
saved archive using the returned password. The focused desktop password test
also passed.
Installed authenticated-session privacy and interactive password display
remain unverified.

**Local HTTP route follow-up.** A synthetic isolated server now exercises the
production POST dispatcher and local authorization with full diagnostics enabled.
The downloaded archive is verified offline for installation-wide scope, redacted
configuration and exclusion of unrelated source. The focused test passed. The
current HTTP contract trusts loopback clients; it has no separate per-session
identity. This does not establish installed interactive password display or
acceptance on the running installation.

**Import hardening:** Offline import rejects duplicate manifest entries and
limits archive member count. Failed imports remove only entries whose identity
still matches the created entries. Foreign files and changed directories are
preserved, with a note when cleanup leaves a directory. Export/import tests
passed 35. Live download and bound-session privacy acceptance remain open.

**Aggregate privacy follow-up:** Candidate status and category counts now bucket
unknown labels without exporting their original text. Language labels must match
a bounded language-tag format. Malformed non-object candidate JSON is skipped.
The focused export suite passed 31 tests, including private-label fixtures.

**Desktop receipt navigation follow-up.** A completed diagnostic export now
opens its receipt automatically in the originating archive view, so the
password controls are visible after the download. Navigation, scope changes,
raw mode and incomplete or conflicting receipts prevent auto-opening.
The native archive-result suite passed 20 tests on scoped SHA-256
`6f0a931420061000555b4fe04c56147a8b764cd6010b5bb3d45f093e32a5c4b8`
stable before and after the run. Installed interactive acceptance remains open.

**Classification:** OPEN / NOT VERIFIED
**Impact:** Medium — focused unit tests do not cover the user support path.

The handoff identifies live download/restore, privacy/semantic review, and bound-session receipts as outstanding for encrypted diagnostic artifacts. The completion plan describes acceptance of bounded archive size, encryption, redaction, offline import/analysis, and one-time password display. The audit did not create or import an archive.

**Implementation checkpoint:** `python -m local_ai_hub.diagnostics_import` verifies
AES-256 members and manifest sizes, rejects unsafe paths and oversized archives,
and optionally imports into a new directory. Password entry is interactive.
Synthetic export/import and export regressions passed 32 tests. Live download,
one-time display and bound-session privacy review remain unverified.

**Evidence:** [encrypted diagnostic export design](superpowers/specs/2026-11-09-encrypted-diagnostic-export-design.md), [remaining-work handoff](REMAINING_WORK.md), [completion plan](FINAL_COMPLETION_PLAN.md).

**Candidate-bound desktop privacy-warning follow-up — 2026-12-22.** The current
dirty completed-diagnostics receipt displays a warning that the encrypted
archive may contain traces, paths, tasks, and memories, before password
controls. The English receipt test checks warning visibility in raw and normal
receipt modes; the Czech receipt test checks the translated warning. This
addresses the earlier source-level missing-warning finding only. No Rust build
or test ran on this current candidate; installed authenticated-session privacy
and interactive acceptance remain open. On master HEAD
`8649e5b73ab141836330957a65d64410159c2baa`, current dirty file hashes are
`8ed3b94623ebfb76d7850e3beece8a1aeaba4f9cb02b0aeb4d2f5f15c556426c`
(`desktop/src/views/archive_results.rs`),
`43e1780fe1c2f700175dd14f6a2515c4eaed784577103b4c651227da127f5e11`
(`desktop/src/views/archive_results_tests.rs`), and
`719204e033246144fc038d2e5d75be7c50c7b29e8d16fa1182fc918d3a905a07`
(`desktop/src/views/i18n/archive_results.rs`).

### F10 — Repository-wide audit/plan bookkeeping is itself unreconciled

The [plan reconciliation](PLAN_TASK_RECONCILIATION_2026-12-16.md) now maps
V4-E01–E18 to test anchors and remaining acceptance. Focused clone, HTTP,
projection and task CAS suites passed 48/48 on the dirty checkout. The run
does not establish installed acceptance or a stable candidate receipt.

**Live inventory follow-up.** The supported plan API returned 45 plans and
202 of 202 tasks, with matching plan revisions across all pages. The current
inventory and duplicate task IDs are recorded in
[plan reconciliation](PLAN_TASK_RECONCILIATION_2026-12-16.md).
Requirement-level acceptance remains separate from task board status.

The HUB-001–030 overlap has been cross-referenced on both live boards.
P0, runtime and architecture group tasks retain their distinct acceptance
gates. The detailed roadmap still requires platform and real unload proof.
See the [ownership crosswalk](PLAN_TASK_RECONCILIATION_2026-12-16.md).
Requirement-level reconciliation remains incomplete.

All 45 boards were refreshed after the implementation checkpoints. Four
compact responses were partial; exact task-ID queries recovered all missing
entries. The resulting 201-task count and status totals match the inventory.
Plan revisions in the reconciliation document were refreshed through the
supported API. Individual acceptance decisions remain open.

**Inventory checkpoint:** [Plan task reconciliation](PLAN_TASK_RECONCILIATION_2026-12-16.md) records all 45 plans and 201 board tasks from paginated supported API reads. The board contains 12 blocked, 51 in progress, 11 planned, 1 cancelled, 86 done and 40 completed tasks. The inventory includes navigation to related audit areas. Requirement-level duplicate resolution and evidence for changing individual task statuses remain open.

**Classification:** STALE / CONFLICTING / OPEN
**Impact:** High — this is a direct mechanism by which unfinished work can disappear from a completion report.

There are multiple date-stamped audit rounds and overlapping plans. The 2026-12-11 `REMAINING_WORK.md` snapshot says 43 plans (19 active, 11 completed, 5 archived, 8 draft) and that an earlier 45 count is stale. The edited `FINAL_COMPLETION_PLAN.md` includes an earlier Dec 4 count of 45 (20 active, 11 completed, 6 archived, 8 draft), then a later 43 count and an unresolved 45-versus-43 discrepancy in `task_inventory`. A fresh supported `plan_list` read was fully paginated across 45 records: **19 active, 11 completed, 7 archived, 8 draft**. This resolves plan count/lifecycle totals for this API snapshot, not task-level ownership or requirement linkage. Do not hand-edit plan storage or trust any one dated table as live truth.

The canonical plan has `task_inventory` and `task_audits` in progress. A broad text filter used during the initial audit returned an empty board; the active API contract says `query` filters task IDs/titles/descriptions and recommends the exact task ID. A later exact `task_runtime` query returned the matching task, confirming that the broad empty result alone does not demonstrate a board defect. An unfiltered eight-task board read exceeded its 2,400-token response budget; `plan_get` and exact-ID board views remain usable. Plan count/status reconciliation and confirmation that every active requirement is linked to a live task remain open.

**Evidence:** [completion plan](FINAL_COMPLETION_PLAN.md), [remaining-work handoff](REMAINING_WORK.md), [completion steering](superpowers/specs/2026-12-11-local-ai-hub-completion-steering.md), `plan_e2840d6c5f47` (`task_inventory`, `task_audits`).

**Incremental verification checkpoint (2026-12-16):** Re-read `plan_e2840d6c5f47` through the supported planner API. `plan_get` reports eight tasks (one done, seven in progress); exact `plan_board_view(query="task_runtime")` returned the matching in-progress card. The prior broad query result was therefore a query-scope mismatch, not proof of missing tasks. The current `plan_list` inventory was fully paginated across 45 records and reconciles to 19 active, 11 completed, 7 archived, and 8 draft plans. A full board request was explicitly rejected at the requested envelope and returned truncated titles; no larger retry was made. Later supported `plan_task_edit` calls updated `task_audits` once, then a subsequent exact-revision edit returned `403 permission denied`; plan storage was not edited directly. F10 remains open for task/spec linkage, duplicate/stale task resolution, and current user-facing status publication.

**Plan linkage spot-check (continuation):** A new full paginated `plan_list`
read again returned 45 plans: 19 active, 11 completed, 7 archived, and 8 draft.
It found one concrete active-plan linkage gap: `plan_ad8164af4995` has
`task_count=0`. Exact `plan_get` confirms the plan is active, contains an
approved cross-vendor embedding/reranker implementation description and two
working spec/plan references, but its `tasks` map is empty. Do not equate this
with an unimplemented feature: related provider routing code and synthetic
tests already exist in the dirty worktree. Requirement-to-task linkage and
current hardware acceptance remain open.

**Cross-vendor runtime follow-up (2026-12-19):** A pinned local reranker
snapshot completed a real CUDA ranking with network access disabled. Forcing
the GPU reservation claim to deny then reproduced a gap: automatic reranking
returned `gpu_reserved` instead of using the configured CPU fallback. The
reranker now pins that request to CPU candidates, releases its own loaded GPU
model before fallback, reports the reason, and keeps explicit routes strict
when fallback is disabled. A second offline run with forced GPU denial ranked
both documents successfully on CPU and reported `GPU admission unavailable;
used CPU fallback`. The focused reranker/provider suite passed 60 tests. This
proves this host's cached CUDA and CPU routes only; it does not prove a live
reservation conflict, other providers/devices, route quality parity, or a
candidate-bound whole-checkout receipt.

**Plan task linkage follow-up (2026-12-19):** The empty task map is now closed
through the supported `plan_task_edit` API. Active plan
`plan_ad8164af4995` has `task_crossvendor_runtime_acceptance` linked at revision
`d122ef6ace9f0ee22c74b9b52dab9424f269cddc55069bbac6e2aba4de108d9f`. Its
acceptance criteria cover provider ordering, explicit routes, cache identity,
reservation-denial fallback, opt-in installation, and runtime evidence without
downloads. Six focused reranker/provider test modules passed **61 tests** on
the current source candidate. Live NPU/iGPU and active scheduler-conflict
acceptance remain open; therefore F10 and provider acceptance remain open.

**Installed provider inventory (2026-12-19):** The host reports `torch 2.15.0+cu134`,
CUDA available on `NVIDIA GeForce RTX 5070 Ti`, ONNX Runtime providers
`AzureExecutionProvider,CPUExecutionProvider`, and OpenVINO `CPU,GPU` devices.
This establishes device/provider enumeration only. It does not prove OpenVINO
GPU reranker inference, NVIDIA ONNX inference, NPU availability, or live
scheduler reservation behavior; those remain explicit acceptance gaps.

### F11 — Current completion roadmap and observed source revision disagree

The later knowledge and migration checks both passed, but final candidate
identity capture failed. That run is not candidate-bound evidence. The
candidate checker now reports bounded identity-error type, known reason and
repository-relative path when available. Focused checker and source-quality
tests passed 20 tests. A fresh bound run is still required.

The next combined check passed both suites but detected eight changed paths
in the shared checkout. Its before/after identities were
`6c9ef9b27639b49ac14fe178fcc1d85a8152ab2514a5c4577fa76b45465087be`
and `d8c1b4ebb02092bb81cf87f4d6bc2e07f8d7e3e5d65322613e9469cb9ac8d9c8`.
The result is unbound. The other owner's files were left untouched.

**Current focused candidate check.** `python -B -m tools.candidate_check --check
knowledge --check migration` passed both checks on candidate
`ae1121c1913b8f039ee24f84419c0d9d7d87b0f92aace0b1a2ef1933610372d6`.
HEAD was `8649e5b73ab141836330957a65d64410159c2baa`, with zero changed paths
during the run. The knowledge output SHA-256 was
`d2a8d48d6b866296a4a9b7bd17bb3f204589ca71642d0c9c542ef3ef14c79be3`,
and migration output SHA-256 was
`7d966a625e4cb89c117565d48acff2557fe614ed8f4ad43b78fd0daeb0778cfc`.
This is local focused evidence for that candidate. Recording the result
changes the checkout identity. Hosted and installed acceptance remain open.

**Focused snapshot check.** The checkout at HEAD
`8649e5b73ab141836330957a65d64410159c2baa` had candidate SHA-256
`6513d6189fb0c39f16aff1d36fe8d5d8edb675f770560b7c7bdab1fbd05801ad`.
Using `capture_snapshot` from `tools.candidate_snapshot_check`, the Git-visible
files were copied outside the checkout. The named knowledge and migration
pytest paths from `tools.candidate_check.CHECKS` ran with the snapshot's
`src` first on PYTHONPATH, bytecode and pytest cache disabled. The snapshot
digest `f9da29417ce40acdc7b998ba716b4aa88611b2cad2c2fbbf1a02ccce8bc367a3`
and the checkout identity were unchanged through the run. Knowledge passed
410 tests (output SHA-256
`bc06316645f05087643ee7923b4f328bf1d8fd3336761ee367f01e92932104ee`);
migration passed 99 (output SHA-256
`65ce3047dea4a2d285bce36edc12f6f085e2bcf5cb6b58f4a0c473e76d101471`).
The temporary copy had no Git metadata. This is local source-test evidence
for that captured candidate. Subsequent documentation and plan edits change
the checkout identity. Installed, hosted and release acceptance remain open.

**Current snapshot check.** Source checks passed on disposable snapshot of
candidate `20067065285a6bca50a7ca13a69ea49c2f56c5178ebaae41b0c8d4dd7fc0c7ec`.
The snapshot remained unchanged, but the checkout changed during validation.
The strict release check failed because `RELEASE.json` is not production-ready.
The snapshot materialized `docs/agent-evaluation/fixtures/case-070/root/linked-data`.
Stable candidate, hosted CI and installed upgrade acceptance remain open.

**Bound source snapshot follow-up.** `python -m tools.candidate_snapshot_check`
copies Git-visible source into a disposable directory, verifies copied file
fingerprints and rechecks the checkout after static validation. The current
run reported unchanged candidate
`084dc81d49ea4ea7f97261c983bb77476e1a84322835ca7fdc56ba2cfd82e5d7`.
The strict gate failed because `RELEASE.json` remains `release-candidate`.
One internal directory link was materialized in the copy on Windows and is
reported explicitly. Link behavior, installed services and hosted CI remain
unverified. Two candidate identity regression tests passed.

The checker now reports source and strict release gates separately and hashes
the copy before and after validation. Five regression tests passed. A later
run passed source checks with an unchanged checkout and copy. The release
gate still failed on `release-candidate` status.

**F1 / F11 regression.** The unchanged candidate `dd1965e09e08f0fbfb883c2e49034d8d50c970d2dbba88653825e08c7cec4d06` failed the knowledge check. Direct reproduction (348 passed, one failed) showed that a standalone call sequence displaced a cited shipping rule when the overview had one slot. The inventory now keeps state transitions with their matching processes, then considers card citations before standalone sequences and guards. The regression covers one and two slots. Focused inventory checks passed (21). The candidate wrapper now reports up to 20 distinct selected pytest locations from the final 64 KiB of failed output, omitting parameter values and messages. Wrapper checks passed (6). The result remains local and the full candidate identity must accompany each subsequent run.

After the ordering fix, the knowledge suite exited 0 in 78.16 seconds. The wrapper rejected the run because `VALIDATION.md` changed during execution (candidate `b947edee2179` to `1184acffbf6b`). This shared validation log remains in scope for the identity check.

The second post-fix run also exited 0 in pytest (274.728 seconds, output SHA-256 `f63b0194d3db17f3fd8e4faa77677f07d1957748bc7a21f8eddc92f7f1c6a88b`). The wrapper rejected the candidate (`142cf390d92b` to `d855b380c330`) because seven source files and five tests changed across retrieval, scheduler, services, vision and VRAM balancing. F11 still requires an unchanged run after concurrent edits settle.

**Candidate binding:** `tools/release_check.py --bind-candidate --json` records
HEAD, index entries and physical tracked and untracked Git-visible content before
and after checks. This includes changes hidden by Git index flags. Internal
directory links are bound to their resolved targets. Links escaping the checkout,
submodules and unmerged paths are rejected. Six regression tests passed;
the external directory symlink test skipped on Windows without link privileges.
The checkout-bound run reported `unchanged=true` and failed physical tree checks
on existing ignored outputs. Ignored files, installed runtime, environment and
external services need separate evidence. This does not establish hosted CI.
The checkout-bound `--allow-installed` run returned `unchanged=true` but failed
the physical tree check on existing `desktop/target` candidate snapshots and
runtime databases. These outputs were left untouched. A clean release tree is
still required for release acceptance.
A temporary Git-visible source snapshot passed the static release checks with
3,482 files and zero errors. The checkout identity changed during the copy, so
this result is diagnostic only and cannot serve as current candidate proof.

**Local candidate checks:** `python -m tools.candidate_check --check qualification`
runs a named focused suite between two Git-visible candidate fingerprints.
It returns the check status, output digest, and candidate identities before and
after the check. A changed candidate still fails the run and exposes both
hashes. The same interface supports `laya` and `knowledge`.
Four runner tests passed. A qualification run passed with an unchanged
candidate. These local observations do not establish hosted CI, installed
runtime or physical hardware acceptance.

**Execution candidate-check follow-up (2026-12-19):** The five focused GCI and
verified-execution tests passed in 154.912 seconds (exit 0; output SHA-256
`32b61b3a699baeec800a6e8f2179f3353392c8237adde8c467fe5c774c473acd`). The
candidate wrapper correctly returned `success=false` and `unchanged=false`:
candidate SHA-256 changed from
`8f5f3f8ff7bf986cb9702f8964989c61c1f356aa12023fc95a2fac40f3bff927` to
`830402dc5f7303738ef524ee42e4f00111888c1cc9e105d7b044ca352eada173`. The audit
document itself changed during that run (SHA-256
`1804518f335e7d83a3020c1f8d0eb1e99876c9149f4288c21878c07575341b91` to
`277a3409129f0fddf071d319e6549c784622993468c3a457075ff282bbd4858c`, 2,933 to
2,940 lines). A fresh post-run candidate fingerprint matched the reported
after SHA. This confirms candidate movement during verification; it is not an
accepted unchanged-candidate receipt. Other concurrent changes are not ruled
out.

Broader non-slow runs stopped on failures. Follow-up fixes preserved debug
trace privacy, verified installer backup fixtures, and bound receipt tests to
an enrolled project and explicit revision. Completion now rejects attempts to
clear persisted blockers during completion and reports receipt snapshot errors
as a closed gate. The four affected test files passed 518 tests with two
host-specific skips. The receipt verification file subsequently passed 127
tests. Remaining suite coverage and hosted CI stay open.

**Classification:** STALE / CONFLICTING / NOT VERIFIED
**Impact:** High — test, install, and release evidence must be tied to the exact code under review.

`docs/FINAL_COMPLETION_PLAN.md` is dated Dec 11 and records a continuing checkpoint at `d32147a44403626bfb95bf2ae577f3bfc3305a17`, 136 commits ahead of its then-published base, with targeted tests/hosted CI and live acceptance not verified. The audit-time `HEAD=16de6a6789aee29580cbcae319bbc15db3881e35` is a historical observation, not the current checkout. The current root checkout is `HEAD=8649e5b73ab141836330957a65d64410159c2baa` and remains dirty. This audit did not establish which intervening commits changed acceptance-critical paths or carry forward their test receipts. Therefore Dec 11's claims and unbound intermediate receipts remain historical; broad current exact-head status is **NOT VERIFIED**.

The plan's own earlier cited Python/Rust counts are from other candidates and cannot be summed into a current pass. PR #13 itself says its full suite and exact-head hosted checks were outstanding; later PRs add stronger candidate evidence but still require their exact revision and subsequent CI fixes to be reconciled with current `HEAD`.

**Evidence:** [completion plan](FINAL_COMPLETION_PLAN.md), [public master audit](audits/2026-12-01-public-master-audit.md), [PR #13](https://github.com/Harfusha/local-ai-hub/pull/13), [PR #21](https://github.com/Harfusha/local-ai-hub/pull/21).

### F12 — Legacy cleanup and generated/provider surface parity have documented blind spots

**Current inventory check.** `tools/surface_inventory.py --check` exited 1
because the existing ignored JSON report was stale. Source inventory drift was
empty across 669 rows. An isolated render found 177 rows with changed evidence
or provenance and produced valid JSON with SHA-256
`ac331de1a1469b13675d48063086a6f1cfc86ccda0e979a4fad8c7df35db6cfd`.
The previous local report was preserved. External provider acceptance remains open.

**Installed console follow-up.** The disposable wheel check now launches all
five declared console wrappers using safe help or stdin contracts. The
Windows target-install layout is supported alongside the standard scripts
directory. At candidate `de25087600ed22fd76e456cb667f2ce67caa36ffae4193ab5a845df2d47ed32b`,
`python -B tools/knowledge_wheel_check.py` passed 49 tests and all five
wrappers with zero changed paths. Wheel SHA-256 was
`ebc15b6e007e8120bc484b1a15bfa73f165934144c82b7a5ec981dcf9b9f23b1`.
This verifies command startup and the selected safe inputs. External host
contracts and full dynamic reachability remain open. Later plan and document
updates change the checkout identity.

**Current inventory follow-up.** All seven provider bundles and 67 generated
documentation files matched their generators. The API coverage artifact had
two changed rows related to `features.py`. Regenerating only the JSON from
the current inventory produced SHA-256
`06ca976c94629830c1d8618554c2536e1f452ad6baf057f4fdd1347643adf989`.
The subsequent `python tools/surface_inventory.py --check` passed with
669 rows and no drift. This establishes current static parity for these
outputs. Runtime provider and external host acceptance remain open.

**Package checkpoint:** The package gate now rejects unexpected runtime files in
the wheel and stale Python modules in the source archive. A wheel built from a
temporary copy of the current source matched all 596 expected runtime files.
Eight packaging regression tests passed. A source archive built from the
required source inputs in a temporary directory matched all 833 required files.
The source archive check used a curated input snapshot. Full source checkout
packaging, installed runtime and external host acceptance still need evidence.
The wheel gate also compares console scripts with `pyproject.toml` and checks
that their target modules are included. A newly built temporary wheel matched
the declared scripts. The focused packaging suite passed 10 tests.
The wheel gate now also parses each console-script module without importing it
and checks that its target is a declared top-level synchronous function.
Missing, ambiguous, invalid and non-function targets are rejected. The focused
entry-point, packaging-assets and T19 contract checks passed 8 tests. This is
static evidence and does not establish installed command execution.

**Local report drift follow-up.** The Markdown report matched while the JSON
contained 188 changed evidence/provenance rows. The check now summarizes
changed row fields and metadata without printing report values. Invalid JSON
and serialization-only changes are distinguished. Six focused tests passed.
The prior ignored reports were copied and hash-checked in the system temporary
directory before regeneration. The regenerated reports passed `--check`
with 669 rows and no drift. All seven provider bundles, 67 provider documents
and prompt policy checks also passed. Dynamic reachability, migration origins
and external host acceptance remain open.

**Classification:** OPEN / NOT VERIFIED
**Impact:** Medium — text-search or one-directory scans can miss dynamic registration and generated/package surfaces.

The Dec 2 canonical-cleanup residual-gaps audit explicitly says its earlier scan covered only selected Python directories and direct references; it did not settle dynamic registration, string imports, plugin discovery, generated files/templates, scripts, frontend sources, schemas, fixtures, package manifests or external host contracts. It also names remaining verification of store origins/migrations, all HTTP/MCP/SDK aliases, provider/profile generated outputs, package reachability, historical test/document references and generator/migration parity. These are recorded as verification gaps, not proof that each area has a surviving defect.

PR #14 fixed and checked a substantial documentation/provider surface at its own candidate (including 121 maintained Markdown files and generated bundles), and PR #21 later reports 124 maintained Markdown files/681 API inventory rows at a different candidate. These snapshots do not establish parity for the current dirty checkout.

**Evidence:** [canonical cleanup residual gaps](audits/2026-12-02-local-ai-hub-cleanup-residual-gaps.md), [PR #14](https://github.com/Harfusha/local-ai-hub/pull/14), [PR #21](https://github.com/Harfusha/local-ai-hub/pull/21).

**Incremental verification checkpoint (2026-12-16):** Existing dirty `tools/surface_inventory.py` changed the static contract-gap schema and now emits schema version 3; its tracked `docs/API_COVERAGE.json` did not match that source while `docs/API_COVERAGE.md` did. Preserved the generator change and regenerated only its declared documentation outputs with `python tools/surface_inventory.py --write-doc --task-id task_audits`. Follow-up `python tools/surface_inventory.py --check` passed: **672 coverage rows, no drift**. `python tools/check_provider_assets.py` passed all **7** bundles; `python tools/sync_provider_docs.py --check` checked **74** files with **0 stale**; `python tools/sync_prompt_policies.py --check` passed. `tests/test_surface_inventory.py`, `tests/unit/test_surface_inventory_coverage_artifacts.py`, and `tests/test_provider_documentation_sync.py` — **759 passed in 251.62s**. These checks close current source-to-artifact/provider parity slices only. Package reachability, dynamic registration, migration/store origins, historical references, and external host contracts remain open; F12 stays in progress.

**API parity follow-up:** Adding the business-logic refresh action initially
caused coverage drift. Regenerated the two declared API coverage documents with
the inventory tool. The write check reported 673 rows and no drift. External
host contracts and package-wide acceptance remain open.

**Current regeneration:** The API JSON and 15 provider reference/manifest
outputs had drifted. The declared generators refreshed them. API coverage
passed with 673 rows; all seven bundles, 74 provider files and canonical
prompt policies now match their generators. External host activation remains
unverified.

**Console reachability gap — current source review:** At HEAD
`8649e5b73ab141836330957a65d64410159c2baa`, `pyproject.toml` declares six
console scripts, including the dirty-worktree business export script. The
reachability analyzer accepts file entrypoints and seeds only from names used
in each entrypoint file; it does not resolve `[project.scripts]` module and
callable targets or seed those callable symbols. `tests/unit/test_reachability_analysis.py`
still expects a discovered `main` function to be unreachable, and the current
package tests check declaration and packaging rather than analyzer roots. This
can report shipped console functions as dead code. Fix and targeted regression
validation remain open; no source or test was changed during this review.

## PR register: what merge status does and does not establish

The GitHub API returned 29 PRs on 2026-12-18, with 4,368 changed-file entries. Head ancestry is measured against local committed HEAD `8649e5b73ab141836330957a65d64410159c2baa`. Changed-file counts include historical and deleted paths. Audit relevance remains scoped to the evidence below. The full diff of every commit was not reviewed.

| PR | Observed state | Audit relevance | PR head | Changed files | Head in local HEAD |
| --- | --- | --- | --- | --- | --- |
| [#1](https://github.com/Harfusha/local-ai-hub/pull/1) | Merged | Historical Windows install/runtime change; not current installer acceptance. | `41da87a803d8752e7601bce96535232d7fd59e1a` | 41 | yes |
| [#2](https://github.com/Harfusha/local-ai-hub/pull/2) | Closed unmerged | Managed restart behavior has current focused regression coverage. Git patch comparison found three unmatched commits, including an obsolete config backup. | `b3fdd98bb13983ca7b5f6d21b2abdf040ab57136` | 280 | no |
| [#3](https://github.com/Harfusha/local-ai-hub/pull/3) | Closed unmerged | No description. Two unmatched patch IDs include a config backup and a broad 16-file fixes commit. Current behavior needs scoped review. | `2f5e6d0bc59cc9b93cbb71a3ebce4a245d6eb11d` | 332 | no |
| [#4](https://github.com/Harfusha/local-ai-hub/pull/4) | Merged | Historical Antigravity setup hardening. | `8ea7a5b7acfb61f8d8d7654042187a1abe6accc2` | 12 | yes |
| [#5](https://github.com/Harfusha/local-ai-hub/pull/5) | Merged | Historical 5.1.0 acceptance record. | `8f05822132f6445f6b2aeac38f33297a7cce6739` | 4 | yes |
| [#6](https://github.com/Harfusha/local-ai-hub/pull/6) | Merged | Historical installation provenance record. | `9aa416e98f7f338a78f213735d1af636265f3cda` | 3 | yes |
| [#7](https://github.com/Harfusha/local-ai-hub/pull/7) | Merged | Historical compact status contract. | `205489873fab1239b8f5fd0bf3c5af5cb66f5b36` | 4 | yes |
| [#8](https://github.com/Harfusha/local-ai-hub/pull/8) | Merged | Fifth audit remediation; later audit rounds still exist. | `36e0b6983979ee921b03ac2c138d0ba4e0c534f6` | 27 | yes |
| [#9](https://github.com/Harfusha/local-ai-hub/pull/9) | Merged | Explicitly incomplete V4; major business-intelligence acceptance remains open. | `723238125f90aed2a9bd535acf07d72b428fed81` | 73 | yes |
| [#10](https://github.com/Harfusha/local-ai-hub/pull/10) | Closed unmerged | Not the landed desktop implementation; later #12 integrated desktop work. | `973d501e60c4c0ee54243070bc28628881e50381` | 0 | yes |
| [#11](https://github.com/Harfusha/local-ai-hub/pull/11) | Merged | Its body said draft/incomplete and left graph, receipt, accessibility, provider measurement, final tests/CI open. | `566d697cb89eca6a4a2db75de31001232ec92352` | 509 | yes |
| [#12](https://github.com/Harfusha/local-ai-hub/pull/12) | Merged | Extensive VEE implementation; body retains bounded/declared semantics and explicit non-proof boundaries. | `33196c93f7412c4369812ef9176ed7f558659730` | 638 | yes |
| [#13](https://github.com/Harfusha/local-ai-hub/pull/13) | Merged | Consolidation repairs; body said full suite and exact-head CI outstanding at that candidate. | `c4aa2eb4423788d1d049f5bef2826047715830ae` | 500 | yes |
| [#14](https://github.com/Harfusha/local-ai-hub/pull/14) | Merged | Documentation/provider sync evidence applies to its cited revision. | `3f20828123a0764f8076e6c2c9ece349790873fb` | 175 | yes |
| [#15](https://github.com/Harfusha/local-ai-hub/pull/15) | Merged | Strong WSL/Windows/desktop evidence on candidate `6278532f`; does not prove later `HEAD`. | `6278532fddfa7188a1a4a3be2efa25114754c59a` | 85 | yes |
| [#16](https://github.com/Harfusha/local-ai-hub/pull/16) | Merged | Planning-only profile-aware design; no runtime change in that PR. | `428396b7f6e2ae63152669e04119a0077872176a` | 2 | yes |
| [#17](https://github.com/Harfusha/local-ai-hub/pull/17) | Merged | Body explicitly says incomplete and no current green CI or real hardware qualification. | `13e3b361eacba930c00a0c03553c05382afdde51` | 226 | yes |
| [#18](https://github.com/Harfusha/local-ai-hub/pull/18) | Merged | Repairs known runtime/desktop/install defects; does not by itself close later acceptance. | `78973dcfefe085b9c2073573ec4574ec1d9a802f` | 82 | yes |
| [#19](https://github.com/Harfusha/local-ai-hub/pull/19) | Merged | Strong cross-platform installer/desktop CI on its candidate; actual current-user migration/recovery remains separate. | `cb6bf367cff81e6462b22dc9a7b5b92a4adfbf7a` | 61 | yes |
| [#20](https://github.com/Harfusha/local-ai-hub/pull/20) | Merged | Expands native dashboard parity; accessibility and actual host/runtime acceptance remain separately gated. | `8abe0dc64852debcfabb8c136ac401a0fb3bc206` | 122 | yes |
| [#21](https://github.com/Harfusha/local-ai-hub/pull/21) | Merged | Broad qualification/runtime changes; latest described CI follow-ups were still pending, and hardware measurements remain host-bound. | `d90ce45f17de7e85ef03b4a4e91edc6faed64ee7` | 291 | yes |
| [#22](https://github.com/Harfusha/local-ai-hub/pull/22) | Merged | Integration body still says full cross-platform CI, real OpenCode inference, model/hardware qualification and capability/cache/live Hub acceptance were open at its candidate. | `4fa15cf0d2975b27220175452ad3038c22361e35` | 530 | yes |
| [#23](https://github.com/Harfusha/local-ai-hub/pull/23) | Merged | Reports actual Windows CUDA/Laya inference and idle unload; clean CUDA wheel install, native-window click-through and release/install excluded. | `db41cb695e45782b78e6d475032b4c2175ad6649` | 13 | yes |
| [#24](https://github.com/Harfusha/local-ai-hub/pull/24) | Merged | Adaptive execution integrated; exact-head Windows full suites, active install/live migration/restart, performance, signing/notarization remained open or unverified. | `484bf545ad580e65d181f702ccd22646eaed56dd` | 104 | yes |
| [#25](https://github.com/Harfusha/local-ai-hub/pull/25) | Merged | Native navigation/accessibility changes; interactive product review unverified, exact-head CI was still in progress in the recorded body. | `8c2d6a20d8021a006969e9a183758419ce445412` | 6 | yes |
| [#26](https://github.com/Harfusha/local-ai-hub/pull/26) | Merged | Response-budget contract tests; exact-head full CI still had three jobs running and an unexplained Windows warning, and live performance reproduction remained unverified. | `b2668faceeaf9ba1204402f3fc16a20828d62efe` | 38 | yes |
| [#27](https://github.com/Harfusha/local-ai-hub/pull/27) | Closed unmerged | Test-only head is an ancestor of local HEAD. Its three test areas passed 10 focused checks. #28 exact-head CI was cancelled. | `2fcf456843411ef89846232c8af6bdf8b1b3f1bc` | 3 | yes |
| [#28](https://github.com/Harfusha/local-ai-hub/pull/28) | Merged | Explicitly ran no local validation; exact-head CI and native desktop jobs were cancelled; live Hub/MCP, GPU/model, GUI and installed platform acceptance open. | `26e02a07e98a909ea525543383295082f1261202` | 188 | yes |
| [#29](https://github.com/Harfusha/local-ai-hub/pull/29) | Merged | Windows affected suite (329 passed, 4 skipped) and CRLF provider checks passed; hosted CI and installed-platform acceptance explicitly open. | `dbe2620dde3eb7f43b79715f27e0464b47ceff89` | 19 | yes |

## Consolidated next closure conditions

Use the existing unified plan `plan_e2840d6c5f47` and its inventory/audit tasks; do not create a second backlog or mark items complete from this document. The practical closure work is:

1. Reconcile all current plans, owners, duplicate tasks, revisions, and links with the supported planner API; repair the empty board/query discrepancy and publish one current inventory.
2. For each open feature area above, map the exact requirement to its existing plan task and current source owner. Preserve distinct `OPEN`, `BLOCKED`, and `NOT_VERIFIED` states.
3. Close business-logic generation acceptance with realistic arbitrary-project fixtures: deterministic and semantic process/entity/rule/state extraction, code/test relationships, source citations, changed-file invalidation, review/correction lifecycle, bilingual coverage, and false-positive/recall evaluation. Keep unsupported dynamic semantics explicit.
4. Close VEE/GCI lifecycle with independent clones/worktrees, migration interruption/restart, stale writer, CAS/conflict, rollback, private-state exclusion, real host Stop handoff, and exact-tree receipts.
5. Re-run only the authorized, bounded candidate checks needed by the owning task; attach evidence to the exact current revision. Do not transfer receipts from `d32147a`, `6278532f`, or earlier candidates to `16de6a6` without proving identical relevant source/tree.
6. Reconcile platform install/update/recovery, native desktop accessibility, generated provider/API surfaces, Laya/model qualification, and support-export workflows on their actual target environments or retain a precise `NOT_VERIFIED` gate.

## Preservation and validation note

### Non-slow suite checkpoint

The Windows non-slow run on a separate temporary volume completed with 24,030 passed, 132 failed and 151 skipped. The rollback and Antigravity suites were excluded from that run and checked separately. Rollback passed on the system volume with 67 passed and 7 host skips. Antigravity passed with 42 tests. The rollback guard failed closed on the alternate volume.

Follow-up changes aligned packaged defaults, fixed static JSON and lint violations, corrected surface inventory ownership and regenerated the inventory with 674 rows. Focused RAG policy, installer recovery and inventory checks passed together with 753 tests. These runs overlap and do not establish a clean full-suite result. Remaining failures require individual triage, including runtime identity, generated guidance and platform-sensitive tests. Hardware qualification, installed-runtime acceptance and hosted CI remain unverified. The plan task `task_audits` remains in progress.

### Validation checkpoint

The non-slow suite exposed stale preprocessing phase fixtures, a benchmark cache-key mismatch, missing Ollama fallback preparation, and outdated public response audit entries. The fallback now requires confirmed load and fresh matching residency. Focused runs passed 103 preprocessing tests, 94 surface benchmark tests, 230 command/surface/llama tests with 16 host skips, and 77 model-preparation/llama tests with one host skip. These overlapping runs are not a full-suite result. Remaining non-slow coverage is being checked separately. Real GPU, installed-platform and hosted CI acceptance remain open.

A later segment found internal exception text reaching debug trace storage and cancellation reported as preemption. Both paths were corrected. The affected regression tests and scheduler/RAG suites passed. Windows service probe fixtures now use the current startup arguments, with all 52 service uninstall tests passing. The wider suite continues in segments because earlier runs stopped at failures.

The audit baseline was `16de6a6789aee29580cbcae319bbc15db3881e35` on `master` with existing dirty work. Current HEAD is `44ba0274`. Existing unrelated changes were preserved.

Follow-up fixed CPU embedding preflight admission and route-specific regression fixtures, synchronized provider snapshots and API coverage, and reviewed the rerank response contract. Focused acceleration, embedding, provider and guidance checks passed (68 tests). Python lint, documentation checks (131 files), and the agent surface audit passed. Earlier non-slow run had 132 failures before follow-up fixes; a clean full-suite result is still unverified.

Volume C: reported zero free bytes during a separate active `pytest --run-all` process. The Hub plan request failed with `request_journal_unavailable`; `task_audits` remains in progress. Do not edit plan storage directly. Hardware, installed-runtime and hosted CI acceptance remain open. No deployment or publication was performed.

### Source transition checkpoint

F1 remains in progress. Preprocessing now publishes source-bound rule candidates and bounded process fragments for explicit state changes in Python, JavaScript, TypeScript, TSX, C# and Java. The generated fragments are interpretations of observed branches and require review for domain meaning. Missing parsers, changed source digests and unauthorized roots fail closed. Human edits remain protected.

Focused business generation, source parsing, refresh, projection and evaluation checks passed 134 tests. Python lint, agent surface audit, documentation checks and selected diff checks passed. The Hub plan task `task_audits` remains in progress at revision `1d7fee6418591a1e02cfa0cbb9c7b0475848e6ff3d891b332252c1950e6ffd40`. A separate full test run is active; its results require candidate reconciliation. External acceptance remains open.

### Business flow and desktop checkpoint

F1 remains in progress. Source observations now include separate bounded process fragments for explicit state changes in Python, JavaScript, TypeScript, TSX, C#, Java, Go, Rust and C++. Each fragment retains its source citation and requires domain review. Successful parser observations are cached by source content, and failures remain retryable. Project drafts include source observations even when a file card is unavailable or model-generated. The desktop previews the flow and preserves it when opening a review draft.

Focused Python business checks passed 143 tests. Desktop Knowledge tests passed 53 tests on Windows using the offline Cargo cache. Test fixtures now explicitly close the installation gate for isolated UI scenarios. Python lint, agent surface audit, provider synchronization, API inventory and documentation checks passed. The separate full Python run began before these changes and cannot establish exact-candidate acceptance. Independent semantic review, full current-candidate CI and installed-runtime acceptance remain open. The Hub plan task `task_audits` remains in progress at revision `b2d6a55b141a670484746877f4c7d8f942af0e189f1432e1bd74c959492c3c7f`.
### Desktop validation checkpoint

The full Windows desktop Rust suite passed 1,251 tests with 3 ignored on the
current working source. Test fixtures now explicitly represent a ready desktop
and hold transport requests until a test supplies a receipt. Production
transport and installation checks remain active. Compact overview rows handle
long values, wide rows retain aligned state labels, and request details expose
the safe request ID. This is source-level test evidence. Installed desktop,
accessibility with a real screen reader, and live Hub acceptance remain open.

### Python and inventory validation checkpoint

The full Windows Python run reported 25,241 passed, 177 skipped and 28 failed.
It started before subsequent source changes. After fixes, all 28 failed cases
passed in a serial targeted rerun. A full rerun against the final working
candidate remains unverified. Some earlier failures involved concurrent source
changes or host-specific test assumptions.

The fixes cover rollback handle permissions, SQLite index size estimates,
model identity and embedding cache fixtures, cancellation reporting, Windows
temporary paths and surface inventory source selection. The inventory now uses
the checkout's source ahead of an installed package. The 674-row inventory,
agent surface audit, provider synchronization, Python lint, documentation checks
and whitespace checks passed. The Windows desktop suite passed 1,251 tests
with 3 ignored. These checks do not establish installed-platform, hosted CI,
real hardware or independent semantic acceptance.

The Hub plan task `task_audits` remains in progress at revision
`552a4fd5e104dff62e774670857da6fdda95dc1e57b99b504e6928c611cbd5f4`.

### Final-candidate rerun interruption

A stable-source Windows full-suite rerun with two workers reached 61% and
reported failures before it was stopped. Free space on C: fell below 0.5 GB
and briefly reached a few MB. The run did not produce a final failure report.
The log is retained on D: in `python-final.log` under the desktop-check evidence
directory. The cause of the C: pressure is not established. The checkout has
large operational SQLite files and an independently running Hub service.
No operational data was removed or modified intentionally. Exact-candidate
full-suite acceptance remains open pending sufficient disk headroom and
isolation of test writes from the installed service.

Test sessions now provide a temporary home configuration for subprocesses
that remove `LOCAL_AI_CONFIG`. This prevents the ordinary default lookup from
selecting the installed home configuration. A subprocess regression and 26
related plan, model and inventory tests passed. This does not establish that
all subprocesses are isolated or that the interrupted run caused disk pressure.
The active plan revision is `59dc3d54a6dc5d7fab2ff44b83c68e14a438e6255a4e78f67110a4f1c677b3bf`.

### Followed record history checkpoint

F1 now compares Git-detected renames against each commit's first parent,
following historical paths through multiple renames. Each side must validate
as a canonical record in the same project and pass privacy checks. Cross-kind
changes and unavailable baselines remain unavailable. A changed record ID is
flagged in the API and Czech/English desktop view. Rename detection remains
subject to Git's 50% similarity threshold and local ancestry.

Five focused history tests passed, including repeated renames and rejection of
a private parent. The knowledge suite previously passed 57 tests before the
last privacy regression was added. Rust syntax and static checks passed.
The changed desktop rendering test passed, followed by the full Windows
desktop suite with 1,251 passed and 3 ignored. Cargo outputs and temporary
files were directed to D:. The full Python rerun remains incomplete. The
active plan revision is
`ae191bbe8c356dbc8bc49552cac9a6ad0ae7f4357456cee5d42d263edd882359`.

### Returned decision checkpoint

F1 now extracts direct comparison, logical and conditional return expressions,
including explicit boolean returns in branches, from Python, JavaScript,
TypeScript, TSX, C#, Java, Go, Rust and C++. Results retain source quotes and
digests and remain unreviewed interpretations. Python analysis reuses one
verified AST across guard, decision and transition extraction. Project prompt
version 8 queues existing project cards for refresh through inventory.

The focused preprocessing, knowledge, HTTP, parser and isolation suites passed
212 tests. Two retry fixtures were corrected to represent the actual cooldown,
and an expired-cooldown case was added. API coverage was regenerated with 674
rows. Real domain precision and recall, live project acceptance and a clean
full Python run remain open. The active plan revision is
`3ba5db2214a19e5786476bbea219d62140cc7e44567c9aa43e5ef3e3b380c227`.

### Existing project publication checkpoint

Authorized shared projects now scan indexed source paths in batches and
publish source-bound rule/process candidates through the existing protected
writer. The scan persists its cursor with a compare-and-swap on the project
card. Authorization loss stops publication. A subsequent project refresh can
resume after access returns. Model availability is unnecessary for this scan.

The focused suites passed 213 tests. An integration regression also checks
batch continuation, authorization loss and restoration, and publication to the
knowledge store. The scan records attempted traversal, and source freshness,
human edits and writer authorization still govern individual publications.
Live DRD-OS acceptance and independent semantic evaluation remain open.
Active plan revision `fa9e3620da696f6979fbf82042316efbaaf42687131f7962e8e0c8e9a013e813`.

Knowledge now displays indexed-path scan progress and authorization waits in
Czech and English. The full Windows desktop suite passed 1,251 tests with
3 ignored on the updated source. The 51-test business/HTTP subset passed after
the display change. The 674-row API inventory and static checks passed.
Current plan revision `d9452a5e718ab2fdd838aa544977ad302c226a0cb7577796179274c1bb19c18f`.

### Publication failure checkpoint

Source publication now propagates writer and parser failures. The scan keeps
the failed path pending, exposes an incomplete status, and resumes through an
explicit project refresh. Existing reviewed records remain protected. The
50 focused business-source tests and the 674-row inventory check passed.
The latest desktop full runs each reported eight layout failures, including
with one test thread. Navigation layout changed during this work, so the
earlier passing desktop run does not establish current acceptance. Layout
regressions and candidate-bound full validation remain open.

Current plan revision `7947a3f56053418a3d14cb3fb8c92601950cf11c17e0fb0b050039c440c5dc4b`.

### Indexed source revision checkpoint

Source publication scans are bound to the index inventory revision. Changed
inventories restart the bounded scan, including paths before its old cursor.
Oversized files are counted as skipped and leave the result partial. Stale
source digests and unavailable parsers stop publication at the affected path.
The focused business-source suite passed 50 tests, including revision changes,
oversized files, and failure recovery. Desktop navigation changes are still
under active validation. The last full run had six layout failures, and the
Knowledge layout regression now passes its focused check.

Current plan revision `be2e67fd99b78d927be096047d34d297bded199b083fe6e9a4a8f995265272ae`.

### Source observation coverage checkpoint

The per-category observation limit increased from four to sixteen. Rule
publication is batched within the source locator and writer bounds. AST line
hints resolve repeated quotes against the exact source digest. Files reaching
the observation limit are reported as potentially incomplete in Knowledge.
The focused suite passed 52 tests, including repeated quotes and multi-batch
publication. The 674-row inventory and static checks passed. Desktop validation
is running against the updated navigation and status display.

Current plan revision `29cef78a434d9b098b08afaf288ed8b4122392548951194759e61514aa77f1cb`.

Desktop validation subsequently passed 1,251 tests with 3 ignored on the
updated source. The full Python suite is running with temporary data on D:.
Live installation, provider and independent semantic acceptance remain open.
Current plan revision `e6f7c6ab8c8aacffd4fb63489d371c814a6407ab934213e58f980173f286194b`.

### Python regression triage checkpoint

The broad Python run reported 25,324 passed, 91 failed and 161 skipped.
Source changed during that run, so it does not certify the current candidate.
Focused reruns covered 87 still-existing cases, with two live test groups
excluded. After fixes, 77 passed and 10 failed. The remaining cases were
reviewed against current contracts. The subsequent focused run reported
80 passed and one assertion failure, followed by a Windows interpreter
shutdown error. The corrected skeleton routing tests passed separately.
The API inventory was regenerated with 674 rows. A new four-worker Python
run excludes the OpenCode pipe and IOCP live groups. Live host acceptance and
current-candidate validation remain open.

Current plan revision `a6889eb574a02d7428f4d6d65cbbe7d8e3e902d034400d2aef7a125799b5c30a`.

### Broad Python recheck

The four-worker run finished with 25,396 passed, 11 failed, 164 skipped and
67 subtests passed. OpenCode pipe and IOCP live groups were excluded. The
checkout changed during the run, including provider snapshots and test
contracts. This result is not current-candidate acceptance.

Provider snapshots were regenerated from canonical sources. An unused watchdog
variable was removed, MCP accounting shutdown wakes its worker, and stale
Laya and local-budget fixtures were aligned with the current contracts.
The affected parallel selection passed 140 tests with one Windows worktree
cleanup failure. Its isolated rerun passed, and the fixture now enables Git
long paths. The worktree and stabilized throughput checks passed together.
Accounting regression checks passed 33 tests. A clean full-suite result for
the final candidate remains unverified.

Current plan revision `2814fc19123f2edd1a9b7afef048392f54c370963417d85621b2e332323e653a`.

### Focused candidate and Windows acceptance

The focused knowledge, qualification and Laya checks passed against unchanged
Git-visible candidate `f2d15ccb19ba4e8f9c023fad234a5146f30e4862f6c06f9767c08995cf36a9ad`
at HEAD `689d2845`. This is local focused evidence for that snapshot.
Windows OpenCode pipe and IOCP tests passed separately with 28 passed and one
explicit live-status skip. Python lint, 131 maintained Markdown files, seven
provider bundles, prompt policies and the 674-row API inventory passed.
The final broad Python recheck follows the regression fixes. Installed,
hosted and independent semantic acceptance remain open.

Current plan revision `2ba05197a96a29b047f3358f89f407a1e20f9d3ac6b4528c6be884997cbe252b`.

### Watchdog test and desktop recheck

Desktop tests passed 1,251 with four ignored. The subsequent broad Python run
reached 99% and was interrupted after a watchdog fixture entered an unbounded
loop. Its fake shutdown now bounds iterations and advances the test clock.
The focused watchdog tests passed. The interrupted run has no final failure
summary or candidate receipt. A verbose rerun will retain individual test names.

Current plan revision `b0359af74607d9fff4dae29187d70b11a690b0ab2418ef9234abb44052549975`.

### Verbose regression recheck

The verbose run reported 25,409 passed, 48 failed, 168 skipped and one
collection error. Its candidate changed during execution. Most failures
involved changed contracts and stale test doubles. The current failed-case
selection passed 47 checks with one Windows path-length failure. That fixture
now enables Git long paths and its rerun passed. Duplicate test module names
were resolved while preserving the test contents. Laya checkpoint hash
overrides now replace inherited manifests as a unit, including an explicit
empty manifest. Focused configuration and setup checks passed.

The full final candidate still requires validation. Live Windows and desktop
results remain separate from this Python run.

Current plan revision `93cf4e06aa7e6a8a6b15d47916fb7af79bfc08a5b34cadbf478b4e04c97ba1c7`.

### Broad regression and recovery

The broad Python run passed 25,443 tests, failed seven, skipped 160 and
reported one collection error. The candidate changed during execution.
The failures included retired hook expectations, Windows Git path limits
and transient SQLite projection contention. The hook tests now cover the
current non-blocking Stop and prompt behavior. Projection rebuilds retry
transient database locks, and routine task snapshots accept null while
verified tasks still require a nonempty snapshot.

The affected selection passed 89 tests with one platform skip. All 25,666
tests now collect. Python lint, documentation checks and API inventory pass.
A fresh broad candidate run remains necessary. Installed upgrade and rollback,
hosted CI, live model qualification and independent semantic acceptance remain
open.

Current plan revision `b60049081c9356d0d50c58995f8569d24877c8b462cb6e0866022b15283cdddb`.

### Stable-contract regression selection and live CPU probe

The next broad run reported 25,401 passed, 78 failed and 163 skipped.
Its candidate changed during execution. After correcting routine versus
verified task fixtures, scoped snapshot handling, manifest checks and a
context-handler indentation error, all 78 failed nodes passed in a focused
rerun. This is separate evidence from the broad run.

An opt-in isolated CPU probe used the installed `qwen2.5-coder:3b`.
One test passed and two failed. The enrichment fixture did not produce a
model card, and the isolated HTTP run could not complete its RAG phase
without a cached sentence-transformers snapshot. No model was downloaded
or qualification gate bypassed. Live preprocessing acceptance remains open.

Current plan revision `d1f5103a8c36d2d81234c3d9fe849540dcd764efdd5482c7f0976e74ff35642a`.

### Broad candidate and final regression selection

The broad Python run passed 25,484, failed nine and skipped 164. The
Git-visible candidate changed during execution, so this is not an immutable
candidate acceptance receipt. Five failures were stale privacy configuration
fixtures, two assumed host memory admission in parser unit tests, one used an
invalid telemetry buffer fixture, and one packaged SDK smoke observed source
changes during its build. The affected log, parser and telemetry suites now
pass 85 tests with one platform skip. The isolated packaged SDK smoke passed
on recheck. These checks do not establish a clean full-suite result for one
unchanged candidate.

Python lint, documentation checks, provider and prompt policy checks passed.
The API inventory was regenerated from current source and its 674-row check
passed. Installed upgrade and rollback, hosted CI, multi-clone acceptance,
independent business-domain review and qualified model/device execution
remain unverified. The goal stays open pending that evidence.

Current plan revision `5f1b598c440639ca910612b772ddbebab2ff6f074115e3d88db67415d508f965`.

### Isolated CPU inventory follow-up

The opt-in CPU test now uses the actual source bytes and a real scheduler
for capacity admission. Its isolated Ollama instance returned an empty model
inventory, although the existing default Ollama service lists the requested
model. The worker deferred enrichment and retained the deterministic stub.
Setting the standard local model directory for the isolated process did not
resolve the discrepancy. No model was pulled and no admission rule was bypassed.
The isolated runtime's model-store visibility needs investigation before this
test can establish live synthesis. The test now reports the worker error.

### CPU model execution follow-up

The empty inventory was caused by pytest's isolated `HOME` and `USERPROFILE`.
Setting `OLLAMA_MODELS` to the existing model store before pytest restored
visibility without pulling models. The live test now uses real CPU admission,
fresh native samples and an 8192-token context. Its previous 4096-token
context could not fit the default output and reserve. Background execution now
returns a structured, terminal `context_budget_exceeded` error for that case.
The focused background GPU suite passed 25 tests.

The 3B model reached inference once but its card failed validation. Later
attempts were denied by actual host memory pressure. A separate 0.5B probe
returned an unrelated purpose and an ungrounded process flow, which were
rejected. Neither result establishes qualified business synthesis. The live
test captures the model response and worker error for this synthetic fixture.
No competing workloads were stopped and no admission gates were bypassed.

Current plan revision `5e96bc357d77bf8ae6609bb192f40c9c7ff6fdfbe8aec6ad05f122e6113087c6`.

### File-card contract and live inference

The live 3B response exposed a model-generated confidence value far outside
the allowed range and copied deterministic provenance from the baseline.
File-card generation now omits both fields from the model schema and baseline.
The host assigns draft provenance after checking source evidence. Prompt v11
and schema v9 bind qualification and cache identity to the changed contract.
The 3B file-card inference test passed on the installed local model. The
focused preprocessing, qualification, capability and GPU suites passed 285
tests. Lint, documentation and API inventory checks passed.

The opt-in live test now separately exercises project business-logic
synthesis from seeded, source-cited evidence. Its first attempts were denied
by real RAM admission. Project-level synthesis remains unverified until that
test passes. Set `LOCAL_AI_TEST_PREPROCESS_CPU=1` and point `OLLAMA_MODELS`
at the existing model store before pytest, whose home directory is isolated.
The test never downloads models. `LOCAL_AI_TEST_PREPROCESS_MODEL` selects an
alternative installed model for diagnostics.

Current plan revision `54228e7df79b2c35d7eb60a743c3e89e5106f2ecdfab14640610a5aff41b0379`.

### Project synthesis budget and output validation

The project background path now uses a bounded task-sized output budget when
no caller budget is supplied, while preserving explicit budgets and operator
limits. Project claims use short request-local citation IDs mapped back to
source evidence. Malformed prose and claims without lexical source overlap
are rejected. This check provides no independent semantic verification.

A live 3B project run returned malformed summary text. Source candidates
remained available, but a generated project draft was not established.
The generation schema now places bounded rules and processes before a short
summary. Prompt v11 invalidates the previous generation cache. The next live
attempt was refused by the host memory admission gate. No gate was bypassed.
The focused preprocessing, query, qualification, capability and GPU tests
passed 297 tests. Live project acceptance remains open pending a successful
admitted run and independent semantic review.

Current plan revision `301664b4a8199344593e7a4a6fae624c1f39e656b1ad6cf324b0d2ec096ab8cb`.

### Rust match observations and project-page lifecycle

Read-only checks on two current DRD-OS Rust files found no observations
before the change. The parser now records bounded match-arm observations,
including the expression where it fits the source quote. Each observation
remains an unreviewed interpretation. The same two files yielded eight
source-bound observations through the project evidence path. Their hashes
remained stable during the initial read-only check. No DRD-OS files were edited.

Project prompt v12 and source-scan v4 refresh the affected cached work.
The live CPU test now advances the page-synthesis lifecycle and checks the
public source-page projection. A separate stubbed integration test passed.
The focused run passed 299 tests with two opt-in live tests skipped.
Lint and the 674-row API inventory passed. This does not establish
domain-wide DRD-OS coverage or independent semantic acceptance.

An additional read-only check on six DRD-OS server files returned 18
match observations. All quotes matched the source bytes and all six file
hashes remained stable during the check. The parser regression selection
passed 33 tests. These observations describe syntax and require domain review.

Current plan revision `f948547a8845a10799f7538a2a01c07520cf4289f3696ec675275c570001410c`.

### Source candidate labeling and citation bounds

Source-only rules and processes now carry `source_candidate=true` consistently,
including when no model draft exists. Project prompt v13 refreshes cached
drafts. Rust match observations require the arm pattern and arrow in the
bounded quote. The focused run passed 333 tests with two opt-in live tests
skipped, followed by five passing targeted quote and label checks.
The API inventory and lint passed. Live model and domain acceptance remain open.

Current plan revision `88d79fb6ae908fd4d9dc27dd56b27b7e9f90ac1a97f83d965512f163c3c0f3de`.

### Direct switch returns

The source parser now records direct switch-case returns for JavaScript,
TypeScript, C#, Java and Go. It preserves the case label and return in the
bounded quote. Fallthrough and nested returns are excluded. Project prompt
v14 and source-scan v5 refresh the affected caches.

The focused run passed 340 tests with two opt-in live tests skipped.
Seven switch-specific tests passed, including labels containing colons and
fallthrough. Lint and the API inventory passed. Live model synthesis and
independent domain acceptance remain unverified.

Current plan revision `4d0041cd53a895ed6968bf35ddcc2158019efe441e9ad0618e25ce296d9ca337`.

### Live CPU lease and project citation constraints

The v14 live model run produced malformed summary and citation text. It also
exposed a CPU lease conflict after the model became resident. The worker now
retains the original reservation size while rechecking admission, and requires
confirmed stop and release if the new estimate exceeds that reservation.
Regression tests cover both paths.

Project prompt v15 restricts citation IDs in the generation schema to the
aliases actually supplied. Its live test was denied by host memory pressure,
so the new schema has no live acceptance receipt. The focused run passed
343 tests with two opt-in live tests skipped. Lint passed.

Current plan revision `bca5ae87bfbd4ac167f183e9c04cacea081464f333d35c6fdacf3a55e31846fa`.

### Observation coverage limits

Match and switch traversal now continues to the per-category observation
limit. Project coverage flags files that reach a category limit as potentially
truncated. Such pages cannot claim complete coverage. Project prompt v16
and source-scan v6 refresh affected results.

The focused parser and preprocessing run passed 154 tests with two opt-in
live tests skipped. Lint passed. Host memory was 0.54 GiB available at the
readiness check, so live inference was not attempted. Larger source files
can still require further bounded analysis.

Current plan revision `aad03a15830523403f4cbfdc8fecc1f6ebb5d7731bd9ca7889308ff4c710e0ff`.

### Plan inventory recheck

The supported plan APIs returned 45 plans and 201 tasks. All plan revisions
and task statuses matched the reconciliation document. Exact task-ID queries
recovered 34 entries omitted from compact board columns. Two task IDs occur
in distinct plans. The GCI entries have overlapping scope and remain active;
the two `task_verify` entries cover different work. See the reconciliation
document for plan-qualified identities. This check establishes board
consistency, with acceptance and ownership still requiring separate evidence.

Current plan revision `66310b04fb389f379df0c92bae7301078167901cb5cebcda147013c7978d87c3`.

### Isolated wheel and release hygiene

A wheel built from a temporary copy of the Python package and wheel inputs
installed into an isolated target without network access. Console entry
points imported successfully. Installed Rust/TypeScript evidence extraction
and citation-schema smoke checks passed. All 600 Python files in the staged
package were present in the wheel with matching hashes. The wheel SHA-256 was
`2d7aedc64260bd86ccb1cd90fa117407adc143bad576e5566875899d8521d562`.
This was a staged wheel smoke, using dependencies already present in the
development environment. Installed upgrade and rollback remain unverified.

`release_check.py --post-test --allow-installed --bind-candidate --json`
reported an unchanged candidate `c658522fde09e592e49000959f20e9e56000328a7ebbedae95504f63bb9fd289`
at HEAD `ce37ccc87ce26bb6154ad96f543d4f1edc852265`. Eight of nine checks
passed. Workspace hygiene failed on 94 payloads under `desktop/target`,
all confirmed Git-ignored. Tracked-file hygiene passed. These existing
snapshots were preserved because ownership is unverified. The release gate
remains failed. Subsequent documentation and plan edits change candidate identity.

Current plan revision `2a5487c11402c7a038e459ca26a202eda8a20a50fd1d778babd923ce944d4ab0`.

### Release hygiene diagnostics

The release check now reports Git visibility for hygiene violations.
Classification never removes violations or changes the gate result.
Two focused tests passed. A bound rerun at candidate
`e23a4f71cf8ac0daeb77d8b2e379f8e7647adb4000361b1f670b3d20097485d7`
reported 94 ignored violations, zero other hygiene violations and no other
failed checks. Workspace hygiene still failed. The existing snapshots remain
untouched. Their producer and ownership have not been established.

Current plan revision `ad6ba78ae4ae3615c3c85de494b27e451246839e0ed8c7b5d3fc4c663cc3c873`.

The bounded schema is also applied when project navigation and business
logic are generated together. The local semantic review returned
`execution_budget_exceeded` with `outcome_unknown=true`; it provides no
review receipt. No repeat was attempted. Python lint, documentation checks,
provider/prompt synchronization and the 674-row surface inventory passed.

### Isolated source snapshot verification

`python tools/verify_release_snapshot.py` copies Git-visible working files into a
temporary directory outside the checkout and runs the existing strict release
checks there. It binds the result to an unchanged checkout candidate. It keeps
the original checkout hygiene gate separate and never deletes its payloads.

At HEAD `ce37ccc87ce26bb6154ad96f543d4f1edc852265`, candidate
`0f76219d96562357f47b4722059b3cb8f1320bc9d81ce00d3b062c48ea487436`
remained unchanged. The snapshot copied 4096 files. All eight strict check
sections passed, including hygiene. Overall verification failed because
`RELEASE.json` still says `release-candidate`; strict release requires
`production-ready`. The original checkout still has 94 ignored payloads and
its hygiene gate remains failed. Eight focused snapshot and hygiene tests passed.
Later edits change candidate identity.

### Payload transaction recovery

A filesystem roundtrip test exposed that staging failure invoked the runtime
recovery callback before the runtime had been stopped or the payload moved.
The callback now runs only after a confirmed stop, a payload move, or
activation. Temporary-directory tests exercise commit, rollback, blocked
rollback with retained backups, and failure before stop. The focused setup
and transaction checks passed 32 tests with 7 platform-dependent skips.
Service callbacks are simulated. Installed upgrade and rollback remain
not verified. The local semantic review returned `gpu_outcome_unknown`
with no review receipt. Indexed diff review was queued and has no result yet.

The snapshot verifier now includes the final candidate identity when a
checkout changes during verification. Some runs observed a changed candidate
and correctly rejected it. A later instrumented run observed unchanged
`ab79ba9451eae198a05b977f1657e12c66a01f645a1d800f1fbe8999835ac0da`.
All eight strict check sections passed, but the overall result remained
failed because production-ready release status is absent. Twelve focused
snapshot, hygiene and transaction tests passed. Later edits change identity.

### Portable knowledge across Git clones

A real clone test exposed different knowledge revision hashes after Windows
CRLF conversion. New Git bootstrap now journals the project manifest and
managed LF Git attributes together. Existing attributes are preserved and
checked before bootstrap. The test publishes a business rule, clones with
CRLF source checkout, checks matching record revisions, and verifies stale
source detection after an edit. Existing projects need the documented
attribute rules committed. Two-host deployment remains unverified.

The knowledge and multi-clone Agent OS checks passed 61 tests. Focused
bootstrap and replay checks passed after the idempotency fix.

An interrupted attribute write is now validated during journal recovery.
The bootstrap retry preserves the original idempotency fingerprint.
Four focused recovery, clone and attribute tests passed.

Existing-project migration now has a read-only preview and explicit
authorized apply in the management API and operator CLI. It preserves prior
attribute rules, binds the candidate to manifest and attribute revisions,
and journals recovery. Five focused tests cover authorization, stale previews,
replay, interrupted writes and CLI execution. Changes still require review
and commit in each target project.

The structured API coverage artifact was stale. The canonical generator
refreshed it while leaving the Markdown artifact unchanged. The prior
working artifacts were preserved outside the checkout. Both artifacts now
match the 674-row inventory. The broader focused knowledge suite passed 91.

### Direct failure guards in business evidence

Source scan v7 observes direct function guards after initial work in Python,
JavaScript, TypeScript, C#, Java, Go, Rust and C++. Go error returns, Rust
`Err` and C++ throws are source-bound candidates. Parser extraction failure
remains unavailable and is never cached as an empty successful result.
The focused source and generation suites passed 178 tests. A stale
file-card prompt version assertion was updated to the current v12 contract.
These observations still require domain review and live semantic acceptance.

### CPU admission diagnostics

The opt-in real CPU business synthesis test was attempted with the installed
qwen2.5-coder:3b model. Admission refused inference with
`system_memory_pressure`. No semantic result was produced. Repeat only when
host memory permits admission; model installation alone does not prove synthesis.

Background batch results now expose allowlisted CPU admission reasons and
retryability without dispatching inference. The focused background suite passed
27 tests. The local model review lacked verifiable source citations and remains
advisory. Live semantic acceptance remains unverified.

### Stale business context

Adaptive business context now excludes declarations with definitively stale
source or dependency revisions. It reports the excluded count and requests
revalidation. Fresh declarations remain available in the same response.
Explicit knowledge inspection still exposes historical records. Twelve focused
tests passed, including mixed fresh and stale records. The local model review
returned invalid citations and provides no acceptance evidence.

Context selection now inspects up to 12 ranked candidates to fill four current
record slots. Duplicate source checks are reused within the request. This prevents
the first four stale records from hiding a current matching declaration.
Thirteen focused tests, lint and the diff check passed. The bounded scan may
still omit records beyond its candidate limit.

### Indexed source publication and recovery

An integration test now registers and indexes a project, creates its project
draft, publishes source-derived business candidates and reads them through the
knowledge query. It uses a stub for model synthesis and prohibits real inference.
Source publication retries the same checkpoint up to three times with persisted
backoff. Exhaustion leaves `publication_unavailable` visible.

The focused suites passed 68 tests, with two opt-in live tests skipped. Lint and
the diff check passed. The semantic review returned malformed output and remains
unverified. Real model synthesis and installed UI acceptance remain open.

### Critical CI execution evidence

The Windows critical cohort now checks its JUnit report before coverage acceptance.
Missing, malformed or inconsistent reports, failures, unexpected skips and xfails
fail the gate. Six exact platform-specific skips are documented in the gate.
The focused contract suites passed 27 tests. A real Windows JUnit report with
those six skips passed the gate. Hosted CI for this candidate remains unverified.

### Support source privacy

Support export now excludes named local credential files and source files
containing private-key headers, including headers crossing read boundaries.
Copy-time checks abort the archive if a key appears after the initial scan.
The manifest reports the excluded count without exposing filenames. Operational
logs and databases retain their documented sensitive content. The diagnostics
export suite passed 33 tests, including encrypted export and changed-file checks.
Installed authenticated-session privacy acceptance remains unverified.

### Asynchronous semantic quality

Queued and running semantic jobs were incorrectly assessed before model output
existed. The client and service now keep acknowledgements pending and avoid
premature review corrections. Completed results still require quality checks.
The focused semantic suites passed 67 tests. The installed Hub still returned
the old warning during this session, so deployed behavior remains unverified.

### Native dialog keyboard isolation

Global command and project shortcuts now respect other open dialogs. This
prevents overlapping dialogs during keyboard navigation. Two Windows egui
regressions passed, covering blocked and permitted shortcuts. Installed window
and screen-reader acceptance remains unverified.

### Git intent-to-add tree identity

The staged index listing can represent intent-to-add entries identically to
staged empty files, although Git omits the former from the written tree.
Exact-tree snapshots and sequence verification now reject intent-to-add until
the entries are fully staged. A real Git regression verifies the distinction
and compares the staged tree with Git's written tree. The broader Git suite
passed 79 tests with two platform skips and one outdated command-count
assertion. The corrected assertion and new regression passed in a focused
three-test run. Cross-platform and release acceptance remain unverified.

### Nested Python business decisions

Source scanning now records guards inside conditional branches, including
the preceding branch conditions and a contiguous source quote. Boolean
returns and returned decision expressions also retain branch context. Traversal
remains bounded and excludes loops and nested function bodies from the
enclosing function's evidence. Scan version 8 invalidates older cached scans.
The preprocessing and nested-decision suites passed 120 tests. The local model
review returned an invalid citation and provides no acceptance evidence.
General business meaning and live semantic acceptance remain unverified.

### Business scan version recovery

Version changes and authorization recovery now restart the source scan from
the first path. Previously the old cursor could skip files requiring the new
extractor. Eight focused regressions passed, covering pending, complete and
partial scans with unchanged and changed inventories. Model review produced
an invalid citation and provides no acceptance evidence.

### Frozen Laya evaluation thresholds

Snapshot preparation accepts explicit group-count, paired-coverage and
accuracy-delta thresholds. The snapshot fingerprint binds these values.
Evaluation reports results by category and language, rejecting mixed or
unknown runtime identities and insufficient paired groups. Policy tampering
is rejected. The focused Laya and MCP suites passed 141 tests.

Thresholds are frozen at preparation. Independent labels, preregistration
before outcome inspection, sealed holdouts and live model qualification remain
unverified. Threshold results do not authorize promotion. The model review
was unusable and its suggested malformed internal rows are outside the
validated caller contract.

### Documented business requirements

Markdown requirements with explicit English or Czech obligation wording now
enter source-backed project evidence and authorized knowledge publication.
The scanner excludes fenced examples, headings, quotations and comments.
Line hints preserve repeated quotes. Documented requirements remain marked
for runtime verification. Scan version 9 refreshes older results.

The focused preprocessing, publication and source suites passed 135 tests,
with two opt-in CPU tests skipped. A further indexed Markdown-to-knowledge
query regression passed. Coverage remains bounded to sampled
Markdown files and explicit wording. Arbitrary business semantics and live
model accuracy remain unverified.

### Git synchronization output bounds

Read-only Git diagnostics now enforce output limits while capturing subprocess
streams and reject truncated results. A real Git regression covers oversized
output. The sync and migration suites passed 17 tests. Installed multi-clone
recovery remains unverified.

### Verified installer source preflight

The installer rechecks checkout status after physical source verification
and refuses ignored files that would otherwise enter payload directory copies.
Copy exclusions remain permitted. Real Git regressions cover late tracked and
untracked changes, ignored payload files and excluded caches. The focused
installer/update suites passed 79 tests. Verification remains a point-in-time
check, and installed upgrade/rollback acceptance remains open.

### Native business evidence display

Knowledge now displays documented requirements and returned decisions even
when synthesis has not produced claims. English and Czech labels distinguish
these observations and warn about sampled documentation. Project prompt
version 17 refreshes stored projections. The focused Python suites passed
132 tests and the native render/interaction regression passed. The Rust build
reported two existing dead-code warnings. Installed visual acceptance remains
unverified.

The multi-clone Git E2E regression now rebuilds the second clone's projection
in a fresh Python process and repeats the rebuild after process exit. The
focused test passed, including private-lease isolation and stable counts.
This exercises source processes with fixture state. Installed Hub restart
and rollback across independent hosts remain unverified.
### GCI grouping metric resource bound

The offline paired evaluator now counts shared group pairs from partition
intersections without allocating a quadratic set of path pairs. Exact counts
were compared against explicit pairs for small partitions and a 16,384-path
fixture. The focused evaluation selection passed 11 tests. The broader
benchmark run was interrupted during a long local workload, so its remaining
cases are unverified. Provider usage, billing and external adjudication remain
open.


### PHP business observations

PHP now participates in the bounded source scan when its optional grammar is
available. Failure guards, returned comparisons and conditional literal state
changes retain source quotes. Direct PHP match and switch returns include bounded
arm observations without inferring fallthrough. Interpolated state strings are excluded. The
scan version advances to 10 to refresh existing project cards. The focused
business and preprocessing selection passed 54 tests, and the PHP project
inventory integration plus source-guard suite passed 41 tests. These fixtures
do not establish domain accuracy or complete PHP framework coverage. F1 remains
open.

The final combined business/GCI selection passed 53 tests, with 12 deselected.
Documentation checks passed for 131 maintained Markdown files. Indexed diff
review and the scoped semantic review were queued and remain advisory and
unverified. No provider or installed-runtime acceptance is implied.

### Business draft search in Czech

Generated-draft search and source-page navigation now accept Czech commands
alongside the English forms. Common English and Czech question words are
removed before exact lexical matching. The shared command parser keeps
authorization and HTTP dispatch consistent. The project-generation integration,
knowledge and query-projection suites passed 73 tests. Documentation checks
passed. This remains lexical retrieval and does not translate domain terms or
establish semantic completeness. The scoped model review is queued.

### Business citation coverage retries

File-level generation now revisits uncited evidence during the same resumable
scan, for at most two additional rounds. Previously cited sources are excluded
from retry prompts. Identical claims merge citations within the existing
per-claim limit. Unknown backend outcomes are retained and are not replayed for
the same input digest. Remaining uncited evidence keeps the scan partial.
The preprocessing, query projection and source-guard suites passed 170 tests,
including restart, retry bounds, duplicate claims and unknown-outcome coverage.
Model quality and live generation remain unverified. Scoped review is queued.

### Local inference model and recovery fences

Background preprocessing and the local tool agent now bind the selected model
and local backend requirement at the transport boundary. Other generation
attempts bind each selected candidate before dispatch. Confirmed completed
repetition can use an authorized fallback. Unknown completion, unconfirmed
cleanup and explicit non-retryable results continue to prevent fallback.
The focused admission, recovery, streaming, tool and background suites passed
289 tests. These are controlled transport tests. Physical placement and live
hardware qualification remain unverified. Scoped review is queued.

### Laya blind review and label integrity

Runtime output metadata and model reviews remain hidden through the history
APIs until a valid human label is confirmed. Export checks the confirmed
target digest against the stored label provenance. The focused candidate,
decision, runtime and telemetry suites passed 238 tests. This API fence does
not establish independent reviewer identity or an externally sealed holdout.
Live qualification remains open.

### Python mapping state transitions

The source scanner now recognizes direct literal state, status and phase
assignments through mapping keys as well as attributes. It rejects mismatched
targets and calls in the target expression. The generated process fragment
retains the exact source quote. A publication failure regression now exercises
the bounded retry sequence before explicit refresh. The focused preprocessing,
knowledge-generation and query suites passed 156 tests. Dynamic state handling
and semantic correctness remain unverified.

### Support export telemetry privacy

The support report now projects Laya telemetry onto recognized aggregate
fields and bounded scalar values. Caller-provided report overrides were
removed. Free-form runtime errors, model configuration and unrecognized
telemetry labels are omitted. The focused export, import and desktop-transfer
tests passed 55 tests, including a synthetic private-text injection.
The archive remains installation-wide and operational logs and databases
can contain private content. Live bound-session download and review remain
unverified.

Timezone-aware ISO timestamps from the real telemetry report are preserved
after parsing and normalization. Unrecognized timestamp text is omitted.
The updated focused export/import/transfer selection passed 56 tests.

### Package entry point import closure

The wheel gate now follows explicit unconditional internal imports from
console entry points and checks that their modules exist and parse without
executing package code. The current source closure reported zero errors.
The focused packaging and diagnostic export suites passed 42 tests.
Conditional imports, dynamic imports and installed command execution remain
outside this static check.

### Matched critic quality comparison

The seeded critic benchmark now requests a structured ordinary-review
verdict and reports baseline and critic precision/recall on the same
identity-verified cases. Missing or malformed verdicts are excluded from
paired quality and the measured case count is explicit. A missing model
identity is no longer filled from the requested model. The focused benchmark,
execution and packaging suites passed 94 tests with controlled responses.
No live model quality or provider-cost result was measured.

The current curated package snapshot of 848 source inputs built a wheel and
sdist without build isolation. The package parity gate reported zero errors,
including the new static import closure check. Temporary build outputs were
removed after verification. This does not establish installed command behavior.

A separate temporary, no-index, no-dependency wheel installation loaded all
five console entry points from the installed target using the existing
development environment for dependencies. The target and build outputs were
removed. This verifies import origins and callable entry points, with clean
dependency installation and actual command execution still open.

### Business evidence budget

Explicit state transitions now retain their paired process fragments ahead
of general guards when a file reaches the evidence limit. This prevents
earlier validation functions from hiding a later transition. The focused
business preprocessing and query suites passed 158 tests. Project overviews
also reserve a chance for each evidence kind before filling the remaining
budget across files, so rule-heavy inventories can expose process evidence.

The canonical plan's Laya, runtime, release and cleanup tasks now link to
these checkpoints. Their work remains in progress pending the listed
acceptance evidence.

### Business overview source priority

The overview prefers implementation and documentation over test paths while
retaining test-only evidence as a fallback. Source-cited model claims now
appear before generic guard observations in the per-file inventory. Explicit
transitions and their process fragments retain priority. Project prompt version
18 invalidates older overview and page drafts for regeneration. The focused
preprocessing, refresh and query suites passed 161 tests. Live DRD-OS
generation and semantic quality remain unverified.

### Domain entities and relationships

Project drafts now include source-cited entity roles and relationships between
listed entities. Validation requires current citations and source overlap.
Stale citations remove affected claims and orphaned relationships. Desktop
shows the claims with sources and can seed reviewed interpretations.
Project prompt version 20 triggers regeneration. Relationships are inferred
within each supplied evidence batch and remain unverified interpretations.
The focused Python suites passed 163 tests, the HTTP projection checks passed,
and the native Knowledge rendering test passed in English and Czech.
Live model quality and cross-project completeness remain unverified.

MCP response compaction previously dropped cited evidence while retaining
claims. Business drafts and search results now preserve the complete evidence
payload or return HTTP 413 semantics with narrower-query guidance. The focused
business logic and MCP transport suites passed 41 tests. Live model qualification
remains open.

Project prompt version 21 also requires a single cited excerpt to mention both
relationship endpoints and overlap the statement. Disconnected mentions no
longer produce a relationship. Three focused checks passed. This lexical
guard remains a minimum grounding check and does not prove semantic correctness.
The broader business-focused regression selection passed 33 tests. Documentation
check passed 131 maintained Markdown files with zero errors.

### DRD-OS context admission follow-up

A read-only query against the installed Hub for DRD-OS returned source
candidates, `context_budget_exceeded`, and zero generated pages after 870
processed files. This is evidence from the installed runtime, which differs
from this working source. Version 22 now packs complete evidence against the
background policy's prompt budget, including system and output-schema input.
It retains smaller excerpts when a large one cannot fit and continues scanning
after an unfit batch. The preprocessing and business-query suites passed 146
tests. Live regeneration and semantic quality on DRD-OS remain unverified.

### Bound business-logic acceptance

The offline acceptance tool extracts current cited drafts, produces a
prediction-free source packet, and scores separately reviewed mappings against
an explicitly pinned policy. It rejects changed candidate, source, gold and
policy identities, incomplete case coverage and duplicate reviewer IDs.
Eight focused tests passed, including CLI round trips and source changes.
Reviewer authentication, pre-registration, independent labels, representative
holdouts and live model qualification still require external evidence.

### Installed wheel identity follow-up

An offline wheel built and installed in a temporary directory matched the
candidate Python source fingerprint. A new slow integration regression repeats
this check without downloading dependencies. The focused run passed 4 tests
with 1 symlink-permission skip. Clean dependency installation and OS service
registration remain unverified.

### Independent migration projection follow-up

A Git integration test now migrates a legacy state, commits canonical records,
relocates an independent clone and creates a linked worktree. Both rebuild task
and memory into separate SQLite state directories without importing another
project's private memory. A repeated migration does not reread the legacy
database. The focused test passed. Installed multi-host lifecycle and human
principal authentication remain open.

### Installed managed wheel lifecycle follow-up

A disposable virtual environment installed candidate wheels offline and ran
the actual supervisor and HTTP service from the installed package. The test
replaced the candidate, checked readiness identity, injected an activation
failure, restored state and source, then reinstalled and restarted the prior
wheel. Existing development dependencies were shared through a temporary
.pth file. Clean dependency resolution and OS service registration remain
unverified. The installed smoke and wheel tests passed; the source smoke,
legacy restore and clone projection tests also passed.

### Full-suite provider parity failure

The full-suite run stopped after 2,029 passes and one failure: the canonical
trigger map omitted the tier-available semantic actions line shipped in the
provider bundles. The generator now derives that line from enabled actions.
All seven bundles and 67 documentation snapshots match again. The focused
generator, setup and provider documentation tests passed 93 cases.

### Full-suite bounded-work timing

The next full run stopped after 3,011 passes and a bounded-work test timeout.
The test waited 20 seconds for work with a 60-second budget. Its isolated
SQLite fixture ultimately recorded a released barrier. The wait now allows
90 seconds for work and finalization. Both focused cases passed. This does
not establish a full-suite pass.

### Full-suite source and contract follow-up

The four-worker run stopped at 10 failures and 11,569 passes. Three failures
reproduced in isolation. The model-policy contract, readiness response
inventory and repeated-validation test expectation were reconciled. The latter
now verifies reuse of a check on an unchanged mutation generation and one
actual command. Small source reads allocate against the observed file size
and reject concurrent growth. Focused validation passed 193 tests with two
platform skips. Seven other failing cases passed in the serial reproduction.
A two-worker full run is in progress and has no completion receipt yet.

### Full-suite scheduler fixture follow-up

The full run with matching temporary roots reached 11,901 passes before
failures in scheduler and status test fixtures. The telemetry stubs now accept
the bounded wait argument, and timeout assertions preserve the unavailable
state. All 35 focused tests passed. The previous run's 15 failures passed
when rerun with the matching temporary root and updated contracts. Full-suite
completion remains unverified.

### Asynchronous finalization and embedding timeout follow-up

The full run reached 17,304 passes before 13 failures. Twelve passed
against the current source on recheck. The remaining test expected retry
after an embedding timeout with unknown dispatch outcome. It now checks the
fail-closed unknown, terminal, non-retryable response. The focused run
passed 22 checks. A full run must bind to an unchanged candidate.

### Stable isolated candidate full-suite result

The isolated local clone completed the full two-worker run with an unchanged
source fingerprint `e7d5f8ac560452e663c9e971380ac63056372f75d6972166bc843bd2f85a2555`.
Result 26,234 passed, 55 failed, 175 skipped and 67 subtests passed. The
packaged SDK smoke passed in the same clone. The working checkout changed
during this run, so these results do not certify its current state. Resolve
the failures against current source and obtain a fresh stable-candidate run.

The current checkout passed 51 previously failing nodes in a bounded recheck.
Four old node IDs were replaced and remain in the old cache. Benchmark tests
now use a stable isolated Git fixture, and GPU lock contention clears the
telemetry cache before testing. Four focused checks passed. Documentation
checks passed for 131 files. A fresh full-suite result is still required.

### Installed-check build hygiene follow-up

An installed-mode release check initially reported 94 payloads inside the
ignored local desktop Cargo target. The check now skips that directory only
when Git confirms it is ignored and contains no tracked files. Strict release
checks still inspect it. Focused release tests passed 38 with one Linux skip.
The current checkout passed the bound installed-mode release check, with
unchanged candidate `30aa5d3592a1bc5cebb748d5dd19ad101ee77316c56ad6d7a9d82ac028ede708`.
A full suite is running on isolated snapshot `5149e4a4`, which predates
this hygiene fix. Its results cannot certify the current checkout.

### Second stable full-suite result

Snapshot `4aa1b1c8a70d185053989ad83f1007f843697b01baa24451669bba99b9845c96`
remained unchanged. The full run finished with 26,298 passed, 26 failed,
187 skipped and 67 subtests passed. The working checkout had diverged.
Twenty prior failing nodes passed on recheck. Five remaining failures were
fixed in the smoke-test dependency paths and feature snapshot fixtures.
Six focused checks passed. One old test node was replaced; its current
replacement passed in the separate 27-test regression run. A fresh full
run is still required for the changed source.

The later installed-mode release check passed on unchanged checkout candidate
`553c82cb628e31c536d1f2ad33ddbbaf7b3a3a5f258db241d4246e8211e470c9`.
A third full suite is running on isolated source snapshot `77af26ee`.
Its result will be reported with the exact snapshot identity.

### Third stable full-suite result

Snapshot `77af26eecbadc8c47221168620b03f9d3b4fe47efa1bdad21fa02ba602bc4a6c`
remained unchanged. The run finished with 26,359 passed, 2 failed, 192 skipped
and 67 subtests passed. The two failures passed when rerun on the same
snapshot. The command test now uses an isolated Git fixture. The cold-start
transport test passed in isolation; its load-dependent failure remains open.
The working checkout has diverged from this snapshot.

The command fixture was isolated from the changing checkout. Cold-start
reads previously shared a 15-second deadline with startup. Default reads now
reserve the configured startup allowance, subject to the request cap. Explicit
timeouts and passive monitor budgets remain unchanged. The focused transport,
status, command and real cold-start checks passed 31 tests. A full fresh
candidate run remains required.

### Fourth stable full-suite result and follow-up

Snapshot `7387b844da2cb96ba9068ae027aae55a21ea7985cb6deb1da0609d1c4a0fe9b1`
remained unchanged during the full suite. It reported 26,397 passed, 13 failed,
190 skipped and 67 subtests passed. The working checkout has diverged.

Follow-up fixed the pre-write-only client recovery and outdated test fixtures.
The Windows AppContainer bridge fixture now explicitly closes its HTTP replies;
all three real bridge scenarios passed. The installed-mode release check passed
on unchanged candidate `295289e17330d7aca238fe2e3615816eb2f1641189400efe0ed5eae94881d5e3`.
Documentation checks and pyflakes passed. A fresh full-suite candidate and
external acceptance remain open.

### Fifth stable full-suite result and triage

Snapshot `0ae0e8dfb57b1145d670e838d57e86b2d02a81cbb9c842e364f4e9040d7e1664`
remained unchanged. The full suite reported 26,504 passed, 20 failed, 166 skipped
and 67 subtests passed. A same-snapshot rerun of the 20 failed cases passed 12,
including all 11 parser cases, and failed 8. The working checkout already
contains updated fixtures for structured review, GPU backoff, preemption and
cold loading. Focused checks on the working checkout passed. A new complete
run is still required. The F1-F12 acceptance crosswalk is in the reconciliation
document.

### Sixth stable full-suite result and concurrency follow-up

Snapshot `041b8295b1faa216b1d5ba3691004a2c49bde46c7755664180356f9b00524115`
remained unchanged. The full suite reported 26,532 passed, 2 failed, 178 skipped
and 67 subtests passed. Both failures passed on the same-snapshot rerun.

Task commit lock acquisition now reports contention as a concurrent update.
Standard linked worktrees resolve their common directory from validated
reciprocal Git pointers, with Git as the fallback for unusual layouts. This
removes a time-sensitive subprocess from the standard identity path. The
related regression suite passed 261 tests with one Windows symlink skip.
Fresh full-candidate validation remains open.

### Seventh stable full-suite result and catalog follow-up

Snapshot `07baa9dbcd93a69fa12cfdc0abb9a9ee53db35e089d20228496faab2dfa507b3`
remained unchanged. The full suite reported 26,537 passed, 17 failed, 172 skipped
and 67 subtests passed. The working checkout now passes all 17 prior failures.
The inventory generator preserves canonical contracts for disabled actions,
including automation. Repository descriptions retain deterministic routing when
local models are disabled. The business-parser tests isolate their breaker state.
The catalog was regenerated from source. Pyflakes passed. Full validation of
the new candidate and external acceptance remain open.

### Eighth stable full-suite result and follow-up

Snapshot `2eea79b8b557714e2dd5cb9c6f64bdfb106e5a15c0e4c4df1783ea2c7e19f5f2`
remained unchanged. The full suite reported 26,561 passed, 8 failed, 184 skipped
and 67 subtests passed. The working checkout now passes 18 focused cases.
Multi-slice evidence IDs are rejected before retrieval. The source-response
audit reviewed the added pagination fields on four operations. Affected-tests
fixtures forward the base revision. Legacy qualification tests now verify the
claim-time reset and preserve unknown outcomes. Full validation remains open.

### Ninth stable full-suite result and current recheck

Snapshot `cb9ef3df61103a2dd38ad2ddc638c60c66b261653b7f8ae30d8da6f628d5e716`
remained unchanged. The full suite reported 26,581 passed, 15 failed, 192 skipped
and 67 subtests passed. The working checkout now passes all 15 prior failures.
Evidence multi-slicing uses one verified read, and binary multi-slicing is
rejected before dispatch. The delivery policy test reflects the documented
AST and semantic review modes. Full current-candidate validation remains
unverified. Installed, hosted, hardware and independent quality gates remain
open as recorded in the F1-F12 crosswalk.

### Changed-area validation checkpoint

After snapshot j, the working checkout changed in 68 source, test and
documentation files. A focused selection covering those areas passed 653
tests with one Windows symlink permission skip. The artifact and evidence
slice tests passed eight cases. A separate preprocessing and MCP HTTP run
passed 214 cases with one opt-in live test skipped; its one fixture failure
was corrected and the affected slice tests passed on recheck.

The installed-mode release check passed on unchanged candidate
`f2e1dc3f102aee2378314c96e9a777b07620d8eca9ff61fcb38a5e8d91f428d8`.
Documentation checks, the source surface audit and pyflakes passed. This
checkpoint does not establish a green full suite for the current checkout.
The prior full run failed, and the checkout continued to change.

### Gherkin scenario expectations

Business evidence now includes explicit English and Czech Gherkin scenario
expectations from current `.feature` files. Scenario outlines retain their
placeholders and exclude example tables. The projection labels these as
unverified expectations, and authorized publication uses the existing
source-bound review workflow. A changed source invalidates the evidence.
The focused preprocessing and knowledge suites passed 227 tests. This does
not establish test execution, step-definition linkage or independent domain
accuracy. F1 remains open for those and live candidate acceptance.

### Static scenario step links

Source pages now connect Gherkin steps to explicit Python `pytest-bdd`
decorators using current indexed source digests. Literal steps and a bounded
subset of `parsers.parse` fields are supported. The API and
desktop show both locations and identify the links as static candidates.
`business logic scenario links <source-page> <batch> <offset>` continues the
bounded scan. Other parser formats, outline substitutions, other test frameworks
and execution results remain outside this evidence. Stale source files and
private decorator arguments are excluded.

The focused preprocessing, knowledge and HTTP selection passed 170 tests.
The subsequent business and MCP checks passed 17 tests, and the desktop
rendering test passed in English and Czech. Desktop compilation and the
documentation check passed. F1 remains open for live acceptance and broader
test relationships.

### Offline interrupted-swap recovery

The operator can preview and explicitly restore a selected pre-migration
swap into a missing or empty state directory using `tools/recover_state.py`.
Apply acquires both state leases, verifies a fresh backup and preserves the
original swap and staging evidence. A populated or leased target is refused.
The regression terminates a real subprocess between the activation renames
and verifies recovery. The focused migration selection passed 51 tests.
Installed multi-clone lifecycle and independent human-principal acceptance
remain open. The recovery command has not been run against live user state.

### Exact-tree command coverage

Exact-tree receipts now bind the ordered command fingerprints, project
configuration and output digests. The journal validates the complete command
set on write and read. Missing, reordered or malformed evidence fails closed.
Earlier receipt formats are invalidated. The focused Git change and verified
execution selection passed 197 tests with 2 Windows-specific skips.
Independent semantic acceptance and live host verification remain open.

### Managed runtime packaged-resource identity

The readiness fingerprint now includes declared package resources alongside
Python sources. A regression checks the resource patterns against the package
data contract and detects resource changes. The focused readiness and identity
selection passed 10 tests, with 1 symlink-permission skip. Dependency identity,
installed upgrade and operating-system service acceptance remain unverified.

### Explicit package-relative test links

Static Python test references now resolve relative imports through explicit
package initializers and recognize imported module aliases. Ambiguous targets
and shadowed test arguments remain excluded. The change-context and knowledge
suites passed 91 tests. These links remain static candidates and do not prove
test execution or business-rule correctness.

### Arithmetic business-rule candidates

Python arithmetic return expressions now enter the source-bound business
inventory as unreviewed candidates. Exact quotes and source digests remain
required. Changed files suppress stale evidence. The focused preprocessing,
business query and generation selection passed 186 tests. This does not
establish domain meaning or model accuracy.

### Returned local calculations

Python source inventory also observes a local arithmetic assignment immediately
followed by return of the same variable. The exact two-statement quote and
source digest are retained. Reassignments and stale sources are excluded.
The focused preprocessing, query and generation selection passed 187 tests.
Domain interpretation remains unverified.

### Purpose-bound embedding measurements

Embedding qualification now requires a fresh live host measurement matching
the specific purpose, language and dataset. Warm measurements include cold
load in the effective latency; memory and latency budget failures are
reported separately. The focused capability and qualification selection
passed 172 tests. These fixtures do not qualify physical hardware.

### Isolated Windows wheel installation

A temporary source snapshot at HEAD `8649e5b73ab141836330957a65d64410159c2baa`
built a wheel. A fresh virtual environment installed it with the release
runtime constraints. Pip check, installed CLI help, planner schema and the
real loopback HTTP/MCP smoke passed. The smoke reported seven tools and
Ollama offline. The installed package and current source package fingerprints
matched `9f9d93e45fcaeb532a4a8fb2ba3e11b138b7df0f025f837bbcfbb25df5edbdc6`.
The wheel SHA-256 was
`d6b15b274c8363ab6f4d59a38376d6db7f6c34bbf028b4f20bc07bbdd978e308`.
The snapshot's package fingerprint and 12 packaging inputs matched the
working checkout at verification time. Logs and wheel remain in the temporary
`hub-wheel-acceptance-gun45j_p` directory under the desktop-check temp root.
This is dirty-source Windows evidence. Hosted CI, installed upgrade/rollback,
other platforms and physical model qualification remain unverified.

### Polyglot arithmetic observations

The supervised parser now observes direct arithmetic returns in JavaScript,
TypeScript, Java, C#, Go and Rust. Each remains an unreviewed source-cited
candidate. Project prompt version 24 queues existing cards for refresh.
The focused preprocessing, query and parser selection passed 177 tests with
1 optional parser skip. The earlier wheel smoke predates these changes and
does not establish the latest candidate's package acceptance.

### Updated isolated wheel acceptance

After the polyglot changes, a new Windows virtual environment installed the
newly built wheel with release constraints. Pip check, planner schema and real
HTTP/MCP smoke passed with seven tools. Package source, snapshot and installed
package fingerprints matched
`ee7888645113c156a3966fe2fe03df359d6b1c74782ca6cfcf9f2a23d46d4c51`.
Wheel SHA-256 was
`d2fa5b72cf5250ce17a2eb58edb3783aa5fb1b548bdcc855c38116bc2af25729`.
Logs remain in the temporary `hub-wheel-candidate-p85_hvcb` directory under
the desktop-check temp root. The isolated smoke used no Ollama model.
Installed upgrade, hosted CI and final commit acceptance remain open.

### Laya policy declaration ordering

Thresholds are now declared separately before recorded test observations.
Snapshot preparation and evaluation check the repository-bound declaration
fingerprint and database insertion order. Late, superseded and unordered
observations are rejected. Plain snapshots remain descriptive. The focused
Laya and HTTP selection passed 140 tests. This ordering does not establish
independent human labels, unseen external results or promotion approval.

### Source-bound wheel and sdist acceptance

A full source-input snapshot built both distributions and passed the package
content parity gate. Separate clean Windows environments installed the wheel
and sdist with release constraints. Both passed pip check and CLI startup.
The wheel passed the real seven-tool HTTP/MCP smoke. Both installed package
fingerprints matched snapshot
`5dc3fdf51a66e53a9beb98620122c486636c85cc112ea805516d0578bf48cfb3`.
Wheel SHA-256 `5897a727693bfd40ccf46a222d0f0d003067ad8918ddad1ae1210f71eb334115`.
Sdist SHA-256 `ff81ca6dde6717607ab2c8d158d1bfd1abc266b9ef6139840ec7954f69e7b8c4`.
Logs and archives remain outside Git in temporary
`hub-bound-distribution-xupb9qxo`. The working source changed during
verification, including `command_run.py`, so this receipt covers the snapshot
only. A prior unbound snapshot differed in three source files and was rejected.
Hosted CI and final current-candidate acceptance remain open.

### Desktop source observation labels

Native Knowledge now recognizes calculation and scenario-expectation
observations as source-backed candidates. Both labels are localized in
English and Czech. The focused native rendering test passed. Installed
screen-reader and interactive platform acceptance remain unverified.

### Python match-case decisions

Python match-case returns now produce bounded source-cited business-rule
interpretations, including the subject, pattern and optional guard. Nested
functions retain their own attribution. Publication, project projection and
native Knowledge rendering were checked. Project prompt version 25 queues
older cards for refresh. The focused Python selection passed 41 tests and
the native Knowledge test passed. Two unrelated desktop dead-code warnings
remain. Semantic correctness still requires review.

### Source-cited multi-step process candidates

Consecutive direct member calls now yield ordered, source-cited process
candidates for Python and the available JavaScript, TypeScript, Java, C#,
Go, Rust, C++ and PHP parsers. Conditional and interrupted sequences remain
outside this bounded observation. Publication rechecks the generated flow
against the source. Project prompt version 26 and source scan version 11
schedule refresh. The focused business suite passed 92 tests, parser runtime
checks passed 34, and native Knowledge rendering passed. Two unrelated
desktop dead-code warnings remain. These observations do not establish
business meaning, runtime execution or full workflow coverage.

### Catalog-bound business record browsing

Knowledge now pages declared processes, rules, entities, features, integrations
and requirements. Continuation queries bind to the catalog revision and ask
for a restart after a change. Each page rechecks selected source freshness.
MCP preserves complete pages or rejects an insufficient response budget.
The focused Python selection passed 77 tests and the native navigation test
passed. Desktop compilation retained two unrelated dead-code warnings.

### Interactive native process diagrams

Knowledge renders bounded declared flows as selectable diagrams alongside
their textual transitions. The view shows incoming and outgoing conditions,
supports cycles and disconnected steps, and exposes named native buttons.
Three focused native tests passed for layout, click selection, accessibility
names and transition details. Installed screen-reader acceptance remains
unverified. Two unrelated desktop dead-code warnings remain.

### Private project conversations

Implemented locally scoped persistent project chat, paged history, follow-ups,
revision checks, idempotent writes and deletion. Desktop exposes explicit
review of individual source-backed statements for sharing through Records.
Private questions are excluded from shared drafts. Answers use lexical indexed
retrieval and do not establish runtime behavior. Focused Python tests passed
(4, including isolated HTTP bridge), native desktop test passed (1), and
maintained documentation checks passed (131 files). Installed interactive
acceptance remains unverified. Plan revision synchronized through
`plan_task_edit` for `task_features`.

### Private chat over generated project drafts

Private chat also searches the preprocessing store for freshly checked draft
claims when fewer than eight declaration statements match. Drafts are labeled
as interpretations requiring review. Claims without complete portable source
locators and recognizable private data are excluded. Search remains lexical
and bounded to four files. The focused Python selection passed six tests, including source-change rejection.
including provisional draft projection and the isolated HTTP bridge. The native
focused test and documentation check passed. Real installed chat against a
populated preprocessing store remains unverified. Plan revision synchronized
through `plan_task_edit` for `task_features`.

### Business test mapping and assertion selection

Intended rules and requirements can now select a specific Python assertion
by portable digest. Static inspection distinguishes placeholders, explicit
skip and expected-failure markers, and unique, missing or ambiguous selections.
The desktop editor supports these mappings and displays source locators.
Imported source-call candidates identify calls inside assertions and exclude
nested functions. Inspection supports stable Python files up to 256 KiB.
Focused Python checks passed (19) and the native editor test passed (1).
Documentation checks passed. Per-test execution receipts and full semantic
coverage remain open. Plan revision synchronized via `plan_task_edit` for
`task_features`.

### Pytest outcomes bound to verification receipts

An explicitly enabled pytest observer captures bounded per-test outcomes in
local command execution, including xdist workers. The broker binds successful
observations to its existing verification proof. Failed runs can retain a
separate diagnostic artifact that cannot satisfy a passing gate. Knowledge
resolves mapped tests against an exact task and command receipt, checking the
current repository revision, owner, mutation generation and test source digest.
Missing tests remain unknown. Individual assertion execution remains unknown.

Twenty focused Python tests passed, including real local broker/pytest runs,
xdist, proof validation, scoped lookup and stale-source rejection. The native
editor test passed and documentation checks passed. Installed interactive
acceptance and complete semantic coverage remain open. Plan revision synchronized
through `plan_task_edit` for `task_features`.

### Current source-bound wheel and sdist validation

Snapshot `hub-candidate-vts72_1t` contained 4,219 Git-visible files, with four
tracked paths absent in the working tree. Manifest identity
`fa87210857454e8bd5bd641e9d947346a5fff4faa24889f2c27ffd36e86281ac`.
The checkout matched the snapshot at verification time. Wheel and sdist passed
package parity. Both installed environments matched all 620 Python source
files and passed the isolated seven-tool MCP smoke. The sdist also passed CLI
startup. Existing user-site dependencies were shared through temporary environment
path configuration. Clean dependency installation and external host acceptance
remain unverified. No package was published.

Wheel SHA-256 `326461343392933ef22a6fca9b23c4fd296c86183ae2aba1c6facbe22d01232a`.
Sdist SHA-256 `e1f610a8fbe828d473af885b2f1e0f20503854b1ebf21ef9d6028350c9db4e78`.
Archives and logs remain outside Git. Plan revision synchronized through
`plan_task_edit` for `task_canonical_cleanup`.

### Clean dependency installation follow-up

The same wheel and sdist above each installed into a fresh Windows virtual
 environment without user-site or source-path sharing. Both passed `pip check`
and an isolated local HTTP/MCP seven-tool smoke. The wheel also passed the
packaged planner schema check. The sdist was built by pip with isolated build
dependencies. The first sdist smoke omitted the required local HTTP host and
failed; starting the isolated host as required produced the passing result.
Ollama was offline, so inference and external-host acceptance remain unverified.
The install logs and environments remain outside Git. Plan revision synchronized
through `plan_task_edit` for `task_canonical_cleanup`.

### Isolated two-install payload upgrade and rollback

The full source payload was installed into two separate temporary roots.
An altered candidate was rejected after swap, restoring the original payload
and preserving both independent state sentinels. Retrying accepted the new
payload in the first root and left the second unchanged. A focused regression
now checks the same ownership and rollback sequence with small fixtures and
passes with the existing repair and rollback tests (4 passed).

This exercises payload transactions only. The source snapshot has no Git
identity and no managed service or real state migration was started. Verified
bootstrap, installed service upgrade and external-host acceptance remain open.
The real-payload probe and logs stay outside Git. Plan revision synchronized
through `plan_task_edit` for `task_ops_release`.

### Test code excluded from new domain interpretations

Automatic business-rule and process candidates now exclude conventional test
source paths. Test assertions remain available through the business-test
mapping workflow. Markdown and Gherkin evidence remain eligible, including
when stored under a tests directory. Existing records and human edits are
preserved. The discovery regression suite passed 11 tests. A requested model
review could not run because a previous GPU inference outcome was unknown.
Semantic precision and recall still require independent review. Plan revision
synchronized through `plan_task_edit` for `task_features`.

### Source-task acceptance crosswalk

Exact supported board views now link 22 source tasks to F1–F12, with their
statuses and source plan revisions in the reconciliation document. The
canonical plan was updated through `plan_task_edit` for `task_inventory`.
The source revision table is a read-time snapshot. Completed source tasks
retain their recorded scope and do not close broader acceptance gates.
Individual requirement ownership beyond the listed primary gates and duplicate
resolution remain open.

### SQL constraints and test-source observations

The bounded source scan now recognizes declared SQL table constraints,
including column and table checks, keys, uniqueness, nullability and references.
It skips unsupported lexical forms and keeps exact source excerpts and digests.
These are reviewable observations of schema declarations. They do not prove
runtime enforcement or domain meaning. The source-scan version was advanced so
existing project drafts can be refreshed.

New automatically published domain records exclude conventional test code.
The project overview retains test-only evidence as a separately labeled fallback,
with implementation and documentation preferred. Existing human-edited records
remain untouched. English and Czech desktop labels were added.

The focused business/preprocessing selection passed 182 tests with 2 deselected.
The native rendered-draft test passed in both locales. Pyflakes and diff checks
passed. A model review could not run because a previous GPU outcome was unknown.
Independent semantic quality and installed-project acceptance remain open.
Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### Updated package snapshot with concurrent checkout changes

Snapshot `hub-current-0pe236t6` bound 4,223 Git-visible files and four missing
tracked paths to manifest `1dd5b32c680c7def6c72426ee873c8872cec9114dc2d42248a9f98323f152355`.
The wheel and sdist passed package parity, fresh dependency installation,
`pip check`, and isolated local seven-tool MCP smoke. Ollama was offline.
The checkout changed during the initial copy and was stabilized once. After
validation, three files in the MCP response/compression area differed from the
snapshot. The result applies to the recorded snapshot only. Rebind the final
candidate after concurrent writers finish. No live installation was changed.

Wheel SHA-256 `07d8a411d65d7b27ede76f615e467a3a247f6ee49a5a150b20b39783590555dc`.
Sdist SHA-256 `34b656a4df6d9d299e1b2635adc538152b58787bb22e0bed521e75b88bbd21fc`.
Logs and artifacts remain outside Git. Plan revision synchronized through
`plan_task_edit` for `task_ops_release`.


### Migration registry and composition recheck

The complete migration registry and composition test files passed 99 tests.
This covers supported source-version chains, preservation, replay and rejection
fixtures in temporary state directories. It does not establish an installed
multi-host upgrade or independent authenticated-owner acceptance. Plan revision
synchronized through `plan_task_edit` for `task_runtime`.

### Predeclared Laya policy recheck

The current source binds optional operator-declared thresholds to the snapshot
and requires the policy to precede the relevant runtime outputs. Reports assess
coverage, independent groups, accuracy delta and runtime identity per category
and language. The annotation protocol now describes both policy-bound and
unbound reports. Four focused evaluation tests passed. No real labels, live
qualification or promotion authority were established. Plan revision synchronized
through `plan_task_edit` for `task_laya`.

### PR inventory and unmerged comparison

The GitHub API returned 29 PRs and 4,368 changed-file entries. The existing PR
register now includes head SHAs, file counts and ancestry against local HEAD.
Twenty-four of 25 merge commits were ancestors. PR #1's head was an ancestor
although its reported merge commit was not. Unmerged #10 and #27 heads were
also ancestors. Ancestry does not establish current behavior.

For unmerged #2 and #3, `git cherry HEAD <pr-head>` found 250 and 269 matching
patch IDs, with three and two unmatched IDs respectively. The unmatched #2
commits concern managed restart, Windows doctor encoding and a config backup.
Current managed-restart regressions passed five tests. The current doctor has
console encoding handling. The backup is a historical generated artifact.
#3 also contains a broad 16-file fixes commit. Twenty-one focused transport,
cache and preprocessing checks passed. Full semantic equivalence of #3 remains
unverified. The #27 test areas passed ten focused tests. Patch IDs and file
metadata cannot establish full feature parity. No PR was merged or published.
Plan revision synchronized through `plan_task_edit` for `task_audits`.

### Test-only observations remain separate

Test-source evidence is retained for browsing and labeled in the desktop.
It no longer seeds automatic source-candidate rules or processes. The focused
SQL and test-only fallback regression passed five tests. The desktop and MCP
guides describe the new labels. Plan revision synchronized through
`plan_task_edit` for `task_runtime`.

### 2026-12-18 — PR #3 search recall and historical contracts

A historical regression exposed a bounded candidate search omission. Repeated word-prefix matches could exhaust the backend per-file limit before the requested whole-word literal appeared. Git grep and ripgrep now apply word boundaries before limiting candidates. Real backend regression tests pass. Adjacent search checks: 19 passed. Historical search checks: 17 passed, 1 skipped for unavailable symlink permission, 2 excluded for intentionally changed private API and scope normalization contracts.

The historical request-boundary test suite is not directly compatible with current service and MCP interfaces (1 passed, 18 failed). Its failures require behavioral reconciliation against current contracts, including semantic quality, assignment normalization and scope propagation. No legacy private API was restored. The source and runtime acceptance gates remain open.

### SQL migration constraints and current semantic contracts

The source scanner now observes bounded single `ALTER TABLE ... ADD` constraints with exact table-qualified source citations. It skips incomplete statements, multiple operations and unsupported suffixes. The scan version advanced to 13. Publication was exercised with both CREATE and ALTER fixtures. The focused source suite passed 62 tests before the additional publication case, and the final SQL suite passed 7.

The historical request-boundary tests target removed private methods and aliases. The current canonical semantic suites passed 62 tests. Current reason requests require `problem`, and generic source assessment is intentionally omitted for ordinary reasoning. The historical tests cannot establish a regression in those contracts. Independent semantic quality and installed acceptance remain unverified. Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### SQL table entities in the project overview

The overview now includes source-cited SQL table declarations as labeled entity candidates, including tables without declared constraints. The bounded scanner requires a complete table definition and excludes quoted or unsupported SQL. Existing generated entities and human records remain protected. These are schema observations requiring domain review. No durable entity declaration or runtime behavior is inferred automatically.

The focused source and preprocessing suites passed 234 tests. The native rendered-draft test passed in both locales. Independent domain precision and recall remain unverified. Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### SQL foreign-key relationships

Explicit table-level foreign keys in supported CREATE and ALTER statements now
produce source observations. The overview links exact, uniquely observed table
names only when both entity candidates are present. Relationship citations
include the foreign key and both table declarations. Changed endpoint sources
invalidate the relationship. Unqualified or ambiguous names remain unresolved.
Long or unsupported statements remain outside the bounded scan.

The focused source and preprocessing suites passed 237 tests. The native
rendered-draft test passed in English and Czech. These checks cover source
observations and freshness, with independent domain review still outstanding.
Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### Cached project context freshness

A real isolated preprocessing journey exposed stale business claims in generic
context lookup after source edits, including cache hits. Lookup now rechecks
business citations within its deadline and withholds unchecked claims. The
journey exercises inventory, hashing, deferred synthesis, visible relationship
candidates and source changes. The focused source and preprocessing suites
passed 238 tests. The raw stored draft remains available to the separate
source-refreshing HTTP projection. No live model or installed host was used.
Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### Bounded foreign-key excerpts

Large CREATE TABLE statements now use the individual foreign-key declaration
as their citation, with the separately cited source and target table headers.
This preserves explicit relationships in large schemas without copying the
whole table definition. The source scan version is 16. The focused source and
preprocessing suites passed 239 tests. Adjacent lookup and freshness checks
passed 19 tests. The installed and independent-review gates remain open.

### Candidate-bound checks and roadmap linkage

The historical completion roadmap now points to the current audit and task
crosswalk. The focused knowledge, Laya and qualification checks passed against
unchanged Git-visible candidate `a67939cc10f82c7fa75ca5a0a9d121f4465cf6d15116fd6ced6f001b21b6ec23`
with HEAD `8649e5b73ab141836330957a65d64410159c2baa`. These local checks do not
establish hosted or installed acceptance. Reports remain outside Git.

The named knowledge check now includes source extraction and preprocessing
regressions. Its expanded tests passed, but the whole-tree candidate changed
during execution. A bounded before/after diagnostic identified concurrent
changes to `docs/HTTP_API.md` and `docs/PYTHON_SDK.md`. The expanded run is not
whole-tree acceptance. Source SQL and preprocessing suites passed 240 tests.
Plan revision synchronized through `plan_task_edit` for `task_audits`.

### Combined local candidate check

`tools.candidate_check` now includes the source-extraction and preprocessing
regressions in its knowledge check. Inline SQL references and table-level
foreign keys are supported. Missing source entities and relationships can be
added beside generated claims without replacing the generated claims. Scan
version 17 and project prompt version 27 trigger refresh.

The combined knowledge, Laya and qualification check passed with unchanged
Git-visible candidate `cdea2ddfeb7c424bea41146d7aca9ff8481d0b1b5fb6dc148b57737eabb34cf8`.
The report is stored outside Git. This is a local focused check, not a hosted
CI, installed runtime, hardware or independent-review receipt. Subsequent
plan and documentation updates change the candidate identity. Plan revision
synchronized through `plan_task_edit` for `task_audits`.

### Migration current-tree regression

The state-migration registry and composition tests passed 99 tests on the
current checkout. They cover supported chains and preservation/replay fixtures.
This run was not wrapped in the candidate fingerprint tool, so it is local
suite evidence without a before/after whole-tree identity. It does not prove
multi-host installation, authenticated ownership, or hosted CI. The earlier
combined execution/migration candidate command produced no result and is not
counted. Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### Verified-execution and GCI suite recheck

The current five-file verified-execution and Git change suite passed locally
(172.086 seconds). The named candidate wrapper reported the full checkout had
changed during the run, so this is not recorded as candidate-bound evidence.
The diagnostic for the preceding expanded knowledge run found concurrent edits
in `docs/HTTP_API.md` and `docs/PYTHON_SDK.md`; these files are outside the
execution test scope. Fresh unchanged-checkout verification is still needed.
Plan revision synchronized through `plan_task_edit` for `task_runtime`.

### Execution candidate retry

The five-file execution/GCI check passed again (162.313 seconds). Its second
candidate fingerprint also changed during the test, so both results remain
local test evidence only. The wrapper currently reports the changed candidate
hash but not changed file names. Record this as an evidence-tool usability gap.
No code or user data was changed by the test. Plan revision synchronized
through `plan_task_edit` for `task_runtime`.

### Verified-execution and GCI candidate pass

A third run of the five-file execution/GCI check passed and retained its
Git-visible checkout identity. Candidate SHA-256
`b96c9e7628f5081ef8f6c2d9376dd45ef4241cd507aa72618f7ddf4f17cb8297`, HEAD
`8649e5b73ab141836330957a65d64410159c2baa`. The suite covers verified execution,
receipt handoff, host Stop, Git conflict/snapshot paths and offline task merges.
This closes the local named suite for that candidate. Hosted CI, cross-platform
runs and live host authorization/receipt acceptance remain open. The report is
outside Git. Plan revision synchronized through `plan_task_edit` for
`task_runtime`.

### Migration registry/composition candidate pass

`tests/test_state_migration_registry.py` and
`tests/test_state_migration_composition.py` passed on unchanged candidate
`53272fac624b1ed2667da291893ffd49e6a11d745ceaf3c00c3f7fd8c2b65a74` at HEAD
`8649e5b73ab141836330957a65d64410159c2baa`. This closes the named local
migration suite for that checkout. Multi-host install/update and authenticated
owner acceptance remain unverified. Plan revision synchronized through
`plan_task_edit` for `task_runtime`.

### Business-logic acceptance in the named knowledge suite

The named candidate knowledge suite now runs business-logic blind-review
acceptance, repository discovery, SQL entity/relationship extraction,
document observations and preprocessing freshness alongside answer synthesis.
The focused acceptance/discovery/SQL/runner regression passed 34 tests.
Reviewer authentication, pre-registered independent multilingual labels,
representative holdouts, semantic precision/recall and live model qualification
remain open. Plan revision synchronized through `plan_task_edit` for
`task_features`.

### Expanded knowledge acceptance candidate pass

The expanded named knowledge check passed on unchanged checkout candidate
`2abff01d9598ad0ba65a2a0b5200c595ff20e067ab0e9e5d37ac36ccdeecdd8e`, HEAD
`8649e5b73ab141836330957a65d64410159c2baa`. It includes draft answering,
blind acceptance evaluation, discovery, SQL rules/entities/relationships,
documents and preprocessing enrichment. This verifies the named local tests,
not independent labels or semantic accuracy. Plan revision synchronized
through `plan_task_edit` for `task_features`.

### Combined named candidate suite

Knowledge, migration, execution/GCI, Laya and qualification checks all passed
on one unchanged Git-visible candidate. Candidate SHA-256
`d178a47884b52cd654c37b8d0c4a3d50b83d0f997d2efc9a1f200cc6be3b75e3`, HEAD
`8649e5b73ab141836330957a65d64410159c2baa`. The report is stored outside Git.
This covers the named local test sets. Hosted CI, installed package/platform,
real hardware and independent business-logic labels remain outside this run.
Plan revision synchronized through `plan_task_edit` for `task_audits`.

### Package and installed-release next action

The named candidate suite does not build/install the distribution. A fresh
isolated source snapshot was copied while the worktree candidate identity
remained unchanged at SHA-256
`cf40dce526a2da2a74e8fc4c708493b2692900603f8245a21f30bcc94e727c12`, HEAD
`8649e5b73ab141836330957a65d64410159c2baa`. Its wheel
(`3371103` bytes, SHA-256
`fc7727d4aa096ec8c5f02db03dc2a384c0816b9dd86ae1c5ed273ada35ed90fa`) and
sdist (`10470095` bytes, SHA-256
`e05b9f7bf01793ec74833039a9ed2034c7ac14784ffae79ec518c5124b058ccf`) pass
`tools/check_package_artifacts.py`; the gate confirms parity with runtime,
provider and desktop sources and absence of retired frontend payload. Both
archives installed successfully without network into separate external
venvs; each imports as version 8.2.1 from that venv's `site-packages`. These
venvs expose system site packages, so this is not the required fresh, no-deps
SDK acceptance. The audit and plan bookkeeping edits that follow occurred
after this build; its receipts bind to candidate `cf40...727c12`, not the
current Git-visible tree. Rebuild and rerun the content gate after these ledger
edits settle. Plan revision synchronized through `plan_task_edit` for
`task_ops_release`.

### Packaged SDK smoke: fresh no-deps install passed

T19 first ran against the live checkout and caught source drift in
`desktop/src/summary.rs` and `src/local_ai_hub/telemetry_aggregates.py`; that
run did not count as acceptance. To make candidate selection stable, packaging
now excludes the internal repo-wide audit and plan-reconciliation ledgers while
keeping both files in the repository. T19 asserts neither file enters the
sdist. An immutable snapshot of current selected package inputs contains 3309
files (48,868,255 bytes), source snapshot SHA-256
`e4dcde021e822707d72b0725d00ed03a3a7810e88f39c50cae290ddb6172a86e`.

Command: `python -I -B tests/test_t19_packaged_sdk_smoke.py`, with
`T19_PACKAGE_SOURCE_ROOT` set to that snapshot and isolated builder versions
pip 24.3.1, setuptools 84.2.1, wheel 0.48.0. Result: 4 tests passed. T19 built
an sdist (`22ce0629dccd5b907ac5c505832bd1bd057413e428f2cf2bdc68b462bccc9637`)
and wheel (`0db0bc68c0eb3141d0aab1f26bb2e22b8d5ff048178454363090773b940e5c59`),
installed the wheel into a fresh `--no-deps` venv, verified imports resolve
only inside that venv, loaded installed defaults, and generated seven MCP tool
schemas. Installed and distribution versions both report 8.2.1. SDK runtime
state and user install layout remained untouched. Receipt:
`C:\Users\Adam\AppData\Local\Temp\t19-packaged-sdk-dg11bkd3\receipt.json`.
Post-run comparison found zero changed or missing selected inputs in the live
checkout.

Focused updater rollback/migration tests also passed: 11 cases across
`test_update_commit_journal_migration_and_rollback`,
`test_update_applies_consecutive_steps_or_restores_install`, and
`test_update_migrates_projection_ownership_and_restores_current_state_on_failure`.
They use isolated temporary installs but stub service activation and dependency
installation. They do not prove a real service upgrade or rollback.

This closes T19 fresh no-deps SDK smoke for this selected source snapshot;
the receipt explicitly sets `production_release_approved=false`. The isolated
installed transaction below now covers payload upgrade and rollback. A real
managed service, hosted CI, and supported-host acceptance remain unverified.
Plan revision synchronized through `plan_task_edit` for `task_ops_release`.

### Isolated installed upgrade and rollback

Ran the candidate wheel against two disposable installs under
`C:\Users\Adam\AppData\Local\Temp\lahub-real-update-acceptance-b6tmxlcw`.
The 8.2.1 wheel is the T19 candidate above (SHA-256
`0db0bc68c0eb3141d0aab1f26bb2e22b8d5ff048178454363090773b940e5c59`). The
8.2.0 baseline wheel was built from the same selected source snapshot with only
project and package version declarations adjusted; it is not an archived
8.2.0 release. The offline wheelhouse contains 47 wheels.

Success transaction: `install_candidate` replaced the temporary payload,
installed the candidate and runtime dependencies from the wheelhouse, passed
`pip check`, migrated state at schema 23, and reported success. Installed CLI
reported `Local AI Hub 8.2.1`. Rollback transaction: injected candidate
readiness failure after install; updater restored payload, virtual environment,
configuration and state, reported `previous_install_restored=true`, and the
restored CLI reported `Local AI Hub 8.2.0`. Both recovery directories were
removed after verified transactions.

Limits: `prepare_dependencies` was stubbed to seed the wheelhouse produced by
the earlier real `pip download`; actual offline runtime installation and
`pip check` ran. Service stop/start was stubbed, with failure injected at
candidate start; no Hub service process was started. This does not prove a
historical 8.2.0 binary, managed-service readiness, hosted CI, or acceptance on
other supported hosts. Candidate-bound receipt:
`C:\Users\Adam\AppData\Local\Temp\lahub-real-update-acceptance-b6tmxlcw\receipt.json`.
Production release approval remains false.

### Managed-service upgrade rollback smoke

A second disposable install transaction under
`C:\Users\Adam\AppData\Local\Temp\lahub-live-service-update-cj_nzwvz`
used the real service lifecycle on port 59382. The candidate 8.2.1 service
started and passed `start_service` readiness. The harness then injected failure
after readiness. The updater stopped the candidate, restored the previous
payload, virtual environment, configuration and state, started the 8.2.0
service, and verified previous-service readiness. The transaction correctly
returned `success=false` and `previous_install_restored=true`. Cleanup stopped
the restored service; port 59382 was free and rebindable.

This baseline also installed all core dependencies before the update. An
earlier attempt omitted those baseline dependencies and failed service startup
on `ModuleNotFoundError: No module named 'psutil'`; its isolated supervisor was
stopped. Corrected run passed. As above, 8.2.0 is a local rebuild from the
candidate source with version declarations adjusted, not an archived release.
`prepare_dependencies` seeded the 47-wheel wheelhouse downloaded earlier;
runtime installation, `pip check`, service start/stop and both readiness checks
ran for real. No user Hub process was touched. Receipt:
`C:\Users\Adam\AppData\Local\Temp\lahub-live-service-update-cj_nzwvz\receipt.json`.
Hosted CI, historical-release rollback, and other supported-host acceptance
remain open; production release approval remains false.

### Business-logic reviewer authentication is implemented; acceptance remains open

`business_logic_acceptance.assess()` now separates metric status from reviewer
acceptance. Offline `signature-payloads` emits canonical Ed25519 payloads for
the gold-label and mapping reviews. Payloads bind each review to the candidate,
source packet, gold set, mapping, reviewer ID, and signed blind-review
attestation. Assessment loads public keys only from the selected Hub config's
`[agent_state.problem_reviewers]`; caller-supplied public keys are not accepted.
It rejects identical reviewer keys. Missing signatures leave overall status
`unverified` and CLI exit code 3. Valid configured signatures can authenticate
the review result, but evaluator always reports `promotion_authorized=false`.

Focused command: `$env:PYTHONPATH='src'; pytest -o addopts='' -q
tests/test_business_logic_acceptance.py tests/test_business_logic_evaluation.py`.
Result on working-tree fingerprint
`d7b27a7d27f91933b46126c6499e57513e2b47fa56b0c9e9b0b79d15776d6fae`
(HEAD `8649e5b73ab141836330957a65d64410159c2baa`): 11 passed in an isolated
Python 3.11 environment with `cryptography` 51.0.1. The tested source SHA-256
values were `business_logic_acceptance.py`
`5c193a6f4aed1cc1d43469a113d79c40c7a06b9fdd2e8fa08fbd8f43719004ce`,
`reviewer_signatures.py`
`33d7b74cca6342e7f6beca4330cd71f6084728c0c0ffe1dc011b86d694e7c306`, and
`test_business_logic_acceptance.py`
`b58cb906206ed08f17a5c057af43655a072af86bd6633d4b069e06715d41d587`. The
normal pytest config requests xdist (`-n --dist=loadfile`), unavailable in both
test environments; focused runs override only `addopts`. The checkout's active
Python lacks `cryptography`, so its run reported 8 passed and 2 skipped. The
isolated run executed all 11 tests, including signature verification,
duplicate-key rejection, and an authenticated CLI/config roundtrip. The CLI
roundtrip passed with `PYTHONPATH` set for its subprocess. Later ledger edits changed the workspace fingerprint; tested
code-file hashes remain unchanged.

This closes unsigned metric-green acceptance and adds the configured-key
verification path, not end-to-end business-logic acceptance. Configured
reviewer identities must be provisioned as distinct real people;
signatures cannot prove that administrative fact or actual blindness. Real
independent labels, multilingual holdouts, semantic accuracy, full graph and
history, arbitrary-project end-to-end acceptance, and promotion integration
remain open. Plan revision synchronized through `plan_task_edit` for
`task_audits`.

### Business-logic source-generation smoke

Current dirty-checkout candidate fingerprint
`36ff591fbe1d8a4b85481872ca47f1a9a27ec4cabdf4ca964b4aeb3daf2e9be4`
(HEAD `8649e5b73ab141836330957a65d64410159c2baa`):
`tests/test_repo_knowledge_business_generation.py`,
`tests/test_business_logic_refresh.py`, and
`tests/test_business_logic_query_projection.py` passed **30 tests** in Python
3.13.2. The tests exercise project preprocessing, source-bound process/rule
publication, on-demand refresh admission, and desktop-to-HTTP query projection.
Parameterized source fixtures cover Python, TypeScript, Go, Rust, and C++.
Validation used external test-environment `tree-sitter-language-pack==1.18.0`
and `tree-sitter==0.27.0`; no dependency was added to the repository.

This verifies the deterministic source generation and exposed query paths on
synthetic projects. It does not prove a live model completed business-logic
synthesis, semantic accuracy, independent blind review, or arbitrary-project
coverage. Those acceptance gaps remain open.

Focused project-card completion and stale-source tests also passed on dirty-
checkout fingerprint
`5c35cf2283dc0c3d8ac1c8c7e99e82ae9bc1877924dea05b4c0767860b7604af`
(HEAD `8649e5b73ab141836330957a65d64410159c2baa`):
`tests/test_preprocessing_enrichment.py::test_project_card_generates_source_cited_business_logic_draft`
and
`tests/test_preprocessing_enrichment.py::test_project_business_logic_is_not_persisted_if_source_changes_during_synthesis`
passed **2 tests**. The first covers evidence assembly, stubbed-model response
validation, persisted `generated_draft`, freshness, and query projection; the
second rejects a draft if source changes during synthesis. This proves the
project-card transaction and its stale-input guard, not live model inference.

The one-shot live status check returned `active_model=null` and
`gpu_admission_state=background_lease`; no new inference was started. Live
arbitrary-project completion remains the next acceptance gate.

**Runtime gate refresh (2026-12-18):** The earlier readiness observation is no
longer current. A fresh one-shot status reports Hub 8.2.1 online, active model
`qwen2.5-coder:3b`, GPU admission available, and nominal VRAM. However, the
registered checkout is already actively preprocessing: phase `files`, 30 of
3,446 files in semantic-card generation, 2,187 cards awaiting enrichment,
65.2% overall progress. No second live generation job was started while that
shared worker was busy. The current tree snapshot is HEAD
`8649e5b73ab141836330957a65d64410159c2baa`, dirty fingerprint
`a2b1ffd1d786392508b62147d68d7611bcee67888ffe573fcef8ff25af5fb60d` (2,013
changed paths). This does not change the acceptance result: no live arbitrary
project has yet been refreshed and persisted through the real model path.
Resume that probe after existing preprocessing releases the shared worker;
keep semantic accuracy, independent blind review and V4 multi-clone acceptance
open meanwhile.

**Archived rollback artifact check (2026-12-18):** The public GitHub releases
collection currently returns only `v5.1.4`, with no release assets. The exact
`v8.2.0` release lookup returns HTTP 404. Therefore the successful isolated
8.2.1 rollback drill still uses a locally rebuilt 8.2.0 baseline; it is not
historical-release rollback evidence. The available older release has no
published wheel and is not accepted as a compatible rollback candidate. The
archived-release rollback gate remains open.

**Exact-candidate hosted CI check (2026-12-18):** GitHub's check-runs endpoint
for local `HEAD` `8649e5b73ab141836330957a65d64410159c2baa` returned HTTP 422,
`No commit found for SHA`. This is not a failing workflow; the exact candidate
is absent from the public repository, so hosted CI cannot currently supply
candidate-bound evidence. The checkout is also broadly dirty, so publication
must wait for a reviewed, intentionally scoped candidate.

### Path-scoped Git status false-clean on untracked directories

**Finding and fix (2026-12-18):** A path-scoped `git_status` query for
`.local-ai-hub/knowledge/processes/auto-proc-00842b81d3753153e07545cc.json`
returned `clean=true` and zero changes. The root-scoped Hub response listed
`.local-ai-hub/knowledge/` as untracked, and an exact native status check
confirmed the requested file was untracked. `mcp_tools_repo.py` filtered only
exact paths and descendants. Git's normal porcelain output collapses the
untracked subtree to its ancestor directory, so the wrapper dropped the only
matching status and falsely declared the child path clean.

Path filtering now retains an ancestor directory entry when it contains the
requested path, preserving its original spelling and count. The new regression
failed before the fix; afterward the focused
`tests/test_mcp_nested_compaction_contract.py` module passed **10 tests**. The
tested source SHA-256 values are `mcp_tools_repo.py`
`d328a04075a03d47a4cf525d6be8a735976c62b5c3013f31ef52d134a7a8ffd6` and
`test_mcp_nested_compaction_contract.py`
`ec95f3e314df67dd2c6062d4b7eb9ba2cdde18f9f7aa51dc15a4eca9e8e14116`.
The post-test dirty tree snapshot is HEAD
`8649e5b73ab141836330957a65d64410159c2baa`, fingerprint
`f54b88d5686a0ae6c42ec6aec8bc93d48957caa20a36261bca92b3af38471441` (2,782
changed paths, including ongoing generated knowledge files). This is focused
source/test evidence only; the changed source has not been loaded into the live
Hub runtime, and no installed-candidate path-scoped acceptance is claimed.
The indexed impact call fell back to a truncated workspace-wide scan, and a
semantic `local_ai_task explore` request failed terminally with
`gpu_outcome_unknown`; no inference retry or reservation release was attempted.
Independent review remains open.

**Latest runtime gate observation (2026-12-18):** A subsequent one-shot status
reported active model `mimo-v2.6:9b-q4_K_M`, GPU admission available and nominal
VRAM, but `preprocess_status` still showed the registered 3,446-file checkout
waiting for model/resources at 30 files processed and 2,203 cards awaiting
enrichment (65.2% overall). The terminal inference error named the previous
`qwen2.5-coder:3b` request and retained its reservation. No further inference
was issued. Live arbitrary-project business-logic generation remains unverified.

**Runtime path-filter recheck (2026-12-18):** The exposed path-scoped Hub
`git_status` still returned `clean=true` with zero modified and untracked
paths for the same generated child (`req_1d35d361e246`). A fresh root-scoped
response listed `.local-ai-hub/knowledge/` as untracked (`req_e31d48824e9d`),
and repository state still listed the exact child path (`req_271889d66a83`).
The checked source still has the fix at SHA-256
`d328a04075a03d47a4cf525d6be8a735976c62b5c3013f31ef52d134a7a8ffd6`; the
live endpoint therefore fails the acceptance probe and does not demonstrate
that this source is loaded. Current root status reports 902 modified and 304
untracked paths, no staged paths, on HEAD
`8649e5b73ab141836330957a65d64410159c2baa`; the tree remains unsuitable for a
safe whole-checkout reload. Keep runtime acceptance open until an
intentionally scoped candidate can be loaded and the exact query returns the
ancestor entry with `clean=false`.

### Business-logic focused regression recheck (2026-12-18)

Command: `python -m pytest -o addopts='' -q
tests/test_repo_knowledge_business_generation.py
tests/test_business_logic_refresh.py
tests/test_business_logic_query_projection.py` with `PYTHONPATH=src`.
Result: **30 passed in 16.53s**. Post-run repository state reports HEAD
`8649e5b73ab141836330957a65d64410159c2baa`, dirty-tree fingerprint
`fd4a40835ec56a85972c5efb35a5c89675462df9cd5cf1c7444f044fac2fcd3d`, and
3,288 changed files. Exact test-file SHA-256 values:

- `tests/test_repo_knowledge_business_generation.py`:
  `b4c79ca52645a7d56c6d90f0d1353d40d85fe2670ae556eaa91b1f0e9d873c40`
- `tests/test_business_logic_refresh.py`:
  `4e9c23c57de51490d28b4da4fc128689173380cfa6dbce7149d8c3dd0af4a3a7`
- `tests/test_business_logic_query_projection.py`:
  `0c33ee9e655d567bfad372891147467b344e03b0d0f61b92e73054e34b97cc04`

This verifies the named checkout regressions for source-driven generation,
refresh and query projection. It does not establish current live-model
generation, independent reviewer identity, gold-label quality, multilingual
holdouts, or end-to-end generation for arbitrary external projects. Keep those
acceptance gates open.

### Cross-language business-test references (2026-12-18)

Static business-test references now cover bounded JavaScript, TypeScript, TSX
and JSX named relative imports, including aliases, plus namespace imports with
direct `namespace.symbol(...)` calls after masking strings and comments,
alongside existing Python references.
Source-bound JavaScript/TypeScript business rules can now link to matching
indexed test calls. The reference stores the test digest and remains explicitly
`runtime_verified=false`; it does not prove assertions, execution or coverage.
Unsupported import forms, parsers, multiline namespace calls and ambiguous
targets remain unresolved. Focused business-logic suite passed **34 tests**
across source reference, generation, refresh and query projection modules. F1
remains open for broader semantic quality, complete test relationships,
arbitrary-project acceptance and live runtime evidence.

### Inline-test process candidates (refined 2026-12-18)

Tree-sitter call-sequence extraction now excludes recognized test functions and
test-scoped Rust modules instead of suppressing an arbitrary source-line window.
The inline Rust regression keeps an adjacent production sequence and excludes
filesystem setup calls in `#[test]`. Focused sequence/business generation suite
passed **82 tests**, and the regression passed independently. This remains a
syntactic filter, not proof of process meaning; unrecognized test-framework
markers and broader semantic quality still need acceptance coverage. Arbitrary-
project E2E acceptance remains open.

### Business-source file-size coverage (2026-12-18)

Source-bound business guard and process analysis now accepts files up to 8 MiB,
matching the Tree-sitter parser bound, instead of rejecting files above 256 KiB.
The resumable source-scan regression places a refund rule after 120,000 comment
lines in a file larger than 1 MiB and verifies publication, `complete` scan
status, and zero skipped files. The focused discovery/guard/process/business-
query suite passed **95 tests**. Files larger than 8 MiB remain skipped and mark
the project scan partial; chunked parsing and arbitrary-project coverage remain
open.

### Inline Python test scope exclusion (2026-12-19)

Python business-rule extraction and direct-call process extraction now omit
conventionally named inline test functions (`test`, `test_*`, and `testCamel`)
and test classes (`Test*`, `*Tests`, `*TestCase`, and subclasses of
`unittest.TestCase`) while preserving adjacent production functions. The same
scope filter covers Python guard, returned-decision,
match-decision, arithmetic-return and call-sequence candidates; the state
transition visitor skips test function and test-class bodies explicitly.
Regressions verify production refund/status evidence and checkout sequences
survive while test-only exceptions, transitions and calls do not leak into
published evidence. The focused discovery/guard/process/business-query suite
passed **95 tests**. This follows Python naming conventions and does not detect
every framework's arbitrary test marker or helper naming; source-derived
process semantics, files over 8 MiB, and arbitrary-project/live-runtime E2E
acceptance remain open.

### Test observations remain available to project overview (2026-12-19)

The Python inline-test exclusion initially removed assertions from test-file
overview evidence as well as production-candidate extraction. Test files now
opt into source observations for overview only; those rows remain labeled
`test_observation`, while production paths use the test-filtered default. A
second compatibility correction limits the opt-in keyword to test paths, so
existing production integrations and their narrow test doubles keep the
original call contract. The exact SQL-plus-test overview regression and the
parsed-source scan-bound regression passed, then the full focused `knowledge`
candidate set passed **284 tests**. This verifies the named checkout paths;
it does not close independent real-project quality review or live runtime
acceptance.

Candidate-bound wrapper caveat: `python tools/candidate_check.py --check
knowledge` returned failure with `candidate.unchanged=false` and a test exit code
of 1 during the initial run. Its compact output exposed only an output hash, not
the failing test name. Re-running the exact nine pytest modules directly
identified two failures introduced by the test-observation opt-in; both were
fixed, and the same nine modules then passed **284 tests**. This direct rerun
does not repair the missing unchanged-candidate receipt: the checkout remains
heavily dirty, so release/current-head acceptance remains open.

### Runtime readiness recheck (2026-12-19 00:12 UTC)

A fresh one-shot `local_ai_status(detail="brief")` returned Hub 8.2.1 online, Ollama online, `active_model=null`, GPU admission `preparing_model`, nominal VRAM, and `degraded=false` (`req_dfeaa74f1ce9` was the earlier background-lease sample; current request returned `preparing_model`). No model request was started. Live arbitrary-project business-logic generation remains unverified; resume only after the active model and GPU admission are ready. This readiness sample does not prove that the registered checkout's background preprocessing is complete.

### Desktop, recovery and route continuation (2026-12-19)

The former desktop PID 8068 (created at 00:12+01:00) is now absent. After it exited, `python tools/hubctl.py desktop` launched candidate PID 20224 from the installed path at 01:33+01:00, after the file replacement at 00:51; HKCU autostart still points to that path. The `consume_built_binary` installer branch validates and then performs only `os.replace(binary, target)`, returning before launcher, autostart, or settings changes. Accessibility inspection of the candidate window showed Hub online, All projects selected, 1 active request, 0 running/queued jobs, no loaded model, and no current-session telemetry. The Projects navigation click failed with `GetCursorPos failed: Access is denied. (0x80070005)`; a fresh accessibility read showed the same overview. Screenshot capture failed with `Direct3D11CaptureFramePool.CreateFreeThreaded failed: The GPU device instance has been suspended. (0x887A0005)`. No further UI input was attempted. Candidate-bound app launch is proven; project/recovery view E2E remains blocked pending manual navigation. `tools/install_desktop.py` has no restart/stop option; no process was forcibly terminated.

Desktop source already consumes sanitized `route` fields: the Requests/Telemetry history column map includes `route`, and Home active-request labeling uses the response's `route` when present. Existing UI tests cover `/api/reason` route labels/details and redacted fallback. The live overview supplied no route or current-session telemetry, so persisted-route display in this installed run remains unverified; no extra desktop patch was needed for field consumption.

Focused current-source Rust UI check `cargo test --locked --offline --manifest-path desktop/Cargo.toml -j 1 recent_request_route_fallback_and_details_are_bilingual --bin local-ai-hub-desktop` passed **1 test**. It verifies synthetic sanitized `/api/reason` route details in English and Czech; it does not replace the missing installed-window telemetry observation.

Current Hub readiness is 8.2.1 online, Ollama online, hardware profile `high`, GPU admission `available`, `active_model=null`; VRAM telemetry reports `sample_pending`, stale, and `vram_pressure=unknown`. No further inference was started under unknown VRAM telemetry. The last confirmed physical route in this continuation returned exact `ROUTE_OK` through `mimo-v2.6:9b-q4_K_M`, with no retry or fallback; `admission_state=degraded` and `advisory_only=true`, so normal admission and quality acceptance remain open.

Four focused model-qualification regressions passed **10 tests** under Python 3.13.2 with `python -m pytest -q -o addopts=`. The recovery-journal contract suite passed **24 tests** under the same interpreter. A bare `pytest` launcher resolves to Python 3.11 and fails before collection on configured `-n --dist=loadfile`; that interpreter also lacked `psutil`. Project Python 3.13 has `psutil 7.2.2`, so no dependency or repository configuration was changed. Desktop retry UI recheck confirms the backend contract exactly: only failed `review`/`review_diff` jobs with `scheduler_queue_full`, `safe_to_retry=true`, and no `outcome_unknown` can retry; payload is `{action,job_id,root}` without retry-only confirmation.

Recovery remains incomplete: `POST /api/recovery-journal` accepts only `action=inventory` and reads metadata. It does not expose replay or restore. Inventory/UI tests and journal availability do not prove restoration of user data; an installed-desktop recovery E2E is still required. The most recent root index snapshot remains running in deterministic finalization with only 320/3,625 code-indexed files and 2,813 pending card enrichments; no later completion evidence was collected. The paginated RAG list has 29 workspaces and is not equivalent to the 91-project preprocessing registry, so all-project completion remains unverified.

Recovery source regressions were rerun under Python 3.13.2: `tests/test_recovery_journal_contract.py` passed **24**, and `tests/test_http_readonly_recovery.py` plus `tests/test_bounded_work_recovery_phase.py` passed **62** in 183.51s. These cover journal contracts, unavailable-journal behavior, and bounded-work handoff recovery. They still do not demonstrate restoring a user's file through the installed desktop.

### Focused knowledge wrapper recheck (2026-12-19)

`python tools/candidate_check.py --check knowledge` completed its named check with exit code 0 in 43.531 seconds and output digest `728b064711183ccfae7666098ee12bd5c1dfa9bda59209e1196ba988a4748979`. The wrapper correctly returned overall failure because `candidate.unchanged=false`; its reported post-check candidate was HEAD `8649e5b73ab141836330957a65d64410159c2baa`, SHA-256 `f731039e98b1022ab6d7f9eb77e5d75cac5a9d883fdc68bb3c778b9bd20a7300`. The test result is positive focused evidence, not an unchanged-candidate receipt. Do not retry until the tree can remain stable through the check. Current one-shot Hub status also has `active_model=null`, GPU admission available, and VRAM telemetry unknown/sampling; no live inference was attempted.

### Live preprocessing gate recheck (2026-12-19 00:30 UTC)

After `local_ai_status` reported `active_model=null`, GPU admission available, nominal VRAM, and `preprocessing.status` degraded (`req_4bb5bfcb2f3c`), one targeted `local_ai_repo(action="preprocess_status")` read showed the registered `.local-ai-hub` worker actively running, unpaused, at deterministic phase 4/14. Facts/routes covered 3,625/3,625 files; overall progress was 20%, with 2,813 pending enrichments, and zero failed, terminal, or unknown file-card enrichments (`req_882d87fba1bc`). This is active work, not a terminal failure. Do not start a duplicate refresh. No model inference was issued; live business-logic publication and quality remain unverified until the existing pipeline reaches those stages.

### Live business-logic query acceptance recheck (2026-12-19 00:37 UTC)

Read-only `knowledge_query("business logic overview")` on the registered current root failed with HTTP 413: business logic and citations exceed the response budget. Reducing `limit` to 1 did not resolve it. A narrower `business logic source page 0` query succeeded but returned `source_page_only`, no records/evidence IDs, `project_id=null`, 3,625 total files, and next page 1 (`req_6d027e41f8fb`). A narrow `business logic search authorization` query returned no matches, `page_scan_status=partial`, `answer_status=declarations_only`, `project_id=null`, and issue `source_page_only` (`req_66f0febe4c76`). These live calls demonstrate that a business-logic overview is not currently readable for this project and search has no complete generated catalog. The registered preprocessing worker is still running its deterministic phase; do not launch a duplicate refresh or infer model quality from these empty results.

### Business-logic paging response-budget correction (2026-12-19 00:47 UTC)

Root cause confirmed in `src/local_ai_hub/mcp_response_compact.py`: MCP preserves each business-logic claim with its cited evidence as one graph and returns HTTP 413 when the complete graph cannot fit. The HTTP overview route attached the entire project draft without applying the requested `limit`, so `limit=1` did not bound the generated payload. The source-page route returned page metadata but dropped the page's actual draft.

The route now limits overview claims to the requested count (bounded to 1–8), retains evidence only for included claims and summary, and supplies omitted counts plus `business logic source page 0` when truncated. Oversized projections progressively drop claims while keeping citations intact; if one claim still cannot fit, the response exposes a small navigable status object. Source-page queries now include that page's freshness-checked business-logic draft once, without duplicating it in the overview field.

Validation: `tests/test_business_logic_query_projection.py` passed **11 tests**, including citation-preserving limit and oversized-citation pagination; `tests/test_preprocessing_enrichment.py::test_project_card_generates_source_cited_business_logic_draft` passed **1 test**; targeted `git diff --check` passed. Hub `review_diff` accepted a queued asynchronous review (`job_id=a22480d6c3784bd0b5120c6225c470b2`); no review result was received, so review remains unverified. No live query was issued after the change: current Hub readiness had `active_model=null`, and the prior live query failed before returning generated content. Arbitrary-project runtime, full response-envelope behavior, live model quality, and stable-candidate acceptance remain open.

### F4 model-provisioning reservation recheck (2026-12-19 00:52 UTC)

A fresh `gpu_reservation_status` read returned `reservation_present=false`, `state=free`, and `manual_intervention_required=false` (`req_4f3df66933bf`). No reservation was released. This supersedes the older `reservation_fence_without_owner_metadata` blocker in `plan_hf_model_provision_20261123/task_stage`; the task was updated through `plan_task_edit` (`req_685d3715e280`) and remains `in_progress` because there is no live inference receipt, `active_model` is null, and installed/model-quality acceptance remains open. `plan_382d8377f040/task_fp4_inventory` remains blocked pending explicit model-source/download approval and consent to share contact information; no models were fetched and no contact was made.

### Business-logic source-page desktop rendering (2026-12-19 00:59 UTC)

The API's bounded source-page draft was initially nested at `business_logic_source_page.business_logic`, while the desktop displayed only a top-level `business_logic_draft`; this would have shown the empty-page warning despite a valid cited draft. `desktop/src/views/knowledge.rs` now renders either location, preferring the existing overview field. The focused Rust UI regression passed **1 test** in both English and Czech. Existing Python projection regressions remain **11 passed** plus the source-cited generation test **1 passed**. Desktop rendering and the API response shape now agree; installed-app E2E is still open.

### Live preprocessing resource wait (2026-12-19 00:59 UTC)

A fresh `preprocess_status` shows the registered root `running` but waiting for worker/model resources: current phase has 31/3,625 files processed, 2,893 enrichments pending, 65.2% overall progress, and only 3 code-indexed files (`req_45d140766d41`). Hub status is online, `active_model=null`, GPU admission available, VRAM nominal (`req_581589800276`). No inference was started. `plan_hf_model_provision_20261123/task_lazy` was refreshed through supported plan API (`req_d442a1f22153`; mutation applied despite a response-budget error, then verified with `req_17e199222f9c`) and remains `in_progress` until the worker reaches safe idle and clean-cache first use is separately verified.

### Laya idle-unload policy alignment (2026-12-19 01:06 UTC)

The lifecycle implementation already protects in-flight calls and treats timeout `0` as disabled, but shipped defaults and config validation contradicted the user's ten-minute request: defaults used 60 seconds, config rejected `0`, and `config.toml.example` used 600. Aligned `DEFAULT_IDLE_UNLOAD_SECONDS`, repository and packaged defaults, and docs to **600 seconds by default**, `0` to disable, and accepted range `0–86,400` seconds. No model was loaded or synthetic inference generated. Focused lifecycle/config/defaults tests passed **64 tests**; targeted `git diff --check` passed. Live provider close, GPU memory release, reload latency, and idle timing remain unverified under a real Laya session.

### Live preprocessing registry snapshot (2026-12-19)

Read-only `hubctl status --json` and `GET /api/preprocess/projects` show 91 registered projects: 46 complete, 5 queued, 4 running, 35 waiting, 1 missing, and 0 error. Preprocessing is enabled and globally unpaused with a limit of 9 concurrent projects. The counts agree across the two surfaces; 44 available roots remain queued, running, or waiting.

The missing registration is `D:\local-ai-hub-validation-20261217\live-fixture`. A direct existence check found the root absent; its parent contains only `resume-current\temp`. I did not recreate, move, or unregister it. No user data, backups, or copies were written.

A separate root-scoped snapshot for `C:\Users\Adam\.local-ai-hub` (`req_2e7eb5f0929f`) showed active phase `project` at 97%: 3,625/3,625 hashed, lexical, and deterministic files; 3,364/3,625 RAG files with 2 read-uncertain; 3 demand-indexed code files; 3,579 pending card enrichments. No refresh was issued because the worker was active. This does not prove completion of the other registered roots.

## 2026-12-19 — Desktop safe retry contract

desktop/src/views/requests.rs now sends the exact async-job retry arguments {action, job_id, root}. The retry click path submits directly without a retry-only confirmation prompt. Existing cancellation and continuation confirmations remain covered separately.

Validation: cargo test --manifest-path desktop/Cargo.toml safe_async_job_retry_uses_backend_contract_without_confirmation --offline -j 1 --quiet passed: **1 passed, 0 failed**. This verifies the desktop request payload builder; installed desktop interaction remains unverified.


## 2026-12-19 — Live runtime and install recheck

Hub readiness: online, Ollama online, active model qwen3.5:9b-q4_K_M, GPU admission available, VRAM nominal. One distinct reason request routed to mimo-v2.6:9b-q4_K_M and made 1 physical call (517 input, 16 output tokens), then returned status 500 with outcome_unknown=true and no content. It was not retried. A preceding request with a 256-token input budget was rejected before dispatch (0 physical calls).

Installed desktop process PID 20224 runs C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe. HKCU Run value remains that path with --tray. Installed file timestamp: 2026-12-18T23:51:24.4404920Z. File version metadata is null. desktop\target\release\local-ai-hub-desktop.exe is absent, so installed-binary equality to a current candidate build and exact source revision remain unverified. No replacement performed during this recheck.

## 2026-12-19 — Release candidate installed; runtime still old

The Windows offline release build completed from the current master checkout at HEAD 8649e5b73ab141836330957a65d64410159c2baa in 3m49s. Worktree remained heavily dirty and unstaged (910 modified, 307 untracked); build therefore reflects the current working tree, including its existing desktop changes. Candidate SHA-256 1b709acb676ea7dba3c560c1164a70ed5f47c3cce05bdbbab17ba3587acca564 differed from the installed executable SHA-256 022555177a43bdebe30e52c6b7dcad6a9b3965ffc8f52c2e1d2e4ddeaef935f5.

Moved the release executable into bin/desktop/8.2.1/local-ai-hub-desktop.exe with same-volume replacement; no backup or copy. Post-move SHA-256 matches the candidate. Existing process PID 20224 predates replacement and may still run its mapped old image. HKCU Run still points to this path with --tray. The installed binary change is verified on disk, but its running behavior is not yet verified.

The accessibility tree can be read from the installed window. Projects navigation via click and keyboard both failed before changing the view; a fresh observation remained on Home. Error: GetCursorPos failed: Access is denied. Manual UI recovery/indexing remains unverified.

Fresh index snapshots: global registry 91 roots (46 complete, 6 queued, 3 running, 35 waiting, 1 missing); enabled and unpaused. Missing root remains D:/local-ai-hub-validation-20261217/live-fixture. Root .local-ai-hub is still running at 97% with 3,627 deterministic files, 3,366 RAG files, 285 demand-indexed code files, and 3,581 pending file-card enrichments. No refresh issued.
## 2026-12-19 — Post-install and qualification regression check

Current checkout qualification suite: python -m pytest -q tests/test_task_qualification.py — 49 passed in 3.32s. It exercises task qualification/evaluation behavior; it does not prove all live routes or installed UI behavior.

After a verified 60-second wait on the live Hub service process (PID 33404 remained present), root preprocessing advanced from 97% project synthesis to 99% diagnostics. Current root metrics: 3,627 deterministic files, 3,366 RAG files, 2 read-uncertain, 283 demand-indexed code files, 3,581 pending file-card enrichments. Global registry has no newer snapshot in this check; previous count remains 91 roots, 46 complete, 44 queued/running/waiting, 1 missing.

Post-install check confirms installed executable SHA-256 1b709acb676ea7dba3c560c1164a70ed5f47c3cce05bdbbab17ba3587acca564 and unchanged HKCU Run command with --tray. Process PID 20224 was created before replacement. Restart and end-to-end UI verification remain pending because UI input returns GetCursorPos failed: Access is denied.

## 2026-12-19 — Index progress follow-up

A later root-scoped snapshot (req_1e1350a84c0d) no longer showed diagnostics at 99%. The prior run recorded last_complete_at, and a new incremental run is now active at overall 20%, phase deterministic. It reports 10 changed files, 3,627 deterministic files, 3,617 lexical/RAG files, 2 read-uncertain RAG files, 347 demand-indexed code files, and 3,574 pending file-card enrichments. This is evidence of continuing progress; project indexing is not yet complete.
## 2026-12-19 — Incremental lexical progress

The new incremental run advanced through deterministic finalization into lexical indexing (phase 5/14), overall 25%, FTS5 3,617/3,627 files (99.7%). Root metrics remain 3,627 deterministic, 347 demand-indexed code, 3,366 RAG, 2 read-uncertain, 3,574 pending file-card enrichments. Hub PID 33404 remained live and CPU time rose from 9,698.6 to 9,794.1 seconds during the following 60-second wait. Indexing continues within existing resource limits.
## 2026-12-19 — Installed desktop restart and current blockers

The installed executable still matches the built candidate SHA-256 `1b709acb676ea7dba3c560c1164a70ed5f47c3cce05bdbbab17ba3587acca564`. HKCU Run entry `Local AI Hub` remains pointed at that path with `--tray`. Old desktop PID 20224 hid to tray after WM_CLOSE, so it was terminated only after Home showed no running or queued jobs and no edit in progress. Fresh PID 17824 launched from the same installed path. The fresh desktop AX state showed Hub online, loaded model `mimo-v2.6:9b-q4_K_M`, no current work, zero running/queued jobs. UI interaction remains blocked: `GetCursorPos failed: Access is denied`; screenshot capture also failed with Direct3D11 `0x887A0005`. Home is visibly live; Projects route was not verified through UI.

Current root-scoped preprocessing snapshot is still active, not complete: 20% overall, phase 4/14 `deterministic`, phase action `Facts & routes extraction: 3627/3627`, 3,627 deterministic files, 3,625 lexical files, 3,366 RAG-indexed files, 2 RAG read-uncertain files, 320/3,627 demand-indexed code files, 3,574 pending file-card enrichments, zero failed enrichments. Hub reports `finalizing`, progress age 166.1 seconds. RAG listing returns 29 records: 26 marked registered with available roots, 3 unregistered records with no root path. This inventory does not reconcile with the separate 91-root preprocessing registry; all-root completion remains unproven.

A fresh `local_ai_task(action=explore)` was rejected before dispatch with HTTP 409 `gpu_outcome_unknown`; no new physical inference was made. `gpu_reservation_status` reports active generation `8b90f4dacd7d485e8603a33dcb2b0825`, owner `hub-scheduler:33404`, state active, unexpired, no blocking capacity leases. Reservation was retained. Prior unknown reason outcome remains unresolved; do not retry or release without owner-safe recovery. Existing focused qualification test (49/49) and desktop retry test (1/1) remain the latest test evidence; this follow-up ran no tests.## 2026-12-19 — Lease expiry and follow-up checks

After 60 seconds, `gpu_reservation_status` reported `reservation_present=false`, `state=free`, `manual_intervention_required=false`, no blocking capacity leases. I did not retry the earlier unknown reason call. A distinct short `explore` was rejected before dispatch: first `execution budget exhausted: input_tokens` at 160, then the trimmed prompt still exhausted the 512-token input budget. Both responses reported `operation_not_started=true` and `request_not_sent=true`; no live model result was produced. No further inference request was sent.

The same root index advanced from 20% / deterministic to 25% / lexical in the follow-up interval. Current snapshot: FTS5 3625/3627 (99.9%), deterministic 3627, RAG 3366, 2 read-uncertain, code index 320/3627, 3574 enrichments pending, zero failed enrichments. Status remains `running`, lexical batch in progress; ETA unavailable. The active plan task `task_endpoint_reliability_audit` was updated with this reservation and blocker state; plan revision `132d222794cd4d9b388023446565433c425300fb896c717b34d1b169432d1b8a`.
## 2026-12-19 — Registered-root status sample and safe-recovery limits

Root-scoped status reads covered 20 of the 26 RAG-listed registered roots; six responses lacked full status details. Of the 20, seven reported `complete`, two `running`, three `queued`, and eight `waiting`. This is not a full 91-root reconciliation. Examples: MutagenApp waits at 99% with 43 failed enrichments; `harfusha` waits at 99% with 35 failed and 2 unknown; `plugin.video.wishflix` waits at 99% with 51 failed and 17 unknown; SoftwareInc main waits at 99% with 232 failed; Shpotify runs at 25%; WoodTycoon waits at 5%. A SoftwareInc integration root reports `complete` while retaining 525 failed and 73 unknown enrichments. Another `klinika` root reports `complete` with 2,444 pending enrichments. Completion labels therefore do not prove all optional enrichment work succeeded.

I submitted one explicit root-scoped `local_ai_repo(action=preprocess)` for the SoftwareInc integration root with 525 failed enrichments. Response `success=true` was truncated (`req_4c9cedfad723`); it did not expose a job identity or prove admission. I did not repeat the action or poll its state. Current scheduler capacity remains capped at nine; waiting projects report that limit. The cooldown test `test_terminal_failure_requires_explicit_scoped_resume_but_unknown_stays_fenced` confirms unknown outcomes must remain fenced. Unknown card outcomes were not force-retried.

The alternative Local AI desktop automation route required an Agent OS task ID; supplied plan task ID returned terminal 404 `task not found`. Native desktop input still fails with `GetCursorPos failed: Access is denied`. No UI automation session opened.
## 2026-12-19 — Scoped recovery of exhausted enrichment failures

Source review confirmed the safe manual recovery contract in `src/local_ai_hub/preprocess_registry.py`: scoped `resume(root, source="manual")` resets only `terminal_failure` and `failed` rows with at least three attempts and expired leases. Active claims and `outcome_unknown` rows remain fenced. An ordinary `preprocess` did not reopen the completed SoftwareInc integration root; status stayed complete with 525 failures and 73 unknown. The correct `preprocess_resume` did reopen only confirmed failures: the root is now `running` in `code_index` at 5.4%, with 525 known failures returned to the pending set and 73 unknown outcomes unchanged.

Scoped `preprocess_resume` also succeeded for six roots: MutagenApp (queued, 43 failures reset to pending, 6 unknown preserved), SoftwareInc main (queued, 57 known exhausted failures reset, 19 unknown preserved), `harfusha` (queued, 35/2), Jellyfin subtitle build (queued, 1/0), `plugin.video.wishflix` (queued, 55/17), and Wishflix middleware (queued from complete, 8/0). Existing SoftwareInc maintenance worktree was already queued in `serena`; I left it alone. Scheduler remains at its existing nine-slot cap. No `outcome_unknown` entries were reset.

Focused recovery safety tests: `python -m pytest -q tests/test_preprocess_resume_failed_cards.py tests/test_preprocess_enrichment_cooldown.py` — 3 passed in 1.68s. Active plan task checkpoint revision: `433c1a6207b4653f131d0bdb206d2533af62c7bfd19242a0a51965a18f2edb7c`.

## 2026-12-19 — Current registered-root, RAG and live-route evidence

The current RAG workspace list contains 29 records: 26 registered roots, each reported available, plus three unregistered records. This does not reconcile the separate 91-root preprocessing inventory. Root-scoped preprocess_status is required; omitting the root is rejected, so a complete inventory still needs an authorized root-list surface.

Scoped recovery reopened eligible failed enrichment work for Immich and Home. Immich moved from 356 terminal failures and 3 pending to 359 pending, with 18 unknown outcomes unchanged. Home moved 5 terminal failures into pending (1077 to 1082), with no unknown outcomes. Both remain queued. These actions did not raise the nine-slot scheduler limit. Status samples also found filamentApp, hub-goal-candidate, Scan2Cad, Shpotify, Home, DRD-OS, WoodTycoon, the Home worktree, home-crypto, and jellyfin-web-build waiting for scheduler or GPU resources. The plugin cache, filamentApp (before refresh), vitkovskeNpc, both klinika roots, and the small definition-evaluation root reported complete; some complete roots still had pending enrichment. wishflix-androidtv was queued at the Serena phase with an unavailable Serena index caused by stale pytest temporary project paths.

A live RAG query against filamentApp returned three irrelevant results and reported reindex_required=true, stale_reason=chunker_version_mismatch; the reranker reported OK. A normal RAG index request returned success but no task identity and did not clear the stale search result. One scoped preprocess_refresh was then queued for the 323-file root. Its response showed 320 RAG-chunked files and 6760 chunks, up from 286 and 6741 before refresh; refresh remains queued and has not been verified to completion.

At the time of inference, Ollama and Hub were online, mimo-v2.6:9b-q4_K_M was active, GPU admission was available, and installed-model listing confirmed that model is present. Two small Explore calls reached the provider but hit output-token limits (16 and 32 tokens). A separate bounded Reason request using the canonical problem field consumed one physical call and ended outcome_unknown with job ID 53. That result was not polled or retried. Afterward the scheduler again held an active GPU reservation; no resource was released. Therefore no successful real-model response is proven by this sample. The alternative desktop input path still has the previously recorded OS access-denied limitation.
## 2026-12-19 — Follow-up: live inference and installed desktop

A bounded local Compress route succeeded on qwen2.5-coder:3b: request req_8cbc1a63d4fe returned “Stale chunks found; reranking worked.” The Assist route reached the same model but failed output source-span validation (assist_unverified_output, unresolved field word); it is not counted as a pass. Two Explore calls were truncated at their 16- and 32-token limits, and the separate Reason call remains outcome_unknown (job 53); it was not polled or retried. The earlier conclusion that no successful model response was proven is superseded only for Compress. No broader route-quality conclusion follows from these smoke inputs.

The installed 8.2.1 desktop was rechecked: running PID 17824 resolves to the installed path, SHA256 1B709ACB676EA7DBA3C560C1164A70ED5F47C3CCE05BDBBAB17BA3587ACCA564; HKCU Run still points to that executable with --tray. Hub reports version 8.2.1. Git status remains on master with zero staged paths, but 915 modified and 308 untracked entries; they were preserved without staging or cleanup.

## 2026-12-19 — Installed desktop accessibility and diagnostics blocker

Computer Use listed the running Local AI Hub window at the installed 8.2.1 path. After refreshing the app/window selection, a read-only accessibility capture succeeded. Home showed Hub online, loaded model mimo-v2.6:9b-q4_K_M, 0 active requests, 0 running jobs, 0 queued jobs, and no current-session telemetry samples; the backend simultaneously reported multiple preprocessing roots queued or waiting. The Overview also showed endpoint counts Used 371, Unused 139, Slow 215, Failing 197 since the statistics reset; slow and failing counts may overlap.

The Diagnostics section is present in navigation. Input to open it failed twice with GetCursorPos failed: Access is denied (0x80070005), including once after a fresh accessibility observation. No dashboard toggle was changed, and detailed diagnostics remain unverified. The UI/backend queue-count mismatch is an open runtime issue. No settings, data, or autostart values were changed during this inspection.
Clarification: Home's “Queued jobs” count may cover async jobs only, while preprocessing has its own queue. The observation does not establish a defect until the two counters' scopes are confirmed; retain it as an end-to-end coverage question, not a proven mismatch.

## 2026-12-19 — Candidate-check change diagnostics

The focused `knowledge` wrapper completed its selected tests successfully, but returned `candidate.unchanged=false`. The previous wrapper output retained only whole-candidate hashes, so the exact paths changed during that historical run cannot be reconstructed. `candidate_identity` now optionally retains per-path fingerprints during its existing hash pass; `candidate_check.py` reports the number of changed Git-visible paths and at most 20 path names. It omits per-file fingerprints and file contents from its result. Focused candidate-check, candidate-identity, and release-tree tests passed (**36 passed, 1 skipped**).

After the diagnostic change, `python -m tools.candidate_check --check knowledge` passed on unchanged HEAD `8649e5b73ab141836330957a65d64410159c2baa`, candidate SHA-256 `701c8ae9b471d5e383a43262901b73af633263dc90db9bd01e59350a9415a07f`, with zero changed paths. The selected suite exited 0 in 42.268 seconds; output SHA-256 `8e23030eb13ab0bd9608e5d6e401219f7ac3eb576cb67375470ad62f3d2a00cd`. This is local focused evidence for that exact tree, not hosted CI or installed-runtime evidence. F11 remains open.

A later rerun after recording that result again passed the selected suite (42.966 seconds; output SHA-256 `8658836814bed3002e1c99a2409e0f827dc9912026d31df8192ec3321a46131a`), but correctly rejected the candidate as changed: its hash moved from `e95914c36a4b084461eda717e15afb05f200cf36d04229d0ab654d4bd2424530` to `fee4b932bb5b35d3e90476a6893edefeba74882194a3fa56cb049118e5b3a7d6`. The only reported changed path was `tests/test_client_sdk_routes.py`, outside the selected `knowledge` test list; inspection found 115 added and 2 changed lines. This indicates a concurrent source edit, not a knowledge-suite file mutation, though the writer is unknown. Do not treat this rerun as unchanged-candidate evidence or overwrite that work.

## 2026-12-19 — Business-logic source cursor integrity

A fresh MCP overview request capped at 1,800 tokens returned 413 even with query limit 1; this confirms that this small response envelope is insufficient, not that the default envelope fails. The narrower source-page fallback succeeded, but page 0 selected `.agents/plugins/marketplace.json` with no business-logic draft and 3,627 indexed files. The following page request selected `.github/ISSUE_TEMPLATE/bug_report.yml`, while the count had grown to 3,629. Numeric offsets alone could therefore silently shift or duplicate sources during active indexing.

Source-page requests now bind their cursor to a revision of the ordered `file_refs` snapshot. Page 0 returns that revision; later pages require it. A changed catalog returns `catalog_changed` plus a restart query, and the desktop offers a localized restart action instead of continuing with a stale offset. Regression coverage verifies revision change, route propagation, and UI recovery. Focused Python suites passed **18 tests**; targeted desktop tests passed **3**. This closes cursor consistency only. The bounded overview can still exceed its response budget; real-model synthesis, semantic quality and arbitrary-project acceptance remain open under F1.
## 2026-12-19 — Desktop async-job retry contract

The existing desktop diff now retries eligible async review jobs directly, without a retry-only confirmation dialog or `confirmed` field. Its request is exactly `{action:"retry",job_id,root}` and rejects blank, whitespace-padded, or overlong job IDs before submit; backend safety remains limited to the proven `scheduler_queue_full`/`safe_to_retry` admission case. Focused command `cargo test --manifest-path desktop/Cargo.toml safe_async_job_retry_uses_backend_contract_without_confirmation` passed (1/1; 1274 filtered). The `--lib` variant was initially inapplicable because this package has only a binary target; it made no code or data changes. Existing edits were preserved.

## 2026-12-19 — Read-only registry reconciliation

The Hub-owned `state/preprocess.sqlite3` was opened with SQLite `mode=ro` and queried without writes. Its `projects` table has 91 registered roots: 46 complete, 1 error, 8 queued, 1 running, and 35 waiting. Current incomplete phase totals are queued: 3 hot_queries / 3 inventory / 2 serena; running: 1 file_card_enrichment; waiting: 4 code_index / 6 file_card_enrichment / 1 files / 1 hot_queries / 22 inventory / 1 project. This confirms the preprocessing denominator is 91. The earlier RAG list returned only 26 registered roots (29 total records including 3 unregistered), leaving a 65-root discrepancy in the RAG registry; this is not by itself proof that every root requires RAG chunks because preprocessing phases differ.

The sole `error` row is `D:\\local-ai-hub-validation-20261217\\live-fixture`, phase `complete`, with no stored error text; a direct existence check returned false. I left this stale validation registration unchanged. No queue, database, settings, or data were modified by these checks.

## 2026-12-19 — Live queue and inventory follow-up

Current read-only registry snapshot still contains 91 roots: 46 complete, 1 error, 4 queued, 5 running, 35 waiting. The scheduler has all nine queued/running slots occupied, so no additional roots were submitted. All 25 roots currently waiting at the `inventory` phase exist on disk (0 missing, 0 inaccessible). Comparing the 91 preprocess registrations against all 26 registered RAG roots found 65 absent from the RAG list: 39 are already `complete`, 25 are waiting at inventory, and 1 is the missing validation fixture. Therefore the raw 65-root difference is not evidence that 65 completed projects lack RAG chunks; the waiting inventory roots remain pending and should be handled as capacity becomes available.

Readiness returned `gpu_admission_state=inference_active`, while the separate reservation status returned `reservation_present=false,state=free`. I did not start another inference while these live signals disagree. The queue database was opened read-only; no queue, reservation, project registration, or stored data was modified.

## 2026-12-19 — Deployment preflight

The installed candidate was not replaced. Current worktree inspection still shows `master`, 917 modified and 311 untracked paths, 0 staged paths; the changes include extensive unrelated in-progress work and remain preserved. The checked-in `install.ps1` explicitly checks `git status --porcelain=v1 --untracked-files=all` and throws when the source checkout is dirty. I did not bypass that guard, stage or commit foreign changes, create a clean copy/worktree, or change the installed executable, user data, settings, or autostart. A clean, verified source candidate is still required before installation can proceed through the supported path.

## 2026-12-19 — Fresh runtime and installed desktop state

Fresh read-only checks report Hub 8.2.1 online, Ollama online, no active model preloaded, high profile, nominal VRAM, and `gpu_admission_state=background_lease`. The reservation endpoint reports a live nonexpired `hub-scheduler:33404` reservation (generation `29ad86face5b4b1aa145aece7dce8f20`); I did not release it. Preprocess registry status moved to 47 complete, 1 error, 7 queued, 2 running, and 30 waiting (91 total). All nine queued/running slots remain occupied; no new work was enqueued.

The installed desktop remains PID 17824 at `C:\\Users\\Adam\\.local-ai-hub\\bin\\desktop\\8.2.1\\local-ai-hub-desktop.exe`, SHA256 `1B709ACB676EA7DBA3C560C1164A70ED5F47C3CCE05BDBBAB17BA3587ACCA564`. HKCU Run value `Local AI Hub` still points there with `--tray`. No install, settings, data, or autostart changes were made.

## 2026-12-19 — Scoped recovery on one available root

At admission time, 8 of 9 preprocess slots were occupied and GPU admission was available. A read-only registry query identified `C:\\Users\\Adam\\.codex\\worktrees\\shpotify-hailo-inference\\Home` as waiting in `files` with 73 eligible exhausted card failures (attempts >= 3, expired leases). One scoped `preprocess_resume` was accepted. A single read-only verification found 0 eligible failures remaining for that root; it now has 16 pending, 36 running, 140 failed, and 397 complete cards, with the project still in `waiting/files`. No recovery request was repeated.

Afterward the registry showed 7 queued and 1 running project (8/9); the GPU endpoint showed an active, nonexpired `hub-scheduler:33404` reservation. The next candidate, `C:\\Ostatní\\Pavel\\klinika`, has 49 eligible failures but also 1 `outcome_unknown`; I did not enqueue it while the GPU lease was active. Existing unknown outcomes remain fenced. The remaining eligible work waits for capacity under the configured limits.

Correction to the post-recovery slot snapshot above: the 7-queued/1-running count came from separate SELECT statements while the scheduler was changing state, so it was not a consistent snapshot. A single read-only SQLite transaction subsequently confirmed 91 roots total: 47 complete, 1 error, 3 queued, 6 running, and 34 waiting. The nine queued/running slots are full. No additional recovery was submitted.

## 2026-12-19 — Capacity and bounded Explore admission

A consistent read-only registry transaction found 91 roots: 47 complete, 1 error, 8 queued, 1 running, and 34 waiting (9/9 queued/running slots occupied). Hub readiness reported qwen2.5-coder:3b active, nominal VRAM, and GPU admission available; the reservation endpoint was free at that observation. No additional preprocess root was resumed because the nine-slot scheduler was full.

A one-call Explore request with a 300-token input budget was rejected twice before dispatch (`operation_not_started=true`, `request_not_sent=true`, `physical_calls=0`, `retryable=false`). No model inference occurred and no result job was polled. This is a budget/admission gap, not an AI route pass; the previously recorded Compress pass remains the only successful route evidence from that smoke set.

## 2026-12-19 — Unknown project-generation outcome on the main root

A consistent read-only registry query found `C:\\Users\\Adam\\.local-ai-hub` in `error/project` with `last_error="Project generation outcome is unknown; inspect the backend before resuming"` and one consecutive error. The stored `project_cards` row exists at revision `359b6ba761356c656c37dbefbf79f6e87e54156721edcfea247639a58d6c2534`, updated at epoch 1797652838; the project error was recorded later at 1797653071. The card contains no error/unknown marker or job identifier, so it does not prove whether the generation request completed. I did not call `preprocess_resume`, repeat generation, or poll an unknown job. Indexed source search was degraded and code-index symbol search returned no candidates; backend reconciliation remains open.

At the same atomic snapshot that exposed the main-root unknown generation, the registry contained 91 roots: 47 complete, 2 error, 5 queued, 4 running, and 33 waiting. The nine queued/running slots were occupied; the active GPU reservation was retained. This snapshot supersedes the earlier same-day count before the new `error/project` row appeared.

Follow-up backend inspection of the same root confirmed registry generation 24, `last_complete_at=1797652426`, and `stats_json={"consecutive_errors":1}`. Its stored project card is `epistemic_class=llm_draft`, `project_prompt_version=27`, and `synthesis_pending=true`; the card revision predates the error. This proves the stored artifact is still a draft, but there is still no job identifier or authoritative completion record for the unknown generation, so resubmission remains unsafe.


## 2026-12-19 — Telemetry and retry-contract follow-up

A read-only metadata-only query of `state/telemetry.sqlite3` for epoch 1797652426.75–1797653071.48 found one successful `review` inference (`qwen2.5-coder:3b`) and one successful `scaffold` inference (`qwen2.5-coder:3b`). It found one failed preprocess inference attempt (`qwen2.5-coder-prep-v3:1.5b`). No project-card inference event appeared in this window. The earlier read-only `async_jobs.sqlite3` query also found no matching job. These events prove some real inference routes ran, but do not prove project-card generation completed; the unknown outcome remains fenced.

The desktop retry slice had already passed its focused check in the preceding continuation: the retry request contained only `{action, job_id, root}` and the targeted test passed 1/1. Backend owner reconfirmed that only `review`/`review_diff` jobs with `error_code=scheduler_queue_full`, `safe_to_retry=true`, and no `outcome_unknown` are retryable because dispatch never started. Current indexed source retrieval for the desktop slice timed out, so this turn did not freshly revalidate its source or installed-desktop behavior. Other confirmation prompts remain outside this retry-only change.


## 2026-12-19 04:34 UTC — Current indexing and qualification gates

At `master` HEAD `8649e5b73ab141836330957a65d64410159c2baa`, a single read-only SQLite snapshot counted 91 registered projects: 49 `complete`, 2 `error` (one in `complete`, one in `project`), 7 `queued`, 2 `running`, and 31 `waiting`. The nine queued/running slots are occupied; Hub readiness reports `gpu_admission_state=background_lease`. No new preprocessing request was enqueued. The main root remains at 97% with `code_index_files=0/3629`, RAG coverage `3368/3629`, 3,583 pending stub cards, and the unknown project-generation result.

The same transaction found file-card enrichment rows by status: 4,318 complete, 946 failed, 135 outcome-unknown, 170 pending, 206 running, and 1,089 terminal-failure. Of 1,089 terminal-failure hashes, all remain referenced by current `file_refs`; these cannot be dismissed as stale-only without further root/revision-specific diagnosis. Status totals are aggregate records, not unique files or projects.

Current source review found no qualification receipt check on ordinary configured provider dispatch in `execution_admission.admit_transport`: requests still require Hub-owned execution scope, route/provider match, context and output limits, and request budget. Qualification transport applies only to explicit evaluation. `model_quality.promote_candidate` still correctly requires a reproducible receipt for candidate promotion. The dedicated local RAG reranking capability still requires a qualification record and `features.local_reranking=true`; its live config value and caller impact are not established here. Therefore universal removal of all runtime capability qualifications is not yet proven, and reranking remains an open scope item.


## 2026-12-19 — Installed desktop recheck

Read-only host verification found the installed Local AI Hub desktop still running from `C:\Users\Adam\.local-ai-hub\bin\desktop\8.2.1\local-ai-hub-desktop.exe`, SHA-256 `1B709ACB676EA7DBA3C560C1164A70ED5F47C3CCE05BDBBAB17BA3587ACCA564`. HKCU Run still points to the same executable with `--tray`. The registered app exposed exactly one `Local AI Hub` window, but `sky.get_window_state` failed with `GetCursorPos failed: Access is denied. (0x80070005)`. No UI action occurred; installed UI end-to-end remains unverified.

The current `master` worktree remains dirty (918 modified, 311 untracked, zero staged, zero conflicts). No installer was run because replacing the installed build from this checkout would cross the dirty-source guard and risk unrelated work. No backup or copy was created. Data, settings, and autostart were left in place.


## 2026-12-19 — Second unknown project outcome and full active queue

A fresh transactional registry snapshot counted 91 roots: 48 `complete`, 3 `error`, 2 `queued`, 7 `running`, and 31 `waiting`. The main root remains `error/project`; another root named `Home` entered `error/project` at epoch 1797654992.9 with an unknown outcome. GPU admission is now `free` and model `mimo-v2.6:9b-q4_K_M` is active, but all nine scheduler slots remain queued/running, so I did not enqueue recovery work.

A trace time-correlated with the `Home` error records a non-retryable `preprocess/project` failure; the trace does not expose a verified root binding. Trace `9a8a7e737e3e4f719c455825bb50efa7` is a failed `preprocess:project` attempt using `qwen2.5-coder-prep-v4:3b`. The trace has `model_request` and `request_received` events, an error classified as cancellation, and no async or scheduler job ID. No matching `async_jobs` row exists for that root/time. A nearby failed `review_diff` job belonged to the main repository and ended `context_budget_exceeded` with `operation_not_started=true`; it is unrelated to the `Home` project outcome. No payloads, prompts, model output, or raw trace error were read. Both project outcomes remain non-retryable until an authoritative result is available.

The current `reason` smoke request was rejected before dispatch because it supplied `question`, valid only for `second_opinion`. A separate `compress` request was rejected before dispatch because `max_tokens` was below its minimum of 128. A `second_opinion` request was rejected as unsupported because `profile=high` is not a valid subagent profile. None of these attempts made a model call; they are not route passes. Previous actual `review`, `scaffold`, and `compress` inference evidence remains the route evidence for this audit.


## 2026-12-19 04:46 UTC — Current scheduler and route smoke

At 04:46 UTC, Hub status reported `mimo-v2.6:9b-q4_K_M` active, GPU admission free, and nominal VRAM. A fresh SQLite snapshot still showed 9 occupied scheduler slots (2 queued, 7 running), with 48 complete, 3 error, and 31 waiting roots. No root recovery was started.

Three current `local_ai_task` smoke attempts were rejected at request validation: `reason` received `question` instead of its accepted input; `compress` rejected `max_tokens=96` because its minimum is 128 (`operation_not_started=true`); `second_opinion` rejected `profile=high` because only subagent profiles are accepted. A separate `explore` request rejected `prompt` as a noncanonical input. None yielded an inference result; they do not count as current route passes. Previous telemetry still provides actual `review`, `scaffold`, and `compress` inference evidence. No claim is made that current desktop UI routes work.


## 2026-12-19 — Main-root cancellation trace follow-up

A bounded read-only trace query for the main-root error time found two time-correlated failed preprocess traces: `preprocess:project` (`a2052a8f346d4cbfa25e925730824d88`) and `preprocess:project_business_page` (`992c48b5010a43748f4d36a3f09dbf66`), both using `qwen2.5-coder-prep-v4:3b`. Each has `request_received`, `model_request`, and `failed` events; error classification contains cancellation. Neither trace has an async job ID or scheduler job ID. Traces do not expose a verified root binding, so timing supports the main-root correlation but does not prove it. This is evidence that model dispatch began before the failures, not evidence of a successful generation. I did not retry either operation or read trace payload/output/error text.


## 2026-12-19 — Canonical local task inputs

Current `src/local_ai_hub/mcp_tools_task.py` explicitly states that semantic actions use configured local models without a model-quality receipt; serving runtime still enforces model availability, request limits, and hardware resources. Its action-specific contract is: `explore` uses `task` (not `prompt` or `problem`), `reason` uses `problem`, `second_opinion` uses `question` and optional `candidate`, and `compress` uses `text` plus optional instructions in `task` with a 128-token minimum when `max_tokens` is explicit. Named profiles must resolve through the subagent profile catalog and require an absolute root. This explains the validation failures; no further inference was attempted while `active_model=null` and `gpu_admission_state=background_lease`.


## 2026-12-19 — Bounded review smoke admission result

Fresh readiness reported Hub 8.2.1, `mimo-v2.6:9b-q4_K_M` active, GPU admission `available`, nominal but stale/pending VRAM telemetry. A canonical `review` request with one physical call allowed and 256-token input / 128-token output caps was admitted as job 84, then failed `execution_budget_exceeded` at `input_tokens_per_call`. The result records zero model/physical calls, `operation_not_started=true`, `request_not_sent=true`, `retryable=false`, and `terminal=true`. I did not repeat it or count it as an inference pass. This isolates an undersized request budget; it does not demonstrate a provider or model-qualification failure. A separate `complete_code` smoke request was rejected by the action-specific contract because `cloud_fallback` is not valid for that action; it returned no inference result and was not retried.


## 2026-12-19 — Readiness changed during bounded route validation

Readiness varied within this continuation: it first reported `mimo-v2.6:9b-q4_K_M` active with GPU admission free, then later reported `active_model=null` and `gpu_admission_state=background_lease`. No model was pulled or inference started during that interval; the bounded review was rejected with zero physical calls, and the code-completion request was rejected by its action schema. This runtime churn prevents a fresh route pass in the current state.

## 2026-12-19 — Security audit partition progress

The working checkout is still `master` at `8649e5b73ab141836330957a65d64410159c2baa`, with unrelated dirty work preserved. Current scoped Hub security-audit results:

- `src/local_ai_hub`: complete, 625 scanned, no findings.
- `tests`: complete earlier in this continuation, 2,085 scanned, 3 skipped, 26 medium test-only findings, zero high findings and zero release blockers. These are patterns in test code such as controlled `shell=True` subprocess fixtures and deliberate `exec`/`eval` coverage; they remain untriaged.
- `tests/acceptance` and `tests/fixtures`: complete and clean; `tools` (185 scanned), `desktop` (118), `.github` (8), and `.local-ai-hub-superpowers` (4) are also complete and clean.
- `docs`: still incomplete because `API_COVERAGE.json` exceeds the scanner bound; Markdown-heavy folders are skipped by the source scanner. `scripts` scanned zero supported files, so it remains unverified.

This partitioning reduces uncertainty but does not replace the incomplete root-wide scan. The prior root scan's 17 findings (2 high, 15 medium) predate the fixture cleanup and are not current-tree evidence. No release or end-to-end acceptance is claimed; rerun a complete candidate-bound root scan and resolve or explicitly disposition all remaining findings before closing this gate.
## 2026-12-19 — Business-logic verification checkpoint

On the current dirty `master` checkout at HEAD `8649e5b73ab141836330957a65d64410159c2baa`, focused business-logic verification passed: 41 tests across query projection, source-bound candidate generation, explicit refresh, and record paging; an additional `-k business_logic` selection passed 21 tests with 163 deselected. This confirms those focused contracts only.

F1 stays open. These fixture tests do not establish live model precision/recall on a reviewed arbitrary-project set, full graph/history behavior, installed UI acceptance, or a current live project-generation result. The existing project-generation backend state remains outcome-unknown/paused; it was not resumed.

## 2026-12-19 Native Knowledge graph explorer checkpoint

Added a clickable node-and-edge diagram to the Native Knowledge business-logic draft view. Entity nodes are laid out in a bounded canvas; directed relationship lines use only resolvable entity IDs. Clicking a node expands its details and verified source locations below the canvas. Unrepresented relationships remain visible in the directed relationship list with a warning; the view does not invent entities, edges, or citations.

`cargo check --manifest-path desktop/Cargo.toml` passed. `rustfmt --edition 2021 --check desktop/src/views/business_logic_graph.rs` passed, and `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop views::business_logic_graph::tests` passed (5 tests), covering endpoint resolution, headless canvas rendering, and valid/invalid evidence locators. The explorer reuses the existing strict source-locator validator and displays path, line range, and digest only when that validator accepts every evidence reference. Graph labels now have Czech catalog entries, but their rendered Czech output remains unverified. A repo-wide `cargo fmt --check` reports formatting differences in unrelated existing desktop files; no broad formatting changes were applied. These checks cover compilation and helper behavior only. Running-desktop acceptance and a current generated project candidate remain unverified. Business-logic semantic quality, arbitrary-project end-to-end acceptance, and the remaining V4 requirements stay open; project preprocessing remains outcome-unknown/paused.

## 2026-12-19 Native Knowledge graph pointer verification checkpoint

Added a headless pointer-event regression test proving that pressing and releasing on the first rendered node expands its details. `cargo test --manifest-path desktop/Cargo.toml --bin local-ai-hub-desktop views::business_logic_graph::tests` passed (6 tests); `rustfmt --edition 2021 --check desktop/src/views/business_logic_graph.rs` passed. Existing unrelated `desktop/src/window.rs` dead-code warnings remain. This is helper-level event evidence only: running-desktop interaction, rendered Czech/English labels, stable generated-project candidate, semantic quality, and arbitrary-project end-to-end acceptance remain open. No repository-wide formatting or broad dirty-file changes were made.

## 2026-12-19 Conservative Python process-branch extraction checkpoint

Extended deterministic process extraction for Python functions ending in one simple `if`/`elif` chain with optional `else`. It records ordered decision nodes, positive/negative transitions, direct-call actions, and a digest-verified source quote. Up to four guards and six direct-call prefix or branch statements are accepted; nested or otherwise unsupported statements, oversized quotes, and a guard following a `return` fail closed. This adds source-declared structure only and does not prove runtime behavior; other languages and richer control flow remain open.

`pytest -o addopts= -q tests/test_source_business_sequences.py` passed (8 passed, 10 skipped because optional language parsers were unavailable). The guarded branch also passed the source candidate publication and projection test. `ruff check src/local_ai_hub/source_business_sequences.py tests/test_source_business_sequences.py` passed. Live project-candidate, runtime correlation, semantic quality, and arbitrary-project end-to-end gates remain unverified.

## 2026-12-19 Standalone Python business-call extraction checkpoint

- [x] Bounded Python process candidates now include sequential standalone named calls (for example, `validate_order(order)` and `capture_payment(payment)`) as well as existing member calls. Built-ins are excluded; candidate output still requires two distinct targets and exact source quotation. Regression verifies ordered actions and exact quote, and confirms a built-in plus one named helper does not create a candidate.

`python -m pytest -o addopts= -q tests/test_source_business_sequences.py` passed (19 tests, no skips in this run). `ruff check src/local_ai_hub/source_business_sequences.py tests/test_source_business_sequences.py` passed. The repository impact action returned unrelated `scan-fallback` paths, so it is not evidence of precise dependency impact. Scoped semantic review and security action did not produce usable results (review hit model output limit; security action rejected the unsupported `path` argument); source and regression were manually inspected. This is static Python source evidence only: runtime correlation, broader language/framework coverage, semantic precision/recall, current generated-project evidence, and full V4 acceptance remain open. Project preprocessing remains outcome-unknown/paused.

## 2026-12-19 Business-candidate source-limit audit correction

Corrected a claim in the referenced PR #9 audit: `candidate_from_file_card` and `process_candidate_from_file_card` verify supplied quotes through `locate_source_quotes`, which reads the full source document under a 4 MiB bound. The 200-line cap belongs to the separate `read_source_slice` excerpt API; it does not limit those candidate checks. New regression test publishes an exact quote at source line 206 and checks its path, digest, and exact line range. The generic file-card schema contains only `purpose`, `symbols`, `dependencies`, `side_effects`, `risks`, `tests`, and `keywords`; the candidate path consumes only the three business-relevant fields. Broader discovery must come from source-specific extraction, not interpreting generic metadata as business logic. Completeness for arbitrary projects remains unproven. `pytest -o addopts= -q tests/test_repo_knowledge_discovery.py` passed (12 tests); `ruff check tests/test_repo_knowledge_discovery.py` passed.


## 2026-12-19 Tree-sitter named business-call extraction checkpoint

- [x] Deterministic source candidates now recognize standalone named calls across the eight Tree-sitter business languages: JavaScript, TypeScript, Java, C#, Go, Rust, C++, and PHP. PHP `function_call_expression` and receiverless Java `method_invocation` are covered; existing member calls remain supported. `.c` and `.h` files now reach the existing C++ grammar, so C-specific grammar fidelity remains unproven. Selected common built-ins are filtered in JavaScript/TypeScript, Go, Rust, C++, and PHP. Regression first reproduced the gap in all eight languages, then verified source-cited ordered call chains and negative built-in cases.

Combined source-business sequence/guard/document/SQL validation passed 96 tests, including the publication and projection path for a TypeScript named-call candidate and a C-source business-rule candidate. `python -m pytest -o addopts= -q tests/unit/test_treesitter_native_parser.py` passed (1 passed, 1 skipped); `tests/test_t10_treesitter_parser_thread_safety.py` passed (5 tests). Ruff passed for the changed parser, source modules, and tests. The native parser test skip remains a host limitation; business extraction tests exercised the isolated worker successfully. Hub impact remained unrelated `scan-fallback`; semantic review reached model output limit. These changes establish static source candidates only. Runtime correlation, C-specific parser fidelity, arbitrary-project precision/recall, generated-project evidence, UI acceptance, and full V4 end-to-end gates remain open.


## 2026-12-19 Bounded nested Python process branches

The knowledge suite passed after the summary fix (205.989 seconds). Seven desktop/client paths changed during the run, so F11 rejected candidate stability. Project prompt version was subsequently raised from 27 to 28 to invalidate cached project summaries on normal inventory processing. Focused refresh, ordering and summary selection passed 17 tests after that change. No live project was refreshed.

- [x] Follow-up for F1. The project evidence summary now follows process graph edges. It previously described mutually exclusive calls as consecutive actions. The summary preserves conditions, alternative and nested paths, and loop repetition. Overlong descriptions refer to the graph instead of cutting through a branch. Six parameterized inventory cases passed for straight-line calls, if/else, nested decisions, match, while and for, with exact source quotes. This covers newly computed evidence only. Existing cached drafts, model quality and desktop display remain unverified.

- [x] The Python process candidate builder now preserves nested `if`/`elif` decision paths instead of discarding them or flattening their guards. It supports at most four total decisions, six statements per branch, 24 graph nodes, and 48 transitions. A nested conditional must end its containing branch; unsupported statements or following branch suffixes still fail closed. Exact source quotes remain attached.

The nested flow regression checks both conditions, true/false paths, actions, and terminal routes. A nested candidate also passed publication, source verification, projection, and `process_flow_findings` with no graph findings. Five focused source-business test files passed 100 tests; Ruff passed. This proves bounded static graph construction and the tested store path, not runtime control flow or semantic business meaning. Project-wide precision/recall, broader Python control flow, current generated-project evidence, UI acceptance, and full V4 end-to-end gates remain open.


## 2026-12-19 Bounded Python while-process extraction

- [x] Terminal Python `while` loops with a dynamic condition and up to six direct-call statements now produce a source-cited process graph with explicit true/false branches and a loop-back edge. Prefix calls remain bounded. Constant-condition loops, `break`/`continue`, loop `else`, nested control, oversized nodes/quotes, and unsupported statements fail closed. Return-call at end of loop body exits to declared terminal.

Five focused source-business test files passed 103 tests. Regressions verify the loop back-edge, false exit, unsupported-form rejection, publication, projection, and zero declared graph findings. Ruff passed. Semantic model review hit its output limit; manual review and deterministic checks are the available evidence. This is static source structure only, not runtime termination or domain proof. General loops, other languages' loop graphs, current generated-project evidence, UI acceptance, and full V4 end-to-end gates remain open.


## 2026-12-19 Bounded Python for-process extraction

- [x] Terminal Python `for` loops over dynamic iterables now produce a source-cited graph with explicit `item available` / `no more items` branches and a loop-back edge. The loop target and iterable remain visible in the decision title. Literal-only iterables, loop `else`, `break`/`continue`, nested control, oversized nodes/quotes, and unsupported statements fail closed.

Five focused source-business test files passed 106 tests; Ruff passed. The publication/projection regression exercises the for-loop candidate and verifies `process_flow_findings` reports no graph anomalies. Static graph does not establish iterable contents, iteration count, body effects, or runtime termination. Other loop forms/languages, generated-project evidence, UI acceptance, and full V4 end-to-end gates remain open.

## 2026-12-19 Bounded Python for and match process extraction

- [x] Added source-cited Python process graphs for terminal dynamic `for` loops and a bounded subset of `match`/`case`. For-loops expose item-available/no-more-items branches and loop-back edges. Match branches retain ordered fallthrough and optional wildcard default. Unsupported loop forms, guarded/structural/duplicate match patterns, excess graph size, and unsupported statements fail closed. Together with prior nested `if`/`elif` and terminal `while`, this expands static Python process-flow coverage without asserting runtime behavior.

Five focused source-business test files passed 109 tests; Ruff passed. Regression coverage includes source candidate publication, projection, and graph validation. These checks do not prove runtime control flow, arbitrary-project precision/recall, semantic business correctness, broader language flow coverage, or the generated-project/UI/full V4 gates. Semantic model review remained unavailable after output-limit failure.
## 2026-12-19 Bounded Python async-for process extraction

- [x] Added terminal Python `async for` loop graphs, preserving item availability/exhaustion paths, loop-back edge, awaited action calls, and exact source evidence. The same size and supported-statement bounds as `for` apply; unsupported forms fail closed.

The focused source-business sequence suite passed 50 tests; Ruff passed. Async-loop regression exercised extraction through candidate publication, source verification, projection, provenance, and process graph validation. No runtime execution, arbitrary-project precision/recall, semantic correctness, or full V4 acceptance is established.
Follow-up combined validation after async-for support: all five source-business suites passed 111 tests; Ruff passed for the parser, source-business modules, and focused tests. The Hub `review_diff` request was accepted asynchronously as job `cfeb09b5e9e54290bc9f3e6ef2302c26`; no review result was available at this checkpoint, so it is not acceptance evidence.
## 2026-12-19 Async review outcome

The previously queued Hub `review_diff` job `cfeb09b5e9e54290bc9f3e6ef2302c26` reached terminal `context_budget_exceeded` before review began (`operation_not_started=true`, `retryable=false`). A separate bounded semantic review of only the async-for shape reached terminal `model_output_truncated`. Neither produced review findings or acceptance evidence; do not retry unchanged requests. Deterministic tests and manual source inspection remain the available evidence. This does not close semantic quality or E2E acceptance.
## 2026-12-19 Tree-sitter if/else state-transition extraction

- [x] Deterministic state-transition extraction now retains both literal assignments in supported `if/else` branches. It emits one source-cited transition per branch, with the alternate condition represented as `not (<source condition>)`. Supported grammars: JavaScript, TypeScript, TSX, C#, Java, Go, Rust, C++, and PHP. Both branches must be bounded and source-verifiable; dynamic/non-literal assignment, nested `else if`, malformed wrappers, or pairs exceeding the observation cap fail closed.

Nine language fixtures passed through extraction, deterministic candidate publication, projection, provenance and process-graph validation. Two unsupported-else fixtures confirmed fail-closed behavior. Combined source-business and Tree-sitter parser/thread-safety suites: **128 passed, 1 skipped**; Ruff passed. This remains static source evidence and does not prove runtime state transitions, arbitrary-project recall, business correctness, current generated-project completion, or full V4 acceptance. A separate semantic review request was not sent because its input budget was exhausted; no model review evidence exists.
## 2026-12-19 Bounded else-if state-transition chains

- [x] Tree-sitter now preserves ordered literal state assignments across `if` / `else if` / `else` chains in JavaScript, TypeScript, TSX, C#, Java, Go, Rust, and C++. Each transition cites the full source construct and carries the prior-false conditions needed to reach later branches. All branches must be parseable, assign the same state member, and stay within the four-observation and text bounds.
- [x] PHP `elseif` syntax remains explicitly unsupported by this chain parser and now fails closed as a whole; it cannot publish a misleading partial transition. Ordinary PHP `if/else` remains covered.

Eight grammar fixtures passed the complete source transition publication/projection path and graph validation; PHP `elseif` fails closed. Combined source-business and Tree-sitter parser/thread-safety suites: **137 passed, 1 skipped**; Ruff and `git diff --check` passed. This does not establish runtime semantics, arbitrary-project recall, or generated-project/full V4 acceptance. A separate semantic review request was not sent because its input budget was exhausted.
## 2026-12-19 PHP elseif transition recovery

Supersedes the preceding checkpoint that treated PHP `elseif` as unsupported. The Tree-sitter extractor now collects PHP's ordered sibling `elseif` and `else` clauses as one bounded chain, preserving each prior-false condition and the final default branch. Other supported grammars retain nested `else if` handling. Unsupported wrappers or branches still fail the complete candidate closed.

PHP `if/elseif/else` passed source transition extraction, deterministic publication, projection, provenance and graph validation; a four-path PHP chain also retained all assignments. The complete focused source-business and Tree-sitter parser/thread-safety suite passed **138 tests, 1 skipped**; Ruff and `git diff --check` passed. This closes the PHP `elseif` parser limitation only. Runtime truth, arbitrary-project recall, current generated-project completion, semantic quality, live desktop and full V4 acceptance remain open. No model-review result is claimed.
Follow-up impact note: the current Hub `impact` request for `treesitter_parser.py` summarized unrelated `.gitattributes`, CI, and desktop localization changes from the pre-existing dirty tree (index confidence 0.404). It did not establish dependency impact for this parser edit and was not used as evidence. Focused source/parser tests remain the relevant validation; broad candidate-bound impact is still open.
## 2026-12-20 F1 MCP business logic delivery

**Reviewed observations.** A saved observation was previously visible by
title but absent from the business overview and record pages. New observation
drafts created by business review carry `payload.domain = "business_logic"`.
The store only accepts this marker on observations. Both queries and the
desktop overview include marked observations while ordinary notes remain
outside the overview. Existing unmarked notes are unchanged. The editor
blocks a second review while preview is pending. All 62 Rust Knowledge view
tests passed, including English and Czech review clicks, the materialized
record, citation, filtering and preview guard. 32 Python tests
passed including batch preview, authorized save and readback through both
queries in a temporary project.

**Paired editor and package check.** `python tools/knowledge_wheel_check.py --desktop`
ran 36 passing Python tests and one passing Rust editor test using the staged
Python bridge and disposable wheel `9893356c81ce6c15ef9be87912eaae589ad1f236b29a63a6b12caf5d017b4dd5`.
The editor loaded a temporary project's catalog, previewed a Czech observation,
confirmed the write and matched the full record and citation after reload.
The overall check correctly exited 1 because `VALIDATION.md`, `docs/OPERATIONS.md`,
`src/local_ai_hub/rag_retrieval.py` and `src/local_ai_hub/semantic_cache.py`
changed during the run. Current candidate acceptance remains open. This test
does not launch the installed GUI or exercise the shared running service.

The follow-up added a real Git clone test. Both business queries returned the
saved observation with matching sources in the clone and marked it stale after
a local source edit. The original checkout remained unchanged. The wheel check
passed 37 Python tests and the Rust bridge test with wheel
`9e32fa0b5c10b46c1736d2d362ff9da1cf505f307be68350edc2177f248f93d2`.
The overall check exited 1 again because 11 unrelated files changed during
execution. This remains a partial result pending a stable candidate.

**Observation-only drafts.** The HTTP projector previously removed all
evidence from drafts without synthesized claims or a summary. Such drafts
now page fresh observations using revision-bound cursors. MCP can shorten
the evidence page without skipping the first undelivered observation. The
native Knowledge view labels these pages in English and Czech and opens test
observations for review as observations. 35 Python projection and paging
tests passed, including cursor invalidation after editing the cited file.
Installed rendering and the save workflow still require verification.

**Automatic registration and refresh.** With model synthesis disabled, a
missing optional module analyzer could still trigger a generation request and
stop the pipeline before the project draft was published. Module processing
now uses the file-card reducer in that case, preserves input provenance and
includes the setting in its cache revision. The regression registers a new
project, runs the normal CPU and watcher loops, reads a 10-day refund rule
through registered MCP over loopback HTTP, edits the file and observes the
45-day rule with a different revision and matching source digest. No manual
phase changes, injected file references or model responses are used. The
test isolates the scheduler admission and profile/map services, skips RAG
and call graph indexing and disables hot queries. 49 focused tests passed.
This covers the source-candidate path. Live model accuracy, the shared
service and native UI are still open.

**Watchdog write recovery.** An edit to a completed watched project could
stall indefinitely after a queue write timeout. The CPU selector now uses
its regular slot rebalance to requeue retained dirty roots, honoring pause
and retry deadlines. A real filesystem observer caught a refund rule change
during completion and another change with an injected queue timeout. After
recovery the SQLite draft and registered MCP response both showed 45 days,
with the current file digest. The test drives inventory selection and invokes
the project generation step directly. It does not time the full autonomous
worker pipeline. 107 focused tests passed before extending the assertion to
MCP, then both loopback tests passed with the extended assertion.

**Watched project scheduling.** A completed watched project could miss
changes to the model synthesis setting indefinitely without a file event.
At its next due check the CPU selector now requeues the project step when
the stored setting differs, even during GPU contention. The loopback MCP
test drives the real selector and project lock through both settings, checks
pause and retry boundaries, reopens SQLite and traverses cited pages. The
focused run passed 94 tests. The fixture seeds file references and drives
steps synchronously. Live watcher timing and installed service behavior
remain open.

**F1 project storage.** The registered MCP regression now seeds file references
for ten Python files, runs the project preprocessing step, closes the writer
and reopens SQLite through a fresh preprocessor before serving requests.
With model synthesis disabled, project cards now expose source candidates
without requesting generation or reporting a pending GPU job. Re-enabling
synthesis invalidates the stored card and schedules a fresh page scan even
when the source inventory is unchanged. The storage and toggle tests passed.
Source publication resumes independently of the model setting. The first
wider run caught two regressions in this path. After separating the scan
cursors, 52 focused generation, storage, projection and paging tests passed.
Whole-candidate verification, automatic inventory scheduling, model quality
and installed delivery remain separate checks.

**F1/F7 package verification.** The checkout and the package imported by
the shared Windows virtual environment both reported 8.2.1. Only the
checkout had the draft pagination helper. Version equality alone therefore
cannot establish deployment. The new `tools/knowledge_wheel_check.py`
builds and installs an isolated wheel, checks module origins and rejects
candidate drift. Its first run passed 31 tests with 439 installed Hub modules
but two unrelated test files changed. The registered MCP test derives ten
refund rules from Python files, traverses the actual loopback HTTP route,
checks citations and rejects a stale cursor after a source edit. It supplies
the generated draft through a test provider in that first run. Background scheduling,
the shared service upgrade and the native UI remain unverified.

The final MCP envelope could report success and discard an entire draft.
When duplicating text would exceed the limit, the client now receives the
evidence graph once in structuredContent with a short text pointer. Clients
that only render text must read structuredContent to see that result. A
revision-bound draft can shed its summary and then whole trailing claims,
recomputing citations and the first undelivered offset. A record page and
its cursor stay together. An indivisible result that cannot fit is rejected.

The running server returned 128 catalog records and delivered the first
record in 1,372 estimated tokens. Its overview still sent an unpaged 20-claim
draft (7,673 tokens) and failed with 413. With that live draft as input to
the current checkout's HTTP attachment, MCP compaction and final wire code,
all 20 claims matched in order with their cited evidence present. At limit
5 and budget 2,400 the pages contained 5/5/3/3/4 claims, measured at
1,570/1,999/2,093/2,026/2,069 tokens. This in-process check does not verify
the installed server, desktop, other projects or the correctness of inferred
rules. Verify the running overview and follow every returned cursor after
the server and MCP host load the same candidate.

## 2026-12-19 Fair catalog inventory checkpoint

**Validation and startup follow-up.** The knowledge suite passed before the
last metadata change, but 12 paths changed during that run, including native
Knowledge views. Whole-candidate acceptance remains open. A subsequent
system Python run crashed during native OpenVINO device discovery at MCP
import. Discovery now uses a separate Python process with a ten-second
timeout. A failed probe reports unavailable devices. Frozen hosts without a
Python interpreter skip probing. This isolates enumeration only, not inference.
System Python subsequently loaded MCP and reported CPU and GPU. 36 targeted
tests passed with the same ten-file fingerprint before and after the run
(`e358bf24262346aa00de09da602a9c30221396b258d8530b8995cfb7bbd39b9e`).
These include projection, record pages, candidate checks, OpenVINO probe
failures and inventory routing. They do not establish installed runtime parity.

The same 36 tests then passed with the full Git-visible fingerprint unchanged
at `26269b43cb96c9f0b5ea9c311e3609710e3c654c00dde5c578b3c3dc3a041735`.
The post-change knowledge suite also passed its tests, but its wrapper rejected
acceptance because four paths changed during the run (`docs/OPERATIONS.md`,
`src/local_ai_hub/agent_diagnostics.py`, `tests/test_agent_diagnostic_surface.py`,
`tests/test_async_jobs.py`).

**F1 draft page recovery.** An oversized claim and its sources previously
blocked access to later claims. The projection now exposes a one-item gap,
retains revision-bound navigation through consecutive gaps and ends without
a dangling cursor. Oversized auxiliary metadata is dropped explicitly before
skipping a single cited rule. Local regression coverage is in
`tests/test_business_logic_query_projection.py`. Installed MCP and desktop
delivery, real-project quality and full candidate acceptance remain open.

**F1 delivery follow-up.** Live MCP returned 413 for `business logic` at 2,400 tokens, including with limit 1. Two separate HTTP projection failures were reproduced locally. A large summary displaced a fitting rule, and a short page lost its next cursor. Projection now retries without the optional summary and its unused citations, labels omission, and advances by the actual nonzero count. MCP protects cited business payloads during generic compaction. With competing records at 1,200 tokens the test draft now fits intact where the prior projection failed. Both projection and record-page modules passed (23 tests) and are included in the knowledge candidate check. This does not confirm delivery of the original live payload, which may itself exceed the requested budget. Oversized indivisible claims still require separate handling.

The current-root `knowledge_query` for `work order` returned `answer_status=declarations_only`, `complete=false`, zero direct matches, no records, and `inventory_limit` issues for `process` and `business_rule`. Source inspection found `_MAX_RECORDS = 128` consumed in `_KINDS` order, allowing an oversized earlier directory to starve later knowledge types.

The catalog now samples each existing knowledge directory within the same bounded per-kind cap, then round-robins its sorted sample into the unchanged 128-record read budget. Omitted kinds keep the result incomplete and carry an `inventory_limit` issue. A regression test with 128 requirements plus a process and business rule confirms both business-logic kinds remain queryable while the read cap and incomplete status hold.

`python -m pytest -o addopts= -q tests/test_repo_knowledge.py tests/test_repo_knowledge_business_generation.py`: **85 passed**. `git diff --check` passed. Ruff could not run because this host has no `ruff` module installed. The semantic review request ended in a transport error; no model-review evidence is claimed. This fixes category starvation only; a stable generated-project candidate, runtime correlation, broader coverage, semantic quality, live desktop acceptance, and full V4 acceptance remain open. Preprocessing was already running and was not polled or restarted.

## 2026-12-19 Python `elif` state-transition checkpoint

A full Python `if` / `elif` / `else` fixture exposed an actual end-to-end gap: three literal assignments produced only one process because each Python observation was projected by reparsing a branch quote as a standalone `if`; an `elif` quote cannot be parsed that way. Python extraction now validates the complete bounded chain, requires one literal assignment to the same state field in every branch, includes prior-false conditions in later paths, cites the full source chain, and rejects an unmodeled `else`. Process projection now uses the verified condition and assignment fields directly.

The regression passed deterministic extraction, publication, provenance, source citation, and process-graph checks for all three paths. A dynamic `else` fixture confirms fail-closed behavior. Focused source-business and Tree-sitter suites: **141 passed**. Ruff and `git diff --check` passed. The semantic review request ended terminally with `qwen2.5-coder:3b` error `prediction aborted, token repeat limit reached`; no model-review result is claimed.

This closes Python `elif` transition projection only. Stable generated-project acceptance, runtime correlation, broader language/framework coverage, semantic quality, live desktop acceptance, and full V4 acceptance remain open.

Follow-up impact note: the focused Hub `impact` request for `source_business_guards.py` again summarized unrelated `.gitattributes`, CI, and desktop changes from the pre-existing dirty tree (index confidence 0.396). It does not establish dependencies for the Python transition edit and is not acceptance evidence.

Follow-up catalog verification: the fairness regression now passes the bounded catalog into `query_declared_knowledge(..., "business logic")` and asserts that both `process/order-flow` and `business_rule/order-paid` reach the overview while `complete` remains false. The fixture stubs record reads, so this proves category selection and overview projection, not source parsing or runtime generation. The full repo-knowledge and business-generation test modules passed **85 tests**; Ruff passed. The semantic review request for this small regression ended terminally with `model_output_truncated`; no model-review result is claimed.

## 2026-12-19 Current-root security scan checkpoint

One bounded Hub `security_audit` run on the current checkout scanned 1,688 files and skipped 448 before stopping on `time_or_byte_budget`; `scan_complete=false`. It reported 15 medium test-only findings, zero high-severity findings, and zero release-blocking findings. It also reported the oversized `docs/API_COVERAGE.json` and a scan error for `tests/test_identity_contracts.py` (`security source exceeds file or aggregate byte bound`). This is fresh partial evidence, not a clean root-wide scan.

The returned examples include intentional test fixtures: `tests/test_ast_auto_merge.py` executes known merge fixture code to assert behavior, and `tests/test_auto_fix_repair_loop.py` stubs the broker executor around a test-only unittest command. These examples remain classified as test-only and need explicit disposition; omitted findings were not reviewed. The root-wide security, documentation, and full E2E gates remain open. No scan retry or limit increase was made.

## 2026-12-19 Business-logic acceptance suite checkpoint

On the current dirty `master` checkout at HEAD `8649e5b73ab141836330957a65d64410159c2baa`, `python -m pytest -q tests/test_business_logic_acceptance.py` passed **9 tests**. Source inspection shows this suite evaluates a manually constructed candidate against reviewed gold labels; it validates the evaluation/acceptance harness, not product generation or a live project flow. It does not establish live-model generation on arbitrary projects, generated-project quality, installed desktop acceptance, or full V4 completion. The root-wide security scan remains partial: 448 files were skipped, returned findings remain untriaged, and no clean scan is claimed.

**Readiness correction (2026-12-19):** A fresh one-shot status reports Hub 8.2.1 online, `mimo-v2.6:9b-q4_K_M` active, GPU admission available, and nominal VRAM. This removes model availability as the immediate blocker; preprocessing remains outcome-unknown/paused and no stable generated-project candidate exists. Readiness is not generation evidence. F1 remains open.

**Plan lookup correction (2026-12-19):** `plan_git_first_project_intelligence_v4` is active and has four in-progress task IDs. The earlier empty board result used a text-heavy `query`; the supported lookup requires the exact task ID. `plan_board_view(query="task_v4_business")` now returns the active business-intelligence task. This closes that lookup ambiguity only; F10 task/spec reconciliation remains open.

## Installed desktop and indexing recovery, 2026-12-19

Working master at `8649e5b7` contained concurrent uncommitted changes. The desktop built with `cargo build --release --locked --offline --jobs 2` was installed at the existing 8.2.1 path after Exit desktop. The installed SHA-256 was `3928C8010645D7B34A1D7F21C18B6A259F61A7169A0439A92C73B87DE4B8CA47`. PID 41724 displayed Overview, reported the service outage during a separate owner's restart, then returned online and showed a loaded model. Projects showed 91 roots and Home indexing. Both configuration hashes and both Windows startup commands matched the pre-update observations. Login launch and data restoration from backup remain untested.

The Python package still resolved through the earlier staging junction. Automatic command review blocked its replacement. A subsequent comparison found 72 differing files and two extra installed modules. The separately built wheels predate the file-card fix below. The Usage panel displayed unavailable estimates.

| Live check | Observation |
| --- | --- |
| Project recovery | After checking the original workers had exited and no async job was active, scoped resume `req_6ff508a515c3` cleared the Home pause. The project advanced from project generation to hot queries. Discovery added one worktree, increasing the count from 90 to 91. At the snapshot 45 were complete, 9 queued or running and 37 waiting. |
| Second opinion | `req_036f5951eb90` succeeded on `mimo-v2.6:9b-q4_K_M` without fallback. |
| Classification | `req_7f1192835fb4` returned the expected waiting label on `qwen2.5-coder:3b`. |
| Extraction | `req_bef80f54def3` returned HTTP 409 with `gpu_outcome_unknown`. No retry or forced GPU release. These model checks used MCP, outside the desktop UI. |

The enrichment store had 1,507 distinct linked hashes with the terminal background input context error. The source change prioritizes the supplied source slice over optional hints and marks omissions. It preserves the schema, output allowance, final policy check and evidence validation. Two regression cases reproduced the rejection before the change. The focused run of `tests/test_file_card_context_fit.py` and selected enrichment tests passed 53 cases. An offline policy probe using linked sizes and synthetic ASCII inputs retained 153 full slices and 1,354 excerpts. This probe stopped before inference. Actual installed enrichment, complete index coverage and end-to-end recovery remain open.

Follow-up on the same candidate files. The worker now reports the original and admitted token estimates and distinguishes dropped hints from a source excerpt. The updated focused run passed 55 tests with 135 deselected, including two simulated successful transport responses. The installed worker still lacks this change. Available system disk space fell below 200 MB, preventing safe installation and larger checks.

### Isolated wheel validation on the secondary volume

Wheel SHA-256 `67aa2197a0cb3fb0bdeb8b13c7fa7122f531b1f80299b7fdb280ee6e30422809` was installed offline into a private directory on D:. All 627 package files matched the wheel. The test runner checked loaded Hub modules for imports from other installations and found none. The checkout later differed in `agent_diagnostics.py` and `async_jobs.py`.

* 88 selected file-card, bounded-assistance and capability checks passed. The first run had seven failures because the synthetic projects were inside the installation tree. A direct registration probe returned `internal Local AI install/state directory`. The corrected run used a separate private fixture directory without changing the project's safeguards.
* 19 recovery and interruption checks passed. These included an offline SQLite restore, original and backup preservation, refusal of a running target, and process exit between renames. The recovery CLI was the checkout tool. No active user state was restored.
* 10 full code-index and transaction-boundary checks passed, including a real temporary index, late symbols and a budget-limited path.

These results apply to the isolated package. The login service still used the earlier staging junction. Live coverage, GPU inference recovery, and deployment of the new Python package remain open.

## Compact symbol postings and model route checks, 2026-12-20

The live capabilities response `73d4cb0ab13e459388df9eb96a033dea` exposed 17 configured execution kinds, zero evaluated kinds and 13 available capability groups. Actual local summary request `req_d339d5da0b20` on Qwen abstained with insufficient evidence. A different incident summary hit `gpu_outcome_unknown` (`req_761c74c33501`). The updated source isolates the summary instructions and invalidates the earlier prompt cache. Model quality with the new prompt remains unverified.

An observed live store held 342 files across four roots. A separate count found 1,359,288 symbol postings. The 512 MiB storage cap was retained. The final normalized schema round-tripped 50,000 rows from a read-only sample in memory with identical keys and values. The previous schema occupied 9,494,528 bytes and the new one 1,183,744 bytes in this comparison. The first 50,000 rows are not a representative estimate for all projects.

The 16-file synthetic workload in `tools/benchmark_code_index_budget.py` used 21,516,288 bytes before eviction with wheel `813538be6dcfbbaec8b635d3ad71e0e1a831947181ad8696462c84b7fb58704f` and 4,902,912 bytes with wheel `ec9fc0cb40c6a0b0e24be317d101d48ee0711cd7a5088e89e907626f17cb23e3`. Both preserved the hot file and passed the reduced storage budget and subsequent write admission. The eviction threshold scales with each run's initial size.

The revised wheel was installed offline under a separate private directory. All 627 package files matched the wheel and the working source at validation time. 227 focused checks passed with no Hub imports from other installations. An additional workspace run passed 38 code-index checks including an offline archive and refusal to split an open WAL. The counts overlap. A service restart by another owner did not switch the live Python package to this wheel. No derived database was manually replaced or purged.

### Installed desktop and backend, 2026-12-20

The shared master working tree at 8649e5b7 was still changing. The installed desktop SHA-256 was 3928c8010645d7b34a1d7f21c18b6a259f61a7169a0439a92c73b87de4b8ca47. The original executable remains in build/hub-install-01a29068-r2. The supervisor drained PID 48816 and started PID 4508. The previous package junction was retained under previous-hub-01a29068 in site-packages, leaving the staging checkout untouched. The installed package matched all 627 files of wheel 91c0619ea9a2d143c86a310c5c7aa9f77521a4109e043047f068f950631e621b. Its isolated run passed 227 tests. Both configuration hashes and both Run entries matched the baseline. A Windows login was not simulated.

The journal reported available with no pending writes or writer error. Desktop resources returned HTTP 200 and available=true. The derived index archived its old 513806336-byte file. All 91 roots were available. The first 45 complete statuses included six projects with files but no code coverage and 39 with zero inventory. Individual resume calls reopened those 45 inventories and two waiting roots with confirmed card failures. Examples include req_708fee4ad6fa, req_a78899ca4fd7 and req_d86460ae9f03. Indexed code rose from 32 to 484 files. Counts include project references and are not an eligible-code coverage percentage. The 168 unknown card outcomes remained unresolved. A project reported opencode_gpu_headroom_or_estimate. No GPU reservation was released.

The live server exposed 17 available execution kinds, zero evaluated and 13 available capability groups. MiMo second opinion req_e578c93b7a74 returned a relevant answer without fallback. Qwen classify req_8789b8bca12b abstained on INFO. Summary req_a14ab061ad59 passed structural validation but misrepresented 627 files as packages. A subsequent project-list read exceeded 12 seconds during concurrent inference. API observations do not certify every desktop control.

### Second coordinated activation, 2026-12-20 at 00:36 local time

The final tested wheel SHA-256 was 4b378b501e4a8e64e892231e7cd06e9bfa8006587f19884c185f5f701d63b50b. 256 focused tests passed with no foreign Hub imports. This includes earlier test groups. Changes included prompt v19, Windows commit headroom checks, supervisor ownership and write failure backoff. The scheduler was available with zero queued and active requests and no journal writes pending before graceful shutdown. PID 24468 replaced PID 4508. The desktop remained PID 41724. All 627 installed package files matched the wheel. The prior physical package remains at previous-hub-r3-01a29068, with its original RECORD in build/hub-install-01a29068-r5. Both configuration hashes and Run entries matched again. The working tree continued changing after packaging in automation_browser.js, mcp_server.py, mcp_tools_status.py, operation_contracts.py, preprocess_card_store.py and preprocess_cards.py.

Recovery inventory 76d75172865141359fb77a41916fe117 before and 2570ea82cb3440c5bcd0229b518f3f6c after showed req_4de3af535f7a and req_3e5a3598b700 still done. This verifies continuity through a managed restart. Crash replay, Windows login and a full data restore were not performed. Desktop resources were available. Capabilities 56e205810be84f58848b53bf910a8da1 showed 17 available execution kinds, 0 evaluated, qualification_is_deployment=false.

| Live request | Result |
|---|---|
| req_18beeb9b7f42 | Qwen extracted projects=91 with the correct literal span. |
| req_160dfe0ca340 | Qwen abstained on an explicit ERROR line. |
| req_c360ecb616b4 | Qwen summary was an unfinished fragment despite complete=true. |
| req_6a0a6c06921e | MiMo comparison blocked by a retained unknown GPU outcome. No replay. |
| req_0e86fa53f0af | FTS5 returned two code_index_files.py chunks. Embeddings reported gpu_reserved. No semantic retrieval credit. |

Another 26 waiting inventories received individual resume calls (req_e8f80d2bafcd through req_4f4de24200eb). The 00:41 snapshot had 91 reachable roots, zero paused, 33,103 file references, 33,013 deterministic, 25,849 RAG and 644 code references across 12 roots. No root had finished the new cycle. Of 65 with zero files, 41 linked roots require completed parent snapshots (25 Scan2Cad, 15 Shpotify, 1 harfusha). The remaining 24 had no .git file or AGENTS.md at their root. This does not establish that the directories are empty. 1,923 terminal and 168 unknown card outcomes remained. GPU admission and the nine-project processing cap remained in effect. Agent OS verification req_806e4f8ad50d reported evidence_type_invalid for both free-text criteria and no receipts. No waiver was applied.

### Paired assistance and installed recovery, 2026-12-20 at 00:49 local time

Before the route change, explicit MiMo and the default Qwen received identical log and index inputs. MiMo classified ERROR (req_1e7a95b9e3bc) and preserved 650 files and 91 projects (req_b6b290337a4f). Qwen abstained (req_fc7a8d755d5b) and changed 91 to 9 (req_44680fa6c075). These two examples motivated preferring the configured reasoning role on high and max for classification and summary. Extraction, smaller profiles and explicit model selection remain separate. The new validation rejects orphaned numeric literals and incomplete paraphrases. It cannot verify all semantic claims.

The physical package now matches all 627 files of wheel 4805cdc39ea4d966dc34a66e81ab6a7de5b99ca2a6a7ac3d8d0109a786a0d9c6. The isolated candidate passed 347 checks after a default-route field regression was fixed. No foreign Hub imports were found. During a coordinated idle interval PID 24468 drained, PID 44560 started, and both req_47bb65ea834d and req_3c07a19c2777 remained done in journal reads 76c584810895420ba54888706fe872bc and da8ac97136b248efb112f814a76a018e. The prior physical package is previous-hub-r5-01a29068 with its RECORD in build/hub-install-01a29068-r7. Configuration hashes and Windows Run commands were unchanged. A concurrent desktop update installed SHA-256 dc5f44d7c76834e7021546c9311ea6b2be1e34d4415c466904d01f3a9ef1f0d6, observed responsive as PID 8412. GUI observations on the prior hash cannot certify the replacement. Further source edits, including generation cache provenance, postdate the wheel.

| Installed probe | Direct evidence |
|---|---|
| Vision on the preceding backend | req_1124db0be584 correctly described the generated red circle left of the blue square with cloud fallback disabled. |
| New default route | req_5b15575d453b classified INFO correctly with MiMo. req_696646a89844 was denied before dispatch by the VRAM budget. req_473d8345e23d summarized Czech recovery information accurately, preserving 91 projects and unfinished indexing. |
| Transcription | req_7ff17c1be508 was blocked by CPU pressure. Czech synthetic speech req_e4549dfcd5bb completed on base. The result retained the gist but misspelled multiple words, including the departure time. |
| Availability | 2b690872c1194292bb81dbfedb5e8383 exposed 17 available kinds with no evaluated kinds. Desktop resource collection returned available. |

Nine scoped Hub resume requests (first req_2d68d3e9a925, last req_bb2da6816496) reopened confirmed failures after the context fix. A read-only comparison of all 138 unknown records by content hash, model, pipeline version and timestamp matched before and after the operation. This corresponds to 168 project references. The 00:53 snapshot showed zero terminal card references, 23,441 pending, 820 code-indexed references across 13 roots, and 25,851 RAG references. One project had completed, one was running, eight were queued and 81 were waiting. All 91 roots were available. Reopening failures does not demonstrate successful inference.

### Installed runtime verification, 2026-12-20

The r19 wheel (SHA-256 `1f62d2038993908cf7ff2a6972327c5f8eb96b447b3a3ead8d5d12e9b2ce99a5`) was installed into the existing virtual environment after a graceful stop. All 627 installed package files matched the wheel. The prior package remains in `.venv/Lib/site-packages/previous-hub-before-r19-01a29068`, with the prior RECORD in `build/hub-install-01a29068-r19/previous-RECORD`. Configuration file hashes and both HKCU Run entries were unchanged. A Windows login was not tested. The desktop executable was already installed and running. Five source files changed after the wheel snapshot, so the running package does not include those subsequent edits.

The isolated wheel checks passed 512 tests with one POSIX skip. Hub restarted as PID 33948, with the recovery journal available and no pending writer errors. Journal inventory returned HTTP 200. This verifies restart and journal access, not an injected crash recovery.

Indexing resumed with all 91 roots available and none paused. At the 01:58 local snapshot there were 33,103 file references, 32,694 deterministic references, 25,851 RAG references and 984 Code Index references across 13 roots. Code Index had advanced from 947. One project had completed at an earlier snapshot; completion of all projects was not demonstrated. There were 23,414 pending and 190 unknown card references. Unknown outcomes were left untouched. Counts are references, not unique files or proof of coverage.

Live Code Index at 768 tokens succeeded (`req_1f93f6c29059`), and the exact `generate_codex_plugin_policy` query found its symbol first (`req_4efe3c8a4457`). A fuzzy query returned an unrelated symbol. Extraction succeeded (`req_806092f153fd`), preserving 91 projects. Qwen vision with a summary schema succeeded (`req_04ace3f3acb8`) on the synthetic image but omitted the shapes' ordering. The default vision schema rejected out-of-bounds coordinates (`req_b2d066bd3829`). Default MiMo classification was denied by VRAM admission (`req_13a2684e959f`), and default vision returned a runtime error (`req_e226d0d7e328`). RAG search ended at the FTS deadline (`req_6383fbba2b80`). These requests were not repeated.

The installed desktop process was responding and `/api/desktop/resources` returned HTTP 200 with available=true. Visual interaction could not be verified in this pass because the computer-use JavaScript kernel failed to write its assets with OS error 3 after reset. Backend resource availability does not establish visual UI behavior.


### Superseding installation r23, 2026-12-20

The r23 wheel `6ac84016a212307866ea163fab0ce54bc9eedaa04108ce8562a6c3ccd0cd5c2e` replaced r21 after a controlled preprocessing pause and graceful stop. All 627 installed package files matched the wheel. The prior package and RECORD remain in `.venv/Lib/site-packages/previous-hub-before-r23-01a29068` and `build/hub-install-01a29068-r23/previous-RECORD`. Configuration and autostart entries were preserved. The installed snapshot differs from subsequent concurrent edits in `preprocess_cards.py`, `service_generation.py` and `source_business_guards.py`.

The r23 wheel passed 188 focused tests. The r22 wheel passed 254 focused tests, including source-business guards. A live r21 extraction returned 12 for both files and folders (`req_e338d2a171e1`). The updated scalar binding rejects mismatched or ambiguous values in regression tests. After r23 installation, the same live input returned 12 files and 3 folders (`req_cfca0dc6adc2`). The default summary route was denied by VRAM admission (`req_2f2592ed051a`), without starting inference. No resource limits were changed.

Hub PID 3488 is online. The journal is available with no pending writer errors. The task checkpoint survived service restarts. The live desktop status bridge returned HTTP 200, with 17 available kinds, zero evaluated kinds, and `qualification_is_deployment=false`. Provider readiness is not inferred from that list. Desktop resources returned HTTP 200 and available=true. Visual interaction remains unverified because the computer-use kernel could not write its assets.

Preprocessing resumed with 91 available roots and zero paused. The subsequent snapshot had 1,020 Code Index references across 13 roots, 32,694 deterministic references, 25,851 RAG references, 23,359 pending card references and 200 unknown card references. Background generation ran after the idle interval. Full completion of all 91 projects remains unverified. Unknown outcomes were left fenced. A separate exact Code Index query succeeded (`req_4ea91f62a8ec`).


### Current installation and project snapshot, 2026-12-20 02:28 local

A fresh backend query confirms PID 3488, Hub online, journal available, no writer error. Preprocessing remains enabled and unpaused for 91 roots, with nine processing slots. The latest totals are 33,103 file references, 32,694 deterministic references, 25,851 RAG references, and 1,038 Code Index references. There are 23,346 pending and 207 unknown card references. One project (klinika, project phase) is in error with “Project generation outcome is unknown; inspect the backend before resuming.” It remains untouched. Full completion is still not established.

A live Qwen classification request completed with an explicit insufficient_evidence abstention (req_a53e9e9da48e). This is a safe successful response that makes no unsupported classification claim.

The native desktop inventory still exposes the window only under the renamed old executable path `local-ai-hub-desktop.exe.before72`; its UI shows 5,211 changes. Windows process inspection reports PID 8412 under the current executable path with no corresponding window in the native window inventory. Thus the current binary's live desktop UI remains unverified. No desktop process or file was changed during this inspection.


### Desktop launch recheck, 2026-12-20

Following the operator-approved menu close, the stale window under `local-ai-hub-desktop.exe.before72` disappeared from the window inventory. Computer Use launch of the current installed executable returned `launched app did not expose a targetable window`. A subsequent fresh app and window inventory returned no Local AI Hub desktop window. The existing process PID 8412 still references the current executable path but exposes no targetable window. No process was force-terminated. Native desktop UI acceptance remains blocked on a launchable target window. The Hub backend remains independently online.

### Follow-up after closing stale desktop window, 2026-12-20

The old desktop window is now absent, but its process remains. PID 8412 reports process name `local-ai-hub-desktop.exe.before72`, zero main-window handle, and about 218 MB private memory. A Computer Use launch of the current path did not expose a target window; fresh app and window inventories contain no Hub entry. I did not force-terminate the remaining process.

Fresh backend requests still show r23 online, the recovery journal available, and preprocessing enabled across 91 roots. The newest sample has 1,038 code-index references, 23,341 pending enrichment references and 207 unknown references. One project remains in outcome_unknown. RAG owner reports an uninstalled FTS deadline patch with 133 passing tests and one opt-in skip. It has not been installed or included in r23.

### AI route and live progress update, 2026-12-20

Current status endpoint: Hub online, Ollama online, nominal VRAM, and admission available (req_ffb3f9a0b5c7). A real Qwen summary succeeded on a bounded text-only input (req_968f5967e869). A separate summary request was rejected by the source/shape validator (req_f8be00b300ed); its response was not retried. Fresh app and window inventory reports no Local AI Hub desktop target. The surviving desktop process has no main window.

The backend remains enabled and unpaused for 91 roots, with nine processing slots. Latest counts are 33,103 file references, 32,694 deterministic references, 25,851 RAG references, and 1,049 Code Index references. There are 23,341 pending enrichment references and 207 unknown references. One project has unknown outcome. Full indexing and desktop UI validation remain incomplete.

### Preprocessing scheduler follow-up, 2026-12-20

A live status snapshot shows the background GPU lease is ready and active with 14 requests, expiry at 02:47:44 +01. The bounded scheduler has nine active project slots. It has no currently queued or inflight foreground requests. Aggregate work continues, with 1,062 Code Index files in service status and additional project progress observed after the preceding sample. The main repository root remains queued at 75/3,635 Code Index files for about 99 seconds. Two other roots (Shpotify and DRD-OS) are also queued, while additional projects wait for the nine-project slot limit. This indicates slot contention, not a dead service or an expired GPU lease. No limits were raised.

A live Qwen summary succeeded (req_968f5967e869). Another summary was safely rejected by validation (req_f8be00b300ed). Full project completion and a launchable current desktop UI remain unverified.

### RAG FTS deadline patch r24, 2026-12-20

Reviewed and integrated only `rag_search.py` and `rag_retrieval.py` on top of r23. Four unrelated source deltas were left out. A bounded SQLite progress callback now aborts an FTS5 query on deadline or cancellation, and interruption is surfaced as TimeoutError. Retrieval returns an unsuccessful, stopped-at-FTS outcome instead of success with an empty result. The exact staged installation passed 158 tests with one opt-in RAG benchmark skipped and no imports from the checkout. The installed RECORD validates all package entries; comparison to r23 shows only the two intended RAG module changes.

The service restarted as PID 29592, recovery journal available, no writer errors. Preprocessing resumed for 91 roots. Live RAG search completed (req_5852a0c0f336) and returned three results with `fully_indexed=false`, `source_read_uncertain`, and the reranker unavailable. The live request did not enter FTS (`component_status.fts=NOT_REQUESTED`), so the FTS deadline itself is supported by direct handler tests, not by a live interrupted production request. A second lexical-looking query also stayed on the semantic vector path (req_5a4f98338d84). The UI remains unavailable.

### R24 post-install indexing check, 2026-12-20

After restart, Hub PID 29592 is online, the recovery journal is available with zero pending writer work and no writer error. Preprocessing is enabled and unpaused for 91 roots; 22 projects report complete and service status reports zero project errors. The last aggregate sample shows 1,075 Code Index references and 23,309 pending card references. The main repository code index is active at 75/3,635; its stage timestamp refreshed after restart. Current project scheduling remains bounded at nine concurrent roots. Full completion is not claimed.

### Main-root queue observation, 2026-12-20

The main root remains at 75/3,635 Code Index files, while its preprocess project row receives fresh updates and stays in the code-index phase. Other Code Index roots are also queued or waiting under the configured nine-project concurrency limit. The Hub is still processing other project work, and one additional project has completed since the prior sample. No resource cap was raised. This establishes that aggregate indexing continues while the main root's Code Index count remains flat across multiple observations; its exact per-batch delay or bottleneck remains undiagnosed.

### RAG response-field clarification and desktop retry, 2026-12-20

The exact raw response payloads for `req_5852a0c0f336` and `req_5a4f98338d84` were not retained in the audit or found in the service log. The earlier summary names `source_read_uncertain` but cannot establish whether it was the `fallback` field or an entry in `fallbacks`. Current source shows that vector retrieval can return results while adding this marker to `fallbacks`; the empty-result branch instead returns `fallback=source_read_uncertain` with a read-failure reason. Both paths mark the response degraded and not fully indexed. Treat the earlier wording as a reported marker, not a field-level transcript. The live request did not enter FTS.

A fresh preprocessing status request (`req_6ec4f84c5425`) still shows the main root active in `code_index`: 75/3,635 files, 3,533 file cards, 3,368 RAG-indexed files and 3,492 pending stub cards; progress age was 47.3 seconds. Global preprocessing was enabled and unpaused. This is one snapshot, not proof of a stalled batch or a recovery. No limits changed.

The latest UI inventory contains no Local AI Hub window. PID 8412 remains on the installed r24 executable with `MainWindowHandle=0`. CUA launch returned `GetCursorPos failed: Access is denied`; a standard launch attempt did not produce a window, and the next inventory still found none. The process was not terminated. Installed desktop UI and autostart-after-login remain unverified.

Separate owner-reported RAG checks: `local_ai_rag(action='list')` reported 29 workspaces; paginated requests returned 5 at offset 5, 4 at offset 25, and an empty page at offset 29. The owner reported `tests/test_http_rag_workspaces_paging.py` passing 14 tests and `tests/test_mcp_rag_ingest_contract.py` passing 10 mocked contract tests. These do not prove live document ingestion or complete indexing.

### Index progress and preserved autostart, 2026-12-20 03:14 local

The earlier `req_7684bbd82584` status response was stale relative to the write database. A read-only SQLite snapshot of `state/preprocess.sqlite3` showed 91 registered roots: 27 complete, two error with `Project generation outcome is unknown; inspect the backend before resuming`, four queued and four waiting in Code Index, plus other queued/waiting phases. The main root transitioned to `running` at 03:13:21. A read-only snapshot of `state/code-index.sqlite3` at 03:14:20 counted 89 file rows and 1,511 symbols for the main root, up from the prior status response's 75 files. Indexing is advancing; full coverage remains unproven. No resume, repair, limit change, or restart was performed.

Current Hub readiness remains online with Ollama online, no active model, nominal VRAM and `gpu_admission_state=background_lease`. No new AI request was started. The current `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` entries still point `Local AI Hub` to the installed r24 executable with `--tray` and `LocalAIHubSupervisor` to `tools/service_entry.py`. This verifies entries remain present, not that they run successfully after login.

Additional owner-reported isolated checks: automation adapters 15, broker 50, integration 18; recovery storage fault cases 3; Code Index coverage bounds 11; critical coverage contract 22; preprocessing batch limits 2; fair scheduler 66; preprocessing status scaling 12; fixture Code Index 6; legacy qualification retry 1; preprocessing mode HTTP smoke 1 passed and one opt-in model case skipped. These use mocked or temporary fixtures. Actual Chrome/WinApp automation remains unverified because its opt-in environment variables and physical input were unset.

A later CUA inventory still had no Local AI Hub window. Tray-focus keyboard input did not reveal the Hub menu; inspection landed on another existing Chrome tab, so interaction stopped. No process or user data was changed.

### Business process-flow coverage follow-up, 2026-12-20 02:23 UTC

The project evidence projection now counts distinct paths that contain Python `match` or parsed `switch`/`match` decision observations without a matching source-bound process-flow quote. A nonzero count marks the evidence coverage as truncated and is included as `decision_paths_without_process_flow`. This avoids presenting a decision-bearing path as if its omitted graph had been inspected.

Focused validation passed: `tests/test_business_logic_query_projection.py`, `tests/test_source_business_guards.py`, `tests/test_switch_business_decisions.py`, and `tests/test_rust_business_match.py` (127 passed). `git diff --check` passed for the two touched paths. Hub `review_diff` was rejected at its safe segment limit (53 required, 32 allowed); no full-file review was claimed. API/CLI/desktop presentation and candidate-bound installed-runtime behavior remain unverified. F1 stays open.

### Business process-flow coverage validation correction, 2026-12-20 02:23 UTC

The first integration fixture caught that complete Python `match` graphs use a whole-match quote while each decision observation may use a shorter branch quote. Matching now accepts the source quote containment and does not change source-locator line hints. The prior graph projection regression passes, as does the capped-match omission case. Final focused run: 128 passed across the four suites above. API/CLI/desktop rendering remains the next verification gate.

### Final process-flow correlation refinement, 2026-12-20 02:31 UTC

Coverage correlation now uses exact parsed decision kind plus `process_quote`, and Python match source-line identity from its generated process fragment. It does not add line hints to candidate evidence, preserving quote verification. Final rerun of the four focused suites passed 128 tests. The earlier note's quote-containment wording records an intermediate implementation and is superseded by this correlation rule.

### Desktop business-logic coverage warning, 2026-12-20 02:41 UTC

The business-logic draft coverage count `decision_paths_without_process_flow` is now presented in the desktop draft panel as a localized decision-path count. When this specific omission is present, the generic candidate-limit warning is suppressed so the reason is visible. The warning helper returns no message for zero omitted paths.

The desktop unit test renders the draft panel in English and Czech, checks the localized count, and verifies the generic warning is absent. `cargo test --manifest-path desktop/Cargo.toml business_logic_draft_reports_omitted_process_flow_graphs_in_both_locales` passed (1 passed, 1,297 filtered out). Compilation emitted two existing dead-code warnings for test probe structs in `desktop/src/window.rs`. `git diff --check` passed with a CRLF normalization warning for the pre-existing dirty `desktop/src/views/knowledge.rs`.

This confirms the desktop surface for the coverage field on the tested checkout; public API/CLI projection and candidate-bound installed-runtime behavior remain open. No deployment or full-suite result is claimed. F1 remains in progress.

### Business-logic coverage warning delivery correction, 2026-12-20

The HTTP attachment and MCP response compaction path now has direct synthetic regression coverage: `tests/test_business_logic_query_projection.py` passed 40 tests, including round-trip preservation of `coverage.decision_paths_without_process_flow` through source freshness, bounded draft projection and MCP budget delivery. The earlier “API/CLI/desktop presentation remains open” note is superseded for HTTP/MCP delivery. The shipped `local-ai-hub` CLI exposes server startup, artifact generation and Caveman instruction operations; it has no repository knowledge-query command, so no CLI business-draft presentation path exists to wire. Desktop rendering has its own owner-reported targeted test. Installed current-candidate generation and arbitrary-project semantic quality remain unverified.

### Public switch/match graph projection, 2026-12-20

Added a Core regression through source-card projection, freshness-checked HTTP draft attachment, and MCP compaction. It verifies a complete Rust `match` graph survives, an ambiguous C# grouped-label `switch` remains suppressed, the exact source digest/quote remains attached, and the missing-path count survives as `decision_paths_without_process_flow=1`. No production change was needed.

Validation: serial focused projection/parser suites **66 passed in 23.32s**. Evidence is synthetic; compiler/runtime execution and installed-candidate generation/quality remain unverified.

### Project worker candidate to public API integration, 2026-12-20

The temporary registered-project test now exercises the actual ProjectPreprocessor project step with LLM synthesis disabled. Its source candidates include a complete Rust `match` graph and a C# ambiguous `switch`; HTTP attachment and MCP paging preserve graph evidence, current source digests, citation equality, and the omitted-path coverage count. A source change invalidates the prior cursor/evidence. No production code change was needed.

Serial module validation: `tests/test_business_logic_query_projection.py` — **42 passed in 16.46s**. This verifies source-worker/public-projection integration with temporary data only; it does not prove installed candidate generation, live inference, or semantic model quality.

The cross-language slice was re-run after adding the ProjectPreprocessor path: the three serial focused suites passed **66/66 in 23.43s**. This is the current combined result; earlier combined counts predate the worker integration. No live model or installed candidate was used.

### Process-graph coverage correlation correction, 2026-12-20 03:02 UTC

The preceding public switch/match projection note understated a remaining defect. A complete Rust `match` has one full-construct process quote while its later decision observation has only an arm quote and no `process_quote`; exact equality alone incorrectly reported that path as missing. Parsed decision coverage now accepts a source-bound containing process quote only when its graph has enough transitions for all parsed decision observations inside that quote. Python match correlation remains tied to generated process-fragment source lines. Regression cases cover complete Rust match and TypeScript switch graphs, an unsupported grouped C# switch, and a file containing a complete and a suppressed switch. The HTTP draft attachment and MCP wire test now also asserts the omitted-path count alongside exact digest and quote.

Final focused run: `tests/test_business_logic_query_projection.py`, `tests/test_source_business_guards.py`, `tests/test_switch_business_decisions.py`, and `tests/test_rust_business_match.py` — **131 passed in 35.95s**. `git diff --check` exited successfully; it emitted the existing desktop CRLF normalization warning. The local semantic review returned an invalid citation and was not treated as verified review evidence. No installed-candidate or live registered-project generation was run; candidate-bound output quality, runtime and full UI journey remain open. F1 remains in progress.

### Semantic cache optional-storage check, 2026-12-20

Current source avoids opening storage when semantic cache is disabled and treats cache initialization errors as optional-cache unavailability. The two targeted regressions pass (**2 passed, 20 deselected in 0.54s**). The older package failure was not reproduced in this checkout; package installation was not tested.

### MCP benchmark dispatch current-source recheck, 2026-12-20

The focused MCP dispatch suite passes **8/8 in 4.93s**. It verifies default argument normalization and the fake HTTP dispatch boundary; no configured benchmark suite or real model inference was invoked.

### Canonical instruction parity current-source check, 2026-12-20

Read-only checks pass: 67 provider docs checked with 0 stale, canonical prompt policy blocks match with no embedded runtime-policy copies, and 132 maintained Markdown files have 0 documentation errors. Parity contract tests pass 4/4. This does not establish that installed clients refreshed their snapshots.

### Feature and dispatch gate current-source recheck, 2026-12-20

Serial focused suites for feature surface, task qualification reasons, MCP action schema parity and HTTP feature-gate parity passed **53/53 in 36.74s**. The result verifies source-level fixtures, not live model/provider behavior.

### Bounded security scan and current triage, 2026-12-20

The current root scan reports 15 medium findings and 0 high, but is incomplete: 1,671 files scanned, 448 skipped, stopped at time/byte budget; `tests/test_http_post_route_registry_t18.py` exceeded scan bounds and `docs/API_COVERAGE.json` was oversized. Only three findings were returned, all test-only `shell=True` calls in `tests/test_antigravity_setup.py`; source review confirms the test invokes generated temporary hook commands to exercise shell quoting. The other 12 findings were not returned and remain untriaged. No clean-scan claim or blanket waiver is made.

### Registered-project HTTP and MCP gate, 2026-12-20

The source-checkout candidate now has an integrated registered-project regression using a real temporary `ProjectPreprocessor`, local HTTP server, and MCP `local_ai_repo` client. With card synthesis disabled, it watches source changes, refreshes the generated business-logic projection and claim revision, and verifies current source digest/citations. It also checks a complete Python `match` reports zero omitted process paths and then replaces it with a capped 17-arm match, which reports one omitted path through the HTTP/MCP result.

The targeted integration passed (**1 passed in 11.79s**). The four focused projection/parser suites then passed **131 in 44.41s**. This supersedes the earlier 03:02 note that no live registered-project generation was run; this is a current source-checkout integration with temporary state, not the installed runtime and not model-generated synthesis. Ollama lists installed models. The current Hub status has no active model and `gpu_admission_state=available`; a fresh reservation check reports `state=free`, with no blocking capacity lease. No ProjectPreprocessor synthesis inference was started. A bounded generic `local_ai_task` extraction attempt failed closed with HTTP 422 `invalid_source_span` and unresolved fields; this action does not exercise the product synthesis path and is not evidence that the feature itself fails. F1 remains open for scheduler-admitted ProjectPreprocessor synthesis, installed-candidate behavior and UI acceptance.

### Main-root preprocessing live recheck, 2026-12-20 03:28 UTC

The installed Hub now reports the registered master root actively progressing through `code_index`: 169/3,635 files (4.6%), fresh progress, 14 files/s and estimated 4m 7s remaining. This supersedes the earlier snapshot at 75 files and means there is no evidence of a current per-root stall. The project already has 3,533 file cards and 3,368 RAG-indexed files; 3,492 file-card enrichments remain pending. Preprocessing is running, not paused, and the scheduler currently has active inference. Do not start duplicate preprocessing or competing model work. F1 remains open until the existing run produces and exposes generated business-logic rules through HTTP/MCP and UI acceptance is checked.
### Live business-logic failure reproduced, 2026-12-20 03:35 UTC

A real `local_ai_repo` `knowledge_query` against the registered master root returned `business_logic_draft.status=partial_evidence`, `page_scan.generated_pages=0`, `failed_pages=14`, `processed_files=69`, and `stop_reason=backend_generation_failed`. Its source scan reported `publication_unavailable` after 129 files, with 8 stale evidence records. The registered root was still processing Code Index at 169/3,635; the runtime model and GPU admission were available. Therefore the source-only integration test does not establish candidate synthesis: the live project feature is currently failing. `preprocess_cards._step_business_source_scan` collapses unexpected publication outcomes into `publication_unavailable`; the underlying publisher can report `unavailable` for source resolution, digest mismatch, or parser unavailability. Next work must identify the concrete returned cause and page-generation failure, reproduce it, fix it, then verify real scheduler-admitted output through HTTP/MCP and UI. No inferred cause or completion claim is recorded.
### Business source scan per-file limits, 2026-12-20 03:47 UTC

The source publisher returned `source_too_large` and `_BusinessParserUnavailable` as `unavailable`, causing the project scan to treat normal per-file limits as whole-publication failure. Both now return `analysis_limited`, which the existing `ProjectPreprocessor` scan loop counts and continues past. New tests cover both outcomes; the existing source-grounded business observation publication test also passes (**3 passed total**). This removes two verified failure paths; it does not yet explain the live candidate's remaining `publication_unavailable` or its 14 `backend_generation_failed` pages. A focused Hub semantic review of this file ended in `gpu_outcome_unknown`; no review result was used. Current installed-candidate acceptance remains open.
### Business logic failure-code persistence, 2026-12-20 03:51 UTC

Project-page synthesis now stores a normalized `error_code`, `validation_reason`, or `stop_reason` in scan progress when generation fails. Arbitrary provider text is discarded; absent or unsafe detail becomes `unspecified`. This gives the supported business-logic query a bounded diagnosis instead of only `backend_generation_failed` after the updated source is loaded. Targeted tests: 3 business-source failure/diagnostic cases plus 1 source-grounded publication test passed. The live registered project still reports 14 failed pages and source publication unavailable; no candidate-bound fix is claimed.

### Business scan and failure diagnostics regression coverage, 2026-12-20

Added caller-level regressions: source scanning advances past an `analysis_limited` file and persists partial completion after reaching the end; project page scanning exposes a safe `last_generation_failure_code` after generator failure. Focused business-source and preprocessing checks passed (**6 passed, 177 deselected**); `git diff --check` passed. The main-root runtime still runs the previously loaded candidate and has not exposed the new field. Installed-candidate, HTTP/MCP, and UI acceptance remain open; do not infer runtime completion from source tests.

### Current root security audit remains incomplete, 2026-12-20

The supported `local_ai_repo(action="security_audit")` scanned 1,671 files, skipped 448, and returned **15 untriaged medium findings**, all marked test-only; it reported zero high-severity and zero release-blocking findings. This is not a clean result: `scan_complete=false`, stop reason `time_or_byte_budget`, one oversized source error (`tests/test_http_post_route_registry_t18.py`), and oversized inventory file `docs/API_COVERAGE.json`. No finding was waived or marked false positive. Complete scan coverage and triage remain open; current summary cannot serve as root-wide security acceptance.

### Business source scan failure-code visibility, 2026-12-20

The public business scan summary previously collapsed `unavailable`, `changed`, `uninitialized`, and other publication outcomes into `publication_unavailable`. Scan state now persists a bounded `last_publication_failure_code` and projects an allowlisted `last_failure_code` into business logic output; successful subsequent publication clears the old diagnostic. A caller-level regression verifies `changed` reaches the persisted public summary. Focused business/preprocessing checks passed (**6 passed, 177 deselected**); `git diff --check` passed. Live runtime still shows its old generic failure with no failure code and has no active model; candidate reload and runtime acceptance remain open.

### Security finding source review, 2026-12-20

Reviewed source excerpts for the scanner's 15 test-only medium findings. Five `shell=True` findings occur in tests that exercise generated hook commands or a test-built local command; the remaining ten `exec` findings execute fixed merge output, fixture-generated code, or selected doctor functions in test namespaces. These excerpts show test harness behavior, not a production call site. No finding was altered or suppressed in the scanner because its exposed audit API provides no finding-classification mutation. Keep the 15 findings visible as test-only and retain the incomplete scan gate until scanner coverage and authoritative triage metadata are complete.

### Working-tree security scan coverage completed, 2026-12-20

The audit budget was raised from 30 seconds/32 MiB/2 MiB per file to 60 seconds/64 MiB/8 MiB per file. `security_inventory` now receives the same explicit per-file allowance during initial and final identity checks; byte-budget exhaustion stops cleanly before partially reading the next file and reports a distinct `byte_budget` reason. The actual worktree scan then completed: **3,210 files, 51,833,090 bytes, `scan_complete=true`, no inventory incompleteness, no scan errors**. It returned 26 medium findings, all marked test-only, with zero high findings. Reviewed all 26 source locations; shell execution and `exec`/unsafe loader uses are inside test fixtures and test helper execution. The raw scanner still reports `is_clean=false` and `triage_complete=false` because it intentionally leaves findings untriaged; no scanner waiver or suppression was added. This is current worktree source evidence, not an installed release-candidate security receipt.

### Security-review follow-up and live business-logic recheck, 2026-12-20

Checked the automated diff-review concerns against current source and focused tests. The porcelain-v1 `-z` parser correctly expects `XY SP path`; the cache consistently writes and reads its timestamp/path/revision triple; aggregate byte-budget handling has a regression test. The review findings were not confirmed. Focused security and Git-inventory suites passed **54/54** (`test_security_inventory_coverage.py`, `test_security_audit_truthfulness.py`, `test_repo_tools_git_inventory_order.py`).

A fresh registered-root `knowledge_query` still reports `generated_pages=0`, `failed_pages=14`, `backend_generation_failed`, `source_scan=publication_unavailable`, and 8 stale evidence records. Hub status reports no active model and `gpu_admission_state=background_lease`. Index status response was truncated, so current index progress is unverified. No retry, competing inference, or installed-runtime mutation was performed. Business-logic runtime generation and candidate-bound acceptance remain open; current fail-closed behavior is not treated as completion.

### Current candidate check and parser-status regression, 2026-12-20

`python -B -m tools.candidate_snapshot_check --root .` preserved an unchanged temporary snapshot and passed all eight source checks. Strict release checks correctly remained red because `RELEASE.json` is still `release-candidate`; do not change this metadata without full release acceptance. A separate `candidate_check --check knowledge` did not produce candidate evidence: the candidate changed during execution (`7d9696b4fd7a7ea869325f5e1f1bc4b91f42bde45114d18c115286a1167fe2c1` to `ac40f1678c1d2a28797d9feaf6a3237770da53ee38b4cedae0fc614abf4ef861`), with two Desktop paths under an active edit lease. Its failed test exposed a stale assertion in the existing untracked business-generation test: parser unavailability is returned as `analysis_limited` by `publish_source_business_candidates`, while `unavailable` is reserved for source resolution/read/digest failure. Corrected the test name and expected status. A further trace found `analysis_limited` missing from the public `last_failure_code` allowlist, hiding the parser diagnostic; added it and a projection regression. Updated the scan-refresh fixture to provide both `config` and `cfg`. The related business-generation, parser-failure, and scan-refresh suites now pass **41/41**. No leased Desktop paths were changed.

This current source trace supersedes earlier wording in the 03:35 and 03:47 entries: oversized sources and `_BusinessParserUnavailable` return `analysis_limited`; source-resolution, read, and digest failures return `unavailable`. The scan still exposes outward `publication_unavailable`, while the fixed projection now retains `last_failure_code=analysis_limited` for diagnosis.

The latest preprocessing status confirms active `code_index` progress at 181/3,635 files (5.0%), 4.3 files/s, not waiting; no duplicate indexing was started. Hub still has no active model and reports `gpu_admission_state=background_lease`. Live business generation, stable candidate identity, installed runtime, and strict release acceptance remain open.

After the active Desktop edit lease cleared, the current candidate stabilized at SHA-256 `1b03fe5f042a64330aa11bd18976ec89cb5f2c5e952e1f5c1b0521319b9913e0`. `candidate_check --check knowledge` passed in 114.148 seconds and `candidate_check --check migration` passed in 74.197 seconds; both reported identical before/after candidate identity and zero changed paths. `candidate_snapshot_check --root .` on the same candidate passed all eight source checks and preserved its disposable snapshot. Strict release checks still reject the intentional `release-candidate` status. These checks do not establish installed runtime inference, UI acceptance, or production-ready release.

### Latest scheduler and candidate race, 2026-12-20 05:12 UTC

Hub still reports `active_model=null` and `gpu_admission_state=background_lease`. The reservation snapshot identified a nonexpired `hub-scheduler:29592` owner with no blocking capacity leases; the PID is a live Hub Python process. No reservation was released. Read-only `state/preprocess.sqlite3` shows the registered root `status=running`, `phase=code_index`, generation 25, `last_error=null`, 3,635 file refs, and `source_index` count 3,632. The latest status response had symbol extraction at 181/3,635 with a batch in progress. This is active work without a recorded project error; no stall or completion claim.

Candidate SHA `829ba901e1bd10f0e68e9150a278aed9bc775eb551f638ed92f34eb99d133ecf` passed qualification and execution checks unchanged. A subsequent knowledge test command passed but candidate identity changed to `f667b1639906269ed1902b9a4185916720728d066ae321530f798d8945f08d35` during the run, with `src/local_ai_hub/service_bounded_assist.py` and `tests/test_bounded_assist.py` changing under active owner lease `codex-assist-live-audit-20261220`. That run is not candidate evidence. Those files remain untouched; current combined candidate, migration, security, and release evidence remains open.

### Security audit budget and candidate identity recheck, 2026-12-20 05:18 UTC

A fresh `local_ai_repo(action="security_audit")` returned `scan_complete=false`, `stop_reason=time_or_byte_budget`, 1,671 scanned files, 448 skipped files, 15 medium test-only findings, zero high findings, and one scan error because `tests/test_http_post_route_registry_t18.py` exceeded the source bound. Inventory also marked `docs/API_COVERAGE.json` oversized. The response exposed only three finding examples; it did not provide complete coverage or triage receipts. Do not treat this as replacing the earlier complete 3,210-file source scan.

The repository-state fingerprint changed from `1cfcb0ebd8619425660e641a6fc11b4f0860f5158bbd4e38d51c472fa222edfd` before the scan to `b1dc50424c20e0966eb04cb02c2376fdfbfe346b9b3fa64b4c02b07027cf15b6` immediately after it, while `HEAD` remained `8649e5b73ab141836330957a65d64410159c2baa`. Therefore this scan is not bound to a stable candidate. Current lease listing shows only the separate `desktop/src/window.rs` lease; the bounded-assist lease from the earlier run is no longer listed. No files were modified by this scan. Security completeness, authoritative triage, and combined candidate acceptance remain open.

### Bounded-assist focused regression recheck, 2026-12-20 05:20 UTC

After the bounded-assist lease disappeared, ran `python -B -m pytest -q tests/test_bounded_assist.py`: **36 passed in 1.50s**. SHA-256 for `src/local_ai_hub/service_bounded_assist.py` and `tests/test_bounded_assist.py` matched before and after the test. This is path-scoped regression evidence only. The repository-state fingerprint continued changing (`02d42d957d47b393a80280e04fc8f9a19c4f3841dd8f9935fab20c0d9f943766` before the run, `679d9e780ef3fc91021de095a4e1f2a356dab4cabd3cfafea21035cf6662a4a1` after), while `HEAD` remained `8649e5b73ab141836330957a65d64410159c2baa`; other active leases are on three Desktop files. Therefore this does not establish a stable whole-tree candidate or complete bounded-assist acceptance. A `review_diff` request returned success with an empty task ID and no review payload, so no semantic review result is claimed.

### Business-logic generation diagnosis and bounded validation telemetry, 2026-12-20 05:38 UTC

With the local model available (`mimo-v2.6:9b-q4_K_M`, GPU admission available), a fresh `knowledge_query` still returned a partial business-logic draft: 0 generated pages, 14 failed pages, 69 processed files, `source_scan=publication_unavailable`, and 9 stale evidence records. Read-only SQLite showed project preprocessing still running `code_index`, generation 25, with no project error. Its 63 cached page drafts were 61 `evidence_only` and 2 `partial_evidence`; all reported `page_generation_incomplete`, usually 1–2 failed evidence items, with no structured rejection code. The implemented source already drops unsupported claims and rejects stale citations, but successful model output rejected by that validator was not diagnosed.

Added optional count-only validation diagnostics to `src/local_ai_hub/preprocess_cards.py`. Business-page synthesis now stores safe rejection categories and a bounded count; page-scan progress exposes `last_validation_failure_code` and `validation_rejected_claims`. No model prose or source excerpts are stored. Existing callers keep the prior output shape unless they request diagnostics. Added regressions for invalid citations, unsupported claims, output compatibility, and bounded counters in `tests/test_preprocessing_enrichment.py`.

`python -B -m pytest -q tests/test_preprocessing_enrichment.py -k 'business_logic or project_business_logic'`: **12 passed in 3.88s**. Both edited file SHA-256 values matched before and after the test; `git diff --check` passed. This does not retry the active project index, regenerate its 63 cached pages, or prove runtime/provider success. A repository-review request returned an empty task ID and no payload; no semantic review result is claimed.

Validation follow-up: after adding the empty-model-output progress code assertion, the same focused command passed again: **12 passed in 3.86s**. Exact hashes for `preprocess_cards.py` and `test_preprocessing_enrichment.py` stayed unchanged across that run. Plan still leaves live regeneration and all whole-candidate gates open.

### Business refresh gate and HTTP/context regression, 2026-12-20 05:45 UTC

The supported `preprocess_business_logic_refresh` action was invoked once after model admission. It returned HTTP-style **503 `project preprocessing active`**, `retryable=true`, `terminal=false`; no duplicate refresh was sent. The prior authoritative read-only state showed active `code_index`, so refresh remains pending until that operation completes.

Ran `python -B -m pytest -q tests/test_pr9_business_acceptance_http.py tests/test_repo_knowledge.py::test_cosmetic_change_stays_compact_and_payment_change_gets_business_context`: **4 passed in 42.17s**. These fixture tests cover HTTP business acceptance and one cosmetic-vs-payment context selection case; they do not prove live business generation, full adapter parity, or provider behavior.

### Durable-state inventory expansion, 2026-12-20 05:55 UTC

The supported `hubctl agent-state storage-inventory` returned complete schema-only coverage for 37 classified Agent State tables, zero unclassified tables, and `row_values_read=false`. It still reports `canonical_cutover_supported=false` and leaves `_hub_agent_state_filename_migration`, `agent_blackboard_unscoped_archive`, and `agent_incidents_fts` unobserved. Its stated remainder covers other databases, file stores, JSON subfields, consumers, and migration tests.

A separate bounded `mode=ro&immutable=1` pass read only SQLite table and column names for 16 state databases with no WAL/SHM sidecars at observation; it read no rows and verified each file's size, mtime, and identity stayed unchanged. Six databases had sidecars and were skipped. A later name-only listing still found 22 primary database files, while four WAL/SHM pairs were visible then. Sidecars changed during the session, so these counts do not form one consistent offline snapshot. `cache.sqlite`, `rag.sqlite3`, `deterministic.sqlite3`, `preprocess.sqlite3`, `recovery.sqlite3`, and `code-index.sqlite3` are among the large stores; no database was checkpointed, copied, hashed, or modified.

`workspace_memory.sqlite3` exposes only `memo_versions` and `memos`. Source identifies it as `WorkspaceMemoryStore`, a bounded-TTL runtime memo store still wired into `app_runtime.py` and HTTP memory endpoints. This establishes a separate live store, not whether it should migrate or remain as runtime overlay. No migration or removal was attempted.

**Cutover remains open.** Inventory must reconcile all 22 databases against sidecar-safe snapshots, classify file-backed stores, trace owners/readers/writers and nested JSON fields, map lifecycle and permissions, then prove migration, recovery, worktree freshness, and conflict handling. Agent State's schema-only inventory and the current database listing do not prove an offline clean snapshot or canonical cutover.

### Live business-generation recheck, 2026-12-20 06:04 UTC

The installed Hub still reports active master-root preprocessing in `code_index`: 198/3,635 files (5.4%), fresh progress, 3.5 files/s, and 16m 22s estimated. No duplicate preprocessing or business refresh was started.

A fresh `knowledge_query` still returned `status=partial_evidence`, `generated_pages=0`, `failed_pages=14`, `processed_files=69`, `source_scan=publication_unavailable`, and 9 stale evidence records. The answer was partial/degraded and used declaration-only mode. The live payload did not expose the new source-tree failure-code diagnostics, so installed-candidate behavior remains unproven. Current source inspection also confirms that non-retryable page failure ends the scan as partial; no retry-policy change is made without a source/spec rule that permits replay. Existing source and tests still require candidate-bound validation after the active indexing run permits refresh.

### Runtime-store ownership trace, 2026-12-20 06:07 UTC

Current source traces three standalone coordination stores from `app_runtime.py`: `SemaphoreStore` owns `state/agent_semaphores.sqlite`; `ArtifactStore` owns `state/artifacts.sqlite3`, uses a 72-hour default TTL and purges on a 30-minute interval; `AsyncJobManager` owns `state/async_jobs.sqlite3`, with two configured attempts and a 259,200-second result TTL. `agent_semaphores.sqlite` stores holders and queues as JSON; `artifacts.sqlite3` stores artifact content/metadata; `async_jobs.sqlite3` stores job state/results and dispatch lease fields. These are installation-wide/runtime stores, not Git-backed project truth. This is a source-owner slice only; cross-process consumers, JSON subfields, authorization, retention cleanup, and migration behavior still need requirement-level tracing.

### Index and cache ownership slice, 2026-12-20

Source-owner trace now covers four more database paths. `CodeIndex` owns `code-index.sqlite3`; its constructor has a read-only mode and separate in-memory L1 caches. `DeterministicIndex` owns `deterministic.sqlite3`, with root-scoped query cache TTL/max settings. It also writes `cache.sqlite` namespaces `dependency-audit:osv` (six-hour default TTL) and `git-change:hunk-summary-v2` (seven days). `ProjectPreprocessor` owns `preprocess.sqlite3` and its pause markers; it holds project cards and scan progress while background work runs. These are derived indexes, runtime caches, or resumable preprocessing state. They do not establish canonical project truth or a safe migration snapshot. `cache.sqlite` has additional untraced consumers; full lifecycle, owner, reader, writer, and deletion policy remain open.

### Work-order and writer-fence ownership trace, 2026-12-20

`WorkOrchestrator` owns both `work_orders.sqlite3` and `work_fencing.sqlite3`, and creates a `work_journals` directory. Work-order rows retain root, task, state, payload/result JSON, cancellation, and timestamps; workers recover and dispatch queued work. The fencing store holds monotonic lease tokens and exact-path scopes; its module contract requires every writer to use the same database and enter `commit_guard` around the protected commit. These are active runtime coordination and recovery records, not disposable caches. The work-order database rejects an unsupported existing schema without modifying it. Migration must preserve queued/running cancellation semantics, journal recovery, lease fencing, and writer identity. Cross-process migration cutover and recovery tests remain unverified.

### Evidence-store ownership trace, 2026-12-20

`EvidenceStore` owns `evidence.sqlite3` and caps retained entries at 100,000 by default. IDs bind root, path, file hash, line range, and exact text; later fetches can revalidate the current source hash. The store is shared across local/cloud agent stages and avoids copying source excerpts between them. It is provenance-backed, but still derived from source and governed by retention/eviction; consumers and lifecycle must be mapped before treating it as canonical project truth or migrating it. At this point in the audit its owner was not yet identified; the later Recovery-journal ownership trace supersedes that status.


### Recovery-journal ownership trace, 2026-12-20

`RecoveryJournal` in `resilience.py` owns `recovery.sqlite3`; `app_runtime.py` supplies the configured stale threshold and starts the resilience watchdog. The journal stores crash-safe metadata for high-level requests. It explicitly does not replay arbitrary callables: prior running rows become interrupted at startup, while cached deterministic stages may be reused by an explicit retry. Once its initialized marker exists, a missing database makes the journal unavailable instead of silently recreating an empty one. Status uses a read-only, no-WAL connection. Corrupt/missing journal evidence also fails closed. This is runtime recovery/idempotency state, not project knowledge. Its migration must preserve interrupted-request truth and idempotency; migration/recovery receipts remain absent.


### Optional semantic cache and adoption metrics, 2026-12-20

`SemanticCache` owns `semantic-cache.sqlite3`, with a seven-day default TTL and 10,000-entry cap. It is optional derived state: initialization/storage failure records a safe error class and disables the cache so service requests can continue. `AdoptionMetricsStore` owns `adoption_metrics.sqlite3`; it records daily low-cardinality tool/action/outcome buckets, validates retention to 2–365 days, and caps tracked actions. These stores support acceleration and aggregate operations telemetry. They do not hold canonical project rules. Cache eviction, metrics retention cleanup, and all consumers still need complete lifecycle proof.

### Cutover acceptance traced to PR #9 specification, 2026-12-20

The practical-acceptance specification adds concrete gates that the current schema/owner inventory does not satisfy: canonical project UUID from a credential-free normalized Git origin; same-origin clones and relocated worktrees resolve the same identity; checkout/pull/merge/rebase/reset invalidate projections and fence stale work; offline clones make no global-lock claim; same-record writes conflict while disjoint records proceed. The one-time updater must perform bounded, snapshot-bound, restartable, idempotent migration, retain recoverable backup through successful cutover, and write a durable completion marker. Missing/unsafe origin stops before schema migration. After cutover, normal runtime must have no legacy readers/writers/fallbacks, dual writes, manual migration commands, or compatibility shims. Required practical acceptance includes two clones, two linked worktrees, relocation, in-flight checkout, stale-writer conflict, offline competition, migration interruption/restart, and post-cutover legacy-entrypoint rejection. Current tests and source-owner traces do not prove these end-to-end gates.

### Manifest-only project identity enforcement, 2026-12-20

Closed one verified cutover gap. `project_scope_id()` no longer accepts `local-ai-hub.project-id` from `.git/config` when `.local-ai-hub/project.json` is absent; such Git checkouts now fail before project-scoped reads/writes. A valid manifest remains authoritative, and an existing Git-local ID is still checked for conflict. Explicit `RepoKnowledgeStore` bootstrap writes the project manifest before persisting the Git-local verification value, so bootstrap remains supported.

Extended `tests/test_project_identity.py` to reject a config-only identity and to verify the cached Git-config lookup still detects a mismatch against an existing manifest. `python -B -m pytest -q tests/test_project_identity.py`: **18 passed in 10.10s**. `git diff --check -- src/local_ai_hub/project_identity.py tests/test_project_identity.py` passed. A `RepoKnowledgeStore.bootstrap` regression also passed: **1 passed in 1.56s**, confirming explicit bootstrap still creates/validates the manifest. The local model review failed with terminal HTTP 422 `model_output_truncated`; a separate `review_diff` job `c66ab0ee288d4dad933e1fabf59b49c3` was running at last check, so no semantic review result is claimed. This closes only the source-level fallback gap; migration updater behavior, linked-worktree/clones, and installed-runtime acceptance remain open.

### Updater migration correction and regression, 2026-12-20

Corrected the preceding plan's claim that no updater migration exists. `tools/update_install.py` passes staged state through `migrate_project_state_on_update` before schema migrations when project identity is present. For pre-manifest checkouts, that explicit update-only path requires a credential-free Git origin, bootstraps the shared manifest with origin-derived UUID, persists the Git-local verification value, and supports a repeat call. Added `test_update_migration_bootstraps_premanifest_project_once_from_origin`; `python -B -m pytest -q tests/test_agent_state_migrations_root.py::test_update_migration_bootstraps_premanifest_project_once_from_origin`: **1 passed**. This only proves the no-legacy-database bootstrap and repeat call. Importing existing Agent State DB contents, snapshot-bound interrupted migration restart/rollback, credentials/unsafe-origin rejection, task-scope migration ordering, clone/worktree identity, and installed updater acceptance remain unverified.

Credential rejection check exposed a concrete gap: `_git_origin_identity` parsed URL host/path while ignoring embedded username/password, then treated credential-bearing HTTPS remotes as usable origins. It now rejects URL userinfo before deriving project identity. Added `test_update_migration_rejects_origin_with_embedded_credentials`, asserting migration fails before creating a project manifest. `python -B -m pytest -q tests/test_agent_state_migrations_root.py`: **6 passed**. `git diff --check -- tools/agent_state_migration.py tests/test_agent_state_migrations_root.py docs/REPO_WIDE_END_TO_END_AUDIT_2026-12-16.md` passed. This closes only URL-userinfo acceptance; broader migration and clone/worktree acceptance remain open.

The focused migration file now also covers an existing SQLite file with no portable project rows: the updater records `status=migrated`, writes its completion marker, and returns `already_migrated` on the second call. Updated run: `python -B -m pytest -q tests/test_agent_state_migrations_root.py`: **7 passed**. This verifies empty-inventory marker idempotence; it still does not prove migration of real Agent State rows or an interrupted write/rollback.

Added an end-to-end updater fixture with a real repository-scoped legacy `agent_memory_records` row. It proves origin-derived project identity, row selection by repository root, publication to `.local-ai-hub/agent-os/memory`, exact value preservation, recorded count, and second-call `already_migrated`. Current focused run: `python -B -m pytest -q tests/test_agent_state_migrations_root.py`: **8 passed**; source/test `git diff --check` passed. This proves one memory record path only. Real task/incident update imports, concurrent/interrupted publication rollback, unsafe-origin matrix, checkout changes, linked worktrees and independent clones remain open.

Expanded credential-bearing origin rejection to URL userinfo, query and fragment fields; those fields cannot contribute credentials or identity ambiguity to an update bootstrap. Parameterized origin regressions pass with the full focused migration file: **10 passed**. Real task/incident imports and interrupted rollback remain open.

Extended the same full updater fixture with a resolved, repository-keyed legacy incident. Current run remains **10 passed** and verifies one real memory record plus one resolved incident are persisted once, exact portable values retained, and second update returns `already_migrated`. Active/live task import and blocked-state behavior, migration interruption/rollback, concurrent writers, clone/worktree identity, and installed updater acceptance remain open. `git diff --check` passes for the changed source and test paths.

Verified the specification requirement for legacy task state and corrected a source gap. Safe inactive tasks previously retained old terminal status, though the V4 task contract requires them to appear as `needs_revalidation` with no attempt/receipt. Canonical project task validation now accepts this explicit projection-only status, and updater migration maps safe scoped history to it. Added integration coverage for one failed historical task, one leased active task, and one unscoped private task: only safe history publishes; runtime lease and unscoped rows stay local; checkpoint `state_data`, attempts and historical receipts do not enter the portable record. Three focused suites pass **24/24** (`test_agent_state_migrations_root.py`, `test_repo_project_tasks.py`, `test_git_first_task_scope_migration.py`); `git diff --check` passes. Interrupted rollback, changed snapshot, multiple clones/worktrees, stale-writer conflict, and installed adapter/runtime acceptance remain open.

Reused the existing dirty installer integration test `test_v8_update_runs_state_migrations_and_rolls_back_in_reverse_order`. Current run: **1 passed**. It injects candidate health failure after project-state, Agent State and embedding migrations; confirms previous release and state schema/data restore, no forward embedding reset remains, and project identity bootstrap persists. This verifies activation-failure rollback after completed migration stages. It does not inject interruption during project batch publication or mutation of the source SQLite snapshot, so those gates remain open.

Closed two more focused updater migration cases. A batch-application fault after memory publication leaves no completion marker; retry recognizes the memory record and publishes the remaining incident. A source SQLite edit after the first batch is detected by the bound snapshot; it also leaves no completion marker, and retry safely imports the new incident state without rewriting the existing memory. Combined migration/task/update regression run: **26 passed** across `tests/test_agent_state_migrations_root.py`, `tests/test_repo_project_tasks.py`, `tests/test_git_first_task_scope_migration.py`, and `tests/test_update_install.py::test_v8_update_runs_state_migrations_and_rolls_back_in_reverse_order`. Targeted `git diff --check` passed. This proves single-process interruption and source-snapshot restart for these bounded records; cross-process interruption, rollback of partial Git publication, independent clone/worktree and stale-writer conflict remain open.

### Correction: source Git remote credentials, 2026-12-20

The earlier claim that update bootstrap must reject a remote URL containing credentials was incorrect. V4 requires the identity key and persisted project identity to be credential-free; it does not require the configured remote itself to omit transport credentials. `_git_origin_identity` already derives identity from normalized host/path and omits userinfo, query and fragment. Restored that behavior after the existing release fixture failed when a clone used credential-bearing origin URLs. `tests/test_agent_state_migration_records.py::test_release_update_bootstraps_missing_identity_for_old_git_checkout` now passes and proves the credential-bearing clone resolves to the same project identity without exposing those URL fields in the derived ID. The focused migration/update group passes **24 tests**. Prior paragraphs in this section claiming URL credential/query/fragment rejection are superseded by this correction.

### Follow-up verification: linked worktree and origin identity, 2026-12-20

Corrected the old-checkout fixture to commit `.gitignore`; a linked worktree must receive the repository's real ignore policy before updater bootstrap. Explicit update migration now succeeds on the manifestless linked worktree while ordinary runtime project identity still fails closed until migration. Independent-clone coverage now gives the second clone an origin with userinfo, query and fragment; both derive the same project identity. The bounded migration, project-task, stale-writer and update-boundary suite passes **70/70**. Clone/worktree, parallel-bootstrap and authenticated-origin cases pass **4/4** separately; the release updater boundary selection passes **3/3**. `git diff --check` passes. These are current-worktree tests, not installed-package or deployed-runtime proof; installed upgrade, cross-process partial Git publication recovery and full business-intelligence acceptance remain open.

Additional scoped journeys pass on the same worktree: `tests/test_project_identity.py` plus `tests/test_e2e_git_first_agent_os.py` **22/22**; HTTP memory identity, project-task scope and selected HTTP/MCP state transport tests **34 passed, 1 skipped** (Windows directory symlinks unavailable); `tests/test_agent_state_e2e.py` **5/5**. This expands source-level transport and Agent State coverage. Candidate-wide review/security/release evidence, installed UI/update acceptance, and the gated live business-logic refresh remain open.

Business Logic source-level workflow coverage is now current: `test_repo_knowledge_business_generation.py`, `test_business_logic_refresh.py`, `test_pr9_business_acceptance_http.py`, and `test_business_logic_acceptance.py` pass **33/33**; query projection, record paging, and evaluation pass **50/50**. This proves bounded generation/refresh retry and HTTP/query projections under fixtures, not a successful live scan of the active repository.

Current root-wide `security_audit` is incomplete: 1,671 files scanned, 448 skipped, one source-size error, 0 high findings, and 15 medium findings classified as untriaged and test-only in the returned sample. No release-blocking finding was reported, but this is not a clean security result. Candidate checks also require an unchanged Git-visible tree; the current master checkout has 983 modified paths and 336 untracked entries. Preserve those changes and keep candidate-wide security/release and installed acceptance open.

Corrected the candidate-check interpretation: the wrapper accepts a dirty worktree and fingerprints its Git-index plus physical-visible content before and after each check. Two batches passed all five named categories (`migration`, `knowledge`, `execution`, `qualification`, `laya`) with zero changed paths and matching before/after identity. The batch fingerprint was `d12b12441e1c8525ecf9fdd8439282c165e3d46e430883fc8b455d119ace8042` at that snapshot. The root-wide security scan remains incomplete; these focused checks do not replace security, hosted CI, installed-update or live business acceptance.

Manually triaged all 15 returned medium findings. Every finding has `is_test=true` and points to test harnesses in `tests/test_antigravity_setup.py`, `tests/test_ast_auto_merge.py`, `tests/test_auto_fix_repair_loop.py`, `tests/test_cloud_model_accelerators.py`, `tests/test_code_completion_result_format.py`, `tests/test_daemon_lifecycle_hardening.py`, `tests/test_doctor_support.py`, or `tests/test_generate_mocks_and_multi_lang.py`. Their shell/`exec` calls exercise controlled hook commands, fixed generated snippets, sandbox-command construction, or selected pure AST helpers inside tests; review found no production call site in these findings. Triage these as intentional test-only execution, not product vulnerabilities. Do not mark the root-wide scan clean: it still skipped 447 files, hit its findings limit, and reported `docs/API_COVERAGE.json` over the inventory size bound.

Scoped security scans of `src/local_ai_hub` (626 files), `tools` (187 scanned, 9 skipped), and `desktop/src` (118 files) each reported zero findings and `scan_complete=true`. Release validation on the same candidate passed all nine checks with `--allow-installed --post-test --bind-candidate`, including version, defaults, manifest, constraints, docs, workspace and tracked-file hygiene. The default release mode rejected local runtime, generated and ownership payloads present in this installed/test checkout; that is a separate clean-packaging condition and remains open for a pristine release tree.

Fixed two false failures in the live release smoke. The transcription probe now recognizes the current `whisper-bounded-v2` engine and accepts a successful empty transcript for silence; it still rejects the retired `whisper_cli` identity. The asynchronous-job probe now verifies terminal completion, successful result, available model route, and non-empty response without requiring nondeterministic model wording. `tests/test_release_check_live_smoke.py` passes **24/24**. Candidate-bound `python -B tools/release_check.py --json --bind-candidate --allow-installed --post-test --live-smoke` passes with candidate fingerprint `5c167055a9ddac6f75a328f0cddcad84e1bfff18d7789c65e2c7f9fe56e5cdea`, unchanged through checks. The runtime response proved the current transcript and async path; it did not verify generated text quality. One live status response included `background_gpu: probe_timeout` while top-level Hub status stayed healthy; this remains a transient runtime diagnostic, not a clean dependency-health result. Broader V4 security, installed update/UI, default clean-tree packaging, gated business refresh, and master integration remain open.

After this ledger update, the current tree passed all nine static release checks with `--bind-candidate --allow-installed --post-test`; its unchanged candidate fingerprint is `b6502969a06a0bf253aeb657a30cd1f5cfe7da5383c02fb11cb5358d40283c38`. The prior live-smoke fingerprint differs because the audit ledger changed afterward; implementation and focused tests did not change between those checks.

After the final Agent OS plan checkpoint, the current tree again passed all nine static release checks with an unchanged fingerprint: `8de1a78dffa2e2b39909937bd36ca453fc5edba7b7e6be211bbded3bca4a3dc2`. This is the latest static candidate receipt; the live smoke receipt remains the earlier `5c167055...` snapshot with the same tested implementation and tests.

Re-ran root security with the supported maximum finding limit (`200`): the run no longer stopped at the finding cap, but still stopped at `time_or_byte_budget` after 1,671 files, with 448 skipped, one oversized source error (`tests/test_http_post_route_registry_t18.py`), and oversized inventory entry `docs/API_COVERAGE.json`; root-wide completion is still not proven. A separate complete `tests` scope scan covered 2,103 files and returned 26 medium findings, all `is_test=true`, zero high and zero release-blocking. Reviewed the 11 findings beyond the earlier sample: test-owned fixed command shims or AST/fixture snippets used to exercise tests, not production execution paths. They remain `untriaged` in scanner output, so this is manual context, not a clean security verdict. Current complete clean scoped scans: `src` 626 files, `tools` 187 scanned/9 skipped, `desktop` 119/1, `plugins` 48/59, `browser_bridge` 5/3, `windows-installer` 3, `.github` 8/1, `.agents` 1, `benchmarks` 4/1, and `scratch` 7. `docs` remains incomplete: 88 scanned, 252 skipped, with `API_COVERAGE.json` marked oversized; a targeted secret scan of that one-line report also stopped at `line_exceeds_scan_limit` with zero leaks reported but no complete verdict. Existing dirty `docs/API_COVERAGE.json`, `docs/API_COVERAGE.md`, `tools/surface_inventory.py`, and security-audit source/test edits were preserved. Do not mark the overall security gate complete.

Verified the API inventory report contract: `docs/API_COVERAGE.md` says full contracts live in `docs/API_COVERAGE.json` and documents `python -B tools/surface_inventory.py --check --task-id task_audits`; that command passed with 669 coverage rows and no drift. The JSON is tracked, generated, 4,095,171 bytes, and minified to one line. This conflicts with the repository hygiene rule that generated reports stay outside Git, while deleting it would break the current documented full-contract link. The existing generator, markdown and JSON all have unrelated dirty edits; Agent OS `task_audits` is still `planned`. Preserve those edits and keep the generated-report storage/reproducibility decision open alongside the incomplete docs security scan.

### 2026-12-20 — API coverage report storage and owner-task semantics

Closed the generated-report storage conflict in the current dirty checkout. `tools/surface_inventory.py` now writes both reports under ignored `build/api-coverage/`; `docs/API_COVERAGE.md` contains the maintained generation/check instructions, and the generated 4 MB JSON was removed from `docs/`. Regenerated the local Markdown and JSON report, then `python -B tools/surface_inventory.py --check --task-id task_audits` passed with **669 rows**, both reports matching, and no inventory drift. `.gitignore` explicitly ignores the report directory. Existing source and tests now permit a missing local generated report while still detecting an incomplete one-file report.

Corrected per-operation `owner_task` generation so the report-level `task_id` no longer becomes a false owner for operations without a task mapping. The suite now distinguishes report provenance from operation ownership. `python -B -m pytest -q tests/test_surface_inventory.py tests/unit/test_surface_inventory_coverage_artifacts.py` passed **737 tests** in 250.94s; `git diff --check` found no whitespace errors (Git emitted repository-wide LF/CRLF conversion warnings). The security tool does not accept a path-scoped `security_audit` request, so no post-change docs-only security receipt was produced; its latest docs result predates this removal. Root security still has the oversized test source gap and is not complete. This closes only the API coverage artifact storage/consistency slice; `task_audits`, broad security triage, installed update/UI, full E2E and final master integration remain open.

### Security scan partition follow-up, 2026-12-20

Ran the supported `security_audit` action with each subdirectory as its root after the API report move. `docs` is complete and clean (88 scanned, 252 skipped); `tests` is complete (2,104 scanned, 3 skipped) with 26 medium findings, all `is_test=true`, zero high and zero release-blocking; `tools` is complete and clean (187 scanned, 9 skipped). This supersedes the earlier stale docs result that included the tracked oversized JSON. The root-wide run remains incomplete at `time_or_byte_budget` after 1,671 scanned / 448 skipped, with 15 medium test-only findings, zero high and zero release blockers; the current reported aggregate-bound error points to `tests/test_http_post_repository_analysis_baseline.py`. A direct file-root scan is unsupported (`root must be a directory`), so no single-file verdict was obtained. No scan cap was raised. Partition receipts reduce uncertainty but do not establish a complete root-wide verdict; security remains an open gate.


### Current static release candidate, 2026-12-20

`python -B tools/release_check.py --json --bind-candidate --allow-installed --post-test` passed **9/9** checks on HEAD `8649e5b73ab141836330957a65d64410159c2baa`, candidate SHA-256 `4c0310681185a0f733947787eb3319e312a7b1d37e11d203c45fcb566fea4122`. It verified Python toolchain, version/defaults/manifest/constraints, public docs, workspace and tracked-file hygiene, and release doc version. This is current candidate-bound static validation in installed/test mode; it does not prove a clean-package install, updater execution, desktop UI flow, or live inference behavior. Subsequent ledger and plan edits change the candidate identity, so this receipt must not be reused as proof for later trees.

### Updater and installation recovery tests, 2026-12-20

The focused updater/recovery slice passed: `python -B -m pytest -q tests/test_auto_update.py tests/test_installer_recovery.py tests/unit/test_update_transaction_recovery.py tests/test_desktop_updates.py` — **98 passed**. It covers managed update preconditions, installer transaction rollback/recovery, update reports, and desktop/release update boundaries. This does not execute an upgrade against the user's installed Hub and does not prove cross-process publication recovery in a live install. Those cutover requirements remain open.

### Clone publication and live Hub readiness checkpoint, 2026-12-20

Current checkout E2E slice: `tests/test_e2e_git_first_agent_os.py::test_e2e_ups_13_offline_clones_publish_and_later_detect_competing_attempts` plus `tests/test_repo_plan_e2e.py` passed **2/2**. This verifies the test-defined offline clone/worktree publication and competing-attempt behavior, not an installed Hub update. One current `local_ai_status` read returned Hub `8.2.1`, online, Ollama online, high profile, nominal VRAM, and no active model. The status has no installed target/path and is not an update/rollback receipt. Installed upgrade and desktop UI validation remain open.

### Offline clone and repo-plan E2E, 2026-12-20

The complete relevant test files passed: `python -B -m pytest -q tests/test_e2e_git_first_agent_os.py tests/test_repo_plan_e2e.py` — **5 passed**. This supersedes the earlier selected 2-test result and covers the current checkout's offline clone/worktree publication and competing-attempt scenarios. `python -B tools/update_install.py --help` confirms the updater requires an installation root, verified wheel and digest, revision, target/previous versions, and report path. No previous release install was available in a disposable staging root during this checkpoint, so no actual upgrade was attempted; the user's live installation remains untouched. Installed upgrade and desktop UI validation are still open.

### Installed-update and desktop UI gate, 2026-12-20

The installed-update path intentionally rejects the current source checkout: `tools/setup.py::verify_source_revision` requires the requested HEAD SHA to match and `git status --porcelain=v1 --untracked-files=all` to be empty. The current master checkout is dirty (the Hub repo-state receipt reports 5,235 changed paths), so no update command was run against the active installation. The public GitHub Releases page currently exposes v5.1.4 as latest while this local Hub reports 8.2.1; a v5.1.4 installer would not be a version-matched prior-release fixture for the current 8.2.1 update path. [Official releases](https://github.com/Harfusha/local-ai-hub/releases)

Computer Use found one running Local AI Hub desktop window at 8.2.1, but screenshot capture failed twice with `IGraphicsCaptureItemInterop.CreateForMonitor failed: Could not capture the given monitor. (0x80070057)`. No UI input or update action was sent. Desktop UI visual acceptance remains unverified; the 98 updater/recovery tests and 5 clone/repo-plan E2E tests remain source/test evidence only.

### Business source diagnostics and additional security partitions, 2026-12-20

Business source publication now separates `source_unavailable`, `source_changed`, `source_read_error`, and `writer_unavailable`. Only source read errors and guarded writer failures retry; missing sources and digest changes stop at the current checkpoint. Focused business source, scan projection, and refresh tests passed **33/33**. This improves the next live diagnosis; it does not prove the active root publishes business knowledge. The plan still reports 0 generated pages, 14 failed pages, 69 processed files, 9 stale records, and Code Index 198/3,635. No index poll or live refresh was started.

Additional scoped security receipts: `generated` completed clean (11 scanned, 3 skipped); `.opencode-runtime-e2e-9247c4f47e3549eaa58684d9ee963b40` completed clean (1 scanned). `experiments` and `data` returned `scan_complete=false`, `no_files_scanned`; Git tracks only `experiments/cython_simhash_votes.pyx` and `data/.gitkeep` there. The Cython source was inspected through bounded artifact slices (23 lines, SHA-256 `aff945024a4e09683e5c2c84e557db7146b188667f93e0841230fbcefec2031b`), but manual inspection is not a scanner receipt. Root security remains incomplete.

The supported plan task update did not apply: `plan_task_edit` returned terminal HTTP 400 because top-level `task_id` was missing. A fresh board read confirms `task_v4_business` remains `in_progress` at plan revision `568786a67700989812d0be0af1cc456c504fb4e6fbb297dfecc9df914e24b6b8`. Plan storage was not edited directly.

### Security partition continuation, 2026-12-20

Fresh scoped security results after the source and audit-ledger edits: `src` complete and clean (626 scanned, 5 skipped); `docs` complete and clean (88 scanned, 252 skipped); `tests` complete (2,104 scanned, 3 skipped) with 26 medium test-only findings, zero high and zero release-blocking. The scanner still labels those 26 `untriaged`; no clean-tests claim is made. `generated` completed clean (11/3 skipped), `.opencode-runtime-e2e-9247c4f47e3549eaa58684d9ee963b40` clean (1), `.local-ai-hub/agent-os` clean (90), and `.local-ai-hub/knowledge` clean (3,926).

`.local-ai-hub` as a whole remains incomplete: 5,848 scanned, two skipped, oversized intent source error and `time_or_byte_budget`. Partitioning `.local-ai-hub/local` also stopped incomplete after 2,073 scanned because its 7,999 intent JSON files exceed scanner file/aggregate bounds; no cap was raised. `experiments` (one tracked `.pyx`) and `data` (one tracked `.gitkeep`) returned `no_files_scanned`; the Cython source was inspected separately but lacks a scanner receipt. Root-wide security is still not proven.

One fresh Hub readiness result reports version 8.2.1 online, Ollama online, `active_model=null`, and `gpu_admission_state=background_lease`. No model was started and no live business refresh was issued. The business plan still reports Code Index 198/3,635; runtime business generation remains unverified.

### Business failure diagnosis reaches desktop knowledge view, 2026-12-20

The business source failure code was present in the projected draft but the knowledge view displayed only a generic refresh warning. The desktop knowledge view now renders separate Czech and English explanations for `source_unavailable`, `source_changed`, `source_read_error`, and `writer_unavailable`; the specified projects view files were not edited. `business_source_failure_codes_render_specific_messages_in_both_locales` and the existing candidate-label UI test each passed; the API projection test confirmed `last_failure_code` reaches the wire payload. These are fixture-level receipts, not live desktop acceptance.

Post-change scoped security scans: `src` clean, complete (626 scanned, 5 skipped); `desktop` clean, complete (119 scanned, 1 skipped); `tests` complete (2,104 scanned, 3 skipped) with 26 medium test-only findings still labeled `untriaged`, zero high and zero release-blocking. The root-wide and `.local-ai-hub/local` scans remain incomplete as recorded above.

### Business diagnostics survive bounded response projection, 2026-12-20

Follow-up found a second end-to-end gap: `_limit_business_logic_draft` stripped `last_failure_code` when reducing metadata to fit a large project response. The reduced projection now retains only the existing safe failure-code allowlist, so the desktop knowledge view can still show the specific cause. The full `tests/test_business_logic_query_projection.py` file passed **43/43**. Fresh `src` security scan completed clean (626/5 skipped); `tests` completed 2,104/3 skipped with the same 26 medium test-only findings, zero high and zero release blockers. This is projection/UI fixture evidence; installed desktop and live project generation remain unverified.

Follow-up acceptance run after the response-projection change: `python -B -m pytest -n 0 -q tests/test_repo_knowledge_business_generation.py tests/test_business_logic_refresh.py tests/test_pr9_business_acceptance_http.py tests/test_business_logic_acceptance.py` passed **34/34**. The complete query-projection file passed **43/43**, the focused Rust knowledge-view tests passed **2/2**, and the bounded API failure-code wire test passed. Current Hub readiness has since changed to `active_model=qwen2.5-coder:3b`, `gpu_admission_state=available`; plan still reports Code Index 198/3,635. No live refresh was issued while that planned gate remains closed.

### Full desktop suite and timestamp-boundary regression, 2026-12-20

The first full `cargo test --manifest-path desktop/Cargo.toml --locked` run found one unrelated home request row test failure: the fixture required exact `Just now`, but a full-suite delay could cross the one-second boundary. The isolated test passed, confirming the timing race. Its assertion now accepts valid relative-time forms while still checking row alignment. The repeated full suite passed **1,290**, failed **0**, ignored **11** in 105.21s. This validates desktop source behavior, not the installed UI session or live Hub business generation.

### PR #9 merge state and master ancestry, 2026-12-20

The current GitHub record for [PR #9](https://github.com/Harfusha/local-ai-hub/pull/9) reports `closed` and `merged`, with merge commit `723238125f90aed2a9bd535acf07d72b428fed81`. Local `master` HEAD is `8649e5b73ab141836330957a65d64410159c2baa`; `git merge-base --is-ancestor 723238125f90aed2a9bd535acf07d72b428fed81 HEAD` succeeded. This proves PR #9 merge integration into the current local history. The PR body still describes its V4 implementation as incomplete and explicitly lists remaining acceptance gaps; merge does not close V4, security, installed update, live generation or UI gates.

### Models runtime metric availability follow-up, 2026-12-20

Updated the Models overview metric projection to treat snapshot warming/unknown state, disabled, failed, or degraded scheduler/observability components, and matching disabled, failed, or degraded dependencies as unavailable (`Not reported`, shown as `—`), consistent with Home's distinction between unknown and a measured zero. The scheduler `pending_jobs_total` metric now falls back to `queued` when the primary field is absent, null, or non-numeric while preserving an explicit numeric zero. Added focused regression cases for these states in the existing Models test module. `rustfmt --edition 2024 --emit stdout desktop/src/views/models.rs` passed after fixing the reported missing semicolon. Per the concurrent-owner instruction, no native build or test was run; the change remains unverified by execution and needs the next coordinated desktop validation slot.

The root `security_audit` was rerun once. It found 15 medium findings and no high-severity or release-blocking findings, but stopped at the time/byte budget after 1,670 scanned and 448 skipped files (`scan_complete=false`). The detailed bounded result exposed test-only shell/exec patterns; it does not close the root audit. The action accepts only the project root and finding limit, so no path-scoped rescan was available through that route.

An initial `plan_task_edit` attempt to record this integration did not apply because `task_id` was incorrectly included inside `task_data`. A corrected supported edit then recorded the pending Models metric validation and preserved `task_v4_master` as `in_progress`; a subsequent board read showed a changed plan revision. Plan storage was not edited directly.

### Business source digest contract regression, 2026-12-20

The focused source-process and business-publication regression run exposed one stale test expectation: a source digest mismatch is now reported as `source_changed`, not the former generic `unavailable`. Updated the test to match the allowlisted diagnostic contract. Re-run: `python -m pytest -q -n 0 tests/test_source_business_sequences.py tests/test_repo_knowledge_discovery.py` — **62 passed**. This verifies the source-bound fixture path only; the live registered-project refresh remains gated by active code indexing and is not claimed complete.

### Security inventory budget WIP validation, 2026-12-20

The current dirty scanner implementation already uses a 60-second wall-clock budget, 64 MiB total scan bound, and 8 MiB per-file bound; these pre-existing edits were preserved. Its focused coverage/API contract suites passed: `python -m pytest -q -n 0 tests/unit/test_security_inventory_coverage.py tests/unit/test_mcp_security_audit_limit.py` — **38 passed**. The latest root scan still stopped incomplete at 1,670 scanned/448 skipped, so focused unit coverage does not close whole-root security acceptance.

### Business record history continuation, 2026-12-20

The current dirty checkout contains bounded Git history for one canonical knowledge record and projects validated record-change summaries without exposing historical file contents or commit messages. Focused integration selection passed: `python -m pytest -q -n 0 tests/test_knowledge_history_renames.py tests/test_repo_knowledge.py -k history` — **6 passed, 60 deselected**. The wider `python -m pytest -q -n 0 tests/test_repo_knowledge.py` run then passed **65/65**. This supports record-level history and rename handling only; complete graph/history remains open. `src/local_ai_hub/knowledge_history.py` is untracked and was preserved without edits, so this evidence is for the current working tree, not a published candidate.

Default-HEAD history now also loads when a knowledge record was deleted from the current catalog. Before the fix, the query returned no `record_history` despite two commits in local Git; a new regression reproduces that case. The updated `python -m pytest -q -n 0 tests/test_repo_knowledge.py` suite passed **66/66**. This closes deleted-record lookup for the exact record history query, not complete graph-wide history.

### Models runtime metric targeted validation, 2026-12-20

Correction to the earlier pre-validation note: after confirming there was no active Cargo/Rust process, the targeted desktop command `cargo test --manifest-path desktop/Cargo.toml --locked model_overview_metrics_preserve_unknown_and_real_zero` passed **1/1**. The full desktop suite and installed UI still need coordinated candidate acceptance.
### Business source scan version and extraction regression, 2026-12-20

Markdown extraction now separates adjacent complete modal statements while preserving wrapped statements. Bumped the business source scan version to 34 so existing project cards requeue the scan on their normal processing path. A SQLite-backed regression verifies the old scan is reset to pending. The focused scan, document and curated source-quality tests passed (14). The curated matrix remains developer-authored and does not establish independent semantic precision or installed acceptance.

### Business scan and candidate validation follow-up, 2026-12-20

The preprocessing, document extraction, source-quality, discovery and record-page suites passed 217/217. The combined knowledge/migration candidate check reported both checks passed, but rejected candidate binding because seven paths changed concurrently. The before/after hashes were `09ee0f7bb83ca4543a8a21abd7598819ae51b53678cc77953531304940cacc21` and `527c6c617e1113109964f5df70e415460a59df9f1ba6334e06eda65f9e328bd1`. This run is not acceptance for either candidate. Recheck after concurrent writers finish.

### Watched project scan upgrade scheduling, 2026-12-20

The preceding version bump alone did not wake completed watched projects. The scheduler now checks old scan versions in bounded batches and queues only projects authorized for shared knowledge publication. Denied checks are briefly cached. Periodic inventory also checks the version. SQLite tests cover watched scheduling, denied authorization, and unchanged inventory. The preprocessing, document and source-quality suites passed 197/197. The earlier candidate run predates this scheduling fix.

The same scheduling path also retries a current-version scan marked `authorization_unavailable` once authorization returns. Both version and authorization recovery cases passed the four focused SQLite tests.

A 33-project SQLite regression additionally verifies that the bounded scheduler advances past a full unauthorized batch to the next authorized project. All five focused recovery cases passed.

### Metadata-only worktree inventory guard, 2026-12-20

Inventory now defers Serena-only Codex worktree folders without indexing them or removing their registrations. Restored folders resume inventory on the next attempt; genuinely empty new folders still proceed. A filesystem/SQLite regression passed for all three cases. No live registration, service or installation was changed. The local-model review could not start because GPU capacity was unknown, so independent review remains open.

The preprocessing enrichment and status-scaling suites passed 203/203 after the guard. This is source-level validation of the checkout, with no installed-runtime receipt.

An expanded scheduler-path regression exposed that successful steps clear `retry_after`. The guard now returns a deferred result so the retry deadline survives. The focused test exercises the actual step runner, verifies the retry fence, and resumes after restoring the folder.

### Split Markdown draft projection, 2026-12-20

Business queries now omit an unchanged generated Markdown rule only when its exact statement and source span are fully reproduced by smaller current generated rules. The original remains accessible through record history and graph. Partial catalogs, incomplete replacement, edited or reviewed records, and referenced records retain the original. The discovery, record-page, knowledge and query-projection suites passed 131/131. Independent semantic review remains open.

### Updater recovery after process termination, 2026-12-20

The update-only migration reserves a local recovery description before publishing each batch. After a process exit, the updater resumes the exact journaled batch or acknowledges its completed publication, bound to the same project, checkout, root inventory and source snapshot. The initial subprocess tests covered termination after the first record and after journal completion, plus changed-snapshot refusal. The focused migration, batch and updater rollback selection passed 21/21. No installed Hub was upgraded.

Changed-snapshot recovery now withdraws only exact, newly created agent-state records while the batch reader fence is pending. Original bytes and the intent remain in the local journal. A process interruption during withdrawal can be resumed. Foreign edits and already-visible completed batches require review and remain fenced where applicable. Previously completed batches are not automatically withdrawn. The migration and storage suites passed 41 with one Windows symlink-privilege skip, and eight focused knowledge-batch tests passed. The subprocess cases cover interruption during withdrawal and preservation of foreign edits.

### Previously published migration records, 2026-12-20

The updater now keeps a local ledger of its completed batches and checks their records against the current source inventory before cutover. A removed or changed source record prevents completion when its previously published record no longer matches. Visible records are preserved for review. Automatic reconciliation of those records remains open. Batches published before this ledger existed cannot be reconstructed from the ledger alone. All 16 migration tests passed, including interruption, source-change, source-deletion and source-modification regressions. Installed upgrade acceptance remains unverified.

Migration conflicts now identify a bounded sample of affected record IDs without including their contents. Ledger reads reject oversized or malformed entries. The expanded migration suite passed 19/19.

### Business logic source catalog bounds, 2026-12-20

Source-page catalog revisions are now hashed in batches using the same canonical representation, without retaining every indexed path in memory. The scan has a one-second deadline and reports `catalog_scan_budget_exceeded` when the Python scan exceeds it. Revision checks still scan the catalog on each page. The focused preprocessing and business-query suites passed 232/232, including canonical Unicode, mutation and deadline checks. Local model review could not run because GPU capacity was unknown. This does not establish complete semantic extraction across projects or installed-runtime acceptance.

### Consolidated business-logic report, 2026-12-20

The read-only Markdown exporter streams current cached project drafts and
labeled source observations, with source locations, observed process flows and
coverage counts. It excludes stale citations and publishes a new output file
without replacing an existing one. See [the business logic guide](BUSINESS_LOGIC.md).
The export and business-query suites passed 48/48. Local model review was
unavailable because GPU capacity was unknown. The report remains a draft and
does not establish complete semantic coverage or installed-runtime acceptance.

The export now also has subprocess coverage for multiple files, invalid cached
drafts, read-only index access, existing output and failed publication.
All eight export tests passed. The MCP routing suite passed 151/151.
The focused dynamic-description check had an unchanged scoped candidate
`c692c6f03c31f4aa1d9c53bf81b608c0cd81f85a65f6d7c9c860a8b61be2b1c0`.
The scope includes `http_route_registry.py`, `tools/http_route_coverage.py`,
`tests/test_mcp_agent_routing.py`, the business export module and its CLI test.
It does not prove every dynamic registration or installed host contract.

### HTTP POST route selection, 2026-12-20

The immutable POST registry now builds a path-to-ordered-route-ID index once
at import. Tests compare every registered path with the previous ordered scan,
including overlapping rules and non-POST requests. The focused registry and
documentation suites passed 99/99. A local microbenchmark on the same 19,300
selections measured median 0.1000 s for the scan and 0.0022 s for the index.
This measures selection only, without HTTP transport or handler execution.
Independent model review remains unavailable because GPU capacity is unknown.

### Laya evaluation category coverage, 2026-12-20

Predeclared Laya policies can now name required decision categories. Missing
categories prevent threshold passage and are reported explicitly. Policies
without declared categories report observed-only scope. Additional observed
categories remain subject to assessment. This does not authorize promotion.
The policy and candidate suites passed 120/120 with unchanged scoped source
identity `1c90a13487a6524fc6b062fa9c6b7bd05cb441ecf18ef02807c5421f9f48899d`.
The scope covers the policy, candidate and decision modules and their two
test files. Independent labels, natural paired data and runtime qualification
remain unverified.

Promotion review readiness now distinguishes threshold success from verified
execution and declared category scope. No result authorizes promotion.
Evaluation rejects persisted snapshots with missing assignments, including
manifests claiming zero candidates. Preparation never persists empty snapshots.
The expanded suites passed 122/122 with unchanged scoped identity
`5a1066a406293e0048108db69e6c60830b8941ff46ae3642d836e6fa3498057e`.

### Release snapshot diagnostics, 2026-12-20

The strict release-status check is now named in machine-readable reports.
Snapshot verification reports blocking stages and preserves errors that lack
a corresponding check. A disposable snapshot of candidate
`3f638030ec7cf2de952c619161566114bf0d212f5d18a3552c042a46b1ceef9f`
was unchanged during verification. Its sole strict blocker was
`RELEASE.json` still marked `release-candidate`. The status was not changed.
An isolated rollback and diagnostics run passed nine tests, with one Windows
symlink-privilege skip, on a different unchanged candidate
`8104e40d5df1be5af71b71d144735f8d0645582b50032ad26551f8a92c4b7463`.
The audit update changes the checkout again. These runs do not establish
installed upgrade/rollback or hosted release acceptance.

### Metadata-only worktree status, 2026-12-20

The source projection marks a Codex worktree folder containing only a
`.serena` directory as stale with zero progress. A newly registered empty
project retains its normal queued state. This is a read-only projection and
does not remove registrations or change the running installation.
`tests/unit/test_preprocess_metadata_alias_status.py` passed 5/5, including
the SQLite-backed status projection with a real folder, an empty new folder,
and a metadata-only alias. Index counts are stubbed in that projection test.
The installed endpoint has not been revalidated with this source candidate.

### Cucumber scenario source links, 2026-12-20

The bounded source linker now recognizes direct top-level JavaScript and
TypeScript calls to named `@cucumber/cucumber` imports. It handles literal
expressions and a limited set of built-in parameters. It uses the existing
isolated syntax parser and checks indexed content digests. Dynamic expressions,
custom parameters, regular expressions and runtime execution remain outside
the supported scope.

The bounded catalog selector also supports these extensions and has a
SQLite-backed regression test. The preprocessing storage caller now uses it.
An HTTP projection test follows a current feature to its TypeScript step.

The scenario, Cucumber and metadata-alias suites passed 24/24 with unchanged
scoped identity `c75e7a348298d5f74e7695f6ee1f4f47a146f96a15ea0128bbe15f6d926b80ca`.
The identity covers the four affected source files and three test files.
No live installation was changed.

### Generated business draft coverage, 2026-12-20

Generated drafts now retain uncited, currently verified source rule and process observations
as marked source candidates. Existing claims remain intact. Evidence already
used by a claim of the same kind and duplicate statements are excluded.
Freshness failures still remove unsupported claims. Partially stale drafts
retain only candidates backed by the remaining current sources, even when all
generated claims became stale. The HTTP draft pages
retain the candidates' citations and support navigation to the next page.

The business-generation, export and new coverage suites passed 30/30 with unchanged
scoped identity `ce03c670e6b6041f2421a5be85a6bc58787efd5fa008afd436ec86a8835161b2`.
The scope covers the projection, HTTP route, source-slice and export modules
and their three test files. This is source and HTTP projection evidence, without model
generation or installed-runtime acceptance. Semantic completeness remains open.

### F2 disposable installed migration check, 2026-12-20

`python -B tools/knowledge_wheel_check.py --migration` passed 96 tests
against the disposable installed wheel, loaded 469 installed modules and
checked all five console wrappers. Wheel SHA-256
`1c8adfa8fe35a4ac87806a3f4cad2d1df0ea236af7f8881ca5643d7c343388b3`.
The wrapper reported zero changed paths and identical before/after candidate
`6b7e08c5a76851cc6f4e698404dd613557c8a731e42a0632be33107cf2404502`.
This audit update changes the checkout after that run. Installed service
upgrade, restart and rollback, and independent authenticated-user acceptance
remain unverified. No running installation was changed.

The multi-clone scenario now restores the second clone's private projection,
checks the retained failed state and the first clone's isolation, and reopens
the restored state in a fresh process. The subsequent wheel run passed all 96
tests, including that scenario, and checked all five wrappers. Its wheel was
`500fc1a5dce24b136d73bb3d87b2411434c766b10516a47940bbc3979269532b`.
The wrapper rejected whole-checkout acceptance because four files changed
during the run, including code-index and preprocessing files. Before and after
identities were `22a1edc1d8209cd2ded05b851974a74143bb7bdcd36005b9ef5df996ee0748a8`
and `41fef4a7a63e501c3719804844fe4dd2149940e0cedf9d31015498f3ea36d85d`.
The 24 focused scenario and business coverage tests passed afterward.

The combined multi-clone recovery, scenario and business coverage checks passed
30/30 on unchanged scoped identity
`ebb01775599a646ce76836185e6d41bfb0723e51bfaa6e34b944bf3304de3e44`.
This identity covers the twelve source and test paths used by the scoped
check. Whole-checkout acceptance for the expanded wheel remains open.

**Independent state migration follow-up.** The installed-wheel migration suite
now includes the state migration registry and recovery tests. A new scenario
migrates two independent version-6 states, restores one from its verified
backup, reopens both in fresh processes and migrates the restored state again.
It checks database integrity and preserves each node's distinct data.
The first staged run exposed a missing test helper; the staging inputs were
corrected. The next wheel `1168f91e805f38b71d022b46dc81101639fd7be964b40d336d0af3f486048bb2`
passed 212 tests and five console smokes. Whole-checkout acceptance failed
because 13 unrelated test paths changed during verification. The wrapper's
before/after identities were `3c38d6191ab212746ffab141d86b85a38d1375d04310a5c84c503c74724070b8`
and `3b328438c134ee38b1e078dfd201fb6cb28f711fa9279bedd2bd146f739db421`.
Installed service upgrade and independent authenticated-user acceptance remain
unverified.

### F1 source claim pagination, 2026-12-20

Source pages now expose claim continuation instead of silently limiting each
file to the first claims. The cursor binds the source catalog and draft
revisions. Changed revisions require a restart. MCP response reduction keeps
the source cursor and the citations for retained claims.

The focused business, knowledge-query and response-budget regressions passed
56 tests with unchanged scoped source/test identity
`ffe666f0d04d7105d003523f8adf930b149c1e495a1ec65578af0a5fa9c0355b`.
This checks source projection and cursor behavior. Live model generation and
independent semantic acceptance remain unverified.

The native Knowledge view now explains a changed source draft and offers a
restart at the same source. The desktop Knowledge suite passed 68 tests with
one ignored bridge test. Scoped source/test identity remained
`8c0d4509a8f545fde14e9f95e6c3692625a264880137b622ac5de527e2ba1b61`.
The bilingual restart test covers both locales. Installed UI acceptance remains open.

Search matches now open their exact source page using the catalog revision.
The source position and revision are calculated in the same bounded catalog
snapshot. If that scan exceeds its budget, search remains available and the
desktop offers source browsing. Tests cover Unicode paths, stale sources,
navigation and the unavailable-catalog fallback.

The focused Python suite passed 13 tests and the desktop Knowledge suite
passed 69 tests with one ignored bridge test. The four scoped source/test files
were unchanged throughout verification, with identity
`1964a090c3b4875588a687276c13f82954176b11f8bae87de66ae0cded15bfc1`.
Installed UI and live semantic generation remain unverified.

Search now continues past the 64-candidate scan window, including windows
containing only stale candidates. Continuations bind the indexed draft contents
and reject changed results. A bounded revision scan can still be unavailable;
the UI then offers source browsing. Focused Python checks passed 14 tests and
desktop Knowledge passed 70 with one ignored bridge test. The seven scoped
source/test files were unchanged during verification at
`414698a4021ee28c5d4af6acbfcd875c1edc8f3eb1736c1fa1f2767dec4f6338`.
Large-catalog continuation performance and installed acceptance remain unverified.

Business-search cursors now read a transactionally maintained revision instead
of hashing every matching draft. Changes to drafts, terms, file references and
referenced cards invalidate the cursor. The update-only state 23→24 migration
installs the revision schema and triggers. Runtime startup verifies their SQL
and the reverse card index before using them.

An in-memory synthetic catalog with 100,000 file references measured 44 ms
for revision-schema installation, 9.43 ms for 1,000 revision reads and 427 ms
for one full source-catalog scan on this machine. This is a helper benchmark.
Disk-backed search latency, large real projects and installed upgrade acceptance
remain unverified.

The disposable installed-wheel migration check passed 213 tests and all five
console wrappers. Wheel SHA-256
`9ce00b439dc007c8b7ff67d4972d7f1958a6303eb88539fc0dd13baebbc1dde5`.
Its candidate identity remained `86e95c3c78743fa6f1e05ab785b2801e18e31d0a65a561e611cbeaf8a79e1497`.
Focused tests also cover cursor invalidation, rollback, schema tampering and
preservation of existing drafts during migration. The installed operator service
was not upgraded.

Installer follow-up corrected migration of an older preprocessing database
without a file-reference table. A new updater integration test exercises both
successful activation and restoration after candidate startup failure, using
real state migration and mocked service management. The combined installer,
recovery and state suites passed 244 tests on unchanged scoped identity
`eff1c2f969dfd3261eeb96a990076f72f2e2fbb722d80d0d02df88feb50342a8`.
The wheel result above predates this migration follow-up. An operator's actual
installed service upgrade and rollback remain unverified.

Preprocessing status now separates metadata-only Codex worktree folders from
real checkouts and newly registered empty projects. The API reports counts by
project status and keeps stale registrations out of the complete count even
when historical index rows remain. Mixed inventories also report the metadata
issue in the global diagnostic. No registrations were removed. Eight focused
status and migration tests passed. The installed service was not changed.

Python business-rule publication now traverses all recognized observations
within the source-size limit. The file-card preview remains limited to 16 per
extractor. A real repository-store test publishes 40 rules from one file,
including rules beyond the previous preview limit. The focused source and
knowledge suites passed 119 tests. Non-Python extractors retain their limits.
Live arbitrary-project generation and independent semantic review remain open.
Large Python files still need measured publication latency and resumable
background processing acceptance. The Hub plan update could not be confirmed
after a transport failure. Reconcile it through the plan API when available.

F1 publication now traverses recognized SQL, Markdown, JSON Schema and Gherkin
observations beyond the preview limit. Tree-sitter publication uses a separate
supervised scan with a 4,096-observation limit per extractor and a one-million-node
limit. Exhausted budgets return `analysis_limited`. Call sequences and transition
processes also use the expanded scan. Else-if branches retain preceding conditions
and no longer produce independent fragments with missing context. SQL line lookup
uses a precomputed line index. Focused business, parser and publication suites
passed 276 tests with one skip because the optional Python Tree-sitter package
is absent. The Hub plan connection remained unavailable. Installed and independent
semantic acceptance remain open.

F1 background publication now checkpoints files in pages of 16 observations.
The checkpoint binds the path and content digest, and failed pages can be
replayed. Extraction is reused in a bounded in-memory cache and rebuilt after
restart. The inline publication during file-card processing was removed so
the background checkpoint governs publication. Tests cover worker recreation,
digest changes, write failure, replay and cache loss. The focused suites passed
263 tests, followed by 13 focused restart/replay checks.

A synthetic 1,000-function Python file with a stub writer took approximately
300 ms for the first page and 97 ms for the remaining 62 pages on this host.
Before indexing source lines, the first page took approximately 3,883 ms.
These are single-run extraction measurements without repository writes.
The Hub plan API remains unreachable, so its update is unconfirmed.

F4 policy narrowing now shortens the shared monotonic deadline in place.
Active downstream scopes observe the tighter deadline on subsequent reads.
The focused regression failed before the change and passed afterward.
The request-budget and preprocessing-status suites passed 75 tests.
An already-blocking transport is not interrupted by this change. Live model
and device qualification remains open. The indexed review was queued, so no
completed Hub review receipt is available yet.

F5 threshold evaluation now compares exact paired correctness counts against
the declared decimal accuracy threshold. This avoids rejecting an exact
boundary because of binary floating-point subtraction. The regression failed
before the change. The policy, candidate and MCP suites passed 155 tests.
Indexed review was queued. Independent labels, live model qualification and
promotion remain open.

F7 source review found no further substantiated installer change that could
replace installed upgrade and rollback acceptance. F8 benchmark input files
now share a bounded reader, including the corpus. Malformed expected groups
are rejected before constructing sets. Fourteen focused evaluator tests
passed. The wider benchmark suite was interrupted during a long-running
context benchmark. Provider billing and paired live measurements remain
unverified. Indexed review was queued without a completed receipt.

F10 corrected V4 evidence anchors for blind review, coverage rejection and
resumable source scanning. Three focused checks passed. Both existing unified
plan tasks were updated through the plan API and remain in progress.

F11 added the execution-budget suite to named candidate checks and included
the Laya policy tests in the Laya check. Both checks passed against unchanged
Git-visible candidate `8a3754dd99264b55505297b5aca0362450d9f4d4efc1b2c1c11b6bf9b9e2bd47`.
Their output hashes were `27ccc41e3e23006adaae25ec45ec2dede2707f2a980f713fbcd60c1fd00a18ea`
and `2cd2b4b0b47a12bd799c5a24e175d566475565591a52e5896bed2b3828710aec`.
The checker regression suites passed 13 tests. This report edit changes the
checkout identity afterward. Hosted and installed acceptance remain open.

F12 source inventory still passes across 669 rows. The existing ignored local
JSON report is stale, so the combined `--check` failed without changing it.
The new `--check-source` mode validates source drift independently of local
reports. Its two regression cases passed and the real source check passed.
The indexed review was queued. External provider and installed host acceptance
remain open.

F6 Rust parsing succeeded for the current Models and Projects views. No native
build or installed accessibility test was run. F9 added a named diagnostics
candidate check for synthetic HTTP/desktop round trips and archive receipts.
It passed with zero changed paths on candidate
`27d1f00c8275caf60829c79bf37bb96166700c3c1860e507c76c1f21e06819a5`.
The checker regression suite passed 8 tests. This report edit changes the
candidate identity. Installed interactive acceptance remains unverified.

A combined candidate check exposed two stale F1 test doubles after the paged
publication change. They now exercise the current page contract. A second
combined run passed knowledge, execution-budget, Laya and diagnostics checks,
but changed `VALIDATION.md` and `tests/test_desktop_isolated_actions.py` during
execution prevented candidate binding. No full-candidate pass is claimed.

F1 Python match rules now retain enclosing conditional context and source
quotes. Standalone match graphs are limited to direct function statements so
they do not imply unrepresented enclosing control flow. Scan version 41
requests reanalysis. The focused source, publication and preprocessing suites
passed 304 tests. General control flow and installed acceptance remain open.

After the F1 change, all four combined suites passed. Candidate binding still
failed because `src/local_ai_hub/caveman_instructions.py` and
`tests/test_desktop_instruction_review.py` changed during the run. The starting
identity was `b68ee91b7e132ed0fa0ec81f823517d39dfc8f78be642c15a6f60652c2bd3f20`.
The resulting identity was `9d511225c595524e5e1931ff3b4e1fa1682c990a421929fef5dbebd8e5c35c8e`.
This is passing focused test evidence with candidate drift. Full-candidate
acceptance remains open.

F1 Markdown export now adds a source appendix beyond the draft's 64-item
window. It traverses supported production rules, process flows, SQL tables and
foreign-key relationships, rechecks source citations and filters private
content. Tests cover 90 Python functions, 75 SQL tables, source drift and
flow rendering. Export and checker regressions passed 15 tests.

The combined knowledge, execution-budget, Laya and diagnostics checks passed
on unchanged Git-visible candidate
`d6d59800aaca2952654d2051955bd82ca15a0b3b0f27496fafc9d8f9a8673ee1`.
The qualification, migration and execution suites also passed, but `VALIDATION.md`
changed during that later run, so it was not bound to an unchanged candidate.
This report edit changes the checkout identity. Installed, hosted and
independent semantic acceptance remain open. The indexed export review was queued.

Knowledge now exposes a project Markdown export through the native file
picker and the existing confirmed operator workflow. The bridge checks
repository authorization, uses the configured read-only preprocessing index
and refuses existing destinations. The compact layout places the action in
Search options. Desktop bridge, exporter and operator catalog tests passed
(14 tests). Rust parsing passed for the changed UI files. A separate native
build was already running, so no additional build was started. Interactive
export and installed acceptance remain unverified. The indexed bridge review
was queued without a completed review receipt.

F7 recovery guidance now follows the current setup transaction. Service
activation and readiness happen before recovery copies are committed.
Rollback requires confirmed candidate stop and restored state identity before
the previous service starts. External setup effects can remain. The isolated
state-owner and payload transaction tests passed, including blocked rollback
cases. Together with candidate-check tests, 17 tests passed. Actual OS service
registration and installed upgrade/rollback remain unverified.

The knowledge candidate check passed its tests in 126.6 seconds, but the
candidate changed from `c8878cfd3bd357e83d56439ce2aeee0d883089259c0a0d1b6f080e3124f7f509`
to `9fe2e14117b8f52ef99ed858f82d8be732b59fb6849b890acd089edb093f898c`.
The changed paths were `tests/test_windows_state_acl.py`,
`tools/state_migrations.py` and `tools/windows_state_acl.py`. The check exited
1 and provides no unchanged-candidate receipt.

The desktop export regression now also launches the actual Python desktop
bridge as a subprocess with an isolated configuration and index. Its JSON
response and generated Markdown match the direct dispatch result. The focused
test passed. Native file-picker interaction remains unverified.

F12 generated coverage initially had 177 stale evidence/provenance rows.
The prior ignored reports were copied and hash-verified in
`C:\Users\Adam\AppData\Local\Temp\local-ai-hub-coverage-466268abd32d418cbf75bb26afbcf549`.
After regeneration, the coverage check passed with 669 rows and no drift.
All seven provider bundles, 67 provider documents and canonical prompt
policies matched their generators. External host activation remains unverified.

The desktop export now calls the same exception-preserving export function
as the CLI. Missing indexes and unregistered projects return the actual failure
through the bridge, with no report published. The focused exporter, desktop
bridge and catalog suites passed 14 tests. Indexed review was queued.

The Markdown export now includes a project-wide category index linking
only rendered, cited sections to stable anchors. The regression checks
that stale sources and absent categories do not produce links. Export and
desktop bridge tests passed 9 cases. Indexed review was queued.

The knowledge candidate check then passed with zero changed paths on
Git-visible candidate `3bd3d728d22aea2d7f11dc43ed63504751af9726b79dbdbe3bf4361487eb3766`.
Its output SHA-256 was
`5839a2c776aa65abcf64c495961e1745da4c9abbab4acfa056bb06c5dfaf43bf`.
This verifies the focused local suite at that snapshot. This audit edit and
subsequent plan edits change the candidate identity.

F11 now supports optional local candidate receipts outside the checkout.
The verifier checks current identity, successful named checks and any
explicitly required checks. Failed or changed candidates cannot publish a
receipt, and existing files are preserved. Fourteen checker regressions
passed. A local receipt is unauthenticated and cannot establish hosted or
installed acceptance.

All seven named checks passed in a combined run. The candidate changed
from `61c3b67b26b01ead5ff26800ef05d69501211bb34b8958b9eabc0f84419ab125`
to `993a334b5f8658d9caa77517243640ee781a5f135277fea5c342618d9ab9180f`.
Eight paths changed, including desktop tests, task planning, semantic quality,
service delegation and their tests. The command exited 1 and issued no receipt.
This is passing focused test evidence with candidate drift.

The local receipt workflow passed for execution-budget, diagnostics and
qualification on unchanged candidate
`fd449e5abec41dbc0f4f2e35d91356a5a6d85b2690878909734da74763729eea`.
The receipt was verified with all three required checks. A subsequent run of
all seven checks passed their tests but changed
`tests/test_desktop_control.py` during validation. Its candidate changed to
`8dff332cbb77c07c539ac6358d535264c5f20f00ce62302c0a0786ed73244cd7`.
No full receipt was issued.

All seven named local checks subsequently passed on unchanged candidate
`d900d4d4a5b55f99e050749dc2434bc84501c08476188be5a9835c939b6256d9`.
The local receipt was published and verified with all seven checks required.
It is stored outside the checkout at
`C:\Users\Adam\AppData\Local\Temp\hub-full-candidate-e50f7fd1ca5f4871bf92fa69a786a41c.json`.
The locked native Knowledge test run passed 127 tests with one ignored.
The receipt still matched after that build. This audit and plan update
change the candidate identity, so a fresh receipt is needed for the new state.
The local receipt is unauthenticated and does not establish installed or
hosted acceptance.

The seven-check local receipt then passed and verified on
`531110d060d83a427e46d94afb8dea4f56a77beefa74a4e73ddb3268caf17bb1`
at `C:\Users\Adam\AppData\Local\Temp\hub-full-candidate-c7b3e18cdcf941b7bf176d8a961ddc64.json`.
The full locked native test run passed 1,298 tests with 16 ignored. The
isolated route-action sweep and conditional-control tests also passed when
explicitly selected. Their logs are in the system temporary directory.
The receipt no longer matched after subsequent checkout changes. Eight
Git-visible paths had newer timestamps, including reranker recovery and
validation files. Timestamps alone do not prove which content changed.
Installed and hosted acceptance remain open.

The existing full Python run reported 9,740 cases, 3 failures, 2 errors and
39 skips. Three failures reproduced in review generation. The structured
review schema repeated the citation definition across verdict branches,
exhausting a small context before inference. The schema now includes it only
for nonempty findings. Focused generation and grounding tests passed 122
cases. The interrupted retrieval worker's 52 tests passed in isolation.
The execution-budget candidate check now includes the generation and grounding
suites. Fourteen checker regressions passed. The full Python run remains
non-green and its worker crash cause is unconfirmed.

Review citation schemas now share object constraints across exact
path/line/quote alternatives. This reduces repeated schema tokens while
retaining tuple validation. Generation, grounding and checker regressions
passed 136 cases. A focused execution-budget receipt passed on candidate
`745ded935d0df3d3a11828060d699a418aa30634ff340062f12f5bb5c3cd0e56`
before this edit. The second full Python run was still active at the last
observation and had not produced its JUnit report.

A subsequent combined check failed in generation queue timing and the desktop
diagnostics HTTP fixture. The queue test passed in five isolated repetitions.
The fixture now consumes the request body before closing its Windows socket;
both tests passed in five repetitions after that change. The queue failure's
cause remains unconfirmed. The full Python process was still running without
its report at the latest observation. The combined check issued no receipt.

The concurrent project-status change projects metadata-only Codex worktree
aliases as stale with zero progress. The two focused availability and alias
test modules passed eight tests. This is source-level evidence only. No live
service or registrations were changed.

All seven local checks passed in the next combined run. The candidate changed
from `da8e71c8e88c2836f1d5884376de5aa437daf80e789cf51b3d0e52430a317cfd`
to `7a576f724fd847961f74ef17d0f571cdd58da87b050a6e55f5f4184c586eb690`
while seven Git-visible paths changed. The checker exited 1 and issued no
receipt. The current checkout contains concurrent edits, including active
leases. A new unchanged-candidate run is still required.

The disposable wheel check now includes the Markdown exporter and desktop
Python bridge. All 59 installed tests passed and the five console wrappers
were checked. The wrapper rejected whole-checkout acceptance because
`src/local_ai_hub/semantic_quality.py` changed during the run. The wheel hash
was `2fb26a7047d50367cb2284433767524e3d1f9571e329a1220f6e5de7c56e3861`.
Native file-picker and independent semantic acceptance remain unverified.

The root and packaged defaults differed in the embedding VRAM estimate and
calibration. The root mirror now matches the packaged defaults exactly. Three
defaults-parity tests passed. The working-tree release check still reports
946 runtime payloads in ignored local build and backup directories. These were
preserved. A separate strict check on a temporary Git-visible source snapshot
of 7,801 files found only `RELEASE.json` status `release-candidate` as a
failure. The checkout was unchanged during that check. The production-ready
status remains gated on the outstanding acceptance evidence.

`tools/release_source_check.py` now repeats the strict check in a temporary
Git-visible source snapshot, verifying file hashes and checkout identity.
Its five regression cases passed, including passing, failed and changed
candidate outcomes. The run copied 7,803 files with no changes
on candidate `6030b1d80b7f4a01d808259ec8b0d6c68dc18a87ae1913e9436c4d8f164b8f11`.
Only the release-status check failed. The snapshot has no Git metadata and
does not establish installed or hosted acceptance.

The previously running full Python report completed with 28,297 cases,
10 failures, zero errors and 205 skips. It spans a changing checkout and
cannot establish current-candidate acceptance. The five affected test modules
and the specific preprocessing test subsequently passed 142 cases in isolation.
The complete suite remains unverified on an unchanged candidate.

The project Markdown export now resolves explicit SQL foreign keys across
source files using unique, current table declarations. Each link cites the
constraint and both tables. Ambiguous and stale declarations are excluded.
The exporter and desktop bridge regressions passed 12 tests. This covers
declared SQL links and does not establish general cross-file semantic synthesis.

The disposable wheel ran 62 tests including cross-file SQL export and the
desktop Python bridge. All passed. Whole-checkout acceptance was rejected
because `service_delegation.py` changed during the run, from candidate
`8962f482d0e32a967f43ce04a69e8228b71078b07a49ea52661c9957caab516c`
to `a3981592a1a22dac21eda188c028e099094de8758f8e11f6bccac236f23e142f`.

Knowledge now exposes **Cross-file SQL relationships** as a paginated
source-cited query. It checks indexed SQL files, rejects stale or ambiguous
declarations, and includes constraints in separate migration files. The
interactive scan reports its limits and returns no links if verification
cannot finish. The focused Python suites passed 56 cases, followed by 16
export/graph cases and one bilingual native rendering test. The disposable
wheel passed 66 tests. Its whole-checkout check rejected a concurrent change
to `tests/test_t11_rag_ingestion_contract.py`. General cross-file semantic
synthesis and installed interactive acceptance remain open.

The SQL graph now distinguishes an unregistered project from a registered
project with no SQL files. The focused graph/export/bridge suite passed
16 cases after this change. The wheel run preceded this final guard.

Project prompt version 30 prioritizes source-verified excerpts from separate
files that share uncommon identifiers. The bounded retrieval hint survives
context trimming ahead of unrelated excerpts. The prompt requires citations
from each participating source and treats shared names as insufficient proof
of a workflow. This improves the overview's cross-file input selection.

**Direct Python calls across files.** Knowledge and the Markdown report now
show uniquely resolved imported top-level function calls with citations for
the caller, import, call and target. The scan verifies indexed source hashes,
excludes test files and declines ambiguous or shadowed bindings. Dynamic
dispatch, wildcard imports and runtime behavior remain outside its scope.
The combined business query, record, export, graph, desktop bridge and HTTP
diagnostics tests passed 74 cases. The bilingual native rendering test passed. A local model
review returned an advisory pass, which does not establish semantic accuracy.
The final syntax-error handling change skips and counts unparseable files while
retaining ambiguous module names. Its focused Python run passed 21 cases and
the updated bilingual native test passed.
The disposable wheel check stopped during staging because
`mcp_instrumentation.py` changed. Installed acceptance remains open.
Subsequent plan-board and lease-release requests returned HTTP 503 with
`request_journal_unavailable` and `outcome_unknown=false`. The F1 task update
had already succeeded. The remaining lease releases were not dispatched
(`lease_89f56ecc623341138907`, `lease_d89627c9006f4240ac78`,
`lease_bb0ab82e4bdc4703ab4f`). Check their expiry through the Hub when available.
**Project synthesis follow-up.** Verified Python call and SQL foreign-key groups now
participate in the project-wide synthesis input. Prompt packing keeps each
group together, validation rejects incomplete group citations, and source
freshness is checked again before persistence. Prompt version 31 requeues
older project drafts. The focused query, export and graph suites passed 76
tests, including changed-source rejection and mixed-language citation groups.
A real temporary preprocessing database and project-card transaction also
passed with a synthetic model response, verifying prompt-to-persistence wiring.
The final focused run passed 10 tests. Model semantic quality remains
unverified. Plan-board and claim requests still returned HTTP 503 with
`request_journal_unavailable`; no plan update was dispatched.

The overview remains sampled and generated claims require review.

The focused business/query/export suites passed 82 cases before the final
context-retention change. Three focused retrieval and budget regressions
passed afterward. The knowledge candidate check passed its tests but rejected
checkout identity after changes to `reranker.py` and its test. No unchanged
candidate receipt was issued.

The next seven-check run passed every named check, but seven paths changed
while it ran. Candidate `104961962e6b52bc77629338a0238dcd84ed7994079f3637e730c397c5cbc25c`
became `e6aaa44762fb8458cf3f6f8e23c96a7cd5812b101dc65260f14d6c9d2d3d4545`.
No receipt was issued. Changed paths included prompt contracts, semantic
quality, service delegation and parser tests. A current full receipt remains open.

**Recovery journal follow-up.** The running service's read-only status reported
an unavailable journal after a conflicting completion. The exact originating
request was not established. Source now rejects a late conflicting completion
before enqueueing it, preserves the durable result, and returns an explicit
conflict to the HTTP caller. Equivalent empty-response completions are
idempotent. Isolated recovery and HTTP regressions passed 52 tests, followed by
127 mutation replay, authorization and status tests. The live
service was left unchanged and remains unverified for this fix.

**Project citation budget follow-up.** Project synthesis now shares its link
budget across available source kinds in round-robin order. Whole citation
groups remain intact, and small evidence limits cannot be exceeded by a group.
Prompt version 32 requeues older drafts. The focused Python and SQL graph
suite passed 13 tests before the version bump. This covers source selection,
including mixed graphs and small limits. Independent semantic acceptance and
the live installation remain open.

**Package import closure follow-up.** The offline wheel gate now follows
conditional and function-local imports as well as module-level imports, and
recognizes literal `__import__` calls. Constant branches and standard
`TYPE_CHECKING` branches are excluded when unreachable at runtime. Three
regressions passed. The source closure checked against 634 modules reported no
errors. Computed imports, runtime registration and installed execution still
require separate evidence. F12 remains open.

The gate also offers `--import-report` for bounded JSON reporting of unresolved
dynamic import sites. The source closure identified one site in
`native_kernels.py`, where an optional native extension is selected from a
loop. Five focused tests passed, including CLI output and truncation. This report does not establish runtime
resolution or installed-wheel acceptance.

**SQL view dependency follow-up.** Simple SQL views now resolve explicit
`FROM` and `JOIN` references to unique current table or view declarations
across files. Knowledge, Markdown export and project synthesis receive the
source-cited links. CTEs, nested queries, set operations and table-valued
functions remain outside the supported subset. Prompt version 33 requeues older
drafts. The focused SQL, Python and export suites passed 42 tests, including a
temporary project-card transaction with both Python and SQL citations.
The F7 plan-board read was rejected with HTTP 503
`request_journal_unavailable`; no plan update was dispatched. F1 and F7 remain open.

**SQL query scope follow-up.** View links now include explicit references inside
top-level CTEs, nested SELECTs and set branches. CTE bindings are excluded from
table resolution, and nested WITH scopes remain unsupported. Materialized views
and explicit column lists are supported. Repeated same-line references use a
unique source excerpt for citation. Prompt version 34 and SQL graph revision 3
refresh prior drafts and cursors. The focused suites passed 45 tests. F1 still
requires independent semantic and installed-project acceptance.

**ES module call follow-up.** JavaScript and TypeScript now expose source-cited
cross-file calls in Knowledge and Markdown, and contribute complete citation
groups to project synthesis alongside Python and SQL. Explicit relative imports,
named/default local exports and public static methods are supported. Ambiguous
paths, re-exports, dynamic dispatch and CommonJS remain outside the resolver.
Parsing runs in a disposable bounded worker, so a scan timeout does not trip the
shared parser breaker. Prompt version 35 requeues older drafts. The focused
business and parser suites passed 58 tests with one missing-grammar skip before
the additional worker-timeout regression, which passed in the seven-test JS
suite. Rust syntax parsing passed for the changed UI files. Native rendering
and installed acceptance remain unverified. Ruff was unavailable in this host.
The local model returned an advisory source-review pass. Indexed diff review
was rejected with HTTP 503 `request_journal_unavailable`; native focused review
and tests were used. No independent semantic receipt was issued.

Named relative re-exports now resolve through up to three hops, with every
intermediate declaration cited. Cycles and wildcard exports remain excluded.
The three-language synthesis budget reserves space for these complete groups.
Prompt version 36 and JavaScript graph revision 2 refresh earlier results.
The focused business suites passed 54 tests after this change.

### C# source links and bounded parser reuse

Knowledge, Markdown export and project synthesis now include cited cross-file
C# calls to public static methods and explicitly typed sealed-class or struct
instances. Namespace, using, type, method and receiver declarations are cited
where applicable. Ambiguous overloads, partial and generic types, cross-file
global usings and dynamic dispatch remain outside the resolver. Prompt version
38 refreshes older drafts. JavaScript and C# scans support up to 4096 files
and 64 MiB with a 15-second deadline. A bounded content-addressed in-memory
cache reuses syntax observations; changed source is parsed again.

The focused business and parser suites passed 68 tests with one missing
standalone Python grammar skip. Rust syntax checks passed for the Knowledge
view changes. Native rendering, installed-project acceptance and independent
semantic verification remain open. The local C# review returned unusable
citations and indexed diff review was unavailable due to
`request_journal_unavailable`.

### Content readiness of project registrations

Project status now distinguishes metadata-only Codex worktree aliases,
completed empty inventories, pending inventories and completed inventories
with hashes and file cards for every file. Only the last category contributes
to `content_ready_projects`.
The existing status counts continue to describe registration lifecycle.
Metadata-only aliases remain stale and report zero progress. The status tests
cover empty, alias, unavailable and populated inventories. No registrations
were deleted and no running service was changed.

### Rust direct-call source links

Knowledge, Markdown export and synthesis now include direct calls through
explicit external Rust modules in conventional Cargo 2018, 2021 and
2024 targets. Private module access respects declaring scope. Module, import,
function and manifest evidence is cited.
Conditional or attributed declarations, inline modules, methods, macros,
custom targets and unresolved bindings remain excluded. Source hashes are
rechecked and scans use the bounded parser cache. Prompt version 39 refreshes
older drafts. The combined focused suites passed 86 tests with one missing
standalone Python grammar skip. Rust syntax checks passed for the changed
Knowledge UI files. Installed rendering and independent semantic acceptance
remain open. The supported plan-list request was rejected before dispatch
with HTTP 503 `request_journal_unavailable`; no plan storage was edited.

### Candidate-bound source-link and status checks

`python -B tools/candidate_check.py --check business_links --check project_status`
passed both focused checks with zero changed paths on candidate
`e73a06112d325e8e8c2dbc0a3a109281d47c215d509c9691d2a371ac3726bbfe`
at HEAD `8649e5b73ab141836330957a65d64410159c2baa`. This entry itself changes
the candidate. These checks cover local source and status regressions only.
They do not establish hosted CI, installed UI behavior or semantic acceptance.

### Recovery journal diagnosis

Journal status and rejected requests now expose a bounded reason code for
missing databases, persistent markers, corruption, schema mismatch, storage
failure and completion queue failures. The response retains fail-closed
behavior. Writer exception text is omitted from the public reason. Error codes
and retry decisions survive compact response projection. Recovery and response
tests passed 99 cases with one dependency deprecation warning. The running installation was left untouched, so its
actual journal cause and plan updates remain unverified.

### Optional native import reachability

The optional SimHash loaders now use explicit imports and preserve their
existing fallback order. Source entry-point closure reports zero errors and
zero unresolved dynamic import sites. The focused native and packaging tests
passed 14 cases. An installed native extension and the current wheel still
require separate validation.

The disposable installed-wheel Knowledge check then passed 104 tests and
started all five console wrappers. Wheel SHA-256
`c907a0aaa0d85eb2ecfa30720c26acad506bd3062ee4f68a764e6436a26567a8`.
The Git-visible candidate `069041bd97859d9b297087585f027b53934273b3f07cda4d37cd38c1b5116e60`
was unchanged during the check. This documentation update changes the
candidate. Optional compiled acceleration and installed service behavior
remain unverified.

### Focused checks after backend coordination

Execution, qualification, Laya, migration and diagnostics checks all passed,
but seven files changed during the run. The whole-checkout receipt was
rejected. A later focused run of transport/reranker, business links, project
status, recovery journal and native packaging checks passed with zero changed
paths on candidate `e7c18ca62e8810a4cad51f8285fe75ee331a5ebf00fae89687cc1bcee790583c`.
This entry and subsequent plan edits change that identity. The earlier
execution and qualification results remain unbound to the later candidate.

### Project content summary in the native UI

The Projects header now shows content-ready, empty and metadata-only counts
from the status response. Missing counts remain unavailable. A Czech
translation and a focused Rust test cover the summary. Rust syntax checks
passed; the native test and rendering still require a coordinated build.
The agent-reads focused check passed on unchanged candidate
`f8f02a8125323192475a2956480292f20e2b1c2bcfcc182456329e43942ff7a9`
before the UI and plan edits.

After coordinated source changes settled, the combined project-status and
agent-reads check passed with zero changed paths on candidate
`75c033e9a2f852c54c4582c666e98f11f7d9720fa93b57d8dc1c96a22c3c8723`.
The audit update and plan checkpoint change that candidate. Native compilation
and rendering were not run.

The business-link check then passed independently with zero changed paths on
candidate `e60b26a6a234b25f1946c1accc2a792c88a8c98137e7ec6cd0e24e1b9acd8733`.
This verifies the focused Python, SQL, JavaScript/TypeScript, C# and Rust
cross-file source tests on that snapshot. It does not validate native UI or
semantic completeness across arbitrary languages and projects.

The native project-summary unit test also passed through the desktop binary
target: `cargo test --manifest-path desktop/Cargo.toml
content_summary_distinguishes_empty_aliases_and_unknown_counts`. The first
attempt used `--lib`, but this package has no library target. The corrected
target compiled and passed one test. This is native code evidence, without
interactive rendering, screen-reader or installed-host acceptance.

The full Projects context test group then passed 37 tests on the desktop
binary, including toolbar, status, scope and recovery navigation cases.
The backend project-status check passed with zero changed paths on candidate
`d5ad29e88ecfa0471af799bf3a33e99e6dc0840f9be16536ffe114bbdbdac28e`.
This verifies the local status projection and Projects context behavior. The
audit update changes the candidate. Interactive rendering and installed
accessibility remain open.
### Go business-logic cross-file links (locally accepted slice)

Implemented a bounded source graph for uniquely resolved direct calls to
exported Go functions through imports inside the same indexed `go.mod` module.
The graph cites the caller, call, import, exported function and module line;
project synthesis, report export, HTTP query routing and Knowledge UI are wired
to the graph. Default Go import names now come from the target package clause,
including when the package name differs from the directory name. Index digest,
file identity and source stamps are checked, including `go.mod`.

Focused Python checks passed 21/21 for Go, module-link caching,
JavaScript/TypeScript, Rust and C# graph tests. Candidate-bound
`business_links` acceptance passed with zero changed paths after those checks.
The audit task remains open for its other findings and broader runtime or
installed-app evidence. The graph includes receiver methods as callers and
direct calls through dot imports. Blank imports do not expose callable names;
cross-module calls remain outside the local graph, and ambiguous exports fail
closed. Focused `business_links` candidate acceptance passed with zero changed
paths on candidate SHA-256
`ad1aa7375fba4431d9fa0dbcbcf8146654cb527bb23f0ea439506f52b25dea83` after the
dot-import change. This verifies the local graph slice only and does not
establish whole-project Go semantic completeness.

## Follow-up validation — 2026-12-22

- Serial `python -m pytest -n 0 -x -m 'http and fast'` stopped at its first
  failure after **1,438 passed, 1 failed, 2 skipped, 24,213 deselected** in
  1,022.84 seconds. The failure was
  `tests/test_integrated_acceleration.py::test_reranker_device_switch_caches_only_actual_route`:
  the expected GPU.0 cache key had no value after simulated NPU inference failed
  and GPU.0 returned score 2.0. The output log remains in the operator TEMP
  directory, not Git.
- Both `src/local_ai_hub/reranker.py` and
  `tests/test_integrated_acceleration.py` have substantial concurrent dirty
  changes. Static source shows a restart loop intended to recompute execution
  and cache identities after a device switch and skip writes for the old route.
  The failure therefore does not establish that the changed expectation is
  stale; it does establish that the expected GPU cache entry was absent in this
  fixture. Root cause and a targeted retest remain with the owner of those
  changes. No duplicate edit or rerun was made here.
- Hub `test_matrix` reported 40 files but explicitly marked file enumeration,
  file results, and case scanning incomplete. It also reports no test case
  detection for JavaScript (`plugins/opencode/local-ai-hub/index.test.js`).
  This inventory cannot prove complete repository test coverage.
- Read-only review of the untracked desktop conditional sweep confirms its
  68-case table excludes one native manifest chooser from the 67-case
  simulated run. `check_controls` only logs each `Ok(result)`; it asserts only
  that no case returns `Err`. Dispatch cases do not compare operation label or
  payload against independent expectations. Confirmation cases clone the
  pending payload then compare the transport capture to that same clone, so
  this checks delivery plumbing, not correctness of each expected signature.
  The native chooser test is ignored because it requires operator cancellation.
  At that point, files remained unmodified because owner was not established; later test-only change is recorded below.
- Second desktop source review found `route_action_sweep` is also `#[ignore]`.
  Its route sweep verifies pointer hit plus at least one operation per route,
  logs operations, and rejects unconfirmed actionable controls; it does not
  assert each control's expected operation or request arguments. Native visual
  review and live route/control sweeps are ignored, so current evidence does not
  prove rendered screenshots or live-Hub behavior across all routes.
- Targeted rerun on the later current worktree snapshot passed:
  `python -m pytest -n 0 -x -q tests/test_integrated_acceleration.py::test_reranker_device_switch_caches_only_actual_route`
  (**1 passed in 0.82s**, exit 0). Current `rerank()` clears caller-supplied
  qualification before routing; this source state differs from the earlier
  diagnostic that failed before `_predict` at an OpenVINO qualification gate.
  The earlier failure remains evidence for its then-current snapshot, not a
  current reproduction. No reranker or test source was edited in this turn.

## Follow-up verification — 2026-12-22

- `python -B -m pytest -n 0 -q tests/test_agent_context.py::test_confirmed_task_memory_publishes_to_git_and_is_readable_without_local_projection tests/test_agent_context.py::test_canonical_memory_context_respects_task_and_branch_scopes tests/test_agent_context.py::test_authoritative_memory_is_root_and_task_session_scoped tests/test_agent_context.py::test_context_compile_marks_changed_repository_memory_stale` passed **4/4 in 5.74s**. These isolated temp-repository cases establish canonical Git-backed confirmed task-memory publication/read, task and branch filtering, root/task/session authority, and exclusion of changed-revision stale memory. They do not prove live installed-Hub `context_compile` or model reasoning over the delivered context.

- The serial MCP task-memory wire module run ended **31 passed, 11 failed**
  in 158.72 seconds. One exact failure,
  `test_task_memory_original_metadata_is_canonical_across_wrappers[detail-on-debug]`,
  was reproduced alone and initially surfaced as `McpError: Connection closed`
  during `session.initialize()`. Preserved child stderr established the actual
  cause: `SyntaxError: expected 'except' or 'finally' block` at
  `src/local_ai_hub/mcp_accounting.py:130`, from an unclosed redundant outer
  `try` in the dirty accounting change. Removed that wrapper while retaining
  the locked enqueue and queue-full handling. The exact node then passed
  (**1 passed in 5.45s**); `py_compile` and `git diff --check` passed.
- After the same fix, the second previously failing node passed (**1/1**),
  then the complete wire module passed **42/42 in 145.52 seconds**. This
  resolves all 11 failures as consequences of the shared child startup syntax
  error for this current snapshot. These are isolated temporary-project wire
  tests; installed Hub and live cross-process state were not touched.

- Reranker owner’s terminal diagnosis: the original failure was an
  unsupported OpenVINO route qualification gate before inference, not a cache
  write defect. Owner reports gate removed while retaining GPU admission,
  budget, cancellation, deadline and fallback checks. Owner-reported serial
  checks: 2/2 focused cases, 27/27 integrated acceleration cases, and 157/157
  qualification/admission/capability cases. This audit independently reran the
  exact cache case (**1 passed in 0.82s**) and the integrated acceleration
  module (**27 passed in 5.68s**) on the current dirty worktree.
- Strengthened desktop oracle in `desktop/src/ui_conditional_review.rs` and
  `desktop/src/ui_visual_review.rs`. It now compares 62 dispatch/confirmation
  payloads against static expected `op` and `args` signatures; verifies five
  simulated local UI state outcomes, confirmation mode, and 67 simulated
  cases were exercised. `cargo test --manifest-path desktop/Cargo.toml
  conditional_controls -- --ignored --nocapture`: **1 passed in 16.75s**;
  output contained 67 active cases, 62 bridge payloads, 0 misses. Dynamic plan
  ID is checked by its stable root/title/confirmation fields. Windows native
  manifest chooser remains excluded because it requires interactive Cancel.
- Targeted formatting check passes for
  `rustfmt --edition 2021 --check desktop/src/ui_conditional_review.rs`.
  Workspace `cargo fmt --manifest-path desktop/Cargo.toml -- --check` exits 1
  with widespread formatting diffs in other dirty desktop files; workspace
  formatting is not clean. No broad formatter rewrite was applied.
- The desktop sweep uses isolated transport; these results verify UI dispatch
  contracts and local state, not successful live Hub execution of every
  operation. Full repository test inventory remains incomplete per the Hub
  `test_matrix` limits above.
- After the foreign Cargo and pytest processes exited, the targeted command
  `cargo test --manifest-path desktop/Cargo.toml installed_model_facts_remain_visible_with_four_or_more_results`
  passed **1/1 in 0.17s** (1,325 filtered out). It exercises four synthetic
  installed-model rows in English and Czech at 390px and 1200px, checking
  names, on-disk size, context length, runtime/backend labels, and absence of
  the old “Memory” label. It does not call Ollama or prove live inventory/UI
  data binding.

## Follow-up verification — 2026-12-23

- Serial broad run `python -m pytest -n 0 -x -m 'http and fast'` selected
  4,274 tests (24,219 deselected). It stopped at 79% with **1 failed, 3,466
  passed, 6 skipped**, exit 1 after 1,972.96 seconds. The failure was
  `tests/unit/test_endpoint_stats.py::test_unknown_outcomes_do_not_count_as_failures_or_successes`.
  Its accounting assertions were not the cause: pytest promoted a delayed
  `PytestUnraisableExceptionWarning` for an unclosed `sqlite3.Connection` to a
  failure while executing the test. The warning did not identify where that
  connection was allocated.
- The dirty endpoint statistics module and test were not edited here. The
  isolated diagnostic `PYTHONTRACEMALLOC=5 python -m pytest -n 0 -x -q
  tests/unit/test_endpoint_stats.py` passed **18/18** in 17.42 seconds. This
  shows the failure is not reproduced by that module in isolation; a leak from
  earlier process-wide test activity remains the likely cause, but its source
  is unlocated. No product fix is claimed.
- The broad cohort exercised 3,466 tests before stopping; the remaining
  selected tests were not run in that process. Six actual skips were reported:
  directory symlinks unavailable on this Windows account/platform, live MCP
  HTTP disabled, explicit isolated CPU model test not requested, POSIX
  TIME_WAIT rebinding unavailable, and another symlink-dependent case. The
  run therefore does not prove live configured-Hub MCP connectivity or
  symlink-specific behavior.
- A second serial run without `-x`, `python -m pytest -n 0 -m 'http and fast'`,
  reached 100% and completed with **4,267 passed, 1 failed, 6 skipped, 24,220
  deselected** in 2,049.80 seconds (exit 1). The same endpoint-stats test again
  failed only because pytest surfaced an unraisable warning for an unclosed
  SQLite connection; the connection allocation remains unidentified. The
  reranker, desktop, HTTP, MCP, RAG, model-routing, telemetry, setup and unit
  groups otherwise completed in this selected cohort. A combined
  tracemalloc run of the last three preceding unit modules plus
  `test_endpoint_stats.py` passed **32/32** in 21.44 seconds, so the warning
  does not reproduce in that short sequence. Do not treat this as a source fix;
  endpoint stats implementation and test remain dirty and untouched here.
- A separate likely-source probe paired `tests/test_adoption_endpoint_attribution.py`
  (which creates stores without explicit test-local `close()` calls) with
  `tests/unit/test_endpoint_stats.py` under `PYTHONTRACEMALLOC=5`. It passed
  **33/33** in 66.23 seconds. That candidate sequence did not reproduce the
  warning; the class destructor and app/runtime shutdown may close its stores,
  but the broad-suite allocation remains unidentified.
- Tracemalloc then identified the exact leak in two earlier test fixtures:
  `tests/test_preprocessing_live_status.py:9` and
  `tests/unit/test_deterministic_dead_code_references.py:44` used the SQLite
  transaction context manager without closing the connection. Replaced both
  with nested transaction-plus-`closing` context managers, preserving commit
  behavior while ensuring close. The exact combined reproducer with
  `tests/unit/test_endpoint_stats.py` now passes **20/20** under
  `PYTHONTRACEMALLOC=5` with no unraisable warning. The post-fix serial full
  HTTP-fast rerun completed with exit 1 after **4,268 passed, 1 failed, 6
  skipped, 24,226 deselected** (4,275 selected; 1,929.13 seconds). The SQLite
  unraisable warning did not recur, and endpoint stats passed in the cohort.
  The remaining failure was
  `tests/test_http_post_route_registry_t18.py::test_telemetry_timeline_handler_preserves_success_and_error_contract`:
  line 765 observed an empty mocked call list instead of
  `[("25", "evt-8", "http", "needle")]`. The route test and
  `src/local_ai_hub/http_api_post.py` are Core-owned dirty paths; no edit or
  rerun was made here. A later source read showed changes after the failing
  run, so this records the exact run, not the current handler behavior.
- One live readiness call reported Hub 8.2.1 online, Ollama online, hardware
  profile `high`, nominal VRAM pressure, and `active_model=null`. Read-only
  `ollama list` showed 17 installed tags, including the documented reasoning
  target `mimo-v2.6:9b-q4_K_M`; installed weights alone do not prove inference.
  Two live Hub `reason` smoke attempts were rejected with HTTP 400 at argument
  validation (`task` is invalid for `reason`; `question` is only valid for
  `second_opinion`). Neither reached inference. No more request was made and
  this audit did not bypass Hub resource admission with direct Ollama.
- The requested native model-library test
  `installed_model_facts_remain_visible_with_four_or_more_results` later ran
  serially after the other Cargo process ended:
  `cargo test --manifest-path desktop/Cargo.toml
  installed_model_facts_remain_visible_with_four_or_more_results --
  --nocapture` passed **1/1** (exit 0; 1,325 filtered). It checks four
  installed rows across Czech/English and 390/1200px layouts, including size,
  context and runtime facts. Native file chooser interaction remains untested.
- Filled one test-inventory gap with the package-local JavaScript runner:
  `node --test index.test.js` from `plugins/opencode/local-ai-hub` passed
  **20/20** (exit 0, 176.62 ms). This directly covers OpenCode tool exposure,
  native MCP transport, cancellation, model request root/limit validation,
  managed pipe retry boundaries, permissions, and bounded context hooks. It
  does not verify a live OpenCode installation or Hub/model inference.
- Expanded the direct Node run to every discovered `*.test.js`/`*.test.mjs`
  file across the checkout (two under `tools/opencode_goal`, one OpenCode
  plugin file, and six under `tests/js`). The combined command passed **72/72**
  (exit 0, 178.55 ms). The earlier plugin-only 20/20 run is included in this
  broader count, not an additional distinct test case.
- Ran the optional synthetic ML/visual cohort documented in `docs/TESTING.md`
  because the pinned dependencies were already present (`torch 2.15.0+cu134`,
  Pillow 12.3.0). `python -m pytest -n 0 -q tests/test_distill.py
  tests/test_dpo_loss.py tests/test_speculative_decoding.py
  tests/test_visual_diff.py tests/test_visual_diff_integrity.py` passed
  **22/22** in 5.50 seconds. These are small CPU/synthetic tests; this is not
  evidence of GPU inference or model-training quality on a real model.
- `python tools/validate_ci_selectors.py` passed: **195 selectors across 184
  files**, collecting 4,409 tests and validating 30 explicit node IDs (exit
  0). This verifies selector reachability and nonempty collection, not the
  runtime behavior of every selected test.
- After updating this report, `python tools/check_docs.py` passed: **134
  maintained Markdown files checked, 0 errors**.
- `python tools/surface_inventory.py --check` passed: artifact and coverage
  manifests matched, **670 coverage rows**, no drift, and report present. This
  validates surface inventory consistency; it does not prove each function's
  interactive runtime behavior.
- `python tools/check_provider_assets.py` passed: all **7 provider bundles**
  and canonical prompt policies match their offline generators. This is a
  source/package consistency check, not an installed-provider runtime test.
- After the broad run's telemetry failure, the exact node passed once
  (`python -B -m pytest -n 0 -q
  tests/test_http_post_route_registry_t18.py::test_telemetry_timeline_handler_preserves_success_and_error_contract`,
  1/1). Then the focused timeline contract cohort passed **15/15** in 5.35
  seconds:
  `python -B -m pytest -n 0 -q tests/test_http_post_telemetry_timeline_t18.py
  tests/test_http_post_route_registry_t18.py::test_telemetry_timeline_handler_preserves_success_and_error_contract
  tests/test_telemetry_timeline_paging_t18.py`. The first run coincided with
  an unrelated storage-policy pytest process; the 15-test run started after
  that process ended. This verifies test-server contract and paging behavior
  on the current dirty checkout, not an installed service.
- Current desktop Requests search and adjacent-state unit tests passed as a
  complete module: `cargo test --manifest-path desktop/Cargo.toml
  views::requests::search_tests -- --nocapture` reported **20 passed, 1,306
  filtered**. Coverage includes debounce/coalescing, late-response fencing,
  query clear and page reset, filter intersections, request identity, trace
  detail confirmation, and time-filter labels. The test binary ran while an
  unrelated Scan2Cad pytest process existed; no shared files or test state are
  used. This is native UI state/logic evidence, not installed desktop
  interaction or visual acceptance.
- Live restore-picker check on the running installed Hub 8.2.1 desktop opened
  the native Open dialog from Export & restore with
  `ZIP archive (*.zip)` filter. Escape cancelled it; Hub reported “Picker
  cancelled. Previous path kept; no transfer started.” Archive field remained
  empty and Import stayed disabled. No project data changed. This verifies
  chooser launch/filter/cancel only; valid archive review, restore, conflict
  and rollback remain unverified. No install or restart occurred.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_roundtrip.py` passed
  **1/1** (7.63 seconds) against `tmp_path` plus `desktop_smoke.isolated_hub`.
  It exports and restores a synthetic project archive, verifies file-reference
  rows, searchable index data, unchanged source files and complete transfer
  progress, rejects overwriting an existing export, and verifies interrupted
  export leaves no partial destination. A separate DRD-OS Rust compilation
  overlapped this short isolated test, so timing was host-load affected. This
  does not verify installed desktop review/confirm/import UI or rollback after
  completed restore.
- `python -B -m pytest -n 0 -q tests/test_bundle_import_recovery.py` passed
  **22/22** in 114.26 seconds. Temporary isolated cases cover valid bundle
  roundtrip and RAG provenance, malformed/foreign/retired content rejected
  before mutation, interrupted commits and startup journal recovery, bounded
  write transactions, and fail-closed invalid/missing recovery payloads.
  Installed-service recovery and restore UI remain unverified.
- After cancelling the live chooser with Escape, accessibility briefly showed
  a “Go to a view” overlay; a second Escape restored Export & restore. Cause
  remains unknown. The native Cancel button was not activated because its
  cached UI element could not be addressed, so button-click cancellation is
  not verified.
- `python -B -m pytest -n 0 -q tests/test_desktop_archive_receipts.py
  tests/test_desktop_bridge_receipts.py` passed **46/46** in 0.90 seconds.
  Mocked cases preserve import/export receipt counts and project scope,
  distinguish verified failure from unknown post-dispatch outcomes, reject
  invalid bundles before dispatch, and remove partial downloads after
  interruption. Installed bridge/network interruption remain unverified.
- `python -B -m pytest -n 0 -q tests/test_update_install.py` passed **71/71**
  in 12.26 seconds. Temporary/mock cases cover exact-source preflight, state
  and config migration, activation, rollback ordering, service readiness and
  ownership proof, plus update locking. This does not update/restart installed
  Hub 8.2.1 or prove live installer/release provenance.
- `python -B -m pytest -n 0 -q tests/test_auto_update.py
  tests/test_managed_updates.py` passed **40/40** in 2.74 seconds. Mocked and
  temporary checkout cases cover exact-release evidence, stale candidate and
  ownership rejection, completion after observation timeout without replay,
  and managed update origin/confirmation boundaries. No release was fetched
  or installed; actual updater service interaction remains unverified.
- `python -B -m pytest -n 0 -q tests/test_release_check_live_smoke.py` passed
  **24/24** in 0.56 seconds. HubClient doubles cover exact routed responses,
  async terminal/artifact proof, model inventory mismatches, timeout/resource
  classifications and transcription failures. No live model or physical
  hardware test ran.
- `python -B -m pytest -n 0 -q tests/test_install_bootstrap.py
  tests/test_t19_verified_install_flow.py` completed **20 passed, 18 skipped**
  in 7.82 seconds. PowerShell bootstrap argument forwarding and exact-source
  preflight passed. POSIX shell bootstrap cases skipped on Windows; Linux
  entrypoint runtime remains unverified. Shims/temp sources only; no install
  or running-Hub mutation.
- `python -B -m pytest -n 0 -q tests/test_desktop_updates.py` passed **18/18**
  in 1.15 seconds. Mocked cases cover fresh-candidate pinning, source checkout
  rejection, previous-process completion and unknown outcomes, managed launcher
  identity, and browser-origin update denial. No desktop update was applied.
- `python -B -m pytest -n 0 -q tests/test_model_release_lifecycle.py` passed
  **9/9** in 1.00 second. Synthetic cases cover idempotent close, in-flight
  inference waiting, cache release coordination, timeout retention and a
  prediction/release race. No real model or GPU state was used.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py
  tests/test_preprocessing_mode_e2e.py` completed **17 passed, 1 skipped** in
  12.22 seconds. MCP backend doubles verified RAG index/search/list/docset and
  document/diagram ingest forwarding plus bounded work submit/status/wait/get/
  cancel/continue contracts. An isolated HTTP test exercised preprocessing
  mode and registered temporary projects; the explicit CPU-model E2E case was
  skipped by its opt-in guard. No real model or arbitrary project quality was
  exercised.
- `python -B -m pytest -n 0 -q tests/test_http_rag_workspaces_paging.py
  tests/test_artifact_json_pagination_contract.py
  tests/test_artifact_exact_paging_budget.py` passed **41/41** in 6.41 seconds.
  Workspace HTTP pages retained stable IDs/totals and bounded empty/last pages;
  artifact JSON sections honored exact offsets, and oversized or unsafe wire
  projections returned bounded errors/prefixes instead of corrupted pages.
  This does not establish exhaustive artifact inventory or external-client
  runtime behavior.
- `python -B -m pytest -n 0 -q tests/test_http_readonly_recovery.py` passed
  **18/18** in 45.40 seconds on isolated `public_http_hub`. Status/read-only
  context, RAG, knowledge, artifact, evidence and repository routes remain
  available under injected journal unavailability; mutations retain journal
  requirements. This does not verify a live installed journal outage.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py`
  passed **142/142** in 14.67 seconds. Backend-double cases cover plan/task
  retrieval and mutations, checkpoint schema/CAS, memory and negative
  knowledge, leases, blackboard, pubsub, swarms, receipts, budgets, and
  retired/schema-gap action rejection. This proves MCP forwarding and response
  contracts, not actual shared live task state or cross-process coordination.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py` passed
  **149/149** in 146.17 seconds. Isolated cases cover work-order inventory and
  submit, permission/validation boundaries, model-output uncertainty, edit and
  validation retries, deadline/cancellation propagation, rollback, scoped
  review receipts, worker lifecycle, HTTP dispatch and stale receipt rejection.
  Model/backend outputs are simulated; no live bounded-work submission or
  arbitrary-repository result quality was tested.
- A fresh read-only `local_ai_status(detail="brief")` call returned Hub 8.2.1
  online, Ollama online, `active_model=null`, hardware profile `high`, nominal
  VRAM pressure, and `gpu_admission_state=background_lease`. VRAM telemetry was
  stale with a sample pending. Thirteen capabilities were advertised available
  with grey qualification state. This is readiness metadata only; no inference
  or physical device placement was attempted.
- Artifact follow-up command
  `python -B -m pytest -n 0 -q tests/test_artifact_review_bundle_list.py
  tests/test_artifact_projection_contract.py tests/test_artifact_id_hint.py
  tests/test_artifact_ttl_listing.py tests/unit/test_artifact_multi_slice.py
  tests/unit/test_artifact_direct_file_slice.py` completed **41 passed, 1
  skipped** in 7.30 seconds. Listing/cursor/TTL, bounded projections, copy
  hints, multi-slice offsets and workspace path containment passed. Symlink
  escape skipped because Windows symlink creation lacked privilege; that
  specific runtime path remains unverified.
- One current live read-only `local_ai_artifact(action="list")` call returned
  `success=true` and 20 metadata rows. No total or continuation cursor was
  included, so complete artifact inventory is not established. No unrelated
  review artifact payload was opened.
- Evidence command `python -B -m pytest -n 0 -q tests/test_evidence_contract.py
  tests/test_evidence_contract_root_snapshot.py tests/unit/test_evidence_merge.py
  tests/unit/test_evidence_edge_cases.py tests/unit/test_evidence_batch.py`
  completed **43 passed, 1 skipped** in 2.84 seconds. Provenance/root scope,
  atomic batch persistence, stale evidence, merge lineage, corruption
  redaction, and path containment passed. Symlink retarget test skipped because
  this Windows host could not create the required file symlink.
- `python -B -m pytest -n 0 -q tests/test_diagnostics_real_http_export.py
  tests/test_audit_output_artifact_roundtrip.py
  tests/test_release_snapshot_diagnostics.py` passed **7/7** in 2.34 seconds.
  Isolated HTTP export produced an encrypted, redacted installation archive
  without another project's private source; audit output survived compaction
  and paged reads, while incomplete capture did not publish a complete pointer.
  Release snapshot checks covered strict named status and blocking stages.
  No installed diagnostics export was performed.
- `python -B -m pytest -n 0 -q tests/test_async_coordination_reliability.py
  tests/test_async_job_corrupt_result_regression.py
  tests/unit/test_async_job_replay_policy.py` passed **20/20** in 5.09 seconds.
  Isolated cases cover unknown-outcome no-replay, stale completion cleanup,
  stuck-job reclamation, corrupt stored results and lease ownership. This
  validates injected local failures, not real provider/network interruption.
- `python -B -m pytest -n 0 -q tests/test_preprocess_single_pass_ingest.py
  tests/test_preprocess_full_code_index.py
  tests/test_preprocess_root_content_freshness.py
  tests/test_preprocess_project_availability_projection.py` passed **25/25**
  in 9.13 seconds. Temporary projects covered one-pass reads/AST deferral,
  cache invalidation, bounded full Code Index steps, late-symbol coverage,
  per-file budget fairness, same-stat source freshness and missing checkout
  projection. No live registered-root inventory or model enrichment was run.
- The serial broad HTTP-fast run terminated **4,270 passed, 1 failed, 6 skipped,
  24,243 deselected, 6 subtests passed** in 31:46, exit 1, with one
  `StarletteDeprecationWarning`. Its sole failure was
  `tests/test_operational_api_contracts_t18_candidate.py::test_telemetry_report_caps_high_cardinality_groups`, where `latest-use` was
  absent from `by_model`. After the run and after confirming no other test/build
  was active, the exact node passed **1/1 in 2.00s** before any change, so the
  broad-only failure did not reproduce in isolation. Read-only inspection found
  report SQL ranks by call count then model; `latest-use` has two calls while
  each other model has one. The test had ignored the durable result of
  `store.flush(2.0)` after 782 event writes. It now asserts
  `store.flush_status(2.0)["durable"]` and includes writer status on failure;
  the exact node then passed **1/1 in 1.68s**. This improves the oracle but does
  not establish the cause of the earlier broad-run `StopIteration`; no
  telemetry production change was made and broad suite was not rerun.
- A later live readiness snapshot reported Hub 8.2.1 and Ollama online,
  `active_model=null`, hardware profile `high`, GPU admission available, and
  nominal VRAM pressure. Telemetry was available and fresh (`stale=false`,
  `sampling=false`); 13 capabilities were advertised available but had grey
  qualification. This is readiness only; it proves no inference, quality, or
  physical device placement.
- The latest `local_ai_status(detail="brief")` response (`req_87ce3014e3e3`)
  was explicitly stale and degraded (`status_age_ms=31726`, `terminal=false`,
  `retryable=true`) despite reporting `active_model=mimo-v2.6:9b-q4_K_M`, GPU
  admission available, nominal VRAM, and fresh VRAM telemetry. Treat the
  active-model field as unconfirmed; the identical status request was not
  repeated.
- `python -B -m pytest -n 0 -q tests/unit/test_rag_embedding_outcomes.py
  tests/test_rag_search_deadlines.py` passed **61/61 in 4.52 seconds**.
  Fixtures cover ambiguous embedding outcomes, refusal to publish or repeat
  unconfirmed work, FTS/semantic deadlines, cancellation, and lexical fallback
  outcome preservation. Live RAG data, retrieval quality, cross-process
  cancellation, and device placement remain unverified.
- `python -B -m pytest -n 0 -q tests/test_rag_quality_contract.py` passed
  **32 tests, 1 skipped in 9.11 seconds**. Temporary stores cover embedding
  failure fallback, deterministic ties, bounded metadata, reranker fallback,
  and relevance fixtures. The skipped case requires `RAG_BENCHMARK=1`, so live
  retrieval latency and memory use were not measured; no live corpus was read.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "mcp_rag_ingest or diagram_ingest or document_ingest"` passed **26 tests**;
  28 were deselected, 14.22 seconds. Temporary fixtures cover explicit MCP
  ingest inputs, document/diagram size bounds, path identity, and publish
  failures. No live RAG index or user file was read or modified.
- Live artifact pagination found a metadata mismatch: `local_ai_artifact.list`
  reported `size_bytes=0` for a non-empty text review artifact; `get` reported
  4,962 characters and returned bounded pages, and `slice` returned the
  requested offsets. Fixed `ArtifactStore.list()` to fall back to SQLite
  UTF-8 byte length when stored size is null/zero, preserving nonzero binary
  sizes. `tests/test_artifact_ttl_listing.py` passed **1/1**; the serial TTL,
  review-bundle list, and binary-artifact cohort passed **50/50 in 9.74s**.
  The live installed Hub was not restarted, so post-fix live metadata remains
  unverified.
- Read-only `local_ai_coord(action="leases")` returned two active path leases
  for `src/local_ai_hub/project_identity.py` and `tests/test_project_identity.py`
  (`req_0cf4649f05f9`). These paths remain untouched. Read-only
  `gpu_reservation_status` returned `reservation_present=false`, `state=free`,
  and no blocking capacity leases (`req_de2c3c59ad9d`). This does not prove a
  model is active or authorize inference; no reservation was changed.
- Read-only `local_ai_task(action="evaluation_report", evaluation_days=7)`
  returned a complete, non-truncated report (`req_a7880d81aab4`). Window held
  100,006 events and 408 inference events, but both evaluation cohorts had
  zero records/tests and zero quality evaluations, with `matched_tasks=0` and
  gate verdict `hold` (`insufficient_evidence`). This verifies aggregate
  reporting only; recorded inference events do not prove successful inference,
  quality, or device placement.
- Live `local_ai_coord(action="task_list", query="Local AI Hub", status="active",
  limit=1, response_profile="compact")` returned one `active` task with
  explicit paging metadata (`req_82f233f1cb1b`). Minimal profile omitted task
  rows, so compact profile was needed for evidence. A prior `status="in_progress"`
  query did not match the project's status vocabulary; that result was caller
  misuse, not an established filter defect. `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k task_list` passed **2/2**
  (140 deselected, 4.06s), covering status/owner/query and pagination forwarding.
- `python -B -m pytest -n 0 -q tests/test_desktop_evaluation_report.py
  tests/test_operational_mode_http.py -k "evaluation or safe_agent_api_reads"`
  passed **16/16 in 1.27 seconds** (34 deselected). Fixtures verify report
  window capping, incomplete/unavailable states, and evaluation HTTP dispatch
  through the maintenance/gaming operational-mode gate. They do not populate
  matched evaluation cohorts or prove live inference quality.
- Read-only source trace found `preprocess_status.py:899` emits `last_error`
  alongside `last_error_short`. Desktop `records.rs:936` uses raw `last_error`
  to classify error when status is absent; `records.rs:971` uses it as final
  visible detail fallback after `last_error_short` and `active_detail`. This
  is a real consumer dependency on field presence and potentially raw text;
  sanitization/removal needs a coordinated UI contract. No source was changed
  here, so path-bearing error rendering remains unverified.
- `cargo test --manifest-path desktop/Cargo.toml
  records::tests::project_state_preserves_preprocessing_status_priority -- --exact`
  passed **1/1**. Existing desktop fixture confirms a recovered project does
  not display retained historical errors. It does not test path-bearing text
  in an active error detail, so it does not close the privacy gap above.
- Live `local_ai_repo(action="profile", root="C:\\Users\\Adam\\.local-ai-hub")`
  returned language, manifest, available-tool, CI, and suggested-command
  inventory (`req_52f82ab2f542`). This verifies the profile route only;
  suggested pytest, Ruff, mypy, Cargo, and dotnet commands were not run and do
  not count as validation evidence.
- Live `local_ai_artifact(action="source")` returned the requested document
  range 1–6 over two pages, preserving one `file_sha256` and finishing with
  `next_offset=null`. `complete=false` reflected a
  bounded range rather than the whole 570-line file. The serial source-slice
  cohort passed **23 tests, 2 skipped in 4.58s**; both skips require host
  symlink creation, denied on Windows with `WinError 1314`. Root/path and hash
  paging are covered; symlink escape behavior remains unverified on this host.
- Current live `local_ai_rag(action="list")` reported **44 workspaces**.
  `limit=10` with a 768-token response budget returned only 2 entries and
  `truncated=true`; reducing page size to 2 returned complete pages at offsets
  0 and 2, each with two unique entries and the same total. This verifies
  small-budget pagination for these pages, not complete enumeration of all 44
  workspaces or any workspace contents.
- `python -B -m pytest -n 0 -q tests/test_t11_rag_ingestion_contract.py -k
  "docset_rejects_empty_names or mcp_rag_ingest_requires_explicit_input"`
  passed **3/3** (51 deselected, 3.48s). Fixtures verify empty docset names
  and missing explicit ingest input are rejected before indexing/search
  backend calls. They do not prove successful live docset indexing/search.
- `python -B -m pytest -n 0 -q tests/test_rag_work_operation_acceptance.py`
  passed **16/16 in 3.90 seconds**. Mock backend cases cover successful and
  rejected RAG index/search/docset/ingest routing and bounded-work
  submit/status/wait/get forwarding, including closed scope and timeout fields.
  No live work job was submitted or consumed; actual local worker output,
  repository mutation, review, rollback, and job lifecycle remain unverified.
- `python -B -m pytest -n 0 -q tests/test_work_orchestrator.py -k
  "missing_scoped_review or validation_failure_uses_bounded_repair or
  cancel_after_receipt_collection or continuation_rejects_unknown_outcome"`
  passed **4/4** (145 deselected, 15.01s). Fixtures verify patch retention when
  scoped review is absent, bounded repair after validation failure, receipt
  preservation plus rollback on cancellation, and no mutation after an
  unknown continuation outcome. These are isolated state-machine checks; no
  real bounded-work job or provider was run.
- Bounded-work schema checks passed **3/3** in
  `tests/test_operation_contracts.py` (123 deselected); `tests/test_feature_surface_parity.py`
  passed **9/9 in 6.15 seconds**. These verify canonical input names,
  action-specific required fields, response-budget bounds, and tool/action
  exposure parity across feature gates. No live submit was attempted and no
  worker lifecycle evidence was added.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "local_ai_coord_task_get or local_ai_coord_task_checkpoint or
  task_checkpoint_rejects or local_ai_coord_task_transition or
  local_ai_coord_task_complete or local_ai_coord_task_rollback"` passed
  **13/13** (129 deselected, 10.85s). Mock/temporary backends verify task get,
  canonical checkpoint payload, transitions, completion, rollback, and invalid
  input rejection. This proves MCP forwarding and local state contracts, not
  current shared Agent OS task state or cross-process recovery.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "memory_find or memory_get or negative_knowledge_find or
  negative_knowledge_preview"` passed **9/9** (133 deselected, 5.05s).
  Mocked routes verify scoped memory lookup/read and negative-knowledge query
  and preview serialization. No live durable memory or incident record was
  mutated; shared-state visibility and cross-process persistence remain open.
- A live `pubsub_poll` probe used unsupported `cursor`; the Hub returned
  terminal 400 with allowed fields `after_seq`/`after_ts`. No poll occurred and
  no message was read. Corrected read-only call on a unique empty topic with
  `after_seq=0`, `limit=1` succeeded (`req_7e07a5f396de`): `count=0`, cursor 0,
  `durable=true`, `has_gap=false`, `has_more=false`. Source and fixture
  inspection confirmed canonical forwarding;
  `python -B -m pytest -n 0 -q
  tests/test_mcp_coord_operation_acceptance.py -k pubsub_poll` passed **1/1**
  (141 deselected, 3.52s). Existing-message delivery and cross-process replay
  remain unverified.
- `python -B -m pytest -n 0 -q tests/unit/test_pubsub_bounded_lifecycle.py
  tests/unit/test_coord_board_pubsub_canonical_inputs.py` passed **49/49 in
  6.04 seconds**. In-memory/local fixtures cover canonical sequence/timestamp
  filters, bounded pages, durable replay, stale cursor gaps and falsey-message
  preservation. They do not prove cross-process live delivery or consumer
  acknowledgement behavior.
- Lease lifecycle fixtures passed **9/9** in the MCP coordinator selection
  (138 deselected, 4.55s) and **5/5 in 3.34s** in
  `tests/unit/test_lease_check_path.py` plus
  `tests/unit/test_lease_drive_relative_root.py`. They cover claim/list/renew/
  release forwarding, root filtering, TTL expiry, writer conflict projection,
  and drive-relative root rejection. These use mock/temporary stores; no live
  lease was claimed, renewed, or released.
- `python -B -m pytest -n 0 -q tests/test_mcp_coord_operation_acceptance.py -k
  "blackboard_get or retired_global_blackboard_list"` passed **2/2**
  (140 deselected, 4.29s). Fixtures verify root-bound board/section forwarding
  and rejection of the retired global list. No live board was queried because
  no current board identity was established; historical IDs were not reused.
- Desktop token-efficiency logic is shared by `desktop/src/summary.rs` and
  Home Overview Usage in `desktop/src/views/home_global.rs`. Both use the
  selected pricing profile for the cost estimate. Overview renders a compact
  Conservative/Modeled table with signed Total, Input, Output, and Cache rows;
  a note states that conservative total includes input/output only because
  strict cache is unknown, while modeled total includes modeled cache.
  Assumptions render as a short human-readable block, and heuristic values are
  explicitly not billed savings. Missing accounting remains unknown. Backend
  telemetry is unchanged.
- Focused Home Usage render test `overview_prices_recorded_and_modeled_tokens_using_the_same_selected_profile`
  passed **1/1** after exact-label tightening; the incomplete-data bilingual
  test `overview_keeps_token_scenario_when_scenario_cost_is_unavailable`
  passed **1/1** in English and Czech. The tests exercise wide/compact egui
  frames, selected pricing, signed channel rows, unknown conservative cache,
  and readable assumptions. Earlier four summary
  `token_efficiency` tests passed **4/4**; that filter predates the shared
  Overview table layout. The synthetic native section review passed **1/1**;
  the 837 px wide capture at 1,200 px height shows all four rows, readable
  assumptions and the heuristic/billing caveat. The wider capture is limited
  by the host window height and cuts off the final caveat. A follow-up wheel
  event attempt produced top-identical images and timed out with `all section
  screenshots captured`; normal-height scroll behavior is unverified. Installed
  interaction and live telemetry remain unverified.
- `cargo test --manifest-path desktop/Cargo.toml token_efficiency --
  --nocapture` passed **4/4** (1,325 filtered out; 18.22s compile, 0.11s test).
  Assertions inspect both AccessKit text and actual egui painted text. Tests
  cover visible cost recalculation across two selected pricing profiles,
  signed channel rendering, incomplete/missing accounting, unknown strict
  cache, explicit zero handling, and Czech labels. The first targeted attempt
  had one brittle exact-float assertion; it was changed to a 1e-12 tolerance
  and the full four-test filter then passed. `git diff --check` passed for the
  two desktop files. No install or service restart occurred; installed UI and
  live telemetry binding remain unverified.
- The serial broad HTTP-fast pytest run later reported exit 1: **4,270 passed,
  1 failed, 6 skipped, 24,243 deselected, and 6 subtests passed** in 31:46.
  Its sole failure was
  `tests/test_operational_api_contracts_t18_candidate.py::test_telemetry_report_caps_high_cardinality_groups`, where `latest-use` was
  absent from `report['by_model']`. The UI owner later reported the exact test
  passing after adding a durable `flush_status(2.0)` assertion. No post-fix
  broad rerun or candidate identity for the original broad run is recorded
  here, so neither result establishes current broad-suite acceptance. A
  separate DRD-OS Cargo test was active after the focused desktop run and was
  left untouched.

## Candidate-bound follow-up — 2026-12-22

- On `master` HEAD `8649e5b73ab141836330957a65d64410159c2baa`, the current
  desktop archive receipt includes the encrypted-archive sensitivity warning
  in English and Czech. The async receipt auto-open path checks the originating
  scope and view before exposing the password controls. The focused archive
  result suite passed **19/19** on this candidate. Current source SHA-256 values
  are `8ed3b94623ebfb76d7850e3bbeece8a1aeaba4f9cb02b0aeb4d2f5f15c556426c`
  (`archive_results.rs`),
  `43e1780fe1c2f700175dd14f6a2515c4eaed784577103b4c651227da127f5e11`
  (`archive_results_tests.rs`), and
  `719204e033246144fc038d2e5d75be7c50c7b29e8d16fa1182fc918d3a905a07`
  (`i18n/archive_results.rs`). Scoped `git diff --check` passes. This closes
  the tested warning and originating-view receipt slices only; installed
  authenticated-session privacy, live download/import acceptance, and native
  visual acceptance remain open.

## Candidate-bound follow-up — 2026-12-22 (F12 console reachability)

- On `master` HEAD `8649e5b73ab141836330957a65d64410159c2baa`, reachability now
  resolves declared `[project.scripts]` targets in the repository root,
  configured setuptools source root, or `src`, and seeds the exact top-level
  synchronous function symbols. Missing or unsupported targets make the result
  incomplete. File entrypoints and the report shape remain supported.
- `python -B -m pytest -n 0 -q -p no:cacheprovider
  tests/unit/test_reachability_analysis.py` passed **5/5**. This includes
  configured `src` layout, all current project console-script declarations,
  unresolved-target incompleteness, and existing file-entrypoint behavior.
  `python -B -m pytest -n 0 -q -p no:cacheprovider
  tests/test_package_entrypoint_symbols.py` passed **5/5**. Documentation
  validation passed **134 maintained Markdown files, 0 errors**.
- Candidate source hashes: `pyproject.toml`
  `1d6fd925bd478ab1b2bd2b87fcbc0e03e831e56565f0a54dadf7906c0343e22e`,
  `src/local_ai_hub/deterministic_search.py`
  `99bf080b27b875214b00dd88d62ba1a8566f7c8473323d6aaba7b94dabbd2cd1`,
  `src/local_ai_hub/reachability_analysis.py`
  `10dca106adb30cceb3c0b3d1a1495b827c0d70141fe1d678b270a3fb2a153d7d`, and
  `tests/unit/test_reachability_analysis.py`
  `9ef5563a9232728a3461780d320237115e96b095befda4f7bae705177c31a409`.
  Scoped `git diff --check` passes. The existing `task_canonical_cleanup`
  board item remains `in_progress`; its next action now calls for a stable
  candidate followed by wheel-migration and broad HTTP-fast checks with
  pre/post candidate guards. This closes the console-symbol reachability gap
  only; package/provider parity, installed surfaces, wheel migration, and broad
  suite acceptance remain open.

## Candidate-bound follow-up — 2026-12-22 (GPU reservation status lifecycle)

- On `master` HEAD `8649e5b73ab141836330957a65d64410159c2baa`,
  `gpu_reservation_operation(action="status")` is observational and no longer
  calls `reap_expired()`. Scheduler lifecycle cleanup remains in
  `scheduler_snapshot()`; status retains its `reaped=false` response field.
- Five focused tests passed, including a new regression proving an expired
  external reservation remains present after status, plus existing expired
  internal-fence and consented-release checks. Scoped `git diff --check`
  passed. Candidate source hashes are `d9915d3df5a57ede6a02af5e829a0aca32d6c5eff8f0f2d36b914324a263e298`
  (`src/local_ai_hub/scheduler.py`) and
  `0a189e942aecc212d513ac64e306878355376c5d440f17ff9e6601995dbe5d2f`
  (`tests/test_gpu_capacity_lease.py`).
- This closes the candidate status-mutation slice only. The installed Hub and
  its expired internal GPU fence were not changed or released; stale internal
  fences still fail closed pending explicit operator resolution.

## Candidate-bound follow-up — 2026-12-22 (expired internal fence diagnosis, not validated)

- `gpu_reservation_operation(action="status")` now marks an expired active
  internal Hub fence with `manual_intervention_required=true` and reason code
  `expired_internal_fence_requires_operator_resolution`. Status remains
  observational: it does not release or reap the fence.
- Added a focused regression asserting the reason and that the same fence stays
  present. No pytest, build, install, or live GPU action ran. AST parsing and
  scoped `git diff --check` passed.
- Current dirty candidate is bound to HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`: `24d28900f22b6d0683851cc66e0cdc07fed4639d5bc994d7cfd6f68772f2f821`
  (`src/local_ai_hub/scheduler.py`) and
  `1108d30ad3f1bde838d2be3a9e928fcb5bc19b372f52b47d249c74e50f3491fd`
  (`tests/test_gpu_capacity_lease.py`). Runtime behavior and operator-facing
  recovery remain unverified; do not treat this as closure evidence.

## Candidate-bound source review — 2026-12-22 (supervisor runtime health hysteresis)

- Current dirty `Supervisor.run()` records the first failed post-start health
  probe, keeps a live child during `unhealthy_grace_seconds`, clears the timer
  on recovery, and recycles only after the grace expires. Cold startup uses its
  separate startup deadline.
- Current dirty tests cover one transient runtime failure followed by recovery
  and a slow successful startup followed by runtime recovery. Both paths are
  deterministic fake-clock cases. No equivalent regression was found for a
  continuously unhealthy ready child crossing the runtime grace and then being
  gracefully reaped before respawn. The existing restart test exercises startup
  failure, not this runtime path.
- These three files were already dirty and were not edited. Tests were not run.
  This is source/test review, not runtime acceptance.
- Candidate evidence is bound to master HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`: `bc239151410f42a2e49bcb99868fc82b7e44c499aaba1409e32977a3f8d1e321`
  (`src/local_ai_hub/supervisor.py`),
  `6c9698391bc967f0e6110a3274093f203b502acfc2b6d332784c1c62bfaed2e9`
  (`tests/test_supervisor_interruptible_waits.py`), and
  `fc5b9d19a8621df1bb9f6c8f3e1900860c1c671fd5d1cca7580ffba086f10a36`
  (`tests/test_shared_runtime_security_lifecycle.py`).

## Candidate-bound source review — 2026-12-22 (IOCP watcher overflow and worker failure)

- Current dirty `iocp_file_watcher.py` publishes `rescan_required` on a
  successful zero-byte completion, publishes `watcher_error` on failed
  completion, and attempts to re-arm. Unexpected worker exceptions now also
  publish `watcher_error`, allowing projection consumers to fail closed rather
  than trust a cache after a silent worker exit.
- The Agent OS projection-generation cache is a direct Windows
  `IOCPFileWatcher` consumer: `_create_projection_watcher()` starts the watcher
  and `_ProjectionGenerationWatch._on_event()` invalidates on both control
  events. The preprocessing watchdog is a separate consumer path.
- Current focused tests cover zero-byte and failed completions, later normal
  delivery, and synthetic unexpected worker exit. AST parsing and scoped diff
  checks passed; no pytest ran. This remains unvalidated working-tree code.
- Candidate hashes: `f14414caf0916a6d7fd8e2baf907852892ec39a3648f4380c7f4284bde1161cf`
  (`src/local_ai_hub/iocp_file_watcher.py`),
  `7a451a55f62489f3ca3aff5283dfcb170ba315c20a73592266a99834bf2a3036`
  (`tests/test_iocp_file_watcher.py`), and
  `51646bc46b3fbf754ce7f8f378c621dca0961be39edb3d08e8285a6cfb2dbf4d`
  (`src/local_ai_hub/repo_agent_state.py`).

## Candidate-bound source review — 2026-12-22 (GPU and CPU coexistence)

- `scheduler.status()` reports `background_allowed=false` while an external
  GPU reservation or capacity-sharing lease is active. The preprocessing CPU
  loop has a separate admission path: when the GPU/background gate is closed,
  it may continue only CPU-index phases after `background_cpu_admission`
  accepts the measured CPU and memory request.
- Current `CPU_INDEX_PHASES` are `inventory`, `hash`, `code_index`,
  `deterministic`, and `lexical`. This supports bounded CPU indexing under a
  GPU fence; it does not prove that other preprocessing or model phases
  continue, or establish live runtime behavior. No test or inference was run.
- Source hashes: `d9915d3df5a57ede6a02af5e829a0aca32d6c5eff8f0f2d36b914324a263e298`
  (`scheduler.py`),
  `bfdfcfdcb27782d6f8a66106113c72f9abd003fb05a337a1bba4004971fc4b98`
  (`preprocess_scheduler.py`), and
  `9a66a22ccc9d21655aec76ccb840f3661f8fda07459db5eed0982b7930423010`
  (`preprocess_controls.py`). Adaptive coexistence remains only partially
  verified at source level.

## Correction — production preprocessing watcher path

- `ProjectPreprocessor` starts `_fs_watcher_loop` directly; that loop uses
  `watchdog.observers.Observer`. Indexed callers show the separate
  `PreprocessWatchdogDaemon` has no production caller, and its IOCP backend is
  therefore not the live preprocessing watcher. The dirty IOCP overflow patch
  and fake-completion test do not close production overflow recovery.
- The production loop degrades `_watcher_active` on setup/refresh errors; the
  scheduler then resumes periodic inventory selection. Whether the configured
  watchdog observer detects and recovers from Windows notification overflow
  remains unverified. No test, build, install, or live service action was run.
- Source hashes: `2717dab7e88fe7562d177f7504b70b7700627f5db1d006320af2545f30de77d4`
  (`preprocess.py`),
  `bfdfcfdcb27782d6f8a66106113c72f9abd003fb05a337a1bba4004971fc4b98`
  (`preprocess_scheduler.py`), and
  `daa71e2c29191ce56139b6ae59cb213d2b45d8a1cc96d25dad1c24ae947783fe`
  (`preprocess_watchdog.py`).

## Production overflow gap — Watchdog dependency and root recovery

- `pyproject.toml` pins `watchdog>=4,<7`. Watchdog 7.1.1 added Windows
  `EventsLostEvent` dispatch to `FileSystemEventHandler.on_events_lost()` when
  `ReadDirectoryChangesW` overflows ([7.1.1 changelog](https://github.com/gorakhargosh/watchdog/blob/v7.1.1/docs/source/changelog.rst)).
- The production `_Handler` defines only `on_any_event`; it has no
  `on_events_lost` implementation. Its normal callback ignores non-file event
  kinds. `notify_path_changed` accepts only created/modified/deleted/moved
  watch events and filters changes through file relevance, so passing the root
  itself is not a full-root recovery mechanism.
- Required source work: expose overflow from an eligible Watchdog version and
  add a bounded, root-scoped inventory/reconcile path. Dependency/API and
  preprocessing files are already dirty; no edits or tests were made here.
  Hashes: `1d6fd925bd478ab1b2bd2b87fcbc0e03e831e56565f0a54dadf7906c0343e22e`
  (`pyproject.toml`),
  `bfdfcfdcb27782d6f8a66106113c72f9abd003fb05a337a1bba4004971fc4b98`
  (`preprocess_scheduler.py`), and
  `3f52c23a1f7221db77ea5203a990928264b56f55b44a81b3eb77fade9a5b1e32`
  (`preprocess_registry.py`).

## Source-level acceptance criterion for overflow recovery

- The project pin currently excludes Watchdog 7.1.1, so the production observer
  cannot receive its new lost-event callback under the declared dependency
  range. Even after upgrading, production must implement
  `on_events_lost()` and queue a durable root inventory. The existing
  `notify_path_changed()` path is file-scoped and filters an event by file
  extension; passing the watched directory does not request subtree recovery.
- Acceptance must prove: overflow callback reaches the registered project;
  one root inventory is queued despite concurrent duplicate loss events;
  deleted and edited files reconcile; watcher re-arms; CPU/RAM admission still
  bounds work while GPU is reserved. Runtime, dependency installation, and
  these regression cases remain unverified.
- Existing `_next_cpu_project()` recovery only converts a nonempty in-memory
  dirty-root set to `phase='inventory'` when the database row is already
  `status='complete', phase='complete'`. It does not cover a project currently
  running another phase, and the dirty-root marker itself is not durable until
  that write succeeds. Overflow recovery therefore needs a persistent,
  generation-aware request that survives an in-flight step without unpausing a
  project or losing the request to that step's later status write.

## Candidate implementation — 2026-12-22 (not validated)

- Raised both declared Watchdog constraints to `>=7.1.1,<8`, where Windows
  lost-event dispatch is exposed. Production `_Handler.on_events_lost()` now
  requests full-root inventory for its registered root.
- Added persistent request/completed generations to `projects`. Overflow
  requests increment the request generation, preserve paused roots, and do not
  overwrite an active phase. The scheduler redirects at the next phase
  boundary; inventory acknowledges only the generation captured at scan start,
  so a loss during inventory remains pending. Completed roots with a pending
  generation are requeued after restart.
- Added focused regressions for synthetic production callback dispatch, loss
  during inventory, paused-root preservation, writer failure retry, and legacy
  project-table migration, completed-root recovery from a pending generation,
  and scheduler redirection when an already-selected active-phase row becomes
  stale after a lost-event request. Pytest and dependency installation have not run. A
  no-import AST parse passed for six changed Python files; final
  `git diff --check` exited 0.
- If the watcher callback cannot write SQLite, it retains the root in an
  in-process pending map; the scheduler retries persistence. That fallback is
  not durable until the write succeeds and remains an explicit failure-path
  limitation.
- This is working-tree code only. Watchdog runtime dispatch, legacy database
  migration, repeated-overflow coalescing, and CPU/RAM bounded recovery remain
  unverified. Do not treat this section as closure evidence.
- Candidate was reviewed on `master` at HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`; these hashes bind current edited
  files, not a clean commit: `c0716053f5dbc0effdecbbf076508720595c805d09a2c365c3c16fc7a1dac455`
  (`pyproject.toml`), `af41adb4bfb0ace6f31f07d8d630c486a716c01d218c01385b1f90cb2d743bc2`
  (`requirements-core.txt`), `b54e376f33b2946a1786c75bab9242c8cb2e19169d7566a7f4a5d546cd2f750d`
  (`preprocess.py`), `88f5f1d2fdf6e5f7a51683d168b61374b974b059fa821da16ff9c9fe7c79624c`
  (`preprocess_registry.py`), `2fbee5e053b20d9ee9c9549de082d64df266cd39602663e51a2376119f986660`
  (`preprocess_scheduler.py`), `336c8c4f1aac39d5ebcd005954db69fe450b22a93a7aac2ce7bb8453d1c52fc8`
  (`preprocess_storage.py`), `f4f521feda30d73ff0744b85d146a67f564c26d65e6dbfe50a52b968125fc2e3`
  (`preprocess_inventory.py`), and `b0c9ee99f5d98af5f96336b06bf512400a741a08a73a960d6d5208f29fd0356c`
  (`test_preprocess_inventory_cache_identity.py`).

## Candidate-bound source review — 2026-12-22 (console reachability WIP)

- The current dirty tree now has `[project.scripts]` resolution in
  `deterministic_search.py`, symbol seeding in `reachability_analysis.py`, and
  three focused regression cases. The new tests were not run; a no-import AST
  parse passed for all three files.
- Source resolution checks only `<module path>.py`; it does not check a
  package target's `<module path>/__init__.py`. Such targets become incomplete
  even when their callable exists. The fixture set has no package-shaped
  target. This finding is a source review only, not a defect confirmation for
  any existing Local AI Hub script.
- `deterministic_search.py` also contains broader dirty edits outside this
  reachability slice. I left both source and test files untouched in this
  review to preserve that work.
- Candidate file SHA-256: `99bf080b27b875214b00dd88d62ba1a8566f7c8473323d6aaba7b94dabbd2cd1`
  (`deterministic_search.py`),
  `10dca106adb30cceb3c0b3d1a1495b827c0d70141fe1d678b270a3fb2a153d7d`
  (`reachability_analysis.py`), and
  `9ef5563a9232728a3461780d320237115e96b095befda4f7bae705177c31a409`
  (`tests/unit/test_reachability_analysis.py`).

## Live receipt — explicit expired GPU reservation release — 2026-12-22 14:07 UTC

- Adam explicitly approved releasing generation
  `b5353ec7743f44c5b69ca8b7b5e47d7a` at 2026-12-22 14:21:59 CET. Before
  mutation, Local AI Hub 8.2.1 status was online and not degraded; its GPU
  admission state was `external_reservation` (`req_db48e3fc890c`). The supported
  reservation status confirmed the exact generation, owner `hub-scheduler:1624`,
  state `active`, `expired=true`, and zero blocking capacity leases
  (`req_a0486fef6292`). Host process check found PID 1624 absent. The live
  `/api/live/status?light=1` read returned `degraded=false`, empty active model,
  `inflight=0`, `queued=0`, and background GPU `active=0`, `lease=false`.
- The exact `gpu_reservation_release` action used consent and Adam's specified
  audit reason; it returned `success=true`, `mutation_applied=true`
  (`req_b0e585ef6796`). Independent status readback no longer showed the
  approved generation. It showed a distinct new active, unexpired reservation
  `45189d73f55a4c8daa9ae5ebe90d4e4f`, owner `embedding:2704:60440`, with zero
  blocking leases (`req_ad7f4b14f5de`). That new generation was left untouched;
  no claim is made that the system is currently reservation-free.
- No process was stopped, no service restarted, and no broad release action was
  used. This closes only the explicitly approved stale-generation release, not
  the broader GPU lifecycle, coexistence, or end-to-end audit.

## Candidate-bound source review — task projection warm generation cache

- Current dirty `TaskStore.list_tasks()` calls
  `ensure_agent_state_projection_current()` on scoped reads. The projection
  generation path has a Windows watcher cache: a warm unchanged generation
  returns without repeating canonical JSON `lstat`s; a watcher invalidation
  forces a full generation scan. If watcher setup or operation fails, the
  source falls back to full scans.
- Added unrun regressions for the cache helper and actual scoped
  `TaskStore.list_tasks()` page calls. They assert no additional canonical
  identity reads on a warm second page and four concurrent warm page calls, a
  fresh scan after a synthetic direct edit notification, and repeated full
  scans after `watcher_error`. A scan-race regression delivers a direct edit
  while generation identities are being read, requires one full retry, then
  confirms the final generation is warm-cached. The helper-level test also
  checks initial and invalidated scan counts.
- Native watcher runtime dispatch through the projection cache and sustained
  workload latency remain unverified. Pytest was not run; the O(n) task-list
  acceptance gap stays open.
- Candidate evidence is bound to master HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`: `51646bc46b3fbf754ce7f8f378c621dca0961be39edb3d08e8285a6cfb2dbf4d`
  (`src/local_ai_hub/repo_agent_state.py`),
  `436da7f7a96c023f39c0c23c0165128b805c41647618adfd87daf2528226ff45`
  (`src/local_ai_hub/agent_task_core.py`), and
  `88a6e17609935184733a2457fb5647dd4e2c829edfda187704e3643ddb02829e`
  (`tests/test_cold_task_reads.py`).

## Candidate-bound source fix — Python console-script package targets

- Console-script resolution now recognizes both `<module>.py` and
  `<module>/__init__.py` under configured source roots. When both forms exist,
  both are seeded conservatively so dead-code output does not mark a possible
  runtime target unreachable.
- Added a focused `pkg.cli:main` package fixture with a transitive helper and
  unused function. The expected result requires a complete report, package
  `__init__.py` entrypoint, and only the unused function as unreachable.
- Added a second fixture where both `pkg/cli.py` and
  `pkg/cli/__init__.py` exist; it expects both conservative roots to be kept.
- Added a fail-closed fixture where one matching form lacks the declared
  callable; it requires `complete=false` and the console-entrypoint warning.
- Added a package `__init__.py` fixture with setuptools `package-dir = "src"`
  to cover package resolution through configured `src` layout.
- Source review confirms each matching form must define the declared top-level
  callable exactly once; a missing or duplicate callable records an
  entrypoint error and keeps the overall report incomplete.
- Current candidate documentation check passed: `python -B tools/check_docs.py`
  checked 134 maintained Markdown files with 0 errors. This validates document
  consistency only; it does not replace reachability tests or runtime proof.
- Both changed Python files passed no-import AST parsing and scoped
  `git diff --check`. Focused pytest was not run; package/module import
  precedence and current-candidate behavior remain unverified. Indexed
  `review_diff` was accepted asynchronously as job `33a8392d0ce6461f8c684e198fc65f49`;
  its result is not yet available and is not treated as passing evidence.
- Candidate is dirty working-tree code on `master` HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`, not a clean commit. File hashes:
  `8c67a3a262ea5ef796a34d8ffec06cb79ff94715aa480afc37c3dd87f6fc12c1`
  (`src/local_ai_hub/deterministic_search.py`) and
  `fc1cd2eb6066a6f537db5ef7919f2afaf2ea24d29bab0ec665d96e2f442a946c`
  (`tests/unit/test_reachability_analysis.py`).

## Candidate-bound correction — IOCP lost-completion coverage

- Current `IOCPFileWatcher` handles a successful zero-byte completion as
  `rescan_required` (documented notification-buffer overflow), failed
  completions as `watcher_error`, and rearms the directory read after either
  path. `_ProjectionGenerationWatch` clears its cached generation for both;
  `watcher_error` also forces full-scan fallback.
- The current test file already contains a parameterized fake-IOCP regression
  for zero-byte overflow and failed completion. It asserts the root
  invalidation event, rearm count, and delivery of a later file event. A
  separate test covers unexpected worker exit. This corrects any earlier
  audit wording that said no lost-completion test existed.
- No Windows pytest or real overflow run was performed. AST parsing of both
  sources and the test passed; scoped `git diff --check` passed. These checks
  do not prove kernel dispatch or watcher recovery at runtime.
- Candidate remains dirty `master` HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`. File SHA-256 values:
  `f14414caf0916a6d7fd8e2baf907852892ec39a3648f4380c7f4284bde1161cf`
  (`src/local_ai_hub/iocp_file_watcher.py`),
  `51646bc46b3fbf754ce7f8f378c621dca0961be39edb3d08e8285a6cfb2dbf4d`
  (`src/local_ai_hub/repo_agent_state.py`), and
  `7a451a55f62489f3ca3aff5283dfcb170ba315c20a73592266a99834bf2a3036`
  (`tests/test_iocp_file_watcher.py`).

## Test-selection evidence — reachability candidate

- Hub `affected_tests` was queried for exactly
  `src/local_ai_hub/deterministic_search.py` and
  `tests/unit/test_reachability_analysis.py` (`req_0f8e55611fdb`). It returned
  `selection_complete=false`, `selection_uncertain=true`, confidence `0.5`,
  and `selection_fallback=complete_test_matrix`; the suggested command listed
  many unrelated tests and required multiple runners.
- The response did include `tests/unit/test_reachability_analysis.py`, but it
  did not bind its selection to a candidate revision. Do not treat the broad
  suggested command as the focused acceptance set or as test evidence. The
  task's explicit serial test list remains the validation route.
- The request's project-config digest was
  `51f354d85cfe62d773b1c7e803ce459ef61540276f0afb8d2a5eb2cfce3cb256`. The
  plan board separately showed `master` HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`; the `affected_tests` response
  itself did not provide a source fingerprint.
- Source review of `deterministic_tests.py` confirms the conservative reason:
  `graph_complete` starts false and becomes true only when code-index impact
  returns both success and complete graph coverage. The public selection stays
  incomplete if graph evidence or runner compatibility is uncertain. This
  response is not evidence that a complete narrow selection was found, nor
  enough to claim a selector bug. Source SHA-256:
  `1e2ed25dfb8ede585e781556f3219f9b8580da43258c94ee883f632bd1cf4da6`.

## Runtime GPU reservation status — 2026-12-22

- A fresh `local_ai_coord(action="gpu_reservation_status")` returned request
  `req_016522df570d`: generation `9a0603ff37914a5eb9fd9ee175126aa8`, owner
  `hub-scheduler:2704`, state `active`, `expired=false`, `reaped=false`, and
  no blocking capacity leases. It is distinct from the earlier generations
  recorded in the runtime task.
- The same response reported `expires_at=1797953252.8893888` (about
  `2026-12-22 15:27:32.889 UTC`). The following clock read was
  `2026-12-22 15:28:07 UTC`, after that expiry timestamp. The status response
  was observed before expiry, so `expired=false` was consistent at that read;
  the later clock does not establish the lease's current state. Source review
  at `scheduler.py` confirms expiry is computed as
  `record["expires_at"] <= time.time()` and reported alongside `reaped`.
  Reviewed scheduler SHA-256:
  `72d0eac11829c4c1adea9f60bd1705b838f2de0bfd6afef99dd502175d6733dc`.
  Owner-process liveness remains unverified. No reservation mutation, process
  action, test, build, or inference was performed.
- Candidate checkout remains `master` HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`. Runtime lifecycle and broader
  Hub acceptance remain open pending source review and coordinated validation.

## Runtime GPU reservation readback — subsequent snapshot

- A later fresh `local_ai_coord(action="gpu_reservation_status")` returned
  request `req_6929c22d322d`: `reservation_present=false`, `state=free`,
  `manual_intervention_required=false`, `reaped=false`, and zero blocking
  capacity leases. No reservation mutation was issued.
- This establishes the aggregate status at that read only. It does not tie
  disappearance to generation `9a0603ff37914a5eb9fd9ee175126aa8`, prove that
  its owner exited, or establish which lifecycle path removed it. No current
  GPU reservation is reported by this snapshot; runtime behavior and broad
  Hub acceptance remain unverified.
- Candidate checkout remains `master` HEAD
  `8649e5b73ab141836330957a65d64410159c2baa`.

## Runtime reservation lifecycle source stability

- After the free-state status snapshot, a bounded `scheduler.py` source read
  at SHA-256
  `788e392e0b093ae9f7d2118521688047c704f9d9e602e245500eddaeb29b4704`
  showed the `gpu_reservation_operation(action="status")` branch comment:
  status is observational and `scheduler_snapshot` owns lifecycle reaping.
  This explains why a free status response with `reaped=false` does not prove
  that a status call performed cleanup.
- Pagination then returned terminal `source revision changed; restart
  pagination`. A subsequent fresh slice reported a different scheduler SHA,
  `fd19662431d6ee9d755f3893dfd726ec0d7e2bb3d51c6f71e1dba57d5fbcd449`, with
  4,213 lines. Lifecycle review is not bound to a stable current file revision.
  Do not treat earlier scheduler source fingerprints as current. No source was
  edited, and no test, build, inference, or lease mutation was run.

## Scoped task-list generation cost — static correction

- Current `agent_task_core.py` source keeps `TaskStore.list_tasks` scoped
  projection refresh enabled by default. It calls
  `ensure_agent_state_projection_current` when repository Agent OS metadata
  exists.
- On Windows, `_projection_generation_watch` uses a process-level watcher.
  `_ProjectionGenerationWatch.get_generation` reuses a generation when the
  checkout and watcher version are unchanged and the watcher has not failed.
  `_projection_generation` scans canonical JSON identities on a cache miss or
  invalidation. Unsupported platforms and watcher creation failure use the
  scan fallback; a `watcher_error` keeps that fallback active for each read.
- This corrects the earlier broad claim that every scoped list GET is O(n).
  Current static regression coverage includes
  `test_projection_watch_caches_warm_inventory_and_invalidates_direct_edit`
  and `test_scoped_task_pages_reuse_warm_projection_generation`. The latter
  counts file-identity calls: warm paged and concurrent reads add none, direct
  manifest edit invalidates, and watcher error forces further scans. These are
  operation-count assertions, not a latency benchmark. Watcher delivery and
  real Windows behavior still need the planned serial test run.
- Source/test SHA-256 values:
  `436da7f7a96c023f39c0c23c0165128b805c41647618adfd87daf2528226ff45`
  (`src/local_ai_hub/agent_task_core.py`),
  `51646bc46b3fbf754ce7f8f378c621dca0961be39edb3d08e8285a6cfb2dbf4d`
  (`src/local_ai_hub/repo_agent_state.py`), and
  `88a6e17609935184733a2457fb5647dd4e2c829edfda187704e3643ddb02829e`
  (`tests/test_cold_task_reads.py`). Candidate HEAD remains
  `8649e5b73ab141836330957a65d64410159c2baa`.

- A separate recoverable-performance gap remains after watcher failure:
  `_ProjectionGenerationWatch._on_event` sets `failed=True` for
  `watcher_error`, and no current event clears it. `get_generation` then scans
  on every read. The IOCP worker attempts to rearm after completion, but emits
  no successful-rearm signal. The current scoped-page regression explicitly
  checks continued scans after `watcher_error`. This is a safe fallback, but
  it loses warm-read optimization until the process watcher is recreated.
  A recovery change must prove one full validation after confirmed rearm,
  then warm reuse; no source change or pytest run was made while the external
  pytest process remained live.

**Watcher recovery verification.** The current source publishes
`watcher_rearmed` only after a successful read arm. The projection consumer
invalidates its generation on that event and resumes caching after a full scan.
The focused IOCP and cold task read modules passed together, 14 tests in
11.08 seconds. The tests cover failed completions, rearming, direct edits and
warm page reuse. This is operation-count evidence, not a latency benchmark.
The preceding permanent-failure observation is superseded for the current
source. Broader runtime acceptance remains open.

**Ollama identity refresh verification.** `execution_identity` now requests
the installed digest with `force_refresh=True` before comparing it with
resident inventory. The regression checks this argument and same-digest alias
rebind. The two focused Ollama modules passed 36 tests in 1.63 seconds.
Live warm Qwen acceptance remains unverified. No model was loaded.

**IOCP overflow race correction.** Overflow now suspends generation caching
until the next read is armed. A scan during the unarmed interval cannot become
the cached generation. The rearm event invalidates again, so the next read
performs a full scan before warm reuse. Focused watcher and projection tests
passed 14/14 in 13.15 seconds, including the overflow interval regression.

## Focused integration checkpoint — 2026-12-25

The HTTP business-state roundtrip, source-link freshness and pagination,
claim extraction, VEE blocker ordering, Laya policy and package import
regressions passed **30/30** in 40.35 seconds. The command used serial pytest
with the exact focused test selectors from these areas.

The following ten files were hashed before and after the run. No scoped path
changed. The SHA-256 of the UTF-8 Python representation of sorted
`(path, file_sha256)` pairs was
`68daefccca9c8ff9ec75563a27ef66b3c7c64ee579a5141deb43cbc33e2a25a5`.

- `src/local_ai_hub/preprocess_cards.py`
- `src/local_ai_hub/http_routes_post.py`
- `src/local_ai_hub/business_logic_acceptance.py`
- `src/local_ai_hub/verified_execution.py`
- `src/local_ai_hub/laya_evaluation_policy.py`
- `tools/release_check.py`
- `tools/check_package_artifacts.py`
- `tools/candidate_check.py`
- `tests/test_business_logic_python_graph.py`
- `tests/test_business_logic_query_projection.py`

This is a scoped stability check. It does not bind all dependencies or the
entire dirty checkout, and does not establish installed, hosted CI, or live
model acceptance.

### Ollama native identity transport and live inventory

The focused HTTP fixture
`test_native_http_identity_rebinds_only_stable_matching_alias` passed 3/3
with serial pytest. It exercises real loopback HTTP for tags, show, version
and ps, accepting a matching alias and rejecting digest or context changes.
The fixture does not establish real model residency or inference.

An independent read of the native Ollama origin at 127.0.0.1:11434 found
19 installed models and zero residents. Qwen's show response included
template, details and tokenizer metadata. No model was loaded. Warm Qwen
acceptance remains unverified.

Checkout HEAD: `0be37650148f3d581e5fdfa4479269627e5c13c6`.
Post-run scoped SHA-256 values were
`7a92482b293989457c53b3b97d7f2fcb0c53f7f5728b1b753adb2771b93b5182`
for `src/local_ai_hub/ollama.py` and
`df592701a0c5c20359b7927d79ad84dc311515cf669aae357d767fe0074ab211`
for the test file. These post-run hashes do not prove whole-checkout stability.

### Setup rollback registration cleanup

When state backups are disabled, rollback still attempts removal of a newly
registered candidate service after confirming its stop. Previously the
unconfirmed-state-rollback guard returned before that cleanup. The focused
isolated lifecycle regression passed 1/1. It checks the stop and uninstall
commands and retention of recovery files. This is a mocked service lifecycle,
with real temporary payload files. Installed service rollback remains open.

### Diagnostic source export excludes runtime configuration

The source archive filter now excludes `config.*.toml` files, including
`config.runtime.toml` and locally named TOML variants. The focused encrypted
export regression passed 2/2 alongside the existing credential/private-key
exclusion test. Broader export/import and installed bound-session privacy
acceptance remain open.

The complete setup lifecycle module then passed 27/27 serially after the
rollback cleanup change. These mocked lifecycle tests cover recovery and
service ordering over temporary install and state paths. Operator-installed
service rollback remains unverified.

The F10 plan steering and reconciliation regression module passed 50 tests
with one POSIX-only skip in 105.42 seconds. It covers task steering revision
checks and fail-closed reconciliation behavior. Full plan inventory and
working-board acceptance remain open.

The F8 commit preflight and provider billing modules passed 15/15, and the
paired benchmark module passed 28/28 serially. These local fixtures cover
exact staging safety, matched receipt validation and cost reporting. External
provider billing authenticity and hosted publication receipts remain open.

The Laya evaluation-policy and client singleflight isolation modules passed
19/19 serially. They cover predeclared language/category gates, paired
threshold boundaries, verified-runtime promotion review, and coalesced receipt
isolation. They do not provide model quality, idle-unload, or live-provider
evidence.

The complete model capability matrix then passed 106/106 serially. This
validates bounded host evidence and route admission contracts in the local
suite; it does not qualify a live model or device.

The focused Git Change Intelligence and verified-execution regression set
passed 195 tests with 2 Windows skips in 116.83 seconds. It covers local
authorization, replay/host-stop handling, and handoff contracts. This does not
establish hosted exact-tree receipts or independent semantic defect recall.

The current Python business-graph and query-projection regression modules
passed 58/58 serially. They cover source-bound observations, citation freshness,
pagination, and bounded flow projections. They do not measure semantic
precision or recall and do not close arbitrary-project acceptance.

The Git-first migration identity regression also passed with the hardened
origin normalization: credentialed HTTPS and canonical HTTPS origins converge
on the same repository identity, while traversal and local-path forms remain
unrecognized. The independent-clone and origin cases passed 10/10 serially.

The local HTTP export, desktop transfer, and offline verification roundtrip
modules passed 5/5 serially. They use synthetic state and a loopback fixture.
Installed host authorization and interactive password handling remain open.

## Continuity checkpoint — 2026-12-26

The active checkout remains on `master` at `0be37650148f3d581e5fdfa4479269627e5c13c6`; this is a dirty working candidate, not an installed or release candidate. The existing `task_audits` task was updated through the planner API and remains `in_progress`.

Static routing review confirms root `config.toml` and `config.runtime.toml` select high profile and configure fast, background, draft, and context-relevance routes to MiniCPM, general and reasoning routes to the configured Basalt STQ3 identity, and preprocessing to Qwen3.5 4B Q4. Current source `defaults.toml` leaves foreground and context-relevance role names empty. It contains old Qwen2.5 model-size estimates and capability records, but these do not select runtime models. AdamPC selection is separately guarded by `model_retirement.py`. The current alias identity regression suite passed 38/38 on unchanged source and test SHA. Actual STQ3 file is still absent at configured path; no warm Ollama model was resident during read-only observation. This supersedes the earlier statement that source defaults select retired Qwen2.5-Coder 3B.

The desktop `benchmark_run` adapter requires explicit confirmation, accepts a caller-supplied model string, and forwards it to `/api/benchmark/run`; an empty model reaches `HardwareBenchmarkRunner`, whose source default is the effective `models.fast_code` value. No model was started and no benchmark or test was run in this review. A user-explicit legacy model remains possible through the pass-through selector; inspect the native UI model selector and the effective benchmark default together before changing this contract. Do not equate static configuration or route inspection with runtime model selection or inference evidence.

### Benchmark missing model configuration

The hardware and T12 benchmark paths now reject a missing or invalid default before scheduling inference. The focused regression passed 4/4 for missing, empty, null and invalid model settings. Explicit model selection remains supported. Source defaults still contain legacy model tags, so the broader role routing review remains open.

### Base model roles

Both base defaults now leave text roles and advisory model profiles unconfigured. Hardware profiles and explicit settings supply routes. The focused base-role and benchmark regressions passed 5/5. This covers default values and missing benchmark configuration. Remaining direct fallback strings and runtime routing need review.

### Runtime role fallback review

Laya role recommendations and pipeline fast routing no longer synthesize a legacy tag when roles are absent. Ollama advisory resolution rejects missing models. llama.cpp fast-role lookups use an empty value when unconfigured. Laya and advisory regression modules passed 21/21 after updating the default-profile expectation to the hardware overlay contract. The native managed model artifact defaults and other runtime routes still need review.

### Scoped task paging client

HubClient now exposes a repository-scoped task page reader using the existing GET contract, continuation offset and optional counts. It requires an explicit root and defaults counts off. The focused URL and scope regression passed 1/1 with a mocked transport. Cross-project aggregation and native offline fallback remain open.

### Explicit inventory recheck

The existing registry recheck now has an explicit `recheck_all` service action and a Projects menu entry. It requeues completed inventories while preserving active phases and caches. Ordinary resume retains its existing behavior. Scoped requests are rejected. The isolated registry/service module passed 4/4. Desktop compilation and interaction remain unverified.

Desktop dispatch now rejects a project root on global preprocessing actions, including inventory recheck. The focused dispatch regressions passed 4/4. The MCP plan read failed with a connection transport error, so the plan update remains pending.

The `recheck_all` service now requires the local operator, with loopback and actor checks at HTTP dispatch. The isolated registry/service module passed 4/4 after this change. The plan update succeeded after the connection recovered.

### All-project task inventory

The desktop task inventory previously excluded available projects after 64 entries. It now queues every available registered root using the existing sequential page reader. A Rust regression covers 91 roots. The per-project task preview remains bounded. The Rust regression has not been run while other Cargo builds are active. Cross-project HTTP dispatch now uses the roots already validated by its authorization binder, removing unreachable registry fallback code.

MCP cross-project graph, symbols and impact now accept `project_roots` with an explicit anchor `root`. The list must contain unique absolute paths and is passed to the existing HTTP authorization binder. A regression was added for multiple roots and an empty list. Execution remains pending while other pytest sessions are active.

### All-project inventory validation

The MCP cross-project contract module passed 3/3. The desktop Rust test `global_inventory_keeps_every_available_project` passed 1/1 after a serial offline compilation. It verifies 91 synthetic registered roots. The first invocation used an incomplete exact test name and ran zero tests; only the second invocation counts. Compilation emitted five warnings in retrieval_review.rs. No installed UI was exercised.

### Native Ollama metadata — 26 December 01:06 CET

A bounded read of the default Ollama origin `127.0.0.1:11434` returned 14 tags. `minicpm5:15b-a2.5b-q4-k-m` was listed with digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`; show reported Q4_K_M and a template. PS returned no resident models. No inference or load was requested. This verifies native metadata only, not warm execution, alias rebinding under load or the separate Basalt route. The configured runtime may use a managed llama.cpp route instead of this Ollama origin.

### Plan pagination window boundary — 26 December

The scoped plan-list service now avoids requesting a lookahead row outside the workspace window. If continuing with the same page size would exceed the window, it reports `window_exhausted`, keeps the result partial and omits the unusable cursor. A full final window is conservatively incomplete because the next row cannot be inspected. Focused public planner regressions passed 2/2 in 7.31 s. This does not close the all-project Plan/Operations route or native UI acceptance.

### All projects wire and render acceptance — 26 December

The isolated HTTP/MCP/desktop bridge fixture passed 1/1 against two temporary projects, including 26 plans and private-field exclusion. Serial offline desktop `global_` tests passed 28/28, including headless egui rendering of plan and operation ownership. Five compiler warnings remain. Interactive installed UI and live completeness remain unverified. No deployment or restart was performed.
## Restricted missing-plan lookup — 26 December

Restricted board reads resolve only the canonical plan path. Missing IDs cannot trigger a scan of all plan files. Active mode retains alternate filename resolution. Focused checks passed 5/5. Plan readback `req_859a83574bd8` confirmed revision `0ca1c62d78374407fb8fbab6c898c1334fecb3bfb0a760af11c4148633815d16`. Installed behavior remains unverified.

### Projection watcher startup fence — 26 December

The projection cache now starts untrusted and accepts a scan only after
the first native directory read is armed. Callback-only watchers no longer
retain an unread event queue or per-path debounce history when debounce is
disabled. Focused watcher and scoped-task regressions passed 11/11. The
`projection_watch` candidate check passed with unchanged HEAD
`421fd3f0d7757264973fef6969a32633f302094c` and SHA-256
`3724c039f88add9e40f427f24464f8da66ac3dfccfdd89abe64376954d2b177a`.
This identity precedes this documentation update. Native UI and installed
service behavior were not exercised by this check.

### Registered source deletion and recreation

The isolated pipeline now checks deletion and recreation with real deterministic
and RAG stores and a stub embedding provider. Deleted source must leave the
file references, deterministic index and lexical RAG results. Recreated source
must become searchable without restoring the old content. The new regression
passed 1/1. The expanded `registered_lifecycle` check passed on unchanged
candidate `9fc96ada5e1bb798762a7652797a6dab147874fcb690783bc4f27fe2e51ef1aa`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`. This identity precedes
this documentation update. Live embedding inference and installed service
acceptance remain unverified.

### Scheduled preprocessing retry projection

Waiting projects with a recorded retry deadline now expose
`wait_for_retry`, while unknown outcomes retain inspection priority.
The code-index budget wait exposes its known error code. Two focused
status regressions passed. The expanded `registered_lifecycle` checks passed,
but the candidate fingerprint changed during verification in
`basalt_routes.py` and `test_basalt_minicpm_experimental.py`.
Therefore the candidate check exited 1 and does not establish a stable
whole-checkout result. No installed service was changed.

### All-project surface verification after catalog changes

The `all_projects_wire` check passed its HTTP, MCP, desktop bridge, real-store
and catalog regressions. The overall candidate check exited 1 because
concurrent changes to `VALIDATION.md`, `basalt_identity.py`,
`tiered_ollama.py` and `test_tiered_model_identity.py` changed the checkout
from `b088c001…f791` to `cde6a269…79fb`. The bridge exercises the native
client transport, with synthetic registered projects. It does not exercise
interactive native UI or establish a stable whole-checkout candidate.

### Preprocessing slot selection

Slot rebalancing and worker selection now reuse checkout availability probes
within a one-second observation window, with a bounded 4096-entry cache.
The selected step still checks the root and rejects a metadata-only checkout.
Three focused slot tests passed. The expanded `registered_lifecycle` check
passed, but its overall candidate check exited 1: concurrent edits to the
requests UI and business inventory changed the checkout from
`e78be45c…e865` to `126d8899…0a31`. No stable whole-checkout result is
claimed. The cache is a scheduling hint and can delay rediscovery by up to
one second.

### Native Ollama identity isolation

Ollama execution identity and resident-alias checks now resolve the digest
from the enabled native Ollama origin, bypassing managed and Basalt model
catalog identities. A native HTTP fixture covers a conflicting managed
logical name. The two focused modules passed 68/68. The
`ollama_native_identity` check passed with unchanged candidate
`53539ba347ecd0d41244f7f3b91639b1d6224486ab1f9a79f6bca146d6630351`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`.
This identity precedes this documentation update. No live model was loaded.

Expected digest verification now follows the selected transport. Mixed
routes retain the expectation until each attempted provider is checked;
native Ollama checks its own digest even when a managed name collides.
The expanded identity, transport deadline and admission checks passed.
The overall candidate check exited 1 because
`tests/test_resident_general_blocker.py` changed concurrently
(`c5bc4604…b43c` to `9e0975f2…427e`). This is not a stable
whole-checkout result or live inference proof.

The managed CUDA digest check now uses the verified local managed asset
listing, or requires an observed provider identity when that listing is
unavailable. It cannot silently use the native Ollama catalog for a managed
dispatch. A mixed-route regression verifies that a fallback with a different
native digest is rejected before sending inference. The focused
`ollama_native_identity` check passed on unchanged candidate
`3d22650e529bccbfcf0a75dad7617bc20f6a83be2ea5ffaa55f2afadf7fd30fa`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`. This identity precedes
this documentation update. The managed listing proves installed asset
identity, and the test uses synthetic provider responses. Native live
inference and interactive desktop acceptance remain unverified.

Non-lazy managed presets now retain startup-verified asset observations.
Dispatch checks model and preset change identities without rehashing
weights on ordinary switches. Changed or unprovable files invalidate the
observation. A synthetic preset regression checks reuse and invalidation.
The focused `ollama_native_identity` check passed on unchanged candidate
`511b4cc32c1cd962ee7751c9d9c005d68635dddad074e498a78506da8710485b`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`. This identity
precedes this documentation update. A previous run passed its tests but
exited 1 after concurrent edits to the plan pagination test.

### All-project desktop cursor bounds

The desktop now accepts the backend's signed 32-bit catalog offset range.
Previously, valid plan continuations above 4,096 and project continuations
above 10,000 were rejected. The focused Rust regression passed 1/1 on unchanged
candidate `0940bfb7aece111f9bac15bb9907a19b7705e33c7347b4bbafe17479741e1352`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`. This identity precedes
this documentation update. The test compiled the desktop with seven existing
warnings in other files. Interactive UI and installed runtime remain unverified.

The native eframe fixture window rendered global plans and async operations
in English and Czech. All four 1500×950 screenshots were visually inspected.
`global_visual_review::native_global_views` passed 1/1 on unchanged candidate
`1caa9079d9ee98034b77ac2fead691e86865b89be752cac06416c0e12e333422`
at HEAD `421fd3f0d7757264973fef6969a32633f302094c`. Captures are under
`desktop/target/ui-review/global-7b2849fcceac4e09a714f7760139d872`.
This verifies native rendering with isolated fixtures and disabled automatic
Hub connections. It does not verify live project navigation, user interaction
or installed service behavior. The identity precedes this documentation update.

An isolated rendered-pointer test now selects the second project's plan and
async job from the global views. It verifies the destination, exact project
root and item ID with the test transport preventing live requests. The focused
Rust test passed 1/1 on unchanged candidate
`4157e5726d8aeb54dc39d7dd905730221ce3573837b10fa657242a53ff56ddca`.
The earlier run passed the test but the checkout fingerprint changed, so only
the second run supplies stable candidate evidence. This does not establish
navigation against an installed Hub. The identity precedes this document edit.

The pointer regression now also opens the plan board and checks the exact
admitted read request for plan execution, plan board and async job status.
It passed 1/1 on unchanged candidate
`f36207e5b4b630f671b1784cf3bcd2591c921dd77ae4c79604a624595236ec61`.
The transport is isolated; no installed Hub request was sent. The identity
precedes this documentation update.

### Preprocessing unregister and cleanup ownership

Unregister and missing-project cleanup now acquire the same per-project lock
used by preprocessing steps. An active step defers removal without purging
its derived data. Cleanup rechecks the root after acquiring the lock.
The regression exercises an active worker, deferred cleanup and subsequent
successful removal. Eleven focused tests passed on unchanged candidate
`8ca49cad19d9f9cad0cfa958e087ffea0c3c57e89cf50391a388b15381a0257b`.
The broader related cleanup and cross-worktree run passed 27 tests, but its
whole-checkout fingerprint changed during execution. Neither run exercised
the installed service. The stable identity precedes this documentation edit.

Registration and removal now also share a per-project lifecycle lock.
Discovered worktrees skip a busy registration rather than racing a purge.
Missing-project cleanup checks the root again under that lock. A concurrent
regression verifies that another project can register while the first is
being removed, and that the first can register after removal completes.
Sixteen focused tests passed on unchanged candidate
`35f429f6b2ea82df93bb04488286eab7424df75eea4607c5240cad1d7a024684`.
This is in-process isolated evidence, preceding this documentation edit.

Discovery now avoids opening a write transaction when every sibling is busy
with removal. The concurrent regression checks that no write is attempted.
Four focused tests passed on unchanged candidate
`9b6c7beb07fe4721ef7e786d581480f1c4a99d23dd79e96b2bc2df1cc0c9e9ca`.
This verifies isolated lifecycle behavior, not an installed Hub. The identity
precedes this documentation edit.

### Resume reconciliation

Explicit resume now requests a full inventory for each previously paused
project. This covers edits and deletions missed before the watcher detaches.
An already active project retains its checkpoint. Scoped and global resume
regressions exercise real file inventory without watcher events. Fourteen
focused tests passed on unchanged candidate
`dce28e4411c47ff94ea3d1f6ed86eb8bf34fdb44f9c6496d886438899310e9ea`.
This is isolated evidence before this documentation edit. Installed
watcher and runtime acceptance remain open.

### Fast editor updates and downstream indexing

The editor fast path now retains a pending hash checkpoint when content
changes, invalidates the old card and RAG identities, and queues the project
for downstream processing. Repeated events preserve the pending checkpoint.
An isolated real-store regression verifies replacement of old lexical RAG
content, followed by deletion and recreation. Six focused tests passed on
unchanged candidate `68808b6747455e56dbe5f923a608dd3956a1020312ee26197ad1e3f97ab3b33b`.
The earlier run passed tests but its checkout fingerprint changed. Neither
run establishes installed runtime behavior. The stable identity precedes
this documentation edit.

### Missing project-card recovery

An unchanged inventory now queues project-card regeneration when a partial
restore left the card missing. The real-store lifecycle regression deletes
the card and verifies its reconstruction. The watcher-loss test now checks
the event's generation increment independently of the initial watch request.
Two focused tests passed with unchanged preprocessing, RAG, deterministic
and test source scope `7de146e8780cc96e8454e37f69f8ab769785ac1e778bd0f285bdcd59bb801931`.
Whole-checkout fingerprints changed in preceding runs. This scoped evidence
does not identify a stable whole-tree release candidate or installed runtime.

Metadata-only watcher updates now also regenerate a missing project card.
The real-store lifecycle test passed with unchanged scoped source
`91bd29ba9e339c1ca223975a054e213abecebee5ced2c82ffe90a4c0c6b72fbc`.
This is scoped evidence preceding the documentation and plan edits.

### Installed navigation observation

The installed 8.2.1 window exposed Index inventory with 42 reported workspaces
and the registered-project selector. The All projects click was blocked by a
Windows Security firewall dialog for an unknown publisher. A fresh screenshot
confirmed the overlay. No security prompt was acted on. Opening a real
second-project plan or operation remains unverified. Resume interactive
acceptance after the operator independently dismisses the prompt.

### Current acceptance gaps — 26 December

This checkpoint summarizes evidence, not release acceptance. Concurrent edits remain in the master checkout. Earlier candidate fingerprints do not identify the current whole tree.

- **All projects / Plans / Operations:** LAH-199–203 cover isolated HTTP/MCP, desktop bridge, compiled rendering and Czech native fixture screenshots. Installed interactive navigation remains unverified. LAH-212 records the Windows overlay and off-window control. Continue with the installed window when the operator has dismissed the unrelated security prompt. Verify a real second-project plan and operation without changing their state.
- **Preprocessing lifecycle:** The handed-off 21/21 observability checks and the lifecycle regressions above cover isolated source behavior; the 21 checks were not repeated. LAH-214 reports 36/62 persisted workspaces with chunks, 26 without. Neither presence nor stored running status establishes full coverage. Six waiting RAG records have GPU-admission errors. Verify per-root completeness and unknown outcomes after safe admission; do not resume paused jobs or remap missing roots automatically.
- **Ollama identity / fallback:** LAH-213 covers real loopback refusal and a lost response without replay. LAH-215 observed live tags 503 (16 rows, three missing identities), one matching show digest, and vision show metadata with no digest. LAH-212 observed an empty `/api/ps` separately. Alias rebinding and provider-specific dispatch have isolated source checks; live rebinding and inference remain unverified.
- **Model roles / physical availability:** LAH-211 records actual router selections and missing STQ3 pack. STQ4 remains unqualified. No automatic download or substitution. Vision admission and ordinary inference have separate evidence in the recovery document. Qualify the exact STQ3 artifact only after an operator supplies it; preserve embedding, reranker and preprocessing configuration.
- **Hash lifetime:** `tests/unit/test_model_hash_switch_lifecycle.py` checks two distinct GGUF identities across switches, a fresh cache and same-size replacement. LAH-204 covers repeated Basalt proof metadata. These are isolated fixtures. Real large-weight startup and replacement are not established by them.
- **Desktop observability:** LAH-208 checks cached telemetry rendering in a compiled fixture. LAH-212 records installed Home accessibility only. Compare Home and Performance on the same live period once navigation is available. The scheduler `/live` timeout remains unknown; do not infer zero work.
- **Release / production:** Current dirty source is not an immutable deployed candidate. No restart or deployment is authorized by this checkpoint. Reconcile source and running identities before requesting coordinated acceptance. Preserve rollback and other owners' changes.

Detailed results and limits remain in `docs/PRACTICAL_FUNCTION_VERIFICATION.md` and `docs/LOCAL_HUB_RECOVERY_2026-12-26.md`. The goal remains open.

### Registered-project picker freshness

Opening the registered-project picker now requests one refresh when the Hub is
available. A newer inventory replaces the cached list using its actual read
timestamp. Scope changes and local membership changes invalidate the cache.
Two focused compiled Rust tests passed (1/1 each), covering refresh intent and
replacement of an existing picker cache. The scoped shell, prefetch, manifest
and lockfile hashes were unchanged during the passing run. The build reported
seven warnings in other UI files. This is source-level compiled evidence, not
installed interactive acceptance. The firewall-blocked navigation remains open.

Failed picker refreshes now retain the last list and display the sanitized
failure with an explicit Refresh action. The focused compiled regression
passed 1/1 with unchanged scoped hashes during the run. Seven unrelated UI
warnings remain. This checks state recovery, not installed navigation.

### Acceptance scope and boundaries

The existing completion task remains in progress. Native goal tooling exposes
status changes only, so the expanded scope is recorded here and in the existing
plan task. No new goal or plan was created.

- Verify registered All projects navigation through backend, desktop and MCP,
  including a second project's plans and operations. Keep isolated bridge and
  compiled rendering evidence separate from installed interactive acceptance.
- Verify preprocessing from discovery through chunks, RAG and card updates,
  including pause/resume, missed events, unknown outcomes and recovery. Report
  actual phase, pending/completed counts and unknown estimates distinctly.
- Preserve cheap features in restricted profiles and explicit native fallback
  when Hub is unavailable. Accept resident Ollama aliases only with matching
  fresh digest and context. Exclude retired implicit model selections.
- Preserve role-specific models and embedding/reranker/preprocessing settings.
  Missing STQ3 remains a blocker. Do not substitute STQ4 without qualification.
  Cache weight identity across switches and recheck actual replacements.
- Source and isolated tests do not establish production behavior. Coordinate
  installed acceptance separately. No automatic deployment, restart, model pull
  or destructive cleanup is authorized here.

### Restored preprocessing inventory

A stored complete row with missing hashes or file cards now reports stale
inventory and explicit Reindex guidance. Unknown enrichment outcomes still
require inspection before retry. The status projection does not mutate jobs.
The focused status module passed 35 tests with unchanged scoped source hashes.
The desktop guidance is source-reviewed only in this run. This does not prove
RAG completeness or installed recovery.

### RAG recovery on unchanged inventory

The unchanged-inventory fast path now audits synced RAG references before
declaring completion, including independently lost chunk rows. Audit cursors
advance only after successful reads and writes, so a failed page is retried.
The focused resume, RAG audit and current-contract modules passed 37 tests
with unchanged scoped hashes. The first combined run exposed an outdated
SQLite fixture, which was updated to include inventory generation columns.
This verifies isolated recovery logic, not the installed projects' coverage.

### Read-only registered RAG coverage — 26 December

The audit now compares registered references with owned, nonempty chunk paths
in the supplied RAG database. It reports incomplete measurements as unknown.
Two isolated tests passed. A bounded read-only scan of the installed
`preprocess.sqlite3` and `rag.sqlite3` measured 62 roots, 50,228 references,
9,829 synced references and 37,465 owned chunked references. Of the synced
references, 2,375 across 13 roots lacked owned nonempty chunks in that store.
These are sequential observations of changing databases. Declarative or empty
files can legitimately lack chunks. The supplied store is not proof of the
active route, source hash identity, vector validity or successful retrieval.
No refresh, inference or production mutation was requested. Audit tool SHA-256
`310dd8ec22b57fa0ac2a7d7961bef0228f286e931da35fcd507d3821786fa07f`.

With the checkout's deterministic classification explicitly enabled, 2,369
of those missing references are declarative and six are semantic candidates
in one running RAG project. The installed database has no
`structural_rag_routes` table. This classification assumes declarative skipping
is enabled; it does not prove runtime policy or retrieval. No jobs were resumed.
The audit and classifier tests passed 3/3. Scoped source hashes are
`84d2193df8b153b4b55295ccfe9c322f595d8e015782d5708bb816c0e0c58bb2` and
`f42a479a6c97a5f85ac560c8fef9db4a0784ccac503e70c349c2abfbdbfc6885`.

A read-only lexical retrieval witness also retrieved one owned chunk in the
running project with six semantic candidates. This proves one scoped query,
not those six paths or vector search. The initial classification command used
the installed Python package and failed; the successful measurement explicitly
loaded the checkout through `PYTHONPATH=src`.

The audit additionally supports a bounded, single-root vector metadata check.
The running project had 1,746 synced references, including 1,058 semantic
references with nonempty vectors and a single stored space label. Six semantic
references lacked that metadata. This is a stored-metadata observation, not
proof of valid vectors, current model identity or vector retrieval. The first
5-second full vector scan exceeded its budget and returned unknown. Restricting
vector reads to synced semantic paths completed within the same budget.
Two focused audit tests passed. Current audit tool SHA-256
`17a5e4854e84e5f548ffe36db601c75199d03686a87cf0ce2cf77d39c18b1964`.

### Ollama show identity fence

When native `/api/show` supplies a digest, execution identity now rejects
malformed or conflicting values. Omitted show digests still use the fresh
tags and resident-context fence. The focused identity module passed 32 tests
with unchanged scoped source and test hashes during validation. No live model
was loaded. Source SHA-256 `e1619e860fece77fb8f11c713da5307f996ee3a3e5bac7f6406ef977ed1b399b`.

### Ollama qualification residency

Qualification now classifies a resident by fresh requested digest and exact
allocated context, allowing equivalent aliases. Incomplete identity remains
unknown rather than being reported as a warm model. Focused qualification tests
passed 61/61 in 4.29 s with unchanged source and test hashes during validation.
Source SHA-256 `2f608893ca0eca26f303332e6df4ee8a1775d58c7e4065346203be64f0b38f8a`,
test SHA-256 `f25399a37ff2c4a6097153b127515c2c70a883c0fb593b806a8393467a8c551b`.
This is isolated contract evidence; no live inference or installed UI was run.
### MCP all-project preprocessing inventory

`local_ai_repo` now exposes `preprocess_status` with `mode=all_projects`.
It reads the status-authorized HTTP inventory, pages by sorted root, and returns
an inventory revision and next offset. Supply that revision as
`expected_revision` on subsequent pages; membership changes reject the page.
The revision covers membership, not simultaneous progress values. Global RAG
coverage remains deferred; inspect a specific project for exact coverage.
The public tool schema and isolated MCP routing tests passed 3/3 with stable
scoped hashes. Source SHA-256 `c9ab907f5f8999757a323c55fce83b0d8e3dceba3a4f5f2d16a59ed441f3ad7a`,
contract `2a49c3299eb9724be84b1541a8a704053449c2eb2444f618ca62ce9fbefcc57f`,
test `39bde37e326d8e53ceefc91a653bcb42eaa6dcbdf8010f1cb1bf74144e668a9d`.
The HTTP response was mocked; installed MCP and interactive desktop acceptance
remain unverified.
Follow-up: the inventory now uses a lightweight status GET. A real loopback
HTTP server with synthetic preprocessing state exercised the public MCP tool
and both pages. Four tests passed in 5.11 s with unchanged scoped hashes.
MCP source SHA-256 `a77d1bf91ead4e4d4d5752d9d8377943e84afb4cc6f54b13d56298c330606413`,
test `6af1c1b10e27fc68155babeb09c5262f93ee43df29e4506813ba637511096073`.
This covers transport and paging, not the installed Hub or real project state.
### General benchmark route selection

An unspecified evaluation now prefers the configured primary or general route.
Without either, a foreground model is selected only when the configured role
identities agree. Invalid whitespace/NUL identities and host-retired models
are excluded. Benchmark policy receives the matching role. Explicit model
selection remains available subject to retirement checks.
Sixteen focused tests passed with unchanged source and test hashes. Source
`db52983a1d00ad6e93fb45e90edbb6f8c38fa873f78ced1d213704ef01555467`,
benchmark `f804940811804bb5b898254a84269518e3856d91cf0815d3c589cc968443fd09`,
test `4823c17f596c3d8e1a3e6a4e060ed40bb83ed90a3452c25586d4277bd3abe7ec`.
No model was loaded or downloaded. Physical STQ3 availability remains open.
### Native route asset readiness

`tools/audit_model_routes.py` now reports exact configured Basalt pack, executable,
Python and required identity-proof presence separately from identity and runtime
verification. It never substitutes another pack. Six focused tests passed.
The real checkout audit using `--config config.toml` loaded the runtime overlay
successfully. STQ3 pack missing, executable/Python/proof present. No identity
hash or inference was performed. Passing `config.runtime.toml` alone failed
because it is an overlay and lacks the base managed-model declarations.
Source `c9b623f134efaed6212685fba1a1ef9d2ce7019cd723a9c68535ac9c7155a1a3`,
test `8b6242213fcecaa2e885d6c8519ceffb3b6c02a652eb7f6c5eb616b4adb5f76f`.
### Completed index with unresolved card enrichment

Preprocessing status now separates `index_status` from the projected lifecycle
status. A completed index with unknown or failed enrichment reports error;
pending enrichment reports waiting. The combined progress percentage is unknown
until resolved, with the index percentage retained separately. Existing recovery
instructions remain available. No persisted project state is changed by this read.
Eight focused tests passed, including real SQLite enrichment fixtures. The
first test attempt assumed the fixture index had completed despite its queued
inventory; the assertions now distinguish persisted/index readiness from the
independent enrichment state. Source SHA-256
`91e2c55e0213b0187fb2571dbc7e4a4cce8e7753e3cc1046275953f9fd7017ed`.
Installed UI rendering remains unverified.
A dedicated SQLite fixture now proves the completed-index/unknown-enrichment
branch directly. It stops its own fixture workers before setting the snapshot,
then verifies error status, unknown combined progress, retained index progress
and the inspection recovery action. 1/1 passed with unchanged source and test
hashes. Test SHA-256 `3a47569d0a3a9da6c6eb337b23996eafbd0b388bb21604939d5fa0530363d9d0`.
### Goal scope and evidence boundary — 26 December

The active native goal retains its original objective. Its update API exposes
status changes only, so the expanded scope is recorded here and in the existing
plan task `task_audits`. No new plan or task is required.

Acceptance covers the complete preprocessing lifecycle, explicit All projects
selection and paged Plan/Operations data across backend, desktop and MCP.
Restricted profiles must retain permitted cheap features and expose explicit
native-client fallback when Hub is unavailable. Keep source, isolated tests,
interactive UI, runtime and production evidence separate.

For Ollama, accept a different resident alias only when fresh digest and
requested context match. Retired AdamPC models must not be implicitly selected
or pulled. Preserve role-specific embedding, reranker and preprocessing weights.
Configured STQ3 remains absent; STQ4 is not a qualified substitute. Verify
physical assets before runtime proof. Reuse process-bound model verification
until the same role's artifact changes; ordinary model switching must not
rehash weights. No deployment, restart or model download was authorized here.

Current evidence remains bounded to the entries above. Installed UI navigation,
warm native alias execution, live vector retrieval and STQ3 runtime identity
remain unproven. Continue with focused checks on the current candidate only,
while preserving other owners' work.
### Stored-vector scoring witness — 26 December

A read-only SQLite connection sampled 32 vectors from one workspace and one
stored embedding-space label. The checkout's production vector decoder and
exact cosine scorer returned finite scores; the stored query vector scored
1.0 and ranked at the top. Dimension was 384. SQL was bounded to 32 rows
with a five-second progress deadline; numerical worker threads were limited
to one. No model was loaded or database written.

This is a scorer witness on stored vectors. It does not establish that the
active embedding route produced the query, that document routes qualify,
or that public search returns these candidates. Full live vector retrieval
remains unverified. No broad test or build was run.
A fresh bounded native Ollama metadata read returned 14 tags. The MiniCPM
sample had a digest, a show template and Q4_K_M quantization. Show omitted
the optional digest; PS contained no matching resident. No inference was
requested. The first attempt failed before network access because the
base config omitted the default URL; the successful read included defaults.
Warm alias execution therefore remains unverified.
The stored-vector witness is now repeatable with
`tools/audit_preprocess_inventory.py <preprocess-db> --rag-database <rag-db>
--root <exact-registered-root> --stored-vector-witness`.
It scores up to 32 vectors from one workspace and stored space using the
production decoder/scorer. The current checkout's registered project returned
32/32 valid, dimension 384, self score 1.0, finite scores. Two new fixture
tests and two existing coverage tests passed. The first pytest invocation
referenced a nonexistent test file and ran no tests. Source SHA-256
`b6337383300bebb644ad67b796ebcd3033d5f893ce9c627c3256db9c3b9f61bf`;
test `b952b52e712ba7ebfadcf68b4f9e69e6ba1b18f79fb360f790b1fa0658293d05`.
Public search and active embedding identity remain unverified.
### Bounded deterministic diagnostic compression — 26 December

Long log lines could exceed the requested compression output budget. The
deterministic compressor now bounds excerpts to the tokenizer-free estimate
(with a 128-token minimum matching the service), prioritizes diagnostic lines
when truncating, and marks omitted content. Normal short excerpts retain
their existing format. Six focused tests passed, including long Unicode logs.
Source SHA-256 `f38eff89551b265c8196cbd419ce2c8301c21f12b47766baf3eca4c73d9dd678`;
test `64c1de81d7ac8faf46d8ece7476f66ddd69b32e81113b321669203c2343ac026`.
This is source and isolated-test evidence, not installed MCP acceptance.
### All projects MCP continuation fence — 26 December

MCP inventory pages now require the membership revision on continuation,
reject duplicate roots, and identify the revision scope as registered roots.
A changed inventory returns `inventory_changed` even when it has shrunk
past the requested offset. Status fields may change independently of this
membership fence. Five focused tests passed, including the loopback HTTP
fixture. Source SHA-256
`6c8163bad500dadadc36006c9ad8354925c4e633b653da245bf22374f6c5ff9c`;
test `eca502b9526be6a3e0c069354252390c8f66a5ced2862f5f8a3ebd134c9fc3a1`.
Installed UI acceptance remains open.
### All projects MCP response budget — 26 December

Project inventory responses now shorten only at complete project boundaries
when the wire budget is exceeded. The continuation offset reflects the
number actually returned and retains the registration revision. If even one
complete entry cannot fit, the tool returns a bounded error instead of
silently dropping the inventory. Six focused tests passed, including exact
wire accounting and continuation across a shortened page.
Wire SHA-256 `d184898b447ccc878b91d6696bb4e50e5b2f8a1c970676ae2c451e2e3dd88edd`;
test `35d22b17a0fcf373865955b14eba6e5f51ee5249099f1c399e9bcff9cdf4965d`.
This is isolated MCP wire evidence. Installed UI remains unverified.
### Explicit preprocessing mutation root — 26 December

Project-specific start, refresh, cancel and unregister requests now reject
missing, blank or current-directory roots before calling the preprocessor.
Global pause/resume remain separate operations. This prevents an omitted root
from selecting the server working directory, including for purge requests.
The focused intent suite passed 53/53. Source SHA-256
`4e1083d442a3f103a62387c57466cee19dfd3a4f7012a312ce9177b1c17dd021`;
test `96711f466d8384bde3f0340c9d2b0807ed3b885a2786fcec87714e4f4eadf8af`.
No installed project was changed.
### Restricted diagnostic compression — 26 December

Gaming and preprocessing now admit the deterministic compression endpoint.
The service rechecks operational mode before model fallback, including explicit
model requests and low-confidence prose. A loopback HTTP test verifies a log
returns zero model calls and prose is rejected before inference. Nine focused
tests passed. The first HTTP fixture expected a normal response for the
rejection; the actual response is HTTP 503 and is now asserted explicitly.
HTTP source SHA-256 `57d14a71df4fcede6adeea5e8aeacadad178c095e3ff31914eeba366f5144c56`;
service `4bf32c33078de57e13f3c1e88e1928697c740214b2a627cc65a70668b40a860b`;
test `2be0bdafc08b4b87456863e695889d8119e80ad3752868245c91c4be8b48474a`.
This is isolated HTTP evidence, not installed runtime acceptance.
### Restricted lossless routing — 26 December

Gaming and preprocessing now expose the lossless route endpoint. The token
router checks the current mode before selecting a model and retains exact
lexical evidence when inference is blocked, even for an explicit selector
request. The mode gate participates in the cache identity. Six focused tests
passed, including a loopback HTTP request. The first run exposed a fixture
that omitted the explicit disabled-provider setting; it was corrected.
Router SHA-256 `5811fd68f8e37b527bb82f3fdcdaace697ff5885c02b31257c7311ff035e5cc1`;
HTTP `cb67fec9c5d1de5ce673d82ca0248bee14f149fd3241228bafbd505363d99374`;
test `5eb15647710aaeb461ac1ca2367b4e88b2ad378c624a11fdd69c6d411737b973`.
Installed behavior remains unverified.
### Restricted prompt evaluation — 26 December

Gaming and preprocessing now admit deterministic prompt template evaluation
over HTTP. Two isolated loopback tests passed, one per mode, checking rendered
text and token estimate without a model service. Installed behavior remains
unverified. HTTP SHA-256 072914257993e5d623370492a274436c886d46e8f9c2c9498ee664eb120c0d5e; test 9598aa4ddd92e5bd49c774784cf8c204d11175a1ed917126103b2756518cd8f3.

### Project access recovery projection — 26 December

Missing roots, inaccessible roots and unavailable volumes now recommend restoring
project access even when a retry is scheduled. Legacy missing-root errors expose
the safe code. Four focused tests passed, including a temporary project status
read that excludes private diagnostic text. Installed behavior remains unverified.
Source SHA-256 cd912c12d6ccbc12e077fdd94083d8cec8beaea0228d37dc4b53d176e9f35f76; test ccb9a6d9fb163e119d06973b46ab7a6bf14074efa76391ed266d6d91350129cf.

### Preprocessing pause durability — 26 December

Global pause now reports marker persistence failures while keeping admission
closed. Global resume preserves pause markers until the project-state write
succeeds and keeps admission closed if marker removal fails. Four focused tests
passed, including a temporary SQLite pause/resume and injected failures.
Installed behavior remains unverified. Source SHA-256 1cab20b6f1004de5eebde04d824fcac377e9ccedea54439ad7a67296fc9f72db; test 38ea2a432a3c5fd45b8062540b2ee784d4073f79aff6f4ccb1f2706695d2c153.

### Full inventory request priority — 26 December

A pending full inventory now supersedes a dirty-path incremental batch even
when the scheduler supplied an older row. The focused temporary-project test
passed 1/1 and confirms the requested generation was completed. No installed
project was changed. Source SHA-256 9737a23467f0c33c030ea5c7009296009fe04dbcc99581d4f3eeae5a69ef2254; test f4c3ee8c090f7edfef2219f85de437c562b804590cc384be9d0840b543b704d7.

### RAG publication receipt coverage — 26 December

The preprocessing step rejects invalid or unaccounted requested paths in a
success envelope as an unknown outcome before acknowledging hashes. Three
focused cases and the existing 31-case RAG contract module passed. This is
isolated source evidence; no live inference was requested. Source SHA-256 96f8af491cc61c978c826bd1451d5ee23d8c0ca539712c42a6a431a8fbc3760e;
test 699389943ca63a18544521043019b21888d1f653875e393ea952c97770777c32.

### Lexical zero-chunk recovery — 26 December

Both RAG synchronization audit and completed-project reconciliation now check
chunk presence for lexical-only records as well as semantic records. Nonempty
sources with no chunks are requeued; whitespace-only sources remain valid.
Four focused tests passed, including SQLite RAG records in both paths. The
first fixture omitted repo_tools and was corrected before the passing run.
Source SHA-256 3e7a51550da347dcfe1a3f71203f6a8a2e7398264906e92a2b7433799b6d31da; scheduler e448a3defee0373a547a7583cdccc5014d159cc4af645120ba2ce74d768e4b79; test 9fb70faac3b1ba72477eb65fbc54c9e3499ba63df486d71d7e2f53df5903de3c.

### Isolated preprocessing lifecycle — 26 December

A temporary project completed registration, pause/resume, inventory, hashing,
lexical indexing, RAG fallback and project completion. Editing the source and
requesting a full reindex completed a second cycle with a changed content hash
and matching inventory generations. Real SQLite RAG stored lexical chunks
with zero vector chunks. No model route or inference was used. This does not
prove installed UI, semantic retrieval or production behavior. The focused
test passed 1/1.

Scoped source and test SHA-256 values
src\local_ai_hub\preprocess.py f099053b4b6e9743e3b780ae0c6307f19363b495feeef0a8b1f6e2e46f541410
src\local_ai_hub\preprocess_registry.py 1cab20b6f1004de5eebde04d824fcac377e9ccedea54439ad7a67296fc9f72db
src\local_ai_hub\preprocess_inventory.py 9737a23467f0c33c030ea5c7009296009fe04dbcc99581d4f3eeae5a69ef2254
src\local_ai_hub\preprocess_rag.py 3e7a51550da347dcfe1a3f71203f6a8a2e7398264906e92a2b7433799b6d31da
src\local_ai_hub\preprocess_scheduler.py e448a3defee0373a547a7583cdccc5014d159cc4af645120ba2ce74d768e4b79
src\local_ai_hub\preprocess_status.py cd912c12d6ccbc12e077fdd94083d8cec8beaea0228d37dc4b53d176e9f35f76
src\local_ai_hub\rag_maintenance.py 99809ee17def3c5cdcd341415f310387523076ceaf291d0a59fb142a5f15cff4
src\local_ai_hub\rag_storage.py 40e6f7a879d793c6259a483c0038b09bd4fcf7289fc8e1be36b70e3e37778c87
tests\test_preprocess_isolated_lifecycle.py f5b4f2973dba061f32f509a1b4a8f597000907464993f1b5f9c9088e0ee86866

### Explicit scoped vector coverage — 26 December

One selected project can request stored-vector counts through preprocess status
or MCP vector_coverage mode. Ordinary status does not scan vector payloads.
Unavailable measurements remain unknown; route changes invalidate counts.
The isolated MCP-to-HTTP-to-SQLite test passed 1/1 with one vector and one
empty vector. The first fixture had a previously cached ordinary status;
it now invalidates that cache before checking calls. No live retrieval was run.
The desktop has no on-demand control for this measurement yet.

Scoped source and test SHA-256 values
src\local_ai_hub\preprocess.py 14fd8bd9aa69fb58b5c7b09774c85053f010dd97c422e137f2a9645fefc8604b
src\local_ai_hub\preprocess_status.py 72cae7fe5d040ab7e4afd81315a1c269e996d7175670be5924eef32e1b84e153
src\local_ai_hub\rag_workspaces.py e5ff12d27289c28286e81cb8454917b52c7af89a14d745f38c395b7321c1110c
src\local_ai_hub\service_review.py 2fb53e8ec8761b5177e7b49acf686152b1e304a4a9c099600a8a7c680f75c51e
src\local_ai_hub\mcp_tools_repo.py fd8de56d9b55d0843e4422214abed11c65102c1fc2089fe7faa3c207b6c76978
tests\test_mcp_preprocess_vector_coverage.py 1cb7dd3f488db8cd429e6d232319aaa3b948c5c2caf7def73ddf17462471ca33

Final scoped coverage revision includes an explicit workspace scope field.
The MCP coverage and existing all-project status tests passed 7/7 together.
The counts cover the selected workspace, which may be shared by projects.
src\local_ai_hub\preprocess.py 14fd8bd9aa69fb58b5c7b09774c85053f010dd97c422e137f2a9645fefc8604b
src\local_ai_hub\preprocess_status.py 64ba383da808be3ffbcc38a3d1048d3d809ee7374bdd242ba5c5e49c24b3771d
src\local_ai_hub\rag_workspaces.py e5ff12d27289c28286e81cb8454917b52c7af89a14d745f38c395b7321c1110c
src\local_ai_hub\service_review.py 2fb53e8ec8761b5177e7b49acf686152b1e304a4a9c099600a8a7c680f75c51e
src\local_ai_hub\mcp_tools_repo.py fd8de56d9b55d0843e4422214abed11c65102c1fc2089fe7faa3c207b6c76978
tests\test_mcp_preprocess_vector_coverage.py 20de0f39a8793200cdbd5edc65c7119469ff20ed50aa4cdeb9c4e4f56b29db1d

### Desktop stored-vector measurement — 26 December

Project indexing details now offers an explicit workspace vector-count measurement.
The desktop bridge sends only scoped status with include_vector_coverage enabled.
The UI accepts a matching project and measured workspace scope only. Unknown
results stay unknown. Counts do not demonstrate live retrieval. Measurements
are retained in bounded in-memory UI state and labeled as the last measurement.

Focused desktop bridge contract: 1/1 passed. Desktop cargo check --offline
-j 1: exit 0, three warnings in unrelated files. Native interaction and installed
UI remain unverified. Scoped git diff --check passed with line-ending warnings.

Native goal API exposes status updates only; objective editing is unavailable.
The original native goal remains active. Expanded scope is tracked in the
existing plan task task_audits via plan_task_edit and this audit. Preserve
All projects backend/desktop/MCP, explicit native fallback, restricted-mode
cheap features, full preprocessing lifecycle, fresh Ollama digest/context
alias identity and retired-model routing. STQ3 is absent; do not substitute
STQ4 without qualification. No deployment, restart or model changes performed.

Candidate source SHA-256
desktop/src/main.rs f861edba76f062843235c698178e2ba4549b1ca60efc423f94c507d102e38683
desktop/src/views/projects.rs 69ba08626563a3c85399e7e8fbe44b54b2f449a638d4cf177bbc16cddff11cea
desktop/src/views/i18n/projects.rs 71190fc47636dd35e87e2e3c65e1a1d92ed77447a53ebd67cb7a1a7f4899420b
tools/desktop_dispatch.py 014e2e60ab20901eb52bb012ebd97f52971836bf8c1d975435a175090231b2ee
tests/test_desktop_control.py bca453bdfe6c55eb85bccfdfc095e50577fbb5d86ccff09ac5345013781269c0

Follow-up candidate adds a focused Rust receipt regression for matching roots,
unknown results and stale scope. This test has not run or been compiled.
Available physical memory fell to 0.4 GiB while unrelated Rust builds ran;
no additional build was started. Run the single regression when resources
permit. The preceding cargo check predates this test-only addition.
Updated desktop/src/main.rs SHA-256
022032143da8eba4fcd8df90bdce74116c6c45045796635832e488427649541c

Coordination correction: the focused Cargo test was started but blocked on
Cargo locks while another owner compiled the desktop. Only our waiting Cargo
processes were stopped; session exited 1 without running the test. The command
also used an incomplete exact test name. No passing Rust test result is claimed.
Run stored_vector_receipt_is_scoped_and_never_promotes_unknown_counts without
--exact when the shared build slot and memory are available.

### Restricted preprocessing status transport — 26 December

Ordinary preprocessing status was blocked on HTTP POST and MCP in gaming
and preprocessing modes. Scoped status and paged all-project inventory now
remain available. Explicit vector scans and mutations stay gated. GET status
and projects follow the same read policy. HTTP tests exercise both modes and
verify blocked operations never reach the service. MCP classification is
checked separately. Focused test: 6/6 passed. Initial fixture omitted the
required GET root and expected 503 instead of the actual 423; corrected.
No installed service or production UI was changed.

Candidate source SHA-256
src/local_ai_hub/http_server.py 314b5b494d9629f55cfec4bc8fed75d9635d3c2f73065604873196340ca94e2c
src/local_ai_hub/mcp_server.py 95d92a2aa9d9dfa698f5d194706d6dca7b0b02c932fa708f37a67ac5f90fa585
tests/test_restricted_preprocess_status.py 5f39933978391ebca3ab10784319e4ec577badb8698b4d3a4a0817a39a17fd4e

Restricted-mode integration follow-up: real registered-project MCP-to-HTTP
status and All projects inventory passed in gaming and preprocessing modes
(2/2). The MCP inventory now explicitly reports scope=all_projects; it already
reported revision_scope=registered_roots. The first integration run exposed
the missing scope field. Existing MCP inventory tests passed 6/6 afterward.
No live service or model was invoked.

Updated candidate SHA-256
src/local_ai_hub/mcp_tools_repo.py 3606e0945dc69895380576487e65c4ef3cc4354e0923570738c4cea25a4d5065
tests/test_restricted_preprocess_status.py 3511431e1f188b6d37b51a537a4cc626e4ca9f87e52fa48ef27394071db2d563

### Preprocessing deletion and watcher recovery — 26 December

The isolated lifecycle now removes its own temporary project, reconciles
the missing root and derived indexes, recreates the root and verifies fresh
lexical indexing. Focused lifecycle test passed 1/1.

A failed inventory request after a lost watcher event now immediately marks
coverage untrusted. The existing observer loop retries reconciliation.
A synthetic observer test verified the coverage transition and durable
inventory request, 1/1 passed. Actual OS overflow and installed runtime
remain unverified. Initial test fixtures lacked required dependencies;
the corrected fixture passed.

Candidate source SHA-256
src/local_ai_hub/preprocess_scheduler.py 32da5b92514fa621a3f86e18afc3d0763b5c6b58d33422f6de4ceed137aa8720
tests/test_preprocess_watcher_recovery.py 131dbf095c41673e9c50a00b98c1afa3c2ee750eedb892f5587a8c70213af7bd
tests/test_preprocess_isolated_lifecycle.py 5870b4901b6ad32f6ecf53173659002f5271b571e138be4a5fffa1d49e3a4299

Watcher attachment also invalidates coverage when the initial inventory
request fails. The existing reconciliation loop retries it. The focused
synthetic lost-event and attachment tests passed 2/2. Actual OS watcher
behavior remains unverified.

Updated candidate SHA-256
src/local_ai_hub/preprocess_scheduler.py a3a059aa1869f6a6e56586236df05d58e9f225313ae16ca907531e44e076e085
tests/test_preprocess_watcher_recovery.py 30ba22e49895eccb1aa5bb86ab79ef08c8924118870cc2c7b3d9cdc94c222cb3

### Live temporary filesystem watcher — 26 December

Windows IOCP live file events passed 1/1. A separate real watchdog integration
test passed 1/1: registered temporary project, observed a source edit, stopped
the watcher and verified a changed indexed content hash in SQLite. No model
was used. Overflow/failure recovery remains synthetic 2/2; installed Hub
and native UI were not exercised.

tests/test_preprocess_live_watcher.py SHA-256
0cd4b6e74977b2088d6adfd2be12df661fd8ef2ba241610d23375ce15f653617

### Native fallback transport regression — 26 December

Current native fallback transport tests passed 9/9. They cover uncertain
transport refusal and explicit request-not-sent outcomes. This remains
isolated transport evidence, not proof of desktop user-facing fallback.

### Desktop candidate parse check — 26 December

Current edited Rust files passed rustfmt parsing with --emit stdout and
skip_children=true. rustfmt --check reports pre-existing style differences
throughout these dirty modules, so it cannot serve as a focused format gate.
This parse check does not replace compiling or running the stored-vector
receipt regression. The other owner's Cargo process remains active.

### Retired benchmark and pull transport regressions — 26 December

Current HTTP retired-model pull and benchmark gates plus evaluation route
selection tests passed 9/9. They establish isolated route and transport policy
only. No model was pulled or run, and installed Hub selection remains
unverified.

### Fresh native Ollama alias identity regression — 26 December

Current Ollama execution identity module passed 32/32 on unchanged scoped
candidate. This verifies fresh native digest fencing, equivalent resident
alias matching only when context agrees, and rejection on stale digest or
context. It remains a mocked/local HTTP identity contract; no model was
loaded and no production inference occurred.

Candidate SHA-256
src/local_ai_hub/ollama.py e1619e860fece77fb8f11c713da5307f996ee3a3e5bac7f6406ef977ed1b399b
tests/test_ollama_execution_identity.py d7760c8710940995a719fb1f5fd8d3ec77c7e5d44c2b069bf7ff7265e21ca2b7

### Candidate-bound MCP all-project and restricted status regressions — 26 December

The pytest bootstrap explicitly inserted the checkout `src` directory and
imported `local_ai_hub` before pytest startup; it asserted the package origin
was this checkout. `tests/test_mcp_preprocess_projects.py` and
`tests/test_restricted_preprocess_status.py` then passed together: 14 passed
in 7.32s, exit 0. No installed-package inference was used. This closes the
source-import blocker for these focused MCP/status checks; it does not close
native desktop receipt, installed UI, STQ3 availability, or live retrieval.

Candidate SHA-256 at test start (HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`):
- `src/local_ai_hub/mcp_tools_repo.py`: `3606E0945DC69895380576487E65C4EF3CC4354E0923570738C4CEA25A4D5065`
- `src/local_ai_hub/mcp_server.py`: `95D92A2AA9D9DFA698F5D194706D6DCA7B0B02C932FA708F37A67AC5F90FA585`
- `src/local_ai_hub/http_server.py`: `314B5B494D9629F55CFEC4BC8FED75D9635D3C2F73065604873196340CA94E2C`
- `tests/test_mcp_preprocess_projects.py`: `35D22B17A0FCF373865955B14EBA6E5F51EE5249099F1C399E9BCFF9CDF4965D`
- `tests/test_restricted_preprocess_status.py`: `3511431E1F188B6D37B51A537A4CC626E4CA9F87E52FA48EF27394071DB2D563`
### Desktop stored-vector receipt consistency fence — 26 December

The desktop receipt parser now promotes workspace vector counts only when the
reported vector and empty-vector counts add without overflow to the same
response's total `rag_chunks`. Added an inconsistent-total case to
`stored_vector_receipt_is_scoped_and_never_promotes_unknown_counts`; malformed
or mixed-generation totals remain `unknown`. The current `desktop/src/main.rs`
passed Rust parser validation using `rustfmt --emit stdout --config
skip_children=true --edition 2021`, and scoped `git diff --check` passed.
The focused Rust test is pending: unrelated DRD Cargo compilation was active
and system free memory was 0.65 GiB. No Rust build or test was started.

Candidate SHA-256: `desktop/src/main.rs`
`919238B10FE4EA3487A83D5FC090C8C27E05ED3D46655530FC9F5F80770E2546`.
### Retired 3B model route audit — 26 December

Static candidate review found no active model-role default for
`qwen2.5-coder:3b`: baseline role IDs are blank, and runtime role values route
fast/background/draft/context to MiniCPM and heavy/reasoning/general/OpenCode
to the configured Basalt STQ3 pack. The remaining exact 3B references in
`src/local_ai_hub` are capability metadata and a quantized capability alias;
`config.runtime.toml` also retains a scheduler VRAM estimate, not a model role.
Current source fences reject this host's retired model for inference and pull,
exclude it from OpenCode auto-role candidates, and filter it from implicit
evaluation selection. This is source evidence only: no Ollama/model request,
model pull, or current retirement test was run in this turn. Installed host
identity and the missing STQ3 runtime path remain open.

Candidate SHA-256:
- `defaults.toml`: `39109E87FD70D7C6F206D032221B3C30E7E971707164CDB7218099DAD2278E92`
- `config.runtime.toml`: `68934E51D774A8040A93441F14BB953CA4990797EFEEBDB3A1C24F23332E15F0`
- `src/local_ai_hub/model_retirement.py`: `4A238A225BD9A362C79B771C0FA4B145B1D3B2F2B3D4A91452A9DEA38C43897F`
- `src/local_ai_hub/http_admin.py`: `5EC57DFE6DDC11B36D873D7DB7E8073678F6A80328C0E596B4AA325DA63B252D`
- `src/local_ai_hub/http_routes_post.py`: `8987E64E311A359E8B60503AACD9A825CD8ABBDC026C719321DED9628EFEA378`
Additional source identity for retired-route review:
- `src/local_ai_hub/prompt_contracts.py`: `5926868C9F08D15782E2223CC00AA42DAA1EFB2BC597D0EB51F58D45D57E0865`

### Retired 3B model dispatch regression — 26 December

After the earlier static-only note, the current dirty candidate's focused
`python -B -m pytest -q -n 0 tests/unit/test_retired_benchmark_models.py`
passed 18/18 in 1.66s, exit 0. Its ADAMPC cases reject the retired alias on
implicit compression/selection, local review, HTTP proxy/pull and benchmark
paths before mocked backend or scheduler access. A separate OTHERPC case
keeps the host-specific rejection disabled; configured-role benchmark
selection still resolves a supported synthetic model.

Current shipped `defaults.toml` keeps text role defaults empty, so prewarm's
`fast_code` selector resolves no baseline model. Retired 3B entries still
exist in VRAM estimate metadata; they are not active model-role defaults.
This verifies source guards and synthetic routing only. It does not prove
installed service identity, actual profile-specific model availability, or
model quality.

Candidate SHA-256:
- `defaults.toml`: `DCF531E7527DA592A94027433CACF88C6B9B99B7A634E1FD975C417590663C87`
- `src/local_ai_hub/benchmark.py`: `F2603FFFF0C4C73DB03409AA14C98EEDC237443D6FC8686BAF12B26B7D188444`
- `src/local_ai_hub/model_retirement.py`: `4A238A225BD9A362C79B771C0FA4B145B1D3B2F2B3D4A91452A9DEA38C43897F`
- `src/local_ai_hub/ollama_models.py`: `A23C1EFD23605C85D370EEDA12911C49682F0FDDB4C33BD73FB1C75A5D1F4053`
- `tests/unit/test_retired_benchmark_models.py`: `B42B15FDCEC93AA180FA9DEA378D7B7B2A2DBDBDD28AF646407FEC6DF6EA861A`
### Exact configured STQ3 pack path check — 26 December

Read-only `Test-Path` confirmed that the exact `config.runtime.toml` pack
`C:\AI\models\research\basalt-20261224\Qwen4-35B-A3B-STQ-3.000bpw-16GB.basalt`
is absent; its parent directory exists. No matching STQ3 file exists directly
in that directory. Nothing was loaded, downloaded, or substituted. Candidate
config SHA-256: `68934E51D774A8040A93441F14BB953CA4990797EFEEBDB3A1C24F23332E15F0`.
### Project synthesis output-budget regression — 26 December

The checkout source package was imported before pytest startup. The exact
current-candidate regression
`tests/test_preprocessing_enrichment.py::test_project_generation_output_budget_covers_requested_schema`
passed all 5 parameter cases in 7.91s (exit 0): combined 2050-token budget,
business-only 1400, navigation-only 650, configured combined 2400, and a
combined length-stop failure. This verifies budget construction and safe
truncation handling with isolated generation doubles. It does not prove a full
synthetic project pipeline, actual model quality, or installed indexing.

Candidate SHA-256:
- `src/local_ai_hub/preprocess_cards.py`: `F885A27A5A71C5B095E31B39FA6758D2FF68A8E0A38C2E784B10A0739CB95A03`
- `tests/test_preprocessing_enrichment.py`: `3A47569D0A3A9DA6C6EB337B23996EAFBD0B388BB21604939D5FA0530363D9D0`
### CUDA preprocessing rejects CPU-only provider — 26 December

The checkout source package was preloaded before pytest. The exact
`tests/test_llama_cpp_runtime.py::LlamaCppRuntimeTests::test_mixed_preparation_rejects_cpu_fallback_for_cuda_route`
regression passed 1/1 in 1.04s (exit 0). It proves configured CUDA preparation
rejects a CPU-only loaded native provider through `ModelPreparationAdmissionRejected`;
test uses mock inventory and starts no inference. It does not prove physical
Qwen3.5 4B placement on CUDA or installed desktop behavior.

Candidate SHA-256:
- `src/local_ai_hub/ollama.py`: `E1619E860FECE77FB8F11C713DA5307F996EE3A3E5BAC7F6406EF977ED1B399B`
- `src/local_ai_hub/llama_cpp.py`: `AA78F2FC2B098AD2DB71396370C0CD510978C59117D23A2FAFFAB403CC8B8A8F`
- `tests/test_llama_cpp_runtime.py`: `E4791F50747EA0F79DAB953FC2415EF204172D25AEFF5251A673AC69F3F61CBF`
### Installed Hub and native model inventory — read-only snapshot, 26 December

One `local_ai_status` read returned installed Hub 8.2.1, high profile,
`degraded=false`, Ollama online, no active model, available GPU admission and
nominal/stale=false VRAM telemetry. Native `ollama ps` returned no resident
models. `ollama list` contained `minicpm5:15b-a2.5b-q4-k-m` (ID prefix
`e39397b48920`, 9.1 GB); `ollama show` reported architecture `minicpm5_moe`,
15.0B parameters, Q4_K_M and configured 131072 context. It did not trigger a
load. The configured Qwen3.5 4B route is a native GGUF route, not an Ollama tag;
the exact local file exists at its canonical path with registered size
3,032,091,584 bytes. Candidate `config.runtime.toml` sets profile `high`,
preprocessing to Qwen3.5 4B Q4, and `background_gpu.cpu_fallback_enabled=false`.
A separate `nvidia-smi` sample read 1% utilization and 1565/16303 MiB used.
No inference, model load, pull, or runtime mutation occurred. These observations
do not prove CUDA placement or installed source/candidate identity.
### Stored-vector receipt overflow case added — 26 December

Extended `stored_vector_receipt_is_scoped_and_never_promotes_unknown_counts`
with an overflow fixture (`u64::MAX + 1`); the checked sum must remain
`unknown`. The current `desktop/src/main.rs` passed Rust parser validation with
`rustfmt --emit stdout --config skip_children=true --edition 2021` and scoped
`git diff --check`. No Cargo build/test ran for this dirty desktop candidate;
the exact receipt regression remains pending after both active Cargo builds.

Candidate SHA-256: `desktop/src/main.rs`
`C6C9656D871D8F485C6E7B5B8557B41A7DD54871B21533916EED3FBC792E92D9`.

### Follow-up candidate-bound evidence — 26 December

This follow-up supersedes the earlier sentence saying the stored-vector Rust receipt regression was pending. At HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, the exact target ran and passed:

`cargo test --manifest-path desktop/Cargo.toml stored_vector_receipt_is_scoped_and_never_promotes_unknown_counts`

Result: 1 passed, 0 failed. Rust candidate `desktop/src/main.rs` SHA-256 `C6C9656D871D8F485C6E7B5B8557B41A7DD54871B21533916EED3FBC792E92D9`. Build emitted seven pre-existing warnings in unrelated UI files. An earlier `--exact` selector chose zero tests and is not counted.

Additional focused evidence from the same HEAD:
- F9 diagnostic archive privacy receipt: `views::archive_results::tests::diagnostics_password_is_revealed_once_per_saved_receipt_including_raw_mode` passed 1/1. Warning rendered in normal and raw modes; password stayed hidden until reveal. `archive_results.rs` SHA-256 `8ED3B94623EBFB76D7850E3BEECE8A1AEABA4F9CB02B0AEB4D2F5F15C556426C`; `archive_results_tests.rs` `43E1780FE1C2F700175DD14F6A2515C4EAED784577103B4C651227DA127F5E11`; `i18n/archive_results.rs` `719204E033246144FC038D2E5D75BE7C50C7B29E8D16FA1182FC918D3A905A07`.
- TaskStore projection cache: four focused tests passed 4/4 in 16.55s, covering arm readiness, warm/paged reuse, direct edit invalidation and edit during scan. `repo_agent_state.py` SHA-256 `0455E7C6AD4DAB1AC4614DB58D68A1CDEF0935B0FD607A4D391A2D0EBDC6B6FD`; `test_cold_task_reads.py` `3DD1DC2606E3E733B1F5ED5F238BF30D7DC74B880DFE4E53753C16BF1637D781`.
- Full IOCP watcher module passed 6/6, including real file create/edit, synthetic zero-byte overflow root rescan, fail-closed completion, rearm and later event delivery. `iocp_file_watcher.py` SHA-256 `8A0B16A7409884E3FAC0CF72F35C949AD3B66023589402AAD892A2C74D1DC141`; `test_iocp_file_watcher.py` `EBCAAE4B209FF47BEF43B11D9965A5477ED2B46D00999EF9C046B8C205BED860`.
- Supervisor transient recovery and persistent post-ready runtime-grace tests passed 2/2. This is source-level supervisor behavior, not a live installed-service restart.

Current read-only runtime snapshot: installed Hub 8.2.1 healthy, high profile, Ollama online, no active model, GPU admission available, VRAM nominal. Unity Editor was active; no inference was run. Installed desktop process PID 46060 used `bin/desktop/8.2.1/local-ai-hub-desktop.exe`; its PE version metadata was empty and its identity was not bound to current dirty HEAD. The exact configured STQ3 pack remains absent. Physical CUDA and installed-candidate UI acceptance remain NOT_VERIFIED.


### Registered preprocessing lifecycle through loopback and filesystem events — 26 December

On unchanged HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, three source-bound tests passed 3/3 in 9.62s:

- `tests/test_preprocess_isolated_lifecycle.py::test_project_lifecycle_with_lexical_fallback`: real temporary stores; register, pause/resume, full phase progression, lexical/RAG indexing, changed-source inventory request and reindex, deleted-project cleanup, recreation and re-registration.
- `tests/test_mcp_preprocess_projects.py::test_all_projects_through_real_loopback_http`: actual loopback HTTP/MCP pagination and inventory revision fence with synthetic rows.
- `tests/test_preprocess_live_watcher.py::test_real_watcher_queues_and_reindexes_changed_source`: real temporary filesystem edit observed by watcher and verified changed SQLite content hash.

The bootstrap imported `local_ai_hub` from this checkout before pytest. These checks use temporary stores and lexical fallback; no local model or inference. They do not prove installed Hub, interactive UI, semantic embedding retrieval, or CUDA placement.

Candidate SHA-256:
- `src/local_ai_hub/preprocess.py`: `14FD8BD9AA69FB58B5C7B09774C85053F010DD97C422E137F2A9645FEFC8604B`
- `src/local_ai_hub/preprocess_status.py`: `64BA383DA808BE3FFBCC38A3D1048D3D809EE7374BDD242BA5C5E49C24B3771D`
- `src/local_ai_hub/preprocess_scheduler.py`: `A3A059AA1869F6A6E56586236DF05D58E9F225313AE16CA907531E44E076E085`

### Purge recovery across process startup

The interrupted-purge regression now closes and reopens the isolated registry
before checking the pending fence and explicit retry. The focused test passed
1/1 in 1.49 s. This verifies startup repair against a temporary database,
without restarting the installed Hub. Test SHA-256
`67798DB4FE25A4A4322919DC88527A89A3D269297C75DD4E47C7A116B9249830`.

### Expanded acceptance scope

Keep the original end-to-end audit and existing task ownership. Acceptance
also covers All projects across backend, desktop and MCP, explicit fallback
when the Hub is unavailable, and preprocessing from registration through
failure, retry, pause, resume and removal. Preserve cheap capabilities in
restricted profiles and the native client fallback. Source and isolated tests
do not establish native UI or installed-runtime behavior.

Verify effective role routing without pulling models implicitly. MiniCPM5 is
the fast/context role, Qwen4 Basalt STQ3 the general role, Qwen9 NVFP4 the
vision specialist, and Qwen3.5 4B Q4 preprocessing. Respect NPU, GPU, iGPU,
CPU preference and preserve trained embeddings and rerankers. The reported
missing STQ3 pack needs actual qualification; STQ4 is not an approved substitute.
Check native Ollama tags/show/ps identity and alias rebind using fresh digest
and context. Retired models must not be implicitly selected or downloaded.
Do not treat configured routes as runtime proof or deploy without authorization.

### Purge recovery through the desktop bridge

The focused loopback HTTP/desktop bridge regression now checks that a failed
secondary purge exposes `project_cleanup_pending` and `inspect_cleanup_pending`
after a previously cached waiting status. Passed 1/1 in 9.02 s. This exercises
the bridge and temporary stores, with the secondary purge failure injected.
It does not establish native rendering or installed-service behavior.
Test SHA-256 `9E0371BFB6AEEA6D25525BCE2EF3DEBD2A1CE40FBC6BD3DC9B459C8E902AC6FE`.

### Preserve detached projects during automatic maintenance

Idle and periodic maintenance now retain missing registered roots and their
derived data, marking them waiting for access. Interrupted explicit purge
intent remains fenced. Explicit deleted-project cleanup retains its pruning
behavior. Focused isolated lifecycle, cleanup and lock tests passed 5/5 in
5.62 s. No installed service was changed.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `BF40ABC641D54BDE4444D0244B15CA33324DEFF48D561AC3EDFE2AFFED6DD5A1`
- `src/local_ai_hub/preprocess_storage.py`: `FCA0C6F448E4835F8E2DEB1F9A74C65AF51532864176E256EDC822FBB367974D`
- `tests/test_preprocess_isolated_lifecycle.py`: `84985467D8809321ED947113EBE97014F7677FC9AAB442315B01C5A6237ED7A7`
- `tests/unit/test_cascading_dead_project_cleanup.py`: `D6B1BA1B51A13FB988AE1091C61ACA0EAFDD2EC8FA5CF07E867B315F21C7E853`

### Automatic recovery of restored checkouts

Due root-access waits now queue a full inventory after the directory returns.
The durable inventory generation advances, and operator-paused projects stay
paused. Maintenance does not postpone another root's pending retry. The
isolated restoration regression passed 1/1 after correcting its simulated
retry deadline. The related HTTP/MCP scope test passed in the preceding run.
Installed service behavior remains unverified.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `2C2E584E8B1E0EC176ED593CC6C9C07B353C63DA24AC807167A480F268FB899A`
- `src/local_ai_hub/preprocess_storage.py`: `B465590E17B6EAD9DDF759B305AFE51932F245633854CEF774F4AF84E3EDF9C3`
- `tests/test_preprocess_isolated_lifecycle.py`: `F821A89E62C91A17060DE439B907B72DDF3A72F7C29BB1E7A91C54E3DB32A5FE`

The full isolated lexical lifecycle now restores the checkout through due
maintenance rather than a manual inventory request. It completes indexing
and verifies the changed content and lexical records. Passed 1/1 in 5.62 s.
Updated test SHA-256 `A212F55BC66FE964722BA4FE0F59563E5F09147337A0D664ABFADF1F6DB12390`.

### Retired identities in implicit routing

Role resolution now excludes host-retired model identities before choosing
foreground or auxiliary routes. The benchmark suite and its budget share the
resolved identities. Explicit retired requests still fail at dispatch.
Focused routing and evaluation tests passed 11/11 in 1.72 s. No inference
or model download was started.

- `src/local_ai_hub/router.py`: `528463A502CA53E13B614A3C937CE1DCB7BFB4C39ADD4071DF490ACE50C04074`
- `tests/unit/test_retired_benchmark_models.py`: `566ED20F5E40C298F788FD7257C27D461202FF983EA7741BAF53C38210E25162`

### Implicit generation respects configured roles

Generation now resolves the requested role before falling back to primary,
so configured reasoning and review identities are not shadowed. The focused
empty-route suite passed 8/8 in 1.18 s with dispatch stopped at the policy
boundary. No provider inference was performed.

- `src/local_ai_hub/service_generation.py`: `7D4EE272CAA638B50979AF6B4E1ECD265DE15D6BCF860F9AEEDEE5BDDBDF207E`
- `tests/unit/test_empty_model_routes.py`: `D80443F052192580479F12DB03031470AFBBA95FD99BC6215724CE4734EFF1B4`

### Preprocessing model isolation

Preprocessing no longer implicitly inherits the background-code model when
its own model is unset. The role graph, generation boundary and project
business synthesis use the same configured preprocessing identity. Missing
model routes remain unavailable. Focused route tests passed 9/9 in 1.25 s.
No inference or download was started.

- `src/local_ai_hub/preprocess_controls.py`: `45F5EE3F8253BA68448C11DAEAB6FDE5D11181E155DB3BB6AA9182010B25A4C5`
- `src/local_ai_hub/preprocess_cards.py`: `A42791545F819CF511BBED46FCFB15AFF8F65DCDBF140DD7DB25FEE374BF2038`
- `src/local_ai_hub/service_generation.py`: `FC903072EF508CD78D1F1C3FACE2F2CDE56C7E5D13925C9ABF9391DDF61F496D`
- `tests/unit/test_empty_model_routes.py`: `463D095DBE994E56992038B391CA46207F8B9D4C445E5F736A9A96B38C1902F2`

### Native Ollama placement ambiguity

For matching digest and requested context, identity now prefers the exact
resident name. Conflicting placements among otherwise matching aliases are
unverified. Loopback tags/show/version/ps regression passed 9/9 in 5.59 s,
including changed digest, context mismatch and ambiguous placement. This
uses a synthetic Ollama origin and does not prove installed GPU execution.

- `src/local_ai_hub/ollama.py`: `722EEDED85BAD09CA5CFE054402148C605C4440DC1F745992720B4E186506CB4`
- `tests/test_ollama_execution_identity.py`: `6DEA0D06B594C6C62A77F5306D0B418FD78AD1EC83C513AD7D2AFE127EB08E9B`

### All-project operation scope continuation

Desktop operation summaries now expose the next registered-project scope
when authorization is partitioned. Item continuation pins the observed
scope boundaries and registry revision through the desktop bridge. Refresh
returns to the first scope. Focused Python bridge and HTTP/MCP scope tests
passed 3/3 in 4.21 s. Rust source and a cursor regression were updated;
native compilation and interaction remain unverified while other builds run.

- `desktop/src/main.rs`: `92BFD498320522CB52F32D694BDD7D1642487970BF7D419BFBB8325F015B8B05`
- `desktop/src/global_operations.rs`: `0845BB19DD6C7274B54A0A9138F5F8B237D3A57F589CCC118FAD2600AF71F356`
- `tools/desktop_dispatch_observability.py`: `2164C80D880E8A928DB36C50CA77DA5B1F391D6D396BB23F056C8B6CBA38D72D`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `36E43CCEB4C4FD7B339953EB7A40CE296C65475BDCC86FDD09FBD7B7798DB7F9`

The registered-operation wire test also passed 1/1 in 11.99 s with two
explicit project partitions through HTTP, desktop bridge and MCP. Rust syntax
parsing passed. The concurrent release build for snapshot `62b0a659` contains
the same desktop scope sources after line-ending normalization. Its build
result and native interaction are still pending confirmation.
Wire test SHA-256 `60CC588F5645D16CDA3D7EAC2777402DAE7F4707138F631447DC9DA3002DBBD6`.

The matching release build handle subsequently exited. The desktop executable
was replaced at 19:15:33 local time, after the build began, with SHA-256
`361B7A573DCFFDB5DC73B66B3AA8D731C109965E1C41B530313C0E2CB054BB21`.
The external runner's exit code was not available. A new isolated egui
interaction test covers the next-projects button; its execution is pending
the shared build slot. No installed application was replaced or launched.
Test SHA-256 `C8B5D40FD1FE9F9D242025DED01E37815DDCE5DA678EBCA14EAD0D04E77E71EF`.

The focused Rust `operation_project_partition_button_requests_next_scope`
test compiled and passed 1/1. It clicks the rendered egui button and checks
the submitted scope request. The isolated native fixture produced all four
English/Czech plan and operation screenshots in
`desktop/target/ui-review/project-scope-4bfcfeec2abb40d3b13ba2fc83b1df63`.
The native fixture's general views were visually inspected. The new partition
button itself was exercised in the egui test. Installed-service interaction
remains unverified.

### Static reachability through literal module dispatch

The analyzer now follows unescaped top-level `importlib.import_module`
bindings to unique local top-level functions. It retains incomplete status
for unresolved or ambiguous targets and escaped module objects. The analysis
remains name-based at file granularity and cannot establish general Python
runtime reachability.

The focused command `python -B -m pytest -n 0 -q --tb=short tests/unit/test_reachability_analysis.py`
passed 20/20 in 0.69 s. No installed-service behavior was verified.

SHA-256 at verification
- `src/local_ai_hub/deterministic_search.py`: `F881A4B5242ACF20658E50EA58709E21E0614FC4BA76903DAC26EB1EFD355393`
- `tests/unit/test_reachability_analysis.py`: `54EF92C3120EBCC6D0EDCCBF98DCCDAFF5D8B90B98D1B6F7CE4860F5256F740D`

The supported `task_canonical_cleanup` update was acknowledged as
`req_47ad20ab1129` and its next action was read back.

Follow-up rejects rebound, decorated and star-imported target functions.
The same focused reachability file passed 21/21 in 0.61 s.
Current SHA-256 values are
`3C42024415960165A1D80B694938253D9242719BDD71A9D97D05E6BF2EF1133F`
for `deterministic_search.py` and
`48FBB17B10BCB94A85EC0B7B339694DC2002E71BE9B40D6214A22A7710C2F393`
for `test_reachability_analysis.py`.

### SYCL file-card placement fence

The file-card path now requires a measured model allocation on the selected
SYCL device before using its resident context. CPU-only, wrong-device,
ambiguous and unobserved allocations are rejected. The check is repeated
before dispatch. This does not establish physical iGPU performance or quality.

Six synthetic placement cases passed in 1.10 s. No inference was dispatched.
SHA-256 at verification
- `src/local_ai_hub/background_gpu.py`: `22A2C7B48BEE79978DA02AF69424E3D1DE514E50B8A64A6149CE9B0A68C56719`
- `tests/unit/test_preprocess_sycl_placement.py`: `F6BA0258C9E6FA1C43A444FA26C7F8C13DC13694864B9DC764318CDCDE67E614`

The follow-up moves the SYCL placement check into GPU session acquisition as
well. Rejection starts the existing retry cooldown and returns to the ordinary
CPU fallback selection. Active requests are not stopped by the rejection.
The focused placement and existing native-context tests passed 30/30 in
2.37 s. These results supersede the preceding source hashes.
Current SHA-256 values
- `src/local_ai_hub/background_gpu.py`: `D1075A7C3630D529DAB5A322B7834A1A8DBF75C95B1ED13B752D2CAFC50798BF`
- `tests/unit/test_preprocess_sycl_placement.py`: `016CA6871DE9D8B893E98E85826EF499A4EB64BB211232CE065A7B75A408F364`

### Missing registered roots in operation history

Read-only operation inventory includes historical rows for missing registered
roots only when an existing ancestor passes the normal authorization policy.
The scope revision includes missing-root availability, and the desktop disables
opening details for those rows. Denied paths remain excluded. The isolated
operation, real-store, scope and offline bridge checks passed 34/34 in 5.74 s.
The new Rust change has not been compiled or exercised interactively.

SHA-256 at verification:
- `src/local_ai_hub/registered_operation_inventory.py`: `6F339011EA71FB1C8047B16AAA86F15948FE885E326B6E99AD27C0D3C0D0F77F`
- `desktop/src/global_operations.rs`: `5F6B5B523B4D6DAC0470B81F46C351ECB9A30858592FA0D73DD38FEC408D73E4`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `E9A2CC8FDA5D9FFBF25EFFCF38C2B8A0B97BF88C65564B9B1248BD4B541E8D88`

### Missing registered roots in project catalogs

Plan catalogs and the offline Projects snapshot now retain a missing root
when its existing ancestor passes the normal repository authorization policy.
The catalog marks the root unavailable and never opens or initializes it.
The offline snapshot retains its recorded pause, phase and error. Denied or
unverifiable paths remain hidden. This display authorization grants no
repository operation permission. The focused catalog and offline bridge files
passed 24/24 in 2.56 s. Native interaction and installed behavior remain unverified.

SHA-256 at verification:
- `src/local_ai_hub/repository_scope.py`: `3007F935F63045CBB123E1AE647989BB7D9CA4CD33AE87DE23A39543A96902D1`
- `src/local_ai_hub/registered_plan_catalog.py`: `F5C68E1EBE40F59A324C6359275D7055C9C5840F75F1323006AB75249D7448A6`
- `tools/desktop_offline_projects.py`: `21CE1AAF2C6CE606B9F40AC2C8EB6903F47921767D8C815546ED436D41D95720`
- `tests/unit/test_registered_plan_catalog.py`: `6E7694C8EBD98E37EDA66BC81345F85D7CCEA576385E7A21A308BBFED4D5FD88`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `79202EC1F392621A85582EC03CA6148840B5F5BB3A32CA8CDCFFE2FD8B921D94`

### Offline desktop project selection

The explicit Projects read and project picker can now request an existing
local registry when the Hub is unreachable. The snapshot is marked stale.
Only roots that pass the existing authorization policy are returned. The
recorded pause, phase, error and retry times are retained; live progress is
unknown. Unverified roots are counted without exposing their paths. No service
is started. The isolated desktop bridge tests passed 4/4 in 2.34 s. Native
rendering and installed behavior remain unverified. Production Rust
`cargo check --offline --locked -j 1 --manifest-path desktop/Cargo.toml` passed
with three unrelated warnings. This checks compilation, not interactive UX or
the Rust test harness. The scoped source hashes below matched after the check.

SHA-256 at verification:
- `tools/desktop_offline_projects.py`: `89FC689362DB62E576A0D3CDB9E5FA121BB4389982568E4708DDF7BE96D6D4F0`
- `tools/desktop.py`: `AE7F6DF7EF3056DB2269E6EA609936FC2283D5A7F9E21CF8F6A1712C8FAB1F2E`
- `desktop/src/inventory_prefetch.rs`: `7FB38F5731BEFFB193370788ABF5733FDD657404954F1680EA6638596D18C5A6`
- `desktop/src/shell.rs`: `96F69444CFEC93C78D369D2D7B126174CAA463A09B35575D4BC336DB8483D1AA`
- `desktop/src/summary.rs`: `8B9DD17C55E5CA0B8971D15B5E260C4B6C24D55AF02A3D49919394ECDD68BFAE`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `590A21EF33FC4AEAA8FC6DB872C9DF7D02D39FF1DAF1748C51AABFBCA19CFCEE`

### Offline desktop All projects snapshots

When the preflight cannot reach the Hub, the desktop bridge can read existing
registered plan and operation stores using the configured root policy. The
native views label these results as local snapshots. No fallback is attempted
after an API request is dispatched or rejected. Missing stores remain
unavailable. The isolated registry/bridge tests and registered catalog MCP
tests passed 13/13 in 5.85 s. Native interactive rendering and installed-service
behavior were not verified by this run. The offline file then passed 3/3 in
1.98 s with isolated TOML and a changed-registry continuation rejection.

SHA-256 at verification:
- `tools/desktop_dispatch_coordination.py`: `339823FDB1063AC05589DDDBF24A3A476C6ECB79708829E56E30D80597BC877D`
- `tools/desktop_dispatch_observability.py`: `67B0996412886AF1E9DE1B58538E61C0DC4F2BE8F421A07BF0A8CFB5BDA73425`
- `desktop/src/global_scope.rs`: `AE756FA35DE4F8E2307626DEE9258DE6907269DE37B987409741A66138AFFCA6`
- `desktop/src/global_operations.rs`: `7D7B1E06E07D35EA9D5B430B2E0B56D4F3636008B27086AAEE72CB1B9774A649`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `E787B42DE65B6A1E870C27FB663687E1F5B6EE1BE69B6B3E53FB7D3BC605D86D`

The expanded acceptance scope also includes explicit All projects coverage,
preprocessing lifecycle and observable fallback, and role-specific model
routing. Source and isolated tests do not establish native UX or production
behavior. Preserve the existing configured model routes until their actual
provider, capability and availability are verified. In particular, do not
silently substitute an unqualified STQ4 pack for a missing STQ3 pack. Keep
fine-tuned embeddings and reranking intact. No deployment or restart is
implied by source validation.

The native goal interface exposes status changes only, so its objective could
not be edited. The existing authoritative plan `plan_e2840d6c5f47` carries the
expanded acceptance scope. Its `task_runtime` update was acknowledged by the
supported API as `req_00e0ecd62f79` and the stored task was read back locally
after the read API transport failed before sending (`req_05b0fe29b405`).

Role targets from the operator handoff are MiniCPM5 15B Q4 for fast, draft,
background and context relevance, Qwen4 35B Basalt STQ3 for other roles,
Qwen9B NVFP4 for specialist vision, and Qwen3.5 4B Q4 for preprocessing.
Check actual capability and provider availability before using these targets.
Retain NPU, GPU, iGPU and CPU preference with supported fallbacks. Check
retired benchmark defaults and explicit selection separately. Recheck weight
identity on startup or actual replacement, without hashing weights on each
ordinary model switch. The all-project Plan and Operations integration bundle
has no verified location yet. Do not apply a partial or unrelated patch.

### Offline preprocessing qualification comparison

`python -m tools.compare_preprocess_qualifications baseline.json candidate.json`
compares existing complete, identity-confirmed live file-card reports. It
requires the same host, hardware, scope and labelled case set, checks host
measurement identity, and reports quality metrics and available resource
observations. Missing measurements remain empty. It does not activate a model
or establish that a GPU is integrated. The existing native qualification adapter
requires verified CPU execution. Physical iGPU qualification and a sufficiently
large reviewed same-workload run remain open.

The focused synthetic comparison tests passed 8/8 in 1.21 s. No model was run.
SHA-256 at verification
- `tools/compare_preprocess_qualifications.py`: `7EE59C305AFCED3549BB6558D6AD41D0E554F7310FFBBB6679A046CCA28B5258`
- `tests/unit/test_preprocess_qualification_comparison.py`: `50710B71DA1E6182490DE145D74081CCCE0C66DCF96058C32D5FD106C7693D99`

### All projects native continuation click

The compiled egui test now clicks Next plans in the full desktop view. It
asserts the outgoing read carries both registry and same-project plan revisions,
and rejects a response from a changed registry. The exact test
`global_catalog_next_plans_click_sends_fenced_read` passed 1/1 with
`cargo test --offline -j 1 --manifest-path desktop/Cargo.toml global_catalog_next_plans_click_sends_fenced_read`.
Seven unrelated compiler warnings remain. This is native UI input/render
evidence with a fixture. Installed interactive navigation remains unverified.

SHA-256 at verification:
- `desktop/src/global_scope.rs`: `255E45353860B949184F46455AA3E924927B742963BED90FCD750F7DB0EAD6E7`

### Scoped preprocessing cancellation

The HTTP/MCP lifecycle regression now cancels a resumed project through MCP, checks its
durable paused state and unchanged inventory generation, verifies the other
project remains active, and resumes the cancelled project. The focused test
passed 1/1 in 9.74 s against isolated stores. Cancellation preserves reusable
cache and is implemented as a resumable stop. This does not verify installed
desktop controls or live workers.

Test SHA-256 `AC5AB73E7A5123AA31FD57619AF975BD43CFD743331699526725A7E331A75821`
for `tests/test_http_preprocess_pause_lifecycle.py`.

The native goal API exposes status updates only. Its original objective stays
active. Expanded acceptance and model-routing boundaries are recorded in the
existing canonical plan description and task updates.

Paused project cards now show that the current checkpoint is finishing when
the backend reports an executing step. Idle, reserved and unknown observations
do not claim a running checkpoint. The compiled English/Czech egui fixture
test `paused_project_shows_only_observed_finishing_checkpoint` passed 1/1.
Installed interactive behavior remains unverified.

SHA-256 at verification:
- `desktop/src/views/projects.rs`: `562A53331A4DDA9086A873DB64C2FF3E3AC633AF7DA1A9137130077D4248405A`
- `desktop/src/views/i18n/projects.rs`: `D14F0E2CE20E8FD224C6F0AB6BD2B40B877DFE9EFD8E039CDC2CE57F00699C40`

### Projection publication and malformed IOCP batches

Canonical writes through plan storage now invalidate the local projection
generation before and after atomic publication, including failure paths. This
prevents a read during publication from leaving an old cached generation after
the write returns, even when the watcher callback has not arrived.
The IOCP parser validates the whole notification batch before delivering paths.
Malformed batches request a rescan and the worker announces rearm.
The watcher suite, local publication fence and storage hardening checks passed
25/25 in 1.42 s. External edits still depend on asynchronous notification
delivery. Immediate visibility before a notification is not established.

SHA-256 at verification:
- `src/local_ai_hub/iocp_file_watcher.py`: `7D36D00F3986895A38173F07F5BC1D9E4E64E7909DC58AA1148E7414AB9568A8`
- `src/local_ai_hub/repo_agent_state.py`: `6122F912E46641BA4F37B625FCF069264E32086166261A79D98273D508AB7391`
- `src/local_ai_hub/repo_plan/storage.py`: `6BC63550D145C6200168793A5B3303E81DAE41949FAB975A0CD3F75D44528F69`
- `tests/test_iocp_file_watcher.py`: `00BF6DAB83D61D63B1FA09690A5915567551C868126F9997B4E9CAC2A00856E7`
- `tests/test_cold_task_reads.py`: `8586261445123450E10C4A4227E29EBF34A29F9396809B9B4EF625037C05FDAB`

Projection cache entries now expire after 10 seconds measured from scan start.
The next read reconciles the filesystem even if an external edit delivered no
notification. Normal notifications and local writes still invalidate immediately.
This bounds cache reuse, not idle background detection or instantaneous external
visibility. The full focused cold-read file passed 12/12 in 17.09 s, including
silent event loss and warm reuse within the freshness window.

SHA-256 at verification:
- `src/local_ai_hub/repo_agent_state.py`: `56F38C1DF96C701C8B44F6E400316DDDF885FB521DC20E56A74104CC1341DE43`
- `tests/test_cold_task_reads.py`: `7979BAE275A415C3BCA23A66345A77C3D6295E7800891569442B92E2DD6FA89F`

Repeated notifications during both generation scans now reject the unstable
result with the retryable `projection_generation_unstable` diagnostic.
The cold-read suite passed 14/14 in 21.94 s. This protects scans against
observed changes. External changes before notification delivery can still be
visible only after notification or cache expiry.

SHA-256 at verification:
- `src/local_ai_hub/repo_agent_state.py`: `39E015D1767BFEF88C2BA0DD874A28932B31F43D267299E78A0C470CFE268FDF`
- `tests/test_cold_task_reads.py`: `919EB31291D7607C46412CA3A67F0AFB0679F2CAE0D9D43541FA5089F5622135`

### Transactional projection coverage guards

SQLite now invalidates a projection snapshot when its record inventory changes
or a required task, memory or incident identity is removed or changed. A
rebuild verifies coverage before publishing the snapshot. Warm checks validate
the exact guard definitions and compare the generation and snapshot checksum
without enumerating every projection record. Missing or altered guards retain the full coverage
check. Existing version 6 snapshots rebuild under version 7 on next use.

The projection integrity, cold-read and schema-preflight suites passed 55/55
in 56.37 s. Tests cover a guarded hit without inventory enumeration, deleted
rows, missing guards and corrupt snapshot checksums. Installed runtime performance remains unmeasured.

SHA-256 at verification:
- `src/local_ai_hub/projection_guards.py`: `9102E86AA4D7F8A15D9B49039E4786ACCCFA2DC6E440E713785B2B254F7ADF54`
- `src/local_ai_hub/agent_events.py`: `FAC69116CC6D1B0C18275540A6A4E302BC455E074F04D084BF322C74644E4E31`
- `src/local_ai_hub/repo_agent_state.py`: `DCA901FE0FC6CE4ED1A68F00601CF5C80CCA3A36DC1D2C2E18F399C4598A016E`
- `tests/test_agent_state_projection_integrity.py`: `BAA5E0FCA76E59A95816153FE5671845F81AE8418E4F183C5360B9F17ADD4EEB`

The subsequent legacy snapshot upgrade regression passed 1/1 in 1.23 s.
It removes the guards, restores a version 6 snapshot, and verifies a version 7
rebuild with the guards installed. The separate projection rebuild and task
scope suites passed 51 tests with one symlink test skipped because directory
symlinks were unavailable. Current test file SHA-256
`BD56101B37C219327FBB2F785CAC027D7D16250CD28D48C88E546C7FAC111F00`.

The selected-project indexing menu now exposes Cancel indexing (keep cache).
The desktop adapter requires confirmation and forwards only the explicit root
to the existing cancellation endpoint. The compiled egui click test passed
1/1 and the focused adapter test passed 1/1 in 1.20 s. The separate HTTP test
above verifies the resumable stop. Installed interactive operation remains
unverified. Seven unrelated Rust warnings remain.

SHA-256 at verification:
- `desktop/src/views/projects.rs`: `0CFBB992839C8F8E4CF5B8FDECEC2BAC104BD204316CB35B60738FDA2D319844`
- `desktop/src/views/i18n/projects.rs`: `99B090CFC0F897B0E86792BAA5741FCBA76CE2472A47CB809D6D7147B0438A58`
- `tools/desktop_dispatch_state.py`: `72F20559ABA3DECDABEF1307E94DBB1A6682F48D9B7E1947874AA43CDD86E319`
- `tests/test_desktop_control.py`: `5F2FB039A65BBBC71F2E77497875387826EFA0C3F338D3AB4D62F98574872AE3`

The supported `task_runtime` update was acknowledged as `req_cfed91ef4983`;
the stored next action was read back.

### Preprocessing error diagnostics and recovery guidance

Known storage, access, missing-file and timeout exceptions now produce safe
codes when no explicit code is supplied. Unknown exceptions remain unclassified.
The desktop maps these codes to localized guidance, including waiting rows.
The isolated Python classification and lifecycle tests passed 13/13 in
13.80 s. `cargo check --offline -j 1 --manifest-path desktop/Cargo.toml`
exited 0 in 10.72 s with three unrelated warnings. The Rust test and actual
interactive rendering were not run. No installed service was changed.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_status.py`: `D20A6B6A595ED3335F74BD5FE8145502EF19F9497A251460732DDD211B567D01`
- `src/local_ai_hub/preprocess_scheduler.py`: `64D56F3694D7522287C110C28635FC32E1595FA0D881011FF29FFFFE58873ABF`
- `desktop/src/views/projects.rs`: `99065161DF6FA96FB438330E127743B455BF6BE731CD81D37D4AA5A1462E7B16`
- `desktop/src/views/i18n/projects.rs`: `A77A36A5310CCFE18422ECC5954F62A308788990AFD3D172C477A890B152D55A`
- `tests/unit/test_preprocess_error_codes.py`: `16CFF787ECA0132FAE362347DD0A00A32D5F68237883A5D16C79F1F4F7C237B1`
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `F6000AE1CEA2011A10B8F9835B2D55221E52386427E1AABF7D5F2EFCEA301083`

The supported `task_runtime` update was acknowledged as `req_1a8af2e4240f`
and the stored next action was read back.

### Unconfirmed preprocessing writes

Write actor timeouts can leave a running transaction with unknown outcome.
Such failures now close project admission, expose `write_outcome_unknown`,
and require explicit resume with a fresh inventory request. The in-memory
fence remains closed if recording the durable pause fails. A process restart
after a failed pause write cannot preserve this in-memory fence. Rolled-back
SQLite batches retain their storage error classification.

The focused error, lifecycle and resume tests passed 20/20 in 12.43 s.
Desktop cargo check exited 0 with three unrelated warnings. Interactive UI
and installed-service recovery remain unverified.

SHA-256 at verification:
- `preprocess.py`: `D2B8B03C55B177B5FEF7BFA7BF9BA5E4EDC93B9AC318934ADB56D604CB2C4EC8`
- `preprocess_controls.py`: `6F1F4A9839262CCE426AA5133DD6C3AA40325B9D4B63401BFC67B5881E7A61A5`
- `preprocess_storage.py`: `85BB87E32FE0761086AADDAFC5E365F03E36790FADA12C091369E3DC677A780F`
- `preprocess_registry.py`: `3A9D5E72321C5FF01B38222D8E80C57A6C6727C6C342B4155106FC5A6CA921F8`
- `preprocess_scheduler.py`: `74D893AB22EE6A806F5EB6FC44B870C1859C11700104A71A7ACA87B187CAA1C5`
- `preprocess_status.py`: `58DCCF8175A5546679662EEDEA35077B7986FEF3C19B21C5E3E9AC7553A05D8C`
- `desktop/src/views/projects.rs`: `6D8608D76DA9B5B5D017043CB59A209C9CFAB4FDC12464C0B586755CDC8F74D6`
- `desktop/src/views/i18n/projects.rs`: `4D1A5D37A492F2DE8774810E39E501E1DCA5A988202241B54D8EB381A677C77A`
- `tests/unit/test_preprocess_error_codes.py`: `931B684C22B1E52CA9BF6B7001E3A6E5491DEE42A987338EC6D5C14F753E1237`
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `0169280FBEBF0EC668AB6788060214AA6213DEFB1A419DE9AC0B777984ED557B`

The supported `task_runtime` update was acknowledged as `req_2ab1fa7f85a8`;
the stored next action was read back.

### Interrupted checkpoints at startup

Startup now pauses previously running checkpoints with
`checkpoint_outcome_unknown` and requires explicit resume with inventory
reconciliation. Graceful close releases running rows only after workers stop
and no unconfirmed writes remain. If registry repair fails, global admission
stays closed; battery recovery cannot reopen it. Explicit manual resume
reconciles running rows before reopening admission.

The isolated durability suite passed 6/6 in 2.50 s, including simulated crash,
clean close and failed startup repair. Desktop cargo check exited 0 with three
unrelated warnings. Real installed restart and interactive UI remain unverified.

SHA-256 at verification:
- `preprocess.py`: `C0C3551E547A3AFFDEFFF23E33FFE45D92ED8213BC81854E20C84E5FEF4C4D85`
- `preprocess_controls.py`: `D146EF55776063E43560A3EBF6FA23C8D4B4537B5E633A38D988D4EE6C45C550`
- `preprocess_storage.py`: `4E4244C91244EC277098F8FA40F6E50FCEA515A20130DADDF007C49B187C51D8`
- `preprocess_registry.py`: `314AAE513A20B5215378C6C74ED90B524151A97BF41A438EAC0210CEDFB671E2`
- `preprocess_status.py`: `8E6036EB8E309ACC3309C4BC0DDB3DFEF04BE3013639832842E3835AF40B8574`
- `desktop/src/views/projects.rs`: `134813098D753A2C96B7A4A3E4CFE4917029FA42691FF8DCB8A3EC35B689BFC2`
- `desktop/src/views/i18n/projects.rs`: `4AD29AE1D2337A39188D50B823604CB822CB739C5ECA13605AB96B5C699BAE23`
- `tests/test_preprocess_resume_durability.py`: `45016E4354D4AED3AF8D5CFD100DD9508C39CE4E51D6B570627015FF03BDEF15`

The supported `task_runtime` update was acknowledged as `req_e7788de67ed6`;
the stored next action was read back.

### Native checkpoint guidance rendering

The focused egui frame test renders interrupted-checkpoint guidance in English
and Czech for paused and waiting cards. It passed 1/1 after correcting the test
to account for the visible “Last indexing error” prefix. This is headless
native rendering evidence. Installed interactive navigation remains unverified.
`cargo test --offline -j 1 --manifest-path desktop/Cargo.toml interrupted_checkpoint_guidance_renders_in_project_card`
exited 0 with seven unrelated warnings.

`desktop/src/views/projects.rs` SHA-256 at verification:
`373A50008D1C15EBC36C5951B43546B8AF751B29D44BE70D01947D176DBA6E9A`.

The supported `task_runtime` update was acknowledged as `req_f623e6e45818`;
the stored next action was read back.
- `src/local_ai_hub/rag.py`: `428EB986A3915409E17BF40D71FBD1602BAD8D79C144E3EFCD28281073FA748C`
- `src/local_ai_hub/mcp_tools_repo.py`: `3606E0945DC69895380576487E65C4EF3CC4354E0923570738C4CEA25A4D5065`
- `src/local_ai_hub/mcp_server.py`: `95D92A2AA9D9DFA698F5D194706D6DCA7B0B02C932FA708F37A67AC5F90FA585`
- `tests/test_preprocess_isolated_lifecycle.py`: `5870B4901B6AD32F6ECF53173659002F5271B571E138BE4A5FFFA1D49E3A4299`
- `tests/test_mcp_preprocess_projects.py`: `35D22B17A0FCF373865955B14EBA6E5F51EE5249099F1C399E9BCFF9CDF4965D`
- `tests/test_preprocess_live_watcher.py`: `0CD4B6E74977B2088D6ADFD2BE12DF661FD8EF2BA241610D23375CE15F653617`

Physical Qwen3.5 CUDA execution and source-bound installed UI acceptance remain NOT_VERIFIED. Unity Editor was active during this checkpoint, so no inference was started.

### Unavailable embedding route projection — 26 December

The focused regression `test_status_projection_distinguishes_unavailable_route_from_measured_empty_and_known_workspace` passed 1/1 after fixing its fixture to accept the current `include_vector_coverage` keyword. It verifies unavailable coverage remains `unavailable` with counts unknown, while measured empty and known legacy workspaces remain distinct. This is projection-level evidence; it does not join that state to the all-projects loopback response or visible desktop UI. The test-only fixture edit did not change production behavior.

Candidate SHA-256:
- `src/local_ai_hub/preprocess_status.py`: `64BA383DA808BE3FFBCC38A3D1048D3D809EE7374BDD242BA5C5E49C24B3771D`
- `tests/unit/test_preprocess_metadata_alias_status.py`: `6C90B2A8BCE562A518163469BE055F9AC71010845FDAA8371C56796A6094436E`

### Retired 3B model dispatch and native Ollama inventory — 26 December

Current read-only native Ollama inventory: `/api/ps` returned no resident models. `/api/tags` contained MiniCPM5 digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`; filtered names contained no `qwen2.5-coder:3b` alias. `/api/show` for MiniCPM5 returned model metadata but no digest, so tag digest remains the artifact identity source; no load or inference was triggered. Installed Hub status returned 8.2.1, online, no active model; VRAM telemetry was unavailable/stale in this sample.

Checkout defaults leave model-role fields blank; `config.runtime.toml` selects MiniCPM5 for fast/background/draft/context relevance, Qwen3.5 4B for preprocessing, and Basalt STQ3 for heavy/general/reasoning/OpenCode. The defaults retain Qwen2.5-Coder 3B scheduler estimate and prompt-capability entries; these are not role selection. AdamPC host guards were exercised through isolated routes: effective foreground benchmark selection skips retired fast route when primary exists, explicit retired benchmark returns terminal 409 before backend, `/api/chat` proxy rejects before provider, and retired model pull rejects before provider. The three benchmark/identity cases and proxy test passed; the pull test passed on isolated rerun after one combined-run fixture setup error. This proves source and synthetic HTTP guards, not installed process binding or model quality.

Candidate SHA-256:
- `src/local_ai_hub/model_retirement.py`: `4A238A225BD9A362C79B771C0FA4B145B1D3B2F2B3D4A91452A9DEA38C43897F`
- `src/local_ai_hub/service_delegation.py`: `7D9FC6682F7E40F39C49C14D68B6050D4904C608815DB58E3118C66937A621E8`
- `src/local_ai_hub/app_runtime.py`: `3E5001F83BA7904C1F2111F84F15F707EEDBCC5F48293175341A845523FCF05D`
- `tests/test_benchmark_route_identity.py`: `5CE2A83CD039C5A44FA2CD5ED0E1557E031263F586AE758B41E6296439CACD72`
- `tests/test_http_retired_benchmark.py`: `017C082A7C98844D122FD44E3B85148046BD0ED58FCB2A04A7CEC355AE164646`
- `tests/test_http_retired_proxy.py`: `DE3CB4B8CC1CB6ED0AC158BF06348C2DFDB1AC8345650DC5B996F0B3CFD11964`
- `tests/test_http_retired_pull.py`: `68065C1EF551B7144015D6E711333CAF1570E66FF82F700EFFA88433E7D9CF9C`

At 10:31 UTC on 26 December, read-only host inventory found Unity processes, two Cargo and two rustc processes, Ollama plus a llama-server, and GPU at 1% with 1445/16303 MiB allocated. No inference was started. This supersedes older process/load snapshots for the immediate decision. The resident-alias execution identity suite previously passed 6/6 on unchanged `ollama.py` and test hashes; because `/api/ps` is empty now, a real warm alias is not present for live placement proof.

### Scoped unavailable-vector-coverage MCP wire — 26 December

Added `test_unavailable_vector_coverage_survives_loopback_http_and_mcp`; exact test passed 1/1. It sends `mode=vector_coverage` through the real MCP client and loopback HTTP route, verifies scoped status request reaches the service with `include_vector_coverage=true`, and confirms compact response preserves `unavailable`, profile, and route epoch. Unknown count fields may be omitted by compact wire; test asserts they never become zero. Separate `test_status_projection_distinguishes_unavailable_route_from_measured_empty_and_known_workspace` passed 1/1 for backend projection. Desktop consumer source accepts counts as measured only after checked sums; missing or inconsistent values map to `unknown`. This is transport and source evidence, not native desktop UI proof or real provider outage.

Candidate SHA-256:
- `src/local_ai_hub/mcp_tools_repo.py`: `3606E0945DC69895380576487E65C4EF3CC4354E0923570738C4CEA25A4D5065`
- `src/local_ai_hub/service_review.py`: `2FB53E8EC8761B5177E7B49ACF686152B1E304A4A9C099600A8A7C680F75C51E`
- `src/local_ai_hub/http_routes_post.py`: `8987E64E311A359E8B60503AACD9A825CD8ABBDC026C719321DED9628EFEA378`
- `tests/test_preprocess_vector_coverage_wire.py`: `B898F7569AC98CB338788BB3385376E4DA2D5146DD592EE25BB1BDDF30F58C29`
- `desktop/src/main.rs`: `C6C9656D871D8F485C6E7B5B8557B41A7DD54871B21533916EED3FBC792E92D9`

### User-approved Ollama resident alias identity — 26 December

The user approved accepting a resident alias when the configured model's freshly fenced digest matches the resident `/api/ps` digest and the requested context matches. At HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, the focused stubbed regression `tests/test_ollama_execution_identity.py::test_execution_identity_rebinds_residency_to_same_digest_alias` passed 1/1 in 1.17s. Source and test hashes remained unchanged across the run:

- `src/local_ai_hub/ollama.py`: `E1619E860FECE77FB8F11C713DA5307F996EE3A3E5BAC7F6406EF977ED1B399B`
- `tests/test_ollama_execution_identity.py`: `D7760C8710940995A719FB1F5FD8D3EC77C7E5D44C2B069BF7FF7265E21CA2B7`

This proves the requested source contract against a synthetic resident inventory. No warm native alias was present, so live placement and physical inference remain `NOT_VERIFIED`.

### Resident alias identity safety boundaries — 26 December

On unchanged candidate HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, three additional focused selectors passed 7/7: stale resident digest rejection; context match/mismatch cases; and requested alias rebinding during the metadata read. Together with the positive same-digest alias case above, source contract coverage is 8/8. This remains synthetic Ollama inventory evidence; no resident native alias or physical inference was available.

### STQ3 pack presence and current Hub status correction — 26 December

A read-only snapshot at 2026-12-26 11:01 UTC superseded the earlier missing-pack observation. The configured pack path existed at 28,511,192,485 bytes. The configured Basalt executable, Python and identity-proof file also existed. One `local_ai_status` read (`req_1da2b04a2b4b`, HTTP 200) reported installed Hub 8.2.1 healthy, `active_model=null`, and VRAM telemetry `sample_pending`, stale and unknown. No model was loaded or inference started.

### STQ3 stat-only admission proof — 26 December

At HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, a bounded `python -B` check invoked current `valid_basalt_file_receipt` on the configured STQ3 pack and Basalt executable. Both receipts matched current file stat identity. The proof runtime version and recorded pack/engine digests matched registered STQ3/runtime pins. These are the checks used by the source's STQ3 native-admission fence; no model bytes were read or hashed. The check did not start Basalt or verify CUDA placement.

Candidate SHA-256:
- `config.runtime.toml`: `72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C`
- `src/local_ai_hub/basalt_identity.py`: `F263C9922CE982A350FC3A86536C548F48DF2651D576C4DEC45A3C549E0A7344`
- `src/local_ai_hub/basalt_provider.py`: `4E28B8997204B12B9133D204D39180E9E55FD20FC4D82EF77CB441C9B96B7A8A`
- `src/local_ai_hub/basalt_distribution.py`: `0CBC5CE176ADB16B83EC3E45DD4946631E3BC369CA917609AA65312859465095`

### STQ3 configured long-context reference check — 26 December

Using the exact checkout `config.runtime.toml` route and stat-valid pinned identity proof, current `reference_long_context_limit` returned `262144` for `basalt:qwen4-35b-a3b-stq3`. This is the source reference-setting gate, not evidence that the running device has that context resident or enough free VRAM. At 11:08 UTC, GPU use was 13,561/16,303 MiB with four `llama-server` processes and two Cargo builds present; no model load was attempted.

### Live Hub service wheel versus dirty source — 26 December

Read-only process/socket inspection at 2026-12-26 11:15 UTC showed `127.0.0.1:11436` owned by PID 44240 (`pythonw.exe`), launched from this checkout's `tools/service_entry.py`; child PID 48360 ran `python -m local_ai_hub.http_server`. The launcher's `_service_source` logic selects the installed package because `.venv/Lib/site-packages/local_ai_hub-8.2.1.dist-info/direct_url.json` records a non-editable wheel, not an editable checkout. That file records wheel SHA-256 `ceb26e9256116921adc2dea9e47bc8ed6e6102ad7daf131b6795a923ba76eb77` and wheel URI `file:///C:/Users/Adam/AppData/Local/Temp/hub-final-wheel-20261226065648/local_ai_hub-8.2.1-py3-none-any.whl`.

The child started at 05:58 UTC. Installed `http_server.py` timestamp was 05:57 UTC; dirty source `src/local_ai_hub/http_server.py` timestamp was 08:53 UTC. The live service therefore does not prove behavior of current HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`. No service update or restart occurred.

Identity SHA-256:
- `tools/service_entry.py`: `11799487D3B6FF2AC34B4D5B0CBDEC69E04472361091BC34287893F0DB7C7EA1`
- `src/local_ai_hub/http_server.py`: `314B5B494D9629F55CFEC4BC8FED75D9635D3C2F73065604873196340CA94E2C`
- `.venv/Lib/site-packages/local_ai_hub/http_server.py`: `882FECE5D3E29307C0D740DE8E7E47054FE5100CC5F01614AE4131D5A3FCD871`
- `.venv/Lib/site-packages/local_ai_hub-8.2.1.dist-info/direct_url.json`: `5EA4D5BB3102A032014C98923821884FA590408158A72075C35F79C66F5440B8`

A read-only recheck at 2026-12-26 11:23 UTC confirmed listener PID 44240
and Hub child PIDs 48360/24824 still use that same non-editable wheel. The
source/install hashes remain unchanged; current dirty source is still not the
running candidate. No install or restart occurred.

At 11:26 UTC, one `local_ai_status` read returned Hub 8.2.1 online and healthy,
Ollama online, no active model, GPU admission available, and nominal VRAM.
Capabilities were truncated in the compact response. This confirms service
readiness only; it does not bind installed behavior to current dirty source or
verify All projects, native fallback, or preprocessing lifecycle.

### Current preprocessing projection regression — 26 December

At HEAD `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`, a serial 12-module
preprocessing/status/All-projects selector run reported 139 passed and one
failed in 113.92s. The failure was
`tests/unit/test_preprocess_lifecycle_isolated.py::test_directory_invalidation_ignores_outside_and_generated_paths`:
its `request_project_inventory` stub only recorded the requested root, while
the test also asserted `_watch_revisions`, which the real method updates.
Production `request_project_inventory` owns that revision increment, and
`test_full_inventory_hides_watcher_fingerprint_until_complete` separately
exercises the real method. Removed the invalid assertion from the filtered-path
fixture; the exact selector then passed 1/1 in 1.53s. The other 139 results
remain from the first run; the 12-module set was not rerun after the test-only
fixture correction. Scoped `git diff --check` passed.

Candidate SHA-256:
- `src/local_ai_hub/preprocess_status.py`: `E3AA8274AABC10ADBF09CEDC6845D1345E8F3B734A14E351E08529B80E2AF0FC`
- `src/local_ai_hub/preprocess_registry.py`: `1CAB20B6F1004DE5EEBDE04D824FCAC377E9CCEDEA54439AD7A67296FC9F72DB`
- `tests/unit/test_preprocess_metadata_alias_status.py`: `E8B6609044813F98CE86D497CA98A4D87E00B44F82FB0D9D0DFEA59FB0D94989`
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `5541E8E3C8541B8F8A14FD728C6AE2967741473CFBE937C2640450CF69446270`

### Overlapping directory moves during an in-flight inventory — 26 December

Current dirty candidate at `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4`:
`tests/unit/test_preprocess_lifecycle_isolated.py::test_overlapping_directory_moves_during_inventory_reconcile_latest_tree`
passed serially, 1/1 in 8.95s, exit 0. The test pauses a captured inventory,
moves `src` to `moved` and then `latest`, sends two concurrent directory
invalidations, and verifies both generation increments, a completed fresh
inventory, and declarations/file references only under `latest`.

This verifies the in-flight snapshot race and latest-tree reconciliation at
the preprocessor invalidation boundary. Events are injected through
`notify_directory_changed`; this is not proof of OS watcher delivery or IOCP
overflow recovery. It also does not verify installed-service behavior.

Candidate SHA-256:
- `src/local_ai_hub/preprocess.py`: `14FD8BD9AA69FB58B5C7B09774C85053F010DD97C422E137F2A9645FEFC8604B`
- `src/local_ai_hub/preprocess_inventory.py`: `9737A23467F0C33C030EA5C7009296009FE04DBCC99581D4F3EEAE5A69EF2254`
- `src/local_ai_hub/preprocess_registry.py`: `1CAB20B6F1004DE5EEBDE04D824FCAC377E9CCEDEA54439AD7A67296FC9F72DB`
- `src/local_ai_hub/deterministic.py`: `76D2DEBCDFB466E32CAF843DDE9737A7587C8733C8E767B821B940225F5F3BD1`
- `src/local_ai_hub/code_index.py`: `08A39D124046A2F3E40AE4BFB7417AB5A26EE523954C65B538EF199A3868A2B4`
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `9798F114BD882ED265D399B1C23A73A3E4541C2C00101DA3D54A3EA67BF8D696`

This verifies focused source projections, not installed-runtime acceptance.

### Windows IOCP overflow and recovery regression — 26 December

`tests/test_iocp_file_watcher.py` passed 6/6 in 1.09s on the current dirty
candidate. Synthetic completion tests cover successful zero-byte buffer
overflow, failed completion, root invalidation, watcher re-arm, later event
delivery, and unexpected worker exit publishing `watcher_error`. A callback-only
watcher regression also confirms events and path history do not accumulate when
queueing is disabled. This validates the worker contract with mocked Windows
completion calls; it does not force a real buffer overflow against the
installed Hub.

Candidate SHA-256:
- `src/local_ai_hub/iocp_file_watcher.py`: `8A0B16A7409884E3FAC0CF72F35C949AD3B66023589402AAD892A2C74D1DC141`
- `src/local_ai_hub/preprocess_watchdog.py`: `54A7449761B215F1070E43D2E9019F029B0017BC009B5D497CE03F0DC22399EF`
- `tests/test_iocp_file_watcher.py`: `EBCAAE4B209FF47BEF43B11D9965A5477ED2B46D00999EF9C046B8C205BED860`

On the same watchdog source hash, the real temporary-filesystem integration
`tests/test_preprocess_live_watcher.py::test_real_watcher_queues_and_reindexes_changed_source`
passed 1/1 in 5.73s, including verified changed SQLite content hash. This
proves source-level edit-to-reindex integration, not installed-runtime
behavior or a real IOCP overflow. Test SHA-256:
`0CD4B6E74977B2088D6ADFD2BE12DF661FD8EF2BA241610D23375CE15F653617`.

### Warm Agent OS task reads and watcher invalidation — 26 December

`tests/test_cold_task_reads.py` passed 10/10 in 18.46s. Its 256-record
fixture counts `_projection_file_identity` calls and verifies warm paged,
concurrent, and repeated reads add no canonical-file identity scans after a
valid generation; direct manifest edits trigger a rescan. Watcher failure and
overflow fail closed until re-arm. The Windows-only
`test_scoped_task_pages_invalidate_from_live_iocp_watcher` ran on this Windows
host (10 passed, no skips), observed a real temporary manifest event, and
verified subsequent rescan plus warm reuse. This closes the source-level
O(n)-per-warm-scoped-read regression while preserving direct-edit freshness.
It does not establish installed-service latency or tail-latency under real
production load.

Candidate SHA-256:
- `src/local_ai_hub/repo_agent_state.py`: `0455E7C6AD4DAB1AC4614DB58D68A1CDEF0935B0FD607A4D391A2D0EBDC6B6FD`
- `tests/test_cold_task_reads.py`: `3DD1DC2606E3E733B1F5ED5F238BF30D7DC74B880DFE4E53753C16BF1637D781`

### Sequential directory rename and move-out lifecycle — 26 December

On the current dirty candidate, `tests/unit/test_preprocess_lifecycle_isolated.py::test_registered_project_runs_to_completion_after_pause_and_reopen` passed serially, 2/2 in 22.03s. This verifies persisted pause/resume, directory rename reconciliation, move-out reconciliation after the first move is observed, then edit and delete reindexing. The separate overlapping-move test above passed on the same fixture hash, but injects invalidations through `notify_directory_changed`; actual OS watcher delivery and installed-service acceptance remain separate gates. No live model or installed service was used. `git diff --check` passed for the audit edit.

Candidate HEAD: `bcfd59b78063c9cdbdf6056e6a3cb92fb2907dc4` (dirty working tree).

Candidate SHA-256:
- `src/local_ai_hub/preprocess.py`: `14FD8BD9AA69FB58B5C7B09774C85053F010DD97C422E137F2A9645FEFC8604B`
- `src/local_ai_hub/preprocess_watchdog.py`: `54A7449761B215F1070E43D2E9019F029B0017BC009B5D497CE03F0DC22399EF`
- `src/local_ai_hub/preprocess_registry.py`: `1CAB20B6F1004DE5EEBDE04D824FCAC377E9CCEDEA54439AD7A67296FC9F72DB`
- `src/local_ai_hub/deterministic.py`: `76D2DEBCDFB466E32CAF843DDE9737A7587C8733C8E767B821B940225F5F3BD1`
- `src/local_ai_hub/code_index.py`: `08A39D124046A2F3E40AE4BFB7417AB5A26EE523954C65B538EF199A3868A2B4`
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `9798F114BD882ED265D399B1C23A73A3E4541C2C00101DA3D54A3EA67BF8D696`

### Current service-source identity and process inventory — 26 December 12:29 UTC

Read-only process inspection found two `tools/service_entry.py` parent processes
(PIDs 33072 and 44240) and two `python -m local_ai_hub.http_server` children
(PIDs 48360 and 24824). This process-only check did not verify listener health
or attribute a port. The installed `.venv` `http_server.py` SHA-256 is
`882FECE5D3E29307C0D740DE8E7E47054FE5100CC5F01614AE4131D5A3FCD871`; current
dirty source SHA-256 is
`314B5B494D9629F55CFEC4BC8FED75D9635D3C2F73065604873196340CA94E2C`. They
differ, so live processes do not establish current source-candidate behavior.
`config.runtime.toml` remains SHA-256
`72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C` and
contains the requested role strings. No service restart/update or model load
was performed.

### Automatic hardware profile routes versus workstation overlay — 26 December

The workstation-specific `config.runtime.toml` role map is present at SHA-256
`72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C`. It
routes MiniCPM5 to fast/draft/background/context relevance, Qwen4 Basalt STQ3
to heavy/general/reasoning/OpenCode, Qwen9 NVFP4 to vision, and Qwen3.5 4B Q4
to preprocessing. This explicit overlay does not prove automatic routes for
other hardware profiles.

Current generic `hardware.py` source has different defaults: CPU/integrated
profiles leave text roles empty and use Gemma4 E2B preprocessing; low profile
selects Qwen3.5 2B or 4B under dedicated-GPU/RAM thresholds and uses Qwen4 for
preprocessing only when CUDA preparation qualifies. Other profile overrides
include Qwen3.5 4B/9B Q4 and Gemma4 12B routes. The separate Basalt hardware
candidate explicitly reports `auto_activate=false` and
`qualification=unverified`, so discovery alone cannot establish that STQ3 is
available or qualified for another profile.

This is a current source-level mismatch/open acceptance item, not a measured
quality finding. No profile route was changed, no model was loaded or pulled,
and no CPU/iGPU quality-measured smaller preprocessing candidate is established
here. Resolve with a same-workload quality and resource evaluation before
changing automatic routes.

Candidate SHA-256:
- `config.runtime.toml`: `72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C`
- `src/local_ai_hub/hardware.py`: `5BFB68AE8549DFB3D765CE5973309AF41393AAA9F6738A7BA22FB7CDBA87B831`
- `src/local_ai_hub/basalt_hardware.py`: `6DF2A4726D2CF54A6AD335738F9471555D0F2F0F12EFB56386EBF3AA1D9CB856`

### Native Ollama availability and preprocessing measurement gate — 26 December 12:37 UTC

Read-only `ollama list` contains `qwen3.5:2b-q4_K_M` (1.9 GB) and
`qwen3.5:9b-q4_K_M` (6.6 GB), but no `qwen3.5:4b-q4_K_M` tag. The exact
configured preprocessing tag is therefore unavailable through this Ollama
catalog; a separate managed llama.cpp artifact route was not checked here.
`ollama ps` reported no resident model.

A read-only GPU snapshot reported 5,560/16,303 MiB used and 0% utilization.
Process inventory also showed an active Unity batchmode process and two
llama-server processes. No inference or model load was attempted. Qwen3.5 2B
is a present candidate for future CPU/iGPU evaluation, but no quality or
resource measurement was made. Do not select it as the quality-qualified
fallback until measured against the same preprocessing workload.

### Managed Qwen3.5 4B artifact route correction — 26 December 12:39 UTC

The missing Ollama tag does not mean the configured artifact is absent. Read-only
stat found `C:/AI/models/local-ai-hub/preprocessing/Qwen3.5-4B-Q4_K_M.gguf`
present at 3,032,091,584 bytes. The current preprocessing `hub.models.ini`
references this exact path; the active `llama-server.exe` PID 42204 command line
uses that path, alias `hub-prep-a19a6b8d290eacd1`, `--device CUDA0` and
`--n-gpu-layers 99`. `nvidia-smi` listed PID 42204 but returned used memory as
`[N/A]` for that process. This proves file/config/process presence only; no
health request or inference was sent, so successful model load and physical
CUDA placement remain unverified. The earlier Ollama catalog note applies only
to the Ollama provider and must not be read as artifact unavailability.

### Statically constant dynamic-import target in reachability report — 26 December

Focused source review found a resolvable case behind the remaining
reachability-incomplete status. `src/local_ai_hub/project_policy_adapter.py`
defines `_PROJECT_CONFIG_MODULE = "local_ai_hub.project_config"` at line 9,
then calls `importlib.import_module(_PROJECT_CONFIG_MODULE)` at line 15.
`_unresolved_dynamic_import_lines` in `deterministic_search.py` accepts only an
`ast.Constant` module-name argument; a `Name` node is therefore reported
unresolved even when its module-scope string assignment is literal. Genuine
runtime-derived targets must remain `complete=false`; this constant case can
be resolved safely from the same file's top-level assignment.

The analyzer and its test module are already dirty; no source or test edits
were made. This finding is a bounded optimization candidate, not an installed
reachability result. A focused regression should resolve same-file literal
string constants and retain incomplete status for computed names before the
plan closes this source slice.

Candidate SHA-256:
- `src/local_ai_hub/deterministic_search.py`: `32B5EDC1C71756B8332F233DD2971D743EC416BFF566EFB84690D2D1C5B3F27F`
- `src/local_ai_hub/project_policy_adapter.py`: `AB3E1BDA1E95A8378850F436C0DCFCD54FB2C62882F0E99490161E7AA2571467`
- `tests/unit/test_reachability_analysis.py`: `D6384545F0CE12A32B969ECDB3BABEF1754EE7B5C769853148D846173064E38D`

### Native Ollama metadata read — 26 December 15:17 UTC

One direct loopback read of the native provider returned `/api/tags` 200 with
14 models and `/api/ps` 200 with zero residents. `/api/show` for
`minicpm5:15b-a2.5b-q4-k-m` returned 200, Q4_K_M, `minicpm5_moe`,
completion/tools/thinking, and a model maximum context of 524288. The show
response had no digest; tags reported
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`.
The model maximum is not an observed execution context. No resident alias or
physical inference was verified. No model was loaded or pulled. Source
`ollama.py` SHA-256 `E1619E860FECE77FB8F11C713DA5307F996EE3A3E5BAC7F6406EF977ED1B399B`.

### Plan update acknowledgement — current source

The MCP plan update could commit successfully but lose its revision during
response projection. The source now returns a compact committed acknowledgement
and preserves its identity through the instrumentation projection. The focused
`tests/unit/test_coord_plan_projection.py::test_plan_update_returns_committed_revision_without_full_plan`
and the insufficient-budget preflight regression passed (2/2, 4.22 s), including
the actual MCP tool envelope and no dispatch when the acknowledgement cannot fit.
This is an isolated source test, and the installed Hub has
not been updated. A successful mutation with an incomplete response must be
checked through the current plan revision before any retry.

Candidate SHA-256 at verification:
- `src/local_ai_hub/mcp_tools_coord.py`: `B8A2F8127B8456C5DFEF055785E3667B6CAE335B90836A9636B2019759F9208B`
- `src/local_ai_hub/mcp_instrumentation.py`: `1B463D41CF0531E61BC9233F9E939C1E8843381BF4B27FB82171F2C53751AD27`
- `src/local_ai_hub/mcp_wire.py`: `FC47144F2F3797D6CF8508B53C2B2D4A99F607F3741F1E7DA69A4FEBCF048BCA`
- `tests/unit/test_coord_plan_projection.py`: `4FFFBDF5D0B6F2038DF4F665527ACBB1A61F548D98BD1ED5C916E8ACE4DD62CC`

### Current source verification and plan synchronization

Windows release verification now runs `tools/verify_windows_setup_release.py`.
It checks receipt format, revision, signer, signed rendering, installation and
repair results, and the actual binary SHA-256 before staging assets. Eight
focused workflow and receipt cases passed in 1.19s, including altered binary,
revision, render, signer, repair and malformed format. Hosted signing remains
unverified. Tool SHA-256 `1B03759E0E4368479BFFB877BDBDC98F37569C051D71F1D5B2CDB39FC8F9DD76`,
workflow `B9A9A95A5C603CE5755B61CE589E10886C029AACEFF4E7024C6AAA6DEDF4E6DE`,
test `B7B9D14DDFC18DD7BE98BE1D4283ACC99EC49318E8EA76F247242289F6BB3C08`.

At HEAD `b08f7e15b962e54873f1626081c8c72d8a448fc1`, read-only process
inspection found active Cargo test processes (PIDs 31732 and 38136), a .NET
process (39684) and Python processes. Ownership and terminal completion were
not established. The previously conditional joint rollout was not started.
The focused preprocessing source and test hashes still matched the recorded
evidence. The whole dirty tree has no frozen release identity yet.

Metadata-only worktree projections also retain operator pause and include it
in the queue summary. Two focused status regressions passed in 2.90s.
Current `preprocess_status.py` SHA-256
`286421BADE6D2686E5705685EA3F39B4CB46E3169A16360B44639C9F921EE3DF` and
`tests/test_preprocess_status_scaling.py` SHA-256
`D7AAFA2E01D89C30E36D5EFE0FF0CD86A768BE96531C1EB31E0E27DAE87892EC`.

Current read-only Hub readiness returned version 8.2.1, Ollama online,
`active_model=null`, GPU admission available and nominal VRAM. The response
was degraded and cached with `snapshot_stale=true` and age 30,945 ms
(`req_90c7b3c622f2`), so current readiness is unconfirmed. Listener port 11436
was owned by PID 44240. Installed package files differ from checkout source.
Installed `preprocess_registry.py` SHA-256
`A4D5A15C431EE00142C0D61262E5F3688F9B887CC3F0F4D5EC9EE0D786CFA8E8`
and `preprocess_status.py` SHA-256
`7C99D73B0CB2873E5E4CBE5CD2F3C5D23C9F20E67F2C35BB5807D5E0A1FDC84A`.
No inference, restart or installation was performed.

The full isolated lexical lifecycle now restores a temporarily replaced root,
requeues inventory and verifies the updated content hash and RAG publication.
It passed 1/1 in 4.81s. `tests/test_preprocess_isolated_lifecycle.py` SHA-256
`C0B920522CB4F6FD766E80310FEE79F65AABDCE8FC4A829A4513D223814EB36B`.
Earlier focused lock-order evidence used the preceding test file revision.

The focused missing-folder status regression passed 1/1 in 1.39s with
additional assertions for the pause flag and `restore_project_access` action.
Test SHA-256 `2C8987157BB26B137093175FEF73F8456756FA453B263E3ADF07B429D587E6BE`.

An isolated real preprocessor and loopback HTTP/MCP test now checks two
registered projects across inventory pages. The unavailable root projects as
`missing` while its persisted state remains `waiting`; the other root remains
paused. After restoring the root, an inventory request queues it without
changing membership revision or resuming the other project. The status projection
also preserves the pause flag when the paused root disappears. The focused test
passed 1/1 in 12.29s. Test SHA-256
`1E2E7D175CB258E85D8E12330C9F80B99F478469F643C99963AF6AC0D1B4AA4E`.
`preprocess_status.py` SHA-256
`25AA1016AA6657306AA9707179AAAA334ED3F5FBC08D0D937E592E0A1A735800` for the preceding candidate.
This does not establish installed desktop navigation.

Idle cleanup now notices unavailable volumes and roots replaced by files,
with a retry deadline to avoid repeated maintenance. The isolated lifecycle
and cleanup lock tests passed 2/2 in 2.06s. `preprocess_storage.py` SHA-256
`19011547E3FC1AD025544DBFE8FCD0986FE780BBE8EDFF7FA1A8AC0F48F64FA0`.

Preprocessing cleanup now retains a registered root replaced by a file and
marks it waiting with a specific reason. Previously it could remain marked
complete while unavailable. Cleanup also preserves operator-paused registrations
when the root disappears. Cleanup pending after a failed purge remains retryable.
Durable pause writes serialize with automatic cleanup. Three focused pause and
lifecycle tests passed in 2.96s, and four cleanup and lifecycle cases passed in
10.89s before the pause serialization change. A deterministic lock-order
regression then passed 1/1 in 1.38s. Source SHA-256
`FCF67CE5869C79BFB6A8C5A4737873D30702ACC36891FD185E3A01363232E442` and test SHA-256
`DFA58094B12E94BF0D7A0576A67CDCA9780D8EC608AA16CD0A4384B46C19BDEF`.
Installed recovery remains unverified.

Release workflow now runs rendering smoke on the signed Windows setup binary
and requires its receipt before publication. Focused workflow contract test
passed 1/1 in 0.98s. Hosted signing and execution remain unverified. SHA-256
values for `ci.yml`, `release.yml` and `test_release_hardening.py` respectively
are `CA07483896F238EBBC16BD56850250A5649E271E87491EE77F8284EF6135AB48`,
`3C09B154499ED346D0C3818986BE66619F48A61FEAC112AAE1C8542ED7189CA3` and
`C262D14B5C369C2915E459A563204B43AA9673257C606181E302DD8A2117DE3E`.

Latest follow-up also handles exception targets and match captures that
shadow module literals. Focused reachability tests passed 18/18 in 1.09s.
Current source SHA-256 is
`2E260B139DB24C442B8FC1C32A64686EFC6A82B50A7F37A6DFD05A1075B3A509`
and test SHA-256 is
`23A0D56539E156D1FA04F255410A32C1407D1ABF22A544CA2D7FB4AF763B143F`.
Earlier 17/17 and 16/16 results refer to preceding candidates.

Follow-up reachability fix rejects literal resolution when a parameter or
conditional binding shadows the module name. The focused reachability file
passed 17/17 in 0.82s. Current SHA-256 values are
`8489C8DB88799C42581AC0A0304524FBC8384603128D5891CB48825B1BBD4E84` for
`deterministic_search.py` and
`8C213764F3D392AC4C1D14B493988DB391DAFF34205370F1723C52272F65E341` for
`tests/unit/test_reachability_analysis.py`. Earlier 16/16 evidence below refers
to the preceding candidate.

Acceptance scope for the existing unified plan remains open across these journeys.

- All projects must enumerate every registered project through backend, MCP and
  desktop continuation. Explicit project selection and unavailable-root recovery
  must remain visible. A native client must retain its bounded fallback when Hub
  is unavailable. Source fixtures and native interaction evidence are separate.
- Preprocessing must cover registration, queued and active phases, progress and
  unknown totals, pause/resume, cancellation, failure recovery and unregister
  cleanup. Verify the same project identity across API, MCP and desktop. Record
  installed runtime evidence separately from isolated filesystem tests.
- Restricted modes must retain permitted cheap operations and enforce capability
  gates per profile. Verify role routing against effective configuration and
  available backends. Benchmark selection must not implicitly pull or select
  retired models. Keep fine tuned embeddings and rerankers intact.
- Qualify preprocessing CPU/iGPU alternatives on the same workload before
  changing defaults. Verify actual placement and model identity for runtime
  claims. Keep Basalt artifact discovery separate from successful execution.
  Hash static weights at startup or actual replacement, without rehashing on
  ordinary role switches.
- The complete All projects source route is present in shared commits
  `37a7a6a9` and `eb95b0aa`. The historical 19-path packet itself was not
  recovered, so its exact hunk identity is unverified. Do not apply a partial
  packet. Installed interactive navigation and full live scope remain open.

The reachability candidate resolves unique literal import names while keeping
untraceable module dispatch incomplete. Focused `tests/unit/test_reachability_analysis.py`
passed 16/16 in 0.79s with unchanged hashes during the run. Current source SHA-256
is `0D324A5FC328DD7E93B184EF5020D6CE9C2CD64EE8B44A2FDE5E455E39500F5B` and test SHA-256
is `102AE646AAC7B33E87A194FA9EF70EEED2A286E202B43918BB6DC021FAD93BF0`.

Core reported three focused client retry tests passed in 0.99s on
`tests/test_client_transport.py` SHA-256
`54FE6A815C6DB6B5B883023A5B1591ADD635A20C06416E420F91562C8488297F`.
They cover ambiguous default POST, stable async submit identity and missing
retry receipt. No installed transport acceptance follows from these fixtures.

The operator selected matching fresh digest and context as sufficient for a
different resident Ollama alias. Source requires matching context for alias
rebind and tests cover stale digest and mismatched context. Native warm-model
execution remains unverified here. An earlier `plan_list` returned
`operational_mode_blocked`, gaming mode, with `terminal=false` and
`retryable=true`. Subsequent supported task edits succeeded after the mode
changed, preserving the existing plan and task identities.

### Static project-policy adapter import experiment — 26 December

A temporary relative-import refactor passed four adapter/static checks in
0.56s and three existing dynamic-import boundary checks in 1.44s. Review then
showed that the analyzer does not follow calls through the returned
`ModuleType`/`getattr` interface. Removing `incomplete` for this known import
could therefore imply call-graph coverage that the analyzer does not provide.
The refactor and its temporary test file were reverted. Those test results
belong only to the discarded candidate and are not current-candidate evidence.

At the time of this experiment the adapter remained lazily loaded through
`importlib` and the analyzer retained the unresolved marker. Later reachability
changes resolve literal names while retaining incomplete status for untraceable
module dispatch. The candidate hashes below identify the experiment only.
No installed-provider acceptance follows.

Current source SHA-256:
- `src/local_ai_hub/project_policy_adapter.py`: `AB3E1BDA1E95A8378850F436C0DCFCD54FB2C62882F0E99490161E7AA2571467`
- `src/local_ai_hub/deterministic_search.py`: `32B5EDC1C71756B8332F233DD2971D743EC416BFF566EFB84690D2D1C5B3F27F`
- `tests/unit/test_reachability_analysis.py`: `D6384545F0CE12A32B969ECDB3BABEF1754EE7B5C769853148D846173064E38D`

### Integrated All projects route — current source check

The earlier proposal-only statement is superseded by the integrated source
route in `37a7a6a9` and `eb95b0aa`. The original 19-path packet was not recovered
and no patch was applied. A current checkout-bound HTTP/MCP stdio test passed
1/1 in 15.32 s (`tests/test_registered_catalog_http_mcp.py::test_registered_catalogs_reach_mcp_without_exposing_unregistered_data`).
It covers a plan, work order, async job and swarm, exclusion of unregistered
rows, scope continuation and a changed registry fence. It does not prove
installed native interaction or exhaustive live coverage. LAH-391 records the
earlier desktop and source checks.

SHA-256 at verification, HEAD `5efd824fd1af003d01dc5a4a254580be0b7bcce5`:
- `registered_plan_catalog.py`: `7D6D4DEEFF01D0FBEC56990E2654110523B86588CA5ABBB01FD0214BD6A41A2F`
- `registered_operation_inventory.py`: `07CCA50E066DB5CAEB1DD52BE7300177D7BD0FA7AB5418E41ACE8671854E3B6A`
- `desktop/src/global_scope.rs`: `189F27CE853F50BA4B448DE56AE81BA8EB60131687F501D2570496ACC3947A76`
- `desktop/src/global_operations.rs`: `DEE90A7AA4B7425FDD0286B19A3E0EA18D1D1CC71B8FF894E9CAA64B84727F19`
- `tests/test_registered_catalog_http_mcp.py`: `44E1745B2041136466E3D2F81051B49CD75B19B6FDADA67A24E896DB7506805D`

### All projects cursor range — source correction

The desktop bridge rejected plan offsets above 4096 and registered-operation
offsets above 100000 even though the backend can return larger cursors. Both
bridge validators now use `MAX_REGISTRY_OFFSET`. Three focused checks passed
in 1.00 s, covering forwarding and rejection of invalid bounds. The native
operation-page validator still contains a 100000 cutoff and requires a matching
desktop-owner change before claiming end-to-end coverage above that boundary.
No installed bridge or desktop was changed.

SHA-256:
- `tools/desktop_dispatch_coordination.py`: `B5A6F25F599ED5092D9B85806472DA0F732587CC63A21BE4B3380FD1250A02E3`
- `tools/desktop_dispatch_observability.py`: `4B8B09F91352833D6BC72BAD28A616E357F82FA9360844E80C9CBDD05CA1333B`
- `tests/test_registered_catalog_mcp.py`: `9E8FF26F39F72C6D88502FB6A7CA868D12D52338BFF97DC2494C180B2F72CF0B`

The operations bridge now also validates and forwards an optional
`scope_revision` to the HTTP endpoint. The bridge forwarding test and existing
backend scope-change regression passed 2/2 in 1.54 s. The native caller still
needs to send the observed revision on continuation; current native rendering
only checks it after the response. The updated SHA-256 values are
`26D97136259F359B2B05BEB6F9B9E7363EF134A45898370728F9EDA5E9FBB041` for
`tools/desktop_dispatch_observability.py` and
`D7C84DA66CF1849D8C2C1377E68524F1C79AF96A1019355FA9FE68E7B9A4D47A` for
`tests/test_registered_catalog_mcp.py`. The native caller change remains open.

### Native Ollama qualification residency origin

Qualification now explicitly reads native Ollama metadata and artifact digests
through the selected tier. A same-named managed Basalt model cannot supply
`/api/show` metadata or the digest for an Ollama `/api/ps` observation. The
resident check reads `/api/ps` from the same selected origin instead of an
aggregate tier inventory. The digest is checked again after inventory, so
rebinding during the read yields unknown. Qualification dispatch and its final
digest explicitly select Ollama, with one transport attempt. Focused load-state,
dispatch and identity-recheck cases passed 16/16 in 1.22 s, including conflicting
providers, a same-digest resident alias and rebinding.

A loopback HTTP dispatch test then exposed that the pre-dispatch Ollama
inventory fence still required unrelated Basalt inventory to be available.
The fence now excludes managed inventories. The native HTTP fixture reached
Ollama once despite the same-named managed route. The updated focused suite
passed 17/17 in 1.65 s; two existing inventory safety cases passed in 2.54 s.
The HTTP server was synthetic and no model inference was performed.
This is source contract evidence with synthetic inventory, without inference
or installed-service verification.

SHA-256 at verification:
- `src/local_ai_hub/ollama.py`: `8BF194B9965042DF358711228763B85E658A82E0F39FBBE419196AFC6E4A1874`
- `src/local_ai_hub/ollama_models.py`: `8EE2DECF9B0DF3CCBCEC14FFEA4CF8001D07D4A1728B899BFB4F57AE49C34F14`
- `src/local_ai_hub/task_qualification.py`: `8702D4B50EA12816FDA312DD709A3ECDEE0D88B727E2280DE33D118F44DBAE12`
- `src/local_ai_hub/tiered_ollama.py`: `68ADBB04F9526DD12B6C06825DE47F242AEE2C163C65B671E30B98D03208C395`
- `tests/test_task_qualification.py`: `ED1A7116238AE6D74DF070F6202BA0A3997179095DF41013AC2C199A0DB6545A`

The new metadata reader also returned real Ollama origin responses for the
configured MiniCPM alias. `/api/tags` listed 14 models and digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`;
`/api/show` returned Q4_K_M and a template, `/api/version` returned 0.40.16,
and `/api/ps` returned zero residents. This read-only check did not establish
warm placement. The supported plan update was acknowledged as
`req_84b8e1cfc47a` and the stored task text was read back after a transient
plan-board transport failure.
The subsequent inventory-isolation update was acknowledged as
`req_3fb0c9817a85` and its task text was read back.

### Qualification placement for resident aliases

The qualification benchmark now projects placement from the selected native
Ollama `/api/ps` response when digest and context match. It fences the digest
again after the read and rejects conflicting placement, malformed sizes and
incomplete snapshots. The requested name is retained for benchmark matching
alongside the observed resident alias. A focused benchmark/placement run passed
10/10 in 1.53 s, including synthetic CPU and GPU placements. Physical device
placement and iGPU performance remain unverified.

SHA-256 at verification:
- `src/local_ai_hub/task_qualification.py`: `D8A731162C85FC731B5A7466E1F8493801FEB074E72F13A9C85C99CDD90F371C`
- `tests/test_task_qualification.py`: `741C52E9A1B6F06C73813DCB1C218E4BB5DA6FB9037C841B5B93706A398189A1`

### Paused preprocessing refresh

An explicit refresh previously cleared a project's operator pause. Refresh now
records the requested inventory generation while preserving the pause and
avoids rebalancing other projects until the paused project is resumed. The
isolated HTTP lifecycle test covers pause, refresh, battery recovery and explicit
resume. Four focused lifecycle and registration-fence cases passed in 28.31 s.
The HTTP test then added an assertion against rebalancing and passed 1/1 in 9.80 s.
No installed service or live project was modified.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `3A9F0493EDD8957ABCE47605AE1E119D4DF82AF13C90F1643C1949D594F89EFC`
- `tests/test_http_preprocess_pause_lifecycle.py`: `F0E7EB60EC12AD66F9D70CA8E4FBE4B9B4E5868EA18D60A8AE60596A478BF49F`

The supported `task_runtime` update was acknowledged as `req_8d5ae9356d12`;
its stored task text was read back.

### Concurrent preprocessing controls

Global pause and resume could interleave marker and database writes, leaving
admission and persisted project state inconsistent. The control lock now
serializes pause, resume and explicit recheck across their durable changes.
A deterministic threaded regression holds the pause write while resume waits,
then checks the marker, admission gate and project row. Six focused durability
and registration cases passed in 2.89 s. Six additional exclusive and HTTP
lifecycle cases passed in 12.97 s. These use isolated state, with no live restart.

SHA-256 at verification:
- `src/local_ai_hub/preprocess.py`: `A11F680A258E60F5600B94DEE2BB32A8FB4AD7862E7C78E638FAE20232A0CDA2`
- `src/local_ai_hub/preprocess_registry.py`: `79BE62FC78332BD96172C3FAA0179E71D645931A96AF2623E1B6561E5B8E24F4`
- `tests/test_preprocess_resume_durability.py`: `9FBADBA3CFF68D79046FD8C40326B3E9A7A979A345AE0D2C424CF5BF6184597C`
- `tests/unit/test_preprocess_exclusive_resume.py`: `3A1075E4C8E3A16FA10AC10DC85F912EC7A95A36520EB718A061E40A63332EF5`
- `tests/test_preprocessing_activity_mode.py`: `158B2D193EDEE47E218AF5BC218C0EE48B98B98318E0EEB3324960BA715F3CB2`

The supported `task_runtime` update was acknowledged as `req_a94c4928625a`
and the stored task text was read back. The source changes entered shared
commits `621b9a68` and `a6ab3d8c` during coordination.

### Global resume and completed inventories

Manual global pause marks every project paused, including completed ones.
Ordinary resume now preserves completed inventory generations, refresh flags
and scheduled check times. Scoped resume also leaves an unpaused completed
project unchanged. Explicit recheck still queues completed projects.
The isolated SQLite regression exercises global pause and resume with both
running and completed projects. `tests/unit/test_preprocess_exclusive_resume.py`
passed 6/6 in 2.09 s, including reset of error retry schedules on resume.
No live service was changed.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `E4DBFCB7EF9DE3459D22CA19576F4E3D5FE8A2BDFA50C79442A2048F1E7427BE`
- `tests/unit/test_preprocess_exclusive_resume.py`: `EC979FC7722E5DDC8BC069E571AF53753A524831216D92E5EC6AFE6575458173`

The supported `task_runtime` updates were acknowledged as `req_ba5fc7dbe158`
and `req_de09387077e3`. The latest stored next action was read back.

### Durable unregister intent

Purging a registered project now persists `project_cleanup_pending` before
touching secondary stores. Interrupted purges remain paused across global and
scoped resume, pause, and refresh. Unregister without purge cannot discard the
pending intent. An explicit purge retry completes the cleanup. An isolated
interruption regression and related resume/rollback cases passed 10/10 in
4.36 s. No installed service was changed.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `323958A6433AB04FABFD37F2C39961ED7273D828781A8B93FB57331762B53CF2`
- `tests/test_preprocess_unregister_fence.py`: `9F916C366A1FA8AF5CEA249E56F5665D422EB561B1348D5B8AFFB542E1AED717`
- `tests/unit/test_preprocess_exclusive_resume.py`: `C7CF314AF861E6CEB4523AAB7105D798AA62D61BD87CD5A4FBD08C8E984F78BE`

### Isolated preprocessing failure recovery

The registered-project lifecycle test now exercises retryable checkpoint
failure, retry eligibility, terminal failure with a durable pause, and explicit
resume before completing indexing. Both lexical and synthetic RAG variants
passed (2/2, 14.68 s). This uses temporary stores and no model inference.
Installed-service recovery remains unverified.

SHA-256 at verification:
- `tests/unit/test_preprocess_lifecycle_isolated.py`: `09BBA84630E3E8E75257FB0D51FB5EF489313F18937829D8FAA2D5A4C4052D71`
- `src/local_ai_hub/preprocess_scheduler.py`: `A3A059AA1869F6A6E56586236DF05D58E9F225313AE16CA907531E44E076E085`

### Native catalog and resident boundary — 26 December 18:25 UTC

The configured native Ollama origin returned MiniCPM5 Q4 with digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`.
Its `/api/ps` response contained no residents. This verifies catalog presence
at the configured origin only. Warm alias rebinding, context and physical
placement remain unverified. No model was loaded or downloaded. The configured
STQ3 artifact remains a separate admission blocker.

The supported `task_runtime` edit was acknowledged and read back at plan
revision `8d25860bb5d1610790cad2a4fd95ef84026157aa045cb0ff0cd73343ce339d4d`.
Next: verify authorized provider execution against the exact artifact and
retain isolated versus installed evidence boundaries.

### Scoped resume avoids unrelated slot changes

Resuming an already completed, unpaused project previously rebalanced all
project slots even though its row was unchanged. Scoped resume now rebalances
only when the project update matched a row. Explicit card-failure retry remains
available. Scoped pause and resume now also preserve completed inventory,
generation and scheduled checks, without rebalancing unrelated projects.
The isolated `tests/unit/test_preprocess_exclusive_resume.py` run passed 6/6
in 2.29 s, including the pause/resume and no-rebalance assertions. No live
project was changed. The isolated durable manual resume and HTTP battery
recovery cases also passed 2/2 in 9.87 s.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `DD49D905DC7E51741AA915906C6F75BF2112887E8CD6C1F41AF8C25DB8790160`
- `tests/unit/test_preprocess_exclusive_resume.py`: `1BDCA4743CE97D647434264D5C888D6F1517A0D3EC189D85B581A3BB41E0EBA1`

The supported `task_runtime` edit was read back at plan revision
`f9ff3e76676535b0f7d496a51a78d6e23bb6e876ef85351d1884ae44a5a69de9`.

### Scoped control rejects absent registrations

Pause, resume and cancel previously returned success for an unregistered root.
They now reject missing registrations and pending cleanup within the write
transaction, without changing scheduling state. Cleanup retains its explicit
recovery action. Isolated resume and durability tests passed 13/13 in 3.57 s.
The HTTP/MCP lifecycle case passed 1/1 in 13.83 s with all three missing-root
actions. The fixture uses temporary stores without workers or inference.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_registry.py`: `FD24326AF095B4C78D5C00A508FFB702AA67FB05F69189BB7A955CD10D829CFB`
- `tests/unit/test_preprocess_exclusive_resume.py`: `DB508E5111B58383790CF349FF4009219117EE32109E955832FC7490EF24A2E8`
- `tests/test_http_preprocess_pause_lifecycle.py`: `0E142F50EF25C2CA770554EF8C264DEF7E593B5B8EB2999C2E1730BB2CF0D784`

The supported `task_runtime` edit was acknowledged at revision
`b3cce2877847a252b0d1f53086b0adcf33b9243ca09025ec9f943d440f5e2424`.

### Explicit root for scoped preprocessing controls

MCP pause/resume now reject the default `.` before dispatch. The service
rejects relative, empty and malformed explicit roots for scoped controls.
Rootless HTTP pause/resume retain their global meaning. The isolated HTTP/MCP
pause lifecycle passed 1/1 in 16.96 s with invalid-root and missing-root
checks. No live project was changed.

SHA-256 at verification:
- `src/local_ai_hub/mcp_tools_repo.py`: `B3A51FC6A3C525EA7AAA894F1D5441BD6331519551A5F216A28A978062D58596`
- `src/local_ai_hub/service_review.py`: `03A34DBA541F46C2BEF1A8AA63053DDCD0F22B6ACE14C9B02672D251CFEDB224`
- `tests/test_http_preprocess_pause_lifecycle.py`: `FB11C39495CBCB5AAA85AAE7C81C63B174708B837B53A51860280870088E1F9F`

The supported `task_runtime` edit was acknowledged at revision
`2d164108399375e6e4dcd7674eff514e0e913079715d71c215b8169e30e4ae45`.

### Unknown preprocessing phase progress

Inventory discovery no longer presents previous-generation file counts as the
current total. Unmeasured phase percentages now return null, including when
an index cannot be inspected. Measured counts and completed phases remain
numeric. The focused status and enrichment tests passed 37/37 in 7.63 s.
Native rendering and installed service behavior remain separate checks.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_status.py`: `A32CA51BB5BDCFF2C6A46F066EDFE17D925F6EA1B3943C3E6CA38A371207E019`
- `tests/test_preprocess_status_scaling.py`: `93B91C138A8E52535711311312DAA30824C79C5C3AFF0EE7D34B6D5B17B6531B`

The supported `task_runtime` edit was acknowledged at revision
`b3db7f1e22218e4d7be0fca3ba55593b0d6f819bbdd9cce26e6160a13aaab780`.

### Bounded All projects preprocessing pages

MCP previously fetched and projected the entire preprocessing inventory for
each page. The new HTTP page path reads registration metadata, projects only
the selected roots in one batch, and rechecks the registry revision before
returning. Page summaries are explicitly scoped to the page. Unavailable
registry observations and changed revisions fail without claiming completeness.
The legacy unpaged HTTP route remains for the existing desktop caller.

Focused MCP and isolated HTTP tests passed 7/7 in 10.88 s. A follow-up
loopback case passed 1/1 in 5.98 s with the added stale-revision assertion.
It also verifies that each page projects only its selected root. No installed
service or live project was changed.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_project_page.py`: `13C2F7B9BEFD8EE736AF3D79C5EA5D3BF8B2E357B3B935604E6ABB56A678E427`
- `src/local_ai_hub/preprocess_status.py`: `9DC6FB7FE50597F3717CCEB22594C6742E061C7189A446E0976C4818883307EE`
- `src/local_ai_hub/http_admin.py`: `C0B20A4AFA36EBB0AB78BC0B1B387746D34951378A08114A587012BAB9AB5C19`
- `src/local_ai_hub/mcp_tools_repo.py`: `8A340D1026EC0AACA6EB0D693EF4344FF0334DB3400895B7D051A8989609F910`
- `tests/test_mcp_preprocess_projects.py`: `3F390DB734AE985D8C04ADE02ED34DB5577391587BC6F2DA4531DC7C1BD52535`

The supported `task_runtime` edit was acknowledged at revision
`d05b026690051dfc4207cdb163139f18badca85f322243fb19c9ad8682eb1396`.

### Desktop Projects fallback after listener loss

The Projects bridge now reads the local registry snapshot when the listener
disappears after preflight and the client proves the read was never sent.
Authorization failures, uncertain outcomes and retryable server responses do
not trigger fallback. Focused offline bridge tests passed 10/10 in 2.77 s.
This verifies the Python bridge with synthetic transport responses, not an
installed native window.

SHA-256 at verification:
- `tools/desktop.py`: `EF104124B1B3EF82946A9FD6AD06281282BCE4B97F9DC27E31394FE129410796`
- `tests/unit/test_desktop_offline_plan_catalog.py`: `DD81EC64F128D1FDC5F6B5F7B42A861A6328F0FD06F23B07829BE46AC9D0D302`

The supported `task_runtime` edit was acknowledged at revision
`c61ebd068666bef0de91724aaf63a9b9aeaad93d24bc771f7d108b583fac755e`.

### Unreadable preprocessing checkpoints

Malformed or non-object project statistics no longer break the entire status
response or certify readiness. A step claim pauses the affected project while
preserving its checkpoint. Scoped resume rejects it; global resume leaves its
generation and checkpoint intact. Recovery requires inspection of the unknown
outcome. Existing cleanup intent retains priority.

Focused status, exclusive resume and durability suites passed 52/52 in
10.62 s. Tests used isolated SQLite stores without live workers.

SHA-256 at verification:
- `src/local_ai_hub/preprocess_status.py`: `8D8895318A3A1049C31A4C93EFD9B476869C7DA8D9E19475FD37114A02860B8E`
- `src/local_ai_hub/preprocess_scheduler.py`: `9B20F8CAF105F72907ECE4BDB190A4E1B001EB8EB65907DC3060DFAFD2832540`
- `src/local_ai_hub/preprocess_registry.py`: `FCCCC25C5AF20A1EB2C873F42915AA820527E2ADD0D5512DFD0A88862F0CCC8F`
- `tests/test_preprocess_status_scaling.py`: `1ADED2C87A98446FBD56F06E79B33DF9ECC785D1172D93D223E93C8D19A1E121`
- `tests/unit/test_preprocess_exclusive_resume.py`: `CC419D81D0DF39E3255AF4E584F2C6E2C71E34BBD0BED56F0598A8FC1970782E`

The supported `task_runtime` edit was acknowledged at revision
`77f54fae1ce261982ca8362decebc0be2b270590b47c24882757ff4418606e43`.
## Desktop All projects pagination

The desktop bridge now reads bounded project pages with a shared revision
validator. It rejects changed revisions, duplicate roots and incomplete pages
instead of presenting a partial inventory as complete. Page-local counts are
combined, while cross-page rates and timestamps remain unknown. The existing
offline snapshot fallback applies only to a proven unsent first request.

Focused desktop inventory/degraded cases passed 13/13. The desktop pagination
and MCP project tests passed 8/8 after the unknown-outcome guard.
An intermediate run failed because the loopback test patched the former
module-level import; its instrumentation now observes only paged projections.
This is isolated bridge and HTTP evidence. Native interactive rendering and
installed service compatibility remain unverified.

The supported `task_audits` edit and readback confirmed plan revision
`c2e857ad7889b12aea6c9a716251b4141c4e5def0290830f3bfe8ee2f4c48c72`.

The desktop bridge also passed an isolated HTTP smoke test with ten registered
roots, including duplicate display names. An empty inventory smoke case passed
separately. This verifies the bridge against a temporary Hub, with preprocessing
paused. It does not verify native window rendering or the installed service.
The subsequent supported plan edit returned revision
`556bbc042e2d1cfe52a62509e713e1afbf574d28c800186af234bb1030f6905c`.

## Project purge completeness

Explicit project purge now deletes task capsules and external index state
inside the same transaction as the registration and other derived rows.
An isolated two-project regression verifies the other project's rows survive
and re-registration does not restore old capsules. The purge/rollback checks
passed 2/2. No live project was removed.

The supported `task_runtime` edit and readback confirmed revision
`e7a240f175d3f98b275f3eb980a91c4d40d21ab9f8bfdb05754cda9181032af9`.

Cleanup now rechecks a missing checkout after purging secondary stores.
If the directory returned, it retains the registration, clears incomplete
derived rows and queues a fresh inventory. Inaccessible roots retain the
cleanup-pending barrier. The isolated return-during-purge, purge/re-register
and rollback checks passed 3/3. No live checkout was touched.

The supported plan edit returned revision
`f029415524a2a6721ed191fd5c4997aa6ee133e7eca54e1609c793163a54d075`.

## Native Ollama observation — 26 December

At 20:05 CET, read-only native requests to the configured origin
`http://127.0.0.1:11434` returned the context-relevance tag
`minicpm5:15b-a2.5b-q4-k-m` with digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`.
`/api/show` supplied a template and details. `/api/ps` returned an empty
model list. This establishes tag availability and metadata only. It cannot
prove warm execution, context, placement or alias rebinding on a resident model.
No inference, model load or download was requested.

Source HEAD `5385a01d`, `src/local_ai_hub/ollama.py` SHA-256
`722EEDED85BAD09CA5CFE054402148C605C4440DC1F745992720B4E186506CB4`.

The supported `task_runtime` edit and readback confirmed revision
`30c48405295541f87d97cd74badd1a0ea13812718190fa5665569d1392df71f9`.

## Registration cleanup barrier

Registration now rechecks the cleanup-pending barrier inside the write
transaction. A refresh racing with cleanup cannot enqueue a new inventory
generation. The isolated lifecycle tests passed 3/3, including the injected
interleaving. The supported plan edit returned revision
`4e8247f3c22a585e9cb37256df4d5573877df2bd9e55958160ba237f81456f70`.

### Lexical lifecycle after registration fencing

The isolated real SQLite/RAG lifecycle suite passed 2/2. It exercises
pause/resume, refresh, deletion and recreation with model retrieval disabled.
The scoped source hashes were unchanged during the run, in this order
(registry, scheduler, status, storage, lifecycle test):

- 7E04BA1D4FB7621F437FBB8912AC4F4AAF884EAFD66927B7CC4634AE3A53D329
- 9B20F8CAF105F72907ECE4BDB190A4E1B001EB8EB65907DC3060DFAFD2832540
- 8D8895318A3A1049C31A4C93EFD9B476869C7DA8D9E19475FD37114A02860B8E
- B465590E17B6EAD9DDF759B305AFE51932F245633854CEF774F4AF84E3EDF9C3
- A212F55BC66FE964722BA4FE0F59563E5F09147337A0D664ABFADF1F6DB12390

The supported task edit returned revision
`230acf365f96794575a02e01123f50d8388b8174edb0f3a8d3fd012b979a3cdd`.
This is scoped evidence. No installed service or warm model was exercised.

### Returning checkout with real lexical storage

An isolated SQLite/RAG regression purged the old checkout, recreated its
directory during the purge and rebuilt the index. The old lexical path was
absent and the new path present after completion. The focused case passed
1/1 without model retrieval.

A read-only desktop window observation found a Windows Security overlay for
Software Inc. No permission action or navigation was performed. Installed
Hub interactive acceptance remains unverified.

The supported task edit returned revision
`5f9af49b49cbfe2309cf10a250069c33a5e9418eabc76b727e55783f5e69a7a1`.

### Ollama alias and implicit role routing

The focused Ollama identity suite passed 38/38 with unchanged SHA-256:
source `ollama.py` 722EEDED85BAD09CA5CFE054402148C605C4440DC1F745992720B4E186506CB4;
test `test_ollama_execution_identity.py` 6DEA0D06B594C6C62A77F5306D0B418FD78AD1EC83C513AD7D2AFE127EB08E9B.
Coverage accepts a different resident alias only when fresh digest and supplied
context match, and rejects stale or ambiguous identity. Retired-role and primary
selection tests passed 23/23. Base model defaults have empty foreground and
context-relevance routes; AdamPC has explicit retirement guards. These are
source and synthetic tests. Installed warm alias execution and configured STQ3
artifact remain unverified.

The supported `task_runtime` edit and readback confirmed revision
`dc325af1565ccac2bbf7491ef8af9783393df2dba00b7da31b448ea1d0374e93`.

### Warm scoped task reads and watcher rearm fixture

The first grouped run failed one cache assertion because its fake watcher did
not publish the initial `watcher_rearmed` event required before caching.
The fixture now models that real IOCP contract. Scoped task, projection watcher
and IOCP watcher tests then passed 34/34.

Warm paged reads reused one generation scan. Direct JSON writes invalidated
the projection, and watcher error/overflow kept the uncached fallback active.
Source hashes stayed unchanged during verification:
`repo_agent_state.py` DCA901FE0FC6CE4ED1A68F00601CF5C80CCA3A36DC1D2C2E18F399C4598A016E;
`iocp_file_watcher.py` 7D36D00F3986895A38173F07F5BC1D9E4E64E7909DC58AA1148E7414AB9568A.
Updated test hash:
`test_repo_agent_projection_watch_cache.py` B2B0969105197EDB3454C7D968ECA6AF3834B66D139839BBA41E2B29BFA62E69.

The supported plan edit returned revision
`b1da0158cbd8469e7c753d332d799e4c19d90d9702aac4023f84cc2077f184a7`.
This is source and local filesystem evidence, not installed desktop acceptance.

A later read-only hash check found this is no longer the current candidate:
`repo_agent_state.py` is now `232144585D09E1FF75902CA3F4FFEFC1BE160493989929D930A4267CBA67FB05`
and `test_repo_agent_projection_watch_cache.py` is now
`942AD5B4DE89269EB652C6AB66BEB4B8EA8C299367630E0BA769E4893B535BF2`.
`iocp_file_watcher.py` remains `7D36D00F3986895A38173F07F5BC1D9E4E64E7909DC58AA1148E7414AB9568A8`.
The earlier 34/34 result belongs to the hashes recorded above and did not
validate the changed source/test pair. Retest was deferred at that snapshot;
the committed candidate was later tested as recorded below.

### Installed All projects pagination observation — 26 December

Installed Hub 8.2.1 accepted page reads at offsets 0, 1 and 63 with limit 1
under inventory revision
`4e7fd3d18e1c2b87a0b78441a72d44f71e63744b06cb25cd0acb8970968ef8bc`.
All reported 64 registered roots and zero invalid registrations. The last
page returned `next_offset=null`. Evidence IDs:
`req_3487e5ee80a3`, `req_13de7617cd4d`, `req_7f9510083bef`.
An earlier limit-10, 2048-token call was terminally rejected because one
complete project entry exceeded its response budget. Limit-1 pages worked.

Each page reported only its own activity sample. Observed page samples showed
zero executing/reserved projects, but do not establish global scheduler
idleness. RAG/vector coverage was deferred or not requested, so these reads
do not establish per-root vector completeness. No project was resumed or
mutated.

Current checkout is master `5385a01d`. A later status sample on 26 December
showed 17 unstaged tracked paths, zero staged paths and zero untracked paths;
the shared dirty tree is active, so preserve it and refresh status before edits.
The locally recorded `origin/master` is `d5864741`, 199 commits behind
local HEAD, with 643 differing paths. No reconciliation or integration was
attempted. That earlier native-window observation was superseded by a fresh
read-only inspection on 26 December. Installed desktop 8.2.1 now visibly shows
the Projects view with 64 projects loaded, 0 content-ready, 26 metadata-only,
7 indexing, and 6 needing attention. The `.local-ai-hub` card reports RAG
sync at 1,190/4,147 files (28.7%). Indexing was visibly still running, so no
selection or mutation was attempted. This proves the installed UI exposes the
aggregate state and that work was active; it does not prove pagination through
all 64 entries, per-project completeness, successful recovery, or completion.

The supported `task_audits` edit returned revision
`59b2a6a17e46129da736ef2c185ddea906b94baff788e01a42c977ab4f9cfa62`.

A later supported `task_audits` edit returned revision
`ff3edcfc76fa1ceb56adcc3fee7f12839bdc8b43ec05db4fcc4aca60cd04b585`.
It records that native Projects navigation was observed, while project content
readiness and Qwen3.5 4B CUDA execution remain incomplete. The acceptance text
now explicitly requires GPU placement and a completed real preprocessing
workload; CPU and iGPU fallback do not satisfy this role.

Current read-only artifact checks found the configured Basalt STQ3 pack and
its identity proof file present. This supersedes older audit snapshots that
described the pack as absent. Presence alone does not prove a live Basalt
inference; the installed OpenCode request remains blocked by low RAM reserve.

### Projection cache startup retry candidate — 26 December

The candidate was committed as `4caa123a2ddaeed9d173bbef48ee438cbd391b98`.
Its new startup-event regression passed 1/1 in 0.38s; the full focused module
`tests/test_repo_agent_projection_watch_cache.py` then passed 6/6 in 9.02s.
The exact source and test SHA-256 values matched before and after the module
run:

- `src/local_ai_hub/repo_agent_state.py`: `232144585D09E1FF75902CA3F4FFEFC1BE160493989929D930A4267CBA67FB05`
- `tests/test_repo_agent_projection_watch_cache.py`: `942AD5B4DE89269EB652C6AB66BEB4B8EA8C299367630E0BA769E4893B535BF2`
- `src/local_ai_hub/iocp_file_watcher.py`: `7D36D00F3986895A38173F07F5BC1D9E4E7909DC58AA1148E7414AB9568A8`

This verifies the focused projection cache module for that source/test pair;
it does not rerun the separate cold-task or IOCP watcher modules. At the later
read, master had advanced to `f77775e10ce1ebbce48c41316aaeb1b549e81541`, with
205 local commits ahead of `origin/master` and none behind. No remote
reconciliation was attempted.

### Preprocessing model-route availability — 26 December

One read-only Local AI Hub status call reported 8.2.1 healthy, high profile,
Ollama online, no active model, GPU admission `available`, and VRAM pressure
`unknown`. The configured `llama-server` listener on `127.0.0.1:12438` was
owned by the Local AI Hub runtime. Its `/v1/models` catalog returned five
presets, all `unloaded`; none was the configured Qwen3.5 4B preprocessing
identity. A read-only Ollama tag listing returned 14 entries and did not
include `qwen3.5:4b-q4_K_M`; it did include `qwen3.5:9b-q4_K_M`, which is a
different variant and is not treated as a substitute. The specifically
configured model directory under `C:/AI/models/local-ai-hub/trained/preprocessing/llama.cpp`
contains MiniCPM5 15B, Qwen3.5 9B NVFP4 plus its projector, and Qwen3.8 27B;
no 4B file was present there. No model was loaded or downloaded.

This establishes a current route-availability gap, not failed GPU admission:
the generic Hub reports admission available, while the exact configured
preprocessing model is absent from both observed catalogs. Keep the route and
role unchanged. Exact-model provisioning is opt-in; actual CUDA preprocessing
remains unverified until the configured 4B model is available and a real
workload completes.

The current official Ollama registry lists the exact tag
[`qwen3.5:4b-q4_K_M`](https://ollama.com/library/qwen3.5%3A4b-q4_K_M) at 3.3 GB.
Thus the local absence is not evidence that the upstream tag is unavailable.
The user-scoped `OLLAMA_MODELS` setting is currently `C:/AI/models/ollama`,
inside the canonical model store; this does not prove which environment the
already-running Ollama process inherited. No pull was performed.

The temporary two-scan reduction was rejected after native Windows IOCP regression “Canonical projection changed during generation scan” and restored to the existing finite four-scan bound. Current HEAD has no dirty retry-bound source change. Rechecked the final current source/test pair serially: tests/test_repo_agent_projection_watch_cache.py passed 6/6 in 5.32 seconds on HEAD e283b914114deec1. SHA-256 remained identical before and after the run: src/local_ai_hub/repo_agent_state.py 232144585D09E1FF75902CA3F4FFEFC1BE160493989929D930A4267CBA67FB05; tests/test_repo_agent_projection_watch_cache.py 942AD5B4DE89269EB652C6AB66BEB4B8EA8C299367630E0BA769E4893B535BF2. This is native local Windows fixture evidence, not installed Agent OS behavior or user task data.
### Native All projects picker navigation — 26 December

In the installed desktop, the registered-project picker displayed the notice
“Showing the last loaded project list. Refresh Projects for current data.” and
an `All projects` button. Clicking that control closed the picker and left the
top navigation labeled `All projects`. No project was opened and no refresh,
index or task was started. This verifies the native navigation affordance and
its stale-list warning only; current registry freshness and end-to-end project
selection remain unverified.

Source review of `desktop/src/shell.rs` SHA-256
`96F69444CFEC93C78D369D2D7B126174CAA463A09B35575D4BC336DB8483D1AA` explains
the picker state: opening the registered-project picker sets a one-shot
inventory-load flag, and the next render requests the inventory. While no
current snapshot is present, registered-project mode prefers cached rows and
shows the last-loaded warning. `registered_project_picker_refreshes_once_on_open`
tests the one-shot trigger helper only, not a successful fresh desktop-to-Hub
response or completion. This is static source plus installed UI evidence; no
desktop source was changed or tested.

Later, `ollama show minicpm5:15b-a2.5b-q4-k-m --modelfile` returned a `FROM`
path under `C:/AI/models/ollama/blobs/`, confirming the running Ollama service
resolves an already-installed model from the canonical store. The exact
Qwen3.5 4B Q4 tag is still absent locally. No model was loaded or pulled; the
requested one-time pull remains subject to explicit user opt-in.

### Additional logical commits — 26 December

After the installed package update, two independently reviewed source groups
were committed on `master`:

- `8d5ae5e3` — strict configured model-fallback limit shared by generation and
  preprocessing. Focused configured-fallback and preprocessing-enrichment
  checks passed 253/253.
- `d07096b3` — unknown or malformed Windows commit telemetry now selects the
  supported direct-I/O route for auto-fit MoE. `tests/unit/test_llama_adaptive_io.py`
  passed 5/5.

The two-scan retry reduction was rejected after native Windows IOCP regression
`Canonical projection changed during generation scan`; the existing bounded
four-scan policy remains in the current source. Restoring it left no retry-bound
source edit. The current projection module passed its focused serial 6/6 check
on the candidate recorded in `Core00-integrace.md`. These results do not
establish end-to-end CUDA preprocessing or complete project indexing.

### Retired-model proxy error contract — 26 December

Reproduced one mismatch: explicit retired Qwen2.5-Coder 3B proxy requests
returned `model_retired_on_host`, while implicit selection of the same retired
`primary` route returned `model_not_configured` after the router safely filtered
the model. The proxy now reports the retirement contract for configured
`general`/`primary` routes before dispatch. The serial command
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/unit/test_retired_model_preparation.py tests/unit/test_configured_model_fallbacks.py`
passed 43/43 in 1.35s at master HEAD `b2883045ded9a4e90d49a04a116867c52da5b3fe`.
Source SHA-256: `F34BCCF866E3462CF63477441663519AE22FDB2C8F047F7586DA948EC73A9033`;
retirement-test SHA-256:
`5E2733CDA1DC9732BA66626B2AD6FA8CFA90EA776A756C3BDEF44C78761AD25F`.
The source and test hashes still match at current HEAD
`e283b914114deec1d9d361c3e4b00b253c1ad704`; installed runtime behavior remains
unverified.

The changed adoption fixture `test_configured_model_overrides_through_mcp_and_http`
then passed 1/1 against the current source. This is isolated MCP/HTTP contract
evidence; it does not prove a live provider invocation or installed behavior.

### Current preprocessing model availability — 26 December

One live Hub status read returned 8.2.1 healthy, high profile, Ollama online,
GPU admission available, nominal VRAM telemetry, and no active Hub model. A
read-only `ollama list` showed 14 installed tags, including Qwen3.5 2B and 9B,
but not the configured exact `qwen3.5:4b-q4_K_M` preprocessing tag. No model was
loaded or pulled. This confirms a current route-availability blocker; the
smaller and larger installed variants are not substitutes for the requested 4B
route. The current native Ollama identity source/test hashes still match the
previously recorded alias and context regression evidence; this inventory does
not establish a resident alias or warm inference.

### Installed desktop read-only snapshot — 26 December

The running Local AI Hub 8.2.1 desktop window reported `Hub online`. Its
project-switcher button was labeled `Select registered project · Ctrl/Cmd+L ·
All projects`; the visible page was `Loaded models` and reported `No models in
memory`. I did not open the project picker or Projects view. This confirms the
installed window and current all-projects control, not project-list freshness
or project selection behavior.

### Cold structural RAG status snapshot — 26 December

Commit `757e5748` integrates the exact six-path, 24-hunk cold-RAG candidate
for passive structural workspace status. All six committed postimage digests
match the owner-transfer manifest; CRLF is preserved. Focused router,
structural-status and root-binding tests passed 17/17, with one Windows
symlink case skipped because the process lacked the privilege
(`WinError 1314`). The transferred isolated proof reported 8/9 on Windows
with that same symlink creation failure and 9/9 in its cloud environment; it
was not rerun here. This is source and isolated-test evidence, not installed
service or real workspace coverage.

### Native Ollama metadata read — 26 December, 21:05 UTC

Before commit `757e5748` landed, direct read-only calls to `127.0.0.1:11434`
returned 14 `/api/tags` entries and no `qwen3.5:4b-q4_K_M` tag. The first `/api/ps`
snapshot showed one resident `gemma4:12b-it-q4_K_M`; a later read in the same
check found no resident model, so resident identity was not stable enough to
exercise the source compatibility projection. Native `/api/show` returned
metadata (53 `model_info` fields, template and parameters) but no digest field.
No inference, model load, pull, or service mutation occurred. The current
`ollama.py` execution-identity suite passed 38/38 on source SHA-256
`722EEDED85BAD09CA5CFE054402148C605C4440DC1F745992720B4E186506CB4` and test
SHA-256 `6DEA0D06B594C6C62A77F5306D0B418FD78AD1EC83C513AD7D2AFE127EB08E9B`.
This verifies the current source contract only; live `/api/show` digest
binding, stable `/api/ps` identity, and completed inference remain unverified.

### Native Ollama show wrapper — 26 December, 23:09 UTC

At HEAD `4215c889`, source `show_response` was exercised through a thin
read-only adapter against the actual native Ollama origin using installed
`minicpm5:15b-a2.5b-q4-k-m`. It returned status 200, native metadata, and a
digest bound by fresh `/api/tags` reads before and after `/api/show`; no
inference was called. The compatibility module passed 44/44, including local
HTTP route fixtures. Source SHA-256
`DAD10D7AEC2E25F1DCDFB980AC3E1834AC743A0F7E3B4075873880E19870DF2E`; test
SHA-256 `29B6E63A20B74162A5A2C207BF53E95B5369B9D45582E536A1F59CEBFFFF6477`.
The adapter did not exercise the selected production runtime object or Hub HTTP
route. Live `/api/ps` identity and completed inference remain open.

### Supervisor post-ready health hysteresis — 26 December, 23:26 UTC

At master HEAD `e82ae954dca2ab19699fb400971b5478eb3efcd5`, three focused
regressions passed serially: startup failure gracefully reaps before respawn,
a transient post-ready `/health` failure recovers without recycling the child,
and a persistent failure recycles only after `unhealthy_grace_seconds` and
gracefully reaps before respawn. Command:
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/test_shared_runtime_security_lifecycle.py::test_supervisor_restart_gracefully_reaps_owned_hub_before_respawn tests/test_shared_runtime_security_lifecycle.py::test_supervisor_transient_post_ready_health_failure_recovers_without_recycle tests/test_shared_runtime_security_lifecycle.py::test_supervisor_persistent_post_ready_health_failure_recycles_after_runtime_grace`
Result: 3 passed in 6.14 s. Source SHA-256
`73801009FF86D881AC127E4C9EF5355EA8B912195C6993B2B63465E2F1939E0B`;
test SHA-256 `A78E399E2E3DF324FD0470D9D25839D902817008B970A5910C9C37F61B90008F`.
These are deterministic supervisor source tests; installed-service recovery
and actual outage behavior remain unverified.

### Native Ollama metadata snapshot — 26 December, 23:28 UTC

Direct read-only native API requests to `127.0.0.1:11434` returned 14
`/api/tags` entries, including `minicpm5:15b-a2.5b-q4-k-m` with digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`.
`/api/show` returned metadata and a template but no digest; a second `/api/tags`
read returned the same digest, fencing that show snapshot. `/api/ps` returned
zero resident models. No model was loaded or inference submitted. This verifies
native metadata availability only; Hub route selection, warm residency,
execution placement and completed chat remain unverified.

### Native resident state recheck — 26 December, 23:30 UTC

After the installed desktop refresh note recorded a resident
`gemma4:12b-it-q4_K_M`, one direct read-only `GET /api/ps` at 23:30:51 UTC
returned zero resident models. This is a later empty snapshot, not evidence of
why the earlier residency changed or of a stable execution identity. No model
was loaded and no further status polling was performed.

### Retired 3B model routing and benchmark guard — 26 December, 23:35 UTC

At HEAD `e82ae954dca2ab19699fb400971b5478eb3efcd5`, tracked `defaults.toml`
has empty model route slots. Remaining `qwen2.5-coder:3b` source entries are
footprint estimates and prompt-capability metadata, not defaults. A focused
serial run of `tests/unit/test_retired_benchmark_models.py`,
`tests/test_http_retired_benchmark.py::test_http_retired_benchmark_never_calls_backend`,
and `tests/test_audit_model_routes.py::test_benchmark_default_skips_retired_primary`
passed 22/22 in 8.43 s. It covers AdamPC implicit role filtering and explicit
hardware benchmark rejection before runtime/scheduler dispatch; the isolated
HTTP route returned 409 and made no backend calls. No model was pulled or
loaded. This is source and mocked/isolated HTTP evidence, not proof of installed
provider dispatch or inference.

Source SHA-256: `C97B85306C4D083D546A651A5C8370DE5ED6DA8E3227E624F1D4ADC29C60EC50`
(`benchmark.py`), `4A238A225BD9A362C79B771C0FA4B145B1D3B2F2B3D4A91452A9DEA38C43897F`
(`model_retirement.py`), `528463A502CA53E13B614A3C937CE1DCB7BFB4C39ADD4071DF490ACE50C04074`
(`router.py`), and `F34BCCF866E3462CF63477441663519AE22FDB2C8F047F7586DA948EC73A9033`
(`service_commands.py`). Test SHA-256: `6441A4453239A026C046378EC65504D514DADF97D3FCEEC03B111C05AADA9710`
(`test_retired_benchmark_models.py`), `017C082A7C98844D122FD44E3B85148046BD0ED58FCB2A04A7CEC355AE164646`
(`test_http_retired_benchmark.py`), and `29A3F4051712E22C99C85C961E63E22AA842F224075BCA603B4318D553E98F2D`
(`test_audit_model_routes.py`).

### Installed Hub Ollama tags/show identity — 26 December, 23:46 UTC

At current master HEAD `1f6571e2927f787a662b7367c4fd1424cbd5908f`, one
read-only request set to the installed Hub at `127.0.0.1:11435` returned 17
`/api/tags` entries with `complete=true`, `identity_complete=false`, and a null
digest for installed `minicpm5:15b-a2.5b-q4-k-m`. `/api/show` for that same tag
returned status 200 and digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`; `/api/ps`
was complete with zero resident models. No model was loaded or inference
submitted. This exposes an installed Hub tags/show identity discrepancy, not
proof of a source defect: the Hub response uses the selected production runtime
while the isolated compatibility fixtures pass. Three focused regressions
passed serially (3 passed in 2.62 s):
`test_tags_preserves_known_identity_and_unknown_metadata`,
`test_tags_prefers_digest_from_the_inventory_snapshot_row`, and
`test_show_binds_metadata_to_current_installed_identity`.
`http_ollama_compat.py` SHA-256 is
`DAD10D7AEC2E25F1DCDFB980AC3E1834AC743A0F7E3B4075873880E19870DF2E`;
`test_http_ollama_compat.py` SHA-256 is
`29B6E63A20B74162A5A2C207BF53E95B5369B9D45582E536A1F59CEBFFFF6477`.
The production-runtime inventory path still needs direct diagnosis before this
gap can be closed; resident alias acceptance and completed inference remain
unverified.

### All-project preprocessing MCP/HTTP page contracts — 26 December, 23:54 UTC

At master HEAD `a1919f38101a12a84f381ec9e0c7f0dd9ec61a45`, a serial focused run
passed 7/7 in 13.54 s:
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/test_mcp_preprocess_projects.py tests/test_http_preprocess_pause_lifecycle.py::test_all_projects_keeps_unavailable_and_paused_roots_over_http_mcp`.
It covers revision-fenced pagination and inventory change rejection, malformed
and unknown project rows, wire budget continuation, public schema, plus one
temporary loopback HTTP/MCP path preserving unavailable and paused roots. These
are source and isolated temporary-project checks. They do not prove native
desktop selection/rendering, complete pagination of the installed 64-root
registry, production lifecycle, or actual project preprocessing.

Candidate SHA-256: `mcp_tools_repo.py`
`0D5DA4B0CF51888EB0677C19A8E926B7ADA597947193258F419A749DDBF1D8C5`,
`preprocess_project_page.py`
`E2A0FE27247248867D83F150AF589BA8C8B815C59C9FC4E8170D87D7D065275C`,
`preprocess_status.py`
`203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C`,
`test_mcp_preprocess_projects.py`
`F830AC7FA918B0F92ED7728A3CC300FD58161CE2CA9EB17CA048CF2956E7E09A`, and
`test_http_preprocess_pause_lifecycle.py`
`FB11C39495CBCB5AAA85AAE7C81C63B174708B837B53A51860280870088E1F9F`.

### Desktop offline project authorization — 27 December

The Python desktop Projects fallback now reads the local registry only after
an explicit connection refusal. HTTP denial and timeout leave the fallback
closed. `python -B -m pytest -n 0 -q --tb=short tests/unit/test_desktop_projects_readiness.py tests/unit/test_desktop_offline_plan_catalog.py`
passed 13/13 in 1.55 s. This is a source-level client/controller fixture, not
native UI or installed-Hub proof. Scoped `git diff --check` passed.

Post-run SHA-256: `client.py` `23305BECBF501BA2A997F1CF5DA5DB7AFCE29DDA0A025E9F6959428F56050C85`,
`tools/desktop.py` `5C56DCA9EBA5AC2289D2F6AFD1967B72BE4643C0AF85F98272A291CA418B307B`,
`test_desktop_offline_plan_catalog.py` `FC09DBD947334C0F664244A7574537E48AB006B517D5A0634A6FE23A9F3EBB52`,
`test_desktop_projects_readiness.py` `0B24B7F78D2588249FCD191F9645745C88CC4D08BA7D711BF2E9A9FECEE9B5E7`.

### Cold RAG transfer reconciliation — 27 December

The proposed six-path Dot manifest no longer matches its original preimages at
HEAD `c2f0d64a`. Read-only comparison found `preprocess_rag_routes.py`,
`rag_structural_store.py` and `rag_workspace_router.py` identical to the
proposed postimages. `rag_index.py`, `rag_workspaces.py` and `services.py`
contain subsequent changes. Relevant shared commits include `757e5748`,
`d3f26a03`, `f261821d` and `42a76912`. No old patch was applied. This comparison
establishes source reconciliation only, not current runtime or performance proof.

### Ollama HTTP business flow — 27 December

`python -B -m pytest -n 0 -q --tb=short tests/unit/test_http_ollama_compat.py::test_ollama_compat_routes_work_over_local_http`
passed 1/1 in 2.79 s. Real loopback HTTP exercised tags, ps, show and chat,
including assistant content and token counts. The runtime and chat response
were synthetic; no provider inference or installed-service proof was obtained.
Pre/post SHA-256 matched for the test `29B6E63A20B74162A5A2C207BF53E95B5369B9D45582E536A1F59CEBFFFF6477`,
`http_ollama_compat.py` `DAD10D7AEC2E25F1DCDFB980AC3E1834AC743A0F7E3B4075873880E19870DF2E`,
`http_routes_post.py` `0E398E6EAB2A587AD3D6388A6A17B5C142B245D3CC9B505B2631DC283E01714B`,
and `http_api_get.py` `6B77843D821957DBE7D765935FC50ABE6FA27A52B59A3022C664B787FFCFAC55`.

### Desktop post-readiness fallback fence — 27 December

The earlier desktop fallback change was incomplete. A terminal unsent request
can have causes other than a refused connection. The client now reports
`connection_refused` only for confirmed refusal before any write, and the
desktop requires that evidence even after successful readiness. The first
focused run found one obsolete test expectation. After updating it, the two
desktop test modules passed 16/16 in 3.81 s with identical pre/post hashes.
This supersedes the earlier 13/13 candidate. No installed UI was exercised.

SHA-256: `client.py` `37E96AA4C9099BAAA7147FF02809ACCDB850173676F2DA30C147C454AA35FF3C`,
`tools/desktop.py` `FC13F4DB64CA7E1AB3C8381F4F6259DECD6AAA952083D4BA799BC496EC4211E0`,
`test_desktop_projects_readiness.py` `AD0B52CD5E4D51EB80FDF40B88AD053AB9C110B1BE822507EE438337D0B41D0A`,
and `test_desktop_offline_plan_catalog.py` `479947DBFEB1046C90E5E8B01FE672BF37CF36FEE69465FD872DDDF4D2814FFA`.

### Desktop bridge and Windows absent-listener recovery — 27 December

On this Windows host a closed loopback port timed out instead of returning
connection refusal. The desktop now permits the local registry after a
readiness timeout only when the Windows TCP listener table independently
confirms no listener on the configured port. A present listener, table error,
HTTP denial or non-Windows timeout remains fail-closed. This supersedes the
refusal-only readiness behavior; post-dispatch fallback still requires
confirmed refusal before any write.

The actual desktop bridge subprocess read two temporary projects through
loopback HTTP and then read their stale registry through a reserved
non-listening port. Together with listener and desktop unit tests, 23/23
passed in 14.68 s, with stable pre/post hashes. This exercises the Python
bridge used by the native desktop, not native rendering or installed Hub.

SHA-256: `client.py` `3890B3F4D616D9CBFFEB5BC51CC1878BABDE3B8365B76820F99CA141C36D970E`,
`desktop.py` `F1DAB52061B587447B1C0BA92D614045660AD74F7153558195D6FE66EEE24F36`,
`desktop_project_pages.py` `30223AD77520A89D501508AD4D35E779E4865DE52E580EF789EB9ECF297F87A6`,
`desktop_offline_projects.py` `538153ED8F28163C197B2408F90462D751D944D9D7DEB34183AF6F775C33F43E`,
`test_desktop_bridge_projects.py` `482B51FCD8500A1CBDD2D058B2D970FC434FD4F864554E5F83F336904F93484E`,
and `test_desktop_listener_absence.py` `E237EDC847807AE1EF2421FE9DEF6FA8EB24126C686FF089488AFE01031EE638`.

### Cross-surface preprocessing lifecycle — 27 December

`tests/acceptance/test_preprocess_cross_surface_lifecycle.py` passed 1/1 in
25.35 s. A temporary project was registered, paused, resumed, indexed,
moved outside the root, recreated, refreshed, cancelled and unregistered.
Each stage compared real loopback HTTP, MCP stdio and the desktop bridge
subprocess. The fixture drove bounded deterministic steps and explicitly
notified the directory move. SQLite confirmed removal of indexed files.
No model inference, OS watcher delivery or native GUI rendering was tested.

Pre/post SHA-256 matched for `preprocess.py` `7715B187FF5ED72C0D3D498FDA6BC3314259F468504975FF28F3B04276D81815`,
`preprocess_registry.py` `7E04BA1D4FB7621F437FBB8912AC4F4AAF884EAFD66927B7CC4634AE3A53D329`,
`preprocess_status.py` `203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C`,
`mcp_tools_repo.py` `C5C3D229E9B8F516CADDC46AFB828F4FB75DC14ABC0CA3D127CAB15A78B65019`,
`desktop.py` `F1DAB52061B587447B1C0BA92D614045660AD74F7153558195D6FE66EEE24F36`,
`desktop_project_pages.py` `30223AD77520A89D501508AD4D35E779E4865DE52E580EF789EB9ECF297F87A6`,
and the test `230D7A2D1D2CB8297B4138D51E5BD401942E36DEC1340FB6BC2C93C6CD958E07`.

### Installed wheel byte binding — 27 December

The wheel smoke now checks the archive SHA-256 and compares installed Hub
package files against the archive before importing the application. Malformed
digest metadata, missing files, changed bytes and invalid package paths fail
closed. The two focused smoke modules passed 28/28.

A temporary Windows Python 3.13 environment built and installed a local
wheel without network access. The installed smoke passed planner schema and
the seven-tool MCP status roundtrip. Wheel SHA-256
`7985994653b0fa15eb55ba2428d81be493658ba89559b6c8a5ebc4ab24b179cd`;
697 source files matched the snapshot before and after. The temporary venv
reused existing local dependencies via site initialization, so this is not a
clean dependency-resolution or hosted CI receipt. The first two attempts
failed on missing isolated environment dependencies (`psutil`, then
`pywintypes`); no production installation was changed.

Source SHA-256: `tools/wheel_smoke.py`
`1D8A6C2C639C6E3D9C6228FD001BF97FF7E548A6A358E46DB89C1988737FA6E5`,
`test_wheel_installed_bytes.py`
`1503BD6C2FBDB5AFFE6D5EF3DC8CD06153E9B440022AC15B40E1A59CCB6D9B38`.

### Desktop GET recovery evidence — 27 December

The GET transport recovery now carries confirmed connection refusal through
all bounded attempts. A timeout mixed with a refusal cannot authorize the
offline registry. The previous post-readiness test used a constructed result;
the new test also exercises `HubClient.get` with two transport attempts.
The focused desktop modules passed 18/18 in 1.52 s, with identical pre/post
hashes. This supersedes the earlier 16/16 candidate. Installed UI remains
unverified.

SHA-256: `client.py` `FFD3E797F6C525129023240A332967CCD495F0AD5B39DCF8676E20D7D72F0E22`,
`tools/desktop.py` `FC13F4DB64CA7E1AB3C8381F4F6259DECD6AAA952083D4BA799BC496EC4211E0`,
`test_desktop_projects_readiness.py` `EF4857CA8A995212C572AB70B048A5FFB1B03630A2341C984BBA8346AD02FD4C`,
and `test_desktop_offline_plan_catalog.py` `479947DBFEB1046C90E5E8B01FE672BF37CF36FEE69465FD872DDDF4D2814FFA`.

### Native desktop All projects and missing-root recovery — 27 December, 00:22 UTC

Read-only inspection of the running Local AI Hub desktop 8.2.1 showed the
All-projects page with 64 registrations reported, 32/64 checkout-candidate
coverage, eight projects indexing, six missing folders, and model-backed
indexing waiting for capacity while CPU indexing remained allowed. Six missing
registrations were rendered as five Shpotify worktrees and one harfusha
worktree. Their Open and Knowledge actions were disabled; the page said to
restore project access and reload, or choose another project. This verifies
native rendering of the missing-root recovery path only. No folder was restored
or reloaded.

The visible counters changed during the same inspection: attention count moved
from 22 to six, known inventory from 21 to 26 nonempty projects, and unknown
inventory from ten to five. A registered 8.2.1 plugin-cache project showed
15/15 files, configured step 6/14, no admitted step observed, and a last
`OperationalError`. These are point-in-time installed UI observations, not a
stable runtime snapshot. The installed binary was not bound to current master
HEAD `ba5cdf0940b0cd2ef292e685681ae3179057aae7`; current-candidate desktop
behavior, actual recovery, and completed project preprocessing remain open.

### Current-candidate preprocessing lifecycle rerun — 27 December, 00:07 UTC

The earlier lifecycle run's relation to then-dirty control code was uncertain.
After commit `294adc47be79ef28ceb11bd47e2eabf541d83c50` added explicit
preprocessing route switches and a hierarchy regression, the current candidate
was rerun serially at HEAD `0f89e726d1e6f1be134500ed28c149d55415f50c`:
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/test_preprocess_hierarchy.py tests/test_preprocess_registered_lifecycle.py tests/test_preprocess_deleted_source_lifecycle.py tests/test_preprocess_resume_inventory.py tests/test_preprocess_root_recovery.py tests/test_http_preprocess_pause_lifecycle.py::test_http_registration_and_battery_recovery_preserve_project_pause`.
Result: 26 passed in 41.27 s. Pre-run and post-run SHA-256 values matched for
the tested control/status source and lifecycle test files. This is candidate-
bound source and temporary HTTP/MCP fixture evidence. It does not prove native
desktop behavior or lifecycle timing in the installed production service.

Source SHA-256: `preprocess_controls.py`
`23D66923B4B0174CEE7594B6302E40D304C081D693B834337A6421D9BD5DAFF7`,
`preprocess.py`
`25AEEDC5A6B463680D4D4985878A186055895A6A4078355DC061B714177DCE01`,
`preprocess_status.py`
`203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C`.
Test SHA-256: `test_preprocess_hierarchy.py`
`6A1D2F31B61977610B88FD50E09C9E65F24FF7BB3BED6EF5F96099F7DFE25F9A`,
`test_preprocess_registered_lifecycle.py`
`D3486DC475C3F83E98A052320439C761C32BCC56E5ABA39207ED18094CFAB3AF`,
`test_preprocess_deleted_source_lifecycle.py`
`1790241DBBFEAB16EED37834183A80767A5995992DFB3B27848F357BD9CDB110`,
`test_preprocess_resume_inventory.py`
`D68A2254AC75B310DFA240D68A019963D27085B9E9FE0206DE3FFB228CDCA8FE`,
`test_preprocess_root_recovery.py`
`CCB9A6D9FB163E119D06973B46AB7A6BF14074EFA76391ED266D6D91350129CF`,
and `test_http_preprocess_pause_lifecycle.py`
`FB11C39495CBCB5AAA85AAE7C81C63B174708B837B53A51860280870088E1F9F`.

### Preprocessing status progress and failure projection — 26 December, 23:58 UTC

At master HEAD `84953d213687ffb0e101ddbfbc5c5d1b1839a45a`, focused serial
source checks passed 50/50 in 14.23 s:
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/test_preprocess_status_scaling.py tests/test_preprocessing_live_status.py tests/test_preprocess_completion_projection.py tests/test_preprocess_project_availability_projection.py tests/test_preprocess_retry_projection.py`.
This covers measured versus unknown phase progress, status snapshot behavior,
completion/retry/failure projections, registered missing roots and metadata-only
aliases. The tested paths were unchanged between the test invocation candidate
and current HEAD; their exact current hashes follow.

Source SHA-256: `preprocess_status.py`
`203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C`,
`preprocess_inventory.py`
`74CC4DA812363DFB13D3B1F597F851C79EDCFA839099D75DDC746A50CF5112B4`,
`mcp_tools_repo.py`
`0D5DA4B0CF51888EB0677C19A8E926B7ADA597947193258F419A749DDBF1D8C5`, and
`preprocess_project_page.py`
`E2A0FE27247248867D83F150AF589BA8C8B815C59C9FC4E8170D87D7D065275C`.
Test SHA-256: `test_preprocess_status_scaling.py`
`1ADED2C87A98446FBD56F06E79B33DF9ECC785D1172D93D223E93C8D19A1E121`,
`test_preprocessing_live_status.py`
`FEAE68E66B81BC03B31249238F232BD166C6505C60D3BE55A8A42131C1BD9E40`,
`test_preprocess_completion_projection.py`
`BBEC8A8F738423C2C5E2DB6E718739B5FB2864A9128B98E2F47DF800E19477E3`,
`test_preprocess_project_availability_projection.py`
`B210AA38D4B0D94E52EC41C24CF21BB02C615D46BC84FE638E126607D1D362F8`, and
`test_preprocess_retry_projection.py`
`98A0C950D05B89223EA418BA404B3FC9AEE578F183BA8244ECF08E1764CDC5F6`.
These are source fixtures only; installed lifecycle timing and native desktop
progress rendering remain unverified.

### Preprocessing register/edit/delete/resume/recovery fixtures — 27 December, 00:02 UTC

A serial run passed 12/12 in 31.49 s:
`.venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/test_preprocess_registered_lifecycle.py tests/test_preprocess_deleted_source_lifecycle.py tests/test_preprocess_resume_inventory.py tests/test_preprocess_root_recovery.py tests/test_http_preprocess_pause_lifecycle.py::test_http_registration_and_battery_recovery_preserve_project_pause`.
It covers temporary-project registration and source change, delete/recreate,
resume reconciliation, root failure projection, and a temporary HTTP/MCP pause
recovery path. These are isolated source fixtures. Post-run worktree inventory
found dirty `preprocess_controls.py` (last write 00:00:58 UTC) and dirty
`tests/test_preprocess_hierarchy.py`. No pre-run hashes were captured for those
paths, so this run cannot establish whether it exercised their current bytes.
Do not treat it as verification of either WIP or installed lifecycle.

Source SHA-256 at post-run readback: `preprocess.py`
`25AEEDC5A6B463680D4D4985878A186055895A6A4078355DC061B714177DCE01`,
`preprocess_status.py`
`203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C`,
`preprocess_project_page.py`
`E2A0FE27247248867D83F150AF589BA8C8B815C59C9FC4E8170D87D7D065275C`,
`http_api_get.py`
`4C54F86C141224F76ED775C52036F9F0CFDB84680D73875A95F36BB5F9C37335`, and
`http_api_post.py`
`B381CA195D48B0947A3E43681D02B3F016A898D67EE2B87300065988A95D09A5`.
Test SHA-256: `test_preprocess_registered_lifecycle.py`
`D3486DC475C3F83E98A052320439C761C32BCC56E5ABA39207ED18094CFAB3AF`,
`test_preprocess_deleted_source_lifecycle.py`
`1790241DBBFEAB16EED37834183A80767A5995992DFB3B27848F357BD9CDB110`,
`test_preprocess_resume_inventory.py`
`D68A2254AC75B310DFA240D68A019963D27085B9E9FE0206DE3FFB228CDCA8FE`,
`test_preprocess_root_recovery.py`
`CCB9A6D9FB163E119D06973B46AB7A6BF14074EFA76391ED266D6D91350129CF`, and
`test_http_preprocess_pause_lifecycle.py`
`FB11C39495CBCB5AAA85AAE7C81C63B174708B837B53A51860280870088E1F9F`.

### Cross-surface filesystem watcher lifecycle — 27 December

The temporary-project HTTP/MCP/desktop-bridge fixture uses a real OS watcher for the move-out. It waits for attachment, pause detachment and resume reattachment, then verifies queued reconciliation and removal from both stores. The fixture also verifies automatic recreation, content edit and deletion before explicit refresh. It waits for durable checkpoints after watcher events. The expanded focused serial test passed 1/1 in 27.34 s with stable pre/post hashes. Earlier attempts exposed a fixture assumption that every Windows move increments an inventory generation. File-level deletion notifications can also queue work. The final test checks queued state and resulting data instead.

Test SHA-256 E3055F7422799D704774C75EEDEE03C648838CCD55D04EE663D3EF343938AE16.
Source SHA-256
preprocess.py 7715B187FF5ED72C0D3D498FDA6BC3314259F468504975FF28F3B04276D81815
preprocess_scheduler.py 9D83C20951BFFD57FF21EE7EB0DB2E62B83ABBAD9CB85020D96214549AEA63B4
preprocess_registry.py 7E04BA1D4FB7621F437FBB8912AC4F4AAF884EAFD66927B7CC4634AE3A53D329
preprocess_watchdog.py 54A7449761B215F1070E43D2E9019F029B0017BC009B5D497CE03F0DC22399EF
preprocess_status.py 203417DF9AE34C4CA68486E1343E81E542EDB1A4A16FDE3AC2B0D707BAE9D26C
preprocess_inventory.py 74CC4DA812363DFB13D3B1F597F851C79EDCFA839099D75DDC746A50CF5112B4
deterministic.py 76D2DEBCDFB466E32CAF843DDE9737A7587C8733C8E767B821B940225F5F3BD1

Ruff passed. This exercises the Python desktop bridge and temporary stores. Native GUI rendering, installed-service timing and model execution remain unverified.

### Native Ollama versus installed Hub metadata — 27 December

Read-only native /api/tags returned 14 entries and /api/ps returned zero residents. Native /api/show reported minicpm5:15b-a2.5b-q4-k-m architecture minicpm5_moe and maximum context 524288. The gemma4:12b and gemma4:12b-it-q4_K_M tags shared digest 6114515d63c17436a7c0417d82820ac65ad643e2806c5a3c89cb62846436ed0b and both reported maximum context 262144. These are model limits, not execution context evidence.

The installed Hub /api/tags returned 17 entries, complete=true and identity_complete=false. Its minicpm tag digest was null; /api/show returned the native digest e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026. Hub /api/ps reported complete=true and zero residents. The installed tags/show discrepancy persists. No inference was submitted. Warm alias identity and actual execution context remain unverified; source and installed Hub identities must be reconciled before attributing this to the current source.

The current source now also passed an opt-in real HTTP test against the already-running native Ollama server. The temporary Hub used the source OllamaRuntime, not a mock. All 14 tag digests matched native tags; show matched the selected MiniCPM digest and returned real metadata. The resident inventory was empty and complete. No model was loaded or invoked.

LOCAL_AI_HUB_NATIVE_METADATA_TEST=1 .venv/Scripts/python.exe -B -m pytest -n 0 -q --tb=short tests/acceptance/test_ollama_native_metadata.py passed 1/1 in 7.72 s. Pre/post source hashes matched. Test SHA-256 092DCC00FFF79083DC68E90BD5D9DDD32D259DFE1357F9045D0A211EF6C28FD4. Source SHA-256: ollama.py 17BEDF08E867774F38691EC11403969AF12EED03B8146A1449733D765172D20C, ollama_models.py E8929DDE12E43AA3D24B51BD86142AEC88B15E7452D6B3CFC170846A89C91E31, http_ollama_compat.py DAD10D7AEC2E25F1DCDFB980AC3E1834AC743A0F7E3B4075873880E19870DF2E, http_api_get.py 6B77843D821957DBE7D765935FC50ABE6FA27A52B59A3022C664B787FFCFAC55, http_api_post.py B381CA195D48B0947A3E43681D02B3F016A898D67EE2B87300065988A95D09A5. Ruff passed. This is source HTTP against native metadata, not installed Hub or warm inference.

### Resident alias identity over loopback transport — 27 December

A synthetic native Ollama HTTP server exercised the real source runtime transport. The requested and resident names differed. Matching fresh digest and 4096 context were accepted. Rebinding the requested digest during the /api/ps read and reporting 8192 instead of requested 4096 were rejected. Only tags, show, version and ps endpoints were contacted. No inference was dispatched.

`tests/acceptance/test_ollama_identity_transport.py` passed 3/3 in 2.40 s, with stable pre/post hashes and clean Ruff. Test SHA-256 BD43AC0CB3B0DB825E2970C6EF09F956E3778CE139234E6DACFBC916CB8BC707. `ollama.py` SHA-256 17BEDF08E867774F38691EC11403969AF12EED03B8146A1449733D765172D20C. This proves transport and identity fencing against controlled responses, not physical warm execution.

### Registered project inventory scan — 27 December

Preprocessing page snapshots count rows during their ordered metadata read. They omit the separate COUNT(*) because incomplete pages are rejected. Catalog consumers retain the original known-total behavior on partial reads. A deadline break or interrupted cursor leaves the page total unknown and the snapshot incomplete. Invalid registrations remain counted separately.

Six focused tests passed in 7.51 s with stable pre/post hashes, including real HTTP/MCP pagination and revision change. SQLite trace confirms one SELECT for the page mode. Partial-count tests cover both modes. Source SHA-256 registered_project_snapshot.py 442310F6A7467BFADB28301219098ECF345AAB2519386F42BCFD0F342DE0B023; preprocess_project_page.py 6D19128905FB4F2CC45E447DD7D5BE6A8D41084CD6AB23590D8B4A4AD8BCF4BA; test_registered_plan_catalog.py 69B349FA9AD2E106E6D81116216172D178D68C202EC9D875C79D9276C3057327. No installed-service latency measurement was made.

### Project generation failure details — 27 December

The project-phase status projection now supplies safe explanations for known generation outcome, truncation, unusable-card and context-budget codes. Raw exception messages remain private. Unknown outcomes still require inspection before resuming; root availability and unreadable checkpoint diagnoses take precedence. Other phases do not receive project-specific explanations.

The focused error-code suite passed 16/16 in 4.42 s with stable pre/post hashes. It exercises stored project status, recovery actions, redaction and phase separation. Source SHA-256 preprocess_status.py 3396DF2BB601F2B5282339432EC1F4C5D3CCDFBA4F88B40393C4FDF8D1C6B58B; test SHA-256 AAC19F19DF0C820C8DB5E8C74EBE9B716EEF87B75854C5DB995C8E2D84B4A69E. Installed desktop rendering and live failure recovery remain unverified.

### Bounded preprocessing page reads — 27 December

The selected-project status projection now opens the same read-only SQLite connection type as the registry inventory, with the shared page deadline. SQL progress and busy waits are bounded. Interrupted or expired projections return an unavailable page without partial results. A deadline check also precedes each project projection. This does not guarantee preemption of an individual filesystem call.

### Authorized preprocessing inventory — 27 December

All-project pages now authorize registered roots before status projection. Missing roots under an authorized ancestor remain visible. Excluded roots do not contribute to page counts or the scope digest. Changing the authorized scope invalidates continuation. Unpaged public status uses the same scope and requires pagination above 100 projects. Scoped status checks authorization before and after the read.

The focused suite initially exposed a test spy assumption. After correcting the spy, the authorization test passed 1/1; the other 10 tests had passed on the same source. Tests cover authorized, missing and excluded registrations, scope change, HTTP/MCP pagination and restricted modes. Ruff passed for changed files, with the pre-existing unused import in http_admin.py excluded. Installed UI remains a separate verification boundary.

### Live preprocessing scope — 27 December

Live status now filters projects against the configured repository allowlist and recomputes project counts and activity summaries from the visible rows. Global preprocessing statistics are omitted when scope is restricted. An interrupted scope projection reports incomplete status. Live response cache identity includes the security configuration, and the probe uses a captured scope.

Focused live HTTP scope-change test, scope unit tests and existing light-status test passed 4/4 in 20.00 s with matching pre/post hashes. Related authorized-page and HTTP/MCP tests passed 3/3 after the shared authorization helper change. Ruff and scoped diff checks passed. This covers source runtime over loopback, not the installed service or native GUI.

### Command fallback authorization — 27 December

A denied unknown command previously advertised native fallback despite the command policy refusing execution. Policy denials now always set native_fallback_allowed=false. Unknown commands retain a specific authorization-required reason. No command was executed by the regression tests.

Three focused command-policy tests passed with stable hashes. Ruff and scoped diff checks passed. SHA-256 command_run.py 18352C668C4BE53A36ED68B3DB07397ECE17544D89C3FA8EBD8B2F6F7A035352; test_command_unblocked.py 970806E4918E77142B467518E15F735166F48F9C42199411C5ACDFBF353D4047. Native client presentation remains unverified.

The Work executor now treats explicit command-policy denial as terminal, even when the command result reports success or a nonzero exit. It retains the denial in validation evidence and does not enter model repair or allow native fallback. The public command endpoint is intentionally retired; this is the internal Work validation path. Focused test `test_execute_rejects_ambiguous_validation_without_repair`: 8 passed in 77.94s. SHA-256 `work_executor.py` 45B254675FE78D698234156A3AC4F1753537252A9F5DE6EF495EE1F4378A7681, `test_work_orchestrator.py` B6B7D49A3E0868AA80EE50C803C7593734182BC0272F915D07AA471D4444A92A. Scoped diff check passed. Native UI presentation remains unverified.

### Current scope and cold RAG reconciliation

The existing native goal remains active. Its objective cannot be edited by the available native goal API, so expanded acceptance and constraints are recorded in the existing plan task `task_audits`. Retain the original audit scope. Verify All projects selection and pagination across HTTP/MCP/native UI, explicit bounded unavailable-Hub fallback, and preprocessing registration, pause/resume, rename/delete, recovery and measured progress including unknown outcomes. Keep source, isolated tests, native UI, runtime and production evidence distinct. Preserve role-specific models, preprocessing, embeddings and reranker; do not silently substitute an unqualified model for the missing STQ3 pack.

The cold-six transfer from `C:/AI/benchmarks/hub-cold-six-20261226-2153` is superseded as an exact patch on HEAD c2f0d64a. The read-only verifier rejected its preimage. Three files match its exact normalized postimages; three have subsequent changes. Of 24 replacement postimages, 22 match uniquely and two have evolved. No patch was applied. Historical synthetic proof does not establish current candidate acceptance; preserve newer ownership and publication fences.

### Desktop project fallback over real loopback

A focused integration test now uses the real HubClient readiness path with a reserved non-listening loopback port and the actual desktop bridge and SQLite registry. It verifies the stale-source marker, paused recorded state, and exclusion of unauthorized roots. Test `test_desktop_projects_real_refused_listener_uses_scoped_registry` passed 1/1 in 2.91 s; Ruff and scoped diff checks passed. Test SHA-256 C527B775D946DF3C6A0569FBB2FC4BC99CCDA35CDF61FC357B681B7ACC9FA7EF; bridge F1DAB52061B587447B1C0BA92D614045660AD74F7153558195D6FE66EEE24F36; offline reader 538153ED8F28163C197B2408F90462D751D944D9D7DEB34183AF6F775C33F43E; pagination 30223AD77520A89D501508AD4D35E779E4865DE52E580EF789EB9ECF297F87A6. This proves the Python bridge fallback with a synthetic registry, not installed native rendering or a production outage.

### Shared project inventory integration

`tests/test_desktop_mcp_projects_parity.py` exercises the desktop bridge, real HTTP pagination and public MCP action against one temporary HTTP service and three registered projects. Two authorized roots appear in the same order with the same inventory revision; the private root is excluded. Focused test 1/1 passed in 6.76 s, Ruff passed. Test SHA-256 BDE95D10B54BC7945EF2C18E7A60C77052484949F00AB8E2E1B316418CC070FB. Observed source hashes after the run: desktop.py F1DAB52061B587447B1C0BA92D614045660AD74F7153558195D6FE66EEE24F36, desktop_project_pages.py 30223AD77520A89D501508AD4D35E779E4865DE52E580EF789EB9ECF297F87A6, preprocess_project_page.py 101289126811404A3BF65054617E46B201BBBD16E098F73BCCFC51D58B4F8582, mcp_tools_repo.py 888820215E7BE7AB4A5AD174BADD438000DB3C049B65DAF15A71CA7C2C688EED. Native GUI rendering and installed service behavior remain unverified.

### Global resume after a scoped pause

A global resume also resumes individually paused projects even when no global pause marker is set. Those projects now force content verification, including when a watcher is active. Unpaused completed projects retain their schedule. The full isolated lifecycle and focused resume/registration suites passed 15/15 in 26.24 s; Ruff and scoped diff checks passed. Current source SHA-256 B2E112A2C48146845CB0FBB6B572F9235170A15BAE581E97E674E62B92F958EA, lifecycle test SHA-256 D7D4A3240981030A66840F1550417CFBE7F819B30CA93C6E647C4E21C52F068E, resume test SHA-256 81BA3F4339215D7D2C2B3F6E1349464CB5B4D2A09D8748C423A917E89FD666EB. Installed runtime remains unverified.

### Paused checkout edits with preserved metadata

An isolated move/edit/restore regression reproduced stale content hashes when the edit retained file size and modification time. Manual scoped and global resume now force content verification for paused projects being rechecked, including with a live watcher: paused roots do not receive watcher events. Three regression cases and eight related resume/registration checks passed (11/11, 9.77 s); Ruff and scoped diff checks passed. Source SHA-256 49A4B220682777C26239855633234D345541EB954D4934D3C1BF662D461D9FAD, lifecycle test SHA-256 C620118235EE2A1E419D70F7821FF02F5E84A306FA7DDB60C29F3C385C3B495B, resume test SHA-256 81BA3F4339215D7D2C2B3F6E1349464CB5B4D2A09D8748C423A917E89FD666EB. Installed runtime behavior remains unverified.

### Explicit registration after a detached checkout returns

A returned checkout can now be explicitly registered without waiting for the missing-root retry timer. Registration forces a fresh inventory and clears the root error while preserving operator pauses and unknown checkpoint fences. The isolated startup/re-registration regression passed 1/1 in 2.80 s, including a previously cleared force-refresh flag. Registration/pause, exclusive resume and unregister fence tests passed 11/11 in 3.50 s before this final flag correction. Ruff and scoped diff checks passed. Source SHA-256 C0811FBA1325F1EC7BFAFFD51F698108DAFAED60BBCA82032B9F89F076B9223D, test SHA-256 5D758033B083240DFD3A7B6400DAC88302E59BB727BC4A0C901A03B3C2369EAD. This is isolated source evidence; installed runtime recovery remains unverified.

### Startup recovery for detached checkouts

A real isolated restart reproduced a missing root being marked as an operator pause. Startup now retains unpaused detached roots as waiting with an explicit reason, preserves manual pauses, and fences unacknowledged running checkpoints as unknown. The slot rebalancer cannot promote a root-waiting row using a cached positive checkout hint. Idle recovery requeues inventory when the root returns. Inaccessible roots also retain a retryable waiting marker.

Focused startup, root recovery, slot and resume checks passed 19/19 in 4.96 s. Ruff and scoped diff checks passed. SHA-256: preprocess_storage.py F34EE871E62AB694778BBD9F8CE19F91D515AC1643546B38047F797D1272D9C9, preprocess_registry.py EE412FFE74232AA6C717A125708D1FA207FD241CA10CADFBE306A65720EBCE00, preprocess_controls.py C4CE62C3B6F2F59EEE6125E04DB2C09B62BB1327E9CA13066913B48B36FAFF35, test_preprocess_isolated_lifecycle.py A7785D0A445F050A20C332F23B51436263771AA88D5633F081C0D9B92EB5860D, test_preprocess_checkout_slots.py D5FB3F1BDA5BB4A2795CC3EBD456A61F2F88325C8A385661D35396D5C700FAE2, test_slot_rebalance_and_stuck_fixes.py 2FEEBA1459AFB6AF7FC1C5C6094D4EA8823DC3DDADC0572D34B67F4E1F79A154. Installed-service recovery remains unverified.

### Scoped resume after a detached checkout

A real isolated checkout move exposed stale content after pausing a completed project: scoped resume previously preserved `complete` even though watcher events could be missed. Scoped resume now queues an inventory check for a paused completed project. Global manual resume also queues paused inventories when no live watcher is available; with a live watcher, reattachment reconciles detached watches. Unpaused completed projects remain unchanged. The test moves the checkout, edits it while paused, restores it, verifies the prior index survives, then resumes and checks the new content hash. Focused run 9/9 passed in 6.72 s, including scoped and global pause with no watcher; Ruff and scoped diff checks passed. SHA-256: preprocess_registry.py E0A1320790CBDADF736341CD56248B5624A4B65B6D8C6A631993862D65A2D08E, test_preprocess_exclusive_resume.py D50076FD3A5523868006F4B5F755713636F1608067B764F4074E5FC62F597549, test_preprocess_isolated_lifecycle.py 766D5F079DA336C9EEAAFB8517AE21EBDA8E8705FB6EC545D65306B973A73700. Installed-service behavior remains unverified.

SHA-256 app_status.py F36A28BD17E7B7B3C4BCB8454C3370B01F8F4C138CAC3E76FF0F57E71BFD7F5C; preprocess_project_page.py 101289126811404A3BF65054617E46B201BBBD16E098F73BCCFC51D58B4F8582; test_live_preprocess_scope.py E9E273ED4D85813A8818333F72CAE715F34459FAC22C1C24EEF5745D33CD2344.

Source SHA-256: preprocess_project_page.py 8B182A6E24173A4BA19943A057968CB0BAC8FC28D54ADB8FAD3DED8D24D20FFC; http_admin.py 291601F75597E8D329F83EABFB1B8D4E5B23A968A625A8CB9F0ACDB60C7EA631; service_review.py C5CF65001881A3F97FBF0322F9C3EE68B9348CC03EFD59DEDDC70DD258370B04. Test SHA-256: test_preprocess_page_authorization.py 1964DE1EF2AD1A71C38F931C334EC417A378A1152610D334938E5E43B1C7793B.

Focused read-only/interruption test and real HTTP/MCP pagination test passed 2/2 in 5.49 s; Ruff and scoped diff check passed. Pre/post SHA-256: preprocess_status.py D6CAC735D16868823CC338F43596DDC3E0CB0835CDE8BDE8554BBFDC237F64D7, preprocess_project_page.py B8436EBFB1FAF471D375A1C06AFC9B91B0A5ADAC82AA2F0F0FFC06B886EA9252, test_preprocess_page_read_deadline.py 4A8FE0396DE2A96E1DFD051B322E77170E26D73DDFB30D37323AE71A286C9A47, test_mcp_preprocess_projects.py 3F662AF76EBDA10B9C4A06B0B5A22F20E7FBC6A47F44AB807988E8A6EE9552D7.

### Tiered Ollama metadata over loopback HTTP

The isolated Hub HTTP acceptance test uses two loopback native-protocol servers with colliding model names and differing tag digests. It verifies `/api/tags`, `/api/show` and `/api/ps`, including a stale resident digest on the other tier. It also checks a different warm alias with matching digest and context, rejects a context mismatch and rejects a tag rebound during show. No inference endpoint was called. Synthetic HTTP 1/1 passed in 10.88 s; current test SHA-256 12C070CA9FFBF9BB43E24A569B480FF57D0AF58F3EEFB25C9158700A9E460EB3. The opt-in live metadata check passed 1/1 in 7.42 s on prior test SHA-256 80B45D438AEB1283F3AD285C44BB3874E0B233363BF01DF388B6F57216C5E954, before the additive synthetic assertions. Ruff and scoped diff checks passed. Physical warm inference remains unverified.

### Native Ollama resident identity across tiers

The resident status path now checks native Ollama rows against `/api/tags` from the exact observed tier, even when a managed provider publishes the same name. Native tag snapshots are reused per tier; unavailable or malformed evidence remains unknown. A collision regression and tier-routing test pass as part of 46/46 compatibility tests. The opt-in native metadata HTTP acceptance test passed 1/1 against the running Ollama origin in 12.83 s. It does not load a model or establish a warm physical execution. Ruff and scoped diff checks passed. SHA-256: http_ollama_compat.py 33A5186554117CB54EA01D076F8621F3FAC9571FA866DF107B2F3E0833C0FA46, tiered_ollama.py 199413E615F53BBFF28FA6A5AB915E58AF148962B92D4FCEE378B22F08AFE5A5, compatibility tests C395517F0723C78FFEC80518964B44FCFF0FA89EFD347096C28E967E824D51B7.

### Ollama business HTTP loopback — 27 December

A temporary Hub and synthetic native Ollama HTTP server exercised GET tags/ps and POST show/chat through the real runtime transport. The chat returned a completed assistant message and measured fixture usage fields. Scheduler admission was bypassed in this transport test. No physical model was loaded or invoked.

Focused test 1/1 passed in 7.99 s; Ruff passed. Test SHA-256 04F432BD738975A84CAFD41C6C4684ED72D19027BE528C555C108AA349FA53BF. Source SHA-256 ollama.py 17BEDF08E867774F38691EC11403969AF12EED03B8146A1449733D765172D20C, service_commands.py EF1A890BAD2B9F073D046A27B6B42A72249035884193D6C6E949A626AFB7472A, http_ollama_compat.py DAD10D7AEC2E25F1DCDFB980AC3E1834AC743A0F7E3B4075873880E19870DF2E. Native execution and installed scheduler admission remain unverified.

### Token comparison table reconciliation — 27 December

Current native source contains a three-column grid with row labels and Conservative/Modeled values for total, input, output and cache. Strict cache remains unknown. The existing `current_token_efficiency_exposes_estimation_method` egui test passed 1/1 against the current compiled source, checking painted text and accessibility labels. SHA-256 summary.rs 6D41631FE91CD230C80DB0D48BD1F59017AEA5AB2E62C494DF59BA5A62B6874F. The earlier plan statement that the table is absent is superseded. Card width and centering still require current native screenshot evidence and UI ownership handoff for further changes.

### Native project progress pagination — 27 December

The native Projects progress card previously showed only the first 100 entries. It now provides previous/next controls for all returned projects, with a clamped page after inventory changes. At most 100 project rows render per page. The focused Rust page-range test passed 1/1 after a serial offline build. Production cargo check passed before the final deprecation-only adjustment; the test build compiled the final source. Existing unrelated compiler warnings remain. A second focused Rust test drives the Next button through egui pointer input and checks the accessibility tree for project 101. It passed 1/1 after a serial offline build. Current summary.rs SHA-256 6D41631FE91CD230C80DB0D48BD1F59017AEA5AB2E62C494DF59BA5A62B6874F. Native interactive rendering remains unverified.

### Offline project error redaction — 27 December

The offline desktop registry snapshot no longer returns stored exception text. It preserves only explicitly recognized project error codes and otherwise reports unavailable details. A focused test checks that a stored credential-like value does not appear in the response while a known recovery code remains visible. Test 1/1 passed in 2.69 s; Ruff and scoped diff checks passed. SHA-256: desktop_offline_projects.py 1025EDAB5C29AFF83ADE2D06ADD899B99CAE78BF09A349562A77E71D53465FD1, test_desktop_offline_plan_catalog.py 04DFB9FC38A71919EB9BFA74B049B75978237449E497701125827F2892C5C69B. Native UI presentation remains unverified.

### Desktop inventory across HTTP pages — 27 December

The shared desktop/HTTP/MCP parity test now forces one-row HTTP pages for the desktop consumer and verifies it follows the inventory revision to the second page. The two authorized roots agree across surfaces and the private root stays excluded. Focused loopback run 1/1 passed in 6.37 s; Ruff passed. Test SHA-256 58CDD68434DB616DACB5675CB5B40508718358EF2BF1F6CFF5614A8EE9D86E42. Native UI rendering remains unverified.

### Directory watcher recovery after failed request — 27 December

A failed durable inventory request after a directory change now withdraws watcher coverage and schedules reconciliation. The watcher recovery test covers directory change, lost events and attachment failures. Three focused cases passed in 2.93 s; Ruff and scoped diff checks passed. SHA-256: preprocess_registry.py 50DE6DD43F41EB7CFBD76562B759E5CC21B2CCFF541AB4FD5CB51F039D34B7F0, test_preprocess_watcher_recovery.py 83129B7365EF4E36DFBD1976419079CF04AE78FE6F6B2D2DA64BBE940D81FEA4. This is isolated failure injection, not installed-service recovery evidence.

### File rename and deletion through the OS watcher — 27 December

The temporary real OS watcher test now changes, renames and deletes a source file, waits for observed events and queued processing, and checks that the lexical index contains only the new path after rename and neither path after deletion. The test uses isolated temporary storage with lexical fallback and no model inference. Focused run 1/1 passed in 6.85 s, Ruff and scoped diff checks passed. Test SHA-256 6C4F45BF9268BBD8A4212A1EA9CDE5CE4F192AF47ED60BFC386581C83A56F917. Installed-service behavior remains unverified.

### Independent context relevance routing — 27 December

Native CUDA profile selection no longer changes the context relevance model when only `fast_code` is explicitly overridden. The profile's dedicated relevance route remains selected unless the operator explicitly overrides it. This prevents a foreground code choice from silently changing the background role. Five focused hardware-profile cases passed in 1.07 s, including explicit relevance override. Ruff and scoped diff checks passed. Source SHA-256 config.py 586593A80B8B84226A951C559E9289B23506480039A17737A5A83FA7CE4B2109; test_config_hardware.py 251C3C4201B1A817A4616898385612B373A4A793C2422DFBCD7EF29747DA01CB. An additional config-to-adaptive-generation dispatch test passed 1/1 in 1.30 s with a stub generator; current test SHA-256 BC736FB32E08DE0D78BEC93548A30A53B26CA69592DD9EBDB7927B8256D39149. No model was loaded or benchmarked.

### Business acceptance bound to current sources — 27 December

The acceptance evaluator now re-reads the bounded scoped source files and verifies their hashes and exact source packets. A Git revision must match current HEAD, or a scoped manifest revision must match the canonical digest. Signed reviews alone cannot pass acceptance without current source binding. The CLI accepts `assess --source-root`; missing binding remains unverified. Independent real-world labeling and promotion remain outstanding.

Focused isolated business acceptance and evaluation suites passed 15/15 in 1.99 s before the additive Git HEAD regression. The new Git HEAD/worktree binding test passed 1/1 in 0.38 s. Ruff and scoped diff checks passed. SHA-256: business_logic_acceptance.py 623EFF9D6454E84DE76DDA2C9E78F2F49A0F68C7AC60427CFD2A11DAEB33C103; current test_business_logic_acceptance.py D6ED4F5F465187DA99E123682EEBCF474B210DCAE9DC102102C6AFEF55AAC85D. No production corpus or native UI was validated.

### Isolated real-child startup — 27 December

The existing startup acceptance test now disables the shared HTTP MCP listener in its temporary config. Ollama, smart Ollama, llama.cpp and preprocessing are disabled. The serial real-child test started its own Hub and supervisor against a temporary state directory and free HTTP port, obtained the search result, and verified cleanup of its owned processes. It passed 1/1 in 12.61 s. Ruff and scoped diff checks passed. SHA-256 client.py `3890B3F4D616D9CBFFEB5BC51CC1878BABDE3B8365B76820F99CA141C36D970E`, test_t04_real_child_startup_acceptance.py `35A6BF85B6ADC716F1E58FBD480A721CE137600C804CA8B35ECEF7E5BB73EA88`. This verifies isolated startup only; installed host behavior and production rollout remain unverified.

### HTTP and MCP budgeted inventory integration — 27 December

A temporary preprocessor with three authorized roots was read through the real loopback HTTP handler and an in-memory MCP client/server session using the registered tool. Oversized project details forced summary compaction and multiple pages. The test verifies advancing cursors, exact returned roots, page-scoped status/queue/content counts and truncation markers. Focused test 1/1 passed in 6.43 s; Ruff passed. Test SHA-256 `91773AE6642C43B27A3A60451D3C19DC6098D76C87B0C3C811C6AE813B3261EC`. This does not prove a separate MCP network listener or installed UI.

### MCP budgeted project summaries — 27 December

When the MCP response budget shortens an HTTP inventory page, status counts, queue counts, activity counts and registered-content summaries now describe the returned rows. The continuation cursor still points to the first omitted row. Compacting fields in the final row now also reports truncation, even without a next page; a new regression reproduced the missing flag before the fix. Unknown or malformed source summaries remain unknown. A focused regression and the existing continuation and compact-row checks passed 3/3 in 5.45 s. Ruff and scoped diff checks passed. SHA-256 mcp_wire.py `CD01CC21FA98E6BEE080DBD502166B41E47F0B8734955D4A1CEA414ACECF5F11`, test_mcp_project_page_summaries.py `E4E04C254A9694C4F86CAD85A8382BA87AC838C82034216BD99E5AF3DCEF39A0`. This is source-level validation only.

### Scoped preprocessing page privacy — 27 December

The paginated project endpoint previously returned process-wide storage maintenance and ingestion reuse metrics alongside authorized project rows. When repository scope is configured, the page now omits global maintenance and reports reuse as unknown. Unscoped behavior is unchanged. The new isolated regression failed before the fix and passed afterward; the existing real loopback MCP All projects test also passed (2/2, 10.24 s). Ruff and scoped diff checks passed. Source SHA-256 preprocess_project_page.py `955C0BD69C9B351A1AC050FB2AF69CF5685BE06F79082320E43FF1968C152CB0`, test_preprocess_page_scope_privacy.py `FD372597E5A00721B9B489F09BD4E76ABF93B3656E764A953CD21B1F78841FCB`. The scoped projection now also skips the process-wide metric readers before constructing the response. A real temporary preprocessor regression confirms neither reader is called. The first test run had a fixture error for an absent optional reader; after correcting the fixture the focused test passed 1/1. The loopback MCP test passed in the preceding run. Ruff and scoped diff checks passed. Updated SHA-256 preprocess_status.py `546AF1A6B2A06B29C618CB5DAD7C22E9F09E073F15F461DA1AD58596B7039E90`, preprocess_project_page.py `2DCA05C8093E9984B3BE927180069AEA8E03F61C02F5C6091A8E283E5EE395B7`, test_preprocess_page_scope_privacy.py `21A1AB2FBB960690DEBF117381A3108606E51F0EFBF1E9828B3F702EDCEE2691`. Installed runtime was unchanged.

### Bounded Ollama execution identity — 27 December

The Ollama execution identity probe now shares a two-second monotonic deadline across both tag reads and show/version/ps. A shorter parent deadline still wins. Expired or timed-out observations return unknown, without claiming a resident identity. Other providers retain their existing handling. The focused shared-deadline, expired-parent, matching-alias and stale-alias checks passed 3/3 in 1.07 s. An additional loopback HTTP regression passed 1/1 in 2.01 s. A stalled show response stops at the shorter parent deadline and no version or ps request reaches the server. Ruff and scoped diff checks passed. Source SHA-256 ollama.py `B591A64382202FD76B572309651D5E247B3B77CEB9F82F875F920C36958CE839`, test_ollama_execution_identity.py `DC66B290C95BAE95E28F5FB602D7768596C760C57115A9721EAED43D6D7763C0`. This is source-level validation; the installed Hub was unchanged.

### Installed native Ollama versus Hub metadata — 27 December

Read-only live metadata requests to native Ollama `127.0.0.1:11434` returned 14 tags and no resident models. `minicpm5:15b-a2.5b-q4-k-m` had digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026` in tags and show; native show reported the architecture context limit 524288. The installed Hub at `127.0.0.1:11435` returned 17 tags and no residents. Its show returned the same digest, but its tags row had no digest and show did not report the native context-limit field. The Hub inventory includes other provider routes, so inventory counts need not match. This observation does not establish a warm alias or execution context, nor bind the installed 8.2.1 runtime to checkout HEAD. No inference, load, pull or restart was requested.

### Native token comparison visual review — 27 December

The existing native section review executable rendered all 14 synthetic section screenshots. Home was inspected at 1500×1080 and 1046×1500. Both show the Conservative/Modeled columns distributed across the card, including total, input, output and unknown conservative cache. The unused right-hand strip reported in older screenshots is absent in these captures. Assumptions remain readable, though rendered inline. Source SHA-256 summary.rs `6D41631FE91CD230C80DB0D48BD1F59017AEA5AB2E62C494DF59BA5A62B6874F`. Captures are local ignored artifacts under `desktop/target/ui-review-candidate-42691c6368214a819029fc783aedb469`. This proves synthetic native rendering only; installed interactive behavior remains unverified. GUI subsystem process exit code was not captured, so this is screenshot evidence, not a passing test receipt.

### Cold RAG candidate reconciliation — 27 December

The six-path cold RAG transfer is already present in commit `757e5748`: all six Git blobs match the transfer manifest's after identities. Current master `c2f0d64a` has subsequent changes in `rag_index.py`, `rag_workspaces.py` and `services.py` for ownership fencing, pruning, vector preservation and route status. Those changes are retained; the transfer must not be replayed. All six paths were clean at inspection. The transfer's Windows isolated proof reported 8/9, with symlink creation blocked by WinError 1314; the reported Cloud 9/9 and contention measurement are historical, not current installed-runtime evidence. On current HEAD `c2f0d64a`, the focused `test_selected_route_restart_and_rollback_fences_search_result`, `test_active_unavailable_never_creates_empty_or_falls_back` and `test_local_operator_explicit_stage_status_activation_and_rollback` passed 3/3 in 6.44 s. The six source paths and tested files were clean before and after. No build, inference or deployment was performed for this reconciliation.

### Business evidence evaluation — 27 December

`tools/evaluate_business_evidence.py ROOT MANIFEST` evaluates source-range predictions against explicitly reviewed, SHA-256-bound labels. Partial labels leave unmatched observations unadjudicated. Complete labels treat unmatched observations as false positives. Metrics count unique line ranges, not semantic claims. No independently reviewed corpus has yet been supplied, so real-world precision and recall remain unverified.

The focused evaluator suite passed 3/3 in 0.47 s. Ruff passed. SHA-256: evaluator 31E22D5E53C9F5395092924B890228BC4025D2F11297C2EABA174B1184E0A22C, tests 61E12EBFFA6868EE35F12E7936F02268B14D889519ECE3709B00167AC13F7370, extractor 39CA138067ABD0A938006811E3027E7D933C1021658892B267007945880BAE27.

### Checkpoint shadow replay fencing — 27 December

A checkpoint replay can return a newer task projection. Shadow observations skip replayed event IDs rather than attributing that projection to the historical event. Verified-execution progress is server-generated and may include later checkpoints, so replay comparison retains the original progress while strictly comparing the remaining event payload and actor. The real store regression failed before the fix and now checks replay after a later checkpoint, unchanged projection and shadow events, and rejection of a different payload. Seven focused cases passed in 2.04 s, with Ruff and scoped diff checks passing. Source SHA-256 06FB450F2E8BFE1DE36E8DA35A2080BF3A51AC6B5D7A5EB945E001EBE76D798F, test SHA-256 9EEFEA0A4718BD4249C40CF5AAFDF78710CF0C2834C4EC4BF9B995C6C433AF96. Installed-host behavior remains unverified.

### Tight MCP project response budget — 27 December

The installed 64-project API response exposed a source projection failure at a 1,200-token budget. Even one compact row required 2,378 estimated wire tokens because optional aggregates and nested fields were retained. A final minimal projection now preserves identity, status, recovery and measured progress, with explicit summary omission and an advancing cursor. Against the live API data it returned two rows at 1,032 tokens, with matching counts and successful source validation. A subsequent source-only continuation pass over one live snapshot returned all 64 unique roots in 33 pages, with matching page counts and a maximum 1,142 estimated wire tokens. Projection took 1.802 s excluding the HTTP read. No installed MCP calls were made. This is source projection against live data, not an installed MCP deployment. The focused module passed 9/9 in 5.20 s, including continuation across compact pages. Ruff and scoped diff checks passed. SHA-256 mcp_wire.py 3C366393658A9333F8ACBA04A02B9308EA7AE203640CB41BAE8D4C9B879F5FA1, test_mcp_preprocess_projects.py 9C89AD7E74A5247D8FA0F833565BF6D255247A1A4BFFD368044FA6A91705639C.

### MCP project inventory over loopback HTTP — 27 December

The three-root inventory test now also exercises the registered tool through the real loopback MCP HTTP service and a separate Hub HTTP handler. A child process isolates the MCP session manager. The test verifies session initialization, rejection of a foreign Origin, advancing cursors, page-scoped counts and truncation. All four inventory tests passed in 10.17 s; Ruff and scoped diff checks passed. Test SHA-256 2807CA18529831C95FD07CA0BC0B03686CB91AEDB18A96D40380DFED338D5C31. Installed host integration and native UI remain unverified.

### Desktop project fallback over real transport — 27 December

A temporary registry and real refused loopback connection exercise the desktop controller and Hub client together. The stale snapshot includes only authorized roots, preserves recorded pause, redacts stored errors and leaves the database unchanged. A second loopback server returns readiness followed by HTTP 403; the desktop must reject the inventory without reading the local fallback. Both acceptance tests passed in 3.54 s. Ruff passed. Test SHA-256 E67CBEC757E9E0D7FBB557D3100E7D477997547FCB736E060776E3FF628300C7. Native interactive rendering remains unverified.

### Multi-project preprocessing lifecycle — 27 December

The cross-surface acceptance flow now registers a second project and checks both inventories through HTTP, MCP stdio and the desktop bridge. Pausing and unregistering the first project preserve the second project's state and indexed file. The isolated lifecycle passed 1/1 in 26.02 s, including watcher attachment, move, edit, deletion, refresh and cancellation. Ruff passed. Test SHA-256 E32D1B34C950E8B79495732A0A45D73B85D0458776D0F7328D5F77CAFB888670. This exercises the desktop bridge, the real temporary filesystem watcher and isolated services, not native interactive rendering or installed-service latency.

### Inventory summary validation — 27 December

The shared page validator now rejects supplied status counts that disagree with the returned project rows, including boolean, negative and missing-row status values. This prevents a malformed page from publishing misleading desktop or MCP totals. Sixteen focused cases passed in 13.99 s across summary validation, desktop paging and MCP inventory, including loopback HTTP. Ruff and scoped diff checks passed. This does not establish installed UI behavior.

### Basalt STQ3 local artifact reconciliation — 27 December

The current config.runtime.toml declares the STQ3 route. Its pack exists under C:/AI/models and has the pinned filename and size (28,511,192,485 bytes). The existing identity proof passes valid_basalt_artifact_proof's stat-only checks, including renderer receipts where applicable. Its pack and engine SHA-256 values and runtime version match the registered STQ3 references. No weight contents were rehashed and no model was loaded. The earlier missing-pack blocker is superseded for this configuration. Actual runtime selection, residency, resource admission and current-workload inference remain unverified. STQ4 was not substituted.

### Effective local model routing — 27 December

Using the source configuration loader with hardware probing and capability evidence disabled, config.toml plus its runtime overlay resolves code to MiniCPM5 Q4, review/reasoning/general to Basalt STQ3, context relevance to MiniCPM5 Q4 and preprocessing to Qwen3.5 4B Q4. ModelRouter.classify was exercised for each of those task types without dispatch. Benchmark candidates were the two configured foreground identities, with no retired Qwen2.5 3B. The explicit warm Basalt compact-card option is also configured; its residency and admission were not tested. These are source configuration results, not proof of the installed service's loaded configuration or inference.

### Desktop missing status summaries — 27 December

When a project page omits status counts, the desktop bridge now derives counts from explicit row statuses. Missing row statuses fail the inventory read instead of displaying invented zero totals. Four focused desktop paging tests passed in 0.57 s; Ruff and scoped diff checks passed. Native interactive rendering remains unverified.

### Live installed API through source desktop bridge — 27 December

Read-only loopback GET against installed port 11435 returned HTTP 200 in 0.36 s with 64 projects, a revision and no next page. The current source page validator accepted the response and its status counts matched the rows. The current desktop_project_pages bridge separately assembled 64 unique roots with matching counts in 0.355 s using a read-only loopback adapter. This tests the source bridge against the installed API. It does not establish that the installed desktop runs this source or that its visual UI succeeded. Source SHA-256: desktop_project_pages.py AA32F2357831454272BAAA22A70181822B873FD5E130FA98DDC600103D816254, preprocess_project_page.py 8B9059F9598B1957C04BD44F407DDC3D277865188F3DDE7145A65E4706F94158.

### Installed Projects window observation — 27 December

The installed 8.2.1 window exposed All projects and 64 loaded projects. The accessibility tree initially reported Request failed and status counts unavailable, then Projects: response received. A Windows Security permission dialog for an unrelated executable obscured the window in the captured screenshot. No security prompt was acted on. The current checkout was not installed, and native visual acceptance remains unverified.

### Offline Projects native presentation — 27 December

The native Projects workspace now labels the local registry snapshot as non-live and shows the recorded project state separately from current status. This addresses the dedicated workspace, which does not use the generic Projects summary renderer. A focused Rust unit test and an egui accessibility-tree test covering the offline workspace were added. The render fixture checks the non-live notice, recorded state, known checkpoint guidance, and absence of live progress. Offline cards now show guidance for allowlisted recorded error codes only. Unknown codes are suppressed. Rustfmt parsed the source and scoped diff checks passed. The two focused Rust tests passed on source SHA-256 C16FF9D75DF913DE312028EAF350F5E1A7C50525A5367B7E27CCC4E7D4197766. The build used one job and emitted eight warnings in other files. The accessibility-tree test exercises egui rendering with a fixture. Installed interactive native rendering remains unverified.

### Offline project registry streaming — 27 December

The desktop offline inventory now filters registrations as SQLite batches are read, avoiding a second full list of untrusted rows. One read snapshot remains open until filtering completes, with the existing three-second deadline and explicit close on early exit. The real refusal and authorization-denial tests plus the streaming/close regression passed 3/3 in 3.78 s. Ruff and scoped diff checks passed. Native rendering and installed service behavior remain unverified.

### Expired GPU fence diagnostics — 27 December

Read-only GPU reservation status now reports the recorded scheduler PID's observed liveness as alive, absent or unknown for expired internal fences. PID absence does not prove provider cleanup. The fence and operator-consent requirements remain unchanged. Fifteen scheduler status cases passed in 2.36 s and one minimal MCP contract case passed in 4.83 s. Ruff and scoped diff checks passed. Source SHA-256 98740B74E01AB5699D9EED8157D5691CDAE080219E6EDB17947B67AAD46ACC1C, status test AD43AAD837FEE08DC96822B9FD2B8979682E63E7F5804E86BFA9E23A8AE37C58, MCP test C2FB36832C8701B24E83148C818BD340E4E70BE66DFF1D13273E6142D2B96ABE. No live reservation was read or released for this check.

### Preprocessing recovery and cleanup fence — 27 December

A successful step could clear a newer cleanup error after reading the old checkpoint. Recovery now clears only the unchanged, unpaused checkpoint in one conditional SQL update. It preserves cleanup and unknown-outcome fences and unreadable checkpoint data. The condition also checks phase, inventory request generation and update time, so a newer request with the same error text remains intact. Both races were reproduced with temporary SQLite. Three focused current-candidate cases passed in 5.12 s, with Ruff and scoped diff checks passing. Source SHA-256 E3286DDE0FEFE87F1689F39A6EE2F888D654F153F0195C8BC4FE1CD350E0BA03, test SHA-256 4E72FD40D9A5D78AFB105049E21030543E61678387752C1EF16443E0EF8DBB36. Installed-service recovery remains unverified.

### All projects invalid registration counts — 27 December

The authorized snapshot now reports invalid rows in registered_count and invalid_count for unrestricted callers and changes its revision when that count changes. Scoped callers receive only authorized rows and no global invalid count or revision change. Minimal MCP responses preserve both counts, and the shared page validator rejects incomplete, negative or inconsistent counts. Both new regressions failed before their respective fixes. The focused MCP, privacy and authorization files passed 14/14 in 9.28 s, with Ruff and scoped diff checks passing. Source SHA-256 2338439666BFAEFF5D7517747475C713777B834CFE441CBFA8A21E99B6815769 (preprocess_project_page.py), 485B47D142D948D56C991C641013D4EFDCF3E7C85D7E9126799725ED0D5F189A (mcp_wire.py), test SHA-256 E7CD39FB27571DE7F9A72F70FDBFF83F5D6447931702EC9887F31D6DD0AC3891 (test_mcp_preprocess_projects.py). A temporary SQLite corruption case also passed through real loopback HTTP, the MCP handler and the desktop bridge, with scoped and unrestricted counts checked. The parity test passed 1/1 in 5.66 s. Test SHA-256 DD3D13541C6792E6D833F3AA2779B7F3BF8B438ECD4B991F01D2EA2214010E04. The actual MCP HTTP session also returned the invalid and registered counts after a temporary registry row was made malformed. The loopback transport test passed 1/1 in 7.88 s, with Ruff and scoped diff checks passing. Test SHA-256 8A7AC89D2CC53D9AFD6C3099625DCC44B1D4E0E38E536BA945181CC606704562. Native display of invalid registration details remains unverified.

### Support export reparse-point inventory — 27 December

Source and state inventories skip Windows reparse points and symlinks. Allowed source roots are checked before traversal, including installed-package enumeration. Source export checks the actual open handle path against the approved resolved path before both scanning and copying. Windows uses the handle's final path. Linux and macOS have handle-resolution paths, and unsupported platforms fail closed. Five focused cases passed in 2.49 s, including simulated inside/outside path swaps, private-key changes during copy, installed-package export and reparse inventory. Ruff and scoped diff checks passed. Source SHA-256 F8490A535CB1DC621343A0BCB1E13D48CC970D9A8876D16B43330C3A99514582, test SHA-256 6878F94F5DE40AD2814111BB95449198444C6C6D392ED068B5AB359C93B811CB77. Windows handle resolution ran on temporary files. Physical junction creation and Linux/macOS paths remain unverified. No installed service was changed.

### Incomplete document vectors — 27 December

A same-document embedding failure could preserve a partial vector publication
without identifying the incomplete index. The response now reports
`index_complete` using the recorded file identity, chunk count, contiguous
chunk numbers and embedding-space checks in the same SQLite snapshot.
Incomplete data remains intact and the response recommends retrying document
ingestion. The focused regression reproduced the missing signal before the
fix. Four focused cases passed in 2.69 s. Ruff and scoped diff checks passed.
Source SHA-256 `EE29D2DCDCEFC48D3F90148169B43FBFC661251920DD517379AA3E8215BE3384`,
test SHA-256 `A30477B8D52A66D5E30A81D9FDE3EEE9C0F1AF5FE0C93B32065910A48F4EFB04`.
This is isolated SQLite/source evidence, not installed runtime qualification.

### Ollama alias and chat loopback — 27 December

The isolated Hub HTTP business flow now uses a synthetic native Ollama origin with a differently named resident alias. Fresh tags, show, version and ps evidence accepts the matching digest and 4096 context, rejects a 2048 context and rejects a tag rebind during show. The chat returns a completed assistant response with usage and is dispatched once. The test passed 1/1 in 9.43 s and Ruff passed. This is a synthetic provider, not live model inference. Test SHA-256 50E13F2EBA4B6904B58C5DEB22D9E2C4BF5BE3D93BDCFDF161E522B8D9CDA6A7.

### Supervisor runtime health hysteresis — 27 December

Current supervisor source retains a live child during a transient `/health` failure, resets the runtime failure interval after recovery, and recycles after persistent failure exceeds grace. The focused supervisor file covers transient runtime recovery, slow successful startup, ready-but-transient startup failure, persistent startup failure, and persistent runtime failure with exactly one recycle. On current HEAD `e14bb7191b781557f68282f6906b8cdb597b62d6`, `python -B -m pytest -n 0 -q --tb=short tests/test_supervisor_interruptible_waits.py` passed 8/8 in 5.23 s. Source SHA-256 `25E0DAAB46C039ED6400FB52C7FB124A971E9A22D4FF30456EAE4680732D691B`, test SHA-256 `6E7EDB86EB22838468A81DAD5D0B772D0AF7586B692BD841AFA968C651137B3D`. This verifies the synthetic supervisor lifecycle, not installed-service recovery.

### Encrypted diagnostic-export sensitivity warning — 27 December

The completed diagnostics receipt renders a prominent warning that the encrypted archive can contain sensitive traces, paths, tasks, and memories. The focused egui regression checks the warning in normal and raw views, password reveal/copy, and removal from retained UI state when hidden. `cargo test --manifest-path desktop/Cargo.toml --offline --locked diagnostics_password_is_revealed_once_per_saved_receipt_including_raw_mode` passed 1/1 in 0.33 s after a 3.69 s build. Eight unrelated existing Rust warnings remain. Source SHA-256 `8ED3B94623EBFB76D7850E3BEECE8A1AEABA4F9CB02B0AEB4D2F5F15C556426C`, test SHA-256 `43E1780FE1C2F700175DD14F6A2515C4EAED784577103B4C651227DA127F5E11`. This is a headless egui render test; installed interactive presentation remains unverified.

### Native Ollama warm-state observation — 27 December

At 13:25 +01:00, Hub 8.2.1 reported Ollama online, no active model, no degraded state, and unknown VRAM telemetry. Native `ollama ps` returned no resident model; `ollama list` showed `minicpm5:15b-a2.5b-q4-k-m` available. This read-only observation confirms model availability but not a warm run, alias identity in live inference, or installed Hub end-to-end execution. No model was loaded or changed.

At 13:30 +01:00, native Ollama tags/show readback identified that tag as digest `e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`, 9,115,884,085 bytes, MiniCPM5 MoE 15.0B Q4_K_M, with architecture context length 524,288 and configured `num_ctx` 131,072. A second `ollama ps` remained empty. This strengthens resident-candidate metadata identity only; it does not prove a live Hub route, alias rebind, or inference execution.

At 13:34 +01:00, a separate `llama-server.exe` process was listening on loopback `127.0.0.1:12438` with the configured model-preset file, `--models-max 1`, and `--device CUDA0`. Its command line does not identify a loaded preset. No endpoint state was queried, so the active model/load state of this separate server remains unknown; empty `ollama ps` does not prove no native server or resident model exists.

A later single read-only `GET /v1/models` to that server returned five registered presets, all `state=unloaded`, including `hub-minicpm5-15b` at 131,072 context and `hub-qwen38-27b` at 65,536. No inference request was sent. The server process is alive but its exposed presets are unloaded in this observation; this still does not qualify a live Hub route or inference.

### Basalt model-hash lifecycle regression — 27 December

On HEAD `e14bb7191b781557f68282f6906b8cdb597b62d6`, `python -B -m pytest -n 0 -q --tb=short tests/unit/test_basalt_identity.py tests/unit/test_basalt_switch_identity.py tests/unit/test_basalt_change_identity.py` passed 14/14 in 1.77 s with no warnings. The isolated temporary-file cases verify hot-path receipt reuse without hashing model contents, role-switch reuse, one rehash after a changed artifact, and invalidation after same-size rewrite with restored mtime. `basalt_identity.py` SHA-256 `D883D5EEC0010CBD17014D06578E294850DFC23E80D4C945E364A2E1063C7B91`; `basalt_provider.py` `6146F47AF98E965B29733ACC536BEA381312B57CE587845BB4AE421B087063AB`; tests `test_basalt_identity.py` `7B490FE0F244877E95E71E22412D7961D8CFFAF7F1BEEE5928549B62E1CEFB81`, `test_basalt_switch_identity.py` `BF9EC287CB09CE09C68AED9CDA9DCC09696D89592E8E90EF8172B0011E4CBCB0`, and `test_basalt_change_identity.py` `3DE13D48E03F3E1A94B3B7B67F7D149EBEE88B8986FD9191E06B3C0A0A8D6D69`. This proves fixture-level hash cadence only; the 28.5 GB candidate was not rehashed or loaded.

### Retired benchmark alias fail-closed check — 27 December

On current HEAD `e14bb7191b781557f68282f6906b8cdb597b62d6`, `python -B -m pytest -n 0 -q --tb=short tests/test_http_retired_benchmark.py` passed 1/1 in 7.12 s. The isolated loopback HTTP request names `qwen2.5-coder:3b`, receives terminal 409, and asserts both runtime and scheduler mocks remain untouched. Source SHA-256: `model_retirement.py` `B6A2147751C2DDF2837F20D78694D3F79BD164E8B77B151D8AE512EFC5316DAD`, `benchmark.py` `CFDE279978F7C18FBEA5A8D6EE73E8F2ADE7F22E6E22DAC29FE666CD763E7852`; test SHA-256 `017C082A7C98844D122FD44E3B85148046BD0ED58FCB2A04A7CEC355AE164646`. This proves isolated rejection before dispatch, not the installed route or other explicit benchmark aliases.

The focused `tests/test_config_hardware.py::test_16gb_nvidia_profiles_bound_parallelism_and_keep_auto_retrieval` passed both high/max parameter cases in 0.32 s on the same HEAD. It asserts the 16 GB Nvidia profile overrides do not select retired Qwen2.5-Coder 3B/7B or Mimo 9B and keep bounded single-model parallelism. `hardware.py` SHA-256 `5BFB68AE8549DFB3D765CE5973309AF41393AAA9F6738A7BA22FB7CDBA87B831`; test SHA-256 `BC736FB32E08DE0D78BEC93548A30A53B26CA69592DD9EBDB7927B8256D39149`. This is profile fixture evidence, not effective installed configuration or provider execution.

Two additional isolated HTTP boundary cases passed 2/2 in 11.27 s: `test_http_proxy_rejects_retired_model_before_provider` rejects `/api/chat` and leaves the provider mock untouched; `test_retired_pull_over_http_never_contacts_provider` rejects `/api/models/manage` pull and leaves outbound `urlopen` untouched. Both return terminal, nonretryable retired-model errors before dispatch. `http_server.py` SHA-256 `D6E0DE63B0C7FC8583608A01B4B8ED9BE57E69CEA24534BC50F83FAA1F0AFDD5`; tests `test_http_retired_proxy.py` `DE3CB4B8CC1CB6ED0AC158BF06348C2DFDB1AC8345650DC5B996F0B3CFD11964` and `test_http_retired_pull.py` `68065C1EF551B7144015D6E711333CAF1570E66FF82F700EFFA88433E7D9CF9C`. All three benchmark/chat/pull checks are isolated routes; installed behavior remains unverified.

### Basalt STQ3 artifact identity readback — 27 December

At 13:33 +01:00, `config.runtime.toml` (SHA-256 `72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C`) still referenced the STQ3 pack and Basalt executable. Both files exist at their configured paths. Current path, byte-size and modification-time fields match `state/models/basalt/identities/qwen4-stq3-v011.json` for the 28,511,192,485-byte pack and 265,534,976-byte executable. The manifest records pack SHA-256 `14b16ffb561d76d23ea2adb5700294f5392e88f6ac3ac967667fb97207a6457b`, engine SHA-256 `f9607dbf2e8f905bdaba8405bfe109c1b00009e17519738dc77a17f850c22fb6`, and STQ average 3.0 bpw. No full model hash or load was run. This current metadata match supersedes earlier reports that the configured pack path was absent; runtime selection, warm execution, context qualification and actual device placement remain unverified.

### Static configured model routes — 27 December

Current root `config.toml` SHA-256 is `B35A5D3418F4A6BCDEB0B04889AFDCDBCBCA0125C7FA6D482E77F1C0F5C96975`; runtime overlay `config.runtime.toml` SHA-256 is `72EEB62F881794196D832875A528E9BF7F40F5C806C8721DBA2768841DCB417C`. The overlay declares MiniCPM5 Q4 for fast, background, draft and context relevance; Basalt STQ3 for heavy, general, reasoning and OpenCode; Qwen3.5 9B NVFP4 for vision; and Qwen3.5 4B Q4 for preprocessing. `docs/CONFIGURATION.md` documents that runtime overlay merges last. This is static local configuration evidence only; installed service config identity and successful role dispatch remain unverified. The llama-server presets were all unloaded in the read-only `/v1/models` observation, so configured role names do not prove execution.

### Projects pagination candidate — 27 December

Added headless egui coverage for next/previous navigation across 121 registered projects and opening the exact row on page two. `desktop/src/views/projects.rs` SHA-256 remains `42B07ABFC07A442499DC796B1CD95B8ABDC5C6893F10B5B245BBFF4DAA5196BD`. The focused command `cargo test --manifest-path desktop/Cargo.toml --offline --locked project_pagination_navigation_selects_exact_project_on_second_page` first failed on `e14bb7191b781557f68282f6906b8cdb597b62d6`; after checkout advanced, it was rerun on current HEAD `cde5eb976d61976c5a71af68c518ab08a07264a8` and failed 0/1 again. Both failures hit `projects.rs:3055`, `assert!(app.operations.is_empty())`, after selecting page-two project. Latest build took 23.46 s and emitted eight existing Rust warnings. This headless candidate remains failing; desktop path is owned by another task, so no fix applied. Native installed UI interaction remains unverified.

### MiniCPM runtime admission — 27 December

A current read-only local_ai_status response for installed Hub 8.2.1 reported online, degraded=false, no active model, GPU admission available, and nominal VRAM telemetry. A single bounded hardware_benchmark request for the already-known minicpm5:15b-a2.5b-q4-k-m tag (context_tokens=4096, max_tokens=64) terminated before dispatch with "model preparation admission rejected: vram_budget_after_unload"; inference_attempts=0, inference_attempts_status=observed_zero, and operation_not_started=true (request req_4c0f035670cf, job 6). No pull or direct Ollama bypass was attempted.

The separate read-only gpu_reservation_status response reports reservation_present=false, state=capacity_leased, and one blocking lease: owner auxiliary-share:embedding:ba7bcc1514f5401bb62fc8b4c07a75f0, generation 90719f5cabe5405fbacee7dcf4ecf43b, requested_bytes 937257296 (request req_5ad19d046972). No lease change was made. These observations show that green readiness did not guarantee model-preparation admission. The response did not identify this lease as the rejection cause, so causality remains unproven. Installed model execution and alias rebind remain unverified.

### Supervisor runtime-health hysteresis — 27 December

On the supervisor source/test candidate, `python -B -m pytest -n 0 -q --tb=short` with the five targeted cases in `tests/test_supervisor_interruptible_waits.py` passed 5/5 in 3.38 s. Cases cover transient post-ready health recovery without recycle, slow cold start without consuming runtime grace, startup failure recovery, persistent startup failure across startup grace, and one recycle after persistent runtime health failure. Source SHA-256: `src/local_ai_hub/supervisor.py` `25E0DAAB46C039ED6400FB52C7FB124A971E9A22D4FF30456EAE4680732D691B`; test SHA-256 `6E7EDB86EB22838468A81DAD5D0B772D0AF7586B692BD841AFA968C651137B3D`. The subsequent current HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d` changes only desktop task-count files; these supervisor/test blobs remain identical. Synthetic fake-child/fake-clock evidence only; installed supervisor recovery and production health hysteresis remain unverified.

### Agent OS projection watcher amortization — 27 December

On current HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`, the scoped task
page path calls `ensure_agent_state_projection_current`, whose Windows watcher
reuses a generation until a relevant file event, watcher failure, checkout
change, or periodic reconciliation expires the cache. Focused validation ran:

```text
python -B -m pytest -n 0 -q --tb=short tests/test_cold_task_reads.py tests/test_iocp_file_watcher.py -k "projection or lost_completion or malformed_notification"
20 passed, 11 deselected in 13.08s
```

The selected temporary-project coverage includes 256 canonical task records,
concurrent and repeated paged reads without additional identity walks during a
valid generation, edit-driven rescan, and fail-closed scans after watcher error
or rescan-required notification. IOCP tests cover zero-byte overflow,
failed completion, malformed batches, re-arm and later event delivery. Source
SHA-256: `repo_agent_state.py`
`7548F7E502A5556AAAD3A062E649728A73AD71BB34EDFF3E23AE7D341FCB1A23`,
`agent_task_core.py`
`BEFDEA772FCA5623E2B4D23F34E4F817B8BDDBABEBB3FB4B2030B3CD485CB50F`,
`iocp_file_watcher.py`
`7D36D00F3986895A38173F07F5BC1D9E4E64E7909DC58AA1148E7414AB9568A8`;
test SHA-256: `test_cold_task_reads.py`
`87ABB2FEE5BFE0719CF65866E97981717A5FADBEBE729E766F2591ADBC7F067`,
`test_iocp_file_watcher.py`
`00BF6DAB83D61D63B1FA09690A5915567551C868126F9997B4E9CAC2A00856E7`.
This verifies synthetic cache invalidation and warm paging on the current
source candidate. It does not measure large live-project tail latency or
installed-service behavior. Non-Windows fallback scans and periodic full
reconciliation remain intentional correctness fences.
### Native fallback boundary — 27 December

On current HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`, the caller
contract still requires explicit terminal, nonretryable Hub rejection before a
native fallback, except bounded authorized reads after read-only transport
failure. The focused offline-client and generated-instruction tests passed 2/2
in 2.58 s:

```text
python -B -m pytest -n 0 -q --tb=short tests/test_client_offline_native_read.py tests/test_fallback_policy_instructions.py
```

`test_client_offline_native_read.py` verifies an offline, no-autostart client
returns `request_not_sent=true`, `outcome_unknown=false`, `terminal=true`, and
`retryable=false`; its separate file read is performed directly by the test,
not dispatched by HubClient. The instruction test checks generated host policy
text. Source SHA-256 `client.py`
`2086D73C3792A8C7B9B27B8EF4FA42BC3DF298A5A1F9ADA0043C0461287ABDCE`; test
SHA-256 `test_client_offline_native_read.py`
`284D52F43BA623E9F491DEAAE58C1A0A97AB39C3DAF31EF94FF07DEC6518CE70`,
`test_fallback_policy_instructions.py`
`8D65E4C60258FCC8B5ED0A8651C6755FF4E0447975C9D916FF7D3F6255E78774`.
This verifies source signaling and generated policy only. The repository does
not execute the host's native fallback, so caller-visible selection, bounded
execution, and installed/native UI behavior remain unverified and open.
### Native Ollama metadata readback — 27 December 14:34 CET

Installed Hub 8.2.1 status returned HTTP 200: Ollama online, degraded=false,
active_model=null, GPU admission available, nominal VRAM telemetry (request
`req_23afb53d264c`). Direct read-only `ollama ps` returned no resident models.
`ollama show minicpm5:15b-a2.5b-q4-k-m` returned architecture
`minicpm5_moe`, 15.0B parameters, 524288 model context, 2048 embedding length,
Q4_K_M quantization, tools/thinking/completion capabilities and configured
`num_ctx=131072`. No model was loaded or inference sent. This is native CLI
metadata and residency evidence only; it does not verify Hub `/api/show` or
`/api/ps` response wiring, digest alias matching, placement reporting, or a
completed chat. The earlier preparation rejection remains unresolved and was
not retried.
### Installed Hub Ollama metadata endpoints — 27 December 14:38 CET

Read-only loopback calls to installed Hub 8.2.1 on `127.0.0.1:11435` returned
17 `/api/tags` entries, including the MiniCPM5 Q4 tag; that tag row omitted digest
and size. `/api/ps` returned zero resident models. `POST /api/show` for the
same tag returned full digest
`e39397b489201415d6161ce853674d83f30cb78fa39d3a461f387a9d3c04b026`,
`identity_available=true`, `capabilities_complete=false`, and text input/output
modalities. Native `ollama list` independently showed digest prefix
`e39397b48920` and size 9.1 GB. This confirms installed `/api/show` digest
readback agrees with native Ollama metadata while `/api/tags` omits those fields.
No model was loaded or chat sent. Different-alias resident matching, `/api/ps`
placement fields, and completed inference remain unverified. The dirty current
source candidate is not proven to be the installed service's source.
### Ollama resident alias identity regression — 27 December

On HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`, the current working-tree
`ollama.py` candidate passed 12 focused identity cases: two positive matching
alias/digest/context cases and ten stale-digest, show-rebind, optional-show
identity and context-mismatch cases. The tests verify fresh requested-model
digest reads before accepting another resident alias. Positive cases passed
2/2 in 0.85 s; negative/fence cases passed 10/10 in 0.78 s. Source and test
hashes were checked both before and after the runs and stayed identical:
`ollama.py` `D22181EA67226759830A7953E50CEDE6B14CCF2AB0760802BB34C68DE52A73DD`,
`test_ollama_execution_identity.py`
`CF4EEE29366586964F614FA79EFFADB7B7D42AA19318E453D244968B2EABF3AB`.
The source is dirty shared WIP; it was not edited here. This is current
working-tree fixture evidence, not proof the installed service loads this
source or that a live warm alias can be accepted. Installed `/api/ps` returned
no resident model, so live identity matching remains unverified.
### Ollama HTTP business flow on current source candidate — 27 December

On HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`,
`tests/acceptance/test_ollama_business_loopback.py` passed 2/2 in 11.74 s on
unchanged source/test hashes. Its synthetic native Ollama server is exercised
through loopback Hub HTTP: tags, ps, show, and chat; assertions cover resident
alias digest, exact 4096 context, 2048 mismatch rejection, completed assistant
message and usage counts, single chat dispatch, and a tag rebind that prevents
another chat. The second test covers reason-route fallback across the same
HTTP boundary. `ollama.py` SHA-256
`D22181EA67226759830A7953E50CEDE6B14CCF2AB0760802BB34C68DE52A73DD`;
test SHA-256 `B396A318DADA0198E772727108FAD58C8C3C2F1FFE8EEEFC84C7F02DDE327809`.
The source is shared dirty WIP and was not edited here. These are isolated
loopback business-contract tests with synthetic provider responses, not live
model inference. Installed Hub readbacks separately show zero resident models,
so actual warm-alias acceptance and completed chat remain open.
### Resident-model status disagreement — 27 December

A read-only installed `/api/status` response reported
`loaded_models=["gemma4:12b-it-q4_K_M"]`, inventory available and not partial,
with backend `ollama`, context 8192, but `placement_observed=false` and
`placement_source=unknown`; scheduler `active_model` remained null. The response
also reports Hub PID 71232 and Ollama PID 52736. A subsequent direct native
`ollama ps` and Hub `/api/ps` read both returned zero models. The projected
status output omitted `snapshot_cached`; healthy MCP responses hide cached/age flags
unless detailed diagnostics are enabled. Live model-list freshness remains unknown. Current source
reuses status snapshots while age is under 2.0 seconds; dependency reads are cached (`app_status.py` SHA-256
`77324583536532A529D39F5CE04E85E4EC9399101639E33306327EC11ACDC063`;
`resident_model_projection.py` SHA-256
`ED8BFC16884BA2E93EA38B61A2A7F140DD1C025FE19D645697CE77D1FDC00F12`). Do not
treat the status-only Gemma row as current residency or placement proof. The
status-versus-ps disagreement remains open.

Source path on HEAD `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`: `app_status.py` (SHA-256 `77324583536532A529D39F5CE04E85E4EC9399101639E33306327EC11ACDC063`) reuses a full status snapshot while age is under 2.0 seconds. `resident_model_projection.py` (SHA-256 `ED8BFC16884BA2E93EA38B61A2A7F140DD1C025FE19D645697CE77D1FDC00F12`) calls `runtime.loaded_model_inventory`; `/api/ps` routes through `ps_response`, which calls the same inventory with `force_refresh=True` (`http_ollama_compat.py` SHA-256 `CFABC6EDB6279998D84CC21AE5CB525E0A242CDA6318C8F44497814F9CE74A72`). Time-separated reads can therefore straddle a resident-model change, but this source trace does not identify which read was cached or prove the live cause. No fresh live status was requested. Focused status metadata checks passed 3/3 (MCP candidate test SHA-256 197A9826D7218EA47C0391A5E1C411FA91949086FADD2B68764813DB0270443F). No model, service, or lease was
changed.

### Cross-surface preprocessing lifecycle — 27 December 14:24 UTC

On current master candidate `c6b4c32ccdceb6df2259af4c792c7f36ea07cb3d`, `python -B -m pytest -n 0 -q --tb=short tests/acceptance/test_preprocess_cross_surface_lifecycle.py::test_project_lifecycle_agrees_across_http_mcp_and_desktop` passed 1/1 in 31.30 s. The test exercised a temporary project through loopback HTTP, MCP stdio, and the desktop bridge subprocess across register, pause/resume, indexing, move-out/recreate, refresh, cancel, and unregister; it checked matching projections and SQLite cleanup. It did not exercise native GUI rendering, OS watcher delivery, installed-service lifecycle, or production latency, so those acceptance gates remain open.

Candidate SHA-256: test `F8A4A44931A87D4E004FD4C1B3F006435DFB0968192E8D8DAFC6816A1AE40B92`; `preprocess.py` `DEB8EBBC98FE367A95DE61153382459AC486429DEAFE10293A15371A21DE0007`; `preprocess_registry.py` `6C5D8A1F05AB49F1C6CD3C2C605440D0AEC12FDDC087C2CA7177C57971AA44C4`; `preprocess_status.py` `92849BBCB4EDC5AA363DF9D9671DA5F33D65F1580210BEC42154281D76253FA1`; `mcp_tools_repo.py` `0B945298B121D7A46E0A3308FFF5B53E6C062ACFE97AC37B41960CFBDFC402B7`; `repo_tools.py` `CB04AB53C061899BCF459C573419E9FC89DBB40369EA06016FF156B4717D72D6`.

### Shared project inventory parity — 27 December 14:26 UTC

On master candidate `e8897fa81de74e14834477740263091817ccec91`, `python -B -m pytest -n 0 -q --tb=short tests/test_desktop_mcp_projects_parity.py::test_desktop_http_and_mcp_share_authorized_inventory` passed 1/1 in 3.33 s. The synthetic temporary service exercised real loopback HTTP pagination, public MCP `preprocess_status` pages and the Python desktop bridge. It asserted matching inventory revisions and ordered roots across page-one/page-two reads, excluded a private root, then verified invalid registration counts after changing the temporary security scope. This is backend/MCP/bridge evidence only; native rendering, installed-service behavior and live inventory freshness remain unverified.

Candidate SHA-256: `test_desktop_mcp_projects_parity.py` `DD3D13541C6792E6D833F3AA2779B7F3BF8B438ECD4B991F01D2EA2214010E04`; `tools/desktop.py` `C12DD9A1518EABADD3B0285BB3FD95645517A5F6578CD751D50636E12FB9AF25`; `tools/desktop_project_pages.py` `1EFFC0EA14469C4A881B20C990CA2686F8EAD99C40231C19E0C7504974A1F059`; `preprocess_project_page.py` `2338439666BFAEFF5D7517747475C713777B834CFE441CBFA8A21E99B6815769`; `mcp_tools_repo.py` `0B945298B121D7A46E0A3308FFF5B53E6C062ACFE97AC37B41960CFBDFC402B7`.

### IOCP lost-completion fail-closed regression — 27 December 14:33 UTC

On master candidate `e8897fa81de74e14834477740263091817ccec91`, the targeted watcher regressions passed 4/4 in 0.45 s: `test_iocp_watcher_lost_completion_invalidates_root_rearms_and_delivers_later_event` (three synthetic completion cases: zero-byte success, failed completion, and malformed bytes) plus `test_iocp_watcher_unexpected_worker_exit_publishes_fail_closed_event`. Current source publishes `rescan_required` for a successful zero-byte completion, `watcher_error` for failed completion, and rearms before reporting recovery; the tests assert invalidation, rearm, and delivery of a later event. This uses a mocked Win32 completion port; it does not force a real kernel overflow or prove production watcher recovery.

Candidate SHA-256: `iocp_file_watcher.py` `7D36D00F3986895A38173F07F5BC1D9E4E64E7909DC58AA1148E7414AB9568A8`; `test_iocp_file_watcher.py` `00BF6DAB83D61D63B1FA09690A5915567551C868126F9997B4E9CAC2A00856E7`.

### Native Projects fallback with a refused listener — 27 December 14:34 UTC

On master candidate `e8897fa81de74e14834477740263091817ccec91`, `python -B -m pytest -n 0 -q --tb=short tests/test_native_fallback_loopback.py::test_desktop_projects_real_refused_listener_uses_scoped_registry` passed 1/1 in 3.17 s. It used a reserved non-listening loopback port and temporary SQLite registry; the desktop read marked the snapshot stale, reported `local_registry_hub_unavailable`, returned the authorized paused project as unavailable, and excluded the unauthorized root. The first run failed because the fixture omitted `registered_at`; current schema requires `registered_at REAL NOT NULL`. Only the test fixture was corrected to match the current schema; production fallback code was not changed. This proves an isolated Python bridge fallback with synthetic local state, not the installed native UI or a real service outage.

Candidate SHA-256: `test_native_fallback_loopback.py` `C0E0C6947CD3DA26D5AAC03E0931CD5ADC5B9C1ABD683FF0D3DEB88E6630E272`; `tools/desktop.py` `C12DD9A1518EABADD3B0285BB3FD95645517A5F6578CD751D50636E12FB9AF25`; `tools/desktop_offline_projects.py` `7F8E33C92BAA8CAB21BEC651D8D48CEB3FC5E2804E46E13593351C44D54AB3F5`; `tools/desktop_dispatch_coordination.py` `571829CB8EB31888AC20A2EBE74DABF5BAC5C2AC58209BF5D883D2FC6B2E7A1B`; `preprocess_storage.py` `14F5D70071D9D8EC266BF7801984CFCBF72D6AAA8A3C55991640F71A3ABB0F43`; `registered_project_snapshot.py` `E7351E6EB9BEFF7C564677B45850A2D8DBED4044A05ED39DF84ED403D3D40AF6`.

### Installed Hub readiness read — 27 December 14:38 UTC

One read-only `local_ai_status(detail="brief")` returned request `req_12f4cdac6fcb`, HTTP 200, Hub version 8.2.1, Hub and Ollama online, `active_model=null`, `degraded=false`, GPU admission available, and nominal non-stale VRAM telemetry. No model operation or service mutation was performed. This does not identify a resident model or validate the alias route; live `/api/ps` reconciliation and completed alias chat remain unverified.

### Warm scoped Agent OS list projection — 27 December 14:38 UTC

On master HEAD `e8897fa81de74e14834477740263091817ccec91`, `python -B -m pytest -n 0 -q --tb=short tests/test_cold_task_reads.py::test_scoped_task_pages_reuse_warm_projection_generation` passed 1/1 in 12.25 s. The fixture created 256 canonical task records. After the first generation scan, second-page, concurrent-page and 32 further scoped list reads added no `_projection_file_identity` calls. A direct manifest edit with a synthetic watcher notification caused a new scan; a synthetic `watcher_error` also forced an uncached scan. Source uses a 10 s maximum cache age for periodic reconciliation if notifications are silently lost. This verifies warm-generation reuse and fail-closed invalidation in a unit fixture, not production latency or actual OS notification delivery.

### Live Windows IOCP manifest invalidation (current candidate)

At master HEAD `591eece2f42b5fa73576ca5f4a1d5e6b2098172e`, the focused Windows test `python -B -m pytest -n 0 -q --tb=short tests/test_cold_task_reads.py::test_scoped_task_pages_invalidate_from_live_iocp_watcher` passed (1 passed in 1.59s). The isolated test uses a real IOCP watcher and temporary Agent OS project manifest: it edits the manifest, waits for the watcher callback, and verifies that the scoped task page revalidates the projection identity. `src/local_ai_hub/repo_agent_state.py` SHA-256 `7548F7E502A5556AAAD3A062E649728A73AD71BB34EDFF3E23AE7D341FCB1A23`; `tests/test_cold_task_reads.py` SHA-256 `87ABB2FEE5BFE0719CF65866E97981717A5FADBEBBE729E766F2591ADBC7F067`. This demonstrates actual OS notification delivery in an isolated Windows fixture, not installed-service behavior, production latency, or exhaustive overflow recovery under kernel load.

Candidate SHA-256: `repo_agent_state.py` `7548F7E502A5556AAAD3A062E649728A73AD71BB34EDFF3E23AE7D341FCB1A23`; `agent_task_core.py` `BEFDEA772FCA5623E2B4D23F34E4F817B8BDDBABEBB3FB4B2030B3CD485CB50F`; `test_cold_task_reads.py` `87ABB2FEE5BFE0719CF65866E97981717A5FADBEBBE729E766F2591ADBC7F067`.

### Remove implicit retired preprocessing quantizer defaults — 27 December

`tools/model_training/quantize_nvfp4.py` no longer selects `qwen2.5-coder-prep:3b-nvfp4` or its legacy output path implicitly. Both `--model` and `--output` are now required; `--source` was already required. At master HEAD `591eece2f42b5fa73576ca5f4a1d5e6b2098172e`, invoking `python -B tools/model_training/quantize_nvfp4.py --source C:\\does-not-exist` exited 2 with argparse requiring `--model` and `--output`; `--help` exited 0 and showed both as required; scoped `git diff --check` exited 0. Candidate file SHA-256 `AB8B11AAB1864461F7023391646266158E3FE4EF96648A38F9414AA79BB4B710`. This blocks accidental CLI defaults only: explicit invocations remain possible, and this parser check does not produce or qualify any model weights. The existing host-retirement contract was also rechecked at the same HEAD: `python -B -m pytest -n 0 -q --tb=short tests/unit/test_retired_model_preparation.py tests/unit/test_retired_model_pull.py` passed 17/17 in 1.80 s. It covers retired benchmark identity, preparation and inference rejection, proxy/internal/llama.cpp dispatch rejection, and proves the retired Ollama pull never reaches the provider. Source SHA-256 `model_retirement.py` `B6A2147751C2DDF2837F20D78694D3F79BD164E8B77B151D8AE512EFC5316DAD`; test SHA-256 `test_retired_model_preparation.py` `F0E0F16B38600503E104896518E8FA796687CC31B5605D367CAF208F5FBA4019`; `test_retired_model_pull.py` `4956D4B81B38E0622246F7AAFEA729CC2B6365FD4A1BB769092FD36EAA4F13DB`. These are host-policy unit tests, not proof of installed configuration or live inference.

### Retired model selector sweep — 27 December

At master HEAD `591eece2f42b5fa73576ca5f4a1d5e6b2098172e`, a bounded exact-literal sweep for `qwen2.5-coder:3b` and `qwen2.5-coder-prep:3b-nvfp4` excluded `docs/**`, `tests/**`, build outputs and dependencies. Among current source/config hits, `defaults.toml` and `src/local_ai_hub/defaults.toml` contain VRAM-estimate metadata; `src/local_ai_hub/prompt_contracts.py` contains advisory capability metadata. The quantizer's retired custom prep default is gone. Other hits were a plan invariant, historical `VALIDATION.md` observations and a desktop model-library test fixture; they are not active route selectors. Candidate SHA-256: both defaults files `8058D2A4BF80D168A80F6CAB74EA9EEC826B9C493AA6682D23BAF4967F8769B7`; `prompt_contracts.py` `5926868C9F08D15782E2223CC00AA42DAA1EFB2BC597D0EB51F58D45D57E0865`; `quantize_nvfp4.py` `AB8B11AAB1864461F7023391646266158E3FE4EF96648A38F9414AA79BB4B710`. This source search does not cover ignored per-user runtime config or prove installed-service identity/current model residency.

### All projects current-candidate parity — 27 December

On master HEAD `b02df366454cc2f6e72479cb78db8189c62d5bc9`, `python -B -m pytest -n 0 -q --tb=short tests/test_desktop_mcp_projects_parity.py::test_desktop_http_and_mcp_share_authorized_inventory` passed 1/1 in 6.13 s. This temporary-server fixture verifies matching authorized project roots and revision across HTTP, public MCP and the Python desktop bridge, excludes the private root, and rejects an invalid count after a security-scope change. Test SHA-256 `DD3D13541C6792E6D833F3AA2779B7F3BF8B438ECD4B991F01D2EA2214010E04`. During the run HEAD advanced from `591eece2`; the only intervening commit changed `tests/test_status_snapshot_quality.py`, confirmed by bounded Hub `git_diff`, so the parity test and its source slice were unchanged. This is API/bridge acceptance evidence, not native desktop rendering, page-two UI interaction, or installed-service proof.

### Preprocessing lifecycle current-candidate parity — 27 December

On master HEAD `b02df366454cc2f6e72479cb78db8189c62d5bc9`, `python -B -m pytest -n 0 -q --tb=short tests/acceptance/test_preprocess_cross_surface_lifecycle.py::test_project_lifecycle_agrees_across_http_mcp_and_desktop` passed 1/1 in 40.74 s. The isolated temporary project flow exercises register, pause, resume, index, move out and recreate, refresh, cancel, and unregister through HTTP, MCP stdio, and the desktop bridge. Test SHA-256 `F8A4A44931A87D4E004FD4C1B3F006435DFB0968192E8D8DAFC6816A1AE40B92`; test path clean at run time. This proves cross-surface synthetic lifecycle behavior, not native UI interaction, OS watcher behavior, installed-service operation, or production timing.

### Installed Hub package and active route readback — 27 December

Read-only `local_ai_status` request `req_eba1d93d02e0` returned HTTP 200, Hub 8.2.1, Hub/Ollama online, `active_model=null`, `degraded=false`, and GPU admission available; VRAM telemetry was unavailable/stale with `sample_pending`. Process inspection found the service entry running from `C:/Users/Adam/.local-ai-hub/tools/service_entry.py` under the checkout `.venv` with `--config-from-root`. `tools/service_entry.py` SHA-256 `11799487D3B6FF2AC34B4D5B0CBDEC69E04472361091BC34287893F0DB7C7EA1` resolves non-editable installs to that venv's site-packages. Its `direct_url.json` names `artifacts/build/index-recovery-runtime/local_ai_hub-8.2.1-py3-none-any.whl`, SHA-256 `BD53C8A647A2B50E0BEC1CD452AF606780E2FFE05BF5C6A867A2114EF60FC522`; the corresponding installed `supervisor.py` exists. Installed package files differ from checkout source: `model_retirement.py` SHA `4A238A225BD9A362C79B771C0FA4B145B1D3B2F2B3D4A91452A9DEA38C43897F`, `http_admin.py` `14BC381B04A4BE5EB1930BA378368A90FED7294E189AF6EB41232866B0B84B6E`, and `http_routes_post.py` `2D9F0891BC3180C99046CF804E450247DAF642F027865B0AF9D97F01E69DAFDE`.

The process uses root `config.toml` via `--config-from-root`. A bounded TOML read found no `qwen2.5-coder:3b` role; the preprocessing route is `qwen3.5:4b-q4_K_M`, with configured foreground roles on MiniCPM/Qwen3.8. The exact installed `site-packages/local_ai_hub/model_retirement.py` was loaded in a separate lightweight Python process with `COMPUTERNAME=AdamPC`; it marked the retired model retired, rejected `/api/chat` before request dispatch, and rejected benchmark dispatch. No service request, model load, pull, install, or restart was made. This confirms service-entry/package/config resolution and the on-disk installed guard, not the in-memory module bytes or live inference; native UI remains unverified.

### Current resident-model readback — 27 December 15:14 UTC

Read-only Hub status request `req_129ab636b82a` returned HTTP 200, version 8.2.1, online, `active_model=null`, `degraded=false`, and fresh nominal VRAM telemetry. Native `ollama ps` immediately returned its header with zero resident rows. No model was loaded or pulled. This confirms no warm Ollama resident at this observation; it does not validate alias inference or resident digest/context, and does not resolve native UI behavior.
