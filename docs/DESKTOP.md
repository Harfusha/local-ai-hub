# Native Local AI Hub desktop

The Rust/egui desktop is a separate local operator application. The Hub continues to provide the existing Python service, HTTP and MCP APIs. Closing the desktop does not stop the Hub; use explicit Start, Stop or Restart controls. Reads never start the Hub implicitly.

## Build and launch

Install stable Rust and the platform OpenGL development/runtime libraries. On Ubuntu 22.04 CI installs libgl1-mesa-dev, libxkbcommon-dev, libxkbcommon-x11-0, libxkbcommon-x11-dev, libwayland-dev, libx11-dev, libxi-dev, libxcursor-dev and libxrandr-dev. Linux X11 installations also require the XKB X11 runtime (`libxkbcommon-x11-0` on Debian/Ubuntu) and working OpenGL/EGL drivers. Windows and macOS use the native platform renderer.

```sh
cargo build --manifest-path desktop/Cargo.toml --release
python tools/hubctl.py desktop
```

Hub control surface is native desktop, CLI and MCP. A stopped Hub can be started from the desktop. Configure the existing Hub installation and Python executable in the app if automatic discovery is unsuitable.

## Portable build

The Native desktop CI workflow produces platform-specific binary artifacts and a portable ZIP with a SHA-256 manifest. Verify the archive and install the binary with `tools/install_desktop.py` using its documented required arguments (`python tools/install_desktop.py --help`). Installation changes only the desktop executable; the existing service remains separate. These are unsigned portable builds, not OS-native signed installers.

## Operation and privacy

Select a repository for scoped operations. Refresh views explicitly; focus-only health probes and optional bounded event follow avoid resident polling. Mutations use named, validated operations and confirmation. Detailed traces may contain locally stored sensitive material; the default trace presentation redacts credential-shaped fields and explicit raw display can expose the original record. Never share raw diagnostic output inadvertently.

## Release status

Release acceptance requires full feature coverage, supported-platform CI, installed runtime checks and required repository protections. Passing builds alone do not establish behavioral acceptance.

## Verified execution

Tasks → Create task requires each acceptance criterion on its own line with an explicit `source_review:`, `test:`, or `benchmark:` evidence type. Session-scoped tasks also require a session ID and bind it to task context. Tasks → Work Center shows the canonical verification projection for a scoped Agent OS task, pages the full obligation hierarchy and newest-first receipt history separately, opens that task's event history in Activity, and runs its independent critic review. Receipt history classifies current verified, stale or failed receipts and marks older evidence superseded. Required critic review blocks completion until current reviewer identity and task binding are verified. Tasks → Plan execution retrieves the bounded plan-level execution validation. Completion remains gated by Agent OS. See [Verified execution](VERIFIED_EXECUTION.md).
