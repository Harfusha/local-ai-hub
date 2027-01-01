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


def _historical_identities(roster, *, allow_partial=False):
    sources, groups = set(), set()
    if "challenge512" in roster or not allow_partial:
        challenge = roster.get("challenge512")
        if type(challenge) is not dict:
            raise ValueError("missing challenge identities")
        sources.update(_hashes(challenge.get("sources")))
    for split in roster["splits"].values():
        projects = split.get("projects") if type(split) is dict else None
        if type(projects) is not dict or not projects:
            raise ValueError("missing historical projects")
        for project in projects.values():
            if type(project) is not dict:
                raise ValueError("invalid historical project")
            sources.update(_hashes(project.get("sources")))
            groups.update(_hashes(project.get("query_groups")))
    return sources, groups


def _revision_screen(index, roster):
    """Compare declared Git snapshots separately from file and text reuse."""
    if "source_revisions" not in index:
        return None

    def revision(value):
        if type(value) is not str or not re.fullmatch("[0-9a-f]{40}", value):
            raise ValueError("invalid Git revision")
        return value

    revisions = index["source_revisions"]
    if type(revisions) is not list or not revisions:
        raise ValueError("missing candidate revisions")
    candidate = {revision(value) for value in revisions}
    if len(candidate) != len(revisions):
        raise ValueError("duplicate candidate revision")

    historical, missing = set(), set()
    for scope, split in roster["splits"].items():
        for project in split["projects"].values():
            if "revision" in project:
                historical.add(revision(project["revision"]))
            else:
                missing.add(scope)
    challenge = roster.get("challenge512", {})
    if "projects" not in challenge:
        missing.add("challenge512")
    else:
        projects = challenge["projects"]
        if type(projects) is not dict or not projects:
            raise ValueError("invalid challenge revision roster")
        historical.update(revision(value) for value in projects.values())
    return {"candidate_count": len(candidate), "historical_count": len(historical),
            "missing_scopes": sorted(missing), "matching_revisions": sorted(candidate & historical)}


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

    known = sources | wires

    def digest(text):
        return hashlib.sha256(normalized_nomic_input(text).encode("utf-8")).hexdigest()

    def hits(rows, query):
        count = 0
        for row in rows:
            text = row["text"]
            if not isinstance(text, str) or not text.strip():
                raise ValueError("missing draft text")
            wire = nomic_wire_content(text, query=query)
            if digest(text) in known or digest(wire) in known:
                count += 1
        return count

    return {"text_history_sha256": actual, "normalized_text_checked": True,
            "document_text_hits": hits(corpus["documents"], False),
            "query_text_hits": hits(corpus["cases"], True)}


def _training_screen(corpus, index, documents, queries, manifest_raw, expected_sha, triplets):
    """Check a pinned pipeline export in memory. Never emit examples or labels."""
    from local_ai_hub.nomic_managed_preset import normalized_nomic_input, nomic_wire_content
    from tools.model_training.nomic_training_runner import _training_triplet
    from tools.model_training.train_nomic_v2_moe import _seal_manifest, validate_disjoint_partitions

    def sha(raw):
        return hashlib.sha256(raw).hexdigest()

    def normalized(text):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("missing text")
        return sha(normalized_nomic_input(text).encode())

    if sha(manifest_raw) != _digest(expected_sha):
        raise ValueError("training manifest pin mismatch")
    manifest = json.loads(manifest_raw.decode(), object_pairs_hook=_unique)
    run = manifest["dataset_input"]
    if (manifest["schema"] != "nomic_v2_moe_training_manifest.v1"
            or manifest["manifest_sha256"] != _seal_manifest(manifest)["manifest_sha256"]
            or manifest["base_model"] != "nomic-ai/nomic-embed-text-v2-moe"
            or not re.fullmatch("[0-9a-f]{40}", manifest["base_model_revision"])
            or manifest["task_prefixes"] != {"query": "search_query: ", "document": "search_document: "}
            or run["sha256"] != sha(triplets) or type(run["row_count"]) is not int):
        raise ValueError("training export identity mismatch")
    _digest(manifest["approved_pipeline_sha256"])
    label = {"operator-reviewed-local": "human_reviewed", "synthetic-fixture": "synthetic_verified"}[
        manifest["data_class"]]
    rows = [json.loads(line, object_pairs_hook=_unique) for line in triplets.decode().split("\n") if line.strip()]
    if len(rows) != run["row_count"]:
        raise ValueError("training row count mismatch")
    validation = validate_disjoint_partitions(rows)
    splits = validation.pop("rows_by_split")
    if json.dumps(validation, sort_keys=True) != json.dumps(manifest["dataset_validation"], sort_keys=True):
        raise ValueError("training partition mismatch")

    repositories, sources, groups, texts = set(), set(), set(), set()
    for row in rows:
        repo = _digest(row["group_id"])
        if (row["label_source"] != label or row["negative_group_id"] != repo
                or row["query_group_id"] != repo):
            raise ValueError("unbound repository group")
        repositories.add(repo)
        groups.add(sha(repo.encode()))
        for role in ("positive", "negative"):
            source = _digest(row[role + "_source_sha256"])
            if source != sha(row[role].encode()):
                raise ValueError("unbound training source")
            sources.add(source)
        texts.update(normalized(row[key]) for key in ("query", "positive", "negative"))
    for split in splits.values():
        for row in split:
            # Include both validated triplets and the trainer's actual inputs.
            texts.update(normalized(row[key]) for key in ("query", "positive", "negative"))
            texts.update(normalized(value) for value in _training_triplet(row).values())

    def text_hits(items, query):
        count = 0
        for item in items:
            text = item["text"]
            wire = nomic_wire_content(text, query=query)
            count += normalized(text) in texts or normalized(wire) in texts
        return count

    doc_repos = _identities(corpus["documents"], "document_id", index["repository_sha256_by_document"])
    query_repos = _identities(corpus["cases"], "case_id", index["repository_sha256_by_case"])
    for items, key, mapping in ((corpus["cases"], "case_id", index["repository_sha256_by_case"]),
                                (corpus["documents"], "document_id", index["repository_sha256_by_document"])):
        for item in items:
            if "repository_sha256" in item and _digest(item["repository_sha256"]) != mapping[item[key]]:
                raise ValueError("inconsistent repository identity")
    hits = {
        "document_sources": sum(value in sources for value in documents),
        "query_groups": sum(value in groups for value in queries),
        "document_repositories": sum(value in repositories for value in doc_repos),
        "query_repositories": sum(value in repositories for value in query_repos),
        "document_texts": text_hits(corpus["documents"], False),
        "query_texts": text_hits(corpus["cases"], True),
    }
    return {"training_manifest_sha256": expected_sha, "training_triplets_sha256": run["sha256"],
            "training_counts": validation["counts"], "training_hits": hits,
            "training_synthetic": manifest["data_class"] == "synthetic-fixture"}


def screen(dataset, identities, history, expected_history_sha256, *, text_history=None,
           expected_text_history_sha256=None, training_manifest=None,
           expected_training_manifest_sha256=None, training_triplets=None):
    """Screen pinned historical identities and optional normalized inputs offline."""
    history_sha = hashlib.sha256(history).hexdigest()
    if history_sha != _digest(expected_history_sha256):
        raise ValueError("history pin mismatch")
    corpus, index, roster = (json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
                             for raw in (dataset, identities, history))
    dataset_sha = hashlib.sha256(dataset).hexdigest()
    if index.get("schema") == "nomic_disjoint_identity_projection.v1":
        if any(value is not None for value in (training_manifest,
                                                expected_training_manifest_sha256,
                                                training_triplets)):
            raise ValueError("projection lacks row identities required for training screening")
        if (text_history is None) != (expected_text_history_sha256 is None):
            raise ValueError("text history and pin required together")
        if (index.get("input_sha256") != dataset_sha
                or roster.get("query_group_encoding") != "SHA256(UTF8(exact query_group_id))"
                or set(roster.get("splits", {})) != {"train", "validation", "holdout"}):
            raise ValueError("projection identity contract mismatch")
        sets = index.get("identity_sets")
        if not isinstance(sets, dict):
            raise ValueError("invalid projection identity sets")
        documents = corpus.get("documents")
        cases = corpus.get("cases")
        counts = index.get("counts")
        if (not isinstance(documents, list) or not 1 <= len(documents) <= 80
                or not isinstance(cases, list) or not 1 <= len(cases) <= 80
                or type(counts) is not dict or any(type(n) is not int for n in counts.values())
                or counts != {"document": len(documents), "query": len(cases)}):
            raise ValueError("invalid projection corpus counts")
        for key in ("source_sha256", "query_group_id_sha256", "group_id_sha256",
                    "repo_id_sha256", "normalized_text_sha256"):
            values = sets.get(key)
            if not isinstance(values, list) or len(values) != len(set(values)):
                raise ValueError("invalid projection identity list")
            for value in values:
                _digest(value)
        sources, groups = _historical_identities(roster, allow_partial=True)
        # Only the query_group_id namespace has an exact encoding in this
        # history. An authored group or repository can share the same bytes.
        overlap_values = {
            "source_sha256": sorted(set(sets["source_sha256"]) & sources) if sets["source_sha256"] else None,
            "query_group_id_sha256": (sorted(set(sets["query_group_id_sha256"]) & groups)
                                      if sets["query_group_id_sha256"] else None),
            "group_id_sha256": None,
            "repo_id_sha256": None,
        }
        revisions = _revision_screen(index, roster)
        revision_hit = revisions is not None and bool(revisions["matching_revisions"])
        overlaps = {key: len(hits) if hits is not None else None for key, hits in overlap_values.items()}
        text_checks = {"normalized_text_checked": False}
        if text_history is not None:
            text_checks = _text_screen(corpus, roster, history_sha, text_history,
                                       expected_text_history_sha256)
        missing = index.get("missing_metadata_counts", {})
        if not isinstance(missing, dict) or any(type(value) is not int or value < 0 for value in missing.values()):
            raise ValueError("invalid projection missing metadata counts")
        return {
            "revision_screen": revisions,
            "status": "overlap" if (revision_hit or any(overlaps.values()) or any(
                value for key, value in text_checks.items() if key.endswith("_hits")
            )) else "inconclusive",
            "dataset_sha256": dataset_sha,
            "history_sha256": history_sha,
            "projection_sha256": hashlib.sha256(identities).hexdigest(),
            "challenge512_checked": "challenge512" in roster,
            "historical_sources": len(sources),
            "historical_query_groups": len(groups),
            "projection_identity_counts": {key: len(value) for key, value in sets.items()
                                            if isinstance(value, list)},
            "projection_historical_overlaps": overlaps,
            "projection_historical_overlap_digests": overlap_values,
            **text_checks,
            "missing_metadata_counts": missing,
            "independence_verified": False,
            "activation_allowed": False,
        }
    if (index["schema"] != "nomic_exclusion_inputs.v1" or index["dataset_sha256"] != dataset_sha
            or roster["query_group_encoding"] != "SHA256(UTF8(exact query_group_id))"
            or set(roster["splits"]) != {"train", "validation", "holdout"}):
        raise ValueError("identity contract mismatch")
    documents = _identities(corpus["documents"], "document_id", index["source_sha256_by_document"])
    queries = _identities(corpus["cases"], "case_id", index["query_group_sha256_by_case"])
    for case in corpus["cases"]:
        if "query_group_id" in case:
            group = case["query_group_id"]
            if (not isinstance(group, str) or not group.strip()
                    or hashlib.sha256(group.encode()).hexdigest() != index["query_group_sha256_by_case"][case["case_id"]]):
                raise ValueError("inconsistent query group")
    for doc in corpus["documents"]:
        if ("source_sha256" in doc
                and _digest(doc["source_sha256"]) != index["source_sha256_by_document"][doc["document_id"]]):
            raise ValueError("inconsistent source identity")
    sources, groups = _historical_identities(roster)
    doc_hits = sum(value in sources for value in documents)
    query_hits = sum(value in groups for value in queries)
    if (text_history is None) != (expected_text_history_sha256 is None):
        raise ValueError("text history and pin required together")
    checks = {"normalized_text_checked": False}
    overlap = bool(doc_hits or query_hits)
    if text_history is not None:
        checks = _text_screen(corpus, roster, history_sha, text_history, expected_text_history_sha256)
        overlap |= bool(checks["document_text_hits"] or checks["query_text_hits"])
    training = (training_manifest, expected_training_manifest_sha256, training_triplets)
    if any(value is not None for value in training):
        if any(value is None for value in training):
            raise ValueError("training manifest, pin and triplets required together")
        checks.update(_training_screen(corpus, index, documents, queries, *training))
        overlap |= any(checks["training_hits"].values())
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


def _read(path, *, limit=3_000_000):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("input too large")
    return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--identities", type=Path)
    parser.add_argument("--v3-archive", type=Path, help="Screen the pinned provisional V3 ZIP in memory")
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--history-sha256", required=True)
    parser.add_argument("--text-history", type=Path)
    parser.add_argument("--text-history-sha256")
    parser.add_argument("--historical-triplets", type=Path,
                        help="Check V3 against a train export pinned by the historical inventory")
    parser.add_argument("--training-manifest", type=Path)
    parser.add_argument("--training-manifest-sha256")
    parser.add_argument("--training-triplets", type=Path)
    args = parser.parse_args(argv)
    if args.v3_archive is not None:
        if args.dataset is not None or args.identities is not None:
            parser.error("--v3-archive supplies both dataset and identities")
    elif args.historical_triplets is not None:
        parser.error("--historical-triplets requires --v3-archive")
    elif args.dataset is None or args.identities is None:
        parser.error("provide both --dataset and --identities, or --v3-archive")
    try:
        extra = {}
        if args.v3_archive is not None:
            from tools.nomic_projection_anchors import screen_v3_archive
            if args.historical_triplets is not None:
                extra["historical_triplets"] = _read(args.historical_triplets, limit=10_000_000)
            check, inputs = screen_v3_archive, (_read(args.v3_archive), screen)
        else:
            check, inputs = screen, (_read(args.dataset), _read(args.identities))
        report = check(
            *inputs, _read(args.history), args.history_sha256,
            text_history=_read(args.text_history) if args.text_history is not None else None,
            expected_text_history_sha256=args.text_history_sha256,
            training_manifest=_read(args.training_manifest) if args.training_manifest is not None else None,
            expected_training_manifest_sha256=args.training_manifest_sha256,
            training_triplets=_read(args.training_triplets) if args.training_triplets is not None else None,
            **extra,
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
