def test_native_desktop_discloses_trace_access_and_retention_policy():
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parents[1]
    source = (root / "desktop/src/views/requests.rs").read_text(encoding="utf-8")
    catalog = (root / "desktop/src/views/i18n/requests.rs").read_text(encoding="utf-8")
    key = re.search(r'const TRACE_ACCESS_POLICY: &str = "([^"]+)";', source)
    assert key, "Trace policy must have a single localized message key"
    assert re.search(
        r'ui\.small\(translations::text\(\s*self\.locale,\s*TRACE_ACCESS_POLICY\s*\)\);',
        source,
    ), "Trace tools must display the localized access and retention policy"
    assert f'("{key.group(1)}",' in catalog
    assert "Full inputs and outputs are captured only when detailed telemetry is enabled" in key.group(1)
    assert "Stored details appear as recorded" in key.group(1)
    assert "local access only" in key.group(1)
    assert "separate local retention policy" in key.group(1)
    assert "pouze při zapnuté podrobné telemetrii" in catalog
    assert "přístup je pouze místní" in catalog
    assert "samostatnými zásadami" in catalog


def test_retired_web_routes_return_json_not_found(monkeypatch) -> None:
    import json
    import threading
    import urllib.error
    import urllib.request
    from types import SimpleNamespace
    from local_ai_hub import http_server
    import pytest

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}))
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/", "/dashboard", "/dashboard/", "/favicon.ico"):
            with pytest.raises(urllib.error.HTTPError) as rejected:
                urllib.request.urlopen(urllib.request.Request(
                    f"http://127.0.0.1:{server.server_address[1]}{path}",
                ), timeout=3)
            assert rejected.value.code == 404
            assert rejected.value.headers.get_content_type() == "application/json"
            assert json.loads(rejected.value.read())["error"] == "Route not found."
            rejected.value.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
