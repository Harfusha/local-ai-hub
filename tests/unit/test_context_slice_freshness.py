from __future__ import annotations

from local_ai_hub import mcp_server


def test_context_projection_preserves_revision_and_slice_freshness_identity() -> None:
    payload = {
        "success": True,
        "context_pack": {
            "context_id": "context-1",
            "repo_revision": "repo-r17",
            "evidence": [
                {
                    "evidence_id": "E1",
                    "path": "src/x.py",
                    "start_line": 10,
                    "end_line": 12,
                    "file_sha256": "a" * 64,
                    "source": "deterministic",
                    "content": "current excerpt",
                }
            ],
        },
    }

    first = mcp_server._context_pack_projection(payload)
    second = mcp_server._context_pack_projection(payload)

    for result in (first, second):
        assert result["repo_revision"] == "repo-r17"
        assert result["context_id"] == "context-1"
        assert result["evidence_ids"] == ["E1"]
        assert result["context_pack"]["evidence"] == [
            {
                "evidence_id": "E1",
                "path": "src/x.py",
                "start_line": 10,
                "end_line": 12,
                "source": "deterministic",
                "file_sha256": "a" * 64,
            }
        ]

    assert first == second
