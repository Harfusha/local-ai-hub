import pytest
import threading

from local_ai_hub.services import LocalAIServices


_ROUTE_DIGEST = 'a' * 64


@pytest.fixture(autouse=True)
def _qualified_embedding_route_for_service_tests(monkeypatch):
    def route(config, *, operation, language=None):
        models = config['models']
        return {
            'operation': operation,
            'model': models['embedding'],
            'backend': models['embedding_backend'],
            'device': models['embedding_device'],
            'model_digest': models['embedding_digest'],
            'language': language,
        }

    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        route,
    )


class Cache:
    def __init__(self): self.values = {}
    def get_many(self, keys): return {key: self.values[key] for key in keys if key in self.values}
    def set_many(self, values): self.values.update(values)


class Embedder:
    def __init__(self):
        self.space = 'space-a'
        self.calls = 0
        self.uncertain = False
        self.config = None
    def embedding_space_id(self): return self.space
    def _result(self, texts, model_digest):
        self.calls += 1
        value = 1.0 if self.space == 'space-a' else 2.0
        models = self.config['models']
        result = {'success': True, 'model': models['embedding'],
                  'backend': models['embedding_backend'], 'device': models['embedding_device'],
                  'model_digest': model_digest, 'embedding_space_id': self.space,
                  'embedding_dimension': 2, 'embeddings': [[value, 1.0] for _ in texts]}
        if self.uncertain: result['outcome_unknown'] = True
        return result
    def encode_qualified(self, texts, *, expected_model_digest, **_kwargs):
        assert expected_model_digest == self.config['models']['embedding_digest']
        return self._result(texts, expected_model_digest)


def _service():
    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {'models': {
        'embedding_backend': 'sentence-transformers', 'embedding': 'same-name',
        'embedding_device': 'cpu', 'embedding_digest': _ROUTE_DIGEST,
    }, 'cache': {'embeddings': True}}
    service.embedding_cache = Cache()
    service.embedding_cache_enabled = True
    service.embeddings = Embedder()
    service.embeddings.config = service.config
    return service


def _qualified_embed(service, texts, *args, **kwargs):
    operation = "query" if kwargs.get("query") is True else "document"
    return service.embed(texts, *args, _embedding_operation=operation, **kwargs)


def test_embedding_service_does_not_reuse_vectors_across_embedding_spaces():
    service = _service()
    first = _qualified_embed(service, ['same input'])
    service.embeddings.space = 'space-b'
    second = _qualified_embed(service, ['same input'])
    assert first['embedding_space_id'] == 'space-a'
    assert second['embedding_space_id'] == 'space-b', second
    assert second['embeddings'] == [[2.0, 1.0]] and service.embeddings.calls == 2


@pytest.mark.parametrize(('field', 'other_value'), [
    ('model_digest', 'b' * 64),
    ('backend', 'openvino'),
    ('model', 'different-name'),
    ('device', 'cuda'),
])
def test_embedding_service_rejects_runtime_identity_mismatch_without_vectors(field, other_value):
    service = _service()
    original_encode = service.embeddings.encode_qualified

    def mismatched_encode(*args, **kwargs):
        result = original_encode(*args, **kwargs)
        result[field] = other_value
        return result

    service.embeddings.encode_qualified = mismatched_encode
    result = _qualified_embed(service, ['input'])

    assert result['success'] is False
    assert result['error_code'] == 'embedding_route_identity_changed'
    assert 'embeddings' not in result
    assert service.embedding_cache.values == {}


def test_openvino_cold_load_timeout_does_not_block_request_thread():
    service = _service()
    service.config['models']['embedding_backend'] = 'openvino'
    started = threading.Event()
    finish = threading.Event()

    def slow_encode(texts, *, expected_model_digest, **_kwargs):
        started.set()
        assert finish.wait(3.0)
        result = service.embeddings._result(texts, expected_model_digest)
        result['embeddings'] = [[1.0, 0.0] for _ in texts]
        return result

    service.embeddings.encode_qualified = slow_encode
    try:
        result = _qualified_embed(service, ['cold query'], query=True, wait_timeout=0.05)
        assert result['success'] is False
        assert result['timed_out'] is True
        assert result['retryable'] is True
        assert started.wait(1.0)
    finally:
        finish.set()
    from local_ai_hub.service_repository import _EMBEDDING_LOAD_CAPACITY
    assert _EMBEDDING_LOAD_CAPACITY.acquire(timeout=1.0)
    _EMBEDDING_LOAD_CAPACITY.release()
    warmed = _qualified_embed(service, ['cold query'], query=True, wait_timeout=2.0)
    assert warmed['success'] is True, warmed
    assert warmed['embeddings'] == [[1.0, 0.0]]


def test_service_uses_model_cache_without_reserving_gpu(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.embeddings import EmbeddingModel

    service = _service()
    service.config['server'] = {'state_dir': str(tmp_path)}
    first_digest, second_digest = _ROUTE_DIGEST, 'b' * 64
    model = EmbeddingModel(service.config)
    first_identity = 'sentence-transformers:cuda:same-name'
    second_identity = 'sentence-transformers:cpu:same-name'
    model.active_backend = 'sentence-transformers'
    model._loaded_model_name = 'same-name'
    model._model = object()
    service.config['models']['embedding_device'] = 'cuda'
    service.config['models']['embedding_digest'] = first_digest
    model.active_device = 'cuda'
    model._active_cache_identity = first_identity
    model._snapshot_pin = SimpleNamespace(digest=first_digest)
    model._remember_dimension(first_identity, 2, persist=False)
    first_key = model._embedding_cache_key(first_identity, False, 'cached')
    model.cache.set(first_key, {'identity': first_identity, 'dimension': 2, 'vector': [1.0, 2.0]})

    service.config['models']['embedding_device'] = 'cpu'
    service.config['models']['embedding_digest'] = second_digest
    model.device = 'cpu'
    model.active_device = 'cpu'
    model._active_cache_identity = second_identity
    model._snapshot_pin = SimpleNamespace(digest=second_digest)
    model._remember_dimension(second_identity, 2, persist=False)
    second_key = model._embedding_cache_key(second_identity, False, 'cached')
    model.cache.set(second_key, {'identity': second_identity, 'dimension': 2, 'vector': [3.0, 4.0]})
    monkeypatch.setattr(model, '_claim_embedding_gpu', lambda: pytest.fail('cached input requested GPU'))
    service.embeddings = model

    second = _qualified_embed(service, ['cached'])
    assert second['success'] is True and second['embeddings'] == [[3.0, 4.0]], second
    assert second['cache_hits'] == 1 and second['embedding_space_id'] == model.embedding_space_id()

    service.config['models']['embedding_device'] = 'cuda'
    service.config['models']['embedding_digest'] = first_digest
    model.device = 'cuda'
    model.active_device = 'cuda'
    model._active_cache_identity = first_identity
    model._snapshot_pin = SimpleNamespace(digest=first_digest)
    first = _qualified_embed(service, ['cached'])
    assert first['success'] is True and first['embeddings'] == [[1.0, 2.0]], first
    assert first['cache_hits'] == 1 and first['embedding_space_id'] != second['embedding_space_id']


@pytest.mark.parametrize('backend', ['sentence-transformers', 'openvino'])
@pytest.mark.parametrize('flag', [
    'outcome_unknown', 'timed_out', 'cancelled', 'preempted',
    'cleanup_unconfirmed', '_lah_partial_response', 'in_progress',
    'output_truncated', 'partial',
])
def test_embedding_service_never_caches_unknown_outcome(backend, flag):
    service = _service()
    service.config['models']['embedding_backend'] = backend
    original_encode = service.embeddings.encode_qualified
    def uncertain_encode(*args, **kwargs):
        return {**original_encode(*args, **kwargs), flag: True}
    service.embeddings.encode_qualified = uncertain_encode
    result = _qualified_embed(service, ['input'])
    assert result.get(flag) is True and result['success'] is False, result
    assert 'embeddings' not in result
    assert service.embedding_cache.values == {}


@pytest.mark.parametrize('cache_enabled', [True, False])
def test_ollama_scheduler_unknown_outcome_is_not_cached(cache_enabled):
    service = _service()
    service.config['models']['embedding_backend'] = 'ollama'
    service.embedding_cache_enabled = cache_enabled

    class Scheduler:
        def submit(self, *_args, **_kwargs):
            return {'success': True, 'outcome_unknown': True, 'embeddings': [[1.0, 1.0]]}

    service.scheduler = Scheduler()
    result = _qualified_embed(service, ['input'])
    assert result['outcome_unknown'] is True and result['success'] is False
    assert 'embeddings' not in result
    assert service.embedding_cache.values == {}


def test_ollama_partial_backend_response_is_not_cached():
    service = _service()
    service.config['models']['embedding_backend'] = 'ollama'

    class Runtime:
        def request(self, *_args):
            return {'partial': True, 'embeddings': [[1.0, 1.0]]}

    class Scheduler:
        def submit(self, *_args, execute, **_kwargs):
            return execute()

    service.runtime = Runtime()
    service.scheduler = Scheduler()
    result = _qualified_embed(service, ['input'])
    assert result['partial'] is True and result['success'] is False
    assert 'embeddings' not in result and service.embedding_cache.values == {}
