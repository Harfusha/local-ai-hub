"""Portable, bounded one-hidden-layer CPU Decision inference."""
from copy import deepcopy
import math
from collections.abc import Mapping

from .classical_decisions import DecisionPrediction, LinearDecisionModel, _encode_features

FORMAT = "local-ai-hub-mlp-decision-v1"
MAX_INPUTS = 64
MAX_HIDDEN = 8
MAX_OPTIONS = 32


def mlp_logits(encoded, network):
    inputs = [max(-5.0, min(5.0, (max(-1e6, min(1e6, encoded.get(name, 0.0))) - mean) / scale))
              for name, mean, scale in zip(network["features"], network["means"], network["scales"], strict=True)]
    hidden = [math.tanh(bias + sum(w * x for w, x in zip(row, inputs, strict=True)))
              for row, bias in zip(network["hidden_weights"], network["hidden_bias"], strict=True)]
    return [bias + sum(w * x for w, x in zip(row, hidden, strict=True))
            for row, bias in zip(network["output_weights"], network["output_bias"], strict=True)]


class MlpDecisionModel(LinearDecisionModel):
    def __init__(self, artifact):
        if (not isinstance(artifact, Mapping) or set(artifact) != {"format", "linear", "network"}
                or artifact["format"] != FORMAT):
            raise ValueError("invalid MLP artifact")
        super().__init__(artifact["linear"])
        net = artifact["network"]
        keys = {"features", "means", "scales", "hidden_weights", "hidden_bias", "output_weights", "output_bias"}
        if not isinstance(net, dict) or set(net) != keys:
            raise ValueError("invalid MLP network")
        features, hidden, outputs = net["features"], net["hidden_bias"], len(self.options)
        if (not isinstance(features, list) or not 1 <= len(features) <= MAX_INPUTS
                or any(not isinstance(f, str) or not 1 <= len(f) <= 257 for f in features)
                or len(set(features)) != len(features) or not isinstance(hidden, list)
                or not 1 <= len(hidden) <= MAX_HIDDEN or outputs > MAX_OPTIONS):
            raise ValueError("invalid MLP dimensions")

        def vector(value, size):
            return (isinstance(value, list) and len(value) == size
                    and all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= 1e6 for x in value))

        def matrix(value, rows, columns):
            return isinstance(value, list) and len(value) == rows and all(vector(row, columns) for row in value)

        if (not vector(net["means"], len(features)) or not vector(net["scales"], len(features))
                or any(x <= 0 for x in net["scales"]) or not vector(hidden, len(hidden))
                or not matrix(net["hidden_weights"], len(hidden), len(features))
                or not matrix(net["output_weights"], outputs, len(hidden))
                or not vector(net["output_bias"], outputs)):
            raise ValueError("invalid MLP parameters")
        expected = {f"logit{i}": {option: 1.0} for i, option in enumerate(self.options)}
        if self._weights != expected or any(self._bias.values()):
            raise ValueError("invalid MLP output projection")
        self._network = deepcopy(net)

    def predict(self, features, legal_options):
        if not isinstance(features, Mapping):
            return DecisionPrediction(None, None, None, "invalid_features")
        try:
            logits = mlp_logits(_encode_features(features), self._network)
        except (ValueError, TypeError, OverflowError):
            return DecisionPrediction(None, None, None, "invalid_features")
        return super().predict({f"logit{i}": value for i, value in enumerate(logits)}, legal_options)
