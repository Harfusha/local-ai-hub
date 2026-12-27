"""Synthetic bounded declaration metadata, without source or RAG calls."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as N

import pytest

from local_ai_hub import registered_knowledge_metadata as metadata
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError
from tools.desktop_dispatch import dispatch
from tools import desktop_dispatch_observability


def test_knowledge_metadata_fair_sample_and_content_not_returned(tmp_path, monkeypatch):
    root = str(tmp_path.resolve())
    project_id = "12345678-1234-1234-1234-123456789abc"
    for folder in metadata._KINDS.values():
        directory = tmp_path / metadata._DIR / folder
        directory.mkdir(parents=True)
        for name in ("b.json","a.json","c.json"):
            (directory / name).write_text("synthetic", encoding="utf-8")
    calls = []
    class Store:
        def __init__(self, path, *, read_only):
            assert read_only is True
            self.root = Path(path)
        def read_epoch(self):
            return "epoch"
        def require_read_epoch(self, epoch):
            assert epoch == "epoch"
        def manifest(self):
            return {"project_id":project_id,"mode":"shared"},"revision"
        def get(self, kind, record_id, *, verify_sources):
            assert verify_sources is False
            calls.append((kind,record_id))
            return {"record":{"project_id":project_id,"kind":kind,"id":record_id,
                              "payload":{"layer":"intended","statement":"synthetic private statement"}}}
    monkeypatch.setattr(metadata,"RepoKnowledgeStore",Store)
    monkeypatch.setattr(metadata,"_evidence_path_under_root",lambda rr,relative,strict:Path(rr)/relative)
    result = metadata.preview_knowledge_metadata(root)
    assert result["checked_records"] == 12 and len(calls) == 12
    assert result["complete"] is False and len(result["kinds"]) == 11
    assert {kind for kind,_ in calls} == set(metadata._KINDS)
    assert all(kind["capped"] for kind in result["kinds"])
    assert all(set(record) == {"record_id","layer"} for kind in result["kinds"] for record in kind["records"])
    assert "synthetic private statement" not in repr(result)
    class Changed(Store):
        def require_read_epoch(self, epoch):
            raise RepoPlanConflictError("synthetic concurrent publication")
    monkeypatch.setattr(metadata,"RepoKnowledgeStore",Changed)
    with pytest.raises(RepoPlanConflictError):
        metadata.preview_knowledge_metadata(root)


def test_knowledge_metadata_bridge_uses_exact_read_only_get(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"declared_knowledge_metadata","root":root,
               "record_limit":12,"kind_limit":2,"kinds":[]}
    calls = []
    def checked_get(control, path):
        calls.append(path)
        return receipt
    monkeypatch.setattr(desktop_dispatch_observability,"checked_get",checked_get)
    bridge = N(explicit_root=lambda value:value,text_field=lambda args,key,limit:args[key])
    assert dispatch(bridge,None,{"op":"read","args":{"root":root,"view":"Knowledge",
        "knowledge_metadata_preview":True}}) == receipt
    assert len(calls) == 1 and calls[0].startswith("/api/repo/knowledge/metadata-preview?")
    with pytest.raises(ValueError):
        dispatch(bridge,None,{"op":"read","args":{"root":root,"view":"Knowledge",
            "knowledge_metadata_preview":True,"query":"not metadata"}})
