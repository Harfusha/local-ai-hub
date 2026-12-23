#!/usr/bin/env python3
"""Compare live MCP action enums with profile-filtered dispatcher actions.

This read-only check initializes isolated stdio servers and requests only
``tools/list``. It never calls a registered tool or starts a model service.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from local_ai_hub.operation_contracts import (  # noqa: E402
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    capability_definition,
    operation_actions,
    validate_operation_call,
)
from local_ai_hub.features import FeatureSet  # noqa: E402
from jsonschema import Draft202012Validator  # noqa: E402
from mcp_stdio_catalog_support import explicit_catalog_environment, stdio_catalog  # noqa: E402


class ActionSchemaMismatch(AssertionError):
    def __init__(
        self,
        *,
        profile: str,
        agent: str,
        tool: str,
        selector: str = "",
        extra_actions: tuple[str, ...] = (),
        missing_actions: tuple[str, ...] = (),
        detail: str = "",
    ) -> None:
        self.profile = profile
        self.agent = agent
        self.tool = tool
        self.selector = selector
        self.extra_actions = extra_actions
        self.missing_actions = missing_actions
        self.detail = detail
        parts = [f"profile={profile}", f"agent={agent}", f"tool={tool}"]
        if selector:
            parts.append(f"selector={selector}")
        if extra_actions:
            parts.append(f"extra_actions={','.join(extra_actions)}")
        if missing_actions:
            parts.append(f"missing_actions={','.join(missing_actions)}")
        if detail:
            parts.append(f"detail={detail}")
        super().__init__(" ".join(parts))


def _inspect_catalog(
    catalog: dict, features: FeatureSet, profile: str, agent: str,
) -> tuple[int, int, int, int]:
    tools = {item["name"]: item for item in catalog["tools"]}
    if set(tools) != set(features.enabled_tools):
        raise ActionSchemaMismatch(
            profile=profile,
            agent=agent,
            tool="<tools/list>",
            detail=(
                f"extra_tools={','.join(sorted(set(tools) - set(features.enabled_tools)))};"
                f"missing_tools={','.join(sorted(set(features.enabled_tools) - set(tools)))}"
            ),
        )

    disabled_count = 0
    for name, tool in tools.items():
        contract = OPERATION_CONTRACTS[name]
        selector = contract["selector_field"]
        schema = tool["inputSchema"]
        published = schema.get("properties", {}).get(selector, {}).get("enum")
        enabled = list(operation_actions(name, features))
        if published != enabled:
            published_set = set(published or ())
            enabled_set = set(enabled)
            raise ActionSchemaMismatch(
                profile=profile,
                agent=agent,
                tool=name,
                selector=selector,
                extra_actions=tuple(sorted(published_set - enabled_set)),
                missing_actions=tuple(sorted(enabled_set - published_set)),
                detail="action_order_mismatch" if published_set == enabled_set else "",
            )

        validator = Draft202012Validator(schema)
        candidates = [{selector: "__core03_invalid_action__"}]
        candidates.extend(
            {selector: action}
            for action in sorted(set(contract.get("action_order", ())) - set(enabled))
        )
        for arguments in candidates:
            if validator.is_valid(arguments):
                raise ActionSchemaMismatch(
                    profile=profile, agent=agent, tool=name, selector=selector,
                    extra_actions=(str(arguments[selector]),), detail="schema_accepts_invalid_selector",
                )
            rejection = validate_operation_call(name, arguments, features=features)
            if rejection is None:
                raise ActionSchemaMismatch(
                    profile=profile, agent=agent, tool=name, selector=selector,
                    extra_actions=(str(arguments[selector]),), detail="dispatcher_accepts_invalid_selector",
                )
            if arguments[selector] != "__core03_invalid_action__":
                disabled_count += 1

    tools_list_bytes = len(
        json.dumps(catalog["tools"], separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    input_schema_bytes = sum(
        len(json.dumps(tool["inputSchema"], separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        for tool in tools.values()
    )
    return len(tools), disabled_count, tools_list_bytes, input_schema_bytes


def _catalog_rows(catalog: dict, features: FeatureSet, profile: str, agent: str,
                  source_rows: dict[tuple[str, str], dict]) -> list[dict]:
    """Describe observed schema exposure without claiming a tool was executed."""
    tools = {item["name"]: item for item in catalog["tools"]}
    rows = []
    for name, contract in OPERATION_CONTRACTS.items():
        tool = tools.get(name)
        selector = contract["selector_field"]
        schema = tool.get("inputSchema", {}) if tool else {}
        published = schema.get("properties", {}).get(selector, {}).get("enum", [])
        enabled = set(operation_actions(name, features))
        for action in contract.get("action_order", ()):
            source = source_rows.get((name, action), {})
            capability = capability_definition(name, action)
            rows.append({
                "profile": profile, "agent": agent, "tool": name, "action": action,
                "declared": True,
                "authority": capability.get("authority"),
                "backend": capability.get("backend"),
                "feature_gate": capability.get("feature_gate"),
                "source_surface": source.get("surface"),
                "source_evidence_status": source.get("evidence_status", "not_observed"),
                "source_evidence": source.get("evidence", []),
                "source_handler": source.get("handler"),
                "source_state": source.get("state", "not_observed"),
                "source_test_ids": source.get("test_ids", []),
                "tool_listed": tool is not None,
                "action_listed": action in published,
                "tool_description_present": bool(tool and tool.get("description")),
                "action_description_declared": bool(contract.get("actions", {}).get(action, {}).get("description")),
                "description_comprehension": "not_observed",
                "configuration_enabled": action in enabled,
                "authorization": "request_dependent_not_exercised",
                "backend_readiness": "not_checked",
                "invocation": "not_observed",
                "result": "not_observed",
                "downstream_use": "not_observed",
            })
    return rows


def _source_action_rows() -> dict[tuple[str, str], dict]:
    coverage = json.loads((ROOT / "docs" / "API_COVERAGE.json").read_text(encoding="utf-8"))
    rows = {}
    for row in coverage["coverage_rows"]:
        surface = row["surface"]
        for prefix in ("MCP action schema gap ", "MCP action ", "MCP detail "):
            if surface.startswith(prefix):
                rows[(surface[len(prefix):], row["name"])] = row
                break
    return rows


def _collect_catalog(profile: str, agent: str, work_dir: Path) -> tuple[dict, FeatureSet]:
    env, features = explicit_catalog_environment(work_dir, root=ROOT, profile=profile)
    env["LOCAL_AI_AGENT"] = agent
    _, catalog = stdio_catalog(
        [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"],
        cwd=ROOT, env=env,
        initialize_params={
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "check-mcp-action-schemas", "version": "1"},
        },
    )
    return catalog, features


def _check_catalog(profile: str, agent: str, work_dir: Path) -> tuple[int, int, int, int]:
    catalog, features = _collect_catalog(profile, agent, work_dir)
    return _inspect_catalog(catalog, features, profile, agent)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile", action="append", choices=HARDWARE_PROFILE_ORDER,
        help="profile to inspect; repeat to select several (default: all)",
    )
    parser.add_argument(
        "--agent", action="append", choices=("codex", "opencode"),
        help="client adapter to inspect; repeat to select several (default: both)",
    )
    parser.add_argument(
        "--catalog-output", type=Path,
        help="optional JSON exposure report; does not invoke tools or check backend readiness",
    )
    args = parser.parse_args(argv)
    profiles = args.profile or list(HARDWARE_PROFILE_ORDER)
    agents = args.agent or ["codex", "opencode"]
    total_disabled = 0
    catalog_rows = []
    source_rows = _source_action_rows() if args.catalog_output else {}


    with tempfile.TemporaryDirectory(prefix="mcp-action-schemas-") as temp_dir:
        base = Path(temp_dir)
        try:
            for profile in profiles:
                for agent in agents:
                    work_dir = base / f"{profile}-{agent}"
                    work_dir.mkdir()
                    catalog, features = _collect_catalog(profile, agent, work_dir)
                    tool_count, disabled_count, tools_list_bytes, input_schema_bytes = _inspect_catalog(
                        catalog, features, profile, agent,
                    )
                    if args.catalog_output:
                        catalog_rows.extend(_catalog_rows(catalog, features, profile, agent, source_rows))
                    total_disabled += disabled_count
                    print(
                        f"profile={profile} agent={agent} tools={tool_count} "
                        f"profile_disabled_actions={disabled_count} "
                        f"tools_list_bytes={tools_list_bytes} input_schema_bytes={input_schema_bytes}"
                    )
        except ActionSchemaMismatch as exc:
            print(str(exc), file=sys.stderr)
            return 1

    if args.catalog_output:
        args.catalog_output.write_text(
            json.dumps({
                "evidence": "isolated stdio tools/list; source evidence from API_COVERAGE.json",
                "configuration": "synthetic catalog with explicitly enabled features",
                "limitations": "No tool calls, live installation, permission decision or model readiness tested.",
                "rows": catalog_rows,
            }, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    if total_disabled == 0:
        print("No profile-disabled actions in selected profiles; selector parity passed.")
        return 0
    print(f"PASS: profile-disabled actions rejected across {len(profiles)} profile(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
