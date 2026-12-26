"""Portable controls for scoped ordinary generation input budget."""
from unittest import TestCase

from local_ai_hub.request_budget import BudgetExceededError, ExecutionBudget


def inherited_config():
    return {"_hardware": {"profile": "high"}, "_explicit_execution_budget_limits": []}


class QualifiedOrdinaryContextBudget(TestCase):
    def test_direct_qualified_inherited_input_without_per_call_leak(self):
        budget = ExecutionBudget.from_request(inherited_config(), {"max_tokens": 1024}, _ordinary_native_direct=True)
        budget.check_ordinary_native_input(230000, 262144)
        self.assertEqual(budget.limits["max_input_tokens"], 262144)
        self.assertEqual(budget.limits["max_input_tokens_per_call"], 65536)
        budget.reserve("exact-qualified", 230000, 1024, _qualified_ordinary_native_context=262144)
        self.assertEqual(budget.snapshot()["qualified_ordinary_native_input_tokens_per_call"], 262144)
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
            budget.reserve("ordinary", 70000, 1)

    def test_nested_aggregate_is_not_widened(self):
        budget = ExecutionBudget.from_request(inherited_config(), {"max_tokens": 1024})
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens"):
            budget.check_ordinary_native_input(230000, 262144)
        self.assertEqual(budget.limits["max_input_tokens"], 196608)
        budget.check_ordinary_native_input(70000, 131072)
        budget.reserve("exact-qualified", 70000, 1024, _qualified_ordinary_native_context=131072)

    def test_explicit_and_durable_limits_are_not_widened(self):
        config = inherited_config()
        config["_explicit_execution_budget_limits"] = ["max_input_tokens_per_call"]
        config["execution_budget"] = {"limits": {"max_input_tokens_per_call": 60000}}
        budgets = [
            ExecutionBudget.from_request(config, {}, _ordinary_native_direct=True),
            ExecutionBudget.from_request(inherited_config(), {"execution_budget": {"max_input_tokens_per_call": 60000}}, _ordinary_native_direct=True),
            ExecutionBudget.from_request(inherited_config(), {}, durable=True),
            ExecutionBudget.from_snapshot(ExecutionBudget.from_request(inherited_config(), {}).snapshot()),
        ]
        for budget in budgets:
            with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
                budget.check_ordinary_native_input(70000, 262144)

    def test_unknown_provenance_and_invalid_context_do_not_widen(self):
        budget = ExecutionBudget.from_request({"_hardware": {"profile": "high"}}, {})
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
            budget.check_ordinary_native_input(70000, 262144)
        budget = ExecutionBudget.from_request(inherited_config(), {}, _ordinary_native_direct=True)
        for context in (None, True, 65536, 999999):
            with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
                budget.reserve("ordinary", 70000, 1, _qualified_ordinary_native_context=context)

    def test_exact_fallback_can_admit_qualified_direct_aggregate_atomically(self):
        budget = ExecutionBudget.from_request(inherited_config(), {"max_tokens": 1024}, _ordinary_native_direct=True)
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
            budget.reserve("ordinary", 230000, 1024)
        budget.reserve("exact-qualified-fallback", 230000, 1024, _qualified_ordinary_native_context=262144)
        self.assertEqual(budget.limits["max_input_tokens"], 262144)
        self.assertEqual(budget.limits["max_input_tokens_per_call"], 65536)

    def test_running_input_policy_narrowing_cannot_reopen_inherited_ceiling(self):
        budget = ExecutionBudget.from_request(inherited_config(), {}, _ordinary_native_direct=True)
        budget.narrow({"max_input_tokens_per_call": 62000})
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
            budget.check_ordinary_native_input(70000, 262144)
        budget = ExecutionBudget.from_request(inherited_config(), {}, _ordinary_native_direct=True)
        budget.narrow({"max_input_tokens": 80000})
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens"):
            budget.reserve("exact-qualified", 90000, 1, _qualified_ordinary_native_context=262144)
        self.assertEqual(budget.limits["max_input_tokens"], 80000)

    def test_qualified_per_call_does_not_change_explicit_aggregate_or_auxiliary(self):
        budget = ExecutionBudget.from_request(inherited_config(), {"execution_budget": {"max_input_tokens": 80000}}, _ordinary_native_direct=True)
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens"):
            budget.reserve("exact-qualified", 90000, 1, _qualified_ordinary_native_context=262144)
        self.assertEqual(budget.limits["max_input_tokens"], 80000)
        budget.reserve("exact-qualified", 70000, 1, _qualified_ordinary_native_context=131072)
        with self.assertRaisesRegex(BudgetExceededError, "input_tokens_per_call"):
            budget.reserve("non-generation", 70000, 1, kind="vision", _qualified_ordinary_native_context=262144)
