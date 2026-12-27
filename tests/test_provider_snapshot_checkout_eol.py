"""Portable provider manifests must bind identical raw Git checkout bytes."""
from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from local_ai_hub.generator import _PROVIDER_RUNTIME_ASSETS
from tools.sync_provider_docs import (
    PROVIDERS, expected_files, main, provider_capability_manifests,
    verify_provider_capability_cache,
)


# New file lives under tests/ in the normal source tree.
ROOT = Path(__file__).resolve().parents[1]


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout


def _portable_inputs(source: Path) -> set[Path]:
    runtime = {
        source / "plugins" / provider / "local-ai-hub" / relative
        for provider, paths in _PROVIDER_RUNTIME_ASSETS.items()
        for relative in paths
    }
    return {
        source / ".gitattributes",
        source / "defaults.toml",
        source / "skills/local-ai-orchestrator/agents/openai.yaml",
        source / "skills/plan-led-work/SKILL.md",
        source / "plugins/gemini/local-ai-hub/GEMINI.md",
        *runtime,
        *expected_files(source),
        *provider_capability_manifests(source),
    }


@pytest.mark.skipif(shutil.which("git") is None, reason="Git checkout conversion unavailable")
@pytest.mark.parametrize("autocrlf", ["true", "false"])
def test_portable_runtime_assets_have_identical_git_checkout_bytes(tmp_path, autocrlf):
    index_source = tmp_path / "source-index"
    index_source.mkdir()
    for path in _portable_inputs(ROOT):
        relative = path.relative_to(ROOT)
        target = index_source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    _git(index_source, "init", "--quiet")
    _git(index_source, "-c", "core.autocrlf=false", "add", "--all")

    exported = tmp_path / ("export-" + autocrlf)
    exported.mkdir()
    _git(index_source, "-c", f"core.autocrlf={autocrlf}", "checkout-index", "--all",
         "--prefix=" + exported.as_posix() + "/")

    # Actual Git conversion, not a hand-written normalization simulation.
    # Every runtime asset bound by a provider marker must retain raw LF bytes.
    for provider, assets in _PROVIDER_RUNTIME_ASSETS.items():
        for asset in assets:
            relative = f"plugins/{provider}/local-ai-hub/{asset}"
            assert _git(index_source, "check-attr", "eol", "--", relative).decode().strip().endswith(": eol: lf")
            assert (exported / relative).read_bytes() == (ROOT / relative).read_bytes(), relative
    assert all(verify_provider_capability_cache(exported, provider) for provider in PROVIDERS)
    assert main(["--check"], root=exported) == 0

    # Installed raw-byte checks must remain strict: equivalent CRLF text is a
    # different asset, not a valid match for a marker generated over LF bytes.
    runtime = exported / "plugins/codex/local-ai-hub/scripts/run_hub.py"
    raw = runtime.read_bytes()
    assert b"\r\n" not in raw and b"\n" in raw
    runtime.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert not verify_provider_capability_cache(exported, "codex")
    assert main(["--check"], root=exported) == 1
