from local_ai_hub.request_budget import ExecutionBudget


def test_index_uses_durable_deadline_without_extending_interactive_work():
    config = {"server": {"request_timeout_seconds": 30},
              "async_jobs": {"rag_index_timeout_seconds": 900}}
    index = ExecutionBudget.from_request(config, {}, action="rag_index", durable=True)
    interactive = ExecutionBudget.from_request(config, {}, action="reason")
    assert index.limits["timeout_seconds"] == 900
    assert interactive.limits["timeout_seconds"] <= 30
    assert index.limits["max_auxiliary_calls"] > interactive.limits["max_auxiliary_calls"]


def test_review_diff_budget_accounts_for_segmented_work():
    single = ExecutionBudget.from_request({}, {}, action="reason")
    review = ExecutionBudget.from_request({}, {"consensus": True}, action="review_diff")
    assert review.limits["max_model_calls"] > single.limits["max_model_calls"]
    assert review.limits["max_output_tokens"] > single.limits["max_output_tokens"]
