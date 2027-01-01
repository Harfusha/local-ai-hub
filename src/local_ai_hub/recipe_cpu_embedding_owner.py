"""Contained CPU owner for explicitly authorized pinned Nomic recipe comparisons.

Reuses the staged-pack, process and capacity lifecycle of the CPU owner.
No download, activation, publication or trusted receipt is performed here.
"""
from __future__ import annotations

from copy import deepcopy
import http.client
import json
import math
import time

from .nomic_contract import NOMIC_DOCUMENT_PREFIX, NOMIC_QUERY_PREFIX, NOMIC_V2_MOE_MAX_SEQ_LENGTH
from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner


def run_cpu_embedding_comparison(*, scheduler, stages, authority_current, memory_limit_mib, store, arms,
                                 dataset_raw, hardware_sha256, quality_floor, authorized_comparison_id):
    """Run only the exact authorized comparison with already staged CPU packs."""
    from .recipe_embedding_benchmark import embedding_comparison_identity, run_recipe_embedding_comparison
    from .recipe_candidate_store import canonical_experiment_identity

    comparison = embedding_comparison_identity(arms, dataset_raw, hardware_sha256, quality_floor)
    if authorized_comparison_id != comparison or authority_current() is not True:
        raise ValueError("recipe_embedding_authorization_required")
    ids = frozenset(canonical_experiment_identity(arm["candidate"], arm["spec"]) for arm in arms.values())
    if not isinstance(stages, dict) or set(stages) != set(ids):
        raise ValueError("recipe_cpu_embedding_stages_invalid")
    owner = CpuEmbeddingOwner(scheduler=scheduler, stages=stages, authorized_ids=ids,
                              hardware_sha256=hardware_sha256, memory_limit_mib=memory_limit_mib,
                              authority_current=authority_current)
    return run_recipe_embedding_comparison(owner, arms, store=store, dataset_raw=dataset_raw,
                                           hardware_sha256=hardware_sha256, quality_floor=quality_floor,
                                           authorized_comparison_id=comparison)


class CpuEmbeddingOwner(CpuPreprocessingOwner):
    def _profile_allowed(self, candidate: dict, spec: dict) -> bool:
        return (candidate.get("source_profile_id") == "nomic-notebook-cpu-batch8-t4"
                and spec.get("role") == "embedding")

    def admit(self, candidate: dict, spec: dict, experiment_id: str) -> bool:
        spec = deepcopy(spec)
        if not spec.get("config"):
            spec["config"] = dict(candidate["recipe"])
        with self._lock:
            if not super().admit(candidate, spec, experiment_id):
                return False
            config = {**candidate["recipe"], **spec["config"]}
            self._identity["generation_sha256"] = self._config_digest(config)
            return True

    def _post_owned(self, path: str, body: dict, experiment_id: str, deadline: float) -> dict:
        if not self.current(experiment_id) or not self._listener_owned() or time.monotonic() >= deadline:
            raise RuntimeError("recipe_cpu_embedding_owner_lost")
        connection = http.client.HTTPConnection("127.0.0.1", self._port,
                                                timeout=max(0.001, min(5, deadline - time.monotonic())))
        try:
            connection.request("POST", path, json.dumps(body, ensure_ascii=False).encode(),
                               {"Content-Type": "application/json"})
            response = connection.getresponse()
            raw = response.read(32 * 1024**2 + 1)
            if response.status != 200 or len(raw) > 32 * 1024**2:
                raise RuntimeError("recipe_cpu_embedding_http_failed")
        finally:
            connection.close()
        if not self.current(experiment_id) or not self._listener_owned() or time.monotonic() >= deadline:
            raise RuntimeError("recipe_cpu_embedding_owner_lost")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("recipe_cpu_embedding_response_invalid")
        return payload

    def embed(self, texts: list[str], purpose: str, experiment_id: str) -> dict:
        if (purpose not in {"document", "query"} or type(texts) is not list or not 1 <= len(texts) <= 80
                or any(type(text) is not str or not text or len(text.encode()) > 16384
                       or text.startswith((NOMIC_DOCUMENT_PREFIX, NOMIC_QUERY_PREFIX)) for text in texts)):
            raise ValueError("recipe_cpu_embedding_input_invalid")
        prefix = NOMIC_DOCUMENT_PREFIX if purpose == "document" else NOMIC_QUERY_PREFIX
        with self._lock:
            started = time.monotonic()
            deadline = started + self.request_timeout
            peak_ram, vectors = 0, []
            for start in range(0, len(texts), 8):
                if not self.current(experiment_id) or not self._listener_owned() or time.monotonic() >= deadline:
                    raise RuntimeError("recipe_cpu_embedding_owner_lost")
                ram, _ = self._sample()
                peak_ram = max(peak_ram, ram)
                batch = texts[start:start + 8]
                if self._binding is None:
                    raise RuntimeError("recipe_cpu_embedding_binding_missing")
                candidate, spec = self._binding
                config = {**candidate["recipe"], **spec["config"]}
                context, parallel = config.get("context_length"), config.get("parallel", 1)
                if type(context) is not int or type(parallel) is not int or min(context, parallel) < 1:
                    raise ValueError("recipe_cpu_embedding_context_invalid")
                limit = min(NOMIC_V2_MOE_MAX_SEQ_LENGTH, context // parallel)
                inputs = [prefix + text for text in batch]
                for text in inputs:
                    tokens = self._post_owned("/tokenize", {"content": text, "add_special": True},
                                              experiment_id, deadline).get("tokens")
                    if (not isinstance(tokens, list) or not 1 <= len(tokens) <= limit
                            or any(type(token) is not int or token < 0 for token in tokens)):
                        raise ValueError("recipe_cpu_embedding_input_truncated_or_unknown")
                payload = self._post_owned("/v1/embeddings", {"model": self._alias, "input": inputs,
                                           "encoding_format": "float"}, experiment_id, deadline)
                rows = payload.get("data") if isinstance(payload, dict) else None
                if (not isinstance(payload, dict) or payload.get("model") != self._alias
                        or not isinstance(rows, list) or len(rows) != len(batch)):
                    raise ValueError("recipe_cpu_embedding_response_invalid")
                ordered = {}
                for row in rows:
                    if not isinstance(row, dict) or type(row.get("index")) is not int:
                        raise ValueError("recipe_cpu_embedding_response_invalid")
                    index, vector = row["index"], row.get("embedding")
                    if (index in ordered or not 0 <= index < len(batch) or not isinstance(vector, list)
                            or not 1 <= len(vector) <= 4096
                            or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)):
                        raise ValueError("recipe_cpu_embedding_response_invalid")
                    ordered[index] = vector
                vectors.extend(ordered[index] for index in range(len(batch)))
                if not self.current(experiment_id) or not self._listener_owned() or time.monotonic() >= deadline:
                    raise RuntimeError("recipe_cpu_embedding_owner_lost")
                ram, _ = self._sample()
                peak_ram = max(peak_ram, ram)
            return {"identity": dict(self._identity), "vectors": vectors, "complete": True,
                    "fallback_used": False, "truncated": False, "elapsed_ms": max(0.001, (time.monotonic() - started) * 1000),
                    "ram_bytes": peak_ram, "vram_bytes": 0}
