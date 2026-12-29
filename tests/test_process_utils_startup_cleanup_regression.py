"""A failed capture-thread start must clean up the child it already owns."""

import sys
import threading

import pytest

from local_ai_hub import process_utils


@pytest.mark.parametrize("failed_thread", ["run-hidden-stdout", "run-hidden-stderr", "run-hidden-stdin"])
def test_capture_thread_start_failure_reaps_owned_child(monkeypatch, failed_thread):
    children = []
    launch = process_utils.popen_managed
    start = threading.Thread.start

    def track_child(*args, **kwargs):
        child = launch(*args, **kwargs)
        children.append(child)
        return child

    def fail_selected_start(thread):
        if thread.name == failed_thread:
            raise RuntimeError("injected thread startup failure")
        return start(thread)

    monkeypatch.setattr(process_utils, "popen_managed", track_child)
    monkeypatch.setattr(threading.Thread, "start", fail_selected_start)
    try:
        with pytest.raises(RuntimeError, match="injected thread startup failure"):
            process_utils.run_hidden(
                [sys.executable, "-c", "import time; time.sleep(10)"],
                capture_output=True, input=b"fixture", timeout=15,
            )
        assert len(children) == 1
        assert children[0].returncode is not None
        assert all(stream is None or stream.closed for stream in (
            children[0].stdin, children[0].stdout, children[0].stderr,
        ))
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            process_utils._release_process_job(child)
