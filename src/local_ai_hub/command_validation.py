"""Command-name helpers for identifying safe validation executables."""

from __future__ import annotations

import ntpath
import re
from collections.abc import Iterable, Sequence
from typing import Any

from .command_policy import _classification_result


PHP_VALIDATORS = frozenset({"phpunit", "phpstan", "pest"})
FORMATTER_EXECUTABLES = frozenset({"black", "isort"})


def classify_php_validation_script(
    script_path: str, config: dict[str, Any]
) -> dict[str, Any] | None:
    """Classify a PHP validator invoked as a script path."""
    script_name = ntpath.basename(script_path.replace("/", "\\"))
    return classify_validation_tool(
        script_name, PHP_VALIDATORS, config, "PHP validation tool"
    )


def is_validation_executable(executable_name: str, validator_names: Iterable[str]) -> bool:
    """Match a validator name or its numeric hyphenated version suffix."""
    if not isinstance(executable_name, str):
        return False

    for validator_name in validator_names:
        if executable_name == validator_name:
            return True
        prefix = f"{validator_name}-"
        if not executable_name.startswith(prefix):
            continue
        version_parts = executable_name[len(prefix) :].split(".")
        if version_parts and all(
            part.isascii() and part.isdigit() for part in version_parts
        ):
            return True

    return False


def _validation_classification(
    config: dict[str, Any], reason: str
) -> dict[str, Any]:
    return _classification_result(
        "validation", cacheable=True,
        allowed=bool(config.get("allow_validation", True)),
        replay_safe=True, reason=reason,
    )


def classify_validation_tool(
    executable_name: str,
    validator_names: Iterable[str],
    config: dict[str, Any],
    reason: str,
) -> dict[str, Any] | None:
    if not is_validation_executable(executable_name, validator_names):
        return None

    return _validation_classification(config, reason)


def is_source_editing_linter(executable_name: str, arguments: Sequence[str]) -> bool:
    """Identify explicit source edits before classifying a lint as validation."""
    executable_name = re.sub(r"-[0-9]+(?:\.[0-9]+)*$", "", executable_name.lower())
    args = [arg.lower() for arg in arguments]
    if any(arg in args for arg in {"--help", "-h", "--version"}):
        return False
    if executable_name == "prettier":
        return "--write" in args or "-w" in args
    if executable_name == "gofmt":
        return "-w" in args
    if executable_name == "clang-format":
        return "-i" in args
    if executable_name == "rustfmt":
        if "--check" in args or "--emit=stdout" in args or "--emit=coverage" in args:
            return False
        if "--emit" in args and args[args.index("--emit") + 1:][:1] != ["files"]:
            return False
        return any(not arg.startswith("-") for arg in args)
    if executable_name == "ruff":
        if args and args[0] == "format":
            return not any(flag in args for flag in {"--check", "--diff"})
        return any(flag in args for flag in {"--fix", "--fix-only"})
    if executable_name in {"eslint", "oxlint", "markdownlint"}:
        return "--fix" in args
    if executable_name == "biome":
        return "--write" in args or "-w" in args
    return False


def classify_formatter_command(
    executable_name: str, arguments: Iterable[str], config: dict[str, Any]
) -> dict[str, Any] | None:
    arguments = list(arguments)
    if is_source_editing_linter(executable_name, arguments):
        return _classification_result(
            "mutating", cacheable=False,
            allowed=bool(config.get("allow_mutating", False)),
            reason=f"{executable_name} modifies source",
        )
    if (
        (executable_name == "prettier" and any(flag in arguments for flag in {"--check", "-c", "--list-different", "-l"}))
        or (executable_name == "gofmt" and any(flag in arguments for flag in {"-l", "-d"}))
        or (executable_name == "rustfmt" and "--check" in arguments)
        or (executable_name == "clang-format" and any(flag in arguments for flag in {"--dry-run", "-n"}))
    ):
        return _validation_classification(config, f"{executable_name} validation")
    if executable_name not in FORMATTER_EXECUTABLES:
        return None

    if any(flag in arguments for flag in {"--check", "--diff"}):
        return _validation_classification(config, f"{executable_name} check")

    return _classification_result(
        "mutating", cacheable=False,
        allowed=bool(config.get("allow_mutating", False)),
        reason=f"{executable_name} format without --check",
    )
