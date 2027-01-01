import json
import os
import subprocess
from pathlib import Path
from src.local_ai_hub.laya_training_collector import LayaTrainingCollector


def test_retrieval_capture_gate_reports_configuration_without_exposing_roots(tmp_path):
    def collector(enabled, mode, scoped=False):
        return LayaTrainingCollector(
            tmp_path / "laya.jsonl", tmp_path / "dpo.jsonl", tmp_path / "triplet.jsonl",
            enabled=enabled, mode=mode,
            personal_roots=[str(tmp_path)] if scoped else [],
            personal_code_roots=[str(tmp_path / "src")] if scoped else [],
        )

    assert collector(False, "personal").get_stats()["retrieval_capture_gate"] == "disabled"
    assert collector(True, "metadata").get_stats()["retrieval_capture_gate"] == "personal_mode_required"
    assert collector(True, "personal").get_stats()["retrieval_capture_gate"] == "authorized_scope_required"
    (tmp_path / "src").mkdir()
    scoped = collector(True, "personal", True)
    assert scoped.get_stats()["retrieval_capture_gate"] == "store_unavailable"
    scoped._retrieval_store = object()
    stats = scoped.get_stats()
    assert stats["retrieval_capture_gate"] == "scope_configured"
    assert str(tmp_path) not in stats["retrieval_capture_gate"]
    scoped._stop_event.set()
    assert scoped.get_stats()["retrieval_capture_gate"] == "stopped"


def test_personal_capture_roots_require_registry_membership_and_approved_name(tmp_path):
    roots = [tmp_path / ".local-ai-hub", tmp_path / "MutagenApp", tmp_path / "WoodTycoon"]
    for root in roots:
        (root / "src").mkdir(parents=True)
    collector = LayaTrainingCollector(
        tmp_path / "laya.jsonl", tmp_path / "dpo.jsonl", tmp_path / "triplet.jsonl",
        enabled=True, mode="personal",
        personal_roots=[str(root) for root in roots],
        personal_code_roots=[str(root / "src") for root in roots],
    )

    collector.restrict_personal_roots([str(roots[0]), str(roots[1])])

    approved_root = os.path.normcase(str(roots[0].resolve()))
    approved_code_root = os.path.normcase(str((roots[0] / "src").resolve()))
    assert collector.personal_roots == frozenset({approved_root})
    assert collector._personal_code_routes == {approved_root: frozenset({approved_code_root})}
    collector.restrict_personal_roots(())
    assert collector.personal_roots == frozenset()
    assert collector._personal_code_routes == {}


def test_personal_capture_allowlist_matches_explicitly_approved_project_names(tmp_path):
    names = (
        ".local-ai-hub", "local-ai-hub", "Scan2Cad", "DRD-OS", "WoodTycoon",
        "Shpotify", "Home", "Home Dashboard", "Home Crypto", "MutaUI", "Portfolio",
        "Klinika", "Software Inc", "MutagenApp",
    )
    roots = [tmp_path / name for name in names]
    for root in roots:
        (root / "src").mkdir(parents=True)
    collector = LayaTrainingCollector(
        tmp_path / "laya.jsonl", tmp_path / "dpo.jsonl", tmp_path / "triplet.jsonl",
        enabled=True, mode="personal",
        personal_roots=[str(root) for root in roots],
        personal_code_roots=[str(root / "src") for root in roots],
    )

    collector.restrict_personal_roots([str(root) for root in roots])

    assert {Path(root).name.casefold() for root in collector.personal_roots} == {
        ".local-ai-hub", "local-ai-hub", "scan2cad", "drd-os", "woodtycoon",
        "shpotify", "home", "home dashboard", "home crypto",
    }


def test_manual_personal_root_requires_exact_opt_in_and_registry_membership(tmp_path):
    root = tmp_path / "Software Inc"
    (root / "src").mkdir(parents=True)
    collector = LayaTrainingCollector(
        tmp_path / "laya.jsonl", tmp_path / "dpo.jsonl", tmp_path / "triplet.jsonl",
        enabled=True, mode="personal", personal_roots=[str(root)],
        personal_code_roots=[str(root / "src")], manual_personal_roots=[str(root)],
    )

    collector.restrict_personal_roots([str(root)])

    approved_root = os.path.normcase(str(root.resolve()))
    approved_code_root = os.path.normcase(str((root / "src").resolve()))
    assert collector.personal_roots == frozenset({approved_root})
    assert collector._personal_code_routes == {approved_root: frozenset({approved_code_root})}
    collector.restrict_personal_roots(())
    assert collector.personal_roots == frozenset()


def _source_row(root, relative):
    p = root / relative
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("def sample(): return 42", encoding="utf-8")
    info = p.stat()
    return (relative, info.st_mtime_ns, info.st_size)


def test_laya_training_collector(tmp_path):
    rows = (_source_row(tmp_path, "src/a.py"), _source_row(tmp_path, "src/b.py"))
    collector = LayaTrainingCollector(
        tmp_path / "laya.jsonl", tmp_path / "dpo.jsonl", tmp_path / "triplet.jsonl",
        enabled=True, mode="personal", personal_roots=[str(tmp_path)],
        personal_code_roots=[str(tmp_path / "src")],
    )
    try:
        assert collector.record_laya_decision("retrieval_strategy", {}, "private task text", "ast_symbol", root=tmp_path) is None
        assert collector.record_dpo_pair("verification", "private receipt", "a", "b", root=tmp_path) is None
        assert collector.record_retrieval_triplet("unbound", "a", "b", root=tmp_path) is None
        with collector.scoped_code_rows(tmp_path, rows):
            sample = collector.record_retrieval_triplet("shared memory buffer", "def acquire_slot(): pass", "def release_slot(): pass")
            assert sample is None
            assert collector.record_retrieval_triplet("shared memory buffer", "a", "b") is None
        assert collector.flush()
        stats = collector.get_stats()
        assert stats["total_samples"] == stats["retrieval_triplets_collected"] == 0
        assert stats["laya_samples_collected"] == stats["dpo_pairs_collected"] == 0
        assert stats["metadata_observations"] == {"laya": 1, "dpo": 1, "retrieval": 3}
        assert not collector.laya_inbox.exists() and not collector.dpo_inbox.exists()
        assert not collector.triplet_inbox.exists()
    finally:
        collector.close()


def test_v4_e18_private_runtime_sample_stays_outside_git_checkout(tmp_path):
    workspace = Path(__file__).resolve().parents[1]
    fixture = workspace / "tests/fixtures/model_quality_cases.jsonl"
    tracked_fixture = subprocess.run(
        ["git", "-C", str(workspace), "ls-files", "--error-unmatch", "tests/fixtures/model_quality_cases.jsonl"],
        capture_output=True, text=True, timeout=15,
    )
    curated = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines() if line]
    assert tracked_fixture.returncode == 0 and curated
    assert all("expected" in row for row in curated)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", "-b", "main", str(repo)], check=True, timeout=15)
    state_dir = tmp_path / "hub-state"
    inbox = state_dir / "laya_training_inbox.jsonl"
    code_root = repo / "src"
    code_root.mkdir()
    collector = LayaTrainingCollector(mode="personal", personal_roots=[str(repo)], personal_code_roots=[str(code_root)], laya_inbox_path=inbox, enabled=True)
    try:
        sample = collector.record_laya_decision(
            root=str(repo), category="task_planning", state={"private_payload": "customer-ref-8391"},
            question_text="private customer question 8391", expected_choice="clarify",
        )
        assert sample is None
        assert collector.flush(timeout=2.0) is True
    finally:
        collector.close()

    assert not inbox.exists() and not inbox.is_relative_to(repo)
    assert "customer-ref-8391" not in fixture.read_text(encoding="utf-8")
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            check=True, capture_output=True, text=True, timeout=15)
    assert status.stdout.strip() == ""


def test_metadata_capture_never_creates_content_or_hashes(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    state = tmp_path / "missing"
    collector = LayaTrainingCollector(
        state / "laya.jsonl", state / "dpo.jsonl", state / "triplet.jsonl",
        enabled=True, personal_roots=[str(root)],
    )
    try:
        private = "work-customer-identifier-371"
        assert collector.record_laya_decision("model_route", {"private": private}, private, "fast", root=root) is None
        assert collector.record_dpo_pair("receipt", private, private, private, root=root, metadata={"id": private}) is None
        assert collector.record_retrieval_triplet(private, private, private, root=root) is None
        stats = collector.get_stats()
        assert stats["mode"] == "metadata"
        assert stats["metadata_observations"] == {"laya": 1, "dpo": 1, "retrieval": 1}
        assert stats["total_samples"] == stats["authorized_personal_roots_count"] == 0
        assert private not in json.dumps(stats)
        assert not collector._seen_hashes_set and collector._worker_thread is None
        assert collector.flush()
    finally:
        collector.close()
    assert not state.exists()


def test_personal_capture_exact_root_and_nested_scope_do_not_leak(tmp_path):
    personal = tmp_path / "personal"
    other = tmp_path / "work"
    approved = _source_row(personal, "src/approved.py")
    _source_row(other, "src/work.py")
    wrong_rows = [
        _source_row(personal, path) for path in ("docs/disguised.py", "src/config.py", "src/.env.py", "src/uploads/pasted.py", "src/assets/scene.py", "src/generated/bundle.py", "src/image.png", "src/credentials.py")
    ]
    wrong_rows.append((approved[0], approved[1] + 1, approved[2]))  # stale source
    wrong_rows.append(("src/../src/approved.py", approved[1], approved[2]))
    wrong_rows.append(("src/missing.py", approved[1], approved[2]))
    state = tmp_path / "state"
    collector = LayaTrainingCollector(state / "laya.jsonl", state / "dpo.jsonl", state / "triplet.jsonl",
        enabled=True, mode="personal", personal_roots=[str(personal)], personal_code_roots=[str(personal / "src")])
    try:
        assert not collector.content_allowed(personal)  # root alone is insufficient
        assert not collector.typed_content_allowed(personal)
        assert collector.record_retrieval_triplet("unbound secret", "a", "b", root=personal) is None
        for row in wrong_rows:
            with collector.scoped_code_rows(personal, (approved, row)):
                assert not collector.content_allowed()
                assert collector.record_retrieval_triplet("blocked input", "a", "b") is None
        with collector.scoped_code_rows(personal, (approved,)):
            assert collector.content_allowed(personal) and not collector.content_allowed(other)
            assert collector.record_retrieval_triplet("personal query", "a", "b") is None
            assert collector.record_retrieval_triplet("password=SecretPassword123", "a", "b") is None
            assert collector.record_retrieval_triplet("x", "api_key=PRIVATEKEY", "b") is None
            assert collector.record_retrieval_triplet("private\nnotes", "a", "b") is None
            assert collector.record_dpo_pair("unbound", "DPO secret", "x", "y", root=personal) is None
            with collector.scoped_code_rows(other, (approved,)):
                assert not collector.content_allowed()
                assert collector.record_retrieval_triplet("work secret", "x", "y") is None
            assert collector.content_allowed()
        assert not collector.content_allowed()
        assert collector.record_laya_decision("routing", {}, "work question", "fast", root=personal) is None
        assert collector.flush()
        assert not (state / "laya.jsonl").exists() and not (state / "dpo.jsonl").exists()
        assert not (state / "triplet.jsonl").exists()
    finally:
        collector.close()


def test_whole_root_and_parent_code_prefix_are_not_authorization(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    paths = (str(root), str(tmp_path), str(root / "missing"))
    collector = LayaTrainingCollector(enabled=True, mode="personal", personal_roots=[str(root)], personal_code_roots=list(paths))
    assert not collector.personal_roots and collector._worker_thread is None
    assert collector.get_stats()["authorized_personal_code_roots_count"] == 0
    collector.close()


def test_invalid_capture_scope_config_rejected(tmp_path):
    import pytest
    from local_ai_hub.config import ConfigError, validate_config
    import tomllib
    baseline = tomllib.loads((Path(__file__).resolve().parents[1] / "src/local_ai_hub/defaults.toml").read_text(encoding="utf-8"))
    def validate(capture):
        validate_config({**baseline, "training_capture": capture})
    for bad in ({"enabled": "true"}, {"mode": "unrestricted"}, {"personal_roots": "all"},
                {"personal_roots": ["relative"]}, {"personal_roots": [123]}, {"personal_code_roots": ["relative"]}):
        with pytest.raises(ConfigError, match="training_capture"):
            validate(bad)
    validate({"enabled": True, "mode": "metadata", "personal_roots": []})
    validate({"enabled": True, "mode": "personal", "personal_roots": [str(tmp_path)]})
    collector = LayaTrainingCollector(enabled=True, mode="personal", personal_roots=[str(tmp_path / "absent")])
    assert not collector.personal_roots and not collector.content_allowed(tmp_path)
    assert collector._worker_thread is None
    collector.close()
