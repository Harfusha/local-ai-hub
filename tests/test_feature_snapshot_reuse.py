from unittest.mock import patch

from local_ai_hub.features import FeatureSet


def test_feature_snapshot_reused_until_explicit_refresh():
    config = {"_assist_evidence_path": "unused", "_execution_manifest": {},
              "_assist_manifest": {}}
    with (
        patch("local_ai_hub.model_capability_matrix.load_execution_manifest", return_value={}) as execution,
        patch("local_ai_hub.model_capability_matrix.load_assist_manifest", return_value={}) as assist,
    ):
        FeatureSet.from_config(config)
        execution.assert_not_called()
        assist.assert_not_called()
        FeatureSet.from_config(config, refresh_execution_manifest=True)
        execution.assert_called_once_with(config, evidence={})
        assist.assert_not_called()


def test_missing_feature_snapshots_are_loaded_once():
    config = {"_assist_evidence_path": "unused"}
    with (
        patch("local_ai_hub.model_capability_matrix.load_execution_manifest", return_value={}) as execution,
        patch("local_ai_hub.model_capability_matrix.load_assist_manifest", return_value={}) as assist,
    ):
        FeatureSet.from_config(config)
        execution.assert_called_once_with(config, evidence={})
        assist.assert_called_once_with(config, evidence={})
