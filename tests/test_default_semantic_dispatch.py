from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_actions


def test_model_actions_do_not_require_qualification_flags():
    features = FeatureSet({'features': {'local_semantic_analysis': False, 'local_code_generation': False}})
    assert 'reason' in operation_actions('local_ai_task', features)
    assert 'complete_code' in operation_actions('local_ai_task', features)
    assert 'review_diff' in operation_actions('local_ai_repo', features)


def test_disabling_model_tasks_still_hides_model_actions():
    features = FeatureSet({'features': {'tasks': False}})
    assert 'reason' not in operation_actions('local_ai_task', features)
    assert 'complete_code' not in operation_actions('local_ai_task', features)
    assert 'review_diff' not in operation_actions('local_ai_repo', features)
