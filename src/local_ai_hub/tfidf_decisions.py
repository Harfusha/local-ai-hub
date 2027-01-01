"""CPU TF-IDF features for optional classical decision candidates."""
import math
import re
from collections.abc import Mapping

from .classical_decisions import DecisionPrediction, LinearDecisionModel

FORMAT = "local-ai-hub-tfidf-decision-v1"
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def terms(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 16_384:
        raise ValueError("text must contain 1..16384 characters")
    words = [word[:48] for word in _WORDS.findall(text.casefold())]
    return words + [a + ":" + b for a, b in zip(words, words[1:])]


def vectorize(text, idf):
    counts = {}
    for term in terms(text):
        if term in idf:
            counts[term] = counts.get(term, 0) + 1
    values = {"tfidf:" + term: (1 + math.log(count)) * idf[term] for term, count in counts.items()}
    norm = math.sqrt(sum(value * value for value in values.values()))
    return {key: value / norm for key, value in values.items()} if norm else {}


def qualification_features(model, sample):
    from .hybrid_decisions import HybridDecisionModel
    if isinstance(model, HybridDecisionModel):
        return {"text": sample["input"].get("text"), "typed": sample["input"]["features"]}
    if isinstance(model, TfidfDecisionModel):
        return {"text": sample["input"].get("text")}
    return sample["input"]["features"]


def decision_text(content):
    """Use only request context, excluding model answers and tool outputs."""
    return "\n".join(content[key] for key in ("task_input", "context_excerpt")
                     if isinstance(content.get(key), str))[:16_384] if isinstance(content, Mapping) else ""


class TfidfDecisionModel(LinearDecisionModel):
    def __init__(self, artifact):
        if set(artifact) != {"format", "linear", "idf"} or artifact["format"] != FORMAT:
            raise ValueError("invalid TF-IDF artifact")
        idf = artifact["idf"]
        if not isinstance(idf, dict) or not 1 <= len(idf) <= 1024 or any(
            not isinstance(key, str) or not re.fullmatch(r"[^\W_]{1,48}(?::[^\W_]{1,48})?", key)
            or type(value) not in (int, float) or not math.isfinite(value) or value <= 0
            for key, value in idf.items()
        ):
            raise ValueError("invalid TF-IDF vocabulary")
        self.idf = dict(idf)
        super().__init__(artifact["linear"])

    def predict(self, features, legal_options):
        try:
            encoded = vectorize(features.get("text"), self.idf)
        except (AttributeError, ValueError):
            return DecisionPrediction(None, None, None, "invalid_text")
        if not encoded:
            return DecisionPrediction(None, None, None, "unknown_vocabulary")
        return super().predict(encoded, legal_options)
