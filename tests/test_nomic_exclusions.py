import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unicodedata

import pytest

from tools.check_nomic_exclusions import main


def _normalized_digest(value):
    normalized = " ".join(unicodedata.normalize("NFKC", value).split()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _text_history_fixture(tmp_path, kind):
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()

    def role(source, wire):
        return {"rows": 1, "source": [_normalized_digest(source)], "wire": [_normalized_digest(wire)]}

    history = {
        "query_group_encoding": "SHA256(UTF8(exact query_group_id))",
        "challenge512": {"sources": ["a" * 64]},
        "splits": {
            name: {"original": "6" * 64, "derived": "7" * 64,
                   "projects": {"sample": {"sources": [digit * 64], "query_groups": [letter * 64]}}}
            for name, digit, letter in [("train", "1", "b"), ("validation", "2", "c"), ("holdout", "3", "d")]
        },
    }
    dataset = {
        "documents": [{"document_id": "doc-private", "text": "Ｆoo   Straße"}],
        "cases": [{"case_id": "case-private", "text": "Ｂar   Straße"}],
    }
    identities = {
        "schema": "nomic_exclusion_inputs.v1",
        "dataset_sha256": digest(json.dumps(dataset).encode()),
        "source_sha256_by_document": {"doc-private": "0" * 64},
        "query_group_sha256_by_case": {"case-private": "f" * 64},
    }
    history_raw = json.dumps(history).encode()
    sets = {}
    for name in ("train", "validation", "holdout", "challenge512"):
        sets[name] = {
            "documents": role("other document", "search_document: other document"),
            "cases": role("other query", "search_query: other query"),
        }
        if name == "challenge512":
            sets[name].update(manifest_sha256="4" * 64, holdout_sha256="5" * 64)
        else:
            sets[name].update(original_sha256="6" * 64, derived_sha256="7" * 64)
    if kind == "source":
        sets["train"]["documents"] = role("foo strasse", "unrelated wire")
    if kind == "wire":
        sets["challenge512"]["cases"] = role("unrelated source", "search_query: bar strasse")
    if kind == "cross_role":
        sets["validation"]["cases"] = role("foo strasse", "unrelated wire")
    text_history = {
        "schema": "nomic-exclusion-text-identities.v1",
        "normalization": "SHA256(UTF8(' '.join(NFKC(value).split()).casefold()))",
        "purpose": "Overlap screening only",
        "qualification": False,
        "unicode": unicodedata.unidata_version,
        "prior_sha256": digest(history_raw),
        "sets": sets,
    }
    if kind == "origin":
        sets["train"]["original_sha256"] = "8" * 64
    elif kind == "rows":
        sets["train"]["documents"]["rows"] = 0
    elif kind == "duplicate":
        sets["train"]["documents"]["rows"] = 2
        sets["train"]["documents"]["source"] *= 2
    elif kind == "unicode":
        text_history["unicode"] = "0.0.0"
    elif kind == "prior":
        text_history["prior_sha256"] = "0" * 64
    elif kind == "challenge":
        del sets["challenge512"]["holdout_sha256"]
    elif kind == "malformed":
        sets["train"]["cases"]["wire"] = ["broken"]
    text_raw = json.dumps(text_history).encode()
    args = []
    for name, raw in (("dataset", json.dumps(dataset).encode()),
                      ("identities", json.dumps(identities).encode()),
                      ("history", history_raw), ("text-history", text_raw)):
        path = tmp_path / name
        path.write_bytes(raw)
        args.extend(["--" + name, str(path)])
    args.extend(["--history-sha256", digest(history_raw)])
    if kind != "missing_pin":
        args.extend(["--text-history-sha256", "0" * 64 if kind == "pin" else digest(text_raw)])
    return args


def test_text_history_never_silently_downgrades(tmp_path, capsys):
    args = _text_history_fixture(tmp_path, "none")
    script = Path(__file__).resolve().parents[1] / "tools" / "check_nomic_exclusions.py"
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(script), *args],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout) == {
        "status": "hub_unavailable", "independence_verified": False, "activation_allowed": False,
    }
    start = args.index("--text-history")
    del args[start:start + 2]
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"


@pytest.mark.parametrize("kind,code,document_hits,query_hits", [
    ("source", 1, 1, 0), ("wire", 1, 0, 1), ("cross_role", 1, 1, 0), ("none", 3, 0, 0),
    ("missing_pin", 2, None, None), ("pin", 2, None, None),
    ("origin", 2, None, None), ("prior", 2, None, None),
    ("rows", 2, None, None), ("duplicate", 2, None, None),
    ("unicode", 2, None, None), ("challenge", 2, None, None),
    ("malformed", 2, None, None),
])
def test_text_history_screen_is_bound_and_never_qualifies(
    kind, code, document_hits, query_hits, tmp_path, capsys,
):
    assert main(_text_history_fixture(tmp_path, kind)) == code
    output = capsys.readouterr().out
    assert "private" not in output and "Straße" not in output
    report = json.loads(output)
    assert report["independence_verified"] is report["activation_allowed"] is False
    if code != 2:
        assert report["normalized_text_checked"] is True
        assert report["document_text_hits"] == document_hits
        assert report["query_text_hits"] == query_hits
        assert report["status"] == ("overlap" if code == 1 else "inconclusive")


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
