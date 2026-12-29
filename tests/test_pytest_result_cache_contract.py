from types import SimpleNamespace

import pytest

from tests import conftest


class _Hook:
    def __init__(self):
        self.deselected = []

    def pytest_deselected(self, *, items):
        self.deselected.extend(items)


class _Item:
    def __init__(self, nodeid, markers):
        self.nodeid = nodeid
        self._markers = [SimpleNamespace(name=name) for name in markers]

    def iter_markers(self):
        return iter(self._markers)

    def add_marker(self, marker):
        self._markers.append(SimpleNamespace(name=marker.name))


def _cache_config(monkeypatch, cache):
    for name in ("CI", "NO_TEST_CACHE", "RUN_ALL_TESTS", "RUN_FULL_SUITE", "COVERAGE_FILE"):
        monkeypatch.delenv(name, raising=False)
    return SimpleNamespace(
        getoption=lambda key, default: key == "--test-result-cache",
        cache=cache,
        hook=_Hook(),
    )


def test_no_test_cache_skips_hashing_and_cache_io(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("disabled result cache attempted fingerprinting or cache I/O")

    config = _cache_config(monkeypatch, SimpleNamespace(get=forbidden, set=forbidden))
    assert conftest._result_cache_enabled(config)
    monkeypatch.setenv("NO_TEST_CACHE", "1")
    for name in ("_file_hash", "_suite_dependency_signature", "_test_item_signature"):
        monkeypatch.setattr(conftest, name, forbidden)
    item = _Item("tests/unit/test_pure.py::test_case", {"unit"})
    items = [item]
    conftest.pytest_collection_modifyitems(config, items)
    conftest.pytest_sessionfinish(SimpleNamespace(config=config), pytest.ExitCode.OK)
    assert items == [item] and item._cached_sig is None
    assert not config.hook.deselected


@pytest.mark.parametrize("dependency", [
    "src/local_ai_hub/indirect.py", "src/local_ai_hub/defaults.toml",
    "tests/shared_helper.py", "tests/conftest.py", "tests/fixtures/example.json",
    "pyproject.toml", "defaults.toml", "config.toml.example",
])
def test_changed_dependency_invalidates_pure_test(monkeypatch, tmp_path, dependency):
    monkeypatch.setattr(conftest, "ROOT", tmp_path)
    monkeypatch.setattr(conftest, "SRC", tmp_path / "src")
    target = tmp_path / "tests/unit/test_pure.py"
    target.parent.mkdir(parents=True)
    target.write_text("def test_case(): pass", encoding="utf-8")
    source = tmp_path / dependency
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"1")
    passed = {}

    def collect():
        # Simulate fresh pytest invocations with only the passed signatures shared.
        monkeypatch.setattr(conftest, "_HASH_CACHE", {})
        monkeypatch.setattr(conftest, "_SUITE_SIGNATURE", None)
        config = _cache_config(monkeypatch, SimpleNamespace(get=lambda *_: passed))
        item = _Item("tests/unit/test_pure.py::test_case", {"unit"})
        item.fspath = target
        items = [item]
        conftest.pytest_collection_modifyitems(config, items)
        return items

    first, = collect()
    passed[first.nodeid] = first._cached_sig
    assert collect() == []
    source.write_bytes(b"2")
    changed, = collect()
    assert changed._cached_sig != first._cached_sig


@pytest.mark.unit
def test_cache_skips_only_pure_unit_items(monkeypatch):
    items = [
        _Item("tests/unit/test_pure.py::test_case", {"unit"}),
        _Item("tests/unit/test_storage.py::test_case", {"unit", "storage"}),
        _Item("tests/integration/test_api.py::test_case", {"unit", "integration"}),
        _Item("tests/acceptance/test_flow.py::test_case", {"unit", "acceptance", "slow"}),
        _Item("tests/unit/test_critical.py::test_case", {"unit", "critical"}),
        _Item("tests/unit/test_preprocess.py::test_case", {"unit", "preprocess"}),
        _Item("tests/unit/test_repo.py::test_case", {"unit", "repo"}),
        _Item("tests/unit/test_tokens.py::test_case", {"unit", "token_economy"}),
        _Item("tests/unit/test_unknown.py::test_case", {"unit", "new_domain"}),
        _Item("tests/test_unmarked.py::test_case", {"fast"}),
    ]
    signatures = {item.nodeid: f"sig-{index}" for index, item in enumerate(items)}
    monkeypatch.setattr(conftest, "_result_cache_enabled", lambda _config: True)
    monkeypatch.setattr(conftest, "_test_item_signature", lambda item: signatures[item.nodeid])
    hook = _Hook()
    config = SimpleNamespace(
        cache=SimpleNamespace(get=lambda *_args: signatures),
        hook=hook,
    )

    conftest.pytest_collection_modifyitems(config, items)

    assert [item.nodeid for item in hook.deselected] == ["tests/unit/test_pure.py::test_case"]
    assert [item.nodeid for item in items] == [
        "tests/unit/test_storage.py::test_case",
        "tests/integration/test_api.py::test_case",
        "tests/acceptance/test_flow.py::test_case",
        "tests/unit/test_critical.py::test_case",
        "tests/unit/test_preprocess.py::test_case",
        "tests/unit/test_repo.py::test_case",
        "tests/unit/test_tokens.py::test_case",
        "tests/unit/test_unknown.py::test_case",
        "tests/test_unmarked.py::test_case",
    ]
