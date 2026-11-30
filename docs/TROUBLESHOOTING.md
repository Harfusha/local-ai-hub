# Troubleshooting

## Hub will not start
Run `local-ai-hub --version`, `python tools/hubctl.py service-status`, then `python tools/doctor.py`. Invalid TOML now fails fast; fix the reported file/key instead of deleting state blindly. Check that the configured loopback port is free. There should be only one per-user Hub daemon; do not launch one manually for each agent.

## Agent MCP proxy cannot reach the shared daemon
Check `python tools/hubctl.py status` and `/health` first. Start or restart the single user service with `python tools/hubctl.py start` or `restart`, then reconnect the agent. All chats and worktrees under this OS account reuse that service; do not launch another Hub for an MCP client. After reboot, the service starts when the user session is available; a skipped service registration needs manual startup each session. For a wrong-repository or root-scope denial, check that every global repository, task, or memory request sets `root` to the caller's project root and preserves task context; `cwd=install_dir` is the Hub installation, not the repository. Root must be absolute, existing, symlink-free, and inside `security.allowed_roots` (maximum 32; empty default denies). Both MCP API and `HubClient` pass caller root explicitly. See [Security model](SECURITY_MODEL.md) for credential, route-permission, and root-boundary behavior.

If the daemon is offline, MCP requests return a structured error (`request_not_sent` or `outcome_unknown`). The per-user supervisor owns managed restart and recovery; MCP proxies must not start a competing daemon. `HubClient` may use only bounded, lock-guarded autostart when no managed supervisor or listener owns the installation. If setup reports `detached-fallback`, reboot persistence is unverified; do not launch another Hub. Use the platform service identity and acceptance checks in [Operations](OPERATIONS.md).

## Serena unavailable
<<<<<<< HEAD
Check `hubctl status` or the native desktop's code-intelligence status, rediscover executables, then reset sessions. Setup can reinstall isolated tool environments. Deterministic/code-index/search operations should continue while these backends are degraded.
=======
Check code-intelligence status in desktop or CLI, rediscover executables, then reset sessions. Setup can reinstall isolated tool environments. Deterministic/code-index/search operations should continue while these backends are degraded.
>>>>>>> origin/feat/verified-execution-engine

## Context references a deleted temp repository
Use a stable project root. The API returns a structured stale/degraded result rather than crashing; callers should discard the obsolete root.

## Commands are blocked
Validation and test commands should be run using the agent host's native command execution. For Hub work orchestration, unknown, mutating, install/deploy/publish/clean and unsafe formatter commands are denied by default. Run intentional mutation directly under user control rather than weakening the hub policy.

<<<<<<< HEAD
## Local HTTP access
Launch the operator UI with `python tools/hubctl.py desktop`. Loopback HTTP/MCP calls use the local service; no remote Hub access/control mode exists. HTTP and HubClient use only `127.0.0.1`; remote host, client-host, and origin overrides are rejected. Non-loopback binds are unsupported. `/health` and `/ready` provide liveness and readiness checks.
=======
## Local operator access
Use native desktop or CLI controls. Loopback HTTP/MCP calls use canonical local authorization. No remote Hub access/control mode exists. HTTP and HubClient use only `127.0.0.1`; remote host and client-host overrides are rejected. Non-loopback binds are unsupported. `/health` and `/ready` provide liveness and readiness checks.
>>>>>>> origin/feat/verified-execution-engine
# Frontend vision review

## Offline fixture test fails

Run `python -m pytest -q tests/test_frontend_review_e2e.py`. It is deliberately independent of Ollama, a GPU, a browser, login state, and network access. If it fails after changing the fixture, preserve the stable `data-testid` hooks and the `element_id` mapping used by the test; do not replace it with a live-browser smoke test.

## Local model unavailable

The offline contract still runs without a local generation backend. For live review, use an already configured llama.cpp vision route only when the Intel hardware/profile requires it; the Hub never installs or starts llama.cpp automatically, and never starts Ollama under the default policy. Verify the vision route with `python tools/doctor.py`. A missing model should be reported as a bounded capability/dependency failure, not silently replaced with a cloud call.

## Current-tab capture errors

Capture is explicit and current-tab bound. Keep the target tab open and on the expected origin, grant only the requested local extension permission, and retry from that tab. The bridge must not navigate, submit forms, perform login, collect cookies, or capture network request bodies. A timeout, navigation race, closed tab, or origin mismatch is expected to fail closed.

## Findings do not map to source

Check that the bundle contains `redaction: "none"`, unique stable DOM `element_id` values, accessibility/computed-style evidence, and bounded runtime references. The coder packet intentionally contains the relevant DOM elements plus their ancestors and only the repository files selected by the repository context step; oversized or malformed context must be fixed at the producer.
