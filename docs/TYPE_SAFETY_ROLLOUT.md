# Type safety scope

`python -m mypy` uses `strict = true` for the explicit `tool.mypy.files` set in
[pyproject.toml](../pyproject.toml). That list is the maintained source of truth;
it currently selects 24 modules, not the entire application. The `typing` job in
[CI](../.github/workflows/ci.yml) runs the configured set on Python 3.11 and 3.13.

Install the development extra, then run from the repository root:

```bash
python -m mypy
```

When extracting a new API boundary, add its path to `tool.mypy.files` and verify
the configured gate. Keep lightweight contracts independent of heavy runtime
imports where possible; shared identity enums should not require importing the
application engine.

A passing result establishes the checked modules' static typing under the
selected configuration. It does not establish whole-repository type coverage,
runtime correctness, or the health of an installed Hub. Some large service and
transport modules remain outside the configured strict set. See
[testing](TESTING.md) for the other checks.
