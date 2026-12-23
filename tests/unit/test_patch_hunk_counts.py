import pytest

from local_ai_hub.service_code_assist import validate_patch


@pytest.mark.parametrize("extra", ["+unexpected", "-unexpected", " unexpected"])
def test_patch_rejects_lines_beyond_declared_hunk(extra):
    patch = "--- a/example.py\n+++ b/example.py\n@@ -1 +1 @@\n-old\n+new\n" + extra + "\n"
    result = validate_patch(None, {"patch": patch})
    assert result["syntax_valid"] is False
    assert result["valid"] is False
    assert any("hunk counts" in error for error in result["errors"])


def test_patch_accepts_following_file_and_no_newline_marker():
    patch = ("--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
             "\\ No newline at end of file\n"
             "--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-before\n+after\n")
    result = validate_patch(None, {"patch": patch})
    assert result["syntax_valid"] is True, result
    assert result["valid"] is True
