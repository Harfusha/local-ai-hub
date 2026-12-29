"""Opt-in native Magnitude metadata contract. Never loads or invokes a model."""

import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
import uuid

import psutil
import pytest


@pytest.mark.skipif(
    os.environ.get("MAGNITUDE_NATIVE_METADATA_SMOKE") != "1",
    reason="Native Magnitude metadata smoke requires explicit opt-in",
)
def test_magnitude_native_metadata(tmp_path):
    executable = Path(os.environ["MAGNITUDE_NATIVE_EXECUTABLE"])
    installation = Path(os.environ["MAGNITUDE_NATIVE_INSTALLATION"])
    assert executable.is_absolute() and executable.is_file()
    assert installation.is_absolute() and installation.is_file()
    assert executable.resolve().parent == installation.resolve().parent / "bin"

    models = tmp_path / "models"
    cache = tmp_path / "cache"
    models.mkdir()
    cache.mkdir()
    config = tmp_path / "local-models.json"
    config.write_text(json.dumps({
        "roots": [{"kind": "Folder", "path": str(models), "enabled": True}],
        "added": [], "hidden": [], "drafters": [],
    }), encoding="utf-8")

    # Bind an ephemeral loopback port. Check instance identity before using metadata.
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    instance = uuid.uuid4().hex
    token = secrets.token_urlsafe(32)
    env = dict(os.environ, MAGNITUDE_ICN_AUTH_TOKEN=token,
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    for variable in ("APPDATA", "LOCALAPPDATA", "HF_HOME", "XDG_CACHE_HOME"):
        directory = tmp_path / variable.lower()
        directory.mkdir()
        env[variable] = str(directory)
    process = subprocess.Popen([
        str(executable), "serve", "--installation", str(installation),
        "--bind", f"127.0.0.1:{port}", "--instance-id", instance,
        "--exit-on-stdin-eof", "--model-store", str(models),
        "--cache-root", str(cache), "--local-models-config", str(config),
    ], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)

    def owns_listener():
        if process.poll() is not None:
            return False
        return any(connection.status == psutil.CONN_LISTEN
                   and connection.laddr.ip == "127.0.0.1" and connection.laddr.port == port
                   for connection in psutil.Process(process.pid).net_connections(kind="tcp"))

    def metadata(path):
        assert owns_listener(), "Native listener does not belong to test process"
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.request("GET", path, headers={"Authorization": f"Bearer {token}"})
            response = connection.getresponse()
            assert response.status == 200, f"{path}: HTTP {response.status}"
            body = response.read(8 * 1024 * 1024 + 1)
            assert len(body) <= 8 * 1024 * 1024, f"{path}: response too large"
            return json.loads(body)
        finally:
            connection.close()

    try:
        deadline = time.monotonic() + 30
        while True:
            assert process.poll() is None, f"Native service exited: {process.returncode}"
            if not owns_listener():
                if time.monotonic() >= deadline:
                    pytest.fail("Native listener did not start")
                time.sleep(0.1)
                continue
            try:
                health = metadata("/health")
                break
            except (OSError, http.client.HTTPException):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.1)
        assert health["instanceId"] == instance
        assert health["ready"] is True
        assert health["nativeBuild"]
        schema = metadata("/openapi.json")
        assert metadata("/v1/models") is not None
        inventory = metadata("/api/v1/local-models")
        assert inventory["reconciliationComplete"] is True
        assert inventory["models"] == []
        assert metadata("/api/v1/local-models/configuration") is not None

        for path, request_ref, response_ref in (
            ("/api/v1/instances", "EnsureModelInstanceRequest", "ModelInstance"),
            ("/api/v1/models/{model_id}/load-plan", None, "ModelLoadPlan"),
            ("/api/v1/models/{model_id}/properties", None, "PropsResponse"),
        ):
            operation = schema["paths"][path]["post"]
            if request_ref:
                request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
                assert request_schema["$ref"] == f"#/components/schemas/{request_ref}"
            else:
                assert "requestBody" not in operation
            response_schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
            assert response_schema["$ref"] == f"#/components/schemas/{response_ref}"
    finally:
        if process.stdin is not None:
            process.stdin.close()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            # Only the subprocess created above belongs to this test.
            process.kill()
            process.wait(timeout=10)
