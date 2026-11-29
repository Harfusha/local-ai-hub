from __future__ import annotations

from enum import Enum


class ContextPhase(str, Enum):
    START = "start"
    PLAN = "plan"
    DISCOVER = "discover"
    SCOPE = "scope"
    EDIT = "edit"
    IMPLEMENTATION = "implementation"
    REVIEW = "review"
    TEST = "test"
    CHECKPOINT = "checkpoint"
    HANDOFF = "handoff"
    RESUME = "resume"
    ACCEPTANCE = "acceptance"
    COMMIT = "commit"
    COMPLETE = "complete"


CONTEXT_PHASES = tuple(phase.value for phase in ContextPhase)
