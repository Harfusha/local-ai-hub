# Native Desktop EN/CZ Localization Plan

**Goal:** Provide a usable English-first desktop UI with a persistent Czech option while keeping routes, identifiers, user content, and backend values unchanged.

**Architecture:** Store `en` or `cs` with the existing eframe settings. Use one shared lookup helper and small screen-scoped catalogs under `desktop/src/views/i18n/`; missing keys fall back to English. Translate UI copy at render time and keep canonical view names and raw data as stable values.

**Tech Stack:** Rust, eframe/egui, existing eframe storage, static catalogs, Rust unit/UI tests.

**Acceptance:** English is the default, Czech selection persists, all interactive labels and explanatory UI copy in every view are translated, technical/user data are not altered, and both locales render without unnamed controls or layout regressions.

## Work items

- [x] Add persistent locale state, Settings control, shared catalog lookup, and fallback tests.
- [x] Translate navigation, Home, Projects, Tasks, operational screens, and the Home summary with screen-scoped catalogs.
- [x] Translate model, evaluation, trace, log, diagnostic, archive, and transfer screens with screen-scoped catalogs.
- [x] Verify all native view destinations and controls in both locales at compact and wide widths.
- [x] Run Rust formatting, full desktop tests, and Clippy.
- [ ] Verify the rebuilt app in a native window after the existing desktop process releases the locked executable.

## Review risks

- Backend identifiers, model names, project paths, task/request IDs, and user-authored text must remain byte-for-byte unchanged.
- Missing catalog entries must remain readable English rather than blank text or untranslated dynamic values.
- Longer Czech copy must wrap inside compact windows and keep every control accessible.
- Persisted unknown locale values must fall back safely to English.

## Execution boundary

Work is local to the existing master checkout. Shared Hub/MCP, the live installation, runtime state, and runtime migration are excluded. The Hub plan interface is unavailable under the active ownership boundary; this Markdown plan is only a contributor-facing implementation breakdown, not a Hub task record or verification receipt.

**Local verification (2026-12-04):** `cargo fmt --manifest-path desktop/Cargo.toml --check` passed; `cargo test --locked --offline --manifest-path desktop/Cargo.toml` passed (624 passed, 1 ignored); `cargo clippy --all-targets --locked --offline --manifest-path desktop/Cargo.toml -- -D warnings` passed. A native-window check remains blocked because existing desktop PID 28608 owns the build executable; that process was not stopped. Live Hub, GPU, model, and Laya scenarios were not run under the active ownership restriction.
