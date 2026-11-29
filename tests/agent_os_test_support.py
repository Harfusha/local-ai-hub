from __future__ import annotations

import json
import uuid
from pathlib import Path


def bootstrap_shared_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    project_file = root / ".local-ai-hub" / "project.json"
    if not project_file.exists():
        project_file.parent.mkdir(parents=True, exist_ok=True)
        project_file.write_text(json.dumps({
            "schema_version": 1,
            "project_id": str(uuid.uuid5(uuid.NAMESPACE_URL, str(root.resolve()))),
            "mode": "shared",
        }), encoding="utf-8")
    return root
