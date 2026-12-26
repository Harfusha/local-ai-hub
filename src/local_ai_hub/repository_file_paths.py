from pathlib import Path, PureWindowsPath


def repository_file(root: Path, raw: str) -> tuple[str, Path] | None:
    """Resolve a repository-relative file without following paths outside the root."""
    normalized = raw.replace("\\", "/")
    relative = Path(normalized)
    if not normalized or relative.is_absolute() or PureWindowsPath(normalized).drive or ".." in relative.parts:
        return None
    try:
        resolved = (root / relative).resolve()
        resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return None
    return relative.as_posix(), resolved
