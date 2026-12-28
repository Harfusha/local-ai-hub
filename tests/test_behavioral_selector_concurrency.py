"""Grouped behavioral selectors respect the subprocess concurrency limit."""

from threading import Barrier, Lock

from tools import behavioral_selector_runner as runner


def test_selectors_are_bounded_and_results_remain_ordered(tmp_path, monkeypatch):
    lock, first_pair = Lock(), Barrier(2)
    state = {"active": 0, "peak": 0}

    def run_file(_root, selectors, _parts):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        try:
            if selectors[0].startswith(("test_a.", "test_b.")):
                first_pair.wait(timeout=5)
            return dict.fromkeys(selectors, "passed")
        finally:
            with lock:
                state["active"] -= 1

    selectors = []
    for name in ("a", "b", "c"):
        (tmp_path / f"test_{name}.py").write_text("", encoding="utf-8")
        selectors.append(f"test_{name}.py::test_operation")
    monkeypatch.setattr(runner, "_run_file", run_file)
    result = runner.run_behavioral_selectors(tmp_path, selectors)
    assert state["peak"] == 2
    assert list(result) == sorted(selectors)
    assert set(result.values()) == {"passed"}


def test_large_file_is_split_into_bounded_selector_batches(tmp_path, monkeypatch):
    (tmp_path / "test_large.py").write_text("", encoding="utf-8")
    selectors = [f"test_large.py::test_case_{number:02}" for number in range(17)]
    batches = []

    def run_file(_root, group, _parts):
        batches.append(group)
        return dict.fromkeys(group, "passed")

    monkeypatch.setattr(runner, "_run_file", run_file)
    result = runner.run_behavioral_selectors(tmp_path, selectors)
    assert sorted(map(len, batches)) == [5, 6, 6]
    assert set(result) == set(selectors)
    assert set(result.values()) == {"passed"}
