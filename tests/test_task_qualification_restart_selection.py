"""Persist synthetic qualification and resolve it in a fresh interpreter."""

import json
import subprocess
import sys

from capability_evidence_support import config
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.task_qualification import persist_task_qualification
from test_task_qualification import recorded_run


def test_reviewed_route_survives_restart_and_revocation(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    store = ArtifactStore(tmp_path)
    persist_task_qualification(store, cfg, recorded_run(), reviewed=True, activate=True)
    script = """
import json, sys
sys.path.insert(0, "tests")
from capability_evidence_support import config
from local_ai_hub.model_capability_matrix import load_execution_manifest, select_task_route
cfg = {**config(), "server": {"state_dir": sys.argv[1]}}
manifest = load_execution_manifest(cfg)
options = dict(purpose="log_level", language="en", input_tokens=20, output_tokens=20, label_count=2)
route = select_task_route(manifest, "classify", **options)
wrong = select_task_route(manifest, "classify", **{**options, "purpose": "other"})
print(json.dumps({"model": route["model"] if route else None, "wrong": wrong,
                  "generation": manifest["generation_id"]}))
"""

    def restart():
        return json.loads(subprocess.check_output(
            [sys.executable, "-c", script, str(tmp_path)], text=True,
        ))

    first = restart()
    assert first["model"] == "small:1.5b" and first["wrong"] is None
    failed = recorded_run()
    failed["run_id"] = "restart-reviewed-failure"
    failed["cases"][0]["output"]["path"] = "invented/file.py"
    persist_task_qualification(store, cfg, failed, reviewed=True, activate=True)
    second = restart()
    assert second["model"] is None and second["wrong"] is None
    assert second["generation"] != first["generation"]
