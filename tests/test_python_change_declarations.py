import pytest

from local_ai_hub.change_dependencies import annotate_hunks
from local_ai_hub.change_semantics import _valid
from local_ai_hub.change_semantics import summarize_python_sources
from local_ai_hub.change_task_context import _removed_symbol_references


def summarize(before, after):
    return summarize_python_sources(before.encode(), after.encode(), key="python-declaration-test:" + before + after)


def test_python_function_body_change_is_observed():
    before = "def refund(amount):\n    return amount > 0\n"
    after = "def refund(amount, minimum=10):\n    return amount > minimum\n"
    result = summarize(before, after)
    assert any(s["symbol"] == "refund" and "modified" in s["types"] for s in result["symbols"])
    assert summarize(before, "# note\n" + before)["symbols"] == []


def test_removed_python_method_keeps_class_identity_and_consumer_hint():
    before = "class Policy:\n    def refund(self):\n        return True\n"
    after = "class Policy:\n    pass\n"
    result = summarize(before, after)

    class Index:
        def find_referencing_symbols(self, root, name):
            assert name == "refund"
            return {"success": True, "references": [{"symbol": name, "path": "consumer.py", "line": 4, "kind": "call"}]}

    plan = {"clusters": [{"changes": [{"path": "policy.py", "atoms": [{"semantic": result}]}]}]}
    hints = _removed_symbol_references(Index(), plan, "/repo", ["policy.py"])
    assert hints["candidates"][0]["symbol"] == "Policy.refund"
    assert hints["certainty"] == "uncertain_candidate"


def test_python_removal_flows_from_source_delta_to_real_index(tmp_path):
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "project"
    root.mkdir()
    (root / "consumer.py").write_bytes(b"from policy import refund\n\ndef use():\n    return refund(5)\n")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "consumer.py")["success"] is True
    semantic = summarize("def refund(amount):\n    return amount > 0\n", "")
    plan = {"clusters": [{"changes": [{"path": "policy.py", "atoms": [{"semantic": semantic}]}]}]}
    hints = _removed_symbol_references(index, plan, str(root), ["policy.py"])
    assert any(row["symbol"] == "refund" and row["consumer_path"] == "consumer.py"
               and row["line"] == 4 for row in hints["candidates"])


@pytest.mark.parametrize("after", [b"# retired\n", b"def reimburse(amount):\n    return amount > 0\n"])
def test_git_change_plan_surfaces_removed_or_renamed_python_consumer(tmp_path, after):
    import subprocess
    from types import SimpleNamespace

    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools
    from local_ai_hub.split_changes import run_split_changes

    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (root / "policy.py").write_bytes(b"def refund(amount):\n    return amount > 0\n")
    (root / "consumer.py").write_bytes(b"from policy import refund\n\ndef use():\n    return refund(5)\n")
    git("add", ".")
    git("commit", "-m", "baseline")
    (root / "policy.py").write_bytes(after)
    plan = run_split_changes(SimpleNamespace(_root=lambda value: value, git_status_timeout=10), str(root),
                             changed_paths=None, path_type=type(root), subprocess_module=subprocess,
                             hidden_run_kwargs_fn=lambda: {})
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "consumer.py")["success"] is True
    from local_ai_hub.change_task_context import attach_index_impact

    attach_index_impact(SimpleNamespace(code_index=index), plan, str(root))
    hints = plan["dependency_plan"]["removed_symbol_reference_candidates"]["candidates"]
    assert any(row["symbol"] == "refund" and row["consumer_path"] == "consumer.py" for row in hints)


def test_rename_keeps_previous_qualified_name_in_cache_and_hunks():
    before = "class Policy:\n    def refund(self):\n        return True\n"
    after = before.replace("refund", "reimburse")
    summary = summarize(before, after)
    renamed = next(s for s in summary["symbols"] if "renamed" in s["types"])
    assert renamed["symbol"] == "Policy.reimburse"
    assert renamed["previous_symbol"] == "Policy.refund"
    assert _valid(summary)
    renamed_without_previous = {k: v for k, v in renamed.items() if k != "previous_symbol"}
    assert not _valid({**summary, "symbols": [renamed_without_previous]})
    atom = {"semantic": summary, "hunks": [{"old_start": 2, "old_count": 1, "new_start": 2, "new_count": 1}]}
    annotate_hunks(atom)
    assert {"Policy.refund", "Policy.reimburse"} <= set(atom["hunks"][0]["symbol_candidates"])
