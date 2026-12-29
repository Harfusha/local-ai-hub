import json
import sys

import pytest

from tools import hubctl


DELTA = ["--expected-revision", "a" * 64, "--current-observation-revision", "b" * 64]
SEQUENCE = ["--expected-revision", "a" * 64, "--expected-tree", "c" * 40,
            "--record-file", "sequence.json", "--changed-path", "a.py"]


@pytest.mark.parametrize(("command", "offending"), [
    (["summary", "--head=release"], "--head"),
    (["summary", "--continuation-token", "x" * 32, "--change-offset=1"], "--continuation-token"),
    (["details", "--change-offset=2"], "--expected-revision"),
    (["delta", *DELTA, "--changed-path=a.py"], "--changed-path"),
    (["delta", *DELTA, "--base=main"], "--base"),
    (["delta", *DELTA, "--change-offset=2"], "--continuation-revision"),
    (["delta", *DELTA, "--continuation-token", "x" * 32], "--continuation-token"),
    (["sequence-preview", *SEQUENCE, "--preview-digest=x"], "--preview-digest"),
    (["sequence-verify", *SEQUENCE, "--preview-digest=x"], "--preview-digest"),
    (["stage-preview", "--expected-revision=a", "--changed-path=a.py", "--expected-tree=x"], "--expected-tree"),
])
def test_changes_rejects_ignored_or_incomplete_arguments_before_dispatch(
    monkeypatch, tmp_path, capsys, command, offending,
):
    def unexpected(*args, **kwargs):
        pytest.fail("invalid options reached dispatch")

    monkeypatch.setattr(hubctl, "HubClient", unexpected)
    monkeypatch.setattr(hubctl, "load_config", unexpected)
    monkeypatch.setattr(sys, "argv", ["hubctl", "changes", *command, "--root", str(tmp_path), "--json"])
    with pytest.raises(SystemExit) as exc:
        hubctl.main()
    assert exc.value.code == 2
    result = json.loads(capsys.readouterr().out)
    assert result["terminal"] and not result["retryable"]
    assert offending in result["error"]


@pytest.mark.parametrize(("command", "expected"), [
    (["delta", *DELTA, "--change-offset=2", "--continuation-revision=cursor"],
     {"expected_revision": "a" * 64, "current_observed_change_set_id": "b" * 64,
      "offset": 2, "continuation_revision": "cursor"}),
    (["summary", "--continuation-token", "x" * 32], {"continuation_token": "x" * 32}),
    (["pr", "--base=main", "--head=release"], {"base": "main", "head": "release"}),
])
def test_changes_forwards_exact_continuation_and_range(monkeypatch, tmp_path, command, expected):
    sent = []

    class Client:
        def __init__(self, **kwargs):
            pass

        def post(self, path, payload, **kwargs):
            assert path == "/api/repo/split_changes"
            sent.append(payload)
            return {"success": True}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    monkeypatch.setattr(sys, "argv", ["hubctl", "changes", *command, "--root", str(tmp_path)])
    assert hubctl.main() == 0
    assert sent == [{"root": str(tmp_path.resolve()), "mode": command[0], "limit": 8, "offset": 0, **expected}]
