"""Portable source setup uses committed provenance and one final publication."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from local_ai_hub import generated_assets
from tools import setup
from tools.verify_agent_handshake import verified_plugin_generation

PROVIDER = "plugins/cursor/local-ai-hub"
SKILL = PROVIDER + "/skills/local-ai-orchestrator/SKILL.md"
MARKER = PROVIDER + "/capability-generation.json"
COPY = PROVIDER + "/skills/plan-led-work/SKILL.md"
RUNTIME = PROVIDER + "/.cursor-plugin/plugin.json"
ROOT = Path(__file__).resolve().parents[1]


def _write(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          capture_output=True, timeout=15)


def _commit(root):
    _git(root, "add", "-f", "--all")
    _git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "-m", "Synthetic source snapshot")


def _init(root):
    if shutil.which("git") is None:
        pytest.skip("fixture requires Git")
    _git(root, "init", "--initial-branch=master")
    _git(root, "config", "core.autocrlf", "false")


def _marker(files):
    basis = {
        "schema_version": 1, "generator_contract": 2, "capability_generation": "fixture",
        "files": {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()},
    }
    digest = hashlib.sha256(json.dumps(basis, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode()).hexdigest()
    return (json.dumps({**basis, "content_id": digest}, sort_keys=True, separators=(",", ":")) + "\n").encode()


def _proof_fixture(root, marker_kind="valid"):
    _init(root)
    _write(root, SKILL, b"old generated\n")
    _write(root, COPY, b"old static copy\n")
    _write(root, RUNTIME, b'{"name":"local-ai-hub"}\n')
    token = b"old token\n"
    _write(root, "skills/token-economizer/SKILL.md", token)
    _write(root, PROVIDER + "/skills/token-economizer/SKILL.md", token)
    files = {
        "skills/local-ai-orchestrator/SKILL.md": b"old generated\n",
        "skills/plan-led-work/SKILL.md": b"old static copy\n",
        "skills/token-economizer/SKILL.md": token,
        ".cursor-plugin/plugin.json": b'{"name":"local-ai-hub"}\n',
    }
    marker = _marker(files)
    if marker_kind == "wrong_digest":
        marker = _marker({**files, "skills/local-ai-orchestrator/SKILL.md": b"other"})
    elif marker_kind == "invalid_id":
        data = json.loads(marker)
        data["content_id"] = "0" * 64
        marker = json.dumps(data).encode()
    elif marker_kind == "duplicate":
        marker = marker.replace(b'"schema_version":1', b'"schema_version":1,"schema_version":1')
    elif marker_kind == "unsafe_path":
        marker = _marker({**files, "../foreign": b"anything"})
    _write(root, MARKER, marker)
    _commit(root)
    shared = {
        "local-ai-orchestrator/SKILL.md": b"new generated\n",
        "plan-led-work/SKILL.md": b"new static copy\n",
        "token-economizer/SKILL.md": b"new token\n",
    }
    baseline = {PROVIDER + "/skills/" + name: raw for name, raw in shared.items()}
    baseline["skills/token-economizer/SKILL.md"] = shared["token-economizer/SKILL.md"]
    # A marker that also lists a runtime asset does not grant generated-skill authority to it.
    baseline[RUNTIME] = b"new runtime"
    return shared, baseline


def test_committed_marker_proves_only_exact_clean_known_source_preimages(tmp_path):
    shared, baseline = _proof_fixture(tmp_path)
    admitted = setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)
    assert admitted == {
        SKILL: b"old generated\n", COPY: b"old static copy\n",
        "skills/token-economizer/SKILL.md": b"old token\n",
        PROVIDER + "/skills/token-economizer/SKILL.md": b"old token\n",
    }
    _write(tmp_path, SKILL, b"operator edit\n")
    _git(tmp_path, "add", SKILL)
    assert SKILL not in setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)
    _write(tmp_path, SKILL, baseline[SKILL])
    assert SKILL not in setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)
    _write(tmp_path, MARKER, b"operator marker")
    assert not setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)


@pytest.mark.parametrize("kind", ["wrong_digest", "invalid_id", "duplicate", "unsafe_path"])
def test_invalid_committed_marker_cannot_adopt_edited_source(tmp_path, kind):
    shared, baseline = _proof_fixture(tmp_path, kind)
    assert SKILL not in setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)


def test_linked_source_skill_is_never_an_admitted_preimage(tmp_path):
    shared, baseline = _proof_fixture(tmp_path)
    skill = tmp_path / SKILL
    other = tmp_path / "synthetic-other.md"
    other.write_bytes(skill.read_bytes())
    skill.unlink()
    try:
        skill.symlink_to(other)
    except OSError:
        pytest.skip("symlink unavailable on this fixture platform")
    assert SKILL not in setup._committed_generated_skill_preimages(tmp_path, "git", shared, baseline)


def test_source_supplemental_updates_are_not_owned_and_rollback_on_failure(tmp_path, monkeypatch):
    prior_copy = b"old source copy"
    prior_runtime = b'{"name":"local-ai-hub","version":"1"}'
    _write(tmp_path, COPY, prior_copy)
    _write(tmp_path, RUNTIME, prior_runtime)
    updates = {
        COPY: (prior_copy, b"new source copy"),
        RUNTIME: (prior_runtime, b'{"name":"local-ai-hub","version":"2"}'),
    }
    assets = {MARKER: b'{"final":true}', "generated/agent-policy.md": b"new policy"}
    replace = generated_assets._replace_bytes
    def fail_marker(path, content):
        if path == tmp_path / MARKER:
            raise OSError("fixture marker write failure")
        return replace(path, content)
    monkeypatch.setattr(generated_assets, "_replace_bytes", fail_marker)
    with pytest.raises(OSError, match="fixture marker"):
        generated_assets.publish_generation(tmp_path, assets, capability_generation="new",
                                           portable_source_updates=updates)
    assert (tmp_path / COPY).read_bytes() == prior_copy
    assert (tmp_path / RUNTIME).read_bytes() == prior_runtime
    assert not (tmp_path / generated_assets.GENERATION_MANIFEST).exists()
    assert not (tmp_path / "generated/agent-policy.md").exists()
    monkeypatch.setattr(generated_assets, "_replace_bytes", replace)
    with pytest.raises(ValueError, match="preimage changed"):
        generated_assets.publish_generation(tmp_path, assets, capability_generation="new",
            portable_source_updates={COPY: (b"stale", b"new")})
    with pytest.raises(ValueError, match="invalid portable source update"):
        generated_assets.publish_generation(tmp_path, assets, capability_generation="new",
            portable_source_updates={SKILL: (None, b"unauthorized")})
    result = generated_assets.publish_generation(tmp_path, assets, capability_generation="new",
                                                 portable_source_updates=updates)
    assert set(result["files"]) == set(assets)
    assert generated_assets.generation_matches(tmp_path, result["generation_id"])
    # No later ordinary installed generation may retire these supplemental files.
    generated_assets.publish_generation(tmp_path, assets, capability_generation="installed")
    assert (tmp_path / COPY).read_bytes() == updates[COPY][1]
    assert (tmp_path / RUNTIME).read_bytes() == updates[RUNTIME][1]


def test_portable_source_setup_publishes_final_markers_once_and_preserves_static_ownership(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix

    source = tmp_path / "source"
    source.mkdir()
    for relative in (
        "defaults.toml", "AGENTS.md", "pyproject.toml",
        "skills/local-ai-orchestrator/agents/openai.yaml", "skills/plan-led-work/SKILL.md",
        "skills/token-economizer/SKILL.md",
    ):
        _write(source, relative, (ROOT / relative).read_bytes())
    shutil.copytree(ROOT / "plugins", source / "plugins")
    _init(source)
    _commit(source)
    # A real committed source version/static source change, with old marked provider copies.
    _write(source, "pyproject.toml", b'[project]\nversion = "99.1.0"\n')
    old_static = (source / "skills/plan-led-work/SKILL.md").read_bytes()
    _write(source, "skills/plan-led-work/SKILL.md", old_static + b"\nFixture static update.\n")
    _commit(source)
    monkeypatch.setattr(setup, "SOURCE_ROOT", source)
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest",
                        lambda _cfg: {"generation_id": "synthetic", "tasks": {}})
    cfg = {"setup": {"install_dir": str(tmp_path / "not-installed")}}
    first = setup._write_current_generated(cfg, source, include_profiled_plugin_assets=False,
                                          source_portable_snapshot=True)
    manifest = generated_assets.read_generation(source)
    assert generated_assets.generation_matches(source, first["generation"][0])
    assert COPY not in manifest["files"] and RUNTIME not in manifest["files"]
    for provider, relative in generated_assets.PORTABLE_PROVIDER_MANIFESTS.items():
        plugin = source / "plugins" / provider / "local-ai-hub"
        marker, detail = verified_plugin_generation(plugin)
        assert marker is not None, detail
        assert json.loads((plugin / relative).read_bytes())["version"] == "99.1.0"
        assert (plugin / "skills/plan-led-work/SKILL.md").read_bytes() == (source / "skills/plan-led-work/SKILL.md").read_bytes()
    second = setup._write_current_generated(cfg, source, include_profiled_plugin_assets=False,
                                           source_portable_snapshot=True)
    assert second["generation"] == first["generation"]
    prior_manifest = (source / generated_assets.GENERATION_MANIFEST).read_bytes()
    _write(source, SKILL, b"operator edited generated skill")
    with pytest.raises(ValueError, match="managed generation conflict"):
        setup._write_current_generated(cfg, source, include_profiled_plugin_assets=False,
                                       source_portable_snapshot=True)
    assert (source / SKILL).read_bytes() == b"operator edited generated skill"
    assert (source / generated_assets.GENERATION_MANIFEST).read_bytes() == prior_manifest
