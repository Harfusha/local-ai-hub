from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_source_distribution_excludes_internal_superpowers_plans() -> None:
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")

    assert "recursive-include docs *.md" in manifest
    assert "prune docs/superpowers" in manifest


def test_sdist_keeps_vocab_contract_and_its_exact_carrier_source(tmp_path) -> None:
    from test_t19_packaged_sdk_smoke import _inputs

    contract = "tests/test_nomic_vocab_safe_contract.py"
    carrier = "tools/nomic_vocab_only_safe.cpp"
    for name in ("MANIFEST.in", contract, carrier):
        destination = tmp_path / name
        destination.parent.mkdir(exist_ok=True)
        destination.write_bytes((ROOT / name).read_bytes())
    for name in ("unrelated.cpp", "nomic_vocab_only_safe.exe", "llama.dll", "model.gguf"):
        (tmp_path / "tools" / name).write_bytes(b"fixture")

    selected = {path.relative_to(tmp_path).as_posix() for path in _inputs(tmp_path)}
    assert contract in selected
    assert {name for name in selected if name.startswith("tools/")} == {carrier}
