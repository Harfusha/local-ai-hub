from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_controls import PreprocessControlsMixin
from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


@pytest.mark.parametrize("features,phase,project_allowed,expected,context_needed", [
    ({"rag": False}, "rag", True, False, False),
    ({}, "rag", True, True, True),
    ({"rag": True, "local_models": False}, "rag", True, True, True),
    ({"rag": True}, "rag", False, False, True),
    ({"rag": False}, "modules", True, True, True),
    ({"rag": False}, "call_graph", False, False, True),
])
def test_preprocess_rag_global_opt_out_precedes_project_phase_context(
    features, phase, project_allowed, expected, context_needed,
):
    observed = []

    def context(root):
        observed.append(root)
        api = SimpleNamespace(phase_is_allowed=lambda settings, requested: project_allowed)
        return api, SimpleNamespace(settings=object())

    controls = SimpleNamespace(config={"features": features}, _project_config_context=context)
    assert PreprocessControlsMixin._project_phase_allowed(controls, "synthetic-project", phase) is expected
    assert observed == (["synthetic-project"] if context_needed else [])


@pytest.mark.parametrize("features,expected_rag", [
    ({"rag": False}, False),
    ({"rag": True, "local_models": False}, True),
])
def test_actual_preprocessing_scheduler_skips_only_disabled_rag_dispatch(features, expected_rag):
    observed = []

    class FakeConnection:
        def execute(self, sql, args):
            assert sql.startswith("SELECT paused,inventory_request_generation")
            return self

        def fetchone(self):
            return {"paused": 0, "inventory_request_generation": 0, "inventory_completed_generation": 0,
                    "inventory_content_recheck_generation": 0, "stats_json": "{}"}

        def close(self):
            pass

    class FakeScheduler(PreprocessSchedulerMixin, PreprocessControlsMixin):
        PHASES = ("rag", "files")

        def __init__(self):
            self.config = {"features": features}
            self._db_lock = nullcontext()

        def _connect(self):
            return FakeConnection()

        def _background_work_allowed(self):
            return True

        def _dirty_paths_pending(self, root):
            assert root == "synthetic-project"
            observed.append("check_dirty_paths")
            return False

        def _defer_missing_project_root(self, root):
            return False

        def _yield(self):
            return False

        def _set_project(self, root, **kwargs):
            observed.append(kwargs)

        def _claim_project_step(self, root, phase):
            observed.append({"status": "running"})
            return True

        def _project_config_context(self, root):
            observed.append("project_context")
            return SimpleNamespace(phase_is_allowed=lambda settings, phase: True), SimpleNamespace(settings=object())

        def _step_rag(self, row):
            observed.append("rag_dispatch")
            return True

    assert FakeScheduler()._step({"root": "synthetic-project", "phase": "rag", "status": "queued"}) is True
    assert observed[:3] == ["check_dirty_paths", {"status": "running"}, "check_dirty_paths"]
    assert observed[3:] == (["project_context", "rag_dispatch"] if expected_rag else [{"phase": "files"}])
