"""Revalidate and explicitly label the frozen exact-anchor structural corpus.

No new source mining, model ranking, semantic judgments, or changes to original
files. A separate local output is written only after pinned source and labels
are checked. Unresolved structural cases are not promoted to full qrels.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any, Mapping

from .embedding_training_dataset import validate_partitions, validate_train

FILES = ("train.jsonl", "train-qrels.json", "validation.json", "holdout.json")
CODE_EXTENSIONS = {".py", ".ts", ".tsx", ".php", ".cs"}
KINDS = {"definition", "test_definition", "direct_call", "test_call", "constant", "import", "raise"}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _query(case: dict, doc: dict, evidence: dict) -> str:
    language, kind = case["language"], evidence["kind"]
    p, s, a = doc["source_path"], doc["symbol"], evidence["anchor"]
    if language not in ("en", "cs") or kind not in KINDS:
        raise ValueError("unsupported_structural_query")
    en = language == "en"
    if kind == "definition":
        return f"Where is `{s}` defined in `{p}`?" if en else f"Kde je v souboru `{p}` definice symbolu `{s}`?"
    if kind == "constant":
        v = doc["literal"]
        return f"Which declaration sets `{s}` to `{v}` in `{p}`?" if en else f"Kde se v `{p}` nastavuje konstanta `{s}` na hodnotu `{v}`?"
    if kind == "import":
        i, m = doc["imported"], doc["module"]
        return f"Which import brings `{i}` {m} into `{p}`?" if en else f"Kter\xfd import p\u0159iv\xe1d\xed `{i}` do `{p}` ({m})?"
    if kind == "raise":
        return f"Which function in `{p}` raises `{a}` explicitly?" if en else f"Kter\xe1 funkce v souboru `{p}` v\xfdslovn\u011b vyvol\xe1v\xe1 v\xfdjimku `{a}`?"
    if kind == "test_definition":
        return f"Where is the test `{s}` implemented in `{p}`?" if en else f"Kde je v `{p}` implementov\xe1n test `{s}`?"
    if kind == "test_call":
        return f"Which test in `{p}` directly calls `{a}`?" if en else f"Kter\xfd test v `{p}` p\u0159\xedmo vol\xe1 `{a}`?"
    return f"Which named function or method in `{p}` directly calls `{a}`?" if en else f"Kter\xe1 pojmenovan\xe1 funkce nebo metoda v souboru `{p}` p\u0159\xedmo vol\xe1 `{a}`?"


def _anchor_pattern(anchor: str) -> re.Pattern[str]:
    if not IDENTIFIER.fullmatch(anchor):
        raise ValueError("unsupported_structural_anchor")
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(anchor) + r"(?![A-Za-z0-9_])", re.I)


def explicit_structural_judgments(case: dict, documents: Mapping[str, dict]) -> list[str]:
    """Existing audited positive plus exact-anchor non-answering candidates.

    This is only applicable to the exact structural question templates. An
    absent anchor does not imply semantic non-relevance for arbitrary queries.
    Caller must independently verify every document against its pinned blob.
    """
    positives, candidates = case["relevant_document_ids"], case["candidate_document_ids"]
    if len(positives) != 1 or len(candidates) < 3 or len(set(candidates)) != len(candidates) or not set(positives) < set(candidates):
        raise ValueError("ambiguous_structural_candidates")
    if "judged_negative_document_ids" in case or "unjudged_document_ids" in case:
        raise ValueError("existing_judgments_must_not_be_replaced")
    evidence = case["label_evidence"]
    pos = documents[positives[0]]
    a, kind = evidence["anchor"], evidence["kind"]
    pattern = _anchor_pattern(a)
    code = pos["text"].split("\n", 1)[1]
    if (case["group_id"] != pos["group_id"] or
            any(evidence[k] != pos[k] for k in ("source_commit", "source_path", "source_sha256", "line_start", "line_end"))
            or _query(case, pos, evidence) != case["text"] or not pattern.search(code)):
        raise ValueError("structural_positive_not_verified")
    expected_kind = "import" if kind == "import" else "constant" if kind == "constant" else "function"
    if pos["node_kind"] != expected_kind:
        raise ValueError("structural_positive_node_mismatch")
    if kind in ("definition", "test_definition", "constant") and pos["symbol"] != a:
        raise ValueError("structural_symbol_mismatch")
    if kind in ("direct_call", "test_call") and not re.search(re.escape(a) + r"\s*\(", code):
        raise ValueError("direct_call_not_visible")
    if kind == "raise" and not re.search(r"\braise\s+" + re.escape(a) + r"\b", code):
        raise ValueError("direct_raise_not_visible")
    if kind == "constant" and (pos["literal"] != evidence["literal"] or pos["literal"] not in code):
        raise ValueError("constant_value_not_visible")
    if kind == "import" and (pos["imported"] != evidence["imported"] or pos["module"] != evidence["module"]):
        raise ValueError("import_identity_mismatch")
    negatives = []
    for identifier in candidates:
        if identifier in positives:
            continue
        neg = documents[identifier]
        text = neg["text"].split("\n", 1)[1]
        if neg["group_id"] != pos["group_id"] or neg["symbol"].casefold() == pos["symbol"].casefold() or pattern.search(text):
            raise ValueError("structural_negative_uncertain")
        # An aliased import asks about the imported name, not merely its alias.
        # For a candidate in the queried file, a separate visible original name
        # makes absence of the alias insufficient to call it an exact non-answer.
        if (kind == "import" and neg["source_path"] == pos["source_path"] and pos["imported"] != a
                and re.search(r"(?<![A-Za-z0-9_])" + re.escape(pos["imported"]) + r"(?![A-Za-z0-9_])", text, re.I)):
            raise ValueError("import_alias_negative_uncertain")
        negatives.append(identifier)
    return negatives


def _verified_blob_document(doc: dict, raw: bytes) -> None:
    if digest(raw) != doc["source_sha256"]:
        raise ValueError("pinned_source_hash_mismatch")
    start, end = doc["line_start"], doc["line_end"]
    lines = raw.decode("utf-8", "strict").splitlines()
    suffix = doc["text"].split("\n", 1)
    if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines)
            or len(suffix) != 2 or suffix[0] != doc["source_path"] or suffix[1] not in "\n".join(lines[start-1:end])):
        raise ValueError("pinned_source_span_mismatch")


def verify_pinned_sources(documents: Mapping[str, dict], repositories: Mapping[str, Path], commits: Mapping[str, str]) -> int:
    groups: dict[str, dict[tuple[str, str], list[dict]]] = collections.defaultdict(lambda: collections.defaultdict(list))
    for doc in documents.values():
        project, commit, file = doc["group_id"], doc["source_commit"], doc["source_path"]
        path = PurePosixPath(file)
        if (project not in repositories or commits.get(project) != commit or not COMMIT.fullmatch(commit)
                or path.is_absolute() or ".." in path.parts or path.suffix not in CODE_EXTENSIONS
                or any(c in file for c in ("\n", "\r", "\0", "\\"))):
            raise ValueError("source_outside_frozen_code_scope")
        groups[project][commit, file].append(doc)
    files = 0
    for project, refs in groups.items():
        root = repositories[project].resolve(strict=True)
        top = subprocess.check_output(["git", "-C", str(root), "rev-parse", "--show-toplevel"], text=True, encoding="utf-8").strip()
        if Path(top).resolve(strict=True) != root:
            raise ValueError("repository_scope_mismatch")
        with subprocess.Popen(["git", "-C", str(root), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            assert process.stdin is not None and process.stdout is not None
            for (commit, file), rows in refs.items():
                process.stdin.write(f"{commit}:{file}\n".encode("utf-8")); process.stdin.flush()
                head = process.stdout.readline().strip().split()
                if len(head) != 3 or head[1] != b"blob":
                    raise ValueError("pinned_source_blob_unavailable")
                length = int(head[2])
                if not 0 < length <= 8 * 1024 * 1024:
                    raise ValueError("pinned_source_blob_size_invalid")
                raw = process.stdout.read(length)
                if len(raw) != length or process.stdout.read(1) != b"\n":
                    raise ValueError("pinned_source_blob_incomplete")
                for doc in rows:
                    _verified_blob_document(doc, raw)
                files += 1
            process.stdin.close()
            if process.wait(timeout=10) != 0:
                raise ValueError("pinned_source_verification_failed")
    return files


def recover(source: Path, output: Path, repositories: Mapping[str, Path]) -> dict[str, Any]:
    source = source.resolve(strict=True)
    if output.exists() or output.resolve().parent != source.parent or not output.name.startswith("retrieval-explicit-"):
        raise ValueError("choose_new_explicit_sibling_output")
    audit = json.loads((source / "source-evidence-audit.json").read_text(encoding="utf-8"))
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    raw_files = {name: (source / name).read_bytes() for name in FILES}
    for name, raw in raw_files.items():
        audited = audit["source_corpus_artifact_hashes"][name]
        if digest(raw) != audited["sha256"] or len(raw) != audited["bytes"] or manifest["files"][name] != audited:
            raise ValueError("original_frozen_artifact_mismatch")
    sets = {name: json.loads(raw_files[name + ".json"]) for name in ("train-qrels", "validation", "holdout")}
    commits = {row["project"]: row["commit"] for row in manifest["projects"]}
    if set(commits) != set(repositories):
        raise ValueError("exact_frozen_repository_map_required")
    docs = {}
    for dataset in sets.values():
        for doc in dataset["documents"]:
            if docs.setdefault(doc["document_id"], doc) != doc:
                raise ValueError("document_identity_conflict")
    verified_files = verify_pinned_sources(docs, repositories, commits)
    excluded = collections.Counter()
    accepted_cases: dict[str, dict] = {}
    counts = {}
    for name, dataset in sets.items():
        retained = []
        for case in dataset["cases"]:
            try:
                negatives = explicit_structural_judgments(case, docs)
            except ValueError as exc:
                # Preserve all original material unchanged; no partially judged
                # list can enter the full-qrels derivative.
                excluded[str(exc)] += 1
                continue
            item = {**case, "judged_negative_document_ids": negatives}
            retained.append(item)
            if name == "train-qrels":
                accepted_cases[item["case_id"]] = item
        used = {identifier for c in retained for identifier in c["candidate_document_ids"]}
        dataset["documents"] = [doc for doc in dataset["documents"] if doc["document_id"] in used]
        dataset["cases"] = retained
        dataset["provenance"].update(judgment_scope="structural_exact_anchor_revalidated", semantic_relevance_claim=False,
            original_audited_sha256=digest(raw_files[name + ".json"]),
            independent_label_rule="exact named structural question and pinned source; not broad semantic relevance")
        counts[name] = {"cases": len(retained), "judged_negatives": sum(len(c["judged_negative_document_ids"]) for c in retained)}
    train = []
    for line in raw_files["train.jsonl"].decode("utf-8").splitlines():
        row = json.loads(line)
        case = accepted_cases.get(row["judgment_id"])
        if case is None:
            continue
        p, n = row["positive_document_id"], row["negative_document_id"]
        if (row["query"] != case["text"] or p not in case["relevant_document_ids"] or n not in case["judged_negative_document_ids"]
                or row["positive"] != docs[p]["text"] or row["negative"] != docs[n]["text"]):
            raise ValueError("frozen_train_judgment_mismatch")
        train.append(row)
    validate_train(train)
    partition = validate_partitions(train, sets["validation"], sets["holdout"])
    report = {"schema": "explicit-frozen-structural-derivative.v1", "scope": "structural exact-anchor only; no semantic gold",
              "verified_source_documents": len(docs), "verified_source_blobs": verified_files, "counts": counts,
              "excluded_cases": dict(excluded), "train_triplets": len(train), "partition_validation": partition,
              "original_audit_sha256": digest((source / "source-evidence-audit.json").read_bytes()),
              "original_artifact_sha256": {name: digest(raw) for name, raw in raw_files.items()},
              "model_inference_performed": False, "originals_modified": False, "raw_content_exported": False}
    output.mkdir(exist_ok=False)
    output_files = {"train.jsonl": "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in train)}
    output_files.update({name + ".json": json.dumps(dataset, ensure_ascii=False, sort_keys=True) for name, dataset in sets.items()})
    for name, content in output_files.items():
        (output / name).write_bytes(content.encode("utf-8"))
    report["output_artifact_sha256"] = {name: digest((output / name).read_bytes()) for name in output_files}
    (output / "manifest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--repo-map", type=Path, required=True, help="Exact authorized local repository group/path map")
    args = parser.parse_args()
    repositories = {key: Path(value) for key, value in json.loads(args.repo_map.read_text(encoding="utf-8")).items()}
    print(json.dumps(recover(args.source_dir, args.output_dir, repositories), indent=2))


if __name__ == "__main__":
    main()
