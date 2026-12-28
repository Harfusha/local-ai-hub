import hashlib

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_artifact import local_ai_artifact
from local_ai_hub.projection import AgentProjector


def test_public_source_recovery_reauthorizes_root_and_hash(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "example.py"
    source.write_text("first = 1\nsecond = 2\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    monkeypatch.setattr(mcp_server, "CFG", config)
    monkeypatch.setattr(mcp_server, "operation_enabled", lambda *_: True)
    args = dict(action="source", root=str(root), path="example.py", line_start=1,
                line_end=2, expected_file_sha256=digest)
    recovered = local_ai_artifact(**args)
    assert recovered["success"] is True
    assert recovered["file_sha256"] == digest
    config["security"]["allowed_roots"] = []
    denied = local_ai_artifact(**args)
    assert denied["success"] is False and denied["error_code"] == "root_not_allowed"
    config["security"]["allowed_roots"] = [str(root)]
    source.write_text("changed = 3\n", encoding="utf-8")
    changed = local_ai_artifact(**args)
    assert changed["success"] is False and "revision changed" in changed["error"]


def test_projected_evidence_marks_unreturned_lines_and_retains_hash():
    digest = "a" * 64
    source = {"path": "example.py", "start_line": 10, "end_line": 12,
              "returned_end_line": 12, "snapshot_verified": True, "content_hash": digest,
              "text": "first\nsecond\nthird"}
    projected = AgentProjector._trim_evidence(source, "search", include_raw=False)
    assert projected["returned_end_line"] == 9
    assert projected["projection_incomplete_ranges"] == [{"start_line": 10, "end_line": 12}]
    assert projected["projection_recovery"]["content_hash"] == digest
    assert "text" not in projected


def test_partial_line_is_included_in_incomplete_range():
    from local_ai_hub.projection import mark_evidence_projection_partial

    source = {"path": "example.py", "start_line": 10, "end_line": 12,
              "text": "first\r\nsecond\nthird"}
    projected = {"text": "first\r\nsec..."}
    mark_evidence_projection_partial(projected, source, "test_limit")
    assert projected["returned_end_line"] == 10
    assert projected["projection_incomplete_ranges"] == [{"start_line": 11, "end_line": 12}]
    assert "projection_recovery" not in projected
