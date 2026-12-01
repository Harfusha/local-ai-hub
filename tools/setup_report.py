"""Write the deterministic setup result for later inspection."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def setup_needs_repair(report: dict[str, Any]) -> bool:
    """Separate failed selected components from routine host activation steps."""
    if report.get("status") in {"failed", "requires_manual_migration", "interrupted"}:
        return True
    failures = {"failed", "failed_or_partial", "failed_or_missing", "partial"}
    selected = report.get("selected", {})
    selected = selected if isinstance(selected, dict) else {}

    def failed_components(values: Any, choices: Any) -> bool:
        if not isinstance(values, dict):
            return False
        choices = choices if isinstance(choices, dict) else {}
        for key, value in values.items():
            if isinstance(value, dict):
                if failed_components(value, choices.get(key, {})):
                    return True
            elif isinstance(value, str) and (
                value in failures or (value == "not_installed" and choices.get(key) is True)
            ):
                return True
        return False

    if failed_components(report.get("installed"), selected):
        return True
    desktop = report.get("desktop", {})
    if isinstance(desktop, dict) and desktop.get("status") in failures:
        return True
    token_economy = report.get("token_economy", {})
    if selected.get("token_economy") is True and failed_components(token_economy, {}):
        return True
    models = report.get("model_provisioning", {})
    if isinstance(models, dict):
        if models.get("laya_cpu_verified") is False or models.get("ollama_setup_ok") is False:
            return True
        for name in ("ollama_models", "hugging_face_models", "openvino_models"):
            component = models.get(name, {})
            if isinstance(component, dict) and component.get("status") in {
                *failures, "unavailable", "dependencies_unavailable",
            }:
                return True
        checkpoint = models.get("laya_checkpoint", {})
        if selected.get("laya_runtime") is True and isinstance(checkpoint, dict) and (
            checkpoint.get("status") in {"missing", "not_configured"}
            or checkpoint.get("integrity_check") == "failed"
        ):
            return True
    providers = report.get("provider_integration", {})
    if isinstance(providers, dict):
        for provider in providers.values():
            if isinstance(provider, dict) and provider.get("selected_for_setup") is True and (
                provider.get("configured") in {*failures, "outcome_unknown_after_batch_error"}
                or provider.get("plugin") == "selected_but_plugin_not_present"
            ):
                return True
    return False


def write_setup_report(install_dir: Path, report: dict[str, Any]) -> Path:
    return write_install_report(Path(install_dir) / "setup-report.json", report)


def write_install_report(target: Path, report: dict[str, Any]) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise OSError(f"setup report path is a symlink: {target}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=f".{target.stem}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                # Preserve the publication error, if any. A leftover temporary
                # file is never treated as the installation's result.
                pass
    return target
