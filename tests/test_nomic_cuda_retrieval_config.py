"""Offline exact Nomic CUDA config and physical index namespace boundaries."""
from __future__ import annotations

from copy import deepcopy
from pathlib import PureWindowsPath
import stat
from types import SimpleNamespace

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_retrieval_config import (
    NOMIC_CPU_PROFILE,
    NOMIC_CPU_RECEIPT_SCHEMA,
    NOMIC_CPU_RUNTIME_ROSTER_SHA,
    nomic_cuda_index_filename,
    nomic_cuda_owner_config,
    nomic_cuda_retrieval_declared,
    nomic_cuda_retrieval_space_id,
    nomic_cuda_runtime_fingerprint,
    nomic_cpu_owner_config,
    nomic_cpu_retrieval_space_id,
    nomic_cpu_runtime_fingerprint,
    nomic_shadow_candidate_identity,
    nomic_shadow_candidate_space_id,
    parse_nomic_cpu_runtime_receipt,
    _digest,
)
from local_ai_hub import rag_storage


def configured_nomic():
    url = "http://127.0.0.1:19001"
    return {
        "server": {"state_dir": r"C:\AI\synthetic-state", "port": 11435,
                   "ollama_url": "http://127.0.0.1:11434"},
        "mcp_http": {"port": 11436},
        "models": {"embedding": NOMIC_V2_MOE_MODEL, "embedding_backend": "llama_cpp",
                   "embedding_device": "cuda:0", "embedding_digest": NOMIC_Q5_SHA256,
                   "embedding_url": url, "embedding_normalized": True,
                   "embedding_dimension": 256, "embedding_input_protocol": nomic_input_protocol_id(256),
                   "allow_hf_downloads": False, "fast_code": "synthetic-foreground"},
        "cpu_retrieval": {"embedding_dimension": 256, "embedding_max_seq_length": 512,
                          "embedding_batch_size": 64},
        "llama_cpp": {"mode": "on", "models": {"synthetic-foreground": {"url": "http://127.0.0.1:19002"}},
                      "managed_model_logicals": ["synthetic-foreground"]},
        "_preprocessing_cuda": {"model_dir": r"C:\AI\synthetic-foreground",
                                "url": "http://127.0.0.1:19003"},
        "nomic_retrieval": {"enabled": True, "model_dir": r"C:\AI\synthetic-models", "url": url},
        "rag": {"chunk_chars": 512},
    }


def test_projection_does_not_replace_main_models_or_state():
    original = configured_nomic()
    before = deepcopy(original)
    projected = nomic_cuda_owner_config(original)
    assert original == before
    assert projected is not original and projected["models"] is not original["models"]
    assert projected["models"]["fast_code"] == original["models"]["fast_code"]
    assert projected["server"]["state_dir"] == original["server"]["state_dir"]
    assert original["llama_cpp"]["managed_model_logicals"] == ["synthetic-foreground"]
    assert "_preprocessing_cuda" in original and "_preprocessing_cuda" not in projected
    dedicated = projected["llama_cpp"]
    assert dedicated["managed_model_logicals"] == [NOMIC_V2_MOE_MODEL]
    assert set(dedicated["models"]) == {NOMIC_V2_MOE_MODEL}
    assert (dedicated["fallback_to_ollama"], dedicated["managed_with_ollama"],
            dedicated["allow_cpu_fallback"]) == (False, False, False)
    entry = dedicated["models"][NOMIC_V2_MOE_MODEL]
    assert (entry["context_length"], entry["parallel"], entry["batch_size"], entry["ubatch_size"],
            entry["gpu_layers"], entry["threads"], entry["threads_batch"], entry["flash_attention"],
            entry["cache_type_k"], entry["cache_type_v"], entry["pooling"],
            entry["embd_normalize"], entry["cache_ram"], entry["spec_type"]) == (
                512, 1, 512, 512, 99, 2, 2, "on", "f16", "f16", "mean", 2, 0, "none")


def test_exact_space_stable_across_transport_not_profiles():
    config = configured_nomic()
    space = nomic_cuda_retrieval_space_id(config)
    runtime = nomic_cuda_runtime_fingerprint()
    before = rag_storage.rag_index_fingerprint(config)
    moved = deepcopy(config)
    moved["nomic_retrieval"]["model_dir"] = r"D:\Other\synthetic-models"
    moved["nomic_retrieval"]["url"] = moved["models"]["embedding_url"] = "http://127.0.0.1:19004"
    assert nomic_cuda_retrieval_space_id(moved) == space
    assert rag_storage.rag_index_fingerprint(moved) == before
    assert nomic_cuda_runtime_fingerprint() == runtime
    assert len({space, runtime, before}) == 3 and all(len(x) == 64 for x in (space, runtime, before))
    assert nomic_cuda_index_filename(before) == f"rag-nomic-q5-d256-{before}.sqlite3"
    changed = deepcopy(config)
    changed["rag"]["chunk_chars"] += 1
    assert rag_storage.rag_index_fingerprint(changed) != before
    assert nomic_cuda_retrieval_space_id(changed) == space
    disabled = deepcopy(config)
    disabled["nomic_retrieval"] = {"enabled": False}
    absent = deepcopy(disabled)
    del absent["nomic_retrieval"]
    assert not nomic_cuda_retrieval_declared(disabled) and not nomic_cuda_retrieval_declared(absent)
    assert rag_storage.rag_index_fingerprint(disabled) == rag_storage.rag_index_fingerprint(absent)
    with pytest.raises(ValueError):
        nomic_cuda_retrieval_space_id(absent)


def cpu_config():
    config = configured_nomic()
    config["models"].update(embedding_device="cpu")
    config["nomic_cpu_retrieval"] = {
        "enabled": True, "model_dir": r"C:\AI\synthetic-models",
        "url": "http://127.0.0.1:19005", "runtime_fingerprint": "a" * 64,
        "cpu_capabilities_sha256": "c" * 64,
        "host_fingerprint": "b" * 64,
    }
    return config


def test_cpu_store_preserves_legacy_and_binds_the_portable_space(tmp_path):
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.nomic_retrieval_config import nomic_cpu_index_filename

    cfg = cpu_config()
    del cfg["nomic_retrieval"]
    cfg["server"]["state_dir"] = str(tmp_path)
    legacy = tmp_path / "rag.sqlite3"
    legacy.write_bytes(b"untouched legacy index")
    store = rag_storage.RAGStorageMixin(cfg)
    fp = store.index_fingerprint
    assert store.db_path == tmp_path / nomic_cpu_index_filename(fp)
    assert store.db_path.is_file() and store._nomic_namespace_selected
    assert legacy.read_bytes() == b"untouched legacy index"
    model = SimpleNamespace(config=cfg, model_name=NOMIC_V2_MOE_MODEL)
    assert EmbeddingModel.embedding_space_id(model) == nomic_cpu_retrieval_space_id(cfg)
    cfg["nomic_cpu_retrieval"]["host_fingerprint"] = "e" * 64
    assert rag_storage.rag_index_fingerprint(cfg) == fp
    for field in ("runtime_fingerprint", "cpu_capabilities_sha256"):
        changed = deepcopy(cfg)
        changed["nomic_cpu_retrieval"][field] = "f" * 64
        assert rag_storage.rag_index_fingerprint(changed) != fp
    del cfg["nomic_cpu_retrieval"]
    with pytest.raises(RuntimeError, match="namespace changed"):
        store._connect()


def test_conflicting_declarations_fail_before_storage(tmp_path):
    cfg = cpu_config()
    cfg["server"]["state_dir"] = str(tmp_path / "unused")
    with pytest.raises(ValueError, match="cannot both be enabled"):
        rag_storage.RAGStorageMixin(cfg)
    assert not list(tmp_path.iterdir())


def test_cpu_owner_accepts_only_the_dedicated_cpu_projection(monkeypatch, tmp_path):
    import threading
    from local_ai_hub import nomic_managed_owner as native
    from local_ai_hub.nomic_managed_preset import managed_nomic_embedding_space

    cfg = cpu_config()
    del cfg["nomic_retrieval"]
    cfg["server"]["state_dir"] = str(tmp_path)
    before = deepcopy(cfg)
    projected = nomic_cpu_owner_config(cfg)
    scheduler = SimpleNamespace(background_cpu_lease_current=lambda *_: True)
    lease = native.NomicCpuCapacityLease(scheduler, "a" * 32, "test", 1024, 4,
                                         "a" * 32, threading.Event())
    monkeypatch.setattr(native, "observe_nomic_cpu_runtime", lambda _: {"root": tmp_path})
    monkeypatch.setattr(native.NomicManagedOwner, "_route_model_dir", lambda *_: tmp_path)
    with pytest.raises(ValueError, match="backend"):
        native.LlamaCppManagedRuntime(projected)
    owner = native.NomicManagedOwner(projected, lease)
    assert owner.cpu_selected and not owner.cuda_selected
    assert owner.preset.url == cfg["nomic_cpu_retrieval"]["url"]
    assert projected["models"]["embedding_url"] == owner.preset.url
    assert projected["cpu_retrieval"]["embedding_batch_size"] == 8
    assert cfg == before
    with pytest.raises(ValueError):
        managed_nomic_embedding_space(projected, owner.preset)
    for table, field, invalid in (
        ("models", "embedding_url", cfg["models"]["embedding_url"]),
        ("cpu_retrieval", "embedding_batch_size", 64),
        ("cpu_retrieval", "embedding_max_seq_length", 513),
        ("nomic_cpu_retrieval", "enabled", False),
    ):
        changed = deepcopy(projected)
        changed[table][field] = invalid
        with pytest.raises((ValueError, native.NomicOwnerError)):
            native.NomicManagedOwner(changed, lease)


def test_cpu_profile_has_separate_namespace_and_measured_cpu_only_settings():
    config = cpu_config()
    projected = nomic_cpu_owner_config(config)
    entry = projected["llama_cpp"]["models"][NOMIC_V2_MOE_MODEL]
    assert projected["llama_cpp"]["backend"] == "cpu"
    assert (entry["context_length"], entry["parallel"], entry["batch_size"], entry["ubatch_size"],
            entry["threads"], entry["threads_batch"], entry["gpu_layers"]) == (512, 1, 512, 512, 4, 4, 0)
    assert "flash_attention" not in entry
    cpu_space = nomic_cpu_retrieval_space_id(config)
    config["nomic_cpu_retrieval"]["host_fingerprint"] = "c" * 64
    assert nomic_cpu_retrieval_space_id(config) == cpu_space
    config["nomic_cpu_retrieval"]["cpu_capabilities_sha256"] = "d" * 64
    assert nomic_cpu_retrieval_space_id(config) != cpu_space
    with pytest.raises(ValueError):
        nomic_cuda_owner_config(config)


def _cpu_runtime_receipt():
    modules = [{"filename": "llama-server.exe", "sha256": "1" * 64}]
    closure = _digest(modules)
    manifest = "2" * 64
    engine, build = "3" * 64, "b1384000"
    return {
        "schema": NOMIC_CPU_RECEIPT_SCHEMA, "receipt_id": "runtime-receipt-1",
        "model_digest": NOMIC_Q5_SHA256, "engine_sha256": engine, "build": build,
        "loaded_modules": modules, "runtime_closure_sha256": closure,
        "runtime_manifest_sha256": manifest, "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
        "runtime_fingerprint": nomic_cpu_runtime_fingerprint(engine, build, closure, manifest),
        "host_fingerprint": "4" * 64, "cpu_capabilities_sha256": "c" * 64,
        "owner_pid": 1234,
        "process_generation": "5" * 32, "launch_receipt_id": "launch-1",
        "capacity_lease_receipt_id": "lease-1", "cleanup_receipt_id": "cleanup-1",
        "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
        "dimension": 256, "normalized": True,
        "input_protocol": nomic_input_protocol_id(256),
        "owner_started": True, "cleanup_confirmed": True,
    }


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("change", ["none", "expired", "cancelled", "runtime", "lease", "host", "busy", "unconfirmed"])
def test_cpu_rechecks_publication_after_cleanup(monkeypatch, split, change):
    from contextlib import contextmanager, nullcontext
    import threading
    import time
    from local_ai_hub import auxiliary_execution as auxiliary, request_budget
    from local_ai_hub import nomic_candidate_execution as execution, nomic_managed_owner as native
    from local_ai_hub import nomic_managed_retrieval as managed
    from local_ai_hub.priority_gate import CooperativePriorityGate

    cfg = cpu_config()
    del cfg["nomic_retrieval"]
    receipt = _cpu_runtime_receipt()
    cfg["nomic_cpu_retrieval"]["runtime_fingerprint"] = receipt["runtime_fingerprint"]
    runtime = dict(receipt)
    route = dict(runtime, operation="document", language="cs", qualification_id="q-doc",
                 paired_qualification_id="q-query", embedding_space_id=nomic_cpu_retrieval_space_id(cfg),
                 host_fingerprint="e" * 64, cpu_runtime_manifest_sha256=receipt["runtime_manifest_sha256"])
    lease = SimpleNamespace(lost=threading.Event(), lease_id=receipt["capacity_lease_receipt_id"],
                            generation=receipt["process_generation"])
    lease.current = lambda: not lease.lost.is_set()
    lease.release = lambda **_: lease.lost.set()
    cancel = threading.Event()
    incumbent = object() if change == "busy" else None
    embedder = SimpleNamespace(config=cfg, model_name=NOMIC_V2_MOE_MODEL, backend="llama_cpp", device="cpu",
                               _cpu_gate=CooperativePriorityGate(), _encoder_lock=threading.Lock(),
                               _model=None, _nomic_cpu_scheduler=object(), _nomic_candidate_owner=incumbent,
                               _nomic_candidate_active=incumbent is not None)

    class Owner:
        def __init__(self, *_):
            self._receipt = dict(device="cpu", model_digest=NOMIC_Q5_SHA256, build_info="fixture",
                                 embedding_execution_protocol=native.NOMIC_OWNED_EXECUTION_PROTOCOL)

        @contextmanager
        def admitted_session(self, *_):
            yield
            if change == "unconfirmed":
                self.cpu_runtime_receipt = None
                return
            lease.lost.set()
            self.cpu_runtime_receipt = dict(receipt)
            if change == "cancelled":
                cancel.set()
            if change == "lease":
                self.cpu_runtime_receipt["capacity_lease_receipt_id"] = "other"
            if change == "host":
                self.cpu_runtime_receipt["host_fingerprint"] = "b" * 64

        def document_token_count(self, *_args, **_kwargs):
            return 512

        def embed(self, *_args, **_kwargs):
            return dict(self._receipt, success=True, embedding_backend="llama_cpp", embedding_device="cpu",
                        embeddings=[[1.0] + [0.0] * 255])

    def splitter(texts, fits, *, require_fit):
        assert require_fit and fits(texts[0])
        return texts

    monkeypatch.setattr(managed, "qualified_nomic_retrieval_route",
                        lambda *_a, **_k: None if lease.lost.is_set() and change == "expired" else route)
    monkeypatch.setattr(native, "NomicManagedOwner", Owner)
    monkeypatch.setattr(native.NomicCpuCapacityLease, "acquire", lambda *_a, **_k: lease)
    monkeypatch.setattr(native, "observe_nomic_cpu_runtime", lambda _: runtime)
    monkeypatch.setattr(native, "nomic_cpu_runtime_files_current", lambda _: change != "runtime")
    monkeypatch.setattr(execution, "os", SimpleNamespace(path=execution.os.path, getpid=execution.os.getpid,
                                                        stat=lambda _: SimpleNamespace(st_size=1)))
    monkeypatch.setattr(request_budget, "current_execution_budget", lambda: SimpleNamespace(
        deadline=SimpleNamespace(deadline=time.monotonic() + 30), check=lambda _: None))
    monkeypatch.setattr(auxiliary, "auxiliary_preflight", lambda *_a, **_k: None)
    monkeypatch.setattr(auxiliary, "admit_auxiliary", lambda *_a, **_k: None)
    monkeypatch.setattr(auxiliary, "auxiliary_call", lambda **_: nullcontext())
    result = managed.run_nomic_managed_retrieval(
        embedder, ["alpha"], query=False, priority=3, wait_timeout_seconds=10,
        cancel_event=cancel, language="cs", document_splitter=splitter if split else None)
    if change == "unconfirmed":
        assert not lease.lost.is_set() and embedder._nomic_candidate_hold
        assert isinstance(embedder._nomic_candidate_owner, Owner)
        assert not result["success"] and result["outcome_unknown"] and result["cleanup_unconfirmed"]
        assert not result["terminal"] and "operation_not_started" not in result
        assert "embeddings" not in result and "chunks" not in result
        return
    assert lease.lost.is_set()
    assert embedder._nomic_candidate_owner is incumbent
    assert embedder._nomic_candidate_active is (incumbent is not None)
    if change == "none":
        assert result["success"] and result["cleanup_confirmed"], result
        assert result["chunks" if split else "embeddings"]
    else:
        assert not result["success"] and "chunks" not in result and "embeddings" not in result
        if change != "busy":
            assert result["cleanup_confirmed"] and "operation_not_started" not in result


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_managed_route_uses_configured_cuda_and_cpu_receipts(monkeypatch, device):
    from local_ai_hub import model_capability_matrix as matrix
    from local_ai_hub.nomic_managed_retrieval import qualified_nomic_retrieval_route

    cfg = configured_nomic()
    runtime = nomic_cuda_runtime_fingerprint()
    extra = {}
    if device == "cpu":
        cfg = cpu_config()
        del cfg["nomic_retrieval"]
        receipt = _cpu_runtime_receipt()
        runtime = receipt["runtime_fingerprint"]
        cfg["nomic_cpu_retrieval"]["runtime_fingerprint"] = runtime
        extra = {key: receipt[key] for key in (
            "cpu_capabilities_sha256", "cleanup_receipt_id", "capacity_lease_receipt_id",
            "owner_pid", "process_generation", "launch_receipt_id", "runtime_manifest_sha256")}
        extra.update(nomic_cpu_runtime_receipt=receipt, nomic_cpu_runtime_receipt_id=receipt["receipt_id"])
    cfg["_hardware"] = {"platform": "win32", "os": "Windows", "arch": "AMD64",
                        "cpu": {"name": "fixture"}, "ram": {"total_gb": 32}}
    host = receipt["host_fingerprint"] if device == "cpu" else matrix.host_fingerprint(cfg["_hardware"])
    evidence = {}
    monkeypatch.setattr(matrix, "load_capability_evidence", lambda _: evidence)

    def prepare(*, mixed=False, duplicate=False):
        qualifications, hosts = [], []
        for role, purpose in matrix.EMBEDDING_RETRIEVAL_PURPOSES.items():
            other = "document" if role == "query" else "query"
            identity = "same" if duplicate else role
            common = dict(model=NOMIC_V2_MOE_MODEL, model_digest=NOMIC_Q5_SHA256,
                          language="cs", backend="llama_cpp", device=device, purpose=purpose,
                          dataset_hash=("b" if mixed and role == "query" else "a") * 64,
                          runtime_fingerprint=runtime, valid_until="2099-01-01T00:00:00Z")
            qualifications.append(dict(common, **extra, receipt_id=identity, passed=True,
                paired_qualification_id="same" if duplicate else other,
                evaluation_kind="held_out", operator_reviewed=True, reviewer_id="fixture",
                artifact_attestation={"artifact_digest": NOMIC_Q5_SHA256,
                                      "pin_mode": "immutable_digest", "attestation_id": "test"}))
            hosts.append(dict(common, qualification_receipt_id=identity, host_fingerprint=host,
                cpu_capabilities_sha256=extra.get("cpu_capabilities_sha256"),
                measured=True, measurement_kind="live", sample_count=20, load_state="cold",
                p95_total_ms=1, latency_budget_ms=10, peak_memory_bytes=100, memory_budget_bytes=200))
        evidence.update(embedding_retrieval_qualifications=qualifications,
                        embedding_retrieval_host_results=hosts)

    def resolve(role):
        return qualified_nomic_retrieval_route(cfg, operation=role, language="cs")

    prepare()
    for role in ("query", "document"):
        assert resolve(role)["qualification_id"] == role
        for flag in ("rag", "local_models"):
            cfg["features"] = {flag: False}
            assert resolve(role) is None
            del cfg["features"]
    from local_ai_hub import nomic_candidate_execution
    from local_ai_hub.embeddings import EmbeddingModel
    from local_ai_hub.services import LocalAIServices

    service = object.__new__(LocalAIServices)
    service.config = cfg
    service.embeddings = object.__new__(EmbeddingModel)
    service.embeddings.config = cfg
    service.embeddings.model_name = NOMIC_V2_MOE_MODEL
    service.embeddings.backend = "llama_cpp"
    service.embeddings.device = device
    service._initialize_embedding_routes()
    calls = []

    def dispatch(owner, texts, **kwargs):
        assert owner is service.embeddings and service._embedding_candidate_route_calls == 1
        assert kwargs["expected_device"] == device and not kwargs["cancel_event"].is_set()
        route = kwargs["retrieval_route"]
        if device == "cuda:0":
            assert "qualification_id" not in route
            assert "paired_qualification_id" not in route
        calls.append(route["operation"])
        return {"success": True}

    monkeypatch.setattr(nomic_candidate_execution, "_run_owned_nomic", dispatch)

    def through_service(allowed):
        calls.clear()
        from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope
        budget = ExecutionBudget({"timeout_seconds": 30.0, "max_model_calls": 0,
            "max_input_tokens_per_call": 512, "max_input_tokens": 1024, "max_output_tokens": 0,
            "max_retries": 0, "max_model_switches": 0, "max_auxiliary_calls": 2,
            "max_auxiliary_input_tokens": 1024})
        with execution_budget_scope(budget):
            query = service.embed(["alpha"], query=True, language="cs")
            chunks = service.prepare_nomic_document_chunks(["alpha"], language="cs", splitter=lambda: None)
        features = cfg.get("features")
        configured_enabled = ("features" not in cfg or
                              (isinstance(features, dict) and features.get("rag", True) is True
                               and features.get("local_models", True) is True))
        expected = configured_enabled if device == "cuda:0" else allowed
        assert query["success"] is expected and chunks["success"] is expected, (query, chunks)
        assert calls == (["query", "document"] if expected else [])
        assert service._embedding_candidate_route_calls == service._embedding_route_calls == 0

    through_service(True)
    if device == "cpu":
        # A different audit host is valid only with the same portable CPU
        # capability digest on both qualification and measurement rows.
        assert host != matrix.host_fingerprint(cfg["_hardware"])
        for key in ("embedding_retrieval_qualifications", "embedding_retrieval_host_results"):
            for row in evidence[key]:
                digest = row.pop("cpu_capabilities_sha256")
                through_service(False)
                row["cpu_capabilities_sha256"] = "9" * 64
                through_service(False)
                row["cpu_capabilities_sha256"] = digest
        through_service(True)
    for features in ({"rag": False}, {"local_models": False}, {"rag": 1}, None):
        cfg["features"] = features
        through_service(False)
        del cfg["features"]
    prepare(mixed=True)
    through_service(False)
    prepare(duplicate=True)
    through_service(False)
    prepare()
    evidence["embedding_retrieval_qualifications"][0]["paired_qualification_id"] = "unrelated"
    through_service(False)
    prepare()
    rows = evidence["embedding_retrieval_qualifications"]
    rows.append(dict(rows[0], language="en"))
    through_service(False)


def test_cpu_runtime_receipt_requires_complete_runtime_owner_generation_and_cleanup():
    raw = _cpu_runtime_receipt()
    parsed = parse_nomic_cpu_runtime_receipt(raw)
    assert parsed.process_generation == raw["process_generation"]
    assert parsed.runtime_manifest_sha256 == raw["runtime_manifest_sha256"]
    assert parsed.runtime_roster_sha256 == raw["runtime_roster_sha256"]
    for key in ("runtime_manifest_sha256", "runtime_roster_sha256", "cpu_capabilities_sha256", "owner_pid", "process_generation", "launch_receipt_id",
                "capacity_lease_receipt_id", "cleanup_receipt_id"):
        invalid = deepcopy(raw)
        del invalid[key]
        with pytest.raises(ValueError):
            parse_nomic_cpu_runtime_receipt(invalid)
    invalid = deepcopy(raw)
    invalid["cleanup_confirmed"] = False
    with pytest.raises(ValueError):
        parse_nomic_cpu_runtime_receipt(invalid)
    invalid = deepcopy(raw)
    invalid["runtime_roster_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="runtime roster"):
        parse_nomic_cpu_runtime_receipt(invalid)


@pytest.mark.parametrize("section,key,value", [
    ("nomic_retrieval", "enabled", 1),
    ("nomic_retrieval", "unexpected", True),
    ("nomic_retrieval", "model_dir", r"C:\AI\..\synthetic-models"),
    ("nomic_retrieval", "model_dir", r"C:synthetic"),
    ("nomic_retrieval", "model_dir", r"\\server\share\synthetic"),
    ("nomic_retrieval", "model_dir", r"C:\AI\synthetic."),
    ("nomic_retrieval", "url", "http://localhost:19001"),
    ("nomic_retrieval", "url", "http://127.0.0.1:19001/"),
    ("nomic_retrieval", "url", "https://127.0.0.1:19001"),
    ("nomic_retrieval", "url", "http://127.0.0.1:19002"),
    ("nomic_retrieval", "url", "http://127.0.0.1:19003"),
    ("nomic_retrieval", "url", "http://127.0.0.1:11435"),
    ("nomic_retrieval", "url", "http://127.0.0.1:11436"),
    ("nomic_retrieval", "url", "http://127.0.0.1:11434"),
    ("models", "embedding", "synthetic-BGE"),
    ("models", "embedding_backend", "auto"),
    ("models", "embedding_device", "cpu"),
    ("models", "embedding_digest", "0" * 64),
    ("models", "embedding_sha256", "0" * 64),
    ("models", "embedding_revision", "old-model"),
    ("models", "embedding_dimension", 384),
    ("models", "embedding_normalized", 1),
    ("models", "embedding_input_protocol", "other"),
    ("models", "allow_hf_downloads", True),
    ("models", "embedding_precision_contract", "old-contract"),
    ("cpu_retrieval", "embedding_dimension", 384),
    ("cpu_retrieval", "embedding_max_seq_length", 513),
    ("cpu_retrieval", "embedding_batch_size", 32),
    ("server", "state_dir", ""),
])
def test_bad_declaration_refuses_before_native_or_index(section, key, value):
    config = configured_nomic()
    config[section][key] = value
    if section == "nomic_retrieval" and key == "url":
        config["models"]["embedding_url"] = value
    before = deepcopy(config)
    with pytest.raises(ValueError):
        nomic_cuda_owner_config(config)
    assert config == before
    with pytest.raises(ValueError):
        rag_storage.rag_index_fingerprint(config)


class FakePath:
    def __init__(self, value):
        self.p = PureWindowsPath(value)
    def __truediv__(self, value):
        return FakePath(self.p / value)
    @property
    def name(self):
        return self.p.name
    def with_name(self, value):
        return FakePath(self.p.with_name(value))
    def __str__(self):
        return str(self.p)
    def lstat(self):
        self.events.append(("lstat", self.name))
        try:
            return self.leaves[self.name]
        except KeyError:
            raise FileNotFoundError from None
    def mkdir(self, **kwargs):
        self.events.append(("mkdir", self.name))


def new_store_fixture(monkeypatch, *, leaves=None, mismatch=False):
    events = []
    FakePath.events = events
    FakePath.leaves = leaves or {}
    monkeypatch.setattr(rag_storage, "Path", FakePath)
    monkeypatch.setattr(rag_storage.RAGStorageMixin, "_validate_existing_database",
                        staticmethod(lambda path, fp: events.append(("inspect", path.name, fp)) or mismatch))
    monkeypatch.setattr(rag_storage.RAGStorageMixin, "_init_db",
                        lambda owner: events.append(("init_db", owner.db_path.name)))
    monkeypatch.setattr(rag_storage, "SQLiteCache",
                        lambda path, name, *_: events.append(("cache", path.name, name)))
    monkeypatch.setattr(rag_storage, "TieredCache", lambda *args, **kwargs: None)
    monkeypatch.setattr(rag_storage, "SingleFlightCache", lambda *args, **kwargs: None)
    monkeypatch.setattr(rag_storage, "retry_busy", lambda call, **kwargs: call())
    return events


def test_constructor_selects_separate_index_and_full_cache_namespace(monkeypatch):
    cfg = configured_nomic()
    events = new_store_fixture(monkeypatch)
    store = rag_storage.RAGStorageMixin(cfg)
    fp = store.index_fingerprint
    expected = nomic_cuda_index_filename(fp)
    assert store.db_path.name == expected
    assert ("inspect", expected, fp) in events and ("init_db", expected) in events
    assert ("cache", "cache.sqlite", f"rag-search:{fp}") in events
    assert not any("rag.sqlite3" in row[1:] for row in events)
    del cfg["nomic_retrieval"]
    events.clear()
    legacy = rag_storage.RAGStorageMixin(cfg)
    assert legacy.db_path.name == "rag.sqlite3"
    assert ("cache", "cache.sqlite", f"rag-search:{legacy.index_fingerprint[:16]}") in events


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
@pytest.mark.parametrize("mode,links,attributes", [
    (stat.S_IFLNK, 1, 0), (stat.S_IFREG, 2, 0), (stat.S_IFREG, 1, 1024),
    (stat.S_IFDIR, 1, 0),
])
def test_namespace_aliases_are_rejected_before_publication(monkeypatch, suffix, mode, links, attributes):
    config = configured_nomic()
    target = nomic_cuda_index_filename(rag_storage.rag_index_fingerprint(config))
    events = new_store_fixture(monkeypatch, leaves={target + suffix: SimpleNamespace(
        st_mode=mode, st_nlink=links, st_file_attributes=attributes)})
    with pytest.raises(RuntimeError, match="ordinary independent"):
        rag_storage.RAGStorageMixin(config)
    assert not any(row[0] in ("mkdir", "inspect", "init_db", "cache") for row in events)


def test_wrong_existing_fingerprint_never_reinitialized(monkeypatch):
    events = new_store_fixture(monkeypatch, mismatch=True)
    with pytest.raises(RuntimeError, match="fingerprint differs"):
        rag_storage.RAGStorageMixin(configured_nomic())
    assert any(row[0] == "inspect" for row in events)
    assert not any(row[0] in ("init_db", "cache") for row in events)


def test_exact_structural_variant_is_not_a_nomic_secondary_index(monkeypatch):
    class OtherVariant(rag_storage.RAGStorageMixin):
        _storage_variant_identity = "synthetic-E5"
    events = new_store_fixture(monkeypatch)
    with pytest.raises(RuntimeError, match="structural embedding variant"):
        OtherVariant(configured_nomic())
    assert not events


@pytest.mark.parametrize("drift", ["disable", "backend", "digest", "chunker"])
def test_open_nomic_namespace_refuses_config_drift_before_connect(monkeypatch, drift):
    cfg = configured_nomic()
    events = new_store_fixture(monkeypatch)
    store = rag_storage.RAGStorageMixin(cfg)
    monkeypatch.setattr(rag_storage, "connect_sqlite",
                        lambda *args, **kwargs: events.append(("unexpected_connect",)))
    if drift == "disable":
        cfg["nomic_retrieval"]["enabled"] = False
    elif drift == "backend":
        cfg["models"]["embedding_backend"] = "auto"
        cfg["models"]["embedding"] = "synthetic-BGE"
    elif drift == "digest":
        cfg["models"]["embedding_digest"] = "0" * 64
    else:
        cfg["rag"]["chunk_chars"] += 1
    with pytest.raises(RuntimeError, match="namespace changed"):
        store._connect()
    assert not any(row[0] == "unexpected_connect" for row in events)


def test_open_legacy_namespace_cannot_be_reused_after_nomic_enable(monkeypatch):
    cfg = configured_nomic()
    saved = cfg.pop("nomic_retrieval")
    events = new_store_fixture(monkeypatch)
    store = rag_storage.RAGStorageMixin(cfg)
    monkeypatch.setattr(rag_storage, "connect_sqlite",
                        lambda *args, **kwargs: events.append(("unexpected_connect",)))
    cfg["nomic_retrieval"] = saved
    with pytest.raises(RuntimeError, match="namespace changed"):
        store._connect()
    assert not any(row[0] == "unexpected_connect" for row in events)


def test_unchanged_namespace_can_connect(monkeypatch):
    cfg = configured_nomic()
    events = new_store_fixture(monkeypatch)
    class Connection:
        def execute(self, statement):
            events.append(("pragma", statement))
    connection = Connection()
    monkeypatch.setattr(rag_storage, "connect_sqlite",
                        lambda path, **kwargs: events.append(("connect", path.name)) or connection)
    selected = rag_storage.RAGStorageMixin(cfg)
    assert selected._connect() is connection
    assert ("connect", selected.db_path.name) in events
    del cfg["nomic_retrieval"]
    legacy = rag_storage.RAGStorageMixin(cfg)
    assert legacy._connect() is connection
    assert ("connect", "rag.sqlite3") in events


def _shadow_candidate_receipts(device="cuda:0", runtime="a" * 64):
    owner = {
        "model": NOMIC_V2_MOE_MODEL,
        "model_digest": NOMIC_Q5_SHA256,
        "device": "cpu" if device == "cpu" else "CUDA0",
        "runtime_fingerprint": runtime,
        "native_process_identity": (4321, 987654321),
        "candidate_shadow_session_id": "b" * 32,
    }
    terminal = {
        "schema": "hub-nomic-shadow-terminal-owner-receipt/1",
        "session_id": "b" * 32,
        "startup_receipt_sha256": _digest(owner),
        "runtime_fingerprint": runtime,
        "model_digest": NOMIC_Q5_SHA256,
        "device": device,
        "native_process_identity": owner["native_process_identity"],
        "terminal_ns": 123456789,
        "cleanup_confirmed": True,
    }
    return owner, terminal


@pytest.mark.parametrize(("device", "runtime"), [
    ("cpu", "a" * 64),
    ("cuda:0", "b" * 64),
])
def test_nomic_shadow_candidate_identity_binds_exact_closed_owner_receipt(device, runtime):
    owner, terminal = _shadow_candidate_receipts(device, runtime)

    identity = nomic_shadow_candidate_identity(owner, terminal)

    assert identity["schema"] == "hub-nomic-candidate-shadow-identity/1"
    assert identity["model"] == NOMIC_V2_MOE_MODEL
    assert identity["model_sha256"] == NOMIC_Q5_SHA256
    assert identity["device"] == device
    assert identity["runtime_fingerprint"] == runtime
    assert identity["owner_session_id"] == terminal["session_id"]
    assert identity["owner_startup_receipt_sha256"] == _digest(owner)
    assert identity["embedding_space_id"] == nomic_shadow_candidate_space_id(device, runtime)
    assert identity["candidate_only"] is True
    assert identity["production_authorized"] is False


@pytest.mark.parametrize("drift", [
    "schema", "model", "runtime", "session", "startup_sha", "cleanup",
    "terminal_timestamp", "device", "native_process_identity",
])
def test_nomic_shadow_candidate_identity_rejects_one_factor_terminal_drift(drift):
    owner, terminal = _shadow_candidate_receipts()
    if drift == "schema":
        terminal["schema"] = "hub-nomic-shadow-terminal-owner-receipt/0"
    elif drift == "model":
        terminal["model_digest"] = "0" * 64
    elif drift == "runtime":
        terminal["runtime_fingerprint"] = "0" * 64
    elif drift == "session":
        terminal["session_id"] = "c" * 32
    elif drift == "startup_sha":
        terminal["startup_receipt_sha256"] = "0" * 64
    elif drift == "cleanup":
        terminal["cleanup_confirmed"] = False
    elif drift == "terminal_timestamp":
        terminal["terminal_ns"] = 0
    elif drift == "device":
        terminal["device"] = "CUDA0"
    elif drift == "native_process_identity":
        terminal["native_process_identity"] = (4322, 987654321)
    else:
        raise AssertionError(drift)

    with pytest.raises(ValueError):
        nomic_shadow_candidate_identity(owner, terminal)


def test_nomic_shadow_candidate_space_id_is_stable_and_rejects_noncanonical_identity():
    runtime = "c" * 64
    assert nomic_shadow_candidate_space_id("cpu", runtime) == nomic_shadow_candidate_space_id("cpu", runtime)
    assert nomic_shadow_candidate_space_id("cpu", runtime) != nomic_shadow_candidate_space_id("cuda:0", runtime)
    assert nomic_shadow_candidate_space_id("cuda:0", runtime) != nomic_shadow_candidate_space_id(
        "cuda:0", "d" * 64
    )
    for device, fingerprint in [("CPU", runtime), ("cuda0", runtime), ("cuda:0", "bad")]:
        with pytest.raises(ValueError):
            nomic_shadow_candidate_space_id(device, fingerprint)
