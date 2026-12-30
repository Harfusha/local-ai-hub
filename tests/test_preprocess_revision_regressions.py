from pathlib import Path
from unittest.mock import patch

from local_ai_hub.preprocess import checked_relative_source


def test_checked_relative_source_rejects_resolution_loops(tmp_path: Path) -> None:
    # Path.resolve raises RuntimeError for symlink loops on supported Python versions.
    with patch.object(Path, "resolve", side_effect=RuntimeError("symlink loop")):
        assert checked_relative_source(tmp_path, "loop.py") == "escaped"
