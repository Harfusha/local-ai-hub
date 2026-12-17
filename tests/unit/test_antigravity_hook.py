import tempfile
from pathlib import Path
import pytest
import local_ai_hub.antigravity_hook as antigravity_hook

from local_ai_hub.antigravity_hook import (
    handle_pre_tool_use,
    handle_post_tool_use,
)


@pytest.fixture(autouse=True)
def hub_offline_by_default(monkeypatch):
    monkeypatch.setattr(antigravity_hook, "_is_hub_online", lambda: False)


def test_antigravity_hook_read_file_bounds():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        huge_file = tmp_path / "huge.py"
        huge_file.write_text("\n".join(f"x_{i} = {i}" for i in range(300)), encoding="utf-8")

        # Full read above the shared 80-line budget is denied by default.
        payload_full = {
            "toolCall": {
                "name": "read_file",
                "args": {"Path": str(huge_file)},
            }
        }
        res = handle_pre_tool_use(payload_full)
        assert res["decision"] == "deny"
        assert "lines > 80" in res["reason"]

        # A bounded 80-line slice is allowed; a wider requested slice is denied by default.
        payload_slice = {
            "toolCall": {
                "name": "read_file",
                "args": {
                    "Path": str(huge_file),
                    "StartLine": 1,
                    "EndLine": 80,
                },
            }
        }
        assert handle_pre_tool_use(payload_slice)["decision"] == "allow"
        payload_slice["toolCall"]["args"]["EndLine"] = 81
        res_wide = handle_pre_tool_use(payload_slice)
        assert res_wide["decision"] == "deny"


def test_antigravity_hook_read_file_auto_clamping(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        huge_file = tmp_path / "huge.py"
        huge_file.write_text("\n".join(f"x_{i} = {i}" for i in range(300)), encoding="utf-8")
        monkeypatch.setenv("LOCAL_AI_AUTO_CLAMP_READS", "1")

        # Full read with clamping enabled overwrites to 1..80
        res_full = handle_pre_tool_use({
            "toolCall": {"name": "read_file", "args": {"Path": str(huge_file)}}
        })
        assert res_full["decision"] == "allow"
        assert res_full.get("overwrite", {}).get("StartLine") == 1
        assert res_full.get("overwrite", {}).get("EndLine") == 80

        # Wide slice with clamping enabled overwrites EndLine to 80
        res_slice = handle_pre_tool_use({
            "toolCall": {
                "name": "read_file",
                "args": {"Path": str(huge_file), "StartLine": 1, "EndLine": 81},
            }
        })
        assert res_slice["decision"] == "allow"
        assert res_slice.get("overwrite", {}).get("EndLine") == 80


def test_antigravity_hook_routes_source_reads_through_hub_when_online(tmp_path, monkeypatch):
    source_file = tmp_path / "module.py"
    source_file.write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(antigravity_hook, "_is_hub_online", lambda: True)

    result = handle_pre_tool_use({"toolCall": {
        "name": "read_file", "args": {"Path": str(source_file)},
    }})

    assert result["decision"] == "deny"
    assert "local ai hub" in result["reason"].casefold()
    assert "local_ai_artifact" in result["reason"]


def test_antigravity_hook_routes_native_search_through_hub_when_online(monkeypatch):
    monkeypatch.setattr(antigravity_hook, "_is_hub_online", lambda: True)

    result = handle_pre_tool_use({"toolCall": {
        "name": "run_command", "args": {"CommandLine": "rg -n -m 5 TODO src"},
    }})

    assert result["decision"] == "deny"
    assert "Local AI Hub" in result["reason"]
    assert "local_ai_repo" in result["reason"]


def test_antigravity_hook_keeps_native_source_read_fallback_when_hub_offline(tmp_path, monkeypatch):
    source_file = tmp_path / "module.py"
    source_file.write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(antigravity_hook, "_is_hub_online", lambda: False)

    result = handle_pre_tool_use({"toolCall": {
        "name": "read_file", "args": {"Path": str(source_file)},
    }})

    assert result["decision"] == "allow"


def test_antigravity_hook_run_command_guards():
    # Bare pytest across all tests denied
    payload_bare_pytest = {
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": "python -m pytest"},
        }
    }
    res_pytest = handle_pre_tool_use(payload_bare_pytest)
    assert res_pytest["decision"] == "deny"
    assert "Unconstrained bare pytest" in res_pytest["reason"]

    # Targeted pytest allowed
    payload_targeted = {
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": "python -m pytest tests/unit/test_foo.py"},
        }
    }
    assert handle_pre_tool_use(payload_targeted)["decision"] == "allow"

    # Broad recursive grep denied
    payload_grep = {
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": "grep -rn 'something' ."},
        }
    }
    assert handle_pre_tool_use(payload_grep)["decision"] == "deny"

    # Context-saving overwrite for git status
    payload_git = {
        "toolCall": {
            "name": "run_command",
            "args": {"CommandLine": "git status"},
        }
    }
    res_git = handle_pre_tool_use(payload_git)
    assert res_git["decision"] == "allow"
    assert res_git.get("overwrite", {}).get("CommandLine") == "git status -s"

    # Context-saving overwrites for git branch and show
    res_branch = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "git branch"}}})
    assert res_branch["decision"] == "allow"
    assert res_branch.get("overwrite", {}).get("CommandLine") == "git branch -v"

    res_branch_a = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "git branch -a"}}})
    assert res_branch_a["decision"] == "allow"
    assert res_branch_a.get("overwrite", {}).get("CommandLine") == "git branch -a --column"

    res_show = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "git show"}}})
    assert res_show["decision"] == "allow"
    assert res_show.get("overwrite", {}).get("CommandLine") == "git show --stat -n 1"

    # Unconstrained git log with extra args gets auto-rewritten with limit and oneline
    res_log_unconstrained = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "git log --author=Adam"}}})
    assert res_log_unconstrained["decision"] == "allow"
    assert res_log_unconstrained.get("overwrite", {}).get("CommandLine") == "git log --author=Adam -n 10 --oneline"

    # Quiet flag auto-appended to compileall and pytest
    res_compile = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "python -m compileall src"}}})
    assert res_compile["decision"] == "allow"
    assert res_compile.get("overwrite", {}).get("CommandLine") == "python -m compileall src -q"

    res_pytest = handle_pre_tool_use({"toolCall": {"name": "run_command", "args": {"CommandLine": "pytest tests/unit/test_foo.py"}}})
    assert res_pytest["decision"] == "allow"
    assert res_pytest.get("overwrite", {}).get("CommandLine") == "pytest tests/unit/test_foo.py -q"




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


def test_antigravity_hook_session_start_dynamic_task_context(monkeypatch):
    monkeypatch.setattr(antigravity_hook, "_is_hub_online", lambda: True)
    monkeypatch.setattr(
        antigravity_hook,
        "_fetch_active_task_context",
        lambda root: "Active Local AI Hub task: task_test (active). Next action: Verify tests.",
    )
    warmup_calls = []
    monkeypatch.setattr(antigravity_hook, "_trigger_repo_warmup", lambda root: warmup_calls.append(root))

    res = antigravity_hook.handle_session_start({"workspacePaths": ["C:\\test_repo"]})
    assert len(res["injectSteps"]) == 1
    sys_msg = res["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "Active Local AI Hub task: task_test (active)" in sys_msg
    assert "local-ai-orchestrator" in sys_msg
    assert warmup_calls == ["C:\\test_repo"]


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
    assert result["decision"] == "allow"
    assert not (tmp_path / "state").exists()


def test_antigravity_hook_invoke_subagent_prompt_steering():
    # Prompt without Hub policy is enriched with subagent routing contract
    payload = {
        "toolCall": {
            "name": "invoke_subagent",
            "args": {
                "Role": "Research Assistant",
                "Prompt": "Investigate authentication flow in repo.",
            },
        }
    }
    res = antigravity_hook.handle_pre_tool_use(payload)
    assert res["decision"] == "allow"
    assert "overwrite" in res
    modified_prompt = res["overwrite"]["Prompt"]
    assert "Investigate authentication flow in repo." in modified_prompt
    assert "Local AI Hub Subagent Policy" in modified_prompt
    assert "local_ai_repo" in modified_prompt
    assert "local_ai_artifact" in modified_prompt

    # Prompt that already references Local AI Hub is left unchanged
    payload_existing = {
        "toolCall": {
            "name": "invoke_subagent",
            "args": {
                "Role": "Researcher",
                "Prompt": "Use Local AI Hub tools for research.",
            },
        }
    }
    res_existing = antigravity_hook.handle_pre_tool_use(payload_existing)
    assert res_existing["decision"] == "allow"
    assert "overwrite" not in res_existing


def test_antigravity_hook_post_invocation_and_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_STATE_DIR", str(tmp_path / "state"))
    payload = {"conversationId": "conv_post_inv", "toolCall": {
        "name": "write_file", "args": {"Path": str(tmp_path / "foo.py")},
    }}
    assert antigravity_hook.handle_post_tool_use(payload) == {}
    assert antigravity_hook.handle_post_invocation(payload) == {}
    assert antigravity_hook.handle_stop(payload) == {}
    assert not (tmp_path / "state").exists()


def test_antigravity_hook_powershell_unconstrained_searches():
    # Get-ChildItem -Recurse denied
    res_gci = antigravity_hook.handle_pre_tool_use({
        "toolCall": {"name": "run_command", "args": {"CommandLine": "Get-ChildItem -Recurse"}}
    })
    assert res_gci["decision"] == "deny"
    assert "Unconstrained repository search" in res_gci["reason"]

    # Select-String -Pattern denied
    res_sls = antigravity_hook.handle_pre_tool_use({
        "toolCall": {"name": "run_command", "args": {"CommandLine": "Select-String -Pattern 'TODO' -Path src/*"}}
    })
    assert res_sls["decision"] == "deny"

    # fd unconstrained denied
    res_fd = antigravity_hook.handle_pre_tool_use({
        "toolCall": {"name": "run_command", "args": {"CommandLine": "fd 'needle'"}}
    })
    assert res_fd["decision"] == "deny"


def test_antigravity_commit_does_not_require_a_test_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCAL_AI_STATE_DIR", str(tmp_path / "state"))
    payload = {"conversationId": "conv_test", "toolCall": {
        "name": "run_command", "args": {"CommandLine": "git commit -m 'test'"},
    }}
    assert antigravity_hook.handle_pre_tool_use(payload)["decision"] == "allow"
    assert not (tmp_path / "state").exists()
