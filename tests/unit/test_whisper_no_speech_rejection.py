from types import SimpleNamespace

import pytest

from local_ai_hub.service_transcription import _normalize_transcription_result
from local_ai_hub.whisper_worker import _is_silence_result


@pytest.mark.parametrize(
    ("no_speech_prob", "avg_logprob", "expected"),
    [
        (0.9, -1.1, True),
        (0.9, -0.9, False),
        (0.5, -1.2, False),
        (0.6, -1.2, False),
        (0.9, -1.0, False),
    ],
)
def test_silence_requires_high_no_speech_and_weak_logprob(
    no_speech_prob, avg_logprob, expected
):
    result = SimpleNamespace(
        no_speech_prob=no_speech_prob,
        avg_logprob=avg_logprob,
    )

    assert _is_silence_result(result) is expected


@pytest.mark.parametrize(
    "result",
    [
        SimpleNamespace(),
        SimpleNamespace(no_speech_prob=float("nan"), avg_logprob=-2.0),
        SimpleNamespace(no_speech_prob=0.99, avg_logprob=float("nan")),
        SimpleNamespace(no_speech_prob="invalid", avg_logprob=-2.0),
    ],
)
def test_missing_or_invalid_confidence_preserves_decoded_text(result):
    assert _is_silence_result(result) is False


def test_digital_silence_rejects_high_confidence_hallucination():
    result = SimpleNamespace(no_speech_prob=0.932, avg_logprob=-0.453)

    assert _is_silence_result(result, is_digital_silence=True) is True


def test_quiet_audible_speech_is_not_rejected_by_digital_silence_guard():
    result = SimpleNamespace(no_speech_prob=0.023, avg_logprob=-0.05)

    assert _is_silence_result(result, is_digital_silence=False) is False


def test_audible_audio_keeps_standard_logprob_guard():
    result = SimpleNamespace(no_speech_prob=0.9, avg_logprob=-1.1)

    assert _is_silence_result(result, is_digital_silence=False) is True


def test_silence_only_success_has_empty_text_and_no_segments():
    result = {
        "success": True,
        "text": " you ",
        "segments": [{"start_seconds": 0, "text": "", "language": "en"}],
    }

    normalized = _normalize_transcription_result(result)

    assert normalized["success"] is True
    assert normalized["text"] == ""
    assert normalized["segments"] == []


def test_normalization_keeps_speech_and_drops_only_empty_segments():
    result = {
        "success": True,
        "text": "hello  ",
        "segments": [
            {"start_seconds": 0, "text": "", "language": "en"},
            {"start_seconds": 30, "text": " hello ", "language": "en"},
        ],
    }

    normalized = _normalize_transcription_result(result)

    assert normalized["text"] == "hello"
    assert normalized["segments"] == [result["segments"][1]]


def test_failed_transcription_result_is_not_rewritten():
    result = {
        "success": False,
        "text": "",
        "segments": [{"start_seconds": 0, "text": "", "language": "en"}],
    }

    assert _normalize_transcription_result(result) is result
