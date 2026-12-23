# Local AI Hub for Antigravity

Plugin bundles the Hub skills, repository rule, local MCP launch configuration,
and bounded lifecycle hooks. Install Hub separately. The launcher checks
`LOCAL_AI_HUB_DIR`, a setup-recorded installation path in the plugin manifest,
then standard/source locations including `~/.local-ai-hub`. A valid root needs
`config.toml` and `src/local_ai_hub/mcp_server.py`; a bare clone is not sufficient.

The plugin and setup-managed global configuration provide the same Hub MCP
server and hooks. Choose one installation route per Antigravity profile to avoid
duplicate tools and hooks. Plugin hooks remain subject to Antigravity review and
the host's own permission policy; Hub hooks do not enable terminal auto-execution.
The session hook supplies guidance only. Tool calls use the host's normal
approval flow without Hub token-economy gates or prompt rewriting.

Validate and install with the current Antigravity CLI:

```sh
agy plugin validate --strict ./plugins/antigravity/local-ai-hub
agy plugin install ./plugins/antigravity/local-ai-hub
agy plugin list
```
