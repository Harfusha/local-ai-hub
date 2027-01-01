"""Deterministic active-learning selection over queued observation metadata."""
from __future__ import annotations

from collections import Counter
import math
import re


def _language_sampling_hint(source):
    """Conservative sampling hint only. Never a training label or persisted metadata."""
    if not isinstance(source, dict):
        return "other"
    # Source files and code context are deliberately excluded.
    text = " ".join(source[key][:4096] for key in ("query", "text")
                    if isinstance(source.get(key), str))
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    words = set(re.findall(r"[^\W\d_]+", text.casefold()))
    cs = len(words & {"jak", "nebo", "pro", "při", "který", "která", "jsou", "je", "se", "že", "když"})
    en = len(words & {"the", "and", "for", "with", "from", "this", "that", "is", "are", "how", "what"})
    if cs >= 2 and en < 3 and any(char in text.casefold() for char in "čřěůšž"):
        return "cs"
    if en >= 3 and cs < 2 and not any(char in text.casefold() for char in "čřěůšž"):
        return "en"
    return "other"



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
        task = row.get("task")
        if not isinstance(sample, dict) or type(task) is not str or task not in ("decision", "embedding", "preprocessing"):
            raise ValueError("invalid queue sample or task")
        quality = sample.get("quality") if isinstance(sample.get("quality"), dict) else {}
        result = sample.get("result") if isinstance(sample.get("result"), dict) else {}
        feedback = sample.get("feedback") if isinstance(sample.get("feedback"), dict) else {}
        created = row.get("created_at")
        if type(created) not in (int, float) or not math.isfinite(created) or created > now:
            raise ValueError("invalid queue creation time")
        reasons, score = [], 0.0
        source = sample.get("input")
        if isinstance(source, dict):
            texts = [source.get(key) for key in ("query", "source", "text", "context")]
            texts = [value for value in texts if isinstance(value, str)]
        else:
            texts = [source] if isinstance(source, str) else []
        content_kind = sample.get("content_type")
        if type(content_kind) is not str or content_kind not in ("code", "text"):
            content_kind = "code" if any("```" in value for value in texts) else "unknown"
        correction = feedback.get("correction")
        source_id = feedback.get("source_record_id")
        reviewed_hint = (
            feedback.get("task") == task and isinstance(correction, dict) and bool(correction)
            and type(source_id) is str and len(source_id) == 32
            and all(c in "0123456789abcdef" for c in source_id)
            and all(type(feedback.get(key)) is str and feedback[key].strip() for key in ("reviewer", "reason"))
        )
        expected = feedback.get("expected_option")
        if reviewed_hint and task == "decision":
            expected = correction.get("selected", expected)
        actual = result.get("suggestion")
        mismatch = (type(expected) is str and bool(expected) and type(actual) is str
                    and bool(actual) and expected != actual)
        codes = result.get("reason_codes")
        codes = codes if isinstance(codes, (list, tuple)) else ()
        signals = (
            (quality.get("error") is True or result.get("status") == "error"
             or "INVALID_OUTPUT" in codes, "error", 5),
            ("LOW_SIGNAL" in codes, "low_signal", 3),
            (reviewed_hint or feedback.get("corrected") is True or quality.get("corrected") is True,
             "correction", 5),
            (quality.get("disagreement") is True, "disagreement", 4),
            (result.get("status") == "abstain", "abstention", 3),
            (quality.get("difficulty") in ("hard", "edge"), "difficult", 2),
            (mismatch, "expected_mismatch", 4),
            (sum(map(len, texts)) >= 4096, "long_context", 1),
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
        if type(language) is not str or not 1 <= len(language) <= 32 or not language.strip():
            raise ValueError("invalid queue language metadata")
        language = language.strip().casefold()
        if language == "unknown":
            language = _language_sampling_hint(source)
            if language != "other":
                reasons.append("language_sampling_hint_" + language)
        language = language if language in ("cs", "en") else "other"
        # A prediction is a sampling hint, never a gold label.
        hint = result.get("suggestion")
        hint = hint if type(hint) is str and 0 < len(hint) <= 64 else "unknown"
        group = row.get("group_id")
        if group is not None and (type(group) is not str or not group.strip() or len(group) > 256):
            raise ValueError("invalid queue group identity")
        record_id = row.get("record_id")
        if group is not None:
            group_key = (task, "group", group)
        elif type(record_id) is str and record_id:
            group_key = (task, "record", record_id)
        else:
            group_key = (task, "queue", qid)
        candidates.append({"id": qid, "created": created, "score": score, "reasons": reasons,
                           "language": language, "hint": hint, "kind": content_kind, "task": task,
                           "group": group_key})
    frequencies = Counter((c["task"], c["hint"]) for c in candidates)
    selected, selected_languages, selected_hints, selected_kinds, selected_tasks = [], Counter(), Counter(), Counter(), Counter()
    selected_groups = set()
    while candidates and len(selected) < limit:
        # Related observations get at most one slot in a batch.
        eligible = [c for c in candidates if c["group"] not in selected_groups]
        if not eligible:
            break
        # Reserve one slot for the oldest observation when batching.
        if not selected and limit > 1:
            chosen = min(eligible, key=lambda c: (c["created"], c["id"]))
            reason = "oldest"
        else:
            def priority(c):
                hint = (c["task"], c["hint"])
                rarity = 1 / frequencies[hint] if c["hint"] != "unknown" else 0
                diversity = .5 / (1 + selected_languages[c["language"]]) if c["language"] != "other" else 0
                kind_bonus = .5 / (1 + selected_kinds[c["kind"]]) if c["kind"] != "unknown" else 0
                return (-(c["score"] + rarity + diversity + kind_bonus - .5 * selected_hints[hint]
                          - .75 * selected_tasks[c["task"]]),
                        c["created"], c["id"])
            chosen = min(eligible, key=priority)
            reason = "priority"
        candidates.remove(chosen)
        selected_groups.add(chosen["group"])
        selected_languages[chosen["language"]] += 1
        selected_kinds[chosen["kind"]] += 1
        selected_tasks[chosen["task"]] += 1
        selected_hints[(chosen["task"], chosen["hint"])] += 1
        selected.append({"queue_id": chosen["id"], "selection": reason, "signals": chosen["reasons"]})
    return selected
