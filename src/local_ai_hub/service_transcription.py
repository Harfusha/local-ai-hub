"""Bounded local Whisper transcription."""

from __future__ import annotations

import stat
import threading
from pathlib import Path
from typing import Any

from .repository_scope import reject_retired_tenancy_fields
from .execution_admission import request_budgeted


def _normalize_transcription_result(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("success") is not True:
        return result
    segments = result.get("segments")
    if not isinstance(segments, list) or any(
        not isinstance(segment, dict) or not isinstance(segment.get("text"), str)
        for segment in segments
    ):
        return result
    retained = [segment for segment in segments if segment["text"].strip()]
    if len(retained) == len(segments):
        return result
    return {
        **result,
        "text": " ".join(segment["text"].strip() for segment in retained),
        "segments": retained,
    }


@request_budgeted
def transcribe(
    services: Any,
    args: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Transcribe bounded audio through the owned local worker."""
    if not isinstance(args, dict):
        return {
            "success": False,
            "audio_path": "",
            "model": "base",
            "reason": "invalid_request",
            "terminal": True,
            "retryable": False,
            "error_code": "invalid_request",
            "error": "Audio transcription request must be an object.",
        }

    reject_retired_tenancy_fields(args)
    transcription_config = services.config.get("transcription", {})
    if not isinstance(transcription_config, dict):
        transcription_config = {}
    if transcription_config.get("enabled", True) is False:
        return {
            "success": False,
            "audio_path": "",
            "model": str(args.get("model") or "base"),
            "reason": "transcription_disabled",
            "terminal": True,
            "retryable": False,
            "request_not_sent": True,
            "error": "Audio transcription is disabled by configuration.",
        }
    audio_path = str(args.get("audio", args.get("audio_path", "")))
    model = str(args.get("model") or "base")
    language_arg = args.get("language")
    if language_arg is not None and not isinstance(language_arg, str):
        return {
            "success": False,
            "audio_path": audio_path,
            "model": model,
            "reason": "invalid_language",
            "error": "Language hint must be a string.",
        }
    language = language_arg.strip() if isinstance(language_arg, str) else ""
    if language.casefold() == "auto":
        language = ""
    p = Path(audio_path)
    try:
        p = p.expanduser().resolve(strict=False)
        audio_stat = p.stat()
    except FileNotFoundError:
        return {
            "success": False,
            "audio_path": str(p),
            "model": model,
            "reason": "audio_not_found",
            "error": "Audio file not found.",
            "status_code": 404,
            "terminal": True,
            "retryable": False,
            "operation_not_started": True,
        }
    except OSError:
        return {
            "success": False,
            "audio_path": str(p),
            "model": model,
            "reason": "audio_unavailable",
            "degraded": True,
            "error": "Audio path is not accessible.",
        }
    except (RuntimeError, ValueError):
        return {
            "success": False,
            "audio_path": str(p),
            "model": model,
            "reason": "audio_path_invalid",
            "error": "Audio path is invalid.",
        }
    if not stat.S_ISREG(audio_stat.st_mode):
        return {
            "success": False,
            "audio_path": str(p),
            "model": model,
            "reason": "audio_not_regular_file",
            "error": "Audio path does not refer to a regular file.",
        }

    from .whisper_execution import transcribe_bounded

    result = transcribe_bounded(services, args, p, model, language, cancel_event)
    return _normalize_transcription_result(result)
