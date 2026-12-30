"""Versioned, recoverable migrations for the installed Hub TOML config."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import shutil
import tempfile
import tomllib
from contextlib import suppress
from pathlib import Path
from typing import Any, NamedTuple

CURRENT_CONFIG_VERSION = 1
_TABLE_HEADER = re.compile(r"^\s*\[([^\[\]]+)\]\s*(?:#.*)?(?:\r?\n)?$")
_KEY_LINE = re.compile(r"^(\s*)([A-Za-z0-9_-]+)\s*=.*(?:\r?\n)?$")
_LEGACY_TABLES = {"debug_traces", "observability.debug_traces"}
_COORDINATION_TABLES = ("coord", "coordination")
_TRACE_SETTINGS = {
    "enabled", "retention_days", "terminal_ttl_seconds", "max_bytes", "max_sessions",
    "max_events_per_session", "max_event_bytes", "max_session_text_bytes",
    "max_detail_response_bytes", "cleanup_batch_size", "max_list_limit",
}
_TRACE_PRIMARY_SETTINGS = {"max_bytes", "terminal_ttl_seconds", "retention_days"}


class ConfigMigrationError(RuntimeError):
    """A config migration failed; any verified original backup remains available."""

    def __init__(self, message: str, backup_path: Path | None = None, backups: list[Path] | None = None) -> None:
        self.backup_path = backup_path
        self.backups = list(backups or ([] if backup_path is None else [backup_path]))
        suffix = f" Verified original config backup retained at {backup_path}." if backup_path else ""
        super().__init__(message + suffix)


def _parse(text: str, path: Path) -> dict[str, Any]:
    try:
        value = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigMigrationError(f"config migration refused invalid TOML at {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigMigrationError(f"config migration refused non-table TOML at {path}")
    return value


def _section_ranges(lines: list[str]) -> list[tuple[str, int, int]]:
    headers: list[tuple[str, int]] = []
    for index, line in enumerate(lines):
        match = _TABLE_HEADER.match(line)
        if match:
            headers.append((match.group(1).strip(), index))
    return [
        (name, start, headers[i + 1][1] if i + 1 < len(headers) else len(lines))
        for i, (name, start) in enumerate(headers)
    ]


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(
            f"{_toml_key(key)} = {_toml_value(item)}" for key, item in value.items()
        ) + " }"
    raise ConfigMigrationError(f"config migration cannot preserve TOML value of type {type(value).__name__}")


def _toml_key(key: str) -> str:
    if not isinstance(key, str):
        raise ConfigMigrationError(f"config migration cannot preserve TOML key of type {type(key).__name__}")
    if re.fullmatch(r"[A-Za-z0-9_-]+", key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _set_table_value(lines: list[str], table: str, key: str, value: Any) -> None:
    for name, start, end in _section_ranges(lines):
        if name != table:
            continue
        for index in range(start + 1, end):
            match = _KEY_LINE.match(lines[index])
            if match and match.group(2) == key:
                newline = "\r\n" if lines[index].endswith("\r\n") else "\n"
                lines[index] = f"{match.group(1)}{key} = {_toml_value(value)}{newline}"
                return
        newline = "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"
        insert_at = end
        lines.insert(insert_at, f"{key} = {_toml_value(value)}{newline}")
        return
    newline = "\r\n" if any(line.endswith("\r\n") for line in lines) else "\n"
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    if lines and lines[-1].strip():
        lines.append(newline)
    lines.extend([f"[{table}]{newline}", f"{key} = {_toml_value(value)}{newline}"])


def _remove_tables(lines: list[str], names: set[str]) -> None:
    for _name, start, end in reversed(_section_ranges(lines)):
        if _name in names:
            del lines[start:end]


def _remove_table_key(lines: list[str], table: str, key: str) -> None:
    for name, start, end in _section_ranges(lines):
        if name != table:
            continue
        for index in range(start + 1, end):
            match = _KEY_LINE.match(lines[index])
            if match and match.group(2) == key:
                del lines[index]
                return


def _migrate_v0_to_v1(text: str, data: dict[str, Any], path: Path) -> str:
    sections = _section_ranges(text.splitlines(keepends=True))
    unsupported = [name for name, _start, _end in sections
                   if any(name.startswith(f"{legacy}.") for legacy in _LEGACY_TABLES)]
    if unsupported:
        raise ConfigMigrationError(f"config migration found unsupported legacy tables: {', '.join(unsupported)}")

    top_level = data.get("debug_traces")
    observability = data.get("observability", {})
    nested = observability.get("debug_traces") if isinstance(observability, dict) else None
    if top_level is not None and not isinstance(top_level, dict):
        raise ConfigMigrationError("config migration requires [debug_traces] to be a table")
    if nested is not None and not isinstance(nested, dict):
        raise ConfigMigrationError("config migration requires [observability.debug_traces] to be a table")
    legacy = top_level if top_level else nested if nested else {}
    unknown = sorted(set(legacy) - _TRACE_SETTINGS)
    if unknown:
        raise ConfigMigrationError(f"config migration cannot map legacy debug_traces keys: {', '.join(unknown)}")

    telemetry = data.get("telemetry", {})
    if not isinstance(telemetry, dict):
        raise ConfigMigrationError("config migration requires [telemetry] to be a table")
    updates: dict[str, Any] = {}
    if legacy.get("enabled") is True:
        updates["mode"] = "full"
    elif legacy.get("enabled") is False and "mode" not in telemetry:
        updates["mode"] = "minimal"
    # The old store selected its entire legacy limits table unless one of the
    # canonical storage limits was already explicit in [telemetry].
    if not (_TRACE_PRIMARY_SETTINGS & set(telemetry)):
        updates.update({key: value for key, value in legacy.items() if key != "enabled"})

    lines = text.splitlines(keepends=True)
    for name, value in updates.items():
        _set_table_value(lines, "telemetry", name, value)
    _remove_tables(lines, _LEGACY_TABLES)
    _remove_table_key(lines, "features", "dashboard")
    _remove_table_key(lines, "monitoring", "dashboard_enabled")
    _set_table_value(lines, "local_ai_hub", "config_schema_version", CURRENT_CONFIG_VERSION)
    migrated = "".join(lines)
    verified = _parse(migrated, path)
    if "debug_traces" in verified or (
        isinstance(verified.get("observability"), dict)
        and "debug_traces" in verified["observability"]
    ):
        raise ConfigMigrationError("config migration did not remove every retired debug_traces table")
    if verified.get("local_ai_hub", {}).get("config_schema_version") != CURRENT_CONFIG_VERSION:
        raise ConfigMigrationError("config migration did not write the current schema version")
    verified_features = verified.get("features", {})
    verified_monitoring = verified.get("monitoring", {})
    if (isinstance(verified_features, dict) and "dashboard" in verified_features) or (
        isinstance(verified_monitoring, dict) and "dashboard_enabled" in verified_monitoring
    ):
        raise ConfigMigrationError("config migration did not remove retired dashboard settings")
    return migrated


def _remove_retired_dashboard_settings(text: str, data: dict[str, Any], path: Path) -> str:
    features = data.get("features", {})
    if not isinstance(features, dict):
        raise ConfigMigrationError("config migration requires [features] to be a table")
    monitoring = data.get("monitoring", {})
    if not isinstance(monitoring, dict):
        raise ConfigMigrationError("config migration requires [monitoring] to be a table")
    lines = text.splitlines(keepends=True)
    _remove_table_key(lines, "features", "dashboard")
    _remove_table_key(lines, "monitoring", "dashboard_enabled")
    migrated = "".join(lines)
    verified = _parse(migrated, path)
    if isinstance(verified.get("features"), dict) and "dashboard" in verified["features"]:
        raise ConfigMigrationError("config migration did not remove the retired features.dashboard flag")
    if isinstance(verified.get("monitoring"), dict) and "dashboard_enabled" in verified["monitoring"]:
        raise ConfigMigrationError("config migration did not remove the retired monitoring.dashboard_enabled flag")
    return migrated


def _remove_retired_reranker_settings(text: str, data: dict[str, Any], path: Path) -> str:
    """Retire the known removed reranker settings without changing retrieval identity."""
    expected = dict(data)
    lines = text.splitlines(keepends=True)
    for table, keys in (("features", ("reranker",)),
                        ("models", ("reranker", "reranker_device"))):
        values = data.get(table)
        if not isinstance(values, dict):
            continue
        present = [key for key in keys if key in values]
        if not present:
            continue
        expected[table] = {key: value for key, value in values.items() if key not in present}
        for key in present:
            _remove_table_key(lines, table, key)
    migrated = "".join(lines)
    if expected != data and _parse(migrated, path) != expected:
        raise ConfigMigrationError("could not safely remove retired reranker settings")
    return migrated


def _migrate_v1_single_basalt_route(text: str, data: dict[str, Any], path: Path) -> str:
    """Convert the retired single-route shape during update, preserving its settings."""
    basalt = data.get("basalt")
    if not isinstance(basalt, dict) or "model" not in basalt:
        return text
    models = basalt.get("models")
    if models is not None and not isinstance(models, dict):
        raise ConfigMigrationError(f"config migration requires basalt.models to be a table at {path}")
    model = basalt["model"]
    if not isinstance(model, str) or not model.strip() or model != model.strip() or "\x00" in model:
        raise ConfigMigrationError(f"config migration cannot identify the legacy Basalt model at {path}")
    if models and (model not in models or not isinstance(models[model], dict)):
        raise ConfigMigrationError(f"conflicting legacy Basalt model at {path}; config unchanged")
    if models and "prefill_chunk_tokens" in basalt:
        raise ConfigMigrationError(f"ambiguous legacy Basalt prefill setting at {path}; config unchanged")
    lines = text.splitlines(keepends=True)
    _remove_table_key(lines, "basalt", "model")
    expected_basalt = dict(basalt)
    del expected_basalt["model"]
    if not models:
        route = {}
        if "prefill_chunk_tokens" in expected_basalt:
            route["prefill_chunk_tokens"] = expected_basalt.pop("prefill_chunk_tokens")
            _remove_table_key(lines, "basalt", "prefill_chunk_tokens")
        _remove_tables(lines, {"basalt.models"})
        _set_table_value(lines, "basalt", "models", {model: route})
        expected_basalt["models"] = {model: route}
    migrated = "".join(lines)
    expected = {**data, "basalt": expected_basalt}
    if _parse(migrated, path) != expected:
        raise ConfigMigrationError(f"config migration could not preserve the Basalt route at {path}")
    return migrated


def _migrate_embedding_provenance(text: str, data: dict[str, Any], path: Path) -> str:
    models = data.get("models")
    if not isinstance(models, dict):
        return text
    expected = dict(models)
    lines = text.splitlines(keepends=True)
    for old, current in (("model_digest", "embedding_digest"), ("model_revision", "embedding_revision")):
        if old not in expected:
            continue
        value = expected.pop(old)
        if not isinstance(value, str) or not value.strip():
            raise ConfigMigrationError(f"models.{old} needs a nonempty string before migration")
        if current in expected and expected[current] != value:
            raise ConfigMigrationError(f"conflicting embedding provenance in models.{old} and models.{current}; config unchanged")
        if current not in expected:
            _set_table_value(lines, "models", current, value)
        expected[current] = value
        _remove_table_key(lines, "models", old)
    migrated = "".join(lines)
    if models != expected and _parse(migrated, path) != {**data, "models": expected}:
        raise ConfigMigrationError("could not safely rewrite retired embedding provenance settings")
    return migrated


def _backup(path: Path, source_version: int) -> Path:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(f"{path.name}.backup-config-v{source_version}-{stamp}")
    shutil.copy2(path, backup)
    if backup.read_bytes() != path.read_bytes():
        backup.unlink(missing_ok=True)
        raise OSError("config backup verification failed")
    return backup


class _ConfigRewrite(NamedTuple):
    version: int
    original: str
    migrated: str


def _prepare_config_file(path: Path) -> _ConfigRewrite | None:
    if path.is_symlink():
        raise ConfigMigrationError(f"config migration requires a regular file: {path}")
    if not path.exists():
        return None
    if not path.is_file():
        raise ConfigMigrationError(f"config migration requires a regular file: {path}")
    text = path.read_text(encoding="utf-8")
    data = _parse(text, path)
    hub = data.get("local_ai_hub", {})
    if not isinstance(hub, dict):
        raise ConfigMigrationError("config migration requires [local_ai_hub] to be a table")
    raw_version = hub.get("config_schema_version", 0)
    if isinstance(raw_version, bool) or not isinstance(raw_version, int) or raw_version < 0:
        raise ConfigMigrationError("local_ai_hub.config_schema_version must be a non-negative integer")
    if raw_version > CURRENT_CONFIG_VERSION:
        raise ConfigMigrationError(
            f"config schema version {raw_version} is newer than supported version {CURRENT_CONFIG_VERSION}; config unchanged"
        )
    has_legacy = "debug_traces" in data or (
        isinstance(data.get("observability"), dict) and "debug_traces" in data["observability"]
    )
    features = data.get("features", {})
    monitoring = data.get("monitoring", {})
    has_retired_dashboard = (isinstance(features, dict) and "dashboard" in features) or (
        isinstance(monitoring, dict) and "dashboard_enabled" in monitoring
    )
    if raw_version == CURRENT_CONFIG_VERSION:
        if has_legacy:
            raise ConfigMigrationError("current config schema contains retired debug_traces tables; config unchanged")
        migrated = _remove_retired_dashboard_settings(text, data, path) if has_retired_dashboard else text
    else:
        migrated = _migrate_v0_to_v1(text, data, path)
    migrated = _migrate_v1_single_basalt_route(
        migrated, data if migrated == text else _parse(migrated, path), path,
    )
    migrated = _migrate_embedding_provenance(
        migrated, data if migrated == text else _parse(migrated, path), path,
    )
    migrated = _remove_retired_reranker_settings(
        migrated, data if migrated == text else _parse(migrated, path), path,
    )
    return _ConfigRewrite(raw_version, text, migrated)


def _legacy_coord_gate(base: dict[str, Any], runtime: dict[str, Any]) -> bool:
    for table in _COORDINATION_TABLES:
        if table in base or table in runtime:
            return runtime.get(table, {}).get("enabled", base.get(table, {}).get("enabled", True))
    return True


def _rewrite_coord_gate(
    path: Path, text: str, data: dict[str, Any], enabled: bool | None, *, remove_tables: bool = True,
) -> str:
    lines = text.splitlines(keepends=True)
    expected = dict(data)
    if remove_tables:
        for table in _COORDINATION_TABLES:
            expected.pop(table, None)
        _remove_tables(lines, set(_COORDINATION_TABLES))
    if enabled is not None and data.get("features", {}).get("coord") is not enabled:
        _set_table_value(lines, "features", "coord", enabled)
        expected["features"] = {**data.get("features", {}), "coord": enabled}
    migrated = "".join(lines)
    if _parse(migrated, path) != expected:
        raise ConfigMigrationError(f"could not safely rewrite retired coordination settings at {path}")
    return migrated


def _coordination_rewrites(
    base_path: Path, prepared: dict[Path, _ConfigRewrite],
) -> list[tuple[Path, _ConfigRewrite]]:
    configs = {path: _parse(rewrite.migrated, path) for path, rewrite in prepared.items()}
    if not any(table in data for data in configs.values() for table in _COORDINATION_TABLES):
        return list(prepared.items())
    for path, data in configs.items():
        for table in _COORDINATION_TABLES:
            settings = data.get(table, {})
            if (not isinstance(settings, dict) or set(settings) - {"enabled"}
                    or type(settings.get("enabled", True)) is not bool):
                raise ConfigMigrationError(f"retired [{table}] at {path} can only migrate a boolean enabled setting")
        features = data.get("features", {})
        if not isinstance(features, dict) or type(features.get("coord", True)) is not bool:
            raise ConfigMigrationError(f"features.coord at {path} must be a boolean before coordination migration")

    companion = base_path.with_name("config.runtime.toml")
    runtime_path = companion if companion != base_path else None
    base = configs.get(base_path, {})
    runtime = configs.get(runtime_path, {})
    base_feature = base.get("features", {}).get("coord", True)
    runtime_feature = runtime.get("features", {}).get("coord")
    base_gate = _legacy_coord_gate(base, {})
    base_enabled = base_feature and base_gate
    effective_feature = base_feature if runtime_feature is None else runtime_feature
    enabled = effective_feature and _legacy_coord_gate(base, runtime)
    desired = {
        base_path: base_enabled if base_enabled != base_feature else None,
        runtime_path: enabled if enabled != base_enabled or runtime_feature is not None else None,
    }
    final = {
        path: rewrite._replace(migrated=_rewrite_coord_gate(path, rewrite.migrated, configs[path], desired[path]))
        for path, rewrite in prepared.items()
    }
    if base_gate or not enabled:
        return list(reversed(final.items()))

    # Keep an override that lifts a base legacy veto effective after either file is replaced.
    writes = []
    if runtime_feature is None:
        assert runtime_path is not None
        rewrite = prepared[runtime_path]
        intermediate = _rewrite_coord_gate(runtime_path, rewrite.migrated, runtime, True, remove_tables=False)
        writes.append((runtime_path, rewrite._replace(migrated=intermediate)))
        migrated = _rewrite_coord_gate(runtime_path, intermediate, _parse(intermediate, runtime_path), True)
        final[runtime_path] = _ConfigRewrite(rewrite.version, intermediate, migrated)
    return [*writes, *final.items()]


def _write_config_migration(path: Path, rewrite: _ConfigRewrite, backup: Path | None) -> Path:
    temporary: Path | None = None
    try:
        if path.is_symlink() or path.read_text(encoding="utf-8") != rewrite.original:
            raise ConfigMigrationError(f"config changed during migration preflight: {path}")
        if backup is None:
            backup = _backup(path, rewrite.version)
        mode = path.stat().st_mode
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", dir=path.parent,
                                         prefix=f".{path.name}.migrate-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(rewrite.migrated)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        return backup
    except Exception as exc:
        if backup is not None:
            raise ConfigMigrationError(f"config migration failed: {exc}", backup, [backup]) from exc
        raise ConfigMigrationError(f"config migration failed: {exc}") from exc
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def run_config_migrations(config_path: Path | str) -> dict[str, Any]:
    """Migrate base and runtime override TOML before the new runtime opens either."""
    base = Path(config_path)
    prepared = {
        path: candidate
        for path in dict.fromkeys((base, base.with_name("config.runtime.toml")))
        if (candidate := _prepare_config_file(path)) is not None
    }
    backups: dict[Path, Path] = {}
    for path, candidate in _coordination_rewrites(base, prepared):
        if candidate.original == candidate.migrated:
            continue
        try:
            backups[path] = _write_config_migration(path, candidate, backups.get(path))
        except ConfigMigrationError as exc:
            raise ConfigMigrationError(str(exc), backups=list(dict.fromkeys((*backups.values(), *exc.backups)))) from exc
    status = "migrated" if backups else "current" if prepared else "absent"
    return {"status": status, "version": CURRENT_CONFIG_VERSION, "backups": [str(backups[path]) for path in prepared if path in backups]}
