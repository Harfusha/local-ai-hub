"""Exercise offline artifact gates against real archives and source drift."""

from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import tarfile
import zipfile

import pytest

from tools import check_package_artifacts, check_provider_assets


ROOT = Path(__file__).resolve().parents[1]

INSTALL_INPUTS = {
    "tools/recover_config.py": b"# recovery fixture\n",
    "tools/hubctl.py": b"# CLI fixture\n",
    "tools/setup.py": b"# setup fixture\n",
    "tools/update_install.py": b"# installer fixture\n",
    "tools/release-runtime-constraints.txt": b"fixture==1.0\n",
    "tools/opencode_local.py": b"# launcher fixture\n",
    "tools/opencode_pipe_client.cjs": b"// bridge fixture\n",
    "tools/opencode_policy.py": b"# policy fixture\n",
    "tools/opencode_goal/package.json": b'{"type":"module"}\n',
    "tools/opencode_goal/index.js": b"// server fixture\n",
    "tools/opencode_goal/core.js": b"// core fixture\n",
    "tools/opencode_goal/transport.js": b"// transport fixture\n",
    "tools/opencode_goal/rpc.js": b"// RPC fixture\n",
    "tools/opencode_goal/tui.js": b"// terminal fixture\n",
}


@pytest.mark.parametrize("separator", [b"/", b"\\", b"\\\\"])
def test_archive_rejects_personal_paths_even_in_extra_members(separator):
    entries = {
        "docs/report.md": separator.join((b"C:", b"Users", b"Adam", b"project")),
        "tests/example.py": b"%USERPROFILE%/project",
        "docs/example.md": separator.join((b"C:", b"Users", b"FixtureUser", b"project")),
    }
    errors = check_package_artifacts._compare_contents(entries, entries.__getitem__, {}, "sdist")
    assert errors == ["sdist: personal profile path in docs/report.md"]


def _package_fixture(root: Path) -> None:
    files = {
        "pyproject.toml": b'[project]\nname="local-ai-hub"\nversion="1.0.0"\n[tool.setuptools]\n',
        "MANIFEST.in": b"include LICENSE\n",
        "requirements-core.txt": b"",
        **INSTALL_INPUTS,
        "LICENSE": b"MIT\n",
        "src/local_ai_hub/__init__.py": b'__version__ = "1.0.0"\n',
        "src/local_ai_hub/defaults.toml": b"[server]\n",
        "src/local_ai_hub/automation_browser.js": b"// fixture\n",
        "src/local_ai_hub/repo_plan/repo-plan.v1.schema.json": b"{}\n",
        "desktop/src/main.rs": b'const FONT: &[u8] = include_bytes!("../assets/font.ttf");\n',
        "desktop/assets/font.ttf": b"fixture-font-bytes",
        "desktop/licenses/font.txt": b"fixture-font-license",
        "plugins/codex/local-ai-hub/plugin.json": b'{"name":"local-ai-hub"}\n',
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def _archives(directory: Path, wheel_files: dict[str, bytes], source_files: dict[str, bytes]) -> None:
    directory.mkdir()
    with zipfile.ZipFile(directory / "local_ai_hub-1.0.0-py3-none-any.whl", "w") as archive:
        for name, content in wheel_files.items():
            archive.writestr(name, content)
    with tarfile.open(directory / "local_ai_hub-1.0.0.tar.gz", "w:gz") as archive:
        for name, content in source_files.items():
            info = tarfile.TarInfo("local_ai_hub-1.0.0/" + name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))


@pytest.mark.parametrize("name", sorted(INSTALL_INPUTS))
@pytest.mark.parametrize("missing", [True, False])
def test_sdist_requires_current_install_inputs(tmp_path, name, missing):
    _package_fixture(tmp_path)
    wheel, source = check_package_artifacts.required_contents(tmp_path)
    if missing:
        source.pop(name)
    else:
        source[name] = b"stale"
    _archives(tmp_path / "dist", wheel, source)
    reason = "missing build input or runtime asset" if missing else "archived bytes differ from source"
    assert check_package_artifacts.violations(tmp_path, tmp_path / "dist") == [
        f"local_ai_hub-1.0.0.tar.gz: {reason}: {name}"
    ]


@pytest.mark.parametrize("defect", [
    None, "retired-wheel", "retired-source", "missing-font", "stale-module",
])
def test_archive_gate_checks_actual_payload_bytes(tmp_path, defect):
    _package_fixture(tmp_path)
    wheel, source = check_package_artifacts.required_contents(tmp_path)
    if defect == "retired-wheel":
        wheel["local_ai_hub/dashboard.py"] = b"stale build cache"
    elif defect == "retired-source":
        source["src/local_ai_hub/ui_static/dashboard.html"] = b"retired UI"
    elif defect == "missing-font":
        source.pop("desktop/assets/font.ttf")
    elif defect == "stale-module":
        wheel["local_ai_hub/__init__.py"] = b'__version__ = "0.9.0"\n'
    _archives(tmp_path / "dist", wheel, source)

    errors = check_package_artifacts.violations(tmp_path, tmp_path / "dist")

    if defect is None:
        assert errors == []
    elif defect.startswith("retired-"):
        assert any("retired frontend payload" in error for error in errors)
    elif defect == "missing-font":
        assert any("missing build input" in error and "font.ttf" in error for error in errors)
    else:
        assert any("archived bytes differ" in error and "__init__.py" in error for error in errors)


def test_provider_gate_is_read_only_and_offline(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Provider source checks must not write, connect or launch a process")

    monkeypatch.setattr("socket.create_connection", forbidden)
    monkeypatch.setattr("subprocess.Popen", forbidden)
    monkeypatch.setattr(Path, "write_text", forbidden)
    monkeypatch.setattr(Path, "write_bytes", forbidden)

    assert check_provider_assets.violations(ROOT) == []


def test_archive_gate_reads_in_archive_order_without_repeated_tar_seeks():
    reads = []
    payloads = {"first": b"1", "middle": b"2", "last": b"3"}

    def read(name):
        reads.append(name)
        return payloads[name]

    expected = dict(reversed(list(payloads.items())))
    assert check_package_artifacts._compare_contents(payloads, read, expected, "archive") == []
    assert reads == list(payloads)


def test_provider_gate_reports_stale_version_extra_file_and_policy_drift(tmp_path):
    for name in ("defaults.toml", "pyproject.toml"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    for name in ("skills", "plugins", "docs"):
        (tmp_path / name).mkdir()
    for name in ("plan-led-work", "local-ai-orchestrator/agents", "token-economizer"):
        shutil.copytree(ROOT / "skills" / name, tmp_path / "skills" / name)
    for name in ("INSTALL_PROMPT.md", "UPDATE_PROMPT.md"):
        shutil.copyfile(ROOT / "docs" / name, tmp_path / "docs" / name)
    for provider, manifest in check_provider_assets.PROVIDER_MANIFESTS.items():
        source = ROOT / "plugins" / provider / "local-ai-hub"
        target = tmp_path / "plugins" / provider / "local-ai-hub"
        shutil.copytree(source / "skills", target / "skills")
        (target / manifest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / manifest, target / manifest)
    bundle = tmp_path / "plugins/codex/local-ai-hub"
    manifest = json.loads((bundle / "plugin.json").read_text(encoding="utf-8"))
    manifest["version"] = "0.0.0"
    (bundle / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    (bundle / "skills/local-ai-orchestrator/references/retired.md").write_text("old reference", encoding="utf-8")
    (bundle / "skills/token-economizer/SKILL.md").write_text("stale guidance", encoding="utf-8")
    (tmp_path / "docs/INSTALL_PROMPT.md").write_text("missing operator references", encoding="utf-8")

    errors = check_provider_assets.violations(tmp_path)

    assert any("release identity differs" in error for error in errors)
    assert any("Unexpected provider skill file" in error for error in errors)
    assert any("Stale provider skill" in error for error in errors)
    prefix = "Stale or ambiguous generated operator references:"
    assert [error for error in errors if error.startswith(prefix)] == [
        f"{prefix} {Path('docs/INSTALL_PROMPT.md')}"
    ]
