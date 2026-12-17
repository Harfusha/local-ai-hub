from unittest.mock import patch

from local_ai_hub import model_capability_matrix as matrix


def test_projections_share_one_evidence_read():
    config = {"models": {}}
    evidence = {"installed": [{"model": "fixture"}]}
    with (
        patch.object(matrix, "load_capability_evidence", return_value=evidence) as read,
        patch.object(matrix, "resolve_execution_manifest", return_value={"execution": True}) as execution,
        patch.object(matrix, "resolve_bounded_assist_manifest", return_value={"assist": True}) as assist,
    ):
        assert matrix.load_capability_projections(config) == ({"execution": True}, {"assist": True})
    read.assert_called_once_with(config)
    assert execution.call_args.kwargs["installed"] == evidence["installed"]
    assert assist.call_args.kwargs["installed"] == evidence["installed"]
