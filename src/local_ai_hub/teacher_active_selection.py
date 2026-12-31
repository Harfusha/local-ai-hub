"""Deterministic active-learning selection over queued observation metadata."""
from __future__ import annotations

from collections import Counter
import math
from typing import Any


def select_teacher_candidates(rows: list[dict], *, limit: int, now: float) -> list[dict]:
    """Rank unreviewed hints only. These signals never become training labels."""
    if type(limit) is not int or not 1 <= limit <= 16 or len(rows) > 500:
        raise ValueError("invalid active-learning selection bounds")
    if type(now) not in (int, float) or not math.isfinite(now):
        raise ValueError("invalid selection time")
    candidates = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid queue row")
        qid = row.get("queue_id")
        if (type(qid) is not str or len(qid) != 32
                or any(c not in "0123456789abcdef" for c in qid) or qid in seen):
            raise ValueError("invalid or duplicate queue identity")
        seen.add(qid)
        sample = row.get("sample")
        if not isinstance(sample, dict) or row.get("task") not in ("decision", "embedding", "preprocessing"):
            raise ValueError("invalid queue sample or task")
        quality = sample.get("quality") if isinstance(sample.get("quality"), dict) else {}
        result = sample.get("result") if isinstance(sample.get("result"), dict) else {}
        feedback = sample.get("feedback") if isinstance(sample.get("feedback"), dict) else {}
        created = row.get("created_at")
        if type(created) not in (int, float) or not math.isfinite(created) or created > now:
            raise ValueError("invalid queue creation time")
        reasons, score = [], 0.0
        signals = (
            (quality.get("error") is True or result.get("status") == "error", "error", 5),
            (feedback.get("corrected") is True or quality.get("corrected") is True, "correction", 5),
            (quality.get("disagreement") is True, "disagreement", 4),
            (result.get("status") == "abstain", "abstention", 3),
            (quality.get("difficulty") in ("hard", "edge"), "difficult", 2),
        )
        for present, reason, weight in signals:
            if present:
                reasons.append(reason)
                score += weight
        confidence = quality.get("confidence")
        if type(confidence) in (int, float) and math.isfinite(confidence) and 0 <= confidence <= 1:
            score += 2 * (1 - confidence)
            if confidence < .5:
                reasons.append("low_confidence")
        age_days = max(0, now - created) / 86400
        score += min(3, age_days)
        language = sample.get("language", "unknown")
        language = language if language in ("cs", "en") else "other"
        # A prediction is a sampling hint, never a gold label.
        hint = result.get("suggestion")
        hint = hint if type(hint) is str and 0 < len(hint) <= 64 else "unknown"
        candidates.append({"id": qid, "created": created, "score": score, "reasons": reasons,
                           "language": language, "hint": hint, "task": row.get("task", "unknown")})
    frequencies = Counter((c["task"], c["hint"]) for c in candidates)
    selected, selected_languages, selected_hints = [], Counter(), Counter()
    while candidates and len(selected) < limit:
        # Reserve one slot for the oldest observation when batching.
        if not selected and limit > 1:
            chosen = min(candidates, key=lambda c: (c["created"], c["id"]))
            reason = "oldest"
        else:
            def priority(c):
                hint = (c["task"], c["hint"])
                rarity = 1 / frequencies[hint] if c["hint"] != "unknown" else 0
                diversity = .5 / (1 + selected_languages[c["language"]]) if c["language"] != "other" else 0
                return (-(c["score"] + rarity + diversity - .5 * selected_hints[hint]), c["created"], c["id"])
            chosen = min(candidates, key=priority)
            reason = "priority"
        candidates.remove(chosen)
        selected_languages[chosen["language"]] += 1
        selected_hints[(chosen["task"], chosen["hint"])] += 1
        selected.append({"queue_id": chosen["id"], "selection": reason, "signals": chosen["reasons"]})
    return selected
