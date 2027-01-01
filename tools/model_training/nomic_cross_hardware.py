"""Compare owner-supplied Nomic query vectors. Never run or activate a model."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from pathlib import Path

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_METRICS = {"cosine_distance", "max_absolute", "l2_distance"}
_MAX_CASES = 4096
_DIMENSION = 256


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _corpus(corpus):
    # Ordered IDs and exact unprefixed query text bind both reports to one corpus.
    if type(corpus) is not list or not 1 <= len(corpus) <= _MAX_CASES:
        raise ValueError("invalid query corpus")
    ids = []
    seen = set()
    for row in corpus:
        if (type(row) is not dict or set(row) != {"case_id", "text"}
                or type(row["case_id"]) is not str or not row["case_id"].strip()
                or row["case_id"] in seen or type(row["text"]) is not str
                or not row["text"].strip() or len(row["text"]) > 65536
                or row["text"].startswith(("search_query: ", "search_document: "))):
            raise ValueError("invalid query corpus case")
        ids.append(row["case_id"])
        seen.add(row["case_id"])
    return ids, _digest(corpus)


def _report(report, device, ids, corpus_sha256):
    if (type(report) is not dict or set(report) != {
            "schema", "identity", "corpus_sha256", "evidence_class", "cases"}
            or report["schema"] != "nomic-query-vectors.v1"
            or report["corpus_sha256"] != corpus_sha256
            or report["evidence_class"] not in ("synthetic-fixture", "unverified", "operator-reviewed-local")):
        raise ValueError("invalid query vector report")
    identity = report["identity"]
    if (type(identity) is not dict or set(identity) != {
            "artifact_sha256", "runtime_sha256", "hardware_sha256", "device", "dimension"}
            or any(not _sha(identity[key]) for key in ("artifact_sha256", "runtime_sha256", "hardware_sha256"))
            or identity["device"] != device or type(identity["dimension"]) is not int
            or identity["dimension"] != _DIMENSION):
        raise ValueError("invalid Nomic vector identity")
    cases = report["cases"]
    if type(cases) is not list or len(cases) != len(ids):
        raise ValueError("query vector coverage mismatch")
    vectors = {}
    for case in cases:
        if (type(case) is not dict or set(case) != {"case_id", "vector"}
                or type(case["case_id"]) is not str or case["case_id"] in vectors):
            raise ValueError("invalid query vector case")
        vector = case["vector"]
        if (type(vector) is not list or len(vector) != _DIMENSION
                or any(not _finite(v) for v in vector)):
            raise ValueError("invalid query vector")
        norm = math.hypot(*vector)
        if not math.isfinite(norm) or norm == 0:
            raise ValueError("invalid query vector norm")
        vectors[case["case_id"]] = (vector, norm)
    if set(vectors) != set(ids):
        raise ValueError("query vector coverage mismatch")
    return vectors


def compare_nomic_cross_hardware(*, corpus, cpu_report, cuda_report, tolerances):
    """Compare exact 256D queries. Results are screening evidence only.

    Reports describe owner-asserted identities and vectors. This function cannot
    verify physical device placement, artifact loading or corpus provenance.
    Tolerances are explicit absolute limits on each per-case metric.
    """
    ids, corpus_sha256 = _corpus(corpus)
    if (type(tolerances) is not dict or set(tolerances) != _METRICS
            or any(not _finite(v) or v < 0 for v in tolerances.values())
            or tolerances["cosine_distance"] > 2):
        raise ValueError("complete finite nonnegative tolerances required")
    cpu = _report(cpu_report, "cpu", ids, corpus_sha256)
    cuda = _report(cuda_report, "cuda:0", ids, corpus_sha256)
    if cpu_report["identity"]["artifact_sha256"] != cuda_report["identity"]["artifact_sha256"]:
        raise ValueError("Nomic artifact mismatch")
    rows = []
    for case_id in ids:
        a, an = cpu[case_id]
        b, bn = cuda[case_id]
        cosine = 1.0 if a == b else math.fsum((x / an) * (y / bn) for x, y in zip(a, b, strict=True))
        delta = [x - y for x, y in zip(a, b, strict=True)]
        metrics = {"cosine_distance": 1 - max(-1.0, min(1.0, cosine)),
                   "max_absolute": max(abs(x) for x in delta), "l2_distance": math.hypot(*delta)}
        if any(not _finite(v) for v in metrics.values()):
            raise ValueError("nonfinite cross-hardware drift")
        rows.append({"case_id": case_id, **metrics,
                     "within_tolerance": all(metrics[key] <= tolerances[key] for key in _METRICS)})
    summary = {key: {"max": max(row[key] for row in rows),
                     "mean": statistics.fmean(row[key] for row in rows)} for key in sorted(_METRICS)}
    result = {"schema": "nomic-cross-hardware-comparison.v1", "corpus_sha256": corpus_sha256,
              "report_sha256": {"cpu": _digest(cpu_report), "cuda": _digest(cuda_report)},
              "identity": {"cpu": dict(cpu_report["identity"]), "cuda": dict(cuda_report["identity"])},
              "evidence_class": {"cpu": cpu_report["evidence_class"], "cuda": cuda_report["evidence_class"]},
              "tolerances": dict(tolerances), "cases": rows, "summary": summary,
              "status": "within_tolerance" if all(row["within_tolerance"] for row in rows) else "drift_exceeded",
              "trust": "owner-reported-content-bound", "qualification_receipt_issued": False,
              "activation_allowed": False}
    # Ensure output remains strict JSON even for extreme numeric inputs.
    json.dumps(result, allow_nan=False)
    return result


def _read(path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON key")
            obj[key] = value
        return obj

    def invalid(_value):
        raise ValueError("nonfinite JSON value")

    with path.open("rb") as stream:
        raw = stream.read(32_000_001)
    if len(raw) > 32_000_000:
        raise ValueError("input exceeds size limit")
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("corpus", "cpu-report", "cuda-report", "tolerances"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = compare_nomic_cross_hardware(corpus=_read(args.corpus), cpu_report=_read(args.cpu_report),
                                               cuda_report=_read(args.cuda_report), tolerances=_read(args.tolerances))
        print(json.dumps(result, sort_keys=True, allow_nan=False))
        return 0
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
