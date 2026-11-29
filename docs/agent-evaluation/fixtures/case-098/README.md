# Case 098: isolated cross-interface lifecycle

Prepare with `python prepare.py ABSOLUTE_NEW_ROOT --port HUB_PORT --source ABSOLUTE_HUB_SOURCE`. This reuses case 076 isolation and creates a fresh token in the sandbox config. Use a free non-production loopback port and an absolute new directory outside Git. The token is a local fixture secret; do not copy it into logs or evaluation results.

Start only the isolated supervisor with its explicit config and source, then verify its process identity, root, port, token authentication and separate state before handing it to an evaluation chat. The `call_mcp.py` client permits a bounded coordination action set, including `context_compile`, plus read-only artifact `get`/`slice`; every call requires the exact sandbox workspace root and explicit task or artifact ID. HTTP and MCP use the sandbox token and must return the same task identity. Stop only processes owned by this fixture and retain its evidence.

The fixture does not create a successful verification receipt or guarantee that all lifecycle actions are exposed. Report unsupported operations and absent authentic producer evidence explicitly. Preparing this directory alone is not a smoke test or a PASS.
