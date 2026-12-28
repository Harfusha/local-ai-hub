import threading

import pytest

from local_ai_hub.benchmark import run_isolated_measurements


def test_isolated_measurements_reject_overlap_and_release_after_failure():
    entered = threading.Event()
    release = threading.Event()
    errors = []

    def operation():
        entered.set()
        assert release.wait(5)
        raise ValueError("fixture failure")

    def worker():
        try:
            run_isolated_measurements(operation, workload_id="a", environment_id="test")
        except ValueError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=worker)
    thread.start()
    try:
        assert entered.wait(5)
        with pytest.raises(RuntimeError, match="another isolated benchmark"):
            run_isolated_measurements(lambda: None, workload_id="b", environment_id="test")
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert errors == ["fixture failure"]
    result = run_isolated_measurements(
        lambda: {"tokens_generated": 2}, workload_id="c", environment_id="test",
        warmups=0, repeats=1,
    )
    assert result["tokens_total"] == 4
