"""One isolated CPU Whisper session for bounded audio chunks."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any


NO_SPEECH_PROB_THRESHOLD = 0.6
NO_SPEECH_LOGPROB_THRESHOLD = -1.0


def _is_silence_result(result: Any, is_digital_silence: bool = False) -> bool:
    if is_digital_silence:
        return True
    try:
        no_speech_prob = float(getattr(result, "no_speech_prob", math.nan))
        avg_logprob = float(getattr(result, "avg_logprob", math.nan))
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(no_speech_prob)
        and math.isfinite(avg_logprob)
        and no_speech_prob > NO_SPEECH_PROB_THRESHOLD
        and avg_logprob < NO_SPEECH_LOGPROB_THRESHOLD
    )


def _check(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError("Whisper request deadline expired")


class WhisperCheckpointError(ValueError):
    pass


def load_verified_checkpoint(path: str, expected_digest: str, deadline: float, loader: Any) -> Any:
    """Verify and load from the same open file before constructing a model."""
    import os
    import stat

    from local_ai_hub.whisper_policy import _file_signature

    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as weights:
        before = os.fstat(weights.fileno())
        path_info = Path(path).lstat()
        if (not stat.S_ISREG(before.st_mode) or not stat.S_ISREG(path_info.st_mode)
                or _file_signature(before) != _file_signature(path_info)
                or not 0 < before.st_size <= 5 * 1024**3):
            raise ValueError("invalid Whisper weights")
        expected_signature = _file_signature(before)
        digest = hashlib.sha256()
        remaining = before.st_size
        while remaining:
            _check(deadline)
            # Read the descriptor directly so Python's buffered reader cannot
            # prefetch bytes beyond the admitted checkpoint size.
            block = os.read(weights.fileno(), min(1024 * 1024, remaining))
            _check(deadline)
            if not block or len(block) > remaining:
                raise ValueError("Whisper checkpoint changed while it was verified")
            digest.update(block)
            remaining -= len(block)
        # Observe EOF without consuming a growing file beyond its admitted size.
        _check(deadline)
        extra = os.read(weights.fileno(), 1)
        _check(deadline)
        if extra:
            raise ValueError("Whisper checkpoint changed while it was verified")
        if digest.hexdigest() != expected_digest:
            raise WhisperCheckpointError("Whisper checkpoint failed the immutable hash check")
        # Reject known drift before invoking the deserializer, not just after.
        # Keep the existing final identity fence after the same-handle load.
        if (_file_signature(os.fstat(weights.fileno())) != expected_signature
                or _file_signature(Path(path).lstat()) != expected_signature):
            raise ValueError("Whisper checkpoint changed before loading")
        weights.seek(0)
        _check(deadline)
        checkpoint = loader(weights, map_location="cpu", weights_only=True)
        if (_file_signature(os.fstat(weights.fileno())) != expected_signature
                or _file_signature(Path(path).lstat()) != expected_signature):
            raise ValueError("Whisper checkpoint changed while loading")
        _check(deadline)
        return checkpoint


def decode_bounded(spec: dict[str, Any], phase: Any = None) -> dict[str, Any]:
    deadline = spec["deadline"]
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError("invalid worker deadline")
    _check(deadline)
    model_name = spec["model"]
    payload = spec["payload"]
    options = payload["options"]
    sample_len = options["num_predict"]
    language = options["language"]
    if (type(sample_len) is not int or not 1 <= sample_len <= 444
            or (language is not None and (not isinstance(language, str) or not language))):
        raise ValueError("invalid bounded Whisper decode options")
    if options != {"language": language, "task": "transcribe", "temperature": 0.0,
        "num_predict": sample_len, "fp16": False, "without_timestamps": True, "cpu_threads": 1,
        "sample_rate": 16000, "chunk_seconds": 30, "beam_size": None, "best_of": None}:
        raise ValueError("unsupported Whisper decode recipe")
    from local_ai_hub.whisper_execution import (CHUNK_SECONDS, MAX_AUDIO_SECONDS, _pcm,
                                               validate_whisper_execution, whisper_identity)
    from local_ai_hub.whisper_policy import MODEL_SHA256

    _check(deadline)
    chunks = spec.get("chunks")
    if not isinstance(chunks, list) or not 1 <= len(chunks) <= math.ceil(MAX_AUDIO_SECONDS / CHUNK_SECONDS):
        raise ValueError("invalid Whisper chunk count")
    audio_chunks = []
    total_frames = 0
    for chunk in chunks:
        _check(deadline)
        audio_path = Path(chunk["audio"])
        if audio_path.stat().st_size > CHUNK_SECONDS * 16000 * 2 + 8192:
            raise ValueError("worker audio exceeds one chunk")
        if hashlib.sha256(audio_path.read_bytes()).hexdigest() != chunk["audio_sha256"]:
            raise ValueError("worker audio identity changed")
        frames, pcm = _pcm(audio_path, CHUNK_SECONDS)
        if math.ceil(frames / 16000) != chunk["audio_seconds"]:
            raise ValueError("worker audio envelope changed")
        total_frames += frames
        if total_frames > MAX_AUDIO_SECONDS * 16000:
            raise ValueError("worker audio exceeds the session limit")
        audio_chunks.append(pcm)
    actual = whisper_identity(model_name, payload)
    if actual != spec["execution"]:
        raise ValueError("Whisper provider or tokenizer changed before worker handoff")
    validate_whisper_execution(payload, actual)
    import numpy as np
    import torch
    import whisper
    from whisper.decoding import DecodingTask

    torch.set_num_threads(1)
    checkpoint = load_verified_checkpoint(spec["weights"], MODEL_SHA256[model_name], deadline, torch.load)
    _check(deadline)
    model = whisper.Whisper(whisper.ModelDimensions(**checkpoint["dims"]))
    model.load_state_dict(checkpoint["model_state_dict"])
    model = model.to("cpu").eval()
    del checkpoint
    decoding = whisper.DecodingOptions(task="transcribe", language=language, temperature=0.0,
        sample_len=sample_len, beam_size=None, best_of=None, fp16=False, without_timestamps=True)
    task = DecodingTask(model, decoding)
    prefix_tokens = len(task.initial_tokens)
    if prefix_tokens > 4 or prefix_tokens + sample_len > model.dims.n_text_ctx:
        raise ValueError("actual Whisper decoder context exceeds its admitted envelope")
    _check(deadline)
    # Revalidate after cold setup and immediately before encoder/decoder work.
    actual = whisper_identity(model_name, payload)
    if actual != spec["execution"]:
        raise ValueError("Whisper execution identity changed during setup")
    validate_whisper_execution(payload, actual)
    segments = []
    for index, pcm in enumerate(audio_chunks):
        if phase is not None:
            phase(f"decode:{index}")
        _check(deadline)
        actual = whisper_identity(model_name, payload)
        if actual != spec["execution"]:
            raise ValueError("Whisper execution identity changed during decoding")
        is_digital_silence = pcm.count(0) == len(pcm)
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        audio = whisper.pad_or_trim(audio)
        mel = whisper.log_mel_spectrogram(audio, n_mels=model.dims.n_mels)
        _check(deadline)
        result = whisper.decode(model, mel, decoding)
        _check(deadline)
        tokens = result.tokens
        if not isinstance(tokens, list) or len(tokens) > sample_len:
            raise ValueError("Whisper exceeded its sampled-token contract")
        is_silence = _is_silence_result(result, is_digital_silence)
        # EOT is omitted from DecodingResult.tokens but consumes one sampled step.
        segments.append({"text": "" if is_silence else str(result.text).strip(),
            "eval_count": min(sample_len, len(tokens) + 1),
            "output_truncated": len(tokens) >= sample_len,
            "language": getattr(result, "language", None) or language})
    return {"success": True, "segments": segments}


def main() -> int:
    request_path = Path(sys.argv[1])
    if not request_path.is_file() or request_path.stat().st_size > 65536:
        return 2
    spec = json.loads(request_path.read_text(encoding="utf-8"))
    output = Path(spec["output"])
    if output.parent != request_path.parent:
        return 2
    try:
        result = decode_bounded(spec, phase=lambda name: output.with_suffix(".phase").write_text(name, encoding="ascii"))
    except WhisperCheckpointError:
        result = {"success": False, "reason": "model_corrupt", "error_code": "transcription_model_corrupt",
                  "error": "Whisper checkpoint failed the official SHA-256 check.",
                  "terminal": True, "retryable": False}
    except Exception as error:
        # Invalid options must not import the Hub just to format an error.
        auxiliary = sys.modules.get("local_ai_hub.auxiliary_execution")
        admission_error = getattr(auxiliary, "AuxiliaryAdmissionError", ())
        result = error.result() if isinstance(error, admission_error) else {
            "success": False, "error_code": "transcription_worker_failed", "error": str(error),
            "terminal": True, "retryable": False}
    output.write_text(
        json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    # This is the same trusted source tree that launched the isolated process.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    raise SystemExit(main())
