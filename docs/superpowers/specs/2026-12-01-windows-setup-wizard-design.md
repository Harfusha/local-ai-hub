# Windows setup wizard

Ship a signed Windows x64 setup executable for a specific Local AI Hub release. The wizard prepares missing Git and Python after the user starts preparation, then checks out the pinned release and calls the existing setup. Use the same hardware detection, profile overlays, model routes, setup preferences, install transaction and report as the CLI.

The wizard covers installation and state paths, loopback port, optional TOML import, automatic or manual hardware profile, service and desktop, tooling, inference backend and downloads, and each supported agent and integration option. Keep advanced settings accessible through the normal Hub configuration. Detect existing installs and preserve unedited settings. A review step lists the effective selection before applying it.

Installation shows live progress and the actual setup outcome. A repeat attempt uses the existing non-destructive setup path. Verify a fresh report and service readiness independently where selected. Leave destructive reinstall to the established recovery workflow.
