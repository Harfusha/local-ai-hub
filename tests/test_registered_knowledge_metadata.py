"""Synthetic bounded declaration metadata, without source or RAG calls."""
from __future__ import annotations

from pathlib import Path, PurePosixPath
import stat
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
            payload={"layer":"intended","statement":"synthetic private statement"}
            if kind=="observation":
                payload["domain"]="business_logic"
            return {"record":{"project_id":project_id,"kind":kind,"id":record_id,"payload":payload,
                              "provenance":{"origin_kind":"human_review" if kind in {"process","business_rule","observation"} else "manual"}}}
    monkeypatch.setattr(metadata,"RepoKnowledgeStore",Store)
    monkeypatch.setattr(metadata,"_evidence_path_under_root",lambda rr,relative,strict:Path(rr)/relative)
    result = metadata.preview_knowledge_metadata(root)
    assert result["checked_records"] == 12 and len(calls) == 12
    assert result["complete"] is False and len(result["kinds"]) == 11
    assert {kind for kind,_ in calls} == set(metadata._KINDS)
    assert all(kind["capped"] for kind in result["kinds"])
    assert all(set(record) == {"record_id","layer"} for kind in result["kinds"] for record in kind["records"])
    assert "synthetic private statement" not in repr(result)
    assert result["business_declaration_sample"] == {
        "records":8,"review_markers_recorded":3,"complete":False,
    }
    class Changed(Store):
        def require_read_epoch(self, epoch):
            raise RepoPlanConflictError("synthetic concurrent publication")
    monkeypatch.setattr(metadata,"RepoKnowledgeStore",Changed)
    with pytest.raises(RepoPlanConflictError):
        metadata.preview_knowledge_metadata(root)


def test_knowledge_metadata_bridge_uses_exact_read_only_get(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    receipt = {"success":True,"scope":"declared_knowledge_metadata","root":root,
               "record_limit":12,"kind_limit":2,"kinds":[],"business_declaration_sample":None}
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


def _virtual_sample(monkeypatch, directories, records, *, initialized=True):
    """Run the actual preview with an isolated fake filesystem and record reader."""
    root="/synthetic-knowledge-root"
    project_id="12345678-1234-1234-1234-123456789abc"
    folder_entries={str(PurePosixPath(root)/metadata._DIR/metadata._KINDS[kind]):entries
                    for kind,entries in directories.items()}
    manifest_path=str(PurePosixPath(root)/metadata._MANIFEST)
    calls=[]

    class VirtualPath:
        def __init__(self, path):
            self.value=PurePosixPath(str(path))
        def __str__(self):
            return str(self.value)
        def __eq__(self, other):
            return isinstance(other,VirtualPath) and self.value==other.value
        def __truediv__(self, other):
            return VirtualPath(self.value/other)
        def is_absolute(self):
            return self.value.is_absolute()
        def exists(self):
            return str(self)==manifest_path and initialized
        @property
        def name(self):
            return self.value.name
        @property
        def suffix(self):
            return self.value.suffix
        @property
        def stem(self):
            return self.value.stem
        def stat(self):
            entries=folder_entries.get(str(self))
            if entries is None:
                raise FileNotFoundError(str(self))
            if entries=="unknown":
                raise OSError("synthetic unavailable directory")
            return N(st_mode=stat.S_IFDIR,st_dev=1,st_ino=sum(map(ord,str(self))),
                     st_mtime_ns=1,st_ctime_ns=1)
        def iterdir(self):
            entries=folder_entries[str(self)]
            assert isinstance(entries,list)
            return iter(self/name for name in entries)

    class Store:
        def __init__(self,path,*,read_only):
            assert read_only is True
            self.root=VirtualPath(path)
        def read_epoch(self):
            return "epoch"
        def require_read_epoch(self,epoch):
            assert epoch=="epoch"
        def manifest(self):
            if not initialized:
                raise FileNotFoundError(manifest_path)
            return {"project_id":project_id,"mode":"shared"},"revision"
        def get(self,kind,record_id,*,verify_sources):
            assert verify_sources is False
            calls.append((kind,record_id))
            meta=records.get((kind,record_id),{})
            payload={"layer":"intended","statement":"synthetic statement never returned"}
            if "domain" in meta:
                payload["domain"]=meta["domain"]
            return {"record":{"project_id":meta.get("project_id",project_id),"kind":kind,
                              "id":record_id,"payload":payload,
                              "provenance":meta.get("provenance",{"origin_kind":"manual"})}}

    monkeypatch.setattr(metadata,"Path",VirtualPath)
    monkeypatch.setattr(metadata,"RepoKnowledgeStore",Store)
    monkeypatch.setattr(metadata,"_evidence_path_under_root",
                        lambda rr,relative,strict:VirtualPath(rr)/relative)
    return metadata.preview_knowledge_metadata(root),calls


def test_business_sample_classifies_domain_and_review_markers_without_extra_reads(monkeypatch):
    result,calls=_virtual_sample(monkeypatch,{
        "requirement":["reviewed.json","manual.json"],
        "observation":["business-observed.json","technical-observed.json"],
        "business_rule":["rule.json"],
        "glossary":["a.json","b.json","c.json"],
    },{
        ("requirement","reviewed"):{"provenance":{"origin_kind":"human_review"}},
        ("observation","business-observed"):{"domain":"business_logic"},
        ("observation","technical-observed"):{"domain":"technical",
            "provenance":{"origin_kind":"human_review"}},
        ("business_rule","rule"):{"provenance":{"origin_kind":"manual","review_ref":"synthetic-review"}},
        ("glossary","a"):{"provenance":{"origin_kind":"human_review"}},
    })
    assert len(calls)==result["checked_records"]==7
    assert result["complete"] is False  # non-business glossary directory capped
    assert result["business_declaration_sample"]=={
        "records":4,"review_markers_recorded":2,"complete":True,
    }
    assert all(set(row)=={"record_id","layer"} for group in result["kinds"] for row in group["records"])
    assert "synthetic statement never returned" not in repr(result)
    assert "synthetic-review" not in repr(result)


def test_business_sample_unknown_directory_or_uninitialized_is_not_a_complete_empty_sample(monkeypatch):
    result,calls=_virtual_sample(monkeypatch,{"observation":"unknown"},{})
    assert calls==[]
    assert result["business_declaration_sample"]=={
        "records":0,"review_markers_recorded":0,"complete":False,
    }
    result,calls=_virtual_sample(monkeypatch,{},{},initialized=False)
    assert calls==[] and result["state"]=="not_initialized"
    assert result["business_declaration_sample"] is None


def test_capped_or_invalid_business_kind_does_not_claim_complete_metadata(monkeypatch):
    result,calls=_virtual_sample(monkeypatch,{"business_rule":["a.json","b.json","c.json"]},{
        ("business_rule","a"):{"provenance":{"origin_kind":"human_review"}},
        ("business_rule","b"):{"project_id":"foreign-project"},
    })
    assert calls==[("business_rule","a"),("business_rule","b")]
    assert result["invalid_records"]==1
    assert result["business_declaration_sample"]=={
        "records":1,"review_markers_recorded":1,"complete":False,
    }
