import json
from pathlib import Path

from tools import release_check, verify_release_snapshot


def test_release_status_is_a_named_strict_check(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "pyproject.toml").write_text((root / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8")
    package = tmp_path / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text((root / "src/local_ai_hub/__init__.py").read_text(encoding="utf-8"), encoding="utf-8")
    for name in ("MANIFEST.in", "README.md", "CHANGELOG.md", "SECURITY.md"):
        (tmp_path / name).write_bytes((root / name).read_bytes())
    metadata = json.loads((root / "RELEASE.json").read_text(encoding="utf-8"))
    metadata["status"] = "release-candidate"
    (tmp_path / "RELEASE.json").write_text(json.dumps(metadata), encoding="utf-8")
    strict = release_check.run_checks(tmp_path, strict_tree=True)
    check = next(c for c in strict["checks"] if c["name"] == "release-status")
    assert check == {"name": "release-status", "ok": False, "status": "release-candidate", "strict": True}
    assert "RELEASE.json status must be production-ready" in strict["errors"]
    relaxed = release_check.run_checks(tmp_path)
    assert next(c for c in relaxed["checks"] if c["name"] == "release-status")["ok"] is True


def test_snapshot_reports_all_blocking_stages(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    identities = iter([{"head": "head", "sha256": "before", "file_content_sha256": {}},
                       {"head": "head", "sha256": "after", "file_content_sha256": {}}])
    monkeypatch.setattr(verify_release_snapshot, "candidate_identity", lambda _root, **kwargs: next(identities))
    monkeypatch.setattr(verify_release_snapshot, "_copy_git_visible", lambda _root, _dest: 0)

    def checks(_root, **kwargs):
        if kwargs.get("strict_tree"):
            return {"success": False, "errors": ["release status"],
                    "checks": [{"name": "release-status", "ok": False}]}
        return {"success": False, "errors": ["local file", "unlisted failure"],
                "checks": [{"name": "workspace-hygiene", "ok": False, "violations": ["local file"],
                            "git_visibility": {"status": "complete", "other_count": 1}}]}

    monkeypatch.setattr(verify_release_snapshot, "run_checks", checks)
    result = verify_release_snapshot.verify_snapshot(root, tmp_path)
    assert result["success"] is False
    assert result["source_other_checks_ok"] is False
    blockers = {item["stage"]: item for item in result["blocking_reasons"]}
    assert set(blockers) == {"checkout_identity", "source_hygiene", "source_checks", "strict_snapshot"}
    assert blockers["source_checks"]["errors"] == ["unlisted failure"]
    assert blockers["strict_snapshot"]["failed_checks"] == ["release-status"]
