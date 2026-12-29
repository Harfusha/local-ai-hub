import hashlib
import json

import pytest

from tools.model_training import laya_backend


def _row(name):
    target = {"source": "indexed"}
    encoded = json.dumps(target, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {
        "id": name, "group_id": name, "state": {"case": name},
        "questions": {"source": {"options": ["indexed", "rag"]}}, "expected": target,
        "provenance": {
            "data_class": "synthetic_non_private", "fixture_id": name,
            "label_provenance": {"status": "verified", "method": "synthetic_fixture_oracle",
                                 "target_sha256": hashlib.sha256(encoded).hexdigest()},
        },
    }


def test_split_preserves_both_existing_outputs_when_second_write_fails(tmp_path, monkeypatch):
    source, train, evaluation = (tmp_path / f"{name}.jsonl" for name in ("source", "train", "evaluation"))
    source.write_text("".join(json.dumps(_row(name)) + "\n" for name in ("one", "two")), encoding="utf-8")
    train.write_bytes(b"previous train")
    evaluation.write_bytes(b"previous evaluation")
    from tools.model_training.dataset import _write_jsonl_atomic
    writes = []

    def fail_second(path, rows):
        writes.append(path)
        if len(writes) == 2:
            raise OSError("injected second write failure")
        return _write_jsonl_atomic(path, rows)

    monkeypatch.setattr("tools.model_training.dataset._write_jsonl_atomic", fail_second)
    with pytest.raises(OSError, match="injected"):
        laya_backend.split_laya_dataset(source, train, evaluation)
    assert train.read_bytes() == b"previous train"
    assert evaluation.read_bytes() == b"previous evaluation"
    assert set(tmp_path.iterdir()) == {source, train, evaluation}


def test_committed_split_reports_backup_cleanup_failure(tmp_path, monkeypatch):
    from pathlib import Path

    source, train, evaluation = (tmp_path / f"{name}.jsonl" for name in ("source", "train", "evaluation"))
    source.write_text("".join(json.dumps(_row(name)) + "\n" for name in ("one", "two")), encoding="utf-8")
    train.write_bytes(b"previous train")
    evaluation.write_bytes(b"previous evaluation")
    original_unlink = Path.unlink

    def fail_backup_cleanup(path, *args, **kwargs):
        if ".laya-backup-" in path.name:
            raise PermissionError("injected backup cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_backup_cleanup)
    result = laya_backend.split_laya_dataset(source, train, evaluation)
    assert laya_backend.validate_laya_dataset_pair(train, evaluation)["train_rows"] == 1
    pending = result["cleanup_pending"]
    assert len(pending) == 2
    assert {Path(path).read_bytes() for path in pending} == {b"previous train", b"previous evaluation"}


def test_stage_cleanup_failure_preserves_original_error(tmp_path, monkeypatch):
    from pathlib import Path

    source, train, evaluation = (tmp_path / f"{name}.jsonl" for name in ("source", "train", "evaluation"))
    source.write_text("".join(json.dumps(_row(name)) + "\n" for name in ("one", "two")), encoding="utf-8")
    train.write_bytes(b"previous train")
    evaluation.write_bytes(b"previous evaluation")
    from tools.model_training.dataset import _write_jsonl_atomic
    writes = []
    original_unlink = Path.unlink

    def fail_second(path, rows):
        writes.append(path)
        if len(writes) == 2:
            raise OSError("original stage failure")
        return _write_jsonl_atomic(path, rows)

    def fail_stage_cleanup(path, *args, **kwargs):
        if ".laya-stage-" in path.name:
            raise PermissionError("injected stage cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr("tools.model_training.dataset._write_jsonl_atomic", fail_second)
    monkeypatch.setattr(Path, "unlink", fail_stage_cleanup)
    with pytest.raises(OSError, match="original stage failure") as failure:
        laya_backend.split_laya_dataset(source, train, evaluation)
    assert any("cleanup pending" in note for note in failure.value.__notes__)
    assert train.read_bytes() == b"previous train"
    assert evaluation.read_bytes() == b"previous evaluation"


@pytest.mark.parametrize("existing", [True, False])
def test_split_rolls_back_if_second_publication_fails(tmp_path, monkeypatch, existing):
    source, train, evaluation = (tmp_path / f"{name}.jsonl" for name in ("source", "train", "evaluation"))
    source.write_text("".join(json.dumps(_row(name)) + "\n" for name in ("one", "two")), encoding="utf-8")
    if existing:
        train.write_bytes(b"previous train")
        evaluation.write_bytes(b"previous evaluation")
    original_replace = laya_backend.os.replace

    def fail_publish(src, dst):
        if dst == evaluation and ".laya-stage-" in str(src):
            raise OSError("injected publication failure")
        return original_replace(src, dst)

    monkeypatch.setattr(laya_backend.os, "replace", fail_publish)
    with pytest.raises(OSError, match="publication failure"):
        laya_backend.split_laya_dataset(source, train, evaluation)
    if existing:
        assert train.read_bytes() == b"previous train"
        assert evaluation.read_bytes() == b"previous evaluation"
        assert set(tmp_path.iterdir()) == {source, train, evaluation}
    else:
        assert set(tmp_path.iterdir()) == {source}
