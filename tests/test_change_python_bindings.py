import hashlib

import pytest

from local_ai_hub.change_python_bindings import annotate_python_import_evidence


def candidate(source="policy.py", consumer="consumer.py", line=4, symbol="refund"):
    return {"source_path": source, "consumer_path": consumer, "line": line, "symbol": symbol,
            "kind": "call", "reason": "reference_name_match"}


def test_direct_import_binds_current_source_line(tmp_path):
    data = b"from policy import refund\n\ndef use():\n    return refund(5)\n"
    (tmp_path / "consumer.py").write_bytes(data)
    row = candidate()
    annotate_python_import_evidence(str(tmp_path), [row])
    assert row["binding_evidence"] == {
        "status": "static_import_match", "import_line": 1, "local_name": "refund",
        "consumer_sha256": hashlib.sha256(data).hexdigest(), "reference_kind": "name_load",
        "reference_lines": [4], "reference_lines_truncated": False,
        "runtime_binding_proven": False,
    }


def test_relative_import_alias_and_deleted_provider(tmp_path):
    package = tmp_path / "src" / "billing"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    (package / "consumer.py").write_bytes(b"from .policy import refund as reimburse\n\ndef use():\n    return reimburse(5)\n")
    row = candidate("src/billing/policy.py", "src/billing/consumer.py")
    annotate_python_import_evidence(str(tmp_path), [row])
    assert row["binding_evidence"]["local_name"] == "reimburse"
    assert row["binding_evidence"]["reference_kind"] == "name_load"
    assert row["binding_evidence"]["reference_lines"] == [4]


@pytest.mark.parametrize("data,line", [
    (b"from other import refund\n\ndef use():\n    return refund(5)\n", 4),
    (b"from policy import refund\n\ndef use(refund):\n    return refund(5)\n", 4),
    (b"from policy import refund\nrefund = other\ndef use():\n    return refund(5)\n", 4),
    (b"from policy import refund\nfrom other import refund\ndef use():\n    return refund(5)\n", 4),
    (b"from policy import refund as r, other as r\ndef use():\n    return r(5)\n", 3),
    (b"from policy import refund\n\ndef use():\n    return other(5)\n", 4),
    (b"from policy import refund\n\ndef use():\n    return refund(5)\n", 9),
    (b"invalid python (", 1),
])
def test_ambiguous_shadowed_or_stale_references_stay_candidates(tmp_path, data, line):
    (tmp_path / "consumer.py").write_bytes(data)
    row = candidate(line=line)
    annotate_python_import_evidence(str(tmp_path), [row])
    assert "binding_evidence" not in row


def test_competing_source_roots_and_escape_are_not_bound(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "policy.py").write_bytes(b"")
    (tmp_path / "src" / "policy.py").write_bytes(b"")
    (tmp_path / "consumer.py").write_bytes(b"from policy import refund\n\ndef use():\n    return refund(5)\n")
    rows = [candidate(), candidate("../policy.py"), candidate(consumer="../consumer.py")]
    annotate_python_import_evidence(str(tmp_path), rows)
    assert all("binding_evidence" not in row for row in rows)


def test_import_declaration_evidence_and_size_limit(tmp_path):
    (tmp_path / "consumer.py").write_bytes(b"from policy import refund\n")
    row = candidate(line=1)
    annotate_python_import_evidence(str(tmp_path), [row])
    assert row["binding_evidence"]["reference_kind"] == "import"
    (tmp_path / "consumer.py").write_bytes(b"from policy import refund\n#" + b"x" * (256 * 1024))
    row = candidate(line=1)
    annotate_python_import_evidence(str(tmp_path), [row])
    assert "binding_evidence" not in row


def test_rechecking_clears_stale_binding_evidence(tmp_path):
    consumer = tmp_path / "consumer.py"
    consumer.write_bytes(b"from policy import refund\n")
    row = candidate(line=1)
    annotate_python_import_evidence(str(tmp_path), [row])
    assert "binding_evidence" in row
    consumer.write_bytes(b"from other import refund\n")
    annotate_python_import_evidence(str(tmp_path), [row])
    assert "binding_evidence" not in row


def test_reference_lines_are_bounded(tmp_path):
    (tmp_path / "consumer.py").write_bytes(b"from policy import refund\n" + b"refund()\n" * 12)
    row = candidate(line=2)
    annotate_python_import_evidence(str(tmp_path), [row])
    assert row["binding_evidence"]["reference_lines"] == list(range(2, 10))
    assert row["binding_evidence"]["reference_lines_truncated"] is True


def test_real_index_consumer_gets_source_bound_import_evidence(tmp_path):
    from local_ai_hub.change_semantics import summarize_python_sources
    from local_ai_hub.change_task_context import _removed_symbol_references
    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "project"
    root.mkdir()
    consumer = b"from policy import refund\n\ndef use():\n    return refund(5)\n"
    (root / "consumer.py").write_bytes(consumer)
    (root / "policy.py").write_bytes(b"# retired\n")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "consumer.py")["success"] is True
    semantic = summarize_python_sources(b"def refund(x):\n    return x\n", b"# retired\n", key="binding-index-test")
    plan = {"clusters": [{"changes": [{"path": "policy.py", "atoms": [{"semantic": semantic}]}]}]}
    rows = _removed_symbol_references(index, plan, str(root), ["policy.py"])["candidates"]
    evidence = next(row["binding_evidence"] for row in rows if row["line"] == 4)
    assert evidence["consumer_sha256"] == hashlib.sha256(consumer).hexdigest()
    assert evidence["runtime_binding_proven"] is False
