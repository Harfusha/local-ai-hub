import pytest

from local_ai_hub.preprocess_scheduler import PreprocessSchedulerMixin


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-32"])
def test_rag_reconciliation_detects_bom_whitespace(tmp_path, encoding):
    path = tmp_path / "source.py"
    path.write_bytes(" \r\n\t".encode(encoding))
    assert not PreprocessSchedulerMixin._completed_rag_path_has_content(str(tmp_path), path.name)
    path.write_bytes("def example(): pass\n".encode(encoding))
    assert PreprocessSchedulerMixin._completed_rag_path_has_content(str(tmp_path), path.name)
