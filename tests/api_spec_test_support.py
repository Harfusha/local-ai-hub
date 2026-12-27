"""Current API-spec mock transport uses the exact paged response contract."""
from local_ai_hub.api_spec_page import API_SPEC_REVISION_SCOPE, api_spec_snapshot_page
from local_ai_hub.cache import stable_hash


def api_spec_fixture_post(payload):
    def post(_path, arguments, **_kwargs):
        rows = [{"file": "routes.py", "line": i + 1, **row}
                for i, row in enumerate(payload["endpoints"])]
        root = arguments["root"]
        snapshot = {"success": True, "root": root, "framework": arguments.get("framework"),
                    "openapi": "3.0.0", "info": {}, "total_endpoints": len(rows),
                    "revision_scope": API_SPEC_REVISION_SCOPE, "coverage_complete": True,
                    "coverage": {"scope": "supported_static_route_sources", "complete": True,
                                 "files_read": 1, "skipped_files": 0, "skipped_directories": 0,
                                 "incomplete_reasons": []}, **payload, "endpoints": rows}
        snapshot["inventory_revision"] = stable_hash(snapshot)
        return api_spec_snapshot_page(snapshot, limit=arguments["limit"],
                                      offset=arguments["offset"], retained=True)
    return post
