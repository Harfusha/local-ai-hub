"""Pure call-name reachability analysis for deterministic dead-code reporting."""

from collections import deque
from typing import Any


def analyze_reachability(
    definitions: dict[str, dict[str, Any]],
    definitions_by_name: dict[str, list[str]],
    module_calls: dict[str, set[str]],
    entrypoints: list[str],
    entrypoint_symbols: list[str] | None = None,
) -> tuple[set[str], set[str], list[dict[str, Any]], list[dict[str, Any]]]:
    ambiguous_names = {
        name for name, symbol_ids in definitions_by_name.items() if len(symbol_ids) > 1
    }
    reachable: set[str] = set()
    queue = deque(symbol_id for symbol_id in (entrypoint_symbols or []) if symbol_id in definitions)
    scheduled = set(queue)
    expanded_files: set[str] = set()

    def schedule_file(filename: str) -> None:
        # File-scoped edges need expansion only once, regardless of symbol count.
        if filename in expanded_files:
            return
        expanded_files.add(filename)
        for name in module_calls.get(filename, set()):
            if name in ambiguous_names:
                continue
            for symbol_id in definitions_by_name.get(name, []):
                if symbol_id not in scheduled:
                    scheduled.add(symbol_id)
                    queue.append(symbol_id)

    for entrypoint in entrypoints:
        schedule_file(entrypoint)

    while queue:
        symbol_id = queue.popleft()
        if symbol_id in definitions:
            reachable.add(symbol_id)
            schedule_file(definitions[symbol_id]["file"])

    ambiguous_symbols = [
        definitions[symbol_id]
        for name in sorted(ambiguous_names)
        for symbol_id in definitions_by_name[name]
    ]
    unreachable = [
        info
        for symbol_id, info in definitions.items()
        if symbol_id not in reachable and info["name"] not in ambiguous_names
    ]
    return ambiguous_names, reachable, ambiguous_symbols, unreachable
