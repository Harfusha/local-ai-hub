"""Classify observed HTTP route labels against a route inventory fixture.

Input JSON shape::

    {"registered_routes": [{"method": "GET", "path": "/api/items/{item_id}", "route_id": "get_item"}],
     "observed_routes": ["GET /api/items/123", "/api/unknown"]}

Aggregated observations usually omit route IDs. When multiple registrations
share a matching path, those observations stay explicitly ambiguous.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any


_PARAMETER = re.compile(r"\{[^/{}]+\}|<[^/<>]+>|:[A-Za-z_][A-Za-z0-9_]*|\*")


def _route_parts(value: Any) -> tuple[str | None, str, str | None] | None:
    if isinstance(value, Mapping):
        method = value.get("method")
        path = value.get("path", value.get("template", value.get("name", value.get("route"))))
        route_id = value.get("route_id", value.get("id"))
    else:
        method, path, route_id = None, value, None
    if not isinstance(path, str) or not path.strip():
        return None
    path = path.strip()
    if method is None and " " in path:
        possible_method, possible_path = path.split(None, 1)
        if possible_method.isalpha() and possible_path.startswith("/"):
            method, path = possible_method, possible_path
    method_value = str(method).strip().upper() if method is not None else None
    if method_value == "":
        method_value = None
    # urlsplit removes query and fragment while keeping path parameters intact.
    path_value = urlsplit(path).path or "/"
    if not path_value.startswith("/"):
        path_value = "/" + path_value
    route_id_value = str(route_id).strip() if route_id is not None else None
    if route_id_value == "":
        route_id_value = None
    return method_value, path_value, route_id_value


def _route_key(route: tuple[str | None, str, str | None]) -> str:
    method, path, route_id = route
    label = f"{method} {path}" if method else path
    return f"{label} [{route_id}]" if route_id else label


def _path_pattern(template: str) -> re.Pattern[str]:
    pieces: list[str] = []
    position = 0
    for match in _PARAMETER.finditer(template):
        pieces.append(re.escape(template[position:match.start()]))
        pieces.append("[^/]+" if match.group() != "*" else ".+")
        position = match.end()
    pieces.append(re.escape(template[position:]))
    return re.compile("^" + "".join(pieces) + "$")


def _is_dynamic(template: str) -> bool:
    return _PARAMETER.search(template) is not None


def _expand_routes(values: Sequence[Any]) -> list[Any]:
    expanded: list[Any] = []
    for value in values:
        if isinstance(value, Mapping):
            paths = value.get("paths")
            if isinstance(paths, Iterable) and not isinstance(paths, (str, bytes, Mapping)):
                path_values = sorted(paths) if isinstance(paths, (set, frozenset)) else paths
                for path in path_values:
                    expanded.append({**value, "path": path})
                continue
        elif hasattr(value, "paths"):
            paths = getattr(value, "paths")
            if isinstance(paths, Iterable) and not isinstance(paths, (str, bytes, Mapping)):
                path_values = sorted(paths) if isinstance(paths, (set, frozenset)) else paths
                for path in path_values:
                    expanded.append({
                        "method": getattr(value, "method", None),
                        "path": path,
                        "route_id": getattr(value, "route_id", getattr(value, "id", None)),
                    })
                continue
        expanded.append(value)
    return expanded


def analyze_coverage(registered_routes: Sequence[Any], observed_routes: Sequence[Any]) -> dict[str, Any]:
    """Classify observations and compute registered-route coverage.

    Counts are deliberately separated: ``observed_route_labels`` includes
    unknown paths; ``observed_registered_routes`` counts only routes uniquely
    identified by a label. Ambiguous registrations stay in their own bucket.
    """
    registrations: dict[str, tuple[str | None, str, str | None]] = {}
    for value in _expand_routes(registered_routes):
        route = _route_parts(value)
        if route is not None:
            registrations[_route_key(route)] = route

    observations: dict[str, tuple[str | None, str, str | None]] = {}
    for value in _expand_routes(observed_routes):
        route = _route_parts(value)
        if route is not None:
            observations[_route_key(route)] = route

    compiled = [(key, method, path, route_id, _path_pattern(path)) for key, (method, path, route_id) in registrations.items()]
    observed_keys: set[str] = set()
    ambiguous_keys: set[str] = set()
    unknown: list[str] = []
    dynamic_observations: list[dict[str, Any]] = []
    overlapping_observations: list[dict[str, Any]] = []
    classifications: list[dict[str, Any]] = []

    for observation_key, (observed_method, observed_path, observed_route_id) in sorted(observations.items()):
        path_matches = [
            (key, method, path, route_id) for key, method, path, route_id, pattern in compiled
            if pattern.fullmatch(observed_path)
            and (observed_route_id is None or observed_route_id == route_id)
        ]
        if observed_method is None:
            candidates = [key for key, _, _, _ in path_matches]
        else:
            method_matches = [key for key, method, _, _ in path_matches if method == observed_method]
            unspecified_matches = [key for key, method, _, _ in path_matches if method is None]
            candidates = method_matches or unspecified_matches
        label = _route_key((observed_method, observed_path, observed_route_id))
        if not candidates:
            unknown.append(label)
            classifications.append({"label": label, "kind": "unknown", "matches": []})
        elif len(candidates) > 1:
            ambiguous_keys.update(candidates)
            entry = {"label": label, "kind": "overlap", "matches": sorted(candidates)}
            overlapping_observations.append(entry)
            classifications.append(entry)
        else:
            candidate = candidates[0]
            observed_keys.add(candidate)
            dynamic = registrations[candidate][1] != observed_path
            entry = {"label": label, "kind": "dynamic" if dynamic else "exact", "matches": [candidate]}
            if dynamic:
                dynamic_observations.append(entry)
            classifications.append(entry)

    ambiguous_keys -= observed_keys
    unobserved_keys = set(registrations) - observed_keys - ambiguous_keys
    return {
        "counts": {
            "registered_routes": len(registrations),
            "observed_route_labels": len(observations),
            "observed_registered_routes": len(observed_keys),
            "ambiguous_registered_routes": len(ambiguous_keys),
            "unobserved_registered_routes": len(unobserved_keys),
            "unknown_observed_routes": len(unknown),
            "dynamic_observations": len(dynamic_observations),
            "overlapping_observations": len(overlapping_observations),
        },
        "unknown_routes": sorted(unknown),
        "dynamic_routes": dynamic_observations,
        "overlapping_routes": overlapping_observations,
        "unobserved_routes": sorted(unobserved_keys),
        "classifications": classifications,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="JSON fixture with registered_routes and observed_routes")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.fixture.read_text(encoding="utf-8"))
        result = analyze_coverage(data["registered_routes"], data["observed_routes"])
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    json.dump(result, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
