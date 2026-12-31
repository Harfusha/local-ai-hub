"""Screen a provisional Nomic corpus against historical IDs without attesting it."""
import argparse
import hashlib
import json
import re
from pathlib import Path


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _digest(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid digest")
    return value


def _hashes(values):
    if not isinstance(values, list) or not values:
        raise ValueError("missing historical identities")
    return {_digest(value) for value in values}


def _identities(rows, key, mapping):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 80 or not isinstance(mapping, dict):
        raise ValueError("invalid identity collection")
    ids = {row[key] for row in rows}
    if (len(ids) != len(rows) or ids != mapping.keys()
            or any(not isinstance(i, str) or not i.strip() for i in ids)):
        raise ValueError("incomplete identity mapping")
    return [_digest(mapping[i]) for i in ids]


def screen(dataset, identities, history, expected_history_sha256):
    """Compare exact ID domains only. Absence of hits cannot establish independence."""
    history_sha = hashlib.sha256(history).hexdigest()
    if history_sha != _digest(expected_history_sha256):
        raise ValueError("history pin mismatch")
    corpus, index, roster = (json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
                             for raw in (dataset, identities, history))
    dataset_sha = hashlib.sha256(dataset).hexdigest()
    if (index["schema"] != "nomic_exclusion_inputs.v1" or index["dataset_sha256"] != dataset_sha
            or roster["query_group_encoding"] != "SHA256(UTF8(exact query_group_id))"
            or set(roster["splits"]) != {"train", "validation", "holdout"}):
        raise ValueError("identity contract mismatch")
    documents = _identities(corpus["documents"], "document_id", index["source_sha256_by_document"])
    queries = _identities(corpus["cases"], "case_id", index["query_group_sha256_by_case"])
    sources = _hashes(roster["challenge512"]["sources"])
    groups = set()
    for split in roster["splits"].values():
        projects = split["projects"]
        if not isinstance(projects, dict) or not projects:
            raise ValueError("missing historical projects")
        for project in projects.values():
            sources.update(_hashes(project["sources"]))
            groups.update(_hashes(project["query_groups"]))
    doc_hits = sum(value in sources for value in documents)
    query_hits = sum(value in groups for value in queries)
    return {
        "status": "overlap" if doc_hits or query_hits else "inconclusive",
        "dataset_sha256": dataset_sha, "history_sha256": history_sha,
        "identities_sha256": hashlib.sha256(identities).hexdigest(),
        "historical_sources": len(sources), "historical_query_groups": len(groups),
        "documents_checked": len(documents), "queries_checked": len(queries),
        "document_hits": doc_hits, "query_hits": query_hits,
        "normalized_text_checked": False, "independence_verified": False,
        "activation_allowed": False,
    }


def _read(path):
    with path.open("rb") as stream:
        raw = stream.read(3_000_001)
    if len(raw) > 3_000_000:
        raise ValueError("input too large")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("dataset", "identities", "history"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--history-sha256", required=True)
    args = parser.parse_args(argv)
    try:
        report = screen(_read(args.dataset), _read(args.identities), _read(args.history), args.history_sha256)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print(json.dumps({"status": "invalid_input", "independence_verified": False, "activation_allowed": False}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 1 if report["status"] == "overlap" else 3


if __name__ == "__main__":
    raise SystemExit(main())
