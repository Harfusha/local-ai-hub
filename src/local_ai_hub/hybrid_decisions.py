"""Portable typed and TF-IDF Decision feature combination."""
import hashlib
import math
from collections.abc import Mapping

from .classical_decisions import DecisionPrediction, LinearDecisionModel, _encode_features
from .tfidf_decisions import FORMAT as TEXT_FORMAT, TfidfDecisionModel, vectorize

FORMAT = "local-ai-hub-hybrid-decision-v1"


def hybrid_features(encoded, text, idf):
    features = vectorize(text, idf)
    for name, value in sorted(encoded.items())[:2048]:
        key = "typed:" + hashlib.sha256(name.encode("utf-8")).hexdigest()
        features[key] = math.copysign(math.log1p(min(abs(value), 1e6)), value)
    return features


class HybridDecisionModel(TfidfDecisionModel):
    def __init__(self, artifact):
        if not isinstance(artifact, Mapping) or set(artifact) != {"format", "linear", "idf"} or artifact["format"] != FORMAT:
            raise ValueError("invalid hybrid artifact")
        super().__init__({**artifact, "format": TEXT_FORMAT})

    def predict(self, features, legal_options):
        try:
            if not isinstance(features, Mapping) or not isinstance(features.get("typed"), Mapping):
                raise ValueError("typed features required")
            combined = hybrid_features(_encode_features(features["typed"]), features.get("text"), self.idf)
        except (ValueError, TypeError, OverflowError):
            return DecisionPrediction(None, None, None, "invalid_features")
        return LinearDecisionModel.predict(self, combined, legal_options)
