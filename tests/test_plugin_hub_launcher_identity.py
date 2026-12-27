"""Synthetic native plugin bridge install identity; launch is always a fake."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import types
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PROVIDERS = ("codex", "claude", "gemini", "antigravity")


def _source(provider):
    return (ROOT / "plugins" / provider / "local-ai-hub" / "scripts" / "run_hub.py").read_text(encoding="utf-8")


class _Fixture:
    """Virtual path/file lookup: no real home, config, environment or launch."""

    def __init__(self, provider="codex", *, roots=("/home/.local-ai-hub", "/selected", "/other"), env=None, manifests=None, aliases=None):
        self.home = "/home"
        self.cwd = "/project"
        self.script = "/plugin/scripts/run_hub.py"
        self.files = {self.script: "fixture"}
        for root in roots:
            self.files[root + "/config.toml"] = "fixture"
            self.files[root + "/src/local_ai_hub/mcp_server.py"] = "fixture"
            self.files[root + "/.venv/bin/python"] = "fixture"
        for name, value in (manifests or {}).items():
            self.files["/plugin/" + name] = json.dumps({"mcpServers": {"local-ai": {"env": {"LOCAL_AI_HUB_DIR": value}}}})
        self.aliases = aliases or {}
        self.environment = dict(env or {})
        self.launches = []
        fixture = self

        class VirtualPath:
            def __init__(self, value):
                raw = str(value)
                if raw == "~" or raw.startswith("~/"):
                    raw = fixture.home + raw[1:]
                self.path = PurePosixPath(raw if raw.startswith("/") else fixture.cwd + "/" + raw)

            def __str__(self):
                return str(self.path)

            def __truediv__(self, part):
                return VirtualPath(str(self.path / str(part)))

            @property
            def parent(self):
                return VirtualPath(str(self.path.parent))

            @property
            def parents(self):
                return [VirtualPath(str(path)) for path in self.path.parents]

            def expanduser(self):
                return self

            def resolve(self, strict=False):
                target = fixture.aliases.get(str(self), str(self))
                if strict and target not in fixture.files and not any(
                    key.startswith(target.rstrip("/") + "/") for key in fixture.files
                ):
                    raise FileNotFoundError("fixture path missing")
                return VirtualPath(target)

            def is_file(self):
                return str(self.resolve()) in fixture.files

            def read_text(self, encoding="utf-8"):
                try:
                    return fixture.files[str(self.resolve())]
                except KeyError:
                    raise FileNotFoundError("fixture file missing") from None

            @classmethod
            def home(cls):
                return cls(fixture.home)

            @classmethod
            def cwd(cls):
                return cls(fixture.cwd)

        module = {"__name__": "fixture_launcher", "__file__": self.script}
        exec(compile(_source(provider), "exact-plugin-launcher.py", "exec"), module)
        module["Path"] = VirtualPath
        module["os"] = types.SimpleNamespace(environ=self.environment, path=os.path, pathsep=os.pathsep, name="posix")
        module["_launch_process"] = lambda args, env: self.launches.append((args, env)) or 0
        self.module = module

    def run(self, *argv):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = self.module["main"](list(argv) or ["mcp_server"])
        return code, stderr.getvalue()

    def assert_root(self, root, module="local_ai_hub.mcp_server"):
        assert len(self.launches) == 1
        args, env = self.launches[0]
        assert args[0] == root + "/.venv/bin/python"
        assert args[1:3] == ["-m", module]
        assert env.get("LOCAL_AI_HUB_DIR", root) == root
        assert env["LOCAL_AI_CONFIG"] == root + "/config.toml"
        assert env["PYTHONPATH"].split(os.pathsep)[0] == root + "/src"


def test_all_four_native_plugin_launchers_keep_identical_contract():
    assert len({_source(provider) for provider in PROVIDERS}) == 1


def test_invalid_explicit_install_never_silently_falls_back_to_valid_home():
    for provider in PROVIDERS:
        f = _Fixture(provider, env={"LOCAL_AI_HUB_DIR": "/missing"})
        code, error = f.run()
        assert code == 2 and "LOCAL_AI_HUB_DIR" in error
        assert not f.launches


def test_invalid_setup_manifest_owner_never_silently_falls_back():
    f = _Fixture(manifests={"mcp.json": "/missing"})
    code, error = f.run()
    assert code == 2 and "manifest" in error
    assert not f.launches


def test_conflicting_explicit_native_manifests_do_not_choose_a_different_owner():
    f = _Fixture(manifests={"mcp.json": "/selected", ".mcp.json": "/other"})
    code, error = f.run()
    assert code == 2 and "different Hub installations" in error
    assert not f.launches


def test_malformed_manifest_install_path_is_not_treated_as_unconfigured():
    for invalid in ("", None, 123, ["fixture"]):
        f = _Fixture(manifests={"mcp.json": invalid})
        code, error = f.run()
        assert code == 2 and "invalid Hub installation path" in error
        assert not f.launches


def test_explicit_valid_root_precedes_an_old_manifest():
    f = _Fixture(env={"LOCAL_AI_HUB_DIR": "/selected"}, manifests={"mcp.json": "/missing"})
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/selected")


def test_no_explicit_target_preserves_manual_standard_install_fallback():
    f = _Fixture()
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/home/.local-ai-hub")


def test_valid_manifest_target_overrides_standard_install_without_ambiguity():
    f = _Fixture(manifests={"mcp.json": "/selected"})
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/selected")


def test_same_canonical_manifest_owner_is_not_a_conflict():
    f = _Fixture(manifests={"mcp.json": "/selected", ".mcp.json": "/alias"}, aliases={"/alias": "/selected"})
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/selected")


def test_inherited_config_cannot_rebind_module_source_to_another_install():
    for provider in PROVIDERS:
        f = _Fixture(provider, env={"LOCAL_AI_HUB_DIR": "/selected", "LOCAL_AI_CONFIG": "/other/config.toml"})
        code, error = f.run()
        assert code == 2 and "LOCAL_AI_CONFIG" in error
        assert not f.launches


def test_inherited_missing_config_is_not_silently_replaced():
    f = _Fixture(env={"LOCAL_AI_HUB_DIR": "/selected", "LOCAL_AI_CONFIG": "/missing/config.toml"})
    code, error = f.run()
    assert code == 2 and "LOCAL_AI_CONFIG" in error
    assert not f.launches


def test_inherited_config_alias_to_same_install_is_canonicalized():
    f = _Fixture(env={"LOCAL_AI_HUB_DIR": "/selected", "LOCAL_AI_CONFIG": "/alias/config.toml"},
                 aliases={"/alias/config.toml": "/selected/config.toml"})
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/selected")


def test_provider_specific_host_hook_metadata_remains_exact():
    f = _Fixture(env={"LOCAL_AI_HUB_DIR": "/selected", "LOCAL_AI_AGENT": "codex", "LOCAL_AI_AGENT_PROFILE": "codex"})
    code, error = f.run("host_hooks", "--host", "gemini_cli", "fixture")
    assert code == 0 and not error
    f.assert_root("/selected", "local_ai_hub.repo_plan.host_hooks")
    args, env = f.launches[0]
    assert args[3:] == ["--host", "gemini_cli", "fixture"]
    assert env["LOCAL_AI_AGENT"] == env["LOCAL_AI_AGENT_PROFILE"] == "gemini_cli"


def test_unconfigured_valid_source_location_remains_available():
    f = _Fixture(roots=("/project",))
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/project")


def test_unknown_module_rejected_before_launch():
    f = _Fixture()
    code, error = f.run("fixture-unsupported")
    assert code == 2 and "unsupported module" in error
    assert not f.launches


def test_discovered_root_is_explicitly_bound_in_child_environment():
    f = _Fixture(manifests={"mcp.json": "/selected"})
    code, error = f.run()
    assert code == 0 and not error
    f.assert_root("/selected")
    assert f.launches[0][1]["LOCAL_AI_HUB_DIR"] == "/selected"
