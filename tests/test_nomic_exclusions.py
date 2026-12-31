import hashlib
import json

import pytest

from tools.check_nomic_exclusions import main


@pytest.mark.parametrize("kind,exit_code", [
    ("train", 1), ("validation", 1), ("holdout", 1), ("challenge", 1),
    ("unknown", 3), ("wrong_pin", 2), ("wrong_dataset", 2), ("missing_id", 2),
    ("extra_id", 2), ("duplicate", 2), ("missing_split", 2), ("malformed", 2),
])
def test_offline_screen_never_claims_independence(kind, exit_code, tmp_path, capsys):
    history = {
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "challenge512": {"sources": ["a" * 64]},
        "splits": {name: {"projects": {"sample": {
            "sources": [digit * 64], "query_groups": [letter * 64],
        }}} for name, digit, letter in [("train", "1", "b"), ("validation", "2", "c"), ("holdout", "3", "d")]},
    }
    dataset = {"documents": [{"document_id": "doc-private", "text": "private text"}],
               "cases": [{"case_id": "case-private"}]}
    index = {
        "schema": "nomic_exclusion_inputs.v1",
        "dataset_sha256": hashlib.sha256(json.dumps(dataset).encode()).hexdigest(),
        "source_sha256_by_document": {"doc-private": {"challenge": "a", "train": "1"}.get(kind, "0") * 64},
        "query_group_sha256_by_case": {"case-private": {"validation": "c", "holdout": "d"}.get(kind, "f") * 64},
    }
    if kind == "wrong_dataset":
        dataset["cases"][0]["text"] = "changed"
    if kind == "missing_id":
        index["source_sha256_by_document"].clear()
    if kind == "extra_id":
        index["query_group_sha256_by_case"]["extra"] = "0" * 64
    if kind == "missing_split":
        del history["splits"]["validation"]
    if kind == "malformed":
        history["challenge512"]["sources"] = ["broken"]
    args = []
    for key, obj in (("dataset", dataset), ("identities", index), ("history", history)):
        raw = json.dumps(obj).encode()
        if kind == "duplicate" and key == "identities":
            raw = b'{"schema":"ignored",' + raw[1:]
        path = tmp_path / key
        path.write_bytes(raw)
        args.extend(["--" + key, str(path)])
    pin = "0" * 64 if kind == "wrong_pin" else hashlib.sha256(raw).hexdigest()
    assert main(args + ["--history-sha256", pin]) == exit_code
    output = capsys.readouterr().out
    assert "private" not in output
    report = json.loads(output)
    assert report["independence_verified"] is report["activation_allowed"] is False
    if exit_code == 1:
        assert report["document_hits"] + report["query_hits"] == 1
    if exit_code == 3:
        assert report["status"] == "inconclusive"
        assert report["historical_sources"] == 4 and report["historical_query_groups"] == 3
