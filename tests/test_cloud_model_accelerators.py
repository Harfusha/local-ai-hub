import json
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub.treesitter_parser import parse_treesitter, is_treesitter_available
from local_ai_hub.command_broker import CommandBroker
from fencing_lease_support import FakeFencingLeaseStore, install_test_work_attempt_fence
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.services import LocalAIServices


def _register_test_worktree(broker: CommandBroker, root: Path, task_id: str, monkeypatch) -> None:
    repo_root = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=root, capture_output=True, text=True, check=True,
    ).stdout.strip()
    branch = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=root,
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    class TaskStore:
        def get(self, requested_task_id: str):
            if requested_task_id != task_id:
                return None
            return SimpleNamespace(checkpoint=SimpleNamespace(state_data={
                "worktree": {
                    "success": True,
                    "worktree_path": str(root),
                    "repo_root": repo_root,
                    "branch": branch,
                }
            }), context=SimpleNamespace(session_id=f"session-{task_id}"))

    broker.set_task_store(TaskStore())
    install_test_work_attempt_fence(broker, FakeFencingLeaseStore())
    monkeypatch.setattr(broker, "_transaction_docker_ready", lambda: (True, ""))

    def execute(argv, cwd, timeout, *_args, **_kwargs):
        assert argv[:3] == ["docker", "run", "--rm"]
        assert "--network=none" in argv
        assert "--read-only" in argv
        completed = subprocess.run(
            argv[-1], cwd=cwd, shell=True, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_ADDOPTS": "-p no:cacheprovider"},
        )
        return {
            "success": completed.returncode == 0,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "duration_ms": 1,
            "timed_out": False,
        }

    monkeypatch.setattr(broker, "_execute", execute)


def make_services(cfg, repo_tools=None, code_idx=None):
    if "models" not in cfg:
        cfg["models"] = {"fast_code": "qwen2.5-coder:7b", "heavy_code": "qwen2.5-coder:7b"}
    if repo_tools is None:
        repo_tools = RepositoryTools(cfg)
    return LocalAIServices(
        config=cfg,
        runtime=MagicMock(),
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=repo_tools,
        code_index=code_idx,
    )



def test_treesitter_csharp_and_typescript_ast():
    if not is_treesitter_available("csharp") or not is_treesitter_available("typescript"):
        pytest.skip("tree-sitter csharp or typescript grammar not installed")

    # C# test
    cs_src = """
using System;
namespace Game.Core {
    public class Player : Entity {
        public int Health { get; set; }
        public void Attack(Entity target) {
            target.TakeDamage(10);
        }
    }
}
"""
    syms, refs, edges = parse_treesitter(cs_src, "csharp")
    sym_map = {s["name"]: s for s in syms}
    assert "Player" in sym_map
    assert sym_map["Player"]["kind"] == "class"
    assert sym_map["Player"]["line"] == 4
    assert sym_map["Player"]["end_line"] == 9

    assert "Attack" in sym_map
    assert sym_map["Attack"]["kind"] == "method"
    assert sym_map["Attack"]["line"] == 6
    assert sym_map["Attack"]["end_line"] == 8

    # Check edges & refs
    assert any(e["dst"] == "Entity" and e["kind"] == "inherits" for e in edges)
    assert any(r["name"] == "TakeDamage" for r in refs)

    # TypeScript test
    ts_src = """
import { Config } from "./config";
export class AuthService {
    verifyToken(token: string): boolean {
        return Config.check(token);
    }
}
"""
    syms_ts, refs_ts, edges_ts = parse_treesitter(ts_src, "typescript")
    sym_map_ts = {s["name"]: s for s in syms_ts}
    assert "AuthService" in sym_map_ts
    assert sym_map_ts["AuthService"]["kind"] == "class"
    assert "verifyToken" in sym_map_ts
    assert any(e["dst"] == "./config" and e["kind"] == "imports" for e in edges_ts)
    assert any(r["name"] == "check" for r in refs_ts)


def test_treesitter_shared_parser_is_safe_for_parallel_calls():
    if not is_treesitter_available("csharp"):
        pytest.skip("tree-sitter csharp grammar not installed")

    source = "namespace Demo { public class Worker { public void Run() {} } }\n"
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: parse_treesitter(source, "csharp"), range(16)))

    assert all(result is not None and any(item["name"] == "Worker" for item in result[0]) for result in results)


def test_include_code_in_code_query(tmp_path: Path):
    py_file = tmp_path / "calculator.py"
    py_file.write_text(
        "class Calculator:\n    def add(self, a, b):\n        return a + b\n",
        encoding="utf-8"
    )

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    repo_tools = RepositoryTools(cfg)
    code_idx = CodeIndex(cfg, repo_tools)
    code_idx.update_file(str(tmp_path), "calculator.py")

    services = make_services(cfg, repo_tools=repo_tools, code_idx=code_idx)

    res = services.code_query(str(tmp_path), "Calculator", limit=5, include_code=True)
    assert res.get("success") is True
    symbols = res.get("symbols", [])
    assert len(symbols) > 0
    calc_sym = [s for s in symbols if s["name"] == "Calculator"][0]
    assert "code" in calc_sym
    assert "class Calculator" in calc_sym["code"]
    assert "def add" in calc_sym["code"]


def test_repo_investigate_cascade(tmp_path: Path):
    src_file = tmp_path / "service.py"
    src_file.write_text(
        "class OrderService:\n    def process_order(self, order_id):\n        return True\n",
        encoding="utf-8"
    )
    test_file = tmp_path / "test_service.py"
    test_file.write_text(
        "from service import OrderService\ndef test_process():\n    assert OrderService().process_order(1)\n",
        encoding="utf-8"
    )

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    repo_tools = RepositoryTools(cfg)
    code_idx = CodeIndex(cfg, repo_tools)
    code_idx.update_file(str(tmp_path), "service.py")
    code_idx.update_file(str(tmp_path), "test_service.py")

    services = make_services(cfg, repo_tools=repo_tools, code_idx=code_idx)

    inv = services.repo_investigate(str(tmp_path), "OrderService", include_code=True)
    assert inv.get("success") is True
    assert inv.get("primary_symbol") == "OrderService"
    assert len(inv.get("symbols", [])) > 0
    assert "code" in inv["symbols"][0]
    assert "class OrderService" in inv["symbols"][0]["code"]
    assert inv["cascade_layers"] == ["code_index", "tests"]


def test_repo_investigate_degrades_on_expected_index_storage_failures(tmp_path: Path, caplog) -> None:
    class FailingCodeIndex:
        @staticmethod
        def find_referencing_symbols(*_args, **_kwargs):
            raise sqlite3.OperationalError("private database path")

    services = make_services(
        {"server": {"state_dir": str(tmp_path / "state")}}, code_idx=FailingCodeIndex()
    )
    services.code_query = lambda *_args, **_kwargs: {
        "success": True,
        "symbols": [{"name": "Target", "file": "src/target.py"}],
    }
    services.repo_search = lambda *_args, **_kwargs: {"success": True, "results": []}
    services.affected_tests = lambda *_args, **_kwargs: (_ for _ in ()).throw(
        sqlite3.OperationalError("private test index path")
    )

    with caplog.at_level("DEBUG", logger="local_ai_hub.services"):
        result = services.repo_investigate("/repo", "Target")

    assert result["callers"] == []
    assert result["related_tests"] == []
    messages = [record.getMessage() for record in caplog.records]
    assert any("Repository investigation references skipped (OperationalError)" in message for message in messages)
    assert any("Related test lookup skipped (OperationalError)" in message for message in messages)
    assert all("private" not in message and "/repo" not in message for message in messages)


def test_repo_investigate_propagates_unexpected_reference_errors(tmp_path: Path) -> None:
    class BrokenCodeIndex:
        @staticmethod
        def find_referencing_symbols(*_args, **_kwargs):
            raise RuntimeError("unexpected reference-index programming failure")

    services = make_services(
        {"server": {"state_dir": str(tmp_path / "state")}}, code_idx=BrokenCodeIndex()
    )
    services.code_query = lambda *_args, **_kwargs: {
        "success": True,
        "symbols": [{"name": "Target", "file": "src/target.py"}],
    }
    services.repo_search = lambda *_args, **_kwargs: {"success": True, "results": []}

    with pytest.raises(RuntimeError, match="unexpected reference-index programming failure"):
        services.repo_investigate("/repo", "Target")


def test_changed_intelligence_refresh_logs_expected_os_errors_without_paths(
    tmp_path: Path, caplog
) -> None:
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)

    def fail_cache_state(_root: str) -> dict:
        raise PermissionError(f"private repository path: {tmp_path}")

    services._repo_cache_state = fail_cache_state

    with caplog.at_level("DEBUG", logger="local_ai_hub.services"):
        result = services._refresh_changed_intelligence(str(tmp_path))

    assert result is False
    messages = [record.getMessage() for record in caplog.records]
    assert any("Changed-file intelligence refresh skipped (PermissionError)" in message for message in messages)
    assert all(str(tmp_path) not in message for message in messages)


def test_changed_intelligence_refresh_propagates_unexpected_errors(tmp_path: Path) -> None:
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)

    def fail_cache_state(_root: str) -> dict:
        raise RuntimeError("unexpected refresh programming failure")

    services._repo_cache_state = fail_cache_state

    with pytest.raises(RuntimeError, match="unexpected refresh programming failure"):
        services._refresh_changed_intelligence(str(tmp_path))


def test_patch_and_verify_clean_success(tmp_path: Path, monkeypatch):
    # Setup git repo
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), capture_output=True, check=True)

    target_file = tmp_path / "app.py"
    target_file.write_text("def hello():\n    return 'old'\n", encoding="utf-8")
    test_file = tmp_path / "test_app.py"
    test_file.write_text("from app import hello\ndef test_hello():\n    assert hello() == 'new'\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, check=True)

    diff = """--- a/app.py
+++ b/app.py
@@ -1,2 +1,2 @@
 def hello():
-    return 'old'
+    return 'new'
"""

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    broker = CommandBroker(cfg)
    _register_test_worktree(broker, tmp_path, "task-clean", monkeypatch)

    res = broker.patch_and_verify(
        patch=diff,
        cwd=str(tmp_path),

        command="python -m pytest test_app.py -q",
        task_id="task-clean",
        criterion="test_hello passes",
    )

    assert res["success"] is True
    assert res["applied"] is True
    assert res["tests_passed"] is True
    assert target_file.read_text(encoding="utf-8") == "def hello():\n    return 'new'\n"


def test_patch_and_verify_syntax_error_rollback(tmp_path: Path, monkeypatch):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), capture_output=True, check=True)

    target_file = tmp_path / "main.py"
    initial_content = "def valid():\n    return 42\n"
    target_file.write_text(initial_content, encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, check=True)

    bad_syntax_diff = """--- a/main.py
+++ b/main.py
@@ -1,2 +1,2 @@
 def valid():
-    return 42
+    return def broken syntax!!!
"""

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    broker = CommandBroker(cfg)
    _register_test_worktree(broker, tmp_path, "task-syntax", monkeypatch)

    res = broker.patch_and_verify(
        patch=bad_syntax_diff,
        cwd=str(tmp_path),

        task_id="task-syntax",
        auto_rollback=True,
    )

    assert res["success"] is False
    assert res["applied"] is False
    assert res["rolled_back"] is True
    assert "Syntax error" in res["error"]
    # Verify file was rolled back
    assert target_file.read_text(encoding="utf-8") == initial_content


def test_patch_and_verify_test_failure_rollback(tmp_path: Path, monkeypatch):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), capture_output=True, check=True)

    app_file = tmp_path / "calc.py"
    initial_code = "def subtract(a, b):\n    return a - b\n"
    app_file.write_text(initial_code, encoding="utf-8")
    test_file = tmp_path / "test_calc.py"
    test_file.write_text("from calc import subtract\ndef test_sub():\n    assert subtract(5, 2) == 3\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, check=True)

    # Patch breaks the logic
    bad_logic_diff = """--- a/calc.py
+++ b/calc.py
@@ -1,2 +1,2 @@
 def subtract(a, b):
-    return a - b
+    return a + b
"""

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    broker = CommandBroker(cfg)
    _register_test_worktree(broker, tmp_path, "task-failure", monkeypatch)

    res = broker.patch_and_verify(
        patch=bad_logic_diff,
        cwd=str(tmp_path),

        task_id="task-failure",
        command="python -m pytest test_calc.py -q",
        auto_rollback=True,
    )

    assert res["success"] is False
    assert res["applied"] is False
    assert res["rolled_back"] is True, {
        key: res.get(key) for key in (
            "error", "rollback_error", "failure_kind", "transaction_status",
            "outcome_unknown", "rollback_paths",
        )
    }
    assert "Validation command failed" in res["error"]
    # Verify clean rollback
    assert app_file.read_text(encoding="utf-8") == initial_code


def test_task_scaffold(tmp_path: Path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)
    services._generate = MagicMock(return_value={
        "success": True,
        "text": "```python\nclass UserDTO:\n    def __init__(self, username: str):\n        self.username = username\n```",
        "model": "qwen2.5-coder:7b",
        "tokens": 42,
    })
    res = services.task_scaffold(
        {"prompt": "Create a UserDTO with username", "language": "python"}
    )

    assert res["success"] is True
    assert "class UserDTO:" in res["code"]
    assert "```" not in res["code"]
    assert res["language"] == "python"
    assert res["validated"] is True
    assert res["validation"] == {"kind": "syntax", "language": "python", "passed": True}


@pytest.mark.parametrize(
    ("framework", "required", "incomplete_marker"),
    [
        ("pytest", "@pytest.mark.skip", "TODO"),
        ("nunit", "[Test, Ignore(", "Replace scaffold"),
        ("jest", "it.skip(", "TODO"),
        ("other", "NotImplementedError(", "Replace scaffold"),
    ],
)
def test_generate_tests_template_scaffold_is_explicitly_incomplete(
    tmp_path: Path, framework: str, required: str, incomplete_marker: str,
):
    services = make_services({"server": {"state_dir": str(tmp_path / "state")}})

    result = services.generate_tests(
        {"symbol": "calculate_total", "framework": framework, "template_only": True},
    )

    assert result["success"] is True
    assert result["method"] == "template-scaffold"
    assert result["complete"] is False
    assert result["requires_review"] is True
    assert required in result["test_code"]
    assert incomplete_marker in result["test_code"]


def test_generate_tests_template_jest_scaffold_escapes_symbol(tmp_path: Path):
    services = make_services({"server": {"state_dir": str(tmp_path / "state")}})
    symbol = "name'); process.exit(1); //"

    result = services.generate_tests(
        {"symbol": symbol, "framework": "jest", "template_only": True},
    )

    assert "name____process_exit_1_____" in result["test_code"]
    assert "process.exit(1)" not in result["test_code"]
    assert symbol not in result["test_code"]
    assert "describe('name____process_exit_1_____'," in result["test_code"]


def test_generate_tests_uses_current_cited_project_business_logic(tmp_path: Path):
    services = make_services({"server": {"state_dir": str(tmp_path / "state")}})
    services.repo_tools.search_terms = lambda _query: ["invoice", "payment"]
    services.preprocessor = SimpleNamespace(search_project_business_logic=lambda root, query, limit: {
        "status": "available", "truncated": False, "matches": [{"path": "billing.py", "business_logic": {
            "epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": {
                "path": "billing.py", "content_digest": "d" * 64, "start_line": 8, "end_line": 9,
            }}],
            "rules": [{"title": "Payment gate", "statement": "Invoices require settled payment.",
                       "evidence_ids": ["e1"]}],
            "processes": [], "entities": [], "relationships": [],
        }}],
    })
    services._generate = MagicMock(return_value={
        "success": True,
        "text": "```python\ndef test_invoice_requires_payment():\n    assert True\n```",
        "model": "qwen2.5-coder:7b",
        "tokens": 42,
    })

    result = services.generate_tests({
        "root": str(tmp_path), "path": "billing.py", "symbol": "create_invoice",
        "code": "def create_invoice(payment):\n    return payment.settled\n",
    })

    prompt = services._generate.call_args.args[1]
    assert "Invoices require settled payment." in prompt
    assert "billing.py:8-9" in prompt
    assert "unverified AI draft" in prompt
    assert result["business_logic_context"]["included_count"] == 1


def test_generate_tests_for_diff_uses_current_cited_project_business_logic(tmp_path: Path):
    services = make_services({"server": {"state_dir": str(tmp_path / "state")}})
    services.repo_tools.search_terms = lambda _query: ["invoice", "payment"]
    searched = []

    def search_business_logic(root, query, limit):
        searched.append((root, query, limit))
        return {"status": "available", "truncated": False, "matches": [{"path": "billing.py", "business_logic": {
            "epistemic_class": "llm_draft", "evidence": [{"id": "e1", "source": {
                "path": "billing.py", "content_digest": "d" * 64, "start_line": 8, "end_line": 9,
            }}],
            "rules": [{"title": "Payment gate", "statement": "Invoices require settled payment.",
                       "evidence_ids": ["e1"]}],
            "processes": [], "entities": [], "relationships": [],
        }}]}

    services.preprocessor = SimpleNamespace(search_project_business_logic=search_business_logic)
    services._generate = MagicMock(return_value={
        "success": True,
        "text": "```python\ndef test_invoice_requires_payment():\n    assert True\n```",
        "model": "qwen2.5-coder:7b",
        "tokens": 42,
    })

    result = services.generate_tests_for_diff(
        str(tmp_path), diff="+def create_invoice(payment): return payment.settled\n", path="billing.py",
    )

    prompt = services._generate.call_args.args[1]
    assert searched == [(str(tmp_path), "invoice payment", 4)]
    assert "Invoices require settled payment." in prompt
    assert "billing.py:8-9" in prompt
    assert "unverified AI draft" in prompt
    assert result["business_logic_context"]["included_count"] == 1


def test_treesitter_go_and_rust():
    if not is_treesitter_available("go") or not is_treesitter_available("rust"):
        pytest.skip("tree-sitter go or rust grammar not installed")

    # Go AST test
    go_src = """
package main

import "fmt"

type Service struct {
    Port int
}

func (s *Service) Start() {
    fmt.Println("Starting...")
}

func Helper() {
    println("help")
}
"""
    syms_go, refs_go, edges_go = parse_treesitter(go_src, "go")
    go_names = {s["name"]: s for s in syms_go}
    assert "Service" in go_names
    assert go_names["Service"]["kind"] == "struct"
    assert "Start" in go_names
    assert go_names["Start"]["kind"] == "method"
    assert "Helper" in go_names
    assert go_names["Helper"]["kind"] == "function"
    assert any(e["dst"] == "fmt" for e in edges_go)

    # Rust AST test
    rs_src = """
struct Engine {
    power: u32,
}

trait Driver {
    fn drive(&self);
}

impl Driver for Engine {
    fn drive(&self) {
        println!("driving");
    }
}
"""
    syms_rs, refs_rs, edges_rs = parse_treesitter(rs_src, "rust")
    rs_names = {s["name"]: s for s in syms_rs}
    assert "Engine" in rs_names
    assert rs_names["Engine"]["kind"] == "struct"
    assert "Driver" in rs_names
    assert rs_names["Driver"]["kind"] == "trait"
    assert "drive" in rs_names
    assert rs_names["drive"]["kind"] == "method"
    assert any(e["src"] == "Engine" and e["dst"] == "Driver" and e["kind"] == "implements" for e in edges_rs)


def test_repo_diagnose_python_traceback(tmp_path: Path):
    app_file = tmp_path / "calc.py"
    app_file.write_text(
        "def divide(a, b):\n    return a / b\n\ndef run():\n    return divide(10, 0)\n",
        encoding="utf-8"
    )

    tb = f"""
Traceback (most recent call last):
  File "{app_file.as_posix()}", line 5, in run
    return divide(10, 0)
  File "{app_file.as_posix()}", line 2, in divide
    return a / b
ZeroDivisionError: division by zero
"""

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)
    diag = services.repo_diagnose(str(tmp_path), tb)

    assert diag["success"] is True
    assert diag["error_type"] == "ZeroDivisionError"
    assert "division by zero" in diag["error_message"]
    assert diag["frames_count"] == 2
    assert diag["project_frames_count"] == 2
    root_cause = diag["root_cause"]
    assert root_cause is not None
    assert root_cause["line"] == 2
    assert "a / b" in root_cause["snippet"]


def test_repo_diagnose_javascript_stacktrace(tmp_path: Path):
    js_file = tmp_path / "index.js"
    js_file.write_text(
        "function boom() {\n    throw new TypeError('bad value');\n}\nboom();\n",
        encoding="utf-8"
    )

    stack = f"""
TypeError: bad value
    at boom ({js_file.as_posix()}:2:11)
    at Object.<anonymous> ({js_file.as_posix()}:4:1)
"""

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)
    diag = services.repo_diagnose(str(tmp_path), stack)

    assert diag["success"] is True
    assert diag["error_type"] == "TypeError"
    assert "bad value" in diag["error_message"]
    assert diag["frames_count"] == 2
    assert diag["root_cause"]["line"] == 4 or diag["root_cause"]["line"] == 2


def test_repo_briefing(tmp_path: Path):
    # Setup git repo
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(tmp_path), capture_output=True, check=True)

    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("print('hello')\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=str(tmp_path), capture_output=True, check=True)

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)
    brief = services.repo_briefing(str(tmp_path))

    assert brief["success"] is True
    assert "Python" in brief["stack"]
    assert "pyproject.toml" in brief["manifests"]
    assert "main.py" in brief["entry_points"]
    assert "pytest" in brief["test_commands"]
    assert "initial commit" in brief["git"]["recent_commits"][0]
    assert "**Stack**: Python" in brief["markdown_card"]


def test_patch_and_verify_auto_affected_tests(tmp_path: Path, monkeypatch):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(tmp_path), capture_output=True, check=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")

    calc_file = tmp_path / "math_lib.py"
    calc_file.write_text("def multiply(a, b):\n    return a * b\n", encoding="utf-8")

    test_file = tmp_path / "test_math_lib.py"
    test_file.write_text("from math_lib import multiply\ndef test_mult():\n    assert multiply(3, 4) == 12\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init math"], cwd=str(tmp_path), capture_output=True, check=True)

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    broker = CommandBroker(cfg)
    _register_test_worktree(broker, tmp_path, "task-auto", monkeypatch)

    # Patch modifying math_lib
    patch = """diff --git a/math_lib.py b/math_lib.py
--- a/math_lib.py
+++ b/math_lib.py
@@ -1,2 +1,2 @@
 def multiply(a, b):
-    return a * b
+    return (a * b)
"""

    res = broker.patch_and_verify(
        patch=patch,
        cwd=str(tmp_path),

        task_id="task-auto",
        command="auto",
    )

    assert res["success"] is True, (res.get("error"), res.get("stderr"))
    assert res["applied"] is True
    assert res["tests_passed"] is True
    assert "test_math_lib.py" in res.get("affected_tests_run", [])[0]


def test_repo_wide_ast_rename_clean_and_rollback(tmp_path: Path):
    file1 = tmp_path / "core.py"
    file1.write_text("class OldEngine:\n    pass\n", encoding="utf-8")
    file2 = tmp_path / "consumer.py"
    file2.write_text("from core import OldEngine\ne = OldEngine()\n", encoding="utf-8")

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    repo_tools = RepositoryTools(cfg)
    det = DeterministicEngine(cfg, repo_tools)

    # Dry run repo-wide rename
    res = det.ast_rename(str(tmp_path), "", "OldEngine", "NewEngine", apply_changes=False)
    assert res["success"] is True
    assert "core.py" in res["affected_files"]
    assert "consumer.py" in res["affected_files"]
    assert res["applied"] is False

    # Apply changes
    res_apply = det.ast_rename(str(tmp_path), "", "OldEngine", "NewEngine", apply_changes=True)
    assert res_apply["success"] is True
    assert res_apply["applied"] is True
    assert "class NewEngine:" in file1.read_text(encoding="utf-8")
    assert "NewEngine()" in file2.read_text(encoding="utf-8")


def test_preflight_linter(tmp_path: Path):
    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    broker = CommandBroker(cfg)

    good_file = tmp_path / "valid.py"
    good_file.write_text("x = 1 + 2\n", encoding="utf-8")

    res_good = broker.preflight(cwd=str(tmp_path), paths=["valid.py"])
    assert res_good["success"] is True
    assert res_good["clean"] is True
    assert res_good["errors_count"] == 0

    bad_file = tmp_path / "syntax_err.py"
    bad_file.write_text("def foo(:\n    pass\n", encoding="utf-8")

    res_bad = broker.preflight(cwd=str(tmp_path), paths=["syntax_err.py"])
    assert res_bad["success"] is True
    assert res_bad["clean"] is False
    assert res_bad["errors_count"] > 0
    assert "syntax_error" in res_bad["errors"][0]["level"]


def test_review_diff_ast_mode(tmp_path: Path):
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "tester@test.com"], cwd=str(tmp_path), capture_output=True, check=True)

    f = tmp_path / "module.py"
    f.write_text("def original():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(tmp_path), capture_output=True, check=True)

    # Modify file
    f.write_text("def original(param):\n    pass\n\ndef added():\n    return 42\n", encoding="utf-8")

    cfg = {"server": {"state_dir": str(tmp_path / "state")}}
    services = make_services(cfg)
    services.deterministic = DeterministicEngine(cfg, services.repo_tools)

    res = services.review_diff({"root": str(tmp_path), "mode": "ast"})
    assert res["success"] is True
    assert res["mode"] == "ast"
    assert "module.py" in res["changed_files"]
    assert "AST Diff Summary" in res["summary"]
    assert res["diff_facts"]["additions"] == 4
    assert res["diff_facts"]["deletions"] == 1
    assert res["diff_facts"]["hunks"] == 1

