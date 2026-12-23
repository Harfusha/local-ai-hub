"""Pure language-specific import statement formatting helpers."""

import re
from pathlib import Path


def language_for_path(path: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix == ".cs":
        return "csharp"
    if suffix == ".php":
        return "php"
    if suffix in {".ts", ".tsx", ".mts", ".cts"}:
        return "typescript"
    if suffix in {".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"}:
        return "javascript"
    return "auto"


def _format_csharp(_symbol: str, container: str, _path: str, source: str, _module_root: str | None) -> str:
    namespace = container
    if not namespace:
        match = re.search(r"(?m)^\s*namespace\s+([A-Za-z_][A-Za-z0-9_.]*)", source)
        namespace = match.group(1) if match else ""
    return f"using {namespace};" if namespace else ""


def _format_php(symbol: str, container: str, _path: str, source: str, _module_root: str | None) -> str:
    namespace = container
    if not namespace:
        match = re.search(r"(?m)^\s*namespace\s+([A-Za-z_][A-Za-z0-9_\\]*)", source)
        namespace = match.group(1) if match else ""
    fqn = f"{namespace}\\{symbol}" if namespace else symbol
    return f"use {fqn};"


def _strip_module_root(parts: list[str], module_root: str | None) -> list[str]:
    root_parts = list(Path(module_root.replace("\\", "/")).parts) if module_root else []
    if root_parts and parts[:len(root_parts)] == root_parts:
        return parts[len(root_parts):]
    return parts


def _python_module_name(path: str, module_root: str | None) -> str | None:
    mod_path = Path(path.replace("\\", "/"))
    without_suffix = mod_path.with_suffix("") if mod_path.suffix else mod_path
    parts = _strip_module_root(list(without_suffix.parts), module_root)
    parts = [part for part in parts if part not in {".", ""}]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not all(part.isidentifier() for part in parts):
        return None
    return ".".join(parts)


def _format_python(symbol: str, _container: str, path: str, _source: str, module_root: str | None) -> str:
    module = _python_module_name(path, module_root)
    if module is None:
        return ""
    return f"from {module} import {symbol}" if module else f"import {symbol}"


def _format_javascript(symbol: str, _container: str, path: str, _source: str, _module_root: str | None) -> str:
    normalized = path.replace("\\", "/")
    pth = Path(normalized)
    if pth.suffix.lower() in {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}:
        normalized = str(pth.with_suffix("")).replace("\\", "/")
    if not normalized.startswith("."):
        normalized = "./" + normalized
    normalized = normalized.replace("'", "\\'").replace("\n", "\\n").replace("\r", "\\r")
    return f"import {{ {symbol} }} from '{normalized}';"


_IMPORT_FORMATTERS = {
    "csharp": _format_csharp,
    "php": _format_php,
    "python": _format_python,
    "typescript": _format_javascript,
    "javascript": _format_javascript,
}


def import_for(
    symbol: str,
    container: str,
    path: str,
    lang: str,
    source: str,
    *,
    module_root: str | None = None,
) -> str:
    formatter = _IMPORT_FORMATTERS.get(lang)
    if formatter is None:
        return ""
    return formatter(symbol, container, path, source, module_root)
