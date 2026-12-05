# Native desktop recovery and UX design

## Intent

Make the Windows desktop launch against the intended Hub installation and keep its primary work readable when many repositories and views exist. Preserve the native desktop and every current capability.

## Evidence and requirements

- The observed instance failed on every page with `Hub installation: The system cannot find the file specified (os error 2)` while the HTTP Hub was healthy. An instance with `LOCAL_AI_HUB_ROOT` and the Hub virtualenv Python worked.
- Source confirms `Install::from_env` falls back to `current_dir`, and `Install::call` canonicalizes that root before invoking the adapter. A missing working directory therefore produces the observed error.
- The isolated current-master window reproduces the failure and repeats the same technical text in the page banner and footer.
- The user reports that Work repeats navigation across a long list of 27 views; Projects favors duplicate and missing worktrees over primary roots and has low-contrast progress; Home repeats raw endpoint names and paginates a small project set.

## Approaches

1. Change error text only. Small, but leaves launch dependent on the process working directory.
2. Resolve a trusted root from explicit configuration or executable ancestry, remove the unsafe working-directory fallback, then provide one recovery path and focused navigation/data summaries. This addresses the failure source while preserving the native adapter. **Chosen.**
3. Rebuild screens around a web dashboard. Adds a second product surface and does not fix native launch or the reported confusion.

## Design

- Resolve the Hub root from `LOCAL_AI_HUB_ROOT`, then from known executable-relative install markers. Keep the macOS bundle-owner path. Do not silently treat an arbitrary current directory as a Hub.
- Keep an explicit, user-chosen Hub root configurable in desktop settings. Invalid explicit roots fail closed; they must not fall through to a different installation.
- Show one concise `Hub installation not found` recovery card with `Choose Hub folder` and `Retry`; place OS/path details under a disclosure. Do not repeat the same failure in the footer.
- Keep Home, Projects and the common Work destinations in primary navigation. Put infrequent advanced destinations under a searchable `More` group, retaining keyboard search, deep links, accessibility names and every existing destination.
- Group project worktrees under their canonical repository, surface missing folders in a filterable section, and show readable progress with adequate contrast. Keep exact filesystem paths in row details.
- Make Home distinguish canonical projects from worktrees, prioritize actionable activity, avoid repeating raw endpoint names in summaries, and keep unavailable values explicit. Use a loading state only while data is actually loading; an offline or missing installation stays an error state.

## Constraints and non-goals

- Preserve every desktop feature and the current adapter contract. Do not modify the runtime backend, active installation, model state, installer, or live Hub data.
- Do not hide unknown or failed data as an empty result or fabricate project totals.
- Validate with targeted Rust tests and a native Windows run pointed at a deliberately nonexistent Hub root. Live Hub acceptance remains a separate owner-controlled check.

## Acceptance

- Root selection is deterministic and testable; arbitrary working directories cannot select a Hub.
- A missing/invalid Hub is recoverable from the desktop and its error appears once.
- The Work navigation, project grouping, Home hierarchy and text are verified in the Windows desktop at its normal window size.
- Existing routes remain searchable and keyboard/accessibility navigation remains intact.
- Focused Rust tests, `cargo fmt --check`, and `cargo clippy --all-targets --locked -- -D warnings` pass on the exact candidate.
