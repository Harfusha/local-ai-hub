"""Exercise the executable native bridge, not only individual dispatch branches."""

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from tools import desktop


def test_native_bridge_subprocess_accepts_the_progress_capable_entrypoint():
    completed = subprocess.run(
        [sys.executable, "-m", "tools.desktop", "--bridge"],
        cwd=Path(__file__).resolve().parents[1],
        input=json.dumps({"op": "operator_catalog", "args": {}}),
        text=True, capture_output=True, timeout=30, check=True,
    )
    envelope = json.loads(completed.stdout)
    assert envelope["ok"] is True, envelope
    assert envelope["result"]["operations"]


def test_native_bridge_forwards_transfer_progress_to_the_canonical_dispatcher():
    control = MagicMock()
    progress = MagicMock()
    args = {"confirmed": True, "file": "archive.zip"}
    with patch.object(desktop, "transfer", return_value={"success": True}) as transfer:
        assert desktop.dispatch(control, {"op": "bundle_export", "args": args}, progress)["success"]
    transfer.assert_called_once_with(control, "bundle_export", args, progress)


def test_native_update_status_uses_the_real_http_client_namespace():
    control = MagicMock()
    control._client.return_value._online.return_value = True
    control._client.return_value._http_port = 8123
    control._client.return_value.agent = "desktop-test"
    with patch("tools.desktop_dispatch.http.client.HTTPConnection") as connection:
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"success":true,"check":{"status":"current"}}'
        result = desktop.dispatch(control, {"op": "update_status", "args": {}})
    assert result["check"]["status"] == "current"
    assert connection.call_args.args == ("127.0.0.1", 8123)
    call = connection.return_value.request.call_args
    assert call.args[:3] == ("GET", "/api/updates", None)
    assert call.args[3]["X-LocalAI-Client"] == "desktop"
    connection.return_value.close.assert_called_once()
    control._client.return_value.close.assert_called_once()
