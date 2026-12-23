"""Local native desktop installation never touches the service."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from tools.install_desktop import install


@pytest.fixture
def files(tmp_path, monkeypatch):
    root = tmp_path / "hub"
    (root / "tools").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for name in ("hubctl.py", "desktop.py"):
        (root / "tools" / name).touch()
    name = "local-ai-hub-desktop.exe" if os.name == "nt" else "local-ai-hub-desktop"
    binary = tmp_path / name
    binary.write_bytes(b"desktop artifact")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    return root, binary


def test_install_verifies_and_places_native_binary(files):
    root, binary = files
    target = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.1")
    assert target == root / "bin" / "desktop" / "8.2.1" / binary.name
    assert target.read_bytes() == binary.read_bytes()
    assert not (root / "bin" / "desktop" / ".unversioned-binary-migration-v1").exists()
    if os.name != "nt":
        assert os.access(target, os.X_OK)


def test_consume_build_preserves_existing_installation_settings(files, monkeypatch):
    from tools import install_desktop

    root, binary = files
    build = root / "desktop" / "target" / "release" / binary.name
    build.parent.mkdir(parents=True)
    binary.replace(build)
    target = root / "bin" / "desktop" / "8.2.1" / binary.name
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old desktop")
    settings = root / "settings.json"
    settings.write_text("unchanged", encoding="utf-8")
    monkeypatch.setattr(install_desktop.tempfile, "mkstemp", lambda **kw: pytest.fail("unexpected copy"))
    digest = hashlib.sha256(build.read_bytes()).hexdigest()

    with pytest.raises(ValueError, match="SHA-256"):
        install(build, root, "0" * 64, version="8.2.1", consume_built_binary=True)
    assert build.is_file() and target.read_bytes() == b"old desktop"
    assert install(build, root, digest, version="8.2.1", consume_built_binary=True) == target
    assert not build.exists() and target.read_bytes() == b"desktop artifact"
    assert settings.read_text(encoding="utf-8") == "unchanged"


def test_managed_desktop_installs_tray_login_item_and_keeps_later_opt_out(files, monkeypatch, tmp_path):
    from tools import desktop_autostart, install_desktop
    from tools.install_ownership import write_install_manifest

    root, binary = files
    write_install_manifest(root)
    monkeypatch.setattr(install_desktop.platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()

    target = install(binary, root, digest, version="8.2.1")

    login_item = tmp_path / "config" / "autostart" / f"{desktop_autostart.NAME}.desktop"
    assert f"Exec={install_desktop._desktop_exec_argument(target)} --tray" in login_item.read_text(encoding="utf-8")
    desktop_autostart.set_autostart(False, target)

    install(binary, root, digest, version="8.2.2")

    assert not login_item.exists()


@pytest.mark.parametrize("foreign_item", [False, True])
def test_managed_windows_desktop_registers_only_its_tray_login_item(files, monkeypatch, foreign_item):
    import subprocess
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace

    from tools import install_desktop
    from tools.install_ownership import write_install_manifest

    root, binary = files
    write_install_manifest(root)
    foreign_command = subprocess.list2cmdline([str(root.parent / "other" / binary.name), "--tray"])
    entries = {"Local AI Hub": foreign_command} if foreign_item else {}

    def query(_key, name):
        if name not in entries:
            raise FileNotFoundError(name)
        return entries[name], 1

    registry = SimpleNamespace(
        HKEY_CURRENT_USER=1, KEY_QUERY_VALUE=1, KEY_SET_VALUE=2, REG_SZ=1,
        OpenKey=lambda *_args: nullcontext(None),
        CreateKeyEx=lambda *_args: nullcontext(None),
        QueryValueEx=query,
        SetValueEx=lambda _key, name, _reserved, _kind, value: entries.__setitem__(name, value),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(install_desktop.platform, "system", lambda: "Windows")
    monkeypatch.setattr(install_desktop, "_checked_windows_shortcut", lambda *_args: None)
    monkeypatch.setattr(install_desktop, "_install_platform_launcher", lambda *_args: None)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()

    if foreign_item:
        with pytest.raises(ValueError, match="unrelated startup command"):
            install(binary, root, digest, version="8.2.1")
        assert entries == {"Local AI Hub": foreign_command}
        return

    install(binary, root, digest, version="8.2.1")
    target = install(binary, root, digest, version="8.2.2")

    assert entries == {"Local AI Hub": subprocess.list2cmdline([str(target), "--tray"])}


@pytest.mark.skipif(os.name != "nt", reason="Windows Start Menu integration")
def test_windows_install_creates_and_updates_owned_start_menu_shortcut(files):
    from tools.install_desktop import read_windows_shortcut_target, remove_platform_launcher

    root, binary = files
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    old = install(binary, root, digest, version="8.2.1")
    shortcut = (
        Path(os.environ["APPDATA"])
        / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Local AI Hub.lnk"
    )
    assert read_windows_shortcut_target(shortcut) == old.resolve()

    binary.write_bytes(b"new desktop artifact")
    new = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.2")
    assert read_windows_shortcut_target(shortcut) == new.resolve()
    new.unlink()
    remove_platform_launcher(root)
    assert not shortcut.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows Start Menu integration")
def test_windows_shortcut_conflict_preserves_installed_binary(files):
    root, binary = files
    old_payload = binary.read_bytes()
    digest = hashlib.sha256(old_payload).hexdigest()
    installed = install(binary, root, digest, version="8.2.1", install_launcher=False)
    other_root = root.with_name("other-installation")
    (other_root / "tools").mkdir(parents=True)
    for name in ("hubctl.py", "desktop.py"):
        (other_root / "tools" / name).touch()
    other_binary = install(binary, other_root, digest, version="8.2.1")
    shortcut = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Local AI Hub.lnk"
    original_shortcut = shortcut.read_bytes()

    replacement = b"new desktop artifact"
    binary.write_bytes(replacement)
    with pytest.raises(ValueError, match="unrelated Windows shortcut"):
        install(binary, root, hashlib.sha256(replacement).hexdigest(), version="8.2.1")

    assert installed.read_bytes() == other_binary.read_bytes() == old_payload
    assert shortcut.read_bytes() == original_shortcut


def test_linux_launcher_content_quotes_paths_and_marks_ownership(tmp_path):
    from tools.install_desktop import linux_launcher_content

    root = tmp_path / "Hub Install"
    target = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    target.parent.mkdir(parents=True)
    root.mkdir(exist_ok=True)
    target.write_bytes(b"desktop")
    content = linux_launcher_content(target, root)
    escaped_target = str(target).replace("\\", "\\\\").replace(" ", "\\s")
    escaped_root = str(root).replace("\\", "\\\\").replace(" ", "\\s")

    assert "X-LocalAIHub-Managed=true" in content
    assert f'Exec="{escaped_target}"' in content
    assert f"Path={escaped_root}" in content
    assert "Terminal=false" in content


def test_linux_launcher_rejects_binary_outside_install_root(files, tmp_path):
    from tools.install_desktop import _install_linux_launcher

    root, _ = files
    outside = tmp_path / "outside" / "local-ai-hub-desktop"
    outside.parent.mkdir()
    outside.write_bytes(b"desktop")
    with pytest.raises(ValueError, match="outside the installation"):
        _install_linux_launcher(root, outside)


def test_linux_launcher_tracks_installed_version_atomically(files):
    from tools.install_desktop import _install_linux_launcher, linux_launcher_content

    root, binary = files
    old = root / "bin" / "desktop" / "8.2.1" / binary.name
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    launcher = _install_linux_launcher(root, old)
    assert launcher.read_text(encoding="utf-8") == linux_launcher_content(old, root)

    new = root / "bin" / "desktop" / "8.2.2" / binary.name
    new.parent.mkdir(parents=True)
    new.write_bytes(b"new")
    assert _install_linux_launcher(root, new) == launcher
    assert launcher.read_text(encoding="utf-8") == linux_launcher_content(new, root)
    assert old.read_bytes() == b"old"


def test_versioned_install_refreshes_an_owned_login_startup_target(files, monkeypatch, tmp_path):
    import platform

    from tools.desktop_autostart import NAME, set_autostart

    root, binary = files
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    old = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.1")
    set_autostart(True, old)

    new = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.2")
    entry = tmp_path / "config" / "autostart" / f"{NAME}.desktop"
    from tools.install_desktop import _desktop_entry_string

    assert f"X-LocalAIHub-Executable={_desktop_entry_string(new)}" in entry.read_text(encoding="utf-8")


def test_linux_launcher_preserves_an_unrelated_application_entry(files, tmp_path):
    from tools.install_desktop import _install_linux_launcher

    root, binary = files
    target = root / "bin" / "desktop" / "8.2.1" / binary.name
    target.parent.mkdir(parents=True)
    target.write_bytes(b"desktop")
    launcher = tmp_path / "xdg-data" / "applications" / "com.harfusha.local-ai-hub.desktop"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("[Desktop Entry]\nName=User app\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unrelated desktop launcher"):
        _install_linux_launcher(root, target)

    assert launcher.read_text(encoding="utf-8") == "[Desktop Entry]\nName=User app\n"


def test_linux_uninstall_removes_only_owned_launcher(files, monkeypatch):
    from tools import install_desktop

    monkeypatch.setattr(install_desktop.platform, "system", lambda: "Linux")
    root, binary = files
    target = root / "bin" / "desktop" / "8.2.1" / binary.name
    target.parent.mkdir(parents=True)
    target.write_bytes(b"desktop")
    launcher = install_desktop._install_linux_launcher(root, target)
    install_desktop.remove_platform_launcher(root)
    assert not launcher.exists()


def test_macos_app_bundle_tracks_version_and_preserves_previous_binary(files, monkeypatch, tmp_path):
    import plistlib
    from tools.install_desktop import _install_macos_launcher

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, _ = files
    old = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old desktop")
    app = _install_macos_launcher(root, old)
    assert app == tmp_path / "Applications" / "Local AI Hub.app"
    assert (app / "Contents" / "MacOS" / "local-ai-hub-desktop").read_bytes() == b"old desktop"
    metadata = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert metadata["CFBundleVersion"] == "8.2.1"
    assert json.loads(app.with_name(app.name + ".local-ai-hub-owner.json").read_text()) == {
        "format": 1,
        "install_root": str(root.resolve()),
    }

    new = root / "bin" / "desktop" / "8.2.2" / "local-ai-hub-desktop"
    new.parent.mkdir(parents=True)
    new.write_bytes(b"new desktop")
    _install_macos_launcher(root, new)
    assert (app / "Contents" / "MacOS" / "local-ai-hub-desktop").read_bytes() == b"new desktop"
    assert old.read_bytes() == b"old desktop"


def test_macos_app_bundle_preserves_an_unrelated_application(files, monkeypatch, tmp_path):
    from tools.install_desktop import _install_macos_launcher

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, _ = files
    target = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"desktop")
    app = tmp_path / "Applications" / "Local AI Hub.app"
    (app / "Contents").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_bytes(b"user app")

    with pytest.raises(ValueError, match="unrelated macOS application"):
        _install_macos_launcher(root, target)

    assert (app / "Contents" / "Info.plist").read_bytes() == b"user app"


def test_macos_app_bundle_rejects_boolean_ownership_version(files, monkeypatch, tmp_path):
    from tools.install_desktop import _install_macos_launcher

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, _ = files
    target = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"desktop")
    app = tmp_path / "Applications" / "Local AI Hub.app"
    app.mkdir(parents=True)
    owner = app.with_name(app.name + ".local-ai-hub-owner.json")
    owner.write_text(json.dumps({"format": True, "install_root": str(root.resolve())}))

    with pytest.raises(ValueError, match="unrelated macOS application"):
        _install_macos_launcher(root, target)

    assert owner.read_text() == json.dumps({"format": True, "install_root": str(root.resolve())})


def test_macos_uninstall_removes_only_owned_application(files, monkeypatch, tmp_path):
    import shutil
    from tools import install_desktop

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(install_desktop.platform, "system", lambda: "Darwin")
    root, _ = files
    target = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"desktop")
    app = install_desktop._install_macos_launcher(root, target)
    owner = app.with_name(app.name + ".local-ai-hub-owner.json")

    shutil.rmtree(root)
    install_desktop.remove_platform_launcher(root)

    assert not app.exists() and not owner.exists()


def test_macos_release_app_installs_verified_bundle_without_rebuilding_signature(files, monkeypatch, tmp_path):
    import zipfile
    from types import SimpleNamespace
    from tools import install_desktop

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, _ = files
    binary = b"signed desktop executable"
    output = __import__("io").BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("Local AI Hub.app/Contents/MacOS/local-ai-hub-desktop", binary)
        archive.writestr("Local AI Hub.app/Contents/Info.plist", b"signed plist")
        archive.writestr("Local AI Hub.app/Contents/_CodeSignature/CodeResources", b"signature")
        archive.writestr("notarization-receipt.json", b"receipt")
    extraction = []

    def extract_with_ditto(args, **kwargs):
        extraction.append((args, kwargs))
        if args[0] == "/usr/bin/ditto":
            app_root = Path(args[-1]) / "Local AI Hub.app"
            (app_root / "Contents" / "MacOS").mkdir(parents=True)
            (app_root / "Contents" / "MacOS" / "local-ai-hub-desktop").write_bytes(binary)
            (app_root / "Contents" / "_CodeSignature").mkdir()
            (app_root / "Contents" / "_CodeSignature" / "CodeResources").write_bytes(b"signature")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(install_desktop.subprocess, "run", extract_with_ditto)

    app = install_desktop._install_verified_macos_release_app(root, output.getvalue())

    assert extraction[0][0][:3] == ["/usr/bin/ditto", "-x", "-k"]
    assert extraction[0][1]["shell"] is False
    assert [call[0][0] for call in extraction] == [
        "/usr/bin/ditto", "/usr/bin/codesign", "/usr/bin/xcrun", "/usr/sbin/spctl",
    ]
    assert (app / "Contents" / "MacOS" / "local-ai-hub-desktop").read_bytes() == binary
    assert (app / "Contents" / "_CodeSignature" / "CodeResources").read_bytes() == b"signature"


def test_macos_release_extraction_timeout_preserves_installed_app(files, monkeypatch, tmp_path):
    from tools import install_desktop

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root, _ = files
    target = root / "bin" / "desktop" / "8.2.1" / "local-ai-hub-desktop"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"old desktop")
    app = install_desktop._install_macos_launcher(root, target)

    def timeout(*_args, **_kwargs):
        raise install_desktop.subprocess.TimeoutExpired("ditto", 60)

    monkeypatch.setattr(install_desktop.subprocess, "run", timeout)
    with pytest.raises(ValueError, match="macOS app extraction failed"):
        install_desktop._install_verified_macos_release_app(root, b"new archive")

    assert (app / "Contents" / "MacOS" / "local-ai-hub-desktop").read_bytes() == b"old desktop"


def test_macos_release_signature_failure_stops_before_replacement(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from tools import install_desktop

    commands = []

    def reject_signature(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=1, stderr="invalid signature", stdout="")

    monkeypatch.setattr(install_desktop.subprocess, "run", reject_signature)
    with pytest.raises(ValueError, match="codesign: invalid signature"):
        install_desktop._verify_macos_app(tmp_path / "Local AI Hub.app")

    assert len(commands) == 1 and commands[0][0] == "/usr/bin/codesign"


def test_macos_release_install_uses_pinned_notarized_app_asset(monkeypatch, tmp_path):
    from tools import auto_update, install_desktop, verify_desktop_release

    root = tmp_path / "hub"
    root.mkdir()
    version, revision = "8.2.2", "a" * 40
    binary = b"verified desktop"
    portable, app = b"portable archive", b"notarized app archive"
    receipt = json.dumps({"repository_revision": revision, "success": True, "smoke": "passed"}).encode()
    release = {"tag_name": "v" + version, "draft": False, "prerelease": False, "assets": []}
    asset_data = {
        "wheel-mcp-smoke.json": receipt,
        "local-ai-hub-desktop-macOS-ARM64.zip": portable,
        "local-ai-hub-desktop-macOS-ARM64.app.zip": app,
    }
    urls = []

    def read_url(url, _limit):
        urls.append(url)
        if url.endswith("/releases/tags/v" + version):
            return json.dumps(release).encode()
        return asset_data[url.rsplit("/", 1)[-1]]

    monkeypatch.setattr(auto_update, "read_url", read_url)
    monkeypatch.setattr(
        auto_update,
        "_asset_digest",
        lambda _assets, name: hashlib.sha256(asset_data[name]).hexdigest(),
    )
    monkeypatch.setattr(install_desktop, "platform_asset", lambda: ("macOS", "ARM64", "local-ai-hub-desktop"))
    monkeypatch.setattr(install_desktop, "verify_archive", lambda *_args, **_kwargs: ({"sha256": hashlib.sha256(binary).hexdigest()}, binary))
    order = []
    monkeypatch.setattr(verify_desktop_release, "_verify_mac_app", lambda *_args, **_kwargs: order.append("verify"))
    installs = []

    def track_binary_install(*args, **kwargs):
        order.append("binary")
        installs.append((args, kwargs))
        return root / "bin" / "desktop" / version / "local-ai-hub-desktop"

    monkeypatch.setattr(install_desktop, "install", track_binary_install)
    app_installs = []

    def track_app_install(*args):
        order.append("app")
        app_installs.append(args)
        return tmp_path / "Applications" / "Local AI Hub.app"

    monkeypatch.setattr(install_desktop, "_install_verified_macos_release_app", track_app_install)

    result = install_desktop.install_release(root, version, revision)

    assert result == tmp_path / "Applications" / "Local AI Hub.app"
    assert installs[0][1]["install_launcher"] is False
    assert app_installs == [(root, app)]
    assert order == ["verify", "binary", "app"]
    assert any(url.endswith("local-ai-hub-desktop-macOS-ARM64.app.zip") for url in urls)


def test_macos_release_rejects_malformed_bundle_before_install(monkeypatch, tmp_path):
    import zipfile
    from tools import auto_update, install_desktop, verify_desktop_release

    version, revision = "8.2.2", "a" * 40
    receipt = json.dumps({"repository_revision": revision, "success": True, "smoke": "passed"}).encode()
    app = b"broken archive"
    release = {"tag_name": "v" + version, "draft": False, "prerelease": False, "assets": []}
    assets = {"wheel-mcp-smoke.json": receipt,
              "local-ai-hub-desktop-macOS-X64.zip": b"portable",
              "local-ai-hub-desktop-macOS-X64.app.zip": app}

    monkeypatch.setattr(auto_update, "read_url", lambda url, _limit: json.dumps(release).encode()
                        if url.endswith("/releases/tags/v" + version) else assets[url.rsplit("/", 1)[-1]])
    monkeypatch.setattr(auto_update, "_asset_digest", lambda _assets, name: hashlib.sha256(assets[name]).hexdigest())
    monkeypatch.setattr(install_desktop, "platform_asset", lambda: ("macOS", "X64", "local-ai-hub-desktop"))
    monkeypatch.setattr(install_desktop, "verify_archive", lambda *_args, **_kwargs: ({"sha256": "0" * 64}, b"binary"))

    def reject_macos_archive(*_args, **_kwargs):
        raise zipfile.BadZipFile("bad zip")

    monkeypatch.setattr(verify_desktop_release, "_verify_mac_app", reject_macos_archive)
    monkeypatch.setattr(install_desktop, "install", lambda *_args, **_kwargs: pytest.fail("binary installed before app verification"))

    with pytest.raises(ValueError, match="Invalid notarized macOS application archive"):
        install_desktop.install_release(tmp_path, version, revision)


def test_digest_failure_preserves_existing_binary(files):
    root, binary = files
    target = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.1")
    binary.write_bytes(b"changed")
    with pytest.raises(ValueError, match="verification"):
        install(binary, root, "0" * 64, version="8.2.1")
    assert target.read_bytes() == b"desktop artifact"
    assert list(target.parent.iterdir()) == [target]


def test_versioned_install_does_not_overwrite_previous_running_binary(files):
    root, binary = files
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    old = install(binary, root, digest, version="8.2.1")
    binary.write_bytes(b"new release")
    new = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.2")
    assert old.read_bytes() == b"desktop artifact"
    assert new.read_bytes() == b"new release"


def test_unversioned_install_is_rejected(files):
    root, binary = files
    with pytest.raises(ValueError, match="version"):
        install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest())


def test_first_versioned_install_removes_unversioned_binary(files):
    root, binary = files
    name = binary.name
    retired = root / "bin" / name
    retired.parent.mkdir()
    retired.write_bytes(b"old desktop")

    installed = install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.2")

    assert installed == root / "bin" / "desktop" / "8.2.2" / name
    assert not retired.exists()
    assert (root / "bin" / "desktop" / ".unversioned-binary-migration-v1").read_bytes() == (
        b"local-ai-hub desktop migration v1 complete\n"
    )


def test_unversioned_binary_migration_is_not_repeated_after_completion(files):
    root, binary = files
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    retired = root / "bin" / binary.name
    retired.parent.mkdir()
    retired.write_bytes(b"old desktop")

    install(binary, root, digest, version="8.2.2")
    retired.write_bytes(b"a later unrelated file")

    install(binary, root, digest, version="8.2.3")

    assert retired.read_bytes() == b"a later unrelated file"


def test_interrupted_unversioned_migration_retries_until_recorded(files, monkeypatch):
    from pathlib import Path

    root, binary = files
    retired = root / "bin" / binary.name
    retired.parent.mkdir()
    retired.write_bytes(b"old desktop")
    marker = root / "bin" / "desktop" / ".unversioned-binary-migration-v1"
    unlink = Path.unlink
    failed = False

    def fail_retired_once(path, *args, **kwargs):
        nonlocal failed
        if path == retired and not failed:
            failed = True
            raise PermissionError("desktop is running")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_retired_once)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match="retired binary remains"):
        install(binary, root, digest, version="8.2.2")
    assert retired.exists()
    assert marker.read_bytes() == b"local-ai-hub desktop migration v1 pending\n"

    install(binary, root, digest, version="8.2.3")
    assert not retired.exists() and marker.is_file()


def test_interrupted_migration_completion_marker_is_retried(files, monkeypatch):
    root, binary = files
    retired = root / "bin" / binary.name
    retired.parent.mkdir()
    retired.write_bytes(b"old desktop")
    marker = root / "bin" / "desktop" / ".unversioned-binary-migration-v1"
    replace = os.replace
    failed = False

    def fail_completion_once(source, destination):
        nonlocal failed
        if destination == marker and marker.exists() and marker.read_bytes().endswith(b"pending\n") and not failed:
            failed = True
            raise OSError("simulated interruption")
        return replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_completion_once)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match="completion was not recorded"):
        install(binary, root, digest, version="8.2.2")
    assert not retired.exists()
    assert marker.read_bytes() == b"local-ai-hub desktop migration v1 pending\n"

    install(binary, root, digest, version="8.2.3")
    assert marker.read_bytes() == b"local-ai-hub desktop migration v1 complete\n"


def test_invalid_migration_marker_fails_closed(files):
    root, binary = files
    marker = root / "bin" / "desktop" / ".unversioned-binary-migration-v1"
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b"x" * 4096)

    with pytest.raises(ValueError, match="migration marker is invalid"):
        install(binary, root, hashlib.sha256(binary.read_bytes()).hexdigest(), version="8.2.2")

    assert marker.read_bytes() == b"x" * 4096


def test_local_install_cli_reports_incomplete_migration(files, monkeypatch, capsys):
    from tools import install_desktop

    root, binary = files
    def incomplete_migration(_):
        raise RuntimeError("migration completion was not recorded")

    monkeypatch.setattr(install_desktop, "_migrate_unversioned_desktop", incomplete_migration)
    monkeypatch.setattr(
        "sys.argv",
        [
            "install_desktop.py",
            str(binary),
            "--root",
            str(root),
            "--sha256",
            hashlib.sha256(binary.read_bytes()).hexdigest(),
            "--version",
            "8.2.2",
        ],
    )

    with pytest.raises(SystemExit) as raised:
        install_desktop.main()

    assert raised.value.code == 1
    assert "migration completion was not recorded" in capsys.readouterr().err


def test_v1_archive_is_rejected_without_compatibility_path():
    import io
    import json
    import zipfile
    from tools.install_desktop import verify_archive
    payload = b"desktop"
    revision = "a" * 40
    receipt = {"format": 1, "hub_version": "8.2.2", "repository_revision": revision,
               "os": "Linux", "architecture": "X64", "binary": "local-ai-hub-desktop",
               "sha256": hashlib.sha256(payload).hexdigest()}
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(receipt["binary"], payload)
        archive.writestr("desktop-receipt.json", json.dumps(receipt))
        archive.writestr("README.txt", "")
        archive.writestr("SHA256SUMS", f"{receipt['sha256']}  {receipt['binary']}\n")
    raw = output.getvalue()
    with pytest.raises(ValueError, match="format 2"):
        verify_archive(raw, version="8.2.2", revision=revision, system="Linux", arch="X64")


def test_v2_archive_binds_dependency_notices_lock_and_exact_checksums():
    import io
    import json
    import zipfile
    from tools.install_desktop import verify_archive

    binary = b"native executable"
    auxiliary = {"LICENSE": b"MIT", "THIRD-PARTY-NOTICES.txt": b"upstream notices",
                 "Cargo.lock": b"locked graph"}
    receipt = {"format": 2, "hub_version": "8.2.2", "repository_revision": "a" * 40,
               "os": "Linux", "architecture": "X64", "binary": "local-ai-hub-desktop",
               "sha256": hashlib.sha256(binary).hexdigest(),
               "auxiliary_sha256": {key: hashlib.sha256(data).hexdigest() for key, data in auxiliary.items()}}
    sums = f"{receipt['sha256']}  {receipt['binary']}\n" + "".join(
        f"{sha}  {key}\n" for key, sha in sorted(receipt["auxiliary_sha256"].items()))

    def make_archive(entries, checksums=sums):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(receipt["binary"], binary)
            archive.writestr("README.txt", "readme")
            archive.writestr("SHA256SUMS", checksums)
            archive.writestr("desktop-receipt.json", json.dumps(receipt))
            for key, value in entries.items():
                archive.writestr(key, value)
        return buffer.getvalue()

    def verify(raw):
        return verify_archive(raw, version="8.2.2", revision="a" * 40, system="Linux", arch="X64")

    assert verify(make_archive(auxiliary))[0]["format"] == 2
    with pytest.raises(ValueError, match="provenance"):
        verify_archive(make_archive(auxiliary), version="8.2.2", revision="b" * 40, system="Linux", arch="X64")
    with pytest.raises(ValueError, match="entries"):
        verify_archive(make_archive(auxiliary), version="8.2.2", revision="a" * 40, system="Windows", arch="X64")
    with pytest.raises(ValueError, match="digest mismatch"):
        verify(make_archive({**auxiliary, "THIRD-PARTY-NOTICES.txt": b"tampered"}))
    with pytest.raises(ValueError, match="SHA256SUMS"):
        verify(make_archive(auxiliary, "forged checksum"))
    with pytest.raises(ValueError, match="entries"):
        verify(make_archive({"LICENSE": b"MIT", "Cargo.lock": b"locked graph"}))


def test_dependency_notices_use_locked_metadata_and_actual_source_text(tmp_path):
    from tools.package_desktop import dependency_notices

    crate = tmp_path / "fixture-crate"
    crate.mkdir()
    (crate / "Cargo.toml").write_text("[package]", encoding="utf-8")
    (crate / "LICENSE-MIT").write_text("Actual upstream license text", encoding="utf-8")
    package = {"name": "fixture", "version": "1.0.0", "source": "registry+fixture",
               "license": "MIT", "manifest_path": str(crate / "Cargo.toml"), "license_file": None}
    metadata = {"packages": [package]}
    lock = {"package": [{key: package[key] for key in ("name", "version", "source")}]}
    report = dependency_notices(metadata, lock).decode("utf-8")
    assert "fixture 1.0.0" in report and "License expression: MIT" in report
    assert "Actual upstream license text" in report
    with pytest.raises(ValueError, match="locked"):
        dependency_notices(metadata, {"package": [{**lock["package"][0], "version": "2.0.0"}]})
