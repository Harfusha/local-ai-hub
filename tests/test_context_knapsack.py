from __future__ import annotations

from pathlib import Path
import pytest

from tests.agent_fixture_support import bootstrap_project

from local_ai_hub.agent_context import (
    CompiledContext,
    ContextCompiler,
    ContextElement,
    ContextRequest,
)
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.agent_verification import VerificationReceipt, VerificationStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStore
from local_ai_hub.trace_context import reset_context, set_context


def test_context_knapsack_pins_goal_and_packs_by_value_density(tmp_path: Path):
    bootstrap_project(tmp_path)
    state_store = AgentStateStore(tmp_path / "agent_state.sqlite")
    task_store = TaskStore(state_store)
    verif_store = VerificationStore(state_store, task_store=task_store)
    mem_store = MemoryStore(state_store)
    repo_root = str(tmp_path.resolve())
    # 1. Create task with goal
    trace_tokens = set_context(agent="context-knapsack")
    try:
        task_store.create(
            GoalContract(
                goal="Build Mars Rover navigation module",
                acceptance_criteria=("lidar_ok", "imu_ok"),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "lidar_ok": {"evidence_type": "test"},
                    "imu_ok": {"evidence_type": "test"},
                }}},
            ),
            ScopeContext(repository_id=repo_root, task_id="rover-1"),
            task_id="rover-1",
            repo_root=repo_root,
        )
    finally:
        reset_context(trace_tokens)

    memory_provenance = {"root": repo_root, "task_id": "rover-1"}

    # 2. Add large low-density memory record
    # Oversized low-density memory must be skipped after the mandatory VEE summary is pinned.
    mem_store.record(
        MemoryRecord.create(
            key="long_history",
            value="X" * 400,
            kind=MemoryKind.FACT,
            scope="task",
            scope_id="rover-1",
            confidence=0.5,
            provenance=memory_provenance.copy(),
        )
    )

    # 3. Add small high-density memory record
    # ~ 12 chars -> ~3 tokens. prio=70, conf=1.0 -> score = 70/3 = 23.33
    mem_store.record(
        MemoryRecord.create(
            key="rover_ip",
            value="192.168.1.10",
            kind=MemoryKind.FACT,
            scope="task",
            scope_id="rover-1",
            confidence=1.0,
            provenance=memory_provenance.copy(),
        )
    )

    # 4. Add a failed receipt: context packing must not imply passed verification evidence.
    verif_store.record(
        VerificationReceipt.create(
            task_id="rover-1",
            criterion="lidar_ok",
            passed=False,
            evidence_type="test",
            details={"samples": 100},
        )
    )

    comp = ContextCompiler(
        state_store=state_store,
        task_store=task_store,
        verification_store=verif_store,
        memory_store=mem_store,
    )

    # Fit the mandatory VEE summary and high-density context, but not the long memory record.
    ctx = comp.compile(ContextRequest(
        task_id="rover-1",
        token_budget=128,
        root=repo_root,
    ))

    element_ids = [el.element_id for el in ctx.elements]
    assert "goal_rover-1" in element_ids, "Mandatory task goal must be pinned"
    assert not any(el.source_kind == "verification_receipt" for el in ctx.elements)
    assert any("rover_ip" in el.content for el in ctx.elements), "Small high-density memory should be packed"
    assert not any("long_history" in el.content for el in ctx.elements), "Large low-density memory should be skipped"
    assert ctx.truncated is True
    assert ctx.estimated_tokens <= 128
    assert ctx.value_density > 0.0
    assert 0.0 < ctx.packed_ratio <= 1.0

    d = ctx.to_dict()
    assert "value_density" in d
    assert "packed_ratio" in d
