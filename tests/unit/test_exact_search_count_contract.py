from local_ai_hub.repo_tools import RepositoryTools


def test_exact_counts_buckets_and_lines_with_per_file_retention(tmp_path):
    content = "\n".join(
        "needle" if i in {0, 1, 3, 6, 9, 12} else "other" for i in range(13)
    )
    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text(content, encoding="utf-8")
    tools = RepositoryTools({
        "rag": {"extensions": [".py"]},
        "search": {
            "max_snippets_per_file": 2,
            "prefer_git_files": False,
            "use_ripgrep_if_available": False,
            "use_git_grep_fallback": False,
        },
    })
    pages = [
        tools.search(str(tmp_path), "needle", limit=2, offset=offset,
                     context_lines=1, exact_count=True)
        for offset in (0, 2, 4)
    ]
    for page in pages:
        assert page["success"] is True
        assert page["count_exact"] is True
        assert page["count_unit"] == "snippet_bucket"
        assert page["total_matches"] == 10
        assert page["matching_lines"] == 12
        assert page["retained_matches"] == 4
        assert page["truncated"] is True
        assert page["truncation_reasons"] == ["per_file_result_limit"]
    assert [page["has_more"] for page in pages] == [True, False, False]
    assert [len(page["results"]) for page in pages] == [2, 2, 0]
    identities = [(hit["path"], hit["start_line"]) for page in pages for hit in page["results"]]
    assert len(set(identities)) == 4
