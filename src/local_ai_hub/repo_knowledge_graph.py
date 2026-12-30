"""Deterministic dependency and process projections over the Git-native catalog.

No separate graph database, source claim promotion, or background writes.
"""
from __future__ import annotations

from collections.abc import Mapping
from collections import deque
from typing import Any

from .repo_plan.schema_validation import RepoPlanValidationError

_DEPENDENCY_TYPES = frozenset({"depends_on", "derived_from", "verified_by"})
_STATE_RANK = {"matching_sources": 0, "unknown": 1, "stale": 2}


def traverse_declared_graph(
    catalog: Mapping[str, Any], kind: str, record_id: str, *, node_limit: int, max_depth: int = 3,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Traverse typed declared relations in both directions within explicit budgets."""
    if type(node_limit) is not int or not 1 <= node_limit <= 32 or type(max_depth) is not int or not 0 <= max_depth <= 5:
        raise ValueError("Invalid knowledge graph budget")
    rows = {(row["record"]["kind"], row["record"]["id"]): row for row in catalog["records"]}
    adjacency: dict[tuple[str, str], list[tuple[str, tuple[str, str], tuple[str, str], str]]] = {}
    for source, row in rows.items():
        for relation in row["record"]["relations"]:
            target = (relation["target_kind"], relation["target_id"])
            edge = (relation["type"], source, target, relation.get("target_revision", ""))
            adjacency.setdefault(source, []).append(edge)
            if target != source:
                adjacency.setdefault(target, []).append(edge)
    root = (kind, record_id)
    graph: dict[str, Any] = {
        "authority": "repository_declaration", "root": {"kind": kind, "id": record_id},
        "node_limit": node_limit, "max_depth": max_depth, "catalog_complete": bool(catalog["complete"]),
        "root_found": root in rows, "nodes": [], "edges": [], "truncated": False,
    }
    if root not in rows:
        return [], graph
    depths = {root: 0}
    queue = deque([root])
    visited_edges: set[tuple[str, tuple[str, str], tuple[str, str], str]] = set()
    while queue:
        current = queue.popleft()
        depth = depths[current]
        for edge in sorted(adjacency.get(current, [])):
            relation_type, source, target, pin = edge
            neighbor = target if current == source else source
            if edge not in visited_edges and len(visited_edges) >= 128:
                graph["truncated"] = True
                continue
            if neighbor in rows and neighbor not in depths:
                if depth >= max_depth or len(depths) >= node_limit:
                    graph["truncated"] = True
                    continue
                depths[neighbor] = depth + 1
                queue.append(neighbor)
            if edge in visited_edges:
                continue
            visited_edges.add(edge)
            target_row = rows.get(target)
            alternate = catalog.get("checkout_revisions", {}).get(f"{target[0]}/{target[1]}")
            pin_status = (("missing_target" if catalog["complete"] else "unobserved_target")
                          if target_row is None else "unpinned" if not pin
                          else "matching_revision" if pin in (target_row["revision"], alternate) else "revision_changed")
            graph["edges"].append({
                "type": relation_type, "source": {"kind": source[0], "id": source[1]},
                "target": {"kind": target[0], "id": target[1]},
                "target_revision": pin or None, "target_status": pin_status,
            })
    graph["nodes"] = [{"kind": key[0], "id": key[1], "depth": depth,
                       "revision": rows[key]["revision"]} for key, depth in depths.items()]
    return [rows[key] for key in depths], graph


def project_dependency_freshness(
    records: list[dict[str, Any]], *,
    checkout_revisions: Mapping[tuple[str, str], str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Project dependency freshness by monotone propagation on a bounded graph.

    A relation with no pinned target revision is not proof of freshness.
    Missing or unverified targets produce unknown; changed target revisions
    or stale source dependencies propagate stale. Other links are navigation.
    Optional checkout revisions differ only in LF/CRLF line endings.
    """
    checkout_revisions = checkout_revisions or {}
    items = {(row["record"]["kind"], row["record"]["id"]): dict(row) for row in records}
    states = {key: row["freshness"] for key, row in items.items()}
    edges: dict[tuple[str, str], list[tuple[str, str]]] = {}
    direct: dict[tuple[str, str], str] = {}
    issues = []
    for key, row in items.items():
        relations = row["record"]["relations"]
        targets = []
        status = "not_applicable"
        for ref in relations:
            target = (ref["target_kind"], ref["target_id"])
            if ref["type"] not in _DEPENDENCY_TYPES:
                continue
            if status == "not_applicable":
                status = "matching_sources"
            target_row = items.get(target)
            subject = {
                "kind": key[0], "id": key[1], "relation": ref["type"],
                "target_kind": target[0], "target_id": target[1],
                "expected_revision": ref.get("target_revision", ""),
                "actual_revision": target_row["revision"] if target_row is not None else "",
            }
            if target_row is None or not ref.get("target_revision"):
                if status != "stale":
                    status = "unknown"
                issues.append({**subject, "code": "dependency_missing_or_unpinned"})
            elif (
                ref["target_revision"] != target_row["revision"]
                and ref["target_revision"] != checkout_revisions.get(target)
            ):
                status = "stale"
                issues.append({**subject, "code": "dependency_revision_changed"})
            if target_row is not None:
                targets.append(target)
        if status != "not_applicable":
            direct[key] = status
            edges[key] = targets
            states[key] = max((states[key], status), key=_STATE_RANK.__getitem__)
    # Propagate the strongest state first over reverse dependency edges.
    # A vertex cannot improve again after its final state is enqueued.
    dependents: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for key, targets in edges.items():
        for target in targets:
            dependents.setdefault(target, []).append(key)
    for status in ("stale", "unknown"):
        rank = _STATE_RANK[status]
        queue = deque(key for key in dependents if states[key] == status)
        while queue:
            target = queue.popleft()
            for key in dependents.get(target, ()):
                if _STATE_RANK[states[key]] < rank:
                    states[key] = status
                    queue.append(key)
    result = []
    for key, row in items.items():
        if key in direct:
            dependency_status = max((direct[key], *(states[target] for target in edges[key])), key=_STATE_RANK.__getitem__)
            row["dependency_status"] = dependency_status
            row["freshness"] = states[key]
        result.append(row)
    # Input is already bounded by the record/relations schema. The catalog
    # applies its response cap and explicitly reports incomplete coverage.
    return result, issues


def validate_process_flow(flow: Any) -> None:
    """Check explicit flow declarations without inferring actual execution."""
    from .repo_knowledge import _identifier, _text

    def fail() -> None:
        raise RepoPlanValidationError("Invalid structured process flow")

    if not isinstance(flow, dict) or set(flow) != {"entry", "steps", "transitions"}:
        fail()
    steps = flow["steps"]
    transitions = flow["transitions"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 24:
        fail()
    if not isinstance(transitions, list) or len(transitions) > 48:
        fail()
    identifiers: set[str] = set()
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"id", "title", "kind"}:
            fail()
        if not _identifier(step["id"]) or not _text(step["title"], 160):
            fail()
        if step["kind"] not in ("action", "decision", "terminal", "external"):
            fail()
        if step["id"] in identifiers:
            fail()
        identifiers.add(step["id"])
    if not _identifier(flow["entry"]) or flow["entry"] not in identifiers:
        fail()
    seen: set[tuple[str, str, str]] = set()
    for transition in transitions:
        if not isinstance(transition, dict) or set(transition) != {"from", "to", "condition"}:
            fail()
        if not _identifier(transition["from"]) or not _identifier(transition["to"]):
            fail()
        if transition["from"] not in identifiers or transition["to"] not in identifiers:
            fail()
        if transition["condition"] != "" and not _text(transition["condition"], 240):
            fail()
        key = (transition["from"], transition["to"], transition["condition"])
        if key in seen:
            fail()
        seen.add(key)


def process_flow_findings(catalog: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Find declared graph anomalies; never treat graph topology as runtime proof."""
    findings = []
    for item in catalog["records"]:
        record = item["record"]
        flow = record["payload"].get("flow")
        if record["kind"] != "process" or not flow:
            continue
        validate_process_flow(flow)
        successors: dict[str, set[str]] = {step["id"]: set() for step in flow["steps"]}
        for transition in flow["transitions"]:
            successors[transition["from"]].add(transition["to"])
        reachable = {flow["entry"]}
        frontier = list(reachable)
        while frontier:
            for target in successors[frontier.pop()]:
                if target not in reachable:
                    reachable.add(target)
                    frontier.append(target)
        # Reverse reachability from declared exits detects closed loops and
        # upstream branches with no possible exit. External leaf steps may
        # hand control to another process; they are not proof of completion.
        predecessors: dict[str, set[str]] = {step_id: set() for step_id in successors}
        for source, targets in successors.items():
            for target in targets:
                predecessors[target].add(source)
        can_exit = {
            step["id"] for step in flow["steps"]
            if step["kind"] == "terminal"
            or (step["kind"] == "external" and not successors[step["id"]])
        }
        frontier = list(can_exit)
        while frontier:
            for source in predecessors[frontier.pop()]:
                if source not in can_exit:
                    can_exit.add(source)
                    frontier.append(source)
        for step in flow["steps"]:
            step_id = step["id"]
            code = ""
            if step_id not in reachable:
                code = "unreachable_declared_step"
            elif step["kind"] == "terminal" and successors[step_id]:
                code = "terminal_has_successors"
            elif step["kind"] in {"action", "decision"} and not successors[step_id]:
                code = "nonterminal_without_transition"
            elif step_id not in can_exit:
                code = "no_declared_exit_path"
            if code:
                findings.append({"type": code, "record_id": record["id"], "step_id": step_id,
                                 "record_revision": item["revision"], "status": "candidate",
                                 "freshness": item["freshness"]})
                if len(findings) >= 128:
                    return findings
    return findings
