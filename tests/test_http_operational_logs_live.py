import json
from pathlib import Path
from urllib import error, parse, request

from tests.test_http_route_operation_acceptance import running_http_hub


def test_log_catalog_tail_and_snapshot_over_http(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    state_dir = Path(app.async_jobs.path).parent
    log = state_dir / "supervisor.log"
    log.write_text("older\nlatest\n", encoding="utf-8")

    def get(path, **query):
        url = base_url + path + ("?" + parse.urlencode(query) if query else "")
        try:
            response = request.urlopen(url, timeout=15)
        except error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    monkeypatch.setattr(app.debug_traces, "enabled", False)
    status, denied = get("/api/logs/sources")
    assert status == 409 and denied["error_code"] == "detailed_diagnostics_disabled"
    monkeypatch.setattr(app.debug_traces, "enabled", True)
    status, catalog = get("/api/logs/sources")
    assert status == 200 and any(s["id"] == "supervisor" and s["available"] for s in catalog["sources"])
    status, page = get("/api/logs/tail", source="supervisor", lines=1)
    assert status == 200 and page["lines"] == ["latest"] and page["next_cursor"]
    with log.open("a", encoding="utf-8") as stream:
        stream.write("new append\n")
    status, older = get("/api/logs/tail", source="supervisor", before=page["next_cursor"], lines=1)
    assert status == 200 and older["lines"] == ["older"]
    log.write_text("replacement\n", encoding="utf-8")
    status, stale = get("/api/logs/tail", source="supervisor", before=page["next_cursor"], lines=1)
    assert status == 409 and stale["error_code"] == "log_cursor_stale"
    status, denied = get("/api/logs/tail", source="../secret")
    assert status == 400 and denied["success"] is False
