from __future__ import annotations

import json
import threading
import time
import urllib.request
import urllib.error
import pytest
import base64
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.app import LocalAIApp
from local_ai_hub import http_server


def _post(url: str, payload: dict, *, origin: str = "chrome-extension://fixture", request_id: str | None = None, extra_headers: dict[str, str] | None = None) -> dict:
    headers = {
        "Content-Type": "application/json",
        "Origin": origin,
    }
    headers.update(extra_headers or {})
    if request_id:
        headers["X-LocalAI-Request-ID"] = request_id
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return json.loads(error.read().decode("utf-8"))


def test_browser_capability_capture_and_review_routes_are_explicit_and_origin_scoped(tmp_path: Path) -> None:
    from tools import desktop

    state_dir = tmp_path / "state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("\n".join(
            [
                '[server]',
                'bind = "127.0.0.1"',
                'port = 11498',
                f'state_dir = "{state_dir.as_posix()}"',
                '[security]',
                '[browser_bridge]',
                'enabled = true',
                'allowed_origins = ["chrome-extension://fixture"]',
                'max_payload_bytes = 200000',
            ]
        ))),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    # The vision service is stubbed below. Declare its provider for capability admission.
    app.config["ollama"] = {"enabled": True}
    app.config["features"]["vision"] = True
    app.config["hardware"]["profile"] = "balanced"
    app.config["_hardware"]["profile"] = "balanced"
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        config_path.write_text(
            config_path.read_text(encoding="utf-8").replace("port = 11498", f"port = {server.server_address[1]}"),
            encoding="utf-8",
        )
        capability = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3},
        )
        assert capability["success"] is True
        assert capability["one_use"] is True

        missing_tab = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture"},
        )
        assert missing_tab["terminal"] is True
        assert "tab_id" in missing_tab["error"]

        missing_window = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture", "tab_id": 7},
        )
        assert missing_window["terminal"] is True
        assert "window_id" in missing_window["error"]

        unsupported = _post(
            f"{base}/api/browser/capture",
            {"capability": capability["capability"], "tab_id": 7, "window_id": 3, "capture_error": "permission_denied"},
        )
        assert unsupported["success"] is False
        assert unsupported["error_code"] == "permission_denied"

        retired_header = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture", "tab_id": 8, "window_id": 3},
            extra_headers={"X-LocalAI-Tenant": "retired"},
        )
        assert retired_header["error_code"] == "retired_tenant_header"

        capability = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3},
        )
        captured = _post(
            f"{base}/api/browser/capture",
            {
                "capability": capability["capability"],
                "tab_id": 7,
                "window_id": 3,
                "url": "https://fixture.test/checkout?session=preserved",
                "target_origin": "https://fixture.test",
                "captured_at": "2026-09-18T10:20:30.123Z",
                "privacy_notice_acknowledged": True,
                "full_capture_acknowledged": True,
                "capture_identity": {
                    "initial": {
                        "url": "https://fixture.test/checkout?session=preserved",
                        "target_origin": "https://fixture.test",
                        "document_token": "document:fixture:1",
                        "document_state_token": "state:fixture:1",
                        "relevant_state_token": "sha256:" + "a" * 64,
                        "relevant_state_complete": True,
                        "history_state_token": "b" * 64,
                        "viewport_token": "1280x720@1",
                        "interaction_observed": True,
                    },
                    "final": {
                        "url": "https://fixture.test/checkout?session=preserved",
                        "target_origin": "https://fixture.test",
                        "document_token": "document:fixture:1",
                        "document_state_token": "state:fixture:1",
                        "relevant_state_token": "sha256:" + "a" * 64,
                        "relevant_state_complete": True,
                        "history_state_token": "b" * 64,
                        "viewport_token": "1280x720@1",
                        "interaction_observed": True,
                    },
                },
                "title": "Signed-in checkout",
                "screenshot": "data:image/png;base64," + base64.b64encode(b"png-fixture").decode("ascii"),
                "dom": {
                    "redaction": "none",
                    "html": '<main data-authenticated="true"><button id="pay">Pay</button></main>',
                    "elements": [{"element_id": "e0", "tag": "main"}, {"element_id": "e1", "tag": "button"}],
                },
                "accessibility": {"snapshot": [{"element_id": "e1", "role": "button", "name": "Pay"}]},
                "computed_styles": {"e1": {"display": "inline-block"}},
                "runtime": {"console_refs": [], "network_refs": [{"request_id": "resource:0", "method": "GET", "status": 200}]},
                "viewport": {"width": 1280, "height": 720, "device_scale_factor": 1},
            },
        )
        assert captured["success"] is True, captured
        assert captured["page"]["url"] == "https://fixture.test/checkout"
        assert captured["bundle_artifact_id"]

        artifacts_before_bad_provenance = {
            item["artifact_id"] for item in app.artifacts.list(limit=100)
        }
        malformed_capability = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://fixture", "tab_id": 7, "window_id": 3},
        )
        malformed_capture = _post(
            f"{base}/api/browser/capture",
            {
                "capability": malformed_capability["capability"],
                "tab_id": 7,
                "window_id": 3,
                "url": "https://fixture.test/checkout",
                "target_origin": "https://spoofed.test",
                "captured_at": "2026-09-18T10:20:30.123Z",
                "privacy_notice_acknowledged": True,
                "full_capture_acknowledged": True,
                "capture_identity": {
                    "initial": {
                        "url": "https://fixture.test/checkout",
                        "target_origin": "https://fixture.test",
                        "document_token": "document:fixture:2",
                        "document_state_token": "state:fixture:2",
                        "relevant_state_token": "sha256:" + "a" * 64,
                        "relevant_state_complete": True,
                        "history_state_token": "b" * 64,
                        "viewport_token": "1280x720@1",
                        "interaction_observed": True,
                    },
                    "final": {
                        "url": "https://fixture.test/checkout",
                        "target_origin": "https://fixture.test",
                        "document_token": "document:fixture:2",
                        "document_state_token": "state:fixture:2",
                        "relevant_state_token": "sha256:" + "a" * 64,
                        "relevant_state_complete": True,
                        "history_state_token": "b" * 64,
                        "viewport_token": "1280x720@1",
                        "interaction_observed": True,
                    },
                },
                "screenshot": "data:image/png;base64," + base64.b64encode(b"png-fixture").decode("ascii"),
                "dom": {"redaction": "none", "html": "<main />", "elements": []},
            },
        )
        assert malformed_capture["success"] is False
        assert malformed_capture["error_code"] == "target_origin_mismatch"
        assert {item["artifact_id"] for item in app.artifacts.list(limit=100)} == artifacts_before_bad_provenance

        control = desktop.HubControl(str(config_path))
        catalog = desktop.dispatch(control, {"op": "vision_artifact_list"})
        assert catalog["success"] is True
        assert catalog["next_cursor"] is None
        [selected] = catalog["artifacts"]
        assert selected["artifact_id"] == captured["bundle_artifact_id"]
        assert selected["title"] == "Signed-in checkout"
        assert selected["review_ready"] is True
        assert set(selected) == {
            "artifact_id", "kind", "size_bytes", "created_at", "mime_type",
            "title", "captured_at", "review_ready", "review_completeness", "privacy_mode",
        }

        original_vision = app.services.vision
        app.services.vision = lambda payload: {
            "success": True,
            "bundle_artifact_id": payload.get("bundle_artifact_id"),
        }
        try:
            review = _post(
                f"{base}/api/task/vision",
                {"bundle_artifact_id": captured["bundle_artifact_id"], "prompt": "Review checkout"},
                request_id="t17-vision-review-route",
            )
            native_review = desktop.dispatch(control, {"op": "vision_bundle_review", "args": {
                "artifact_id": selected["artifact_id"], "kind": selected["kind"],
                "review_ready": selected["review_ready"], "prompt": "Review checkout", "confirmed": True,
            }})
        finally:
            app.services.vision = original_vision
        assert review == {
            "success": True,
            "bundle_artifact_id": captured["bundle_artifact_id"],
            "request_id": "t17-vision-review-route",
        }
        assert native_review["success"] is True
        assert native_review["bundle_artifact_id"] == captured["bundle_artifact_id"]
    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = previous_app
        app.close()


@pytest.mark.parametrize(("image_format", "mime"), [("PNG", "image/png"), ("WEBP", "image/webp")])
def test_native_vision_upload_dispatch_reaches_live_task_vision_route(
    tmp_path: Path, image_format: str, mime: str,
) -> None:
    import hashlib
    import io

    from PIL import Image

    from tools import desktop

    state_dir = tmp_path / "state"
    config_path = tmp_path / "config.toml"

    def config(port: int) -> str:
        return (
            "[local_ai_hub]\nconfig_schema_version = 1\n\n"
            "[server]\nbind = \"127.0.0.1\"\n"
            f"port = {port}\nstate_dir = \"{state_dir.as_posix()}\"\n"
            "[security]\n"
        )

    config_path.write_text(config(11498), encoding="utf-8")
    app = LocalAIApp(str(config_path))
    # This test replaces the vision service with a local capture stub.
    app.config["ollama"] = {"enabled": True}
    app.config["features"]["vision"] = True
    app.config["hardware"]["profile"] = "balanced"
    app.config["_hardware"]["profile"] = "balanced"
    received = []
    original_vision = app.services.vision

    def capture_request(payload: dict) -> dict:
        received.append(payload)
        return {
            "success": True,
            "source": payload.get("source"),
            "prompt": payload.get("prompt"),
        }

    app.services.vision = capture_request
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config_path.write_text(config(server.server_address[1]), encoding="utf-8")
        image_bytes = io.BytesIO()
        Image.new("RGB", (2, 2), (255, 0, 0)).save(image_bytes, format=image_format)
        raw = image_bytes.getvalue()
        digest = hashlib.sha256(raw).hexdigest()
        image = tmp_path / f"vision.{image_format.lower()}"
        image.write_bytes(raw)

        result = desktop.dispatch(
            desktop.HubControl(str(config_path)),
            {"op": "vision_review", "args": {
                "file": str(image), "prompt": "Describe", "image_sha256": digest,
                "confirmed": True,
            }},
        )

        assert result["success"] is True
        assert result["source"] == "upload"
        assert "prompt" not in result
        assert received == [{
            "prompt": "Describe",
            "source": "upload",
            "image": f"data:{mime};base64," + base64.b64encode(raw).decode("ascii"),
        }]
    finally:
        app.services.vision = original_vision
        server.shutdown()
        server.server_close()
        http_server.APP = previous_app
        app.close()


def test_native_vision_rejects_animated_webp() -> None:
    import io

    from PIL import Image

    from tools import desktop

    raw = io.BytesIO()
    first = Image.new("RGB", (2, 2), "red")
    second = Image.new("RGB", (2, 2), "blue")
    first.save(raw, format="WEBP", save_all=True, append_images=[second], duration=100)
    with pytest.raises(ValueError, match="still WebP"):
        desktop.validate_vision_image(raw.getvalue())


def test_browser_stage_commit_and_abandon_http_lifecycle(tmp_path: Path, monkeypatch) -> None:
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("\n".join(
            [
                '[server]',
                'bind = "127.0.0.1"',
                'port = 11499',
                f'state_dir = "{state_dir.as_posix()}"',
                '[browser_bridge]',
                'enabled = true',
                'allowed_origins = ["chrome-extension://fixture"]',
                'max_payload_bytes = 200000',
            ]
        ))),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    app.config["features"]["vision"] = True
    app.config["hardware"]["profile"] = "balanced"
    app.config["_hardware"]["profile"] = "balanced"
    app.config["browser_bridge"]["capability_ttl_seconds"] = 1
    from local_ai_hub import browser_bridge

    # Logical operations occur before expiry regardless of HTTP/disk scheduling.
    # Patch only this module's clock, not the shared time module or server timers.
    capture_clock = [time.monotonic()]
    monkeypatch.setattr(browser_bridge, "time", SimpleNamespace(monotonic=lambda: capture_clock[0]))
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        origin = "chrome-extension://fixture"
        capability = _post(
            f"{base}/api/browser/capability",
            {"origin": origin, "tab_id": 7, "window_id": 3},
        )["capability"]
        payload = {
            "capability": capability,
            "origin": origin,
            "tab_id": 7,
            "window_id": 3,
            "request_id": "http-staged-commit",
            "url": "https://fixture.test/checkout",
            "target_origin": "https://fixture.test",
            "privacy_notice_acknowledged": True,
            "full_capture_acknowledged": True,
            "capture_identity": {
                "initial": {
                    "url": "https://fixture.test/checkout",
                    "target_origin": "https://fixture.test",
                    "document_token": "document:http:1",
                    "document_state_token": "state:http:1",
                    "relevant_state_token": "sha256:" + "a" * 64,
                    "relevant_state_complete": True,
                    "history_state_token": "b" * 64,
                    "viewport_token": "1280x720@1",
                    "interaction_observed": True,
                },
                "final": {
                    "url": "https://fixture.test/checkout",
                    "target_origin": "https://fixture.test",
                    "document_token": "document:http:1",
                    "document_state_token": "state:http:1",
                    "relevant_state_token": "sha256:" + "a" * 64,
                    "relevant_state_complete": True,
                    "history_state_token": "b" * 64,
                    "viewport_token": "1280x720@1",
                    "interaction_observed": True,
                },
            },
            "screenshot": "data:image/png;base64," + base64.b64encode(b"png-fixture").decode("ascii"),
            "dom": {"redaction": "none", "html": "<main />", "elements": [{"element_id": "e0", "tag": "main"}]},
        }
        staged = _post(f"{base}/api/browser/capture/stage", payload)
        assert staged["success"] is True, staged
        assert staged["staged"] is True
        assert "bundle_artifact_id" not in staged

        request = {key: payload[key] for key in ("capability", "origin", "tab_id", "window_id", "request_id")}
        committed = _post(f"{base}/api/browser/capture/commit", request)
        artifacts_after_commit = app.artifacts.list(limit=100)
        replay = _post(f"{base}/api/browser/capture/commit", request)
        assert committed["success"] is True
        assert committed["bundle_artifact_id"]
        assert replay == committed
        assert committed["bundle_artifact_id"] in {item["artifact_id"] for item in artifacts_after_commit}
        stored_bundle = app.artifacts.get(committed["bundle_artifact_id"])
        assert stored_bundle["success"] is True
        assert app.artifacts.list(limit=100) == artifacts_after_commit

        abandoned_capability = _post(
            f"{base}/api/browser/capability",
            {"origin": origin, "tab_id": 7, "window_id": 3},
        )["capability"]
        abandoned_payload = {**payload, "capability": abandoned_capability, "request_id": "http-staged-abandon"}
        abandoned_stage = _post(f"{base}/api/browser/capture/stage", abandoned_payload)
        assert abandoned_stage["success"] is True, abandoned_stage
        abandoned_request = {**request, "capability": abandoned_capability, "request_id": "http-staged-abandon"}
        abandoned = _post(f"{base}/api/browser/capture/abandon", abandoned_request)
        late_commit = _post(f"{base}/api/browser/capture/commit", abandoned_request)
        assert abandoned["success"] is True
        assert abandoned["abandoned"] is True
        assert late_commit == abandoned

        expired_capability = _post(
            f"{base}/api/browser/capability",
            {"origin": origin, "tab_id": 7, "window_id": 3},
        )["capability"]
        expired_payload = {**payload, "capability": expired_capability, "request_id": "http-staged-expiry"}
        expired_stage = _post(f"{base}/api/browser/capture/stage", expired_payload)
        assert expired_stage["success"] is True
        expired_request = {**request, "capability": expired_capability, "request_id": "http-staged-expiry"}
        capture_clock[0] += 1.1
        expired_commit = _post(f"{base}/api/browser/capture/commit", expired_request)
        expired_replay = _post(f"{base}/api/browser/capture/commit", expired_request)
        assert expired_commit["success"] is False, {
            "commit": expired_commit,
            "stage": expired_stage,
            "browser_bridge_config": app.config.get("browser_bridge"),
        }
        assert expired_commit["error_code"] == "capture_expired"
        assert expired_replay == expired_commit
        assert app.artifacts.list(limit=100) == artifacts_after_commit
    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = previous_app
        app.close()


def test_tokenless_bridge_and_review_require_configured_origin(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("\n".join([
            "[server]", 'bind = "127.0.0.1"', "port = 11499", f'state_dir = "{state_dir.as_posix()}"',
            "[security]",
            "[browser_bridge]", "enabled = true", 'allowed_origins = ["chrome-extension://token-only"]',
        ]))), encoding="utf-8"
    )
    app = LocalAIApp(str(config_path))
    # The vision service is stubbed below. Declare its provider for capability admission.
    app.config["ollama"] = {"enabled": True}
    app.config["features"]["vision"] = True
    app.config["hardware"]["profile"] = "balanced"
    app.config["_hardware"]["profile"] = "balanced"
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        retired_preflight = urllib.request.Request(
            f"{base}/api/vision/review",
            headers={
                "Origin": "chrome-extension://token-only",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            }, method="OPTIONS"
        )
        with pytest.raises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(retired_preflight)
        assert rejected.value.code == 404
        rejected.value.close()

        preflight = urllib.request.Request(
            f"{base}/api/task/vision",
            headers={
                "Origin": "chrome-extension://token-only",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            }, method="OPTIONS"
        )
        with urllib.request.urlopen(preflight) as response:
            assert response.status == 204
            assert response.headers["Access-Control-Allow-Origin"] == "chrome-extension://token-only"
            assert "X-LocalAI-Token" not in response.headers["Access-Control-Allow-Headers"]

        namespace_preflight = urllib.request.Request(
            f"{base}/api/browser/unknown-fixture",
            headers={"Origin": "chrome-extension://token-only", "Access-Control-Request-Method": "POST"},
            method="OPTIONS",
        )
        with urllib.request.urlopen(namespace_preflight) as response:
            assert response.status == 204
        unlisted_preflight = urllib.request.Request(
            f"{base}/api/browser/capture",
            headers={"Origin": "chrome-extension://unlisted", "Access-Control-Request-Method": "POST"},
            method="OPTIONS",
        )
        with pytest.raises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(unlisted_preflight)
        assert rejected.value.code == 403
        rejected.value.close()

        browser_preflight = urllib.request.Request(
            f"{base}/api/browser/capture",
            headers={
                "Origin": "chrome-extension://token-only",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            }, method="OPTIONS"
        )
        with urllib.request.urlopen(browser_preflight) as response:
            assert response.status == 204
            assert response.headers["Access-Control-Allow-Origin"] == "chrome-extension://token-only"
            assert "X-LocalAI-Token" not in response.headers["Access-Control-Allow-Headers"]

        capability = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://token-only", "tab_id": 7, "window_id": 3},
            origin="chrome-extension://token-only",
        )
        assert capability["success"] is True
        denied = _post(
            f"{base}/api/browser/capability",
            {"origin": "chrome-extension://unlisted", "tab_id": 7, "window_id": 3},
            origin="chrome-extension://unlisted",
        )
        assert denied["success"] is False

        original_vision = app.services.vision
        app.services.vision = lambda payload: {"success": True}
        try:
            review = _post(
                f"{base}/api/task/vision",
                {"bundle_artifact_id": "frontend-review-bundle:artifact", "prompt": "Review"},
                origin="chrome-extension://token-only",
                request_id="t17-token-vision-review-route",
            )
        finally:
            app.services.vision = original_vision
        assert review == {
            "success": True,
            "request_id": "t17-token-vision-review-route",
        }
        denied = _post(
            f"{base}/api/task/vision",
            {"bundle_artifact_id": "frontend-review-bundle:artifact", "prompt": "Review"},
            origin="chrome-extension://token-only",
            extra_headers={"X-LocalAI-Tenant": "retired"},
        )
        assert denied["error_code"] == "retired_tenant_header"
    finally:
        server.shutdown()
        server.server_close()
        http_server.APP = previous_app
        app.close()
