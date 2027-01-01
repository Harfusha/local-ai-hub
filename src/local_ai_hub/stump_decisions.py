"""Portable CPU decision-stump ensemble over typed features."""
import math
from collections.abc import Mapping

from .classical_decisions import DecisionPrediction, LinearDecisionModel, _encode_features

FORMAT = "local-ai-hub-stump-decision-v1"
MAX_STUMPS = 32


def stump_features(encoded, splits):
    return {f"split{i}={str(encoded.get(feature, 0.0) > threshold).lower()}": 1.0
            for i, (feature, threshold) in enumerate(splits)}


class StumpDecisionModel(LinearDecisionModel):
    def __init__(self, artifact):
        if not isinstance(artifact, Mapping) or set(artifact) != {"format", "linear", "splits"} or artifact["format"] != FORMAT:
            raise ValueError("invalid stump artifact")
        splits = artifact["splits"]
        if not isinstance(splits, list) or not 1 <= len(splits) <= MAX_STUMPS:
            raise ValueError("invalid stump splits")
        clean = []
        for split in splits:
            if (not isinstance(split, list) or len(split) != 2 or not isinstance(split[0], str)
                    or not 1 <= len(split[0]) <= 257 or type(split[1]) not in (int, float)
                    or not math.isfinite(split[1])):
                raise ValueError("invalid stump split")
            clean.append((split[0], float(split[1])))
        super().__init__(artifact["linear"])
        allowed = {f"split{i}={side}" for i in range(len(clean)) for side in ("true", "false")}
        if set(self._weights) - allowed:
            raise ValueError("invalid stump weights")
        self._splits = tuple(clean)

    def predict(self, features, legal_options):
        if not isinstance(features, Mapping):
            return DecisionPrediction(None, None, None, "invalid_features")
        try:
            encoded = _encode_features(features)
            derived = {f"split{i}": encoded.get(feature, 0.0) > threshold
                       for i, (feature, threshold) in enumerate(self._splits)}
        except (ValueError, TypeError):
            return DecisionPrediction(None, None, None, "invalid_features")
        return super().predict(derived, legal_options)
