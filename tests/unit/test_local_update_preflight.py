"""Focused tests for read-only local wheel inspection."""
import base64
import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from tools import local_update_preflight as preflight


def record_hash(data):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def make_candidate(tmp_path):
    source = tmp_path / "source"
    install = tmp_path / "install"
    site = install / ".venv" / "Lib" / "site-packages"
    package = source / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"new = True\n")
    (source / "pyproject.toml").write_text('[project]\nname="local-ai-hub"\nversion="1.0"\n', encoding="utf-8")
    site.mkdir(parents=True)
    (install / ".venv" / "pyvenv.cfg").write_text("home = test\n", encoding="utf-8")
    (install / ".local-ai-hub-install-ownership.json").write_text(json.dumps({
        "schema_version": 2, "product": "local-ai-hub", "install_id": "test-id",
        "install_root": str(install), "managed_paths": [],
    }), encoding="utf-8")
    dist = "local_ai_hub-1.0.dist-info"
    metadata = b"Name: local-ai-hub\nVersion: 1.0\nRequires-Python: >=3.11\n\n"
    wheel_meta = b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    files = {"local_ai_hub/__init__.py": b"new = True\n", dist + "/METADATA": metadata,
             dist + "/WHEEL": wheel_meta}
    records = io.StringIO(newline="")
    writer = csv.writer(records, lineterminator="\n")
    for name, data in files.items():
        writer.writerow((name, record_hash(data), len(data)))
    writer.writerow((dist + "/RECORD", "", ""))
    files[dist + "/RECORD"] = records.getvalue().encode()
    wheel = tmp_path / "local_ai_hub-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    for name, data in files.items():
        path = site / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # Simulate the older, correctly owned installed package.
    (site / "local_ai_hub" / "__init__.py").write_bytes(b"old = True\n")
    installed_records = (site / dist / "RECORD").read_text(encoding="utf-8")
    installed_records = installed_records.replace(record_hash(files["local_ai_hub/__init__.py"]), record_hash(b"old = True\n"))
    (site / dist / "RECORD").write_text(installed_records, encoding="utf-8", newline="")
    return source, install, site, wheel, hashlib.sha256(wheel.read_bytes()).hexdigest()


@pytest.fixture
def candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(preflight, "_dirty_source", lambda root: [])
    return make_candidate(tmp_path)


def test_valid_candidate_is_read_only(candidate):
    source, install, site, wheel, digest = candidate
    before = (site / "local_ai_hub" / "__init__.py").read_bytes()
    report = preflight.inspect_candidate(*candidate)
    assert report["preflight_ok"] and not report["activation_authorized"]
    assert report["changed_package_sample"] == ["__init__.py"]
    assert (site / "local_ai_hub" / "__init__.py").read_bytes() == before


def test_wrong_digest_and_dirty_source_block(candidate, monkeypatch):
    *paths, _ = candidate
    assert not preflight.inspect_candidate(*paths, "0" * 64)["preflight_ok"]
    monkeypatch.setattr(preflight, "_dirty_source", lambda root: [" M src/local_ai_hub/__init__.py"])
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"] and report["dirty_source_count"] == 1


def test_unowned_installed_change_blocks(candidate):
    site = candidate[2]
    (site / "local_ai_hub" / "__init__.py").write_bytes(b"unexpected\n")
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"] and report["ownership_mismatch_count"] == 1


def test_source_mismatch_blocks(candidate):
    (candidate[0] / "src" / "local_ai_hub" / "__init__.py").write_bytes(b"other\n")
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"] and report["source_mismatch_count"] == 1


def test_archive_traversal_blocks(candidate):
    wheel = candidate[3]
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("local_ai_hub/../escape.py", b"bad")
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    report = preflight.inspect_candidate(*candidate[:4], digest)
    assert not report["preflight_ok"] and "unsafe" in report["blockers"][0]


def test_linked_package_blocks(candidate):
    link = candidate[2] / "local_ai_hub" / "linked.py"
    try:
        link.symlink_to(candidate[0] / "src" / "local_ai_hub" / "__init__.py")
    except OSError:
        pytest.skip("symlink creation unavailable")
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"] and "linked" in report["blockers"][0]


def test_install_root_mismatch_blocks(candidate):
    marker = candidate[1] / ".local-ai-hub-install-ownership.json"
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["install_root"] = str(Path(candidate[0]))
    marker.write_text(json.dumps(data), encoding="utf-8")
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"] and "ownership identity" in report["blockers"][0]


def add_browser_data(candidate):
    source, install, site, wheel, _ = candidate
    declaration = '\n[tool.setuptools.data-files]\nbrowser_bridge = [' + ", ".join(
        json.dumps("browser_bridge/" + name) for name in sorted(preflight.BROWSER_DATA)) + ']\n'
    with (source / "pyproject.toml").open("a", encoding="utf-8") as stream:
        stream.write(declaration)
    (source / "browser_bridge").mkdir()
    (install / ".venv" / "browser_bridge").mkdir()
    with zipfile.ZipFile(wheel) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    dist = "local_ai_hub-1.0.dist-info"
    files.pop(dist + "/RECORD")
    for name in preflight.BROWSER_DATA:
        payload = name.encode()
        (source / "browser_bridge" / name).write_bytes(payload)
        (install / ".venv" / "browser_bridge" / name).write_bytes(payload)
        files["local_ai_hub-1.0.data/data/browser_bridge/" + name] = payload
    def make_record(installed):
        output = io.StringIO(newline="")
        writer = csv.writer(output, lineterminator="\n")
        for path, data in files.items():
            if installed and path == "local_ai_hub/__init__.py":
                data = b"old = True\n"
            if installed and ".data/data/" in path:
                import os
                path = os.path.relpath(install / ".venv" / path.split(".data/data/", 1)[1], site).replace("\\", "/")
            writer.writerow((path, record_hash(data), len(data)))
        writer.writerow((dist + "/RECORD", "", ""))
        return output.getvalue().encode()
    files[dist + "/RECORD"] = make_record(False)
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
    files.pop(dist + "/RECORD")
    (site / dist / "RECORD").write_bytes(make_record(True))
    return source, install, site, wheel, hashlib.sha256(wheel.read_bytes()).hexdigest()


def test_browser_data_requires_source_and_installed_ownership(candidate):
    candidate = add_browser_data(candidate)
    report = preflight.inspect_candidate(*candidate)
    assert report["preflight_ok"] and report["browser_data_count"] == 8
    path = candidate[1] / ".venv" / "browser_bridge" / "README.md"
    path.write_bytes(b"modified")
    report = preflight.inspect_candidate(*candidate)
    assert not report["preflight_ok"]
    assert "ownership:README.md" in report["browser_data_mismatch_sample"]
    assert "installed:README.md" in report["browser_data_mismatch_sample"]


def test_unknown_data_payload_blocks(candidate):
    wheel = candidate[3]
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("local_ai_hub-1.0.data/data/browser_bridge/unknown.js", b"bad")
    report = preflight.inspect_candidate(*candidate[:4], hashlib.sha256(wheel.read_bytes()).hexdigest())
    assert not report["preflight_ok"] and "unsupported wheel payload" in report["blockers"][0]


def make_snapshot_inputs(candidate, tmp_path):
    import shutil

    source = candidate[0]
    (source / "browser_bridge").mkdir()
    workspace = tmp_path / "workspace"
    shutil.copytree(source, workspace)
    name = "src/local_ai_hub/__init__.py"
    manifest = tmp_path / "overlay-manifest.json"
    manifest.write_text(json.dumps({name: hashlib.sha256((source / name).read_bytes()).hexdigest()}), encoding="utf-8")
    return {"workspace": workspace, "overlay_manifest": manifest,
            "overlay_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest()}


def test_snapshot_verifies_overlay_and_warns_on_other_changes(candidate, tmp_path, monkeypatch):
    options = make_snapshot_inputs(candidate, tmp_path)
    (options["workspace"] / "src" / "local_ai_hub" / "other.py").write_bytes(b"other\n")
    monkeypatch.setattr(preflight, "_dirty_source", lambda root: [" M src/local_ai_hub/other.py"])
    report = preflight.inspect_candidate(*candidate, **options)
    assert report["preflight_ok"] and report["mode"] == "snapshot"
    assert not report["activation_authorized"] and not report["source_replacement_authorized"]
    assert report["verified_overlay_count"] == 1
    assert report["non_overlay_difference_sample"] == ["src/local_ai_hub/other.py"]
    assert len(report["warnings"]) == 2
    assert not preflight.inspect_candidate(*candidate)["preflight_ok"]


def test_snapshot_rejects_changed_overlay_and_bad_pin(candidate, tmp_path):
    options = make_snapshot_inputs(candidate, tmp_path)
    assert not preflight.inspect_candidate(*candidate, **dict(options, overlay_sha256="0" * 64))["preflight_ok"]
    (options["workspace"] / "src" / "local_ai_hub" / "__init__.py").write_bytes(b"changed\n")
    report = preflight.inspect_candidate(*candidate, **options)
    assert not report["preflight_ok"] and "overlay does not match" in report["blockers"][0]


def test_snapshot_rejects_traversal_and_partial_options(candidate, tmp_path):
    options = make_snapshot_inputs(candidate, tmp_path)
    manifest = options["overlay_manifest"]
    manifest.write_text(json.dumps({"../escape": "0" * 64}), encoding="utf-8")
    options["overlay_sha256"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    report = preflight.inspect_candidate(*candidate, **options)
    assert not report["preflight_ok"] and "unsafe" in report["blockers"][0]
    assert not preflight.inspect_candidate(*candidate, workspace=options["workspace"])["preflight_ok"]
