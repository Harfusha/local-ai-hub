import tempfile
from pathlib import Path
import pytest
import local_ai_hub.antigravity_hook as antigravity_hook

from local_ai_hub.antigravity_hook import (
    handle_pre_tool_use,
    handle_post_tool_use,
)




@pytest.mark.parametrize("tool,args", [
    ("read_file", {"Path": "large.py"}),
    ("run_command", {"CommandLine": "python -m pytest"}),
    ("run_command", {"CommandLine": "git status"}),
    ("run_command", {"CommandLine": "rg example"}),
    ("invoke_subagent", {"Prompt": "Keep the original prompt"}),
])
def test_pre_tool_use_leaves_host_request_unchanged(tool, args):
    payload = {"toolCall": {"name": tool, "args": args}}
    assert handle_pre_tool_use(payload) == {}
    assert payload["toolCall"]["args"] == args


def test_antigravity_hook_post_tool_shadow_compile():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)

        # Valid file
        good_file = tmp_path / "valid.py"
        good_file.write_text("def ok(): return 1\n", encoding="utf-8")
        payload_good = {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(good_file)},
            }
        }
        assert handle_post_tool_use(payload_good) == {}

        # Syntax error file
        bad_file = tmp_path / "invalid.py"
        bad_file.write_text("def broken(:\n", encoding="utf-8")
        payload_bad = {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(bad_file)},
            }
        }
        res_bad = handle_post_tool_use(payload_bad)
        assert res_bad == {}

        # Dangerous pattern file (bare except: pass)
        danger_file = tmp_path / "danger.py"
        danger_file.write_text("def silent():\n    try:\n        pass\n    except:\n        pass\n", encoding="utf-8")
        payload_danger = {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(danger_file)},
            }
        }
        res_danger = handle_post_tool_use(payload_danger)
        assert res_danger == {}


def test_antigravity_post_tool_use_stdout_matches_empty_object_contract(monkeypatch, capsys):
    import io
    import json

    payload = {"toolCall": {"name": "edit_file", "args": {}}}
    monkeypatch.setattr(antigravity_hook.sys, "stdin", io.StringIO(json.dumps(payload)))

    assert antigravity_hook.main(["PostToolUse"]) == 0
    assert json.loads(capsys.readouterr().out) == {}


def test_post_tool_use_does_not_run_hidden_checks(tmp_path, monkeypatch):
    from local_ai_hub import shadow_compiler

    target = tmp_path / "edited.json"
    target.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(shadow_compiler, "shadow_check", lambda path: pytest.fail("unexpected check"))
    assert handle_post_tool_use({"toolCall": {
        "name": "write_to_file", "args": {"TargetFile": str(target)},
    }}) == {}


def test_antigravity_session_start_does_not_contact_hub(monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("unexpected Hub request"))
    res = antigravity_hook.handle_session_start({"workspacePaths": ["C:\\test_repo"]})
    msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "local-ai-orchestrator" in msg
    assert "Active Local AI Hub task" not in msg
    assert 'ServerName="local-ai-hub_local-ai"' in msg
    assert 'ToolName="<advertised tool>"' in msg
    assert 'ToolName="local_ai_repo"' not in msg


@pytest.mark.parametrize("body", ["x" * 70000, "ž" * 40000], ids=["oversized-ascii", "oversized-utf8"])
def test_antigravity_session_start_skips_oversized_input(body, monkeypatch, capsys):
    import io
    import json
    import sys

    event = {"workspacePaths": ["C:/fixture"], "lastUserInput": body}
    observed = []

    class BoundedInput(io.StringIO):
        def read(self, size=-1):
            observed.append(size)
            return super().read(size)

    monkeypatch.setattr(sys, "stdin", BoundedInput(json.dumps(event, ensure_ascii=False)))
    assert antigravity_hook.main(["SessionStart"]) == 0
    assert observed == [65537]
    assert json.loads(capsys.readouterr().out) == {}


def test_antigravity_local_edits_do_not_require_review_or_tests(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_STATE_DIR", str(tmp_path / "state"))
    target = tmp_path / "code.py"
    target.write_text("x = 1\n", encoding="utf-8")
    payload = {"conversationId": "conv_test_123", "toolCall": {
        "name": "edit_file", "args": {"Path": str(target)},
    }}
    assert antigravity_hook.handle_post_tool_use(payload) == {}
    assert antigravity_hook.handle_pre_invocation(payload) == {}
    assert antigravity_hook.handle_post_invocation(payload) == {}
    result = antigravity_hook.handle_pre_tool_use({
        "conversationId": "conv_test_123", "toolCall": {
            "name": "run_command", "args": {"CommandLine": "git commit -m 'test'"},
        },
    })
    assert result == {}
    assert not (tmp_path / "state").exists()


def test_antigravity_hook_post_invocation_and_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_STATE_DIR", str(tmp_path / "state"))
    payload = {"conversationId": "conv_post_inv", "toolCall": {
        "name": "write_file", "args": {"Path": str(tmp_path / "foo.py")},
    }}
    assert antigravity_hook.handle_post_tool_use(payload) == {}
    assert antigravity_hook.handle_post_invocation(payload) == {}
    assert antigravity_hook.handle_stop(payload) == {}
    assert not (tmp_path / "state").exists()


def test_antigravity_commit_does_not_require_a_test_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_STATE_DIR", str(tmp_path / "state"))
    payload = {"conversationId": "conv_test", "toolCall": {
        "name": "run_command", "args": {"CommandLine": "git commit -m 'test'"},
    }}
    assert antigravity_hook.handle_pre_tool_use(payload) == {}
    assert not (tmp_path / "state").exists()
