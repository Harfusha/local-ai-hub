from local_ai_hub.code_index import CodeIndex
from local_ai_hub import repo_tools_context
from local_ai_hub.repo_tools import RepositoryTools


def test_impact_honors_explicit_dependent_limit_above_default_cap(tmp_path):
    root = tmp_path / "repo"
    source = root / "src"
    source.mkdir(parents=True)
    (source / "target.py").write_text("def SharedNeedle(): return True\n", encoding="utf-8")
    paths = []
    for number in range(101):
        name = f"caller_{number:03}.py"
        (source / name).write_text(
            f"from target import SharedNeedle\ndef caller_{number}(): return SharedNeedle()\n",
            encoding="utf-8",
        )
        paths.append(f"src/{name}")

    config = {"server": {"state_dir": str(tmp_path / "state")}}
    tools = RepositoryTools(config)
    index = CodeIndex(config, repo_tools=tools)
    indexed = index.update_files_batch(str(root), ["src/target.py", *paths])
    assert indexed["success"] is True

    result = index.impact(str(root), ["src/target.py"], max_dependents=101)

    assert result["success"] is True
    assert len(result["likely_dependents"]) == 101

def test_fallback_impact_bounds_file_scan_and_reports_partial_coverage(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    source = root / "src" / "target.py"
    source.parent.mkdir(parents=True)
    source.write_text("def SharedNeedle(): return True\n", encoding="utf-8")

    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(
        tools,
        "git_diff",
        lambda *_args, **_kwargs: {
            "success": True,
            "changed_files": ["src/target.py"],
            "truncated": False,
            "diff_sha256": "test-digest",
        },
    )
    monkeypatch.setattr(tools, "_rg", None)
    monkeypatch.setattr("local_ai_hub.repo_tools._IMPACT_SCAN_MAX_FILES", 3)
    observed = {}

    def iter_files(_root, *, max_depth, max_files, inventory_status, inventory_deadline):
        observed.update(
            max_depth=max_depth,
            max_files=max_files,
            inventory_status=inventory_status,
            inventory_deadline=inventory_deadline,
        )
        for _ in range(max_files):
            yield source, source.stat()

    monkeypatch.setattr(tools, "_iter_files_with_stat", iter_files)

    result = tools.impact_analysis(str(root))

    assert observed["max_files"] == 4
    assert observed["inventory_deadline"] is not None
    assert observed["inventory_status"] is not None
    assert result["analysis_coverage"] == {
        "complete": False,
        "files_scanned": 3,
        "limit": 3,
        "truncated_reason": "file_limit",
    }


def test_fallback_impact_caps_ripgrep_timeout(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    source = root / "src" / "target.py"
    source.parent.mkdir(parents=True)
    source.write_text("def SharedNeedle(): return True\n", encoding="utf-8")

    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(
        tools,
        "git_diff",
        lambda *_args, **_kwargs: {
            "success": True,
            "changed_files": ["src/target.py"],
            "truncated": False,
            "diff_sha256": "test-digest",
        },
    )
    monkeypatch.setattr(tools, "_rg", "rg")
    monkeypatch.setattr(tools, "ripgrep_timeout", 30.0)
    observed = {}

    def run_rg(*_args, timeout, **_kwargs):
        observed["timeout"] = timeout
        raise TimeoutError("synthetic ripgrep timeout")

    monkeypatch.setattr(repo_tools_context, "run_hidden", run_rg)
    monkeypatch.setattr(
        tools,
        "_iter_files_with_stat",
        lambda _root, *, max_depth, max_files, inventory_status, inventory_deadline: iter(
            [(source, source.stat())]
        ),
    )

    result = tools.impact_analysis(str(root))

    assert observed["timeout"] == 1.5
    assert result["analysis_coverage"]["complete"] is True


def test_fallback_impact_ignores_truncated_ripgrep_inventory(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "repo"
    source = root / "src" / "target.py"
    consumer = root / "src" / "consumer.py"
    source.parent.mkdir(parents=True)
    source.write_text("def SharedNeedle(): return True\n", encoding="utf-8")
    consumer.write_text("from target import SharedNeedle\nSharedNeedle()\n", encoding="utf-8")

    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(
        tools,
        "git_diff",
        lambda *_args, **_kwargs: {
            "success": True,
            "changed_files": ["src/target.py"],
            "truncated": False,
            "diff_sha256": "test-digest",
        },
    )
    monkeypatch.setattr(tools, "_rg", "rg")
    monkeypatch.setattr(
        repo_tools_context,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout="src/target.py\n", stdout_truncated=True,
        ),
    )

    result = tools.impact_analysis(str(root))

    assert result["success"] is True
    assert [item["path"] for item in result["likely_dependents"]] == ["src/consumer.py"]
    assert result["analysis_coverage"]["complete"] is True


def test_fallback_impact_reports_inventory_deadline_timeout(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    source = root / "src" / "target.py"
    source.parent.mkdir(parents=True)
    source.write_text("def SharedNeedle(): return True\n", encoding="utf-8")

    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    monkeypatch.setattr(
        tools,
        "git_diff",
        lambda *_args, **_kwargs: {
            "success": True,
            "changed_files": ["src/target.py"],
            "truncated": False,
            "diff_sha256": "test-digest",
        },
    )
    monkeypatch.setattr(tools, "_rg", None)
    observed = {}

    def timed_out_inventory(
        _root, *, max_depth, max_files, inventory_status, inventory_deadline
    ):
        observed["inventory_deadline"] = inventory_deadline
        inventory_status["complete"] = False
        inventory_status["reasons"].append("time_limit")
        return iter(())

    monkeypatch.setattr(tools, "_iter_files_with_stat", timed_out_inventory)

    result = tools.impact_analysis(str(root))

    assert observed["inventory_deadline"] is not None
    assert result["analysis_coverage"] == {
        "complete": False,
        "files_scanned": 0,
        "limit": 8_000,
        "truncated_reason": "deadline",
    }


def test_repo_impact_reuses_diff_when_code_index_falls_back(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub.services import LocalAIServices

    root = tmp_path / "repo"
    source = root / "src" / "target.py"
    source.parent.mkdir(parents=True)
    source.write_text("def SharedNeedle(): return True\n", encoding="utf-8")

    tools = RepositoryTools({"server": {"state_dir": str(tmp_path / "state")}})
    diff = {
        "success": True,
        "changed_files": ["src/target.py"],
        "truncated": False,
        "diff_sha256": "test-digest",
    }
    diff_calls = []

    def git_diff(*_args, **_kwargs):
        diff_calls.append(1)
        return diff

    monkeypatch.setattr(tools, "git_diff", git_diff)
    monkeypatch.setattr(tools, "_rg", None)
    service = LocalAIServices.__new__(LocalAIServices)
    service.repo_tools = tools
    service.code_index = SimpleNamespace(impact=lambda *_args, **_kwargs: {"success": False})
    service.deterministic = None
    service._repo_cached = lambda _op, _root, _params, compute: compute()

    result = service.repo_impact(str(root))

    assert result["success"] is True
    assert result["method"] == "scan-fallback"
    assert len(diff_calls) == 1
