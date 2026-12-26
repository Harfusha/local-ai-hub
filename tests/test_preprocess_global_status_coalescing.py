from concurrent.futures import ThreadPoolExecutor
import threading
import time
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_concurrent_global_status_shares_snapshot_and_respects_invalidation(tmp_path, monkeypatch):
    config = {'server': {'state_dir': str(tmp_path / 'state')},
              'preprocessing': {'enabled': False, 'fs_watcher_enabled': False}}
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, None, SimpleNamespace(), scheduler, None, RepositoryTools(config))
    original = pre._connect
    calls = []
    try:
        pre.status()
        # Count actual database opens for a cold snapshot.
        def connect():
            calls.append(threading.get_ident())
            time.sleep(0.03)
            return original()

        monkeypatch.setattr(pre, '_connect', connect)
        pre._invalidate_status_cache()
        pre.status()
        cold_calls = len(calls)
        assert cold_calls > 0
        calls.clear()
        pre._invalidate_status_cache()
        barrier = threading.Barrier(8)

        def read():
            barrier.wait(timeout=5)
            return pre.status()['snapshot_at']

        with ThreadPoolExecutor(max_workers=8) as pool:
            samples = list(pool.map(lambda _: read(), range(8)))
        assert len(set(samples)) == 1
        assert len(calls) == cold_calls
        pre._invalidate_status_cache()
        pre.status()
        assert len(calls) == cold_calls * 2

        # An update during a snapshot must not publish that old result into
        # the replacement cache generation.
        entered, release = threading.Event(), threading.Event()
        def blocked_connect():
            if not entered.is_set():
                entered.set()
                assert release.wait(timeout=5)
            return connect()

        monkeypatch.setattr(pre, '_connect', blocked_connect)
        pre._invalidate_status_cache()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(pre.status)
            assert entered.wait(timeout=5)
            pre._invalidate_status_cache()
            release.set()
            pending.result(timeout=5)
        count = len(calls)
        pre.status()
        assert len(calls) > count
    finally:
        pre.close()
