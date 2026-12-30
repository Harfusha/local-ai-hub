"""Deterministic SCC prerequisite wave order; no real repository or storage."""
from __future__ import annotations

import random

from local_ai_hub.change_dependencies import _dependency_units


def _reference(edges: dict[str, set[str]]) -> list[list[str]]:
    # Independent reachability definition of SCCs, followed by sorted waves.
    reachable = {}
    for root in edges:
        visited: set[str] = set()
        pending = [root]
        while pending:
            node = pending.pop()
            if node not in visited:
                visited.add(node)
                pending.extend(edges[node])
        reachable[root] = visited
    components = {
        tuple(sorted(other for other in reachable[node] if node in reachable[other]))
        for node in edges
    }
    remaining = {node: unit for unit in components for node in unit}
    ordered = []
    while components:
        ready = sorted(unit for unit in components if not any(
            dep in remaining and remaining[dep] != unit
            for node in unit for dep in edges[node]
        ))
        assert ready
        for unit in ready:
            ordered.append(list(unit))
            components.remove(unit)
            for node in unit:
                remaining.pop(node)
    return ordered


def test_prerequisite_waves_not_interleaved_priority_order():
    edges = {
        "z": set(), "b": {"a"}, "a": set(), "c": {"b"},
        "s": {"s"}, "y": {"x"}, "x": {"y"}, "w": {"x", "y"},
        "r": {"x", "y", "w"},
    }
    assert _dependency_units(edges) == [
        ["a"], ["s"], ["x", "y"], ["z"], ["b"], ["w"], ["c"], ["r"],
    ]


def test_unique_component_dependencies_and_mixed_cycles():
    edges = {
        "a": {"b"}, "b": {"a"},
        "c": {"d", "a", "b"}, "d": {"c", "a", "b"},
        "e": {"a", "b", "c", "d"}, "f": {"f"}, "g": {"e", "f"},
    }
    before = {key: set(deps) for key, deps in edges.items()}
    assert _dependency_units(edges) == [["a", "b"], ["f"], ["c", "d"], ["e"], ["g"]]
    assert edges == before  # No mutation of declared dependency sets.


def test_deep_chain_2048_components_and_empty_graph():
    # Longest supported change-plan delta group count; no recursion.
    keys = [f"{i:04d}" for i in range(2048)]
    edges = {key: {keys[i - 1]} if i else set() for i, key in enumerate(keys)}
    assert _dependency_units(edges) == [[key] for key in keys]
    assert _dependency_units({}) == []


def test_graph_shapes_match_independent_reference_regardless_of_insertion_order():
    rng = random.Random(310)
    for size in (1, 2, 4, 8, 16, 24):
        keys = [f"{i:04d}" for i in range(size)]
        for _ in range(30):
            shuffled = list(keys)
            rng.shuffle(shuffled)
            probability = rng.choice([0.0, 0.05, 0.2, 0.5, 1.0])
            edges = {key: {other for other in keys if rng.random() < probability}
                     for key in shuffled}
            expected = _reference(edges)
            assert _dependency_units(edges) == expected
            assert _dependency_units(dict(reversed(list(edges.items())))) == expected
