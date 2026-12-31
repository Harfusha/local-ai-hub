"""Paired Nomic runtime measurements under a separately owned resource session."""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import time
from typing import Protocol

from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset
from local_ai_hub.nomic_contract import apply_nomic_prefix

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_IDENTITY_KEYS = {"artifact_sha256", "runtime_sha256", "hardware_sha256", "device", "dimension"}


class RuntimeOwner(Protocol):
    """Host supplies admission, isolated peak counters and confirmed cleanup."""

    def admitted(self, identity: dict) -> bool: ...
    def begin(self, identity: dict, role: str) -> object: ...
    def load(self, session: object, identity: dict) -> object: ...
    def encode(self, session: object, model: object, texts: list[str], *, query: bool) -> dict: ...
    def resources(self, session: object) -> dict: ...
    def close(self, session: object) -> bool: ...


def _identity(value: dict) -> dict:
    if (type(value) is not dict or set(value) != _IDENTITY_KEYS
            or any(type(value[key]) is not str or not _SHA.fullmatch(value[key])
                   for key in ("artifact_sha256", "runtime_sha256", "hardware_sha256"))
            or value["device"] not in ("cpu", "cuda:0") or type(value["dimension"]) is not int
            or value["dimension"] not in (256, 768)):
        raise ValueError("invalid Nomic runtime identity")
    return dict(value)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def benchmark_owned_nomic_runtime(*, dataset_raw: bytes, identities: dict, owner: RuntimeOwner,
                                  batch_size: int = 16, warm_repeats: int = 2,
                                  evidence_class: str = "unverified") -> dict:
    """Measure separate cold loads and warm batches. Never authorizes activation."""
    dataset, dataset_sha256 = parse_heldout_retrieval_dataset(dataset_raw)
    if evidence_class not in ("unverified", "synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("invalid runtime evidence class")
    if evidence_class == "operator-reviewed-local" and dataset["operator_id"].casefold().startswith("synthetic"):
        raise ValueError("synthetic holdout cannot be operator-reviewed evidence")
    if (type(identities) is not dict or set(identities) != {"baseline", "candidate"}
            or type(batch_size) is not int or not 1 <= batch_size <= 16
            or type(warm_repeats) is not int or not 1 <= warm_repeats <= 10):
        raise ValueError("invalid paired runtime benchmark settings")
    identities = {arm: _identity(value) for arm, value in identities.items()}
    if any(identities["baseline"][key] != identities["candidate"][key]
           for key in ("hardware_sha256", "device", "dimension")):
        raise ValueError("paired runtime benchmark requires the same hardware, device and output dimension")

    results = {}
    for arm, identity in identities.items():
        results[arm] = {}
        for role, rows, id_key in (("document", dataset["documents"], "document_id"),
                                   ("query", dataset["cases"], "case_id")):
            batches = [rows[start:start + batch_size] for start in range(0, len(rows), batch_size)]

            def admit():
                if owner.admitted(dict(identity)) is not True:
                    raise PermissionError("Nomic runtime admission denied")

            def encode(session, model, batch):
                admit()
                texts = [row["text"] for row in batch]
                if any(text.startswith(("search_query: ", "search_document: ")) for text in texts):
                    raise ValueError("holdout inputs must not contain Nomic task prefixes")
                inputs = [apply_nomic_prefix(text, query=role == "query") for text in texts]
                start = time.perf_counter_ns()
                result = owner.encode(session, model, inputs, query=role == "query")
                elapsed = (time.perf_counter_ns() - start) / 1_000_000
                admit()
                if (type(result) is not dict or set(result) != {"identity", "vectors"}
                        or result["identity"] != identity or type(result["vectors"]) is not list
                        or len(result["vectors"]) != len(batch)):
                    raise ValueError("Nomic runtime result identity or count mismatch")
                for vector in result["vectors"]:
                    if (type(vector) is not list or len(vector) != identity["dimension"]
                            or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)
                            or not math.isfinite(math.hypot(*vector)) or math.hypot(*vector) == 0):
                        raise ValueError("invalid Nomic runtime vector")
                return {"count": len(batch), "input_ids_sha256": _digest([row[id_key] for row in batch]),
                        "elapsed_ms": elapsed}

            admit()
            session = owner.begin(dict(identity), role)
            try:
                admit()
                started = time.perf_counter_ns()
                model = owner.load(session, dict(identity))
                load_ms = (time.perf_counter_ns() - started) / 1_000_000
                cold = encode(session, model, batches[0])
                warm = [encode(session, model, batch) for _ in range(warm_repeats) for batch in batches]
                resources = owner.resources(session)
                if (type(resources) is not dict
                        or set(resources) != {"hardware_sha256", "peak_rss_bytes", "peak_vram_bytes"}
                        or resources["hardware_sha256"] != identity["hardware_sha256"]
                        or type(resources["peak_rss_bytes"]) is not int or resources["peak_rss_bytes"] < 1
                        or type(resources["peak_vram_bytes"]) is not int or resources["peak_vram_bytes"] < 0
                        or (identity["device"] == "cuda:0" and resources["peak_vram_bytes"] == 0)
                        or (identity["device"] == "cpu" and resources["peak_vram_bytes"] != 0)):
                    raise ValueError("invalid owner-reported Nomic resource counters")
                times = sorted(row["elapsed_ms"] for row in warm)
                results[arm][role] = {"load_ms": load_ms, "cold_first_batch": cold, "warm_batches": warm,
                    "warm_p50_ms": statistics.median(times), "warm_p95_ms": times[math.ceil(.95 * len(times)) - 1],
                    "resources": dict(resources)}
            finally:
                if owner.close(session) is not True:
                    raise RuntimeError("Nomic runtime cleanup not confirmed")
    return {"schema": "nomic-runtime-benchmark.v1", "dataset_sha256": dataset_sha256,
            "identities": identities, "evidence_class": evidence_class, "batch_size": batch_size,
            "warm_repeats": warm_repeats,
            "results": results, "activation_eligible": False, "cleanup": "owner_confirmed"}


def bind_nomic_runtime_benchmark(*, dataset_raw: bytes, quality_report: dict, runtime_report: dict) -> dict:
    """Bind runtime measurements to the exact paired retrieval evidence. No qualification is issued."""
    dataset, dataset_sha256 = parse_heldout_retrieval_dataset(dataset_raw)
    if (type(quality_report) is not dict or quality_report.get("schema") != "nomic_export_paired_measurement.v1"
            or quality_report.get("dataset_sha256") != dataset_sha256
            or quality_report.get("deployment_dimension") != 256
            or quality_report.get("candidate_only") is not True or quality_report.get("activation_allowed") is not False
            or type(runtime_report) is not dict or runtime_report.get("schema") != "nomic-runtime-benchmark.v1"
            or runtime_report.get("dataset_sha256") != dataset_sha256
            or runtime_report.get("cleanup") != "owner_confirmed" or runtime_report.get("activation_eligible") is not False):
        raise ValueError("paired Nomic evidence identity mismatch")
    batch_size, repeats = runtime_report.get("batch_size"), runtime_report.get("warm_repeats")
    if type(batch_size) is not int or not 1 <= batch_size <= 16 or type(repeats) is not int or not 1 <= repeats <= 10:
        raise ValueError("invalid runtime benchmark settings")
    identities, results = runtime_report.get("identities"), runtime_report.get("results")
    if type(identities) is not dict or set(identities) != {"baseline", "candidate"} or type(results) is not dict or set(results) != set(identities):
        raise ValueError("invalid paired runtime results")
    for arm in identities:
        identity = _identity(identities[arm])
        quality_arm = quality_report.get(arm)
        quality_identity = quality_arm.get("identity") if type(quality_arm) is dict else None
        if quality_identity != {key: value for key, value in identity.items() if key != "hardware_sha256"}:
            raise ValueError("paired Nomic runtime identity mismatch")
        if type(results[arm]) is not dict or set(results[arm]) != {"document", "query"}:
            raise ValueError("paired runtime roles required")
        for role, rows, key in (("document", dataset["documents"], "document_id"),
                                ("query", dataset["cases"], "case_id")):
            result = results[arm][role]
            expected = [{"count": len(batch), "input_ids_sha256": _digest([row[key] for row in batch])}
                        for start in range(0, len(rows), batch_size) if (batch := rows[start:start + batch_size])]
            if type(result) is not dict or type(result.get("warm_batches")) is not list:
                raise ValueError("invalid runtime batch evidence")
            samples = [result.get("cold_first_batch"), *result["warm_batches"]]
            wanted = [expected[0], *(expected * repeats)]
            if len(samples) != len(wanted):
                raise ValueError("runtime batch coverage mismatch")
            for sample, target in zip(samples, wanted, strict=True):
                if (type(sample) is not dict or set(sample) != {*target, "elapsed_ms"}
                        or any(sample[k] != v for k, v in target.items())
                        or type(sample["elapsed_ms"]) not in (int, float)
                        or not math.isfinite(sample["elapsed_ms"]) or sample["elapsed_ms"] < 0):
                    raise ValueError("runtime batch evidence mismatch")
            times = sorted(sample["elapsed_ms"] for sample in samples[1:])
            if (result.get("warm_p50_ms") != statistics.median(times)
                    or result.get("warm_p95_ms") != times[math.ceil(.95 * len(times)) - 1]):
                raise ValueError("runtime latency summary mismatch")
            resources = result.get("resources")
            if (type(resources) is not dict or set(resources) != {"hardware_sha256", "peak_rss_bytes", "peak_vram_bytes"}
                    or resources["hardware_sha256"] != identity["hardware_sha256"]
                    or type(resources["peak_rss_bytes"]) is not int or resources["peak_rss_bytes"] < 1
                    or type(resources["peak_vram_bytes"]) is not int or resources["peak_vram_bytes"] < 0
                    or (identity["device"] == "cuda:0") != (resources["peak_vram_bytes"] > 0)
                    or type(result.get("load_ms")) not in (int, float)
                    or not math.isfinite(result["load_ms"]) or result["load_ms"] < 0):
                raise ValueError("invalid runtime resource evidence")
    if any(identities["baseline"][key] != identities["candidate"][key]
           for key in ("hardware_sha256", "device", "dimension")):
        raise ValueError("paired runtime hardware or dimension mismatch")
    return {"schema": "nomic-paired-runtime-binding.v1", "dataset_sha256": dataset_sha256,
            "quality_report_sha256": _digest(quality_report), "runtime_report_sha256": _digest(runtime_report),
            "activation_eligible": False, "trust": "owner-reported-content-bound"}


def main(argv=None) -> int:
    import argparse
    from pathlib import Path
    import sys

    parser = argparse.ArgumentParser(description="Bind local Nomic runtime and retrieval reports.")
    for name in ("dataset", "quality-report", "runtime-report"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args(argv)

    def read(path, limit):
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("input exceeds size limit")
        return raw

    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate report key")
            value[key] = item
        return value

    def invalid(_value):
        raise ValueError("nonfinite report value")

    try:
        result = bind_nomic_runtime_benchmark(dataset_raw=read(args.dataset, 3_000_000),
            quality_report=json.loads(read(args.quality_report, 2_000_000), object_pairs_hook=unique, parse_constant=invalid),
            runtime_report=json.loads(read(args.runtime_report, 2_000_000), object_pairs_hook=unique, parse_constant=invalid))
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
