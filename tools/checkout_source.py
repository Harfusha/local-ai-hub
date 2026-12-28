"""Bind opt-in repository benchmarks to this checkout's Python source."""
from __future__ import annotations

from pathlib import Path
import sys


def bind_checkout_source(root: Path | None = None) -> Path:
    """Prefer checkout source and reject previously imported foreign Hub modules.

    Call before importing local_ai_hub. An already-loaded installation cannot
    safely be replaced in-process, so callers must start a fresh interpreter.
    """
    root = (root or Path(__file__).resolve().parents[1]).resolve()
    source = (root / "src").resolve()
    package = source / "local_ai_hub"
    if not (package / "__init__.py").is_file():
        raise RuntimeError(f"Checkout package missing: {package}")
    for name, module in tuple(sys.modules.items()):
        if name != "local_ai_hub" and not name.startswith("local_ai_hub."):
            continue
        filename = getattr(module, "__file__", None)
        if not filename or not Path(filename).resolve().is_relative_to(package):
            raise RuntimeError(f"Foreign Hub module already loaded: {name}; start a fresh interpreter")
    source_path = str(source)
    sys.path[:] = [entry for entry in sys.path if entry != source_path]
    sys.path.insert(0, source_path)
    return source
