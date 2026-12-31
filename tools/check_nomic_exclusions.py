"""Screen a provisional Nomic corpus against historical IDs without attesting it."""
import argparse
import hashlib
import json
import re
import unicodedata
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


def _text_screen(corpus, roster, history_sha, raw, expected_sha):
    from local_ai_hub.nomic_managed_preset import nomic_wire_content, normalized_nomic_input

    actual = hashlib.sha256(raw).hexdigest()
    if actual != _digest(expected_sha):
        raise ValueError("text history pin mismatch")
    supplement = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    sets = supplement["sets"]
    if (supplement["schema"] != "nomic-exclusion-text-identities.v1"
            or supplement["prior_sha256"] != history_sha
            or supplement["qualification"] is not False
            or supplement["unicode"] != unicodedata.unidata_version
            or supplement["normalization"] != "SHA256(UTF8(' '.join(NFKC(value).split()).casefold()))"
            or not isinstance(sets, dict) or set(sets) != {*roster["splits"], "challenge512"}):
        raise ValueError("text history contract mismatch")
    sources, wires = set(), set()
    for name, split in sets.items():
        if name == "challenge512":
            _digest(split["manifest_sha256"])
            _digest(split["holdout_sha256"])
        else:
            for key in ("original", "derived"):
                if _digest(split[key + "_sha256"]) != roster["splits"][name][key]:
                    raise ValueError("split identity mismatch")
        for role in ("cases", "documents"):
            group = split[role]
            for field, pool in (("source", sources), ("wire", wires)):
                hashes = _hashes(group[field])
                if (type(group["rows"]) is not int or len(hashes) != len(group[field])
                        or len(hashes) > group["rows"]):
                    raise ValueError("invalid historical text coverage")
                pool.update(hashes)

    def digest(text):
        return hashlib.sha256(normalized_nomic_input(text).encode("utf-8")).hexdigest()

    def hits(rows, query):
        count = 0
        for row in rows:
            text = row["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("missing draft text")
            wire = nomic_wire_content(text, query=query)
            if digest(text) in sources or digest(wire) in wires:
                count += 1
        return count

    return {"text_history_sha256": actual, "normalized_text_checked": True,
            "document_text_hits": hits(corpus["documents"], False),
            "query_text_hits": hits(corpus["cases"], True)}


def screen(dataset, identities, history, expected_history_sha256, *, text_history=None,
           expected_text_history_sha256=None):
    """Screen pinned historical identities and optional normalized inputs offline."""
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
    if (text_history is None) != (expected_text_history_sha256 is None):
        raise ValueError("text history and pin required together")
    checks = {"normalized_text_checked": False}
    overlap = bool(doc_hits or query_hits)
    if text_history is not None:
        checks = _text_screen(corpus, roster, history_sha, text_history, expected_text_history_sha256)
        overlap |= bool(checks["document_text_hits"] or checks["query_text_hits"])
    return {
        "status": "overlap" if overlap else "inconclusive",
        "dataset_sha256": dataset_sha, "history_sha256": history_sha,
        "identities_sha256": hashlib.sha256(identities).hexdigest(),
        "historical_sources": len(sources), "historical_query_groups": len(groups),
        "documents_checked": len(documents), "queries_checked": len(queries),
        "document_hits": doc_hits, "query_hits": query_hits,
        **checks, "independence_verified": False,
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
    parser.add_argument("--text-history", type=Path)
    parser.add_argument("--text-history-sha256")
    args = parser.parse_args(argv)
    try:
        report = screen(
            _read(args.dataset), _read(args.identities), _read(args.history), args.history_sha256,
            text_history=_read(args.text_history) if args.text_history is not None else None,
            expected_text_history_sha256=args.text_history_sha256,
        )
    except ImportError:
        print(json.dumps({"status": "hub_unavailable", "independence_verified": False, "activation_allowed": False}))
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        print(json.dumps({"status": "invalid_input", "independence_verified": False, "activation_allowed": False}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 1 if report["status"] == "overlap" else 3


if __name__ == "__main__":
    raise SystemExit(main())
