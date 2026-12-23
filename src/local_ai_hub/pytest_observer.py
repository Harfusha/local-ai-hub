"""Opt-in pytest observation plugin for the Hub command runner."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from .repo_knowledge_assertions import _read_test_source
from .evidence import _evidence_path_under_root

_LIMIT = 512
_PROPERTY = "local_ai_hub_test_identity"
_TRUNCATED = "local_ai_hub_test_truncated"


def _identity(root: Path, path: Path, symbol: str) -> dict | None:
    try:
        relative = path.resolve(strict=True).relative_to(root).as_posix()
        if not relative.endswith(".py") or (symbol and not re.fullmatch(
            r"(?:[A-Za-z_]\w*\.)?test_\w+", symbol, re.ASCII
        )):
            return None
        source = _evidence_path_under_root(str(root), relative, strict=True)
        if source is None or not source.is_file():
            return None
        data = _read_test_source(root, relative, source)
        if data is None:
            return None
        return {"path": relative, "symbol": symbol, "source_digest": data["file_sha256"]}
    except (OSError, ValueError):
        return None


class _Observer:
    def __init__(self, config, root: Path, destination: Path):
        self.config, self.root, self.destination = config, root, destination
        self.identities = {}
        self.outcomes = {}
        self.truncated = False
        self.source_cache = {}

    def pytest_collection_modifyitems(self, items):
        for item in items[:_LIMIT]:
            name = getattr(item, "originalname", None) or item.name
            cls = getattr(item, "cls", None)
            symbol = f"{cls.__name__}.{name}" if cls else name
            path = Path(item.path)
            if path not in self.source_cache:
                self.source_cache[path] = _identity(self.root, path, "")
            base = self.source_cache[path]
            identity = {**base, "symbol": symbol} if base else None
            if identity:
                self.identities[item.nodeid] = identity
            else:
                self.truncated = True
        self.truncated |= len(items) > _LIMIT

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item, call):
        result = yield
        report = result.get_result()
        identity = self.identities.get(item.nodeid)
        if identity:
            report.user_properties.append((_PROPERTY, identity))
        if self.truncated:
            report.user_properties.append((_TRUNCATED, True))

    def pytest_runtest_logreport(self, report):
        self.truncated |= any(key == _TRUNCATED and value is True for key, value in report.user_properties)
        identity = next((value for key, value in report.user_properties if key == _PROPERTY), None)
        if not isinstance(identity, dict):
            return
        if report.nodeid not in self.outcomes and len(self.outcomes) >= _LIMIT:
            self.truncated = True
            return
        entry = self.outcomes.setdefault(report.nodeid, {"identity": identity, "phases": {}})
        outcome = report.outcome
        if hasattr(report, "wasxfail"):
            outcome = "xfailed" if report.skipped else "xpassed" if report.passed else "failed"
        entry["phases"][report.when] = outcome

    def pytest_sessionfinish(self, session, exitstatus):
        if hasattr(self.config, "workerinput"):
            return
        grouped = {}
        current_sources = {}
        for entry in self.outcomes.values():
            identity, phases = entry["identity"], entry["phases"]
            path = identity["path"]
            if path not in current_sources:
                current_sources[path] = _identity(self.root, self.root / path, "")
            current = current_sources[path]
            if not current or current["source_digest"] != identity["source_digest"]:
                self.truncated = True
                continue
            values = set(phases.values())
            status = ("failed" if "failed" in values else "xfailed" if "xfailed" in values
                      else "skipped" if "skipped" in values else "xpassed" if "xpassed" in values
                      else "passed" if phases.get("call") == "passed" and phases.get("teardown") == "passed"
                      else "unknown")
            key = (identity["path"], identity["symbol"], identity["source_digest"])
            row = grouped.setdefault(key, {**identity, "counts": {}})
            row["counts"][status] = row["counts"].get(status, 0) + 1
        payload = {"schema": "hub_pytest_observation.v1", "truncated": self.truncated,
                   "tests": list(grouped.values())}
        try:
            self.destination.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        except OSError:
            pass


def pytest_configure(config):
    destination = os.environ.get("LOCAL_AI_HUB_PYTEST_REPORT")
    root = os.environ.get("LOCAL_AI_HUB_PYTEST_ROOT")
    if destination and root:
        config.pluginmanager.register(_Observer(config, Path(root).resolve(), Path(destination)),
                                      "local-ai-hub-test-observer")
