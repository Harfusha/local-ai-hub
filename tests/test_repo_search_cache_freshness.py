import os
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def isolated_source_manifest(monkeypatch):
    def manifest(_rag, _workspace, root, paths):
        import hashlib

        result = {}
        for rel in paths:
            path = root / rel
            if Path(rel).is_absolute() or ".." in Path(rel).parts or not path.is_file():
                continue
            data = path.read_bytes()
            result[rel] = (len(data), path.stat().st_mtime_ns, hashlib.sha1(data).hexdigest())
        return result

    monkeypatch.setattr("local_ai_hub.service_repo_search._rag_source_manifest", manifest)

from local_ai_hub.repo_state import RepoStateTracker
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.service_repo_search_lexical import _repo_search_lexical
from local_ai_hub.services import LocalAIServices


def _search_service(tmp_path, _preprocessor):
    config = {
        'server': {'state_dir': str(tmp_path / 'state')},
        'rag': {'extensions': ['.py']},
        'search': {'prefer_git_files': False, 'use_git_grep_fallback': False,
                   'use_ripgrep_if_available': False, 'max_files': 50, 'max_hits': 20},
    }
    services = LocalAIServices.__new__(LocalAIServices)
    services.config = config
    services.learner = None
    services.deterministic = None
    services.code_index = None
    services.preprocessor = None
    services.repo_tools = RepositoryTools(config)
    services.evidence_store = None
    services._repo_cache_state = lambda _root: {'fingerprint': 'rev-1', 'kind': 'test'}
    services._repo_cached = lambda _operation, _root, _params, compute, **_kwargs: compute()
    return services


def test_invalid_project_root_has_client_error_contract(tmp_path):
    result = _repo_search_lexical(
        SimpleNamespace(config={}), str(tmp_path / "missing-root"), "needle",
    )

    assert result["success"] is False
    assert result["error_code"] == "invalid_project_configuration"
    assert result["status_code"] == 400
    assert result["terminal"] is True
    assert result["retryable"] is False


def _service_with_rag_candidates(tmp_path, candidates):
    import threading
    from local_ai_hub.scheduler import AffinityScheduler

    services = _search_service(tmp_path, None)
    # This bare fixture has no app runtime. Use real foreground admission
    # without starting workers or loading any model.
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._auxiliary_foreground_count = 0
    scheduler._foreground_generation = 0
    scheduler._foreground_preempt_hook = None
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._last_foreground_activity = 0.
    services.scheduler = scheduler
    services.config["features"] = {"rag": True, "reranker": False}
    services.config["resilience"] = {
        "repository_search_source_validation_timeout_seconds": 1.5,
        "repository_search_source_validation_max_bytes": 8_000_000,
    }

    class Rag:
        def workspace_id(self, _root):
            return "workspace"

        def require_workspace_root(self, *, workspace, root):
            assert workspace == "workspace"
            assert root == str(tmp_path)

        def has_workspace_chunks(self, *, workspace):
            return workspace == "workspace"

        def search(self, *_args, **_kwargs):
            return {"success": True, "results": candidates, "reranked": False, "fallbacks": []}

        def project_context(self, _root):
            return {}

        def _project_path_decision(self, _root, _target, _context, *, phase, size_bytes):
            assert phase == "search"
            return True, "text"

    from contextlib import nullcontext

    services.rag = Rag()
    services.scheduler = SimpleNamespace(auxiliary_foreground=lambda _deadline: nullcontext(True))
    return services


def test_rag_source_validation_stops_at_aggregate_byte_limit(tmp_path):
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("needle", encoding="utf-8")
    second.write_text("needle", encoding="utf-8")
    candidates = [
        {"path": "first.py", "text": "needle", "chunk_no": 0},
        {"path": "second.py", "text": "needle", "chunk_no": 0},
    ]
    services = _service_with_rag_candidates(tmp_path, candidates)
    services.config["resilience"]["repository_search_source_validation_max_bytes"] = 6

    rows, meta = services._repo_rag_search(str(tmp_path), "needle", 2)

    assert [row["path"] for row in rows] == ["first.py"]
    assert meta["source_validation"] == {
        "complete": False,
        "candidates_checked": 1,
        "bytes_read": 6,
        "limit_bytes": 6,
        "limit_seconds": 1.5,
        "reason": "byte_limit",
    }
    assert meta["degraded"] is True
    assert meta["candidate_freshness"] == "partially_verified"
    assert meta["degradation_reason"] == "source_validation_byte_limit"
    assert services.scheduler._auxiliary_foreground_count == 0
    assert services.scheduler._foreground_generation == 1

    response = services.repo_search(str(tmp_path), "needle workflow", search_mode="hybrid")
    assert response["source_validation"]["complete"] is False
    assert response["candidate_freshness"] == "partially_verified"
    assert response["degradation_reason"] == "source_validation_byte_limit"
    assert services.scheduler._auxiliary_foreground_count == 0
    assert services.scheduler._foreground_generation == 2


def test_rag_source_validation_stops_at_deadline(tmp_path, monkeypatch):
    source = tmp_path / "slow.py"
    source.write_text("needle", encoding="utf-8")
    services = _service_with_rag_candidates(
        tmp_path, [{"path": "slow.py", "text": "needle", "chunk_no": 0}]
    )
    clock = iter((0.0, 0.0, 2.0))
    monkeypatch.setattr("local_ai_hub.services.time.perf_counter", lambda: next(clock))

    rows, meta = services._repo_rag_search(str(tmp_path), "needle", 1)

    assert rows == []
    assert meta["source_validation"]["complete"] is False
    assert meta["source_validation"]["candidates_checked"] == 0
    assert meta["source_validation"]["bytes_read"] == 0
    assert meta["source_validation"]["reason"] == "time_limit"
    assert meta["candidate_freshness"] == "partially_verified"
    assert meta["degradation_reason"] == "source_validation_time_limit"
    assert services.scheduler._auxiliary_foreground_count == 0
    assert services.scheduler._foreground_generation == 1


def test_rag_source_validation_does_not_dispatch_while_background_gpu_lease_is_held(tmp_path, monkeypatch):
    (tmp_path / "source.py").write_text("needle", encoding="utf-8")
    services = _service_with_rag_candidates(
        tmp_path, [{"path": "source.py", "text": "needle", "chunk_no": 0}],
    )
    calls = []
    original = services.rag.search

    def observed(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(services.rag, "search", observed)
    services.scheduler._background_gpu_lease = True
    rows, meta = services._repo_rag_search(str(tmp_path), "needle", 1)
    assert rows == []
    assert meta["success"] is False
    assert meta["error_code"] == "gpu_preemption_unconfirmed"
    assert meta["operation_not_started"] is True
    assert calls == []
    assert services.scheduler._background_gpu_lease is True
    assert services.scheduler._auxiliary_foreground_count == 0
    assert services.scheduler._foreground_generation == 1

    services.scheduler._background_gpu_lease = False
    rows, meta = services._repo_rag_search(str(tmp_path), "needle", 1)
    assert [row["path"] for row in rows] == ["source.py"]
    assert meta["source_validation"]["complete"] is True
    assert len(calls) == 1
    assert services.scheduler._auxiliary_foreground_count == 0
    assert services.scheduler._foreground_generation == 2


def test_search_cache_must_notice_edit_before_fingerprint_ttl(tmp_path):
    class Cache:
        def __init__(self):
            self.values = {}

        def get_or_compute(self, key, compute):
            if key in self.values:
                return self.values[key], True, False
            result = compute()
            self.values[key] = result
            return result, False, False

    source = tmp_path / 'example.py'
    source.write_text('needle_old\n', encoding='utf-8')
    services = _search_service(tmp_path, None)
    del services._repo_cached
    services._touch_project = lambda _root: None
    services.repo_state = RepoStateTracker({'workspace_cache': {'fingerprint_ttl_seconds': 60}})
    services.repo_flight = Cache()
    first = services.repo_search(str(tmp_path), 'needle_old', search_mode='lexical')
    assert first['success'] and first['results'], first
    _assert_search_refreshes(services, tmp_path, source)


def _assert_search_refreshes(services, tmp_path, source):
    warm = services.repo_search(str(tmp_path), 'needle_old', search_mode='lexical')
    assert warm['results'] and warm['cache_hit'] is False, warm
    original = source.stat()
    source.write_text('needle_new\n', encoding='utf-8')
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert source.stat().st_mtime_ns == original.st_mtime_ns
    changed = services.repo_search(str(tmp_path), 'needle_old', search_mode='lexical')
    assert changed['success'] and not changed['results'], changed
    current = services.repo_search(str(tmp_path), 'needle_new', search_mode='lexical')
    assert current['success'] and current['results'], current


def test_search_cache_must_notice_edit_to_ignored_file_if_filesystem_search_reads_it(tmp_path):
    import subprocess
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True, timeout=10)
    (tmp_path / '.gitignore').write_text('ignored.py\n', encoding='utf-8')
    source = tmp_path / 'ignored.py'
    source.write_text('needle_old\n', encoding='utf-8')
    class Cache:
        def __init__(self): self.values = {}
        def get_or_compute(self, key, compute):
            if key in self.values: return self.values[key], True, False
            result = compute()
            self.values[key] = result
            return result, False, False
    services = _search_service(tmp_path, None)
    del services._repo_cached
    services._touch_project = lambda _root: None
    services.repo_state = RepoStateTracker({'workspace_cache': {'fingerprint_ttl_seconds': 60}})
    services.repo_flight = Cache()
    first = services.repo_search(str(tmp_path), 'needle_old', search_mode='lexical')
    assert first['success'] and first['results'], first
    _assert_search_refreshes(services, tmp_path, source)
