import json

import pytest

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training.artifact_identity import sha256_file
from tools.model_training import benchmark_decision_shadow as shadow
from tools.model_training.train_decision_classical import write_artifact


def test_shadow_compares_only_development_rows_without_activation(tmp_path, monkeypatch):
    manifest = _synthetic_manifest(tmp_path)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    options = sorted(set(manifest["examples"][0]["sample"]["allowed_options"]))
    artifacts = []
    for name in ("baseline", "candidate"):
        artifact = {"format": "local-ai-hub-linear-decision-v1", "role": "context_budget",
                    "options": options, "bias": {option: float(index) for index, option in enumerate(options)},
                    "weights": {}, "temperature": 1.0, "min_probability": 0.0, "min_margin": 0.0}
        target = tmp_path / (name + ".json")
        write_artifact(target, artifact)
        artifacts.append(target)
    dev_samples = [row["sample"] for row in manifest["examples"] if row["split"] == "dev"]
    seen = []
    original = shadow.qualification_features

    def features(model, sample):
        assert sample in dev_samples
        seen.append(sample)
        return original(model, sample)

    monkeypatch.setattr(shadow, "qualification_features", features)
    kwargs = {"baseline": artifacts[0], "baseline_sha256": sha256_file(artifacts[0]),
              "candidate": artifacts[1], "candidate_sha256": sha256_file(artifacts[1])}
    result = shadow.benchmark_shadow(path, sha256_file(path), "context_budget", repetitions=2, **kwargs)
    assert result["split"] == "dev" and result["activation"] == "not_performed"
    assert result["qualification"] == "not_assessed"
    assert result["arms"]["baseline"]["quality"]["cases"] == len(dev_samples)
    assert result["arms"]["candidate"]["quality"]["cases"] == len(dev_samples)
    assert len(seen) == 2 * (1 + 3 * len(dev_samples))
    with pytest.raises(ValueError, match="artifact identity mismatch"):
        shadow.benchmark_shadow(path, sha256_file(path), "context_budget",
                                **{**kwargs, "candidate_sha256": "0" * 64})
    assert not (tmp_path / "active.json").exists()
