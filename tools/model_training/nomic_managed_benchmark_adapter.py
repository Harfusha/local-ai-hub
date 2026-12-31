"""CPU benchmark bridge to the existing, stock-pinned Nomic managed owner.

The host must supply an authorized owner context factory and admission check.
The factory owns acquisition and cleanup of an unused lease if construction
fails. This bridge never acquires capacity or changes a model route.
"""
from __future__ import annotations

from contextlib import ExitStack
import math
import time


def _native_types():
    from local_ai_hub.nomic_managed_owner import NomicManagedOwner, NomicCpuCapacityLease
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256

    return NomicManagedOwner, NomicCpuCapacityLease, NOMIC_Q5_SHA256


class NomicManagedCpuBenchmarkAdapter:
    """Use one explicitly admitted native CPU owner per benchmark session.

    runtime_sha256 binds the runtime manifest; hardware_sha256 binds the native
    host fingerprint. The native owner currently accepts only its pinned stock
    artifact. A different trained artifact needs a separately qualified owner.
    """

    def __init__(self, *, owner_context, admission, deadline: float):
        if (type(deadline) not in (int, float) or not math.isfinite(deadline)
                or not callable(owner_context) or not callable(admission)):
            raise ValueError("invalid managed Nomic adapter configuration")
        self._factory = owner_context
        self._admission = admission
        self._deadline = deadline

    def admitted(self, identity):
        _, _, stock = _native_types()
        return (time.monotonic() < self._deadline and type(identity) is dict
                and set(identity) == {"artifact_sha256", "runtime_sha256", "hardware_sha256", "device", "dimension"}
                and identity["artifact_sha256"] == stock and identity["device"] == "cpu"
                and type(identity["dimension"]) is int and identity["dimension"] == 256
                and self._admission(dict(identity)) is True)

    def begin(self, identity, role):
        if role not in ("query", "document") or not self.admitted(identity):
            raise PermissionError("managed Nomic admission denied")
        return {"identity": dict(identity), "role": role, "stack": ExitStack(),
                "owner": None, "closed": False}

    def load(self, session, identity):
        if (session["closed"] or session["owner"] is not None
                or session["identity"] != identity or not self.admitted(identity)):
            raise PermissionError("managed Nomic session unavailable")
        native_type, lease_type, _ = _native_types()
        stack = session["stack"]
        owner = stack.enter_context(self._factory(dict(identity)))
        if (not isinstance(owner, native_type) or owner.cpu_selected is not True
                or not isinstance(owner.lease, lease_type) or owner.lease.current() is not True
                or owner.runtime_observation["runtime_manifest_sha256"] != identity["runtime_sha256"]
                or owner.runtime_observation["host_fingerprint"] != identity["hardware_sha256"]):
            raise PermissionError("managed Nomic owner identity mismatch")
        session["owner"] = owner
        stop = lambda: not self.admitted(identity)
        stack.enter_context(owner.admitted_session(self._deadline, should_stop=stop))
        return owner

    def encode(self, session, model, texts, *, query):
        identity = session["identity"]
        if (session["closed"] or model is not session["owner"] or model is None
                or type(query) is not bool or query != (session["role"] == "query")
                or not self.admitted(identity) or model.lease.current() is not True):
            raise PermissionError("managed Nomic session unavailable")
        prefix = "search_query: " if query else "search_document: "
        if (type(texts) is not list or not texts
                or any(type(t) is not str or not t.startswith(prefix) for t in texts)):
            raise ValueError("invalid prefixed Nomic input")
        raw = [t[len(prefix):] for t in texts]
        if any(not t or t.startswith(("search_query: ", "search_document: ")) for t in raw):
            raise ValueError("empty or duplicate Nomic prefix")
        result = model.embed(raw, query=query, deadline=self._deadline,
                             should_stop=lambda: not self.admitted(identity))
        if (result.get("success") is not True or result.get("model_digest") != identity["artifact_sha256"]
                or result.get("embedding_backend") != "llama_cpp" or result.get("embedding_device") != "cpu"
                or result.get("embedding_dimension") != 256 or not self.admitted(identity)):
            raise ValueError("managed Nomic result identity mismatch")
        return {"identity": dict(identity), "vectors": result["embeddings"]}

    def resources(self, session):
        owner = session["owner"]
        identity = session["identity"]
        if session["closed"] or owner is None or not self.admitted(identity):
            raise PermissionError("managed Nomic session unavailable")
        snapshot = owner.cpu_heldout_memory_snapshot(
            deadline=self._deadline, should_stop=lambda: not self.admitted(identity))
        return {"hardware_sha256": identity["hardware_sha256"],
                "peak_rss_bytes": snapshot["preclose_peak_rss_bytes"], "peak_vram_bytes": 0}

    def close(self, session):
        if session["closed"]:
            return False
        session["closed"] = True
        owner = session["owner"]
        session["stack"].close()
        receipt = getattr(owner, "cpu_runtime_receipt", None)
        identity = session["identity"]
        return (type(receipt) is dict and receipt.get("cleanup_confirmed") is True
                and receipt.get("model_digest") == identity["artifact_sha256"]
                and receipt.get("runtime_manifest_sha256") == identity["runtime_sha256"]
                and receipt.get("host_fingerprint") == identity["hardware_sha256"]
                and receipt.get("device") == "cpu" and receipt.get("dimension") == 256
                and type(receipt.get("cleanup_receipt_id")) is str
                and receipt["cleanup_receipt_id"] not in ("", "pending"))
