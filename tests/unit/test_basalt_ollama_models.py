import threading
import time
from types import SimpleNamespace
import pytest
from local_ai_hub.basalt_provider import BasaltProviderRouter
from local_ai_hub.ollama_models import OllamaModelsMixin, ModelPreparationAdmissionRejected


class FakeBasalt:
    def __init__(self, events):
        self.events = events
        self.resident = False
        self.complete = True
        self.stuck = False
        self.route = SimpleNamespace(logical_model="basalt-model", identity_proof=None,
                                     native=SimpleNamespace(native_profile="stable"))
    def route_for_model(self, model):
        return self.route if self.supports(model) else None
    def supports(self, model):
        return model == "basalt-model"
    def preparation_blocker(self, model):
        return None
    def native_admission_valid(self, model):
        return True
    def inventory(self, **kwargs):
        rows = [{"name": "basalt-model", "model": "basalt-model", "backend": "basalt-cuda", "status": "loaded",
                 "endpoint_id": "http://127.0.0.1:9988", "endpoint_url": "http://127.0.0.1:9988",
                 "placement_observed": False, "native_plan": {"vram_bytes": 200}}] if self.resident else []
        return {"complete": self.complete, "models": rows}
    def selected_readiness_inventory(self, model, **kwargs):
        assert self.supports(model)
        return self.inventory(**kwargs)
    def prepare(self, model, *, deadline, should_stop, admit):
        self.events.append("prepare")
        assert admit()["state"] == "admitted"
        self.events.append("load")
        self.resident = True
    def unload(self, model, endpoint):
        self.events.append("basalt unload")
        if not self.stuck:
            self.resident = False
        return True


class Runtime(OllamaModelsMixin):
    def __init__(self):
        self.events = []
        self.basalt = FakeBasalt(self.events)
        self.config = {"ollama": {"enabled": True}, "llama_cpp": {"mode": "off"}}
        self.base_url = "http://127.0.0.1:11434"
        self._mixed_provider_lock = threading.RLock()
        self.other = True
    def request(self, endpoint, **kwargs):
        assert endpoint == "/api/ps"
        return {"models": [{"name": "old", "digest": "e" * 64}]} if self.other else {"models": []}
    def _request_stream_tracked(self, *args, **kwargs):
        assert args[0] == "/api/generate"
        assert args[1] == {"model": "old", "prompt": "", "keep_alive": 0, "options": {"num_predict": 0}}
        assert kwargs["force_ollama"] is True
        assert kwargs["exact_unload"] == (self.base_url, "e" * 64)
        self.events.append("other unload")
        self.other = False
        return {"done_reason": "unload"}
    def _confirm_mixed_fallback_unloaded(self, *args, **kwargs):
        return True
    def _invalidate_loaded_cache(self):
        pass
    def _prepare_model_impl(self, model, **kwargs):
        self.events.append("ordinary prepare")
        return []


def test_missing_basalt_pack_rejected_before_inventory_or_eviction(tmp_path):
    router = BasaltProviderRouter.__new__(BasaltProviderRouter)
    pack, executable, python = tmp_path / "model.basalt", tmp_path / "basalt.exe", tmp_path / "python.exe"
    router._providers = {"basalt-model": SimpleNamespace(route=SimpleNamespace(
        native=SimpleNamespace(pack=pack, executable=executable, python=python)))}
    r = Runtime()
    r.basalt.preparation_blocker = router.preparation_blocker
    r.basalt.inventory = lambda **kwargs: pytest.fail("inventory must not be queried")
    with pytest.raises(ModelPreparationAdmissionRejected) as error:
        r.prepare_model("basalt-model", post_unload_admission=lambda: pytest.fail("admission"))
    assert error.value.admission["reason"] == "basalt_model_pack_missing"
    assert error.value.admission["operation_not_started"] is True
    assert r.events == [] and r.other
    pack.touch()
    assert router.preparation_blocker("basalt-model") == "basalt_executable_missing"
    executable.touch()
    assert router.preparation_blocker("basalt-model") == "basalt_python_missing"
    python.touch()
    assert router.preparation_blocker("basalt-model") is None


def test_stq3_unqualified_identity_rejected_before_eviction():
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE
    r = Runtime()
    model = STQ3_REFERENCE['logical_model']
    r.basalt = SimpleNamespace(supports=lambda target: target == model,
        preparation_blocker=lambda _model: None, native_admission_valid=lambda _model: False)
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        r.prepare_model(model, post_unload_admission=lambda: pytest.fail('unexpected admission'))
    assert exc.value.admission['reason'] == 'basalt_native_identity_unverified'
    assert r.events == [] and r.other


def test_other_pinned_basalt_identity_rejected_before_eviction():
    r = Runtime()
    r.basalt.native_admission_valid = lambda _model: False
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        r.prepare_model("basalt-model", post_unload_admission=lambda: pytest.fail("unexpected admission"))
    assert exc.value.admission["reason"] == "basalt_native_identity_unverified"
    assert r.events == [] and r.other


def test_basalt_fresh_prepare_after_exact_other_unload_and_admission():
    r = Runtime()
    def admit():
        assert not r.other and not r.basalt.resident
        r.events.append("admit")
        return {"state": "admitted"}
    assert r.supports_post_unload_admission("basalt-model") and r.requires_post_unload_admission("basalt-model")
    assert r.prepare_model("basalt-model", post_unload_admission=admit) == ["old"]
    assert r.events == ["other unload", "prepare", "admit", "load"]
    inventory = r.loaded_model_inventory()
    assert inventory["complete"] and inventory["models"][0]["backend"] == "basalt-cuda"
    assert inventory["models"][0]["placement_observed"] is False
    assert "vram_bytes" not in inventory["models"][0]


def test_basalt_reuse_never_load_or_unload_selected():
    r=Runtime();r.basalt.resident=True;r.other=False
    assert r.prepare_model("basalt-model", post_unload_admission=lambda: pytest.fail("reloaded resident")) == []
    assert r.events == []


@pytest.mark.parametrize("arguments,reason", [({}, "basalt_post_unload_admission_required"),
    ({"post_unload_admission": lambda: {"state": "admitted"}, "unload_others": False}, "basalt_other_model_loaded"),
    ({"cpu_only": True}, "basalt_gpu_only")])
def test_basalt_refuses_unapproved_or_cpu_requests(arguments, reason):
    r=Runtime()
    with pytest.raises(ModelPreparationAdmissionRejected, match=reason):
        r.prepare_model("basalt-model", **arguments)
    assert r.events == []


def test_basalt_rejected_callback_cannot_load():
    r=Runtime()
    with pytest.raises(ModelPreparationAdmissionRejected, match="no_vram"):
        r.prepare_model("basalt-model", post_unload_admission=lambda: {"state": "rejected", "reason": "no_vram"})
    assert r.events == ["other unload", "prepare"] and not r.basalt.resident


def test_ordinary_model_unload_basalt_only_exact_owned_inventory():
    r=Runtime();r.basalt.resident=True
    wrong={**r.basalt.inventory()["models"][0], "endpoint_id": "http://other"}
    assert not r.unload_inventory_model(wrong) and r.events == []
    with pytest.raises(ModelPreparationAdmissionRejected, match="basalt_other_model_loaded"):
        r.prepare_model("ordinary", unload_others=False)
    assert r.prepare_model("ordinary") == ["basalt-model"]
    assert r.events == ["basalt unload", "ordinary prepare"]


def test_unknown_or_unconfirmed_unload_never_prepares_other_model():
    r=Runtime();r.basalt.resident=True;r.basalt.stuck=True
    with pytest.raises(ModelPreparationAdmissionRejected, match="basalt_unload_unconfirmed"):
        r.prepare_model("ordinary")
    assert r.events == ["basalt unload"]
    r.events.clear();r.basalt.complete=False
    assert not r.loaded_model_inventory()["complete"]
    with pytest.raises(ModelPreparationAdmissionRejected, match="basalt_inventory_incomplete"):
        r.prepare_model("ordinary")
    assert r.events == []


def test_pause_unloads_basalt_and_verifies_owned_endpoint_empty():
    runtime=Runtime();runtime.config["ollama"]["enabled"]=False;runtime.basalt.resident=True
    result=runtime.unload_configured_models()
    assert result["success"] and result["verified"] and result["remaining"] == []
    assert result["unloaded"] == ["basalt-model"] and not result["physical_vram_reclaimed"]
    assert result["endpoint_receipts"]["basalt:http://127.0.0.1:9988"]["remaining"] == []
    runtime.basalt.resident=True;runtime.basalt.stuck=True
    failed=runtime.unload_configured_models()
    assert not failed["success"] and failed["remaining"] == ["basalt-model"]


def test_basalt_startup_inventory_resamples_before_mutating(monkeypatch):
    runtime=Runtime(); runtime.other=False
    reads=0
    original=runtime.basalt.inventory
    def inventory(**kwargs):
        nonlocal reads
        reads+=1
        if reads==1:
            assert runtime.events == []
            return {"complete":False,"models":[]}
        return original()
    runtime.basalt.inventory=inventory
    assert runtime.prepare_model("basalt-model", post_unload_admission=lambda:{"state":"admitted"})==[]
    assert reads>=2 and runtime.events==["prepare","load"]


def test_basalt_startup_mixed_inventory_resamples_before_mutating(monkeypatch):
    runtime=Runtime(); runtime.other=False
    original=runtime.loaded_model_inventory
    reads=0
    def inventory(**kwargs):
        nonlocal reads
        reads+=1
        if reads==1:
            assert runtime.events==[]
            return {"complete":False,"models":[],"errors":{"basalt":"Basalt inventory incomplete"}}
        return original(**kwargs)
    runtime.loaded_model_inventory=inventory
    assert runtime.prepare_model("basalt-model",post_unload_admission=lambda:{"state":"admitted"})==[]
    assert runtime.events==["prepare","load"]


def test_basalt_startup_inventory_wrong_identity_not_resampled():
    runtime=Runtime(); runtime.other=False
    reads=0
    def inventory(**kwargs):
        nonlocal reads
        reads+=1
        return {"complete":True,"models":[{"name":"foreign"}]}
    runtime.basalt.inventory=inventory
    with pytest.raises(ModelPreparationAdmissionRejected,match="basalt_inventory_incomplete"):
        runtime.prepare_model("basalt-model",post_unload_admission=lambda:{"state":"admitted"})
    assert reads==1 and runtime.events==[]


def test_basalt_startup_inventory_deadline_and_cancel():
    from local_ai_hub.ollama_models import ModelPreparationCancelled, ModelPreparationNotStarted
    runtime=Runtime(); runtime.basalt.complete=False
    with pytest.raises((ModelPreparationAdmissionRejected,ModelPreparationNotStarted)):
        runtime.prepare_model("ordinary",deadline=time.monotonic()+.03)
    assert runtime.events==[]
    calls=0
    def cancelled():
        nonlocal calls
        calls+=1
        return calls>=5
    with pytest.raises(ModelPreparationCancelled):
        runtime.prepare_model("ordinary",should_stop=cancelled)
    assert runtime.events==[]
