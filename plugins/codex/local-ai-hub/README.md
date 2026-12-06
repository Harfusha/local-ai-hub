# Local AI Hub for Codex

This bundle contains the shared Hub skills, Codex instructions and hooks, and a
stdio MCP entry for direct plugin installs. Install Local AI Hub separately and
select the plugin through the host's supported plugin flow. The host controls
enablement, trust and permissions; the presence of this directory is not a
connected installation.

The [launcher](scripts/run_hub.py) resolves `LOCAL_AI_HUB_DIR`, a setup-recorded
installation path in the plugin manifest, or a valid standard/source location.
It requires `config.toml` and `src/local_ai_hub/mcp_server.py` in that root. A bare
clone is not enough. It prefers the installation's virtual-environment Python;
the Python that runs the launcher is used only when that executable is absent
and still needs the Hub dependencies.

Choose one Hub route for each Codex profile. Setup recognizes an enabled native
plugin and does not add a duplicate standalone Hub entry. For the setup-managed
plugin, it generates an installation-local MCP manifest: explicit
`mcp_http.enabled = true` selects the supervisor-owned loopback endpoint after
a successful MCP initialization probe; otherwise the manifest keeps stdio.
Manual plugin installs retain the bundled stdio manifest. The default HTTP URL
is `http://127.0.0.1:11436/mcp`; this is separate from the Hub REST API port.

Follow [MCP and agents](../../../docs/MCP_AND_AGENTS.md) for explicit repository
roots, current schemas and the optional HTTP transport. Use the generated
orchestrator skill for routing and lifecycle details, and
[AGENTS.md](AGENTS.md) for this bundle's Codex guidance.
