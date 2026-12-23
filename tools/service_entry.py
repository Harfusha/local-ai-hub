from __future__ import annotations

import json
import os
import sys
import sysconfig
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
INSTALL_ROOT_ENV = "LOCAL_AI_INSTALL_ROOT"


def _service_source(root: Path) -> Path:
    venv = (root / ".venv").resolve()
    if Path(sys.prefix).resolve() == venv:
        installed = Path(sysconfig.get_path("purelib")).resolve()
        # A previous wheel install can leave physical package files behind
        # when pip replaces it with a PEP 660 editable install. Those orphaned
        # files must not shadow the checkout path inserted below.
        for direct_url_path in installed.glob("local_ai_hub-*.dist-info/direct_url.json"):
            try:
                direct_url = json.loads(direct_url_path.read_text(encoding="utf-8"))
                if direct_url.get("dir_info", {}).get("editable") is not True:
                    continue
                parsed = urlsplit(str(direct_url.get("url", "")))
                if parsed.scheme != "file":
                    continue
                source_root = unquote(parsed.path)
                if os.name == "nt":
                    if parsed.netloc:
                        source_root = f"//{parsed.netloc}{source_root}"
                    elif len(source_root) >= 3 and source_root[0] == "/" and source_root[2] == ":":
                        source_root = source_root[1:]
                elif parsed.netloc:
                    source_root = f"//{parsed.netloc}{source_root}"
                if Path(source_root).resolve() == root.resolve():
                    return root / "src"
            except (OSError, TypeError, ValueError, json.JSONDecodeError):
                continue
        if installed.is_relative_to(venv) and (installed / "local_ai_hub" / "supervisor.py").is_file():
            return installed
    return root / "src"


def resolve_service_config(
    argv: list[str] | None = None,
    root: Path | None = None,
    env: dict[str, str] | None = None,
) -> Path | None:
    """Resolve configuration file path from argv or environment/root fallback."""
    args = sys.argv if argv is None else argv
    base_root = ROOT if root is None else root

    if "--config-from-root" in args:
        try:
            root_config = (base_root / "config.toml").resolve()
            if root_config.is_file():
                return root_config
        except (ValueError, OSError):
            pass
        return None

    if "--config" in args:
        idx = args.index("--config")
        if idx + 1 < len(args):
            raw_path = args[idx + 1]
            if "\0" not in raw_path:
                try:
                    candidate = Path(raw_path).resolve()
                    if candidate.is_file():
                        return candidate
                except (ValueError, OSError):
                    pass
        return None

    env_map = os.environ if env is None else env
    env_config = env_map.get("LOCAL_AI_CONFIG")
    if env_config and "\0" not in env_config:
        try:
            candidate = Path(env_config).resolve()
            if candidate.is_file():
                return candidate
        except (ValueError, OSError):
            pass

    try:
        root_config = (base_root / "config.toml").resolve()
        if root_config.is_file():
            return root_config
    except (ValueError, OSError):
        pass

    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    resolved = resolve_service_config(args)
    if "--config-from-root" in args and resolved is None:
        return 2
    # This file's resolved location is the install authority for managed
    # launches. Replace inherited values before importing the supervisor so
    # state ownership checks cannot bind this process to another install.
    os.environ[INSTALL_ROOT_ENV] = str(ROOT)
    if resolved is not None:
        os.environ["LOCAL_AI_CONFIG"] = str(resolved)
    os.chdir(str(ROOT))
    # A release wheel in this install's environment takes precedence over
    # the checkout. Editable developer installs still use the source tree.
    sys.path.insert(0, str(_service_source(ROOT)))
    from local_ai_hub.supervisor import main as supervisor_main

    return int(supervisor_main())


if __name__ == "__main__":
    raise SystemExit(main())
