"""Run reviewed pytest selectors by file with bounded subprocess concurrency."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


def _selector_parts(root: Path, selector: str) -> tuple[str, str, str] | None:
    parts = selector.split("::")
    if len(parts) < 2 or not all(parts):
        return None
    path = Path(parts[0])
    if path.is_absolute() or path.suffix != ".py" or ".." in path.parts:
        return None
    try:
        if not (root / path).resolve().is_relative_to(root.resolve()) or not (root / path).is_file():
            return None
    except (OSError, ValueError):
        return None
    module = path.with_suffix("").as_posix().replace("/", ".")
    classname = ".".join([module, *parts[1:-1]])
    return path.as_posix(), classname, parts[-1]


def _case_matches(case: ET.Element, classname: str, name: str) -> bool:
    actual = case.get("name") or ""
    return case.get("classname") == classname and (actual == name or actual.startswith(name + "["))


def _run_file(root: Path, selectors: list[str], parts: dict[str, tuple[str, str, str]]) -> dict[str, str]:
    with tempfile.TemporaryDirectory(prefix="hub-behavioral-") as directory:
        report = Path(directory) / "pytest.xml"
        command = [sys.executable, "-B", "-m", "pytest", "-q", "-o", "addopts=", "-o", "xfail_strict=true",
                   "-p", "no:cacheprovider", f"--rootdir={root}", f"--junitxml={report}", *selectors]
        environment = os.environ.copy()
        environment.pop("PYTEST_ADDOPTS", None)
        try:
            completed = subprocess.run(command, cwd=root, env=environment, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.STDOUT, timeout=180, check=False)
            if completed.returncode not in (0, 1):
                return dict.fromkeys(selectors, "failed")
            if report.stat().st_size > 16 * 1024 * 1024:
                return dict.fromkeys(selectors, "invalid_report")
            cases = list(ET.parse(report).iter("testcase"))
        except (OSError, subprocess.SubprocessError, ET.ParseError):
            return dict.fromkeys(selectors, "report_unavailable")
        if not cases or any(not any(_case_matches(case, parts[s][1], parts[s][2]) for s in selectors)
                            for case in cases):
            return dict.fromkeys(selectors, "not_passed")
        outcomes = {}
        for selector in selectors:
            matching = [case for case in cases if _case_matches(case, parts[selector][1], parts[selector][2])]
            if not matching or any(case.find("skipped") is not None for case in matching):
                outcomes[selector] = "not_passed"
            elif any(case.find(tag) is not None for case in matching for tag in ("failure", "error")):
                outcomes[selector] = "failed"
            else:
                outcomes[selector] = "passed"
        if completed.returncode == 1 and all(value == "passed" for value in outcomes.values()):
            return dict.fromkeys(selectors, "failed")
        return outcomes


def run_behavioral_selectors(root: Path, selectors: Iterable[str]) -> dict[str, str]:
    """Return deterministic per-selector outcomes; callers bind them to a candidate."""
    root = root.resolve()
    requested = sorted(set(selectors))
    parts = {}
    groups: dict[str, list[str]] = defaultdict(list)
    outcomes = {}
    for selector in requested:
        parsed = _selector_parts(root, selector)
        if parsed is None:
            outcomes[selector] = "not_passed"
            continue
        parts[selector] = parsed
        groups[parsed[0]].append(selector)
    # Large HTTP test files can exceed the per-process deadline even when
    # individual selectors pass. Keep each subprocess bounded.
    batches = [group[start:start + 6]
               for _, group in sorted(groups.items())
               for start in range(0, len(group), 6)]
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(_run_file, root, batch, parts) for batch in batches]
        for future in futures:
            outcomes.update(future.result())
    return {selector: outcomes[selector] for selector in requested}
