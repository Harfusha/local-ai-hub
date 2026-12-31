from pathlib import Path
import subprocess
import sys

from tools.check_package_artifacts import (
    required_contents,
    _check_console_scripts,
    _check_import_closure,
    _check_script_modules,
    _compare_contents,
)


def test_config_recovery_cli_is_required_in_source_release():
    root = Path(__file__).resolve().parents[1]
    wheel, source = required_contents(root)
    assert source["tools/recover_config.py"] == (root / "tools/recover_config.py").read_bytes()
    assert "tools/recover_config.py" not in wheel


def test_source_release_requires_both_opencode_goal_entrypoints_and_shared_rpc():
    root = Path(__file__).resolve().parents[1]
    _, source = required_contents(root)
    required = {name: data for name, data in source.items() if name.startswith("tools/opencode_goal/")}
    for filename in ("index.js", "rpc.js", "tui.js"):
        missing = f"tools/opencode_goal/{filename}"
        assert required[missing] == (root / missing).read_bytes()
        assert _compare_contents(required.keys() - {missing}, required.__getitem__, required, "sdist") == [
            f"sdist: missing build input or runtime asset: {missing}"
        ]


def test_cli_reports_truncated_sdist_as_validation_failure(tmp_path, monkeypatch, capsys):
    import io
    import json
    import random
    import tarfile
    import zipfile
    from tools import check_package_artifacts as checker

    # These are inert synthetic archive bytes, never imported or extracted.
    payload = b"# fixture\n# " + random.Random(42).randbytes(9216).hex().encode("ascii") + b"\n"
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        "[project]\nname='local-ai-hub'\nversion='8.2.1'\n", encoding="utf-8"
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    with zipfile.ZipFile(dist / "local_ai_hub-8.2.1-py3-none-any.whl", "w") as archive:
        archive.writestr("local_ai_hub/example.py", payload)
    source = io.BytesIO()
    with tarfile.open(fileobj=source, mode="w:gz") as archive:
        member = tarfile.TarInfo("local_ai_hub-8.2.1/src/local_ai_hub/example.py")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    complete = source.getvalue()
    sdist = dist / "local_ai_hub-8.2.1.tar.gz"
    sdist.write_bytes(complete)
    monkeypatch.setattr(checker, "required_contents", lambda _root: (
        {"local_ai_hub/example.py": payload}, {"src/local_ai_hub/example.py": payload}
    ))
    argv = [str(dist), "--root", str(root)]
    assert checker.main([*argv, "--import-report"]) == 0
    assert json.loads(capsys.readouterr().out)["errors"] == []

    # A missing transfer tail is an ordinary validation failure, not a crash.
    sdist.write_bytes(complete[:len(complete) // 2])
    assert checker.main([*argv, "--import-report"]) == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert len(report["errors"]) == 1 and report["errors"][0]
    assert report["unresolved_count"] is None
    assert report["observed_unresolved_count"] == 0
    assert report["import_analysis_complete"] is False
    assert captured.err == ""
    assert checker.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()


def test_cli_reports_corrupt_compressed_wheel_and_partial_scan(tmp_path, monkeypatch, capsys):
    import io
    import json
    import tarfile
    import zipfile
    from tools import check_package_artifacts as checker

    # Inert fixture; a single damaged compressed byte simulates transfer damage.
    payload = b"# fixture\n" * 100
    root = tmp_path / "source"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        "[project]\nname='local-ai-hub'\nversion='8.2.1'\n", encoding="utf-8"
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    wheel = dist / "local_ai_hub-8.2.1-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("local_ai_hub/example.py", payload)
    with zipfile.ZipFile(wheel) as archive:
        member = archive.infolist()[0]
        offset = member.header_offset + 30 + len(member.filename.encode("utf-8")) + len(member.extra)
    sdist = dist / "local_ai_hub-8.2.1.tar.gz"
    with tarfile.open(sdist, "w:gz") as archive:
        item = tarfile.TarInfo("local_ai_hub-8.2.1/src/local_ai_hub/example.py")
        item.size = len(payload)
        archive.addfile(item, io.BytesIO(payload))
    monkeypatch.setattr(checker, "required_contents", lambda _root: (
        {"local_ai_hub/example.py": payload}, {"src/local_ai_hub/example.py": payload}
    ))
    argv = [str(dist), "--root", str(root)]
    assert checker.main([*argv, "--import-report"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "unresolved_count": 0, "sites": [], "truncated": False, "errors": [],
    }

    damaged = bytearray(wheel.read_bytes())
    damaged[offset] ^= 4
    wheel.write_bytes(damaged)
    assert checker.main([*argv, "--import-report"]) == 1
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["errors"] and report["errors"][0]
    assert report["unresolved_count"] is None
    assert report["observed_unresolved_count"] == 0
    assert report["import_analysis_complete"] is False
    assert captured.err == ""
    assert checker.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()

    empty = tmp_path / "empty"
    empty.mkdir()
    assert checker.main([str(empty), "--root", str(root), "--import-report"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["unresolved_count"] is None
    assert report["observed_unresolved_count"] == 0
    assert report["import_analysis_complete"] is False


def test_import_report_retains_observed_sites_without_claiming_complete_count(monkeypatch, capsys):
    import json
    from tools import check_package_artifacts as checker

    def partial(_root, _directory, *, unresolved):
        unresolved.update({"fixture.py:3", "fixture.py:7"})
        return ["source archive unreadable"]

    monkeypatch.setattr(checker, "violations", partial)
    assert checker.main([".", "--import-report"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report == {
        "unresolved_count": None,
        "sites": ["fixture.py:3", "fixture.py:7"],
        "truncated": False,
        "errors": ["source archive unreadable"],
        "observed_unresolved_count": 2,
        "import_analysis_complete": False,
    }


def test_archive_rejects_stale_runtime_modules_and_assets():
    contents = {"local_ai_hub/current.py": b"current", "local_ai_hub/retired.py": b"old",
                "local_ai_hub/data/retired.json": b"old", "dist-info/METADATA": b"metadata"}
    errors = _compare_contents(contents, contents.__getitem__, {"local_ai_hub/current.py": b"current"}, "wheel")
    assert errors == ["wheel: unexpected runtime file: local_ai_hub/retired.py",
                      "wheel: unexpected runtime file: local_ai_hub/data/retired.json"]


def test_source_archive_rejects_stale_python_modules():
    contents = {"src/local_ai_hub/current.py": b"current", "src/local_ai_hub/retired.py": b"old"}
    assert _compare_contents(contents, contents.__getitem__, {"src/local_ai_hub/current.py": b"current"}, "sdist") == [
        "sdist: unexpected runtime file: src/local_ai_hub/retired.py"]


def test_console_scripts_match_project_manifest():
    entries = {"hub.dist-info/entry_points.txt": b"[console_scripts]\nlocal-ai-hub = hub:main\n"}
    assert _check_console_scripts(entries, entries.__getitem__, {"local-ai-hub": "hub:main"}, "wheel") == []
    assert _check_console_scripts(entries, entries.__getitem__, {"local-ai-hub": "other:main"}, "wheel")
    assert _check_console_scripts([], entries.__getitem__, {"local-ai-hub": "hub:main"}, "wheel")


def test_console_script_modules_must_exist_in_wheel():
    read = {"hub/main.py": b"def main(): pass\n"}.__getitem__
    assert _check_script_modules(["hub/main.py"], {"hub": "hub.main:main"}, "wheel", read) == []
    assert _check_script_modules(["hub/main.py"], {"hub": "hub.missing:main"}, "wheel", read)


def test_pure_python_wheel_can_load_simhash_without_native_extension(tmp_path):
    package = Path(__file__).resolve().parents[1] / "src/local_ai_hub"
    members = {
        "local_ai_hub/__init__.py": b"",
        "local_ai_hub/native_kernels.py": (package / "native_kernels.py").read_bytes(),
    }
    assert _check_import_closure(
        members, {"fixture": "local_ai_hub.native_kernels:is_native_available"},
        "wheel", members.__getitem__,
    ) == []

    # Only the two pure Python wheel members are importable outside the stdlib.
    for name, data in members.items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
    subprocess.run([sys.executable, "-I", "-S", "-c", """
import array, sys
sys.path.insert(0, sys.argv[1])
from local_ai_hub import native_kernels
assert not native_kernels.is_native_available()
assert native_kernels.simhash_votes(array.array('Q', [1, 3, 5])) == 1
""", str(tmp_path)], check=True, timeout=15)


def test_native_extension_is_still_required_outside_its_optional_probe():
    source = Path(__file__).resolve().parents[1] / "src/local_ai_hub/native_kernels.py"
    members = {
        "local_ai_hub/__init__.py": b"",
        "local_ai_hub/native_kernels.py": (
            source.read_bytes() + b'\nimport_module("._simhash_native", package=__package__)\n'
        ),
    }
    assert _check_import_closure(
        members, {"fixture": "local_ai_hub.native_kernels:is_native_available"},
        "wheel", members.__getitem__,
    ) == ["wheel: missing or ambiguous internal module: local_ai_hub._simhash_native"]


def test_import_closure_follows_nested_and_constant_dynamic_imports():
    contents = {
        "hub/__init__.py": b"",
        "hub/main.py": (
            b"import importlib as runtime_importlib\n"
            b"from importlib import import_module as load_module\n"
            b"_DYNAMIC_MODULE = 'hub.configured'\n"
            b"def main():\n"
            b"    import hub.nested\n"
            b"    load_module('.relative', package=__package__)\n"
            b"    runtime_importlib.import_module(_DYNAMIC_MODULE)\n"
        ),
        "hub/nested.py": b"value = 1\n",
        "hub/relative.py": b"value = 2\n",
        "hub/configured.py": b"value = 3\n",
    }
    read = contents.__getitem__

    assert _check_import_closure(
        contents, {"hub": "hub.main:main"}, "wheel", read,
    ) == []


def test_import_closure_reports_missing_constant_dynamic_import():
    contents = {
        "hub/__init__.py": b"",
        "hub/main.py": (
            b"from importlib import import_module\n"
            b"_DYNAMIC_MODULE = '.missing'\n"
            b"def main():\n"
            b"    import_module(_DYNAMIC_MODULE, package=__package__)\n"
        ),
    }
    read = contents.__getitem__

    assert _check_import_closure(
        contents, {"hub": "hub.main:main"}, "wheel", read,
    ) == ["wheel: missing or ambiguous internal module: hub.missing"]


def test_import_closure_resolves_explicit_positional_package():
    contents = {
        "hub/__init__.py": b"",
        "hub/sub/__init__.py": b"",
        "hub/sub/main.py": b"from importlib import import_module\ndef main():\n    import_module('.target', 'hub')\n",
        "hub/target.py": b"value = 1\n",
    }
    assert _check_import_closure(contents, {"hub": "hub.sub.main:main"}, "wheel", contents.__getitem__) == []
    del contents["hub/target.py"]
    assert _check_import_closure(contents, {"hub": "hub.sub.main:main"}, "wheel", contents.__getitem__) == [
        "wheel: missing or ambiguous internal module: hub.target"
    ]


def test_import_closure_distinguishes_missing_and_dynamic_packages():
    contents = {
        "hub/__init__.py": b"",
        "hub/main.py": (b"from importlib import import_module\ndef main(package):\n"
                        b"    import_module('.missing')\n    import_module('.target', package)\n"),
    }
    unresolved = set()
    errors = _check_import_closure(contents, {"hub": "hub.main:main"}, "wheel", contents.__getitem__,
                                   unresolved=unresolved)
    assert errors == ["wheel: relative dynamic import lacks package in hub/main.py:3"]
    assert unresolved == {"hub/main.py:4"}
