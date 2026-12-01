"""Native plan form adapters for the canonical verified execution contract."""
from __future__ import annotations

import copy
import json
from typing import Any

from local_ai_hub.verified_execution import EVIDENCE_TYPES, normalize_execution


def plan_execution_patch(
    args: dict[str, Any], patch: dict[str, Any], current_task: dict[str, Any] | None,
) -> dict[str, Any]:
    """Keep plan criteria and their execution graph in the same revision.

    Plain criteria remain useful on an unbound planning card. Typed lines
    explicitly declare the evidence needed to execute it. Editing a card
    must preserve its dependency, risk, inventory and critic requirements.
    """
    current_task = current_task or {}
    criteria = patch.get("acceptance_criteria", current_task.get("acceptance_criteria", []))
    if "verified_execution_json" in args:
        raw = args["verified_execution_json"]
        if not isinstance(raw, str) or len(raw) > 1_048_576:
            raise ValueError("Execution graph must be a bounded JSON object")
        try:
            graph = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ValueError("Execution graph must be a valid JSON object") from exc
        # The advanced editor uses exact criterion names. Never reinterpret
        # colons within a name or discard authored graph metadata.
        return {"verified_execution": normalize_execution(criteria, graph)}
    if "acceptance_criteria" not in patch:
        return {}
    graph = copy.deepcopy(current_task.get("verified_execution"))
    typed = [item.partition(":") for item in criteria]
    exact_existing_names = isinstance(graph, dict) and set(criteria).issubset(graph.get("units", {}))
    has_typed = (not exact_existing_names
                 and any(separator and kind.strip() in EVIDENCE_TYPES for kind, separator, _ in typed))
    if has_typed:
        names: list[str] = []
        units: dict[str, Any] = {}
        previous_units = graph.get("units", {}) if isinstance(graph, dict) else {}
        for kind, separator, name in typed:
            kind, name = kind.strip(), name.strip()
            if not separator or kind not in EVIDENCE_TYPES or not name or name in units:
                raise ValueError("Use a unique criterion after source_review:, test:, or benchmark: on every line")
            names.append(name)
            units[name] = {**previous_units.get(name, {}), "evidence_type": kind}
        graph = {**(graph or {"version": 1}), "units": units}
        return {"acceptance_criteria": names, "verified_execution": normalize_execution(names, graph)}
    if graph is not None:
        # Exact names can be edited with the advanced graph or kept unchanged.
        # A renamed/removed dependency without an explicit graph is rejected.
        return {"verified_execution": normalize_execution(criteria, graph)}
    return {}
