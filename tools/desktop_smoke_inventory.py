"""Synthetic model and RAG inventory responses for isolated desktop smoke only.

This module is inert at import. Callers must opt into the fixture explicitly;
its payloads are served only by the isolated smoke HTTP handler.
"""
from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import parse_qs, urlsplit


MODEL_INVENTORY_PATH = "/api/models"
RESIDENT_INVENTORY_PATH = "/api/models/resident"
OLLAMA_MANAGEMENT_PATH = "/api/models/manage"
WORKSPACES_PATH = "/api/rag/workspaces"
FIXTURE_PROVENANCE = "synthetic desktop smoke fixture; not runtime inventory"


def fixture_route(path: str) -> str | None:
    """Resolve only the GET paths used by desktop inventory views."""
    parsed = urlsplit(path)
    if parsed.path == MODEL_INVENTORY_PATH:
        return "models"
    if parsed.path == RESIDENT_INVENTORY_PATH:
        return "resident"
    if parsed.path == OLLAMA_MANAGEMENT_PATH:
        return "ollama_management"
    if parsed.path == WORKSPACES_PATH:
        return "workspaces"
    return None


def build_inventory_fixture(project_evidence: dict[str, Any]) -> tuple[dict[str, dict], dict[str, Any]]:
    """Build bridge-shaped data using only the preceding isolated project seed."""
    projects = project_evidence.get("projects")
    if not isinstance(projects, list) or len(projects) != 10:
        raise ValueError("inventory fixture requires the ten projects from seed_projects")
    if (projects[0].get("name"), projects[0].get("group")) != ("Shared", "alpha"):
        raise ValueError("first seeded project identity is not alpha/Shared")
    if (projects[1].get("name"), projects[1].get("group")) != ("Shared", "beta"):
        raise ValueError("second seeded project identity is not beta/Shared")

    short_tags = [
        ("smoke/alpha:latest", "a"), ("smoke/beta:latest", "b"),
        ("smoke/gamma:latest", "c"), ("smoke/delta:latest", "d"),
        ("smoke/epsilon:latest", "e"), ("smoke/zeta:latest", "f"),
        ("smoke/eta:latest", "g"), ("smoke/theta:latest", "h"),
        ("smoke/iota:latest", "i"), ("smoke/kappa:latest", "j"),
    ]
    long_group = [
        "smoke/long-shared-model-name-for-layout-review:revision-q4_K_M",
        "smoke/long-shared-model-name-for-layout-review:revision-q8_0",
        "smoke/long-shared-model-name-for-layout-review:revision-q6_K",
    ]
    model_rows = []
    missing_digest = {"smoke/gamma:latest", "smoke/zeta:latest", long_group[1]}
    for index, (name, digest_seed) in enumerate(short_tags + [(name, "l") for name in long_group]):
        row = {"id": name, "object": "model", "owned_by": "ollama", "synthetic_fixture": True}
        if name not in missing_digest:
            row["digest"] = hashlib.sha256(digest_seed.encode("ascii")).hexdigest()
        model_rows.append(row)

    resident_name = short_tags[0][0]
    management_rows = [
        {
            "name": name,
            "size_gb": round((index + 1) * 0.37, 2),
            "modified_at": "",
            "running": name == resident_name,
            "vram_mb": 0,
            "synthetic_fixture": True,
        }
        for index, (name, _) in enumerate(short_tags + [(name, "l") for name in long_group])
    ]
    resident = {
        "success": True,
        "loaded_models_available": True,
        "loaded_model_inventory_partial": False,
        "loaded_model_details": [{
            "name": resident_name,
            "backend": "ollama",
            "parameter_size": "3B",
            "quantization": "Q4_K_M",
            "size_bytes": 1_800_000_000,
            "vram_bytes": 0,
            "context_length": 4096,
            "synthetic_fixture": True,
        }],
        "fixture_provenance": FIXTURE_PROVENANCE,
    }
    rows = []
    for index, project in enumerate(projects):
        rows.append({
            "workspace": f"desktop-smoke-index-{index + 1:02d}",
            "workspace_id": f"desktop-smoke-index-{index + 1:02d}",
            "project": project["name"],
            "root": project["root"],
            "root_available": True,
            "registration_status": "registered",
            "status": "ready",
            "files": 2,
            "chunks": 4 + index,
            "synthetic_fixture": True,
        })
    orphan_id = "desktop-smoke-index-orphan"
    rows.append({
        "workspace": orphan_id,
        "workspace_id": orphan_id,
        "registration_status": "unregistered",
        "status": "indexed",
        "files": 3,
        "chunks": 7,
        "synthetic_fixture": True,
    })
    workspaces = {"success": True, "workspaces": rows, "total": len(rows),
                  "limit": 100, "offset": 0, "fixture_provenance": FIXTURE_PROVENANCE}

    responses = {
        "models": {
            "object": "list", "data": model_rows,
            "fixture_provenance": FIXTURE_PROVENANCE,
        },
        "resident": resident,
        "ollama_management": {
            "success": True,
            "models": management_rows,
            "count": len(management_rows),
            "running_status_available": True,
            "fixture_provenance": FIXTURE_PROVENANCE,
        },
        "workspaces": workspaces,
    }
    evidence = {
        "synthetic": True,
        "provenance": FIXTURE_PROVENANCE,
        "expected": {
            "model_names": [row["id"] for row in model_rows],
            "short_tag_count": 10,
            "long_similar_tag_group": long_group,
            "missing_digest_names": sorted(missing_digest),
            "resident_name": resident_name,
            "ollama_management_model_names": [row["name"] for row in management_rows],
            "workspace_projects": [
                {"group": row["group"], "name": row["name"], "root": row["root"]}
                for row in projects
            ],
            "same_name_roots": [projects[0]["root"], projects[1]["root"]],
            "orphan_workspace_id": orphan_id,
            "workspace_count": 11,
            "verification_timestamp": None,
        },
        "served_paths": [],
    }
    return responses, evidence


def response_for_get(path: str, responses: dict[str, dict]) -> tuple[str, dict] | None:
    """Return fixture only for the exact inventory and workspace GET routes."""
    route = fixture_route(path)
    if route is None:
        return None
    payload = responses[route]
    if route != "workspaces":
        return route, payload

    query = parse_qs(urlsplit(path).query, keep_blank_values=True)
    if not query:
        return route, payload
    if set(query) != {"limit", "offset"}:
        return route, {"success": False, "error_code": "invalid_page", "fixture_provenance": FIXTURE_PROVENANCE}
    try:
        if any(len(values) != 1 for values in query.values()):
            raise ValueError
        limit, offset = int(query["limit"][0]), int(query["offset"][0])
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return route, {"success": False, "error_code": "invalid_page", "fixture_provenance": FIXTURE_PROVENANCE}
    page = dict(payload)
    page["limit"] = limit
    page["offset"] = offset
    page["workspaces"] = payload["workspaces"][offset:offset + limit]
    return route, page
