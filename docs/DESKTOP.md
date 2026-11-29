# Native Local AI Hub desktop

The Rust/egui desktop is a separate local operator application. The Hub continues to provide the existing Python service, HTTP and MCP APIs. Closing the desktop does not stop the Hub; use explicit Start, Stop or Restart controls. Reads never start the Hub implicitly.

## Build and launch

Install stable Rust and the platform OpenGL development/runtime libraries. On Ubuntu 22.04 CI installs libgl1-mesa-dev, libxkbcommon-dev, libxkbcommon-x11-0, libxkbcommon-x11-dev, libwayland-dev, libx11-dev, libxi-dev, libxcursor-dev and libxrandr-dev. Linux X11 installations also require the XKB X11 runtime (`libxkbcommon-x11-0` on Debian/Ubuntu) and working OpenGL/EGL drivers. Windows and macOS use the native platform renderer.

```sh
cargo build --manifest-path desktop/Cargo.toml --release --locked
python tools/hubctl.py desktop
```

Only the `desktop` CLI command launches this application. There is no web fallback. A stopped Hub can be started from the desktop. Configure the existing Hub installation and Python executable in the app if automatic discovery is unsuitable.

## Portable build

The Native desktop CI workflow builds locked Rust dependencies and produces portable ZIPs for Linux x64, Windows x64, macOS Intel and macOS Apple Silicon. Stable tagged releases require Windows Authenticode signing and a Developer ID-signed, notarized macOS app bundle; missing signing or notarization credentials fail the tag workflow. Configure these repository secrets: `WINDOWS_SIGNING_CERTIFICATE_PFX` (base64 PFX) and `WINDOWS_SIGNING_CERTIFICATE_PASSWORD`; `APPLE_SIGNING_CERTIFICATE_P12` (base64 PKCS#12), `APPLE_SIGNING_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, and `APPLE_TEAM_ID`. Those builds emit signer/notarization receipts bound to the exact release binaries. Linux remains checksum-verified and is not described as code-signed. Pull request and untagged CI artifacts are unsigned and cannot pass the release gate. Verify the archive and install it with `tools/install_desktop.py` using its documented required arguments (`python tools/install_desktop.py --help`). The installer uses version-specific binary paths and creates a per-user Windows Start Menu shortcut, Linux application entry, or macOS application bundle. Official macOS release installs use the verified notarized app archive. The service lifecycle remains separate. Uninstall removes only launcher entries owned by the same Hub installation. If an existing installation has the retired unversioned executable, update writes an atomic `pending` migration marker before removal and a `complete` marker after; rerunning update resumes pending cleanup or completion. A clean install writes no migration marker. Incomplete migration returns an installation error and stays visible in the update report, even though the versioned binary may already be installed; the Hub update remains independent. No launch fallback uses the retired path. For headless installs use `tools/setup.py --skip-desktop`; the `.desktop-disabled` marker prevents subsequent automatic downloads. To opt back in, remove this marker from the trusted installation and install the verified release asset manually. The previous versioned desktop process is not overwritten while running. A failed desktop download does not invalidate a successful independent service update; consult the desktop result in the update report.

## Operation and privacy

Select a repository for scoped operations. Settings → Operator tools exposes a typed CLI operation catalog for knowledge, handoffs, client setup, generation, inventory and maintenance. Reads are bounded and do not implicitly start the Hub. Settings → Instruction compression stages candidates without changing sources, then reviews an exact manifest and shows the source and candidate before use. Apply and restore require a matching manifest digest, repository/staging scope, and explicit confirmation; they do not rerun inference. Direct compression `--apply` was removed. Trace detail supports event cursors, metrics, content pages and server-redacted export. Refresh views explicitly; the focused 30-second cycle performs a lightweight health probe on other views and adds a bounded in-session telemetry sample on Overview. Activity combines live service status and cursor events; optional one-second follow pauses when unfocused. Mutations use named, validated operations and confirmation. Detailed traces may contain locally stored sensitive material; the default trace presentation redacts credential-shaped fields and explicit raw display can expose the original record. Never share raw diagnostic output inadvertently.

Models & search → Model configuration shows allowlisted values from the redacted Hub configuration: configured role defaults, provider/fallback preferences, and execution-profile settings. Hardware overlays may change the active route; installed and resident inventories and live runtime profiles are separate views.

Overview shows Hub health, active and queued work, and available request metrics. Its **Hardware** and **GPU** tabs show detected CPU/RAM/GPU/NPU inventories and live readings when the platform provider reports them. RAM use is estimated from the sampled available-memory value. Unsupported sensors, stale readings, and inventory-only devices are identified instead of treated as zero or live measurements.

Instruction Compression uses the configured staging directory by default. An optional override is applied consistently to staging, review, apply, and restore; staging may create it beneath an existing non-link parent, while manifest operations require an existing non-link directory. The selected path is included in confirmations.

Settings → **Settings** edits the hardware profile and the supported preprocessing, code-intelligence and Hub feature switches with typed controls. The view reports each available default, effective value and source without exposing host paths or secrets. Save writes only changed fields; reset removes runtime overrides. Save, telemetry changes and reset are bound to the loaded runtime-override revision and require a reload after a concurrent edit. Restart-required results are shown explicitly. Telemetry mode is a separate control because it can change sensitive-content retention.

## Release status

The current PR is a draft. See [parity and evidence](DESKTOP_PARITY.md) for gaps and verification requirements. Passing builds do not establish complete behavioral parity.

The native desktop bridge CI also exercises a real loopback Hub HTTP server in an isolated temporary installation, with local model startup disabled. The test runs the actual one-shot JSON bridge subprocess and checks scoped statistics, reset isolation, and offline behavior after shutting down the server. It does not claim to test graphical interaction or managed service startup.
