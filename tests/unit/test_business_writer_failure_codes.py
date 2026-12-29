import hashlib

import pytest

from local_ai_hub import repo_knowledge_discovery as discovery
from local_ai_hub.preprocess_cards import _public_business_source_scan
from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError, RepoPlanValidationError


@pytest.mark.parametrize(("error", "code"), [
    (RepoPlanConflictError("private conflict detail"), "writer_conflict"),
    (RepoPlanValidationError("private record detail"), "writer_invalid_record"),
    (OSError("private filesystem detail"), "writer_io_error"),
])
@pytest.mark.parametrize("kind", ["rule", "transition"])
def test_writer_failure_is_bounded_and_reaches_public_scan(tmp_path, monkeypatch, error, code, kind):
    source = tmp_path / "orders.py"
    source.write_text("order = 1\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    class Store:
        def __init__(self, _root):
            pass

        def manifest(self):
            return {"mode": "shared", "project_id": "project"}, "revision"

        def get(self, *_args, **_kwargs):
            raise FileNotFoundError

        def save(self, *_args, **_kwargs):
            raise error

    record = {"id": "candidate", "project_id": "project"}
    monkeypatch.setattr(discovery, "RepoKnowledgeStore", Store)
    monkeypatch.setattr(discovery, "auto_publish_authorized", lambda *_args: True)
    monkeypatch.setattr(discovery, "business_rule_candidate_from_file_card", lambda *_args: [record])
    monkeypatch.setattr(discovery, "_process_candidate_from_file_card", lambda *_a, **_kw: record)
    monkeypatch.setattr(
        discovery, "_source_publication_items",
        lambda *_args: ([{}], [], [], None, None) if kind == "rule" else ([], [{}], [], None, None),
    )
    page = discovery.publish_source_business_page({}, str(tmp_path), source.name, digest)
    assert page == {"status": code, "next_offset": None}
    public = _public_business_source_scan({
        "status": "publication_unavailable", "last_publication_failure_code": page["status"],
    })
    assert public["last_failure_code"] == code
    assert "private" not in repr(public)
