import hashlib
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.preprocess import ProjectPreprocessor, _RetryablePreprocessingError
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("data, valid", [
    ({"rules": [{"count": 1}]}, True),
    ({"rules": [{"count": True}]}, False),
    ({"rules": [{"count": 0}]}, False),
    ({"rules": [{}]}, False),
    ({"rules": [], "extra": 1}, False),
])
def test_worker_checks_nested_output_before_reporting_success(tmp_path, monkeypatch, data, valid):
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)
    worker = IdleGPUWorker(
        {"server": {"state_dir": str(tmp_path)}, "models": {"background_code": "model"}},
        SimpleNamespace(foreground_busy=lambda: False),
    )
    worker.runtime = SimpleNamespace(request_interruptible=lambda *args, **kwargs: {
        "response": json.dumps(data), "done": True,
    })
    schema = {
        "type": "object", "additionalProperties": False, "required": ["rules"],
        "properties": {"rules": {"type": "array", "items": {
            "type": "object", "required": ["count"],
            "properties": {"count": {"type": "integer", "minimum": 1}},
        }}},
    }
    result = worker._generate_one(
        {"prompt": "extract", "system": "sys", "schema": schema, "max_tokens": 100},
        preemptible=False, preprocessing=True,
    )
    assert result["success"] is valid, result
    if valid:
        assert result["data"] == data
    else:
        assert result["error_code"] == "invalid_preprocess_json"
        assert result["_lah_backend_completed"] is True
        assert "data" not in result


def test_transient_generation_retries_without_publishing_error_cards(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    source = b"class Thing:\n    pass\n"
    (root / "src" / "thing.py").write_bytes(source)
    model = "configured-model"
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {
        "enabled": False, "model": model, "reject_temp_projects": False,
        "disable_llm_card_synthesis": True, "prefer_deterministic_modules": False,
    }}
    calls = []

    def generate(tasks, **kwargs):
        task, = tasks
        kind = task["source"]
        calls.append(kind)
        if calls.count(kind) == 1:
            return [{"success": False, "retryable": True, "operation_not_started": True,
                     "retry_after_seconds": 30, "error": "temporarily unavailable"}]
        data = {"purpose": "Defines the Thing class", "dependencies": [], "risks": []}
        if kind == "preprocess:file-card":
            data.update(symbols=["Thing"], side_effects=[], tests=[], keywords=["thing"],
                        evidence=[{"field": "purpose", "value": data["purpose"], "quote": "class Thing:"}])
        else:
            data.update(entry_points=[], invariants=[], validation=[])
        return [{"success": True, "model": model, "data": data}]

    gpu = SimpleNamespace(ready=lambda: True, generate_many=generate)
    rag = SimpleNamespace(index_reset=False, workspace_id=lambda _root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config), background_gpu=gpu)
    key = str(root)
    try:
        prep.enabled = True
        assert prep.register(key)["success"]
        monkeypatch.setattr(prep, "_yield", lambda: False)
        with closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) VALUES(?,?,?,?,1,0)",
                (key, "src/thing.py", hashlib.sha256(source).hexdigest(), len(source)),
            )
            con.commit()
        assert prep._step_file_card({"root": key, "phase": "files"})
        prep.cfg["disable_llm_card_synthesis"] = False
        row = {"root": key, "phase": "file_card_enrichment"}
        prep._step_file_card(row)
        assert calls == ["preprocess:file-card"]
        with closing(prep._connect()) as con:
            current = con.execute("SELECT model FROM file_refs JOIN content_cards USING(card_key)").fetchone()
            assert current[0].startswith("deterministic")
            pending = con.execute("SELECT status,retry_after FROM file_card_enrichment").fetchone()
            assert pending[0] != "complete" and pending[1] > 0
            con.execute("UPDATE file_card_enrichment SET retry_after=0")
            con.commit()
        prep._file_card_model_paused_until.clear()
        assert prep._step_file_card(row)
        with closing(prep._connect()) as con:
            assert con.execute("SELECT status FROM file_card_enrichment").fetchone()[0] == "complete"
            assert con.execute("SELECT model FROM file_refs JOIN content_cards USING(card_key)").fetchone()[0] == model
        module = {"root": key, "phase": "modules"}
        with pytest.raises(_RetryablePreprocessingError):
            prep._step_module(module)
        assert [item[0] for item in prep._modules_needing_card(key)] == ["src"]
        assert prep._step_module(module)
        assert prep._modules_needing_card(key) == []
        assert calls == ["preprocess:file-card"] * 2 + ["preprocess:module"] * 2
    finally:
        prep.close()
