"""Small, dependency-free CPU inference for typed advisory decisions.

Artifacts are JSON linear classifiers over caller-supplied typed features. This
module does not authorize options, load training code, or inspect raw prompt data.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


_FORMAT = "local-ai-hub-linear-decision-v1"
_MAX_ARTIFACT_BYTES = 4 * 1024 * 1024
_MAX_FEATURES = 4096


@dataclass(frozen=True)
class DecisionPrediction:
    suggestion: str | None
    probability: float | None
    margin: float | None
    reason: str


class LinearDecisionModel:
    """Sparse multinomial logistic regression with fail-closed legal masking."""

    def __init__(self, artifact: Mapping[str, Any]) -> None:
        if set(artifact) != {
            "format", "role", "options", "bias", "weights", "temperature",
            "min_probability", "min_margin",
        }:
            raise ValueError("decision artifact fields do not match schema")
        if artifact["format"] != _FORMAT:
            raise ValueError("unsupported decision artifact format")
        role = artifact["role"]
        options = artifact["options"]
        bias = artifact["bias"]
        weights = artifact["weights"]
        if not isinstance(role, str) or not role or len(role) > 64:
            raise ValueError("invalid decision role")
        if (not isinstance(options, list) or not options or len(options) > 128
                or any(not isinstance(item, str) or not item or len(item) > 64 for item in options)
                or len(set(options)) != len(options)):
            raise ValueError("invalid decision options")
        if not isinstance(bias, dict) or set(bias) != set(options):
            raise ValueError("decision bias must define every option")
        if not isinstance(weights, dict) or len(weights) > _MAX_FEATURES:
            raise ValueError("invalid decision weights")
        clean_bias = {option: _finite_number(bias[option], "bias") for option in options}
        clean_weights: dict[str, dict[str, float]] = {}
        for feature, row in weights.items():
            if not isinstance(feature, str) or not feature or len(feature) > 192:
                raise ValueError("invalid decision feature")
            if not isinstance(row, dict) or set(row) - set(options):
                raise ValueError("invalid decision weight row")
            clean_weights[feature] = {option: _finite_number(weight, "weight") for option, weight in row.items()}
        temperature = _finite_number(artifact["temperature"], "temperature")
        min_probability = _finite_number(artifact["min_probability"], "min_probability")
        min_margin = _finite_number(artifact["min_margin"], "min_margin")
        if temperature <= 0 or not 0 <= min_probability <= 1 or not 0 <= min_margin <= 1:
            raise ValueError("invalid calibration thresholds")
        self.role = role
        self.options = tuple(options)
        self._bias = clean_bias
        self._weights = clean_weights
        self._temperature = temperature
        self._min_probability = min_probability
        self._min_margin = min_margin

    @classmethod
    def load(cls, path: str | Path) -> "LinearDecisionModel":
        artifact_path = Path(path)
        if artifact_path.stat().st_size > _MAX_ARTIFACT_BYTES:
            raise ValueError("decision artifact exceeds size limit")
        with artifact_path.open("r", encoding="utf-8") as stream:
            artifact = json.load(stream)
        return cls.from_dict(artifact)

    @classmethod
    def from_dict(cls, artifact: dict) -> "LinearDecisionModel":
        if not isinstance(artifact, dict):
            raise ValueError("decision artifact must be an object")
        if artifact.get("format") == "local-ai-hub-hybrid-decision-v1":
            from .hybrid_decisions import HybridDecisionModel
            return HybridDecisionModel(artifact)
        if artifact.get("format") == "local-ai-hub-mlp-decision-v1":
            from .mlp_decisions import MlpDecisionModel
            return MlpDecisionModel(artifact)
        if artifact.get("format") == "local-ai-hub-stump-decision-v1":
            from .stump_decisions import StumpDecisionModel
            return StumpDecisionModel(artifact)
        if artifact.get("format") == "local-ai-hub-tfidf-decision-v1":
            from .tfidf_decisions import TfidfDecisionModel
            return TfidfDecisionModel(artifact)
        return cls(artifact)

    def predict(self, features: Mapping[str, Any], legal_options: Any) -> DecisionPrediction:
        if not isinstance(features, Mapping):
            return DecisionPrediction(None, None, None, "invalid_features")
        if type(legal_options) not in (list, tuple, set, frozenset):
            return DecisionPrediction(None, None, None, "invalid_legal_options")
        legal = tuple(option for option in self.options if option in legal_options)
        if len(legal) < 2 or any(not isinstance(item, str) for item in legal_options):
            return DecisionPrediction(None, None, None, "insufficient_legal_options")
        encoded = _encode_features(features)
        scores = {option: self._bias[option] for option in legal}
        for feature, value in encoded.items():
            row = self._weights.get(feature)
            if row:
                for option in legal:
                    scores[option] += row.get(option, 0.0) * value
        logits = {option: score / self._temperature for option, score in scores.items()}
        peak = max(logits.values())
        exp_scores = {option: math.exp(max(-80.0, score - peak)) for option, score in logits.items()}
        total = sum(exp_scores.values())
        ranked = sorted(((value / total, option) for option, value in exp_scores.items()), reverse=True)
        probability, suggestion = ranked[0]
        margin = probability - ranked[1][0]
        if probability < self._min_probability or margin < self._min_margin:
            return DecisionPrediction(None, probability, margin, "low_confidence")
        return DecisionPrediction(suggestion, probability, margin, "selected")


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be finite numeric")
    return float(value)


def _encode_features(features: Mapping[str, Any]) -> dict[str, float]:
    if len(features) > _MAX_FEATURES:
        raise ValueError("too many decision features")
    result: dict[str, float] = {}
    for name, value in features.items():
        if not isinstance(name, str) or not name or len(name) > 128:
            raise ValueError("invalid decision feature name")
        if isinstance(value, bool):
            result[f"{name}={str(value).lower()}"] = 1.0
        elif isinstance(value, (int, float)):
            number = _finite_number(value, "feature")
            if number:
                result[name] = number
        elif isinstance(value, str):
            if len(value) > 128:
                raise ValueError("decision categorical feature too long")
            result[f"{name}={value}"] = 1.0
        elif value is not None:
            raise ValueError("decision features must be scalar")
    return result
