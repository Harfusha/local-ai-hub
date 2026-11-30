"""Launch the experimental Hub-backed OpenCode profile on Windows."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

_DEFAULT_EXECUTABLE = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenCode-LocalAIHub" / "2.2.5" / "opencode.exe"
_MAX_MANAGED_CONTEXT_TOKENS = 131072


def _resolve_hub_port(config_path: str | None, fallback: int) -> int:
    if config_path is None:
        port = fallback
        bind = "127.0.0.1"
    else:
        import tomllib
        with Path(config_path).open("rb") as stream:
            config = tomllib.load(stream)
        if not isinstance(config, dict) or not isinstance(config.get("server", {}), dict):
            raise ValueError("Hub config must contain a server table")
        server = config.get("server", {})
        bind = server.get("bind", "127.0.0.1")
        port = server.get("port", fallback)
    if bind not in {"127.0.0.1", "localhost"}:
        raise ValueError("managed OpenCode only supports a loopback Hub bind")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Hub config contains an invalid server port")
    return port


def _run_managed(args: argparse.Namespace, *, session_factory=None,
                 opencode_args: list[str] | None = None) -> int:
    """Keep the user-facing launcher disabled until live acceptance is recorded."""
    if (not isinstance(args.model, str) or not args.model.strip() or args.model != args.model.strip()
            or len(args.model) > 256 or any(ord(char) < 32 for char in args.model)):
        print("--model must name one installed Local AI Hub model.", file=sys.stderr)
        return 2
    print(
        "Managed OpenCode launcher is disabled until real AppContainer and MCP runtime acceptance is recorded.",
        file=sys.stderr,
    )
    return 2


def _run_managed_after_acceptance(args: argparse.Namespace, *, session_factory=None,
                                  opencode_args: list[str] | None = None) -> int:
    """Run OpenCode only inside its owned AppContainer and Job Object session."""
    if os.name != "nt":
        print("Experimental launcher currently supports Windows only.", file=sys.stderr)
        return 2
    if (not isinstance(args.model, str) or not args.model.strip() or args.model != args.model.strip()
            or len(args.model) > 256 or any(ord(char) < 32 for char in args.model)):
        print("--model must name one installed Local AI Hub model.", file=sys.stderr)
        return 2
    context_tokens = getattr(args, "context_tokens", 32768)
    if (isinstance(context_tokens, bool) or not isinstance(context_tokens, int)
            or not 4096 <= context_tokens <= _MAX_MANAGED_CONTEXT_TOKENS):
        print("--context-tokens must be an integer from 4096 to 131072 for the managed launcher.", file=sys.stderr)
        return 2
    try:
        hub_port = _resolve_hub_port(getattr(args, "config", None), args.hub_port)
        project = args.project.resolve(strict=True)
        if not project.is_dir():
            raise ValueError("--project must be an existing directory")
        if (isinstance(args.timeout_seconds, bool) or not isinstance(args.timeout_seconds, (int, float))
                or not 0 < args.timeout_seconds <= 86_400):
            raise ValueError("--timeout-seconds must be greater than 0 and at most 86400")
        executable = args.executable or _DEFAULT_EXECUTABLE
        executable = executable.resolve(strict=True)
        if executable.name.lower() != "opencode.exe" or not executable.is_file():
            raise ValueError("--executable must identify the verified OpenCode 2.2.5 opencode.exe")
        node = shutil.which("node") or shutil.which("node.exe")
        if not node or not Path(node).is_file():
            raise ValueError("Node.js is required for the managed named-pipe bridge")
        command = list(opencode_args if opencode_args is not None else getattr(args, "opencode_args", []))
        if command and command[0] == "--":
            command.pop(0)
        if any(arg == "--model" or arg.startswith("--model=") or arg == "--provider"
               or arg.startswith("--provider=") for arg in command):
            raise ValueError("OpenCode model/provider overrides are disabled; --model selects the Hub model")
        if command:
            run_index = command.index("run") if "run" in command else -1
            if run_index < 0 or command.count("run") != 1:
                raise ValueError("managed OpenCode accepts only the interactive UI or the `run` command")
            prefix = command[:run_index]
            cursor = 0
            while cursor < len(prefix):
                if prefix[cursor] == "--print-logs":
                    cursor += 1
                elif prefix[cursor] == "--log-level" and cursor + 1 < len(prefix):
                    if prefix[cursor + 1] not in {"debug", "info", "warn", "error"}:
                        raise ValueError("invalid OpenCode log level")
                    cursor += 2
                else:
                    raise ValueError("only --print-logs and --log-level may precede `run`")
            run_cursor = run_index + 1
            if run_cursor < len(command) and command[run_cursor] == "--standalone":
                run_cursor += 1
            while run_cursor < len(command):
                if command[run_cursor] == "--format" and run_cursor + 1 < len(command):
                    if command[run_cursor + 1] not in {"json", "default", "markdown"}:
                        raise ValueError("invalid OpenCode run output format")
                    run_cursor += 2
                elif command[run_cursor].startswith("-"):
                    raise ValueError("unsupported OpenCode run option")
                else:
                    break
    except (OSError, ValueError, TypeError) as exc:
        print(f"Managed OpenCode launch refused: {exc}", file=sys.stderr)
        return 2

    if session_factory is None:
        from local_ai_hub.opencode_appcontainer import ManagedAppContainerProcessSession
        session_factory = ManagedAppContainerProcessSession.create

    session = None
    result = 2
    cleanup_error = None
<<<<<<< HEAD
<<<<<<< HEAD
    workspace_conflicts = ()
    recovery_root = None
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    try:
        session = session_factory(project)
        stage = session.stage
        session.start_pipe_listener(
            hub_port=hub_port,
            hub_api_token=os.environ.get("LOCAL_AI_HUB_API_TOKEN"),
            repository_root=str(project),
        )
<<<<<<< HEAD
<<<<<<< HEAD
        status_results = []
        if getattr(args, "acceptance_smoke", False):
            status_handler = session.pipe_listener.mcp_status_handler

            def capture_status(arguments):
                response = status_handler(arguments)
                status_results.append(response)
                return response

            session.pipe_listener.mcp_status_handler = capture_status
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
        bridge_source = Path(__file__).resolve().parents[1] / "tools" / "opencode_pipe_client.cjs"
        bridge_copy = stage / "opencode_pipe_client.cjs"
        shutil.copy2(bridge_source, bridge_copy)
        plugin_source = Path(__file__).resolve().parents[1] / "plugins" / "opencode" / "local-ai-hub"
        staged_plugin = stage / "plugins" / "local-ai-hub"
        staged_plugin.mkdir(parents=True, exist_ok=False)
        shutil.copy2(plugin_source / "index.js", staged_plugin / "index.js")
        shutil.copy2(plugin_source / "package.json", staged_plugin / "package.json")
        staged_executable = stage / "opencode.exe"
        shutil.copy2(executable, staged_executable)

        package_temp = Path(os.environ["LOCALAPPDATA"]) / "Packages" / session.profile.name / "AC" / "Temp"
        package_temp.mkdir(parents=True, exist_ok=True)
        environment = {
            "SystemRoot": os.environ["SystemRoot"],
            "WINDIR": os.environ["WINDIR"],
            "LOCALAPPDATA": str(package_temp),
            "APPDATA": str(stage),
            "TEMP": str(stage),
            "TMP": str(stage),
            "HOME": str(stage),
            "USERPROFILE": str(stage),
            "PATH": os.path.dirname(node),
        }
        bridge_entry = (
            "const fs=require('node:fs'),Module=require('node:module');"
            "const file=process.argv[1],bridge=new Module(file);"
            "bridge.filename=file;bridge.paths=module.paths;"
            "bridge._compile(fs.readFileSync(file,'utf8'),file);bridge.exports.runCli();"
        )
        session.launch_bridge(node, ["-e", bridge_entry, str(bridge_copy)], environment)
        bridge_port = session.wait_bridge_port()

        config_path = stage / "opencode.json"
        config = {
            "providers": {
                "local-ai-hub": {
                    "name": "Local AI Hub",
                    "package": "@opencode/ai/providers/openai-compatible",
                    "settings": {"baseURL": f"http://127.0.0.1:{bridge_port}/api"},
<<<<<<< HEAD
<<<<<<< HEAD
                    "headers": {
                        "X-LocalAI-Agent": "opencode",
                        "X-LocalAI-Cancel-On-Disconnect": "1",
                    },
=======
                    "headers": {"X-LocalAI-Agent": "opencode"},
>>>>>>> origin/feat/native-desktop-hub
=======
                    "headers": {"X-LocalAI-Agent": "opencode"},
>>>>>>> codex/pr9-v4-completion
                    "models": {
                        "managed": {
                            "name": f"Local AI Hub ({args.model})",
                            "modelID": args.model,
                            "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                            "limit": {"context": context_tokens, "output": 2048},
                        }
                    },
                }
            },
            "model": "local-ai-hub/managed",
            "plugins": [{
                "package": str(staged_plugin),
                "options": {"server": {
                    "transport": "managed_pipe",
                    "environment": {
                        "LOCAL_AI_PIPE_NAME": session.pipe_listener.pipe_name,
                        "LOCAL_AI_PIPE_SECRET": session.secret.hex(),
                    },
                }},
            }],
        }
<<<<<<< HEAD
<<<<<<< HEAD
        if getattr(args, "acceptance_smoke", False):
            config["compaction"] = {"buffer": 1024}
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
        config_path.write_text(json.dumps(config), encoding="utf-8")
        for name in ("xdg-config", "xdg-data", "xdg-cache", "xdg-state", "tmpdir"):
            (stage / name).mkdir(exist_ok=True)
        opencode_environment = {
            **environment,
            "OPENCODE_CONFIG": str(config_path),
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_TELEMETRY": "1",
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "XDG_CONFIG_HOME": str(stage / "xdg-config"),
            "XDG_DATA_HOME": str(stage / "xdg-data"),
            "XDG_CACHE_HOME": str(stage / "xdg-cache"),
            "XDG_STATE_HOME": str(stage / "xdg-state"),
            "TMPDIR": str(stage / "tmpdir"),
        }
        model_selector = ["--model", "local-ai-hub/managed"]
        if "run" in command:
            run_index = command.index("run")
            cursor = run_index + 1
            if cursor < len(command) and command[cursor] == "--standalone":
                cursor += 1
            else:
                command.insert(cursor, "--standalone")
                cursor += 1
            command[cursor:cursor] = model_selector
        else:
            command.insert(0, "--standalone")
        child_pid = session.launch(str(staged_executable), command, opencode_environment)
        result = session.wait_child(child_pid, int(float(args.timeout_seconds) * 1000))
<<<<<<< HEAD
<<<<<<< HEAD
        transfer = getattr(session, "workspace_transfer_result", None)
        workspace_conflicts = tuple(getattr(transfer, "conflicts", ()))
        if workspace_conflicts:
            recovery_root = session.workspace_snapshot.staging_root
            result = 2
        if getattr(args, "acceptance_smoke", False):
            if (len(status_results) != 1 or not isinstance(status_results[0], dict)
                    or status_results[0].get("success") is not True
                    or status_results[0].get("gpu_admission_state") != "available"
                    or not status_results[0].get("request_id")):
                print("Acceptance smoke did not verify exactly one live Hub status response.", file=sys.stderr)
                result = 2
            elif result == 0:
                print(f"Acceptance smoke verified Hub status request {status_results[0]['request_id']}.")
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    except TimeoutError:
        print("Managed OpenCode reached its timeout and the owned Job was cancelled.", file=sys.stderr)
        result = 124
    except Exception as exc:
        print(f"Managed OpenCode session failed: {exc}", file=sys.stderr)
        result = 2
    finally:
        if session is not None:
            try:
                session.close()
<<<<<<< HEAD
<<<<<<< HEAD
                descriptors_live = (
                    (session.stage / "opencode.json").exists()
                    or (getattr(session, "bridge_port_path", None) is not None
                        and session.bridge_port_path.exists())
                )
                session_released = (
                    not session.secret and session.pipe_listener is None and session.pipe_thread is None
                    and not session.processes and not session.job_handle and session.stage_handle is None
                    and not descriptors_live
                )
                if session.state == "recovery_required":
                    if (not workspace_conflicts or not session_released or not session.stage.exists()
                            or not getattr(session, "stage_cleanup_confirmed", False)):
                        raise RuntimeError("workspace recovery state was not safely retained")
                    print(
                        "Managed OpenCode workspace conflict; generated config and pipe secret removed. "
                        f"Changes retained at {recovery_root}; conflicts="
                        f"{json.dumps(workspace_conflicts, ensure_ascii=True)}",
                        file=sys.stderr,
                    )
                elif (session.state != "closed" or not session_released
                        or not getattr(session, "stage_cleanup_confirmed", not session.stage.exists())):
=======
=======
>>>>>>> codex/pr9-v4-completion
                if (session.state != "closed" or session.secret or session.pipe_listener is not None
                        or session.pipe_thread is not None or session.processes or session.job_handle
                        or session.stage_handle is not None
                        or not getattr(session, "stage_cleanup_confirmed", not session.stage.exists())
                        or (session.stage / "opencode.json").exists()
                        or (getattr(session, "bridge_port_path", None) is not None
                            and session.bridge_port_path.exists())):
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
                    raise RuntimeError("managed session cleanup was not fully confirmed")
            except Exception as exc:
                cleanup_error = exc
                result = 2
    if cleanup_error is not None:
        print(f"Managed OpenCode cleanup failed; refusing success: {cleanup_error}", file=sys.stderr)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Experimental Hub-backed OpenCode launcher")
    parser.add_argument("--model", help="Explicit installed Ollama model")
<<<<<<< HEAD
<<<<<<< HEAD
    parser.add_argument("--context-tokens", type=int, default=32768,
                        help="OpenCode model context limit (default: 32768)")
=======
>>>>>>> origin/feat/git-change-intelligence
=======
    parser.add_argument("--context-tokens", type=int, default=32768,
                        help="OpenCode model context limit (default: 32768)")
>>>>>>> codex/pr9-v4-completion
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help="Print read-only integration evidence without launching OpenCode",
    )
<<<<<<< HEAD
<<<<<<< HEAD
    parser.add_argument(
        "--acceptance-smoke",
        action="store_true",
        help="Run the fixed AppContainer and live MCP smoke at exactly 8192 context tokens",
    )
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> origin/feat/git-change-intelligence
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--config", help="Hub configuration path")
    parser.add_argument("--executable", type=Path, help="Verified OpenCode 2.2.5 executable")
    parser.add_argument("--timeout-seconds", type=float, default=28_800)
<<<<<<< HEAD
<<<<<<< HEAD
    parser.add_argument("--hub-port", type=int, default=11435, help="Loopback Local AI Hub HTTP port")
    parser.add_argument("opencode_args", nargs=argparse.REMAINDER,
                        help="Optional OpenCode command and arguments after --")
    args = parser.parse_args(argv)
    if args.diagnostics:
        report = {
            "generated_manifest": {
                "path": "generated/opencode-mcp.json",
                "status": "not_required",
                "reason": (
                    "OpenCode setup writes mcp.servers directly to its profile; "
                    "the managed launcher uses a named-pipe bridge"
                ),
=======
=======
    parser.add_argument("--hub-port", type=int, default=11435, help="Loopback Local AI Hub HTTP port")
    parser.add_argument("opencode_args", nargs=argparse.REMAINDER,
                        help="Optional OpenCode command and arguments after --")
>>>>>>> codex/pr9-v4-completion
    args = parser.parse_args(argv)
    if args.diagnostics:
        report = {
            "generated_manifest": {
                "path": "generated/opencode-mcp.json",
<<<<<<< HEAD
                "status": "present" if manifest_path.is_file() else "not_present",
>>>>>>> origin/feat/git-change-intelligence
=======
                "status": "not_required",
                "reason": (
                    "OpenCode setup writes mcp.servers directly to its profile; "
                    "the managed launcher uses a named-pipe bridge"
                ),
>>>>>>> codex/pr9-v4-completion
            },
            "configured": "NOT_VERIFIED",
            "installed": "NOT_VERIFIED",
            "trusted": "NOT_VERIFIED",
            "connected": "NOT_VERIFIED",
            "user_visible_tools": "NOT_VERIFIED",
<<<<<<< HEAD
<<<<<<< HEAD
            "launcher": {
                "status": "blocked_pending_runtime_acceptance" if os.name == "nt" else "unsupported_platform",
                "mode": "Windows AppContainer + named-pipe bridge",
<<<<<<< HEAD
                "reason": "Managed runtime acceptance remains incomplete: task receipts, 128K/Q4 KV, and full security acceptance are unverified",
                "blockers": [
                    "Gemma 4 12B Q4_K_M completed AppContainer MCP status and repository-status calls on GPU; coding quality and user-profile installation are not verified",
                    "Effective OpenCode context is capped at 65,536; 128K runtime capacity and Q4 KV cache use are not verified",
                    "Agent OS task/session lifecycle, authentic receipts, and completion are not verified",
=======
=======
            "launcher": {
                "status": "blocked_pending_runtime_acceptance" if os.name == "nt" else "unsupported_platform",
                "mode": "Windows AppContainer + named-pipe bridge",
>>>>>>> codex/pr9-v4-completion
                "reason": "real AppContainer and MCP runtime acceptance has not been recorded",
                "blockers": [
                    "AppContainer named-pipe tool round-trip was tested with fake model and repo callbacks; live Hub backend is unverified",
                    "User-visible live Hub MCP invocation is not verified",
                    "128K context and Q4 KV capacity are not verified",
                    "Real-model GPU and task-receipt end-to-end acceptance is not verified",
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
                ] if os.name == "nt" else ["Managed OpenCode launcher supports Windows only"],
            },
=======
            "launcher": {"status": "disabled", "reason": _SANDBOX_BLOCKER},
>>>>>>> origin/feat/git-change-intelligence
=======
                ] if os.name == "nt" else ["Managed OpenCode launcher supports Windows only"],
            },
>>>>>>> codex/pr9-v4-completion
        }
        print(json.dumps(report, sort_keys=True))
        return 0
    if args.model is None:
        parser.error("--model is required unless --diagnostics is used")
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    if args.acceptance_smoke:
        if args.context_tokens != 8192 or not 0 < args.timeout_seconds <= 180:
            parser.error("--acceptance-smoke requires --context-tokens 8192 and --timeout-seconds at most 180")
        if args.opencode_args:
            parser.error("--acceptance-smoke uses a fixed prompt; do not pass OpenCode arguments")
        args.opencode_args = [
            "run", "--format", "json",
            "Call local_ai_status exactly once. Return only its request_id.",
        ]
        return _run_managed_after_acceptance(args)
=======
>>>>>>> origin/feat/native-desktop-hub
    return _run_managed(args)
=======
    if os.name != "nt":
        print("Experimental launcher currently supports Windows only.", file=sys.stderr)
        return 2
    print(_SANDBOX_BLOCKER, file=sys.stderr)
    return 2
>>>>>>> origin/feat/git-change-intelligence
=======
    return _run_managed(args)
>>>>>>> codex/pr9-v4-completion


if __name__ == "__main__":
    raise SystemExit(main())
