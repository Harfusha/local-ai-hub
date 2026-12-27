import asyncio
import hashlib

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.evidence import EvidenceStore
from local_ai_hub.evidence_paging import (
    evidence_page_request, project_evidence_page, matches_verified_evidence_page,
)


@pytest.mark.parametrize("fields", [
    {"slices": None}, {"slices": []},
    {"slices": [{"offset": 0, "max_chars": 1}]} | {"offset": 0},
    {"slices": [{"offset": False, "max_chars": 1}]},
    {"slices": [{"offset": 0, "max_chars": 1, "other": 2}]},
    {"slices": [{"offset": 0, "max_chars": 50000}, {"offset": 1, "max_chars": 1}]},
    {"slices": [{"offset": 0, "max_chars": 1}] * 17},
    {"offset": 0}, {"max_chars": 1}, {"offset": -1, "max_chars": 1},
    {"offset": True, "max_chars": 1}, {"offset": 0, "max_chars": True},
    {"offset": 0, "max_chars": 50001}, {"offset": 0, "max_chars": 1, "verify": "true"},
    {"offset": 0, "max_chars": 1, "root": "/foreign"},
])
def test_bounded_request_rejects_malformed_shape(fields):
    with pytest.raises(ValueError):
        evidence_page_request({"evidence_id": "E" + "0" * 20, **fields})


def test_project_page_retains_original_verified_receipt(tmp_path):
    text = "one\nΩ🙂\ntwo\n"
    raw = text.encode("utf-8")
    (tmp_path / "source.py").write_bytes(raw)
    store = EvidenceStore(tmp_path / "state")
    evidence_id = store.put(str(tmp_path), {
        "path": "source.py", "file_sha256": hashlib.sha256(raw).hexdigest(),
        "start_line": 1, "end_line": 3, "text": text,
    })
    for stale in (False, True):
        if stale:
            (tmp_path / "source.py").write_bytes(raw.replace(b"one", b"new"))
        original = store.get(evidence_id, verify=True, root=str(tmp_path))
        assert original["stale"] is stale and original["source_verified"] is not stale
        assert evidence_page_request({"evidence_id": evidence_id, "verify": True}) is None
        for fields in ({"offset": 4, "max_chars": 2}, {"offset": len(text), "max_chars": 6},
                       {"offset": len(text) - 2, "max_chars": 200},
                       {"slices": [{"offset": 4, "max_chars": 2}, {"offset": len(text), "max_chars": 2}]}):
            request = evidence_page_request({"evidence_id": evidence_id, **fields})
            page = project_evidence_page(original, request)
            assert all(page[key] == original[key] for key in original if key != "text")
            assert matches_verified_evidence_page(page, evidence_id, request)
        assert project_evidence_page(original, {"offset": len(text) + 1, "max_chars": 1})["status_code"] == 400
        assert not matches_verified_evidence_page(original, evidence_id, {"offset": 0, "max_chars": 1})


@pytest.mark.parametrize("damage", ["old_full", "missing_verification", "wrong_id", "wrong_text_length",
                                   "wrong_next_offset", "unverified_success", "wrong_total_type"])
def test_mcp_rejects_invalid_bounded_server_reply_once(monkeypatch, damage):
    evidence_id = "E" + "a" * 20
    raw = {"success": True, "evidence_id": evidence_id, "root": "repo", "path": "a.py",
           "file_sha256": "a" * 64, "start_line": 1, "end_line": 1, "text": "abcdefghij",
           "stale": False, "source_verified": True}
    request = {"offset": 2, "max_chars": 3}
    page = project_evidence_page(raw, request)
    if damage == "old_full":
        page = raw
    elif damage == "missing_verification":
        page.pop("source_verified")
    elif damage == "wrong_id":
        page["evidence_id"] = "E" + "b" * 20
    elif damage == "wrong_text_length":
        page["text"] = "too long"
    elif damage == "wrong_next_offset":
        page["next_offset"] += 1
    elif damage == "unverified_success":
        page["source_verified"] = False
    elif damage == "wrong_total_type":
        page["total_chars"] = True
    calls = []
    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return page
    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_artifact", {
        "action": "slice", "artifact_id": evidence_id, **request,
    }))
    assert result["success"] is False
    assert result["status_code"] == 502 and result["terminal"] is True and result["retryable"] is False
    assert "text" not in result
    assert calls == [("/api/evidence/get", {"evidence_id": evidence_id, "verify": True, **request})]
