from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_actions


def test_model_actions_do_not_require_qualification_flags():
    features = FeatureSet({'features': {'local_semantic_analysis': False, 'local_code_generation': False}})
    assert 'reason' in operation_actions('local_ai_task', features)
    assert 'complete_code' in operation_actions('local_ai_task', features)
    assert 'review_diff' in operation_actions('local_ai_repo', features)


def test_red_evaluation_does_not_block_reason_or_repo_solve():
    features = FeatureSet({
        'hardware': {'profile': 'balanced'},
        '_execution_manifest': {'tasks': {
            'advisory_text': {'state': 'red', 'reason': 'evaluation_failed', 'routes': []},
            'cross_file_design': {'state': 'red', 'reason': 'evaluation_failed', 'routes': []},
        }},
    })

    assert features.operation_enabled('local_ai_task', 'reason') is True
    assert features.operation_enabled('local_ai_repo', 'solve') is True


def test_disabling_model_tasks_keeps_deterministic_review_diff():
    features = FeatureSet({'features': {'tasks': False}})
    assert 'reason' not in operation_actions('local_ai_task', features)
    assert 'complete_code' not in operation_actions('local_ai_task', features)
    # Local diff inspection works without a text model; do not hide cheap repo
    # operations when model-backed task actions are disabled.
    assert 'review_diff' in operation_actions('local_ai_repo', features)
