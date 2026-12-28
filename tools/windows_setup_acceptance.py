"""Install and repair the Windows setup candidate on a disposable Windows runner."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def service_source_evidence(revision: str, checkout_service: Path, installed_service: Path) -> dict[str, Any]:
    """Return bounded content identity for source-versus-installed acceptance evidence."""
    def digest(path: Path) -> str | None:
        try:
            with path.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            return None

    checkout_digest = digest(checkout_service)
    installed_digest = digest(installed_service)
    return {
        "revision": revision,
        "checkout_service_sha256": checkout_digest,
        "installed_service_sha256": installed_digest,
        "same_content": checkout_digest is not None and checkout_digest == installed_digest,
    }


async def probe_agent(profile: Path) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    entry = json.loads(profile.read_text(encoding="utf-8"))["servers"]["local-ai"]
    params = StdioServerParameters(
        command=entry["command"], args=entry["args"], cwd=entry["cwd"],
        env={**os.environ, **entry["env"]},
    )
    async with asyncio.timeout(45):
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                if "local_ai_status" not in {tool.name for tool in tools.tools}:
                    raise RuntimeError("The installed agent configuration cannot list the Hub status tool.")
                result = await session.call_tool("local_ai_status", {"detail": "brief"})
    payload: Any = result.structuredContent
    if not payload:
        payload = json.loads(result.content[0].text)
    if result.isError or not isinstance(payload, dict) or payload.get("hub_online") is not True:
        raise RuntimeError(f"The installed MCP profile did not reach the running Hub: {payload!r}")


def bridge(action: str, work: Path, request: dict[str, Any], revision: str) -> dict[str, Any]:
    request_path = work / "request.json"
    response_path = work / "response.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    response_path.unlink(missing_ok=True)
    result = subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools" / "windows_setup.py"),
         action, str(request_path), str(response_path), "--revision", revision],
        cwd=ROOT, stdin=subprocess.DEVNULL, check=False, timeout=550,
    )
    response = json.loads(response_path.read_text(encoding="utf-8")) if response_path.exists() else {}
    if result.returncode or response.get("error"):
        raise RuntimeError(f"Setup {action} failed ({result.returncode}): {response!r}")
    return response


def teardown_service(installed_python: Path, service: Path, config: Path, install: Path) -> None:
    command = [str(installed_python), str(service)]
    env = {**os.environ, "LOCAL_AI_CONFIG": str(config)}
    try:
        stopped = subprocess.run(
            [*command, "stop"], check=False, timeout=60, cwd=install, env=env,
            capture_output=True, text=True,
        )
    finally:
        uninstalled = subprocess.run(
            [*command, "uninstall"], check=False, timeout=45, cwd=install, env=env,
        )
    if stopped.returncode:
        try:
            stop_state = json.loads(stopped.stdout or "")
        except (TypeError, ValueError):
            stop_state = {}
        if not isinstance(stop_state, dict) or stop_state.get("stopped") is not True:
            raise RuntimeError(f"Installed Hub service stop failed ({stopped.returncode}).")
    if uninstalled.returncode:
        raise RuntimeError(f"Installed Hub service uninstall failed ({uninstalled.returncode}).")


def exercise(revision: str, work: Path) -> dict[str, Any]:
    sys.path.insert(0, str(ROOT))
    from tools import setup_wizard

    install = work / "Local AI Hub"
    state = work / "State"
    profile = work / "Portable VS Code" / "User" / "mcp.json"
    agent_config = {"servers": {"operator-entry": {"type": "stdio", "command": "leave-in-place"}}}
    profile.parent.mkdir(parents=True)
    profile.write_text(json.dumps(agent_config), encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    request = {
        "install_dir": str(install), "state_dir": str(state), "port": port,
        "profile": "cpu", "backend": "off", "desktop": False,
        "skip_local_nlp_preload": True,
        "choices": {
            **dict.fromkeys(setup_wizard.BOOLEAN_CHOICES, False),
            "service": True, "agent_config": True,
        },
        "settings": {
            "semantic_search": False, "search_reranking": False, "background_indexing": False,
            "image_analysis": False, "transcription": False, "laya": False, "laya_downloads": False,
        },
        "extra_agent_files": {"extra_vscode_mcp_paths": [str(profile)]},
    }
    installed_python = install / ".venv" / "Scripts" / "python.exe"
    config = install / "config.toml"
    marker = state / "operator-note.txt"
    try:
        for existing in (False, True):
            plan = bridge("review", work, request, revision)
            if plan["existing"] is not existing:
                raise RuntimeError("Installation review disagreed with the actual installation state.")
            if plan["extra_agent_files"]["extra_vscode_mcp_paths"] != [str(profile)]:
                raise RuntimeError("Installation review lost the custom MCP destination.")
            result = bridge("install", work, {**request, "review_id": plan["review_id"]}, revision)
            if result.get("ready") is not True or not result.get("report"):
                raise RuntimeError(f"The installed Hub did not pass readiness: {result!r}")
            if result.get("needs_repair") is not False:
                raise RuntimeError(f"The installer reported components requiring repair: {result!r}")
            report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
            if report.get("needs_repair") is not False:
                raise RuntimeError(f"The persisted setup report requires repair: {report!r}")
            if (
                result.get("desktop", {}).get("status") != "not_selected"
                or report.get("desktop", {}).get("status") != "not_selected"
            ):
                raise RuntimeError("The installer did not respect the headless desktop selection.")
            desktop_disabled = install / ".desktop-disabled"
            if desktop_disabled.is_symlink() or not desktop_disabled.is_file():
                raise RuntimeError("The headless preference was not saved as a regular disabled marker.")
            if report.get("installed", {}).get("agent_config") != "configured":
                raise RuntimeError(f"Agent setup did not complete: {report.get('manual_actions')!r}")
            updated = json.loads(profile.read_text(encoding="utf-8"))["servers"]
            if updated.get("operator-entry") != agent_config["servers"]["operator-entry"] or "local-ai" not in updated:
                raise RuntimeError("The installer did not preserve the existing portable MCP profile.")
            subprocess.run(
                [str(installed_python), "-I", str(Path(__file__).resolve()), "--probe-agent", str(profile)],
                check=True, timeout=60, cwd=work,
            )
            if existing:
                if marker.read_text(encoding="utf-8") != "preserve this state":
                    raise RuntimeError("Repair changed the existing state.")
            else:
                marker.write_text("preserve this state", encoding="utf-8")
        evidence = service_source_evidence(revision, ROOT / "tools" / "service.py", install / "tools" / "service.py")
        if not evidence["same_content"]:
            raise RuntimeError("Installed Hub service source differs from the release checkout.")
    finally:
        service = install / "tools" / "service.py"
        if installed_python.is_file() and service.is_file():
            print(
                "LOCAL_AI_SERVICE_SOURCE_EVIDENCE "
                + json.dumps(service_source_evidence(revision, ROOT / "tools" / "service.py", service), sort_keys=True),
                flush=True,
            )
            teardown_service(installed_python, service, config, install)
    return {"format": 1, "revision": revision, "first_install": "passed", "repair": "passed", "agent_mcp": "passed"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-agent", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--disposable-windows", action="store_true")
    args = parser.parse_args()
    if args.probe_agent:
        asyncio.run(probe_agent(args.probe_agent))
        return 0
    if os.name != "nt" or not args.disposable_windows or not args.revision or not args.receipt:
        parser.error("Pass --disposable-windows, --revision and --receipt on a disposable Windows host.")
    with tempfile.TemporaryDirectory(prefix="lah-setup-acceptance-") as directory:
        receipt = exercise(args.revision, Path(directory))
    args.receipt.write_text(json.dumps(receipt, sort_keys=True) + "\n", encoding="utf-8")
    print("Windows installer acceptance passed: first installation, actual MCP status and repair.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
