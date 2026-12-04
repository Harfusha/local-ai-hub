"""One isolated CPU Whisper decode; invoked only by whisper_execution."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
import time
from typing import Any


def _check(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise TimeoutError("Whisper request deadline expired")


def decode_bounded(spec: dict[str, Any]) -> dict[str, Any]:
    from local_ai_hub.whisper_execution import _pcm, admit_whisper, whisper_identity
    from local_ai_hub.whisper_policy import MODEL_SHA256, _file_signature

    deadline = spec["deadline"]
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError("invalid worker deadline")
    _check(deadline)
    model_name = spec["model"]
    payload = spec["payload"]
    options = payload["options"]
    sample_len = options["num_predict"]
    language = options["language"]
    if type(sample_len) is not int or not 1 <= sample_len <= 444 or not isinstance(language, str) or not language:
        raise ValueError("invalid bounded Whisper decode options")
    if options != {"language": language, "task": "transcribe", "temperature": 0.0,
        "num_predict": sample_len, "fp16": False, "without_timestamps": True, "cpu_threads": 1,
        "sample_rate": 16000, "chunk_seconds": 30, "beam_size": None, "best_of": None}:
        raise ValueError("unsupported Whisper decode recipe")
    audio_path = Path(spec["audio"])
    if audio_path.stat().st_size > 30 * 16000 * 2 + 8192:
        raise ValueError("worker audio exceeds one chunk")
    if hashlib.sha256(audio_path.read_bytes()).hexdigest() != spec["audio_sha256"]:
        raise ValueError("worker audio identity changed")
    frames, pcm = _pcm(audio_path, 30)
    if math.ceil(frames / 16000) != spec["audio_seconds"]:
        raise ValueError("worker audio envelope changed")
    actual = whisper_identity(model_name, payload)
    if actual != spec["execution"]:
        raise ValueError("Whisper provider or tokenizer changed before worker handoff")
    admit_whisper(spec["config"], model_name, language, payload, actual, audio_seconds=spec["audio_seconds"])
    import numpy as np
    import torch
    import whisper
    from whisper.decoding import DecodingTask

    torch.set_num_threads(1)
    with open(spec["weights"], "rb") as weights:
        import os
        import stat

        before = os.fstat(weights.fileno())
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= 5 * 1024**3:
            raise ValueError("invalid Whisper weights")
        digest = hashlib.sha256()
        while True:
            _check(deadline)
            block = weights.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
        if digest.hexdigest() != MODEL_SHA256.get(model_name):
            raise ValueError("Whisper checkpoint failed the immutable hash check")
        weights.seek(0)
        checkpoint = torch.load(weights, map_location="cpu", weights_only=True)
        if _file_signature(os.fstat(weights.fileno())) != _file_signature(before):
            raise ValueError("Whisper checkpoint changed while loading")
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
    admit_whisper(spec["config"], model_name, language, payload, actual,
        audio_seconds=spec["audio_seconds"], input_tokens=4)
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    audio = whisper.pad_or_trim(audio)
    mel = whisper.log_mel_spectrogram(audio, n_mels=model.dims.n_mels)
    _check(deadline)
    result = whisper.decode(model, mel, decoding)
    _check(deadline)
    tokens = result.tokens
    if not isinstance(tokens, list) or len(tokens) > sample_len:
        raise ValueError("Whisper exceeded its sampled-token contract")
    # EOT is omitted from DecodingResult.tokens but consumes one sampled step.
    count = min(sample_len, len(tokens) + 1)
    return {"success": True, "text": str(result.text).strip(), "eval_count": count,
        "output_truncated": len(tokens) >= sample_len, "language": language}


def main() -> int:
    request_path = Path(sys.argv[1])
    if not request_path.is_file() or request_path.stat().st_size > 65536:
        return 2
    spec = json.loads(request_path.read_text(encoding="utf-8"))
    output = Path(spec["output"])
    if output.parent != request_path.parent:
        return 2
    try:
        result = decode_bounded(spec)
    except Exception as error:
        from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError

        result = error.result() if isinstance(error, AuxiliaryAdmissionError) else {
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
