"""Owned, bounded Whisper decoding with finite audio and token envelopes."""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Mapping
import wave

from . import process_utils
from .auxiliary_execution import AuxiliaryAdmissionError, auxiliary_timeout, check_auxiliary_budget
from .telemetry_attempts import run_auxiliary_inference_attempt
from .execution_admission import capability_rejection
from .model_capability_matrix import execution_settings_identity
from .model_file_identity import MODEL_VERIFICATION_CACHE, model_file_stat_identity
from .request_budget import BudgetExceededError, current_execution_budget
from .whisper_policy import MODEL_SHA256, locate_whisper_model_for_worker

RECIPE = "whisper-bounded-v2"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30
MAX_AUDIO_SECONDS = 300
WORKER_PHASE_TIMEOUT_SECONDS = 60.0


class WorkerPhaseCancellation:
    """Stop a stalled worker phase while preserving caller cancellation."""

    def __init__(self, cancellation: Any, marker: Path):
        self.cancellation = cancellation
        self.marker = marker
        self.phase = "load"
        self.started = time.monotonic()
        self.expired = False

    def is_set(self) -> bool:
        if self.cancellation.is_set():
            return True
        try:
            if self.marker.stat().st_size <= 64:
                phase = self.marker.read_text(encoding="ascii")
                if phase != self.phase and phase in {f"decode:{i}" for i in range(math.ceil(MAX_AUDIO_SECONDS / CHUNK_SECONDS))}:
                    self.phase, self.started = phase, time.monotonic()
        except (OSError, UnicodeError):
            pass
        self.expired = time.monotonic() - self.started >= WORKER_PHASE_TIMEOUT_SECONDS
        return self.expired


def _read_whisper_worker_result(result: Any, output: Path, maximum_bytes: int, *,
                                chunk_count: int, allocation: int) -> dict[str, Any]:
    """One bounded result receipt for telemetry and the transcription response."""
    from .whisper_policy import _file_signature

    def failure(code: str, message: str) -> dict[str, Any]:
        return {"success": False, "error_code": code, "error": message,
                "terminal": True, "retryable": False}

    def failed() -> dict[str, Any]:
        return failure("transcription_worker_failed", "Bounded Whisper worker did not produce a valid result.")

    def regular(info: os.stat_result) -> bool:
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not
                (getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))

    if getattr(result, "returncode", 1) != 0:
        return failed()
    fd = -1
    try:
        before = output.lstat()
        if not regular(before) or not 0 <= before.st_size <= maximum_bytes:
            return failed()
        signature = _file_signature(before)
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(output, flags)
        opened, current = os.fstat(fd), output.lstat()
        if (not regular(opened) or not regular(current)
                or _file_signature(opened) != signature or _file_signature(current) != signature):
            return failed()
        raw = bytearray()
        remaining = before.st_size
        while remaining:
            block = os.read(fd, min(64 * 1024, remaining))
            if not block or len(block) > remaining:
                return failed()
            raw.extend(block)
            remaining -= len(block)
        # Do not consume a growing result beyond the admitted size plus EOF witness.
        if os.read(fd, 1):
            return failed()
        after, latest = os.fstat(fd), output.lstat()
        if (not regular(after) or not regular(latest)
                or _file_signature(after) != signature or _file_signature(latest) != signature):
            return failed()
    except OSError:
        return failed()
    finally:
        if fd >= 0:
            os.close(fd)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        return failure("transcription_worker_invalid", "Whisper worker returned invalid JSON.")
    if not isinstance(payload, dict) or type(payload.get("success")) is not bool:
        return failure("transcription_worker_invalid", "Whisper worker returned an invalid result.")
    if payload["success"] is not True:
        return payload
    segments = payload.get("segments")
    if (not isinstance(segments, list) or len(segments) != chunk_count or any(
            not isinstance(segment, dict) or type(segment.get("eval_count")) is not int
            or not 0 <= segment["eval_count"] <= allocation or not isinstance(segment.get("text"), str)
            or type(segment.get("output_truncated")) is not bool
            or not isinstance(segment.get("language", ""), (str, type(None))) for segment in segments)):
        return failure("transcription_worker_invalid", "Whisper worker returned invalid segments.")
    return payload

def whisper_payload(language: str | None, max_tokens: int) -> dict[str, Any]:
    return {"options": {"language": language, "task": "transcribe", "temperature": 0.0,
        "num_predict": max_tokens, "fp16": False, "without_timestamps": True,
        "cpu_threads": 1, "sample_rate": SAMPLE_RATE, "chunk_seconds": CHUNK_SECONDS,
        "beam_size": None, "best_of": None}}


def whisper_identity(model: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Read installed package/tokenizer identity without loading a model."""
    spec = importlib.util.find_spec("whisper")
    if spec is None or not spec.origin:
        raise ValueError("OpenAI Whisper Python package is unavailable in the Hub runtime")
    tokenizer = Path(spec.origin).parent / "assets" / ("gpt2.tiktoken" if model.endswith(".en") else "multilingual.tiktoken")
    if not tokenizer.is_file() or not 0 < tokenizer.stat().st_size <= 8 * 1024 * 1024:
        raise ValueError("Whisper tokenizer identity is unavailable")
    check_auxiliary_budget("Whisper tokenizer verification")
    # The execution payload is per request, but the tokenizer bytes are shared
    # by all chunks and by all models in the same language family.
    tokenizer_digest = MODEL_VERIFICATION_CACHE.verify(
        ("whisper-tokenizer", str(tokenizer)),
        observe=lambda: model_file_stat_identity(tokenizer),
        verify=lambda: hashlib.sha256(tokenizer.read_bytes()).hexdigest(),
    )
    return {"model_digest": MODEL_SHA256.get(model), "provider": "whisper", "device": "cpu",
        "runtime_version": importlib.metadata.version("openai-whisper"), "quantization": "fp32",
        "tokenizer_digest": tokenizer_digest,
        "template_digest": hashlib.sha256(b"auto-or-explicit-language/transcribe/no-timestamps").hexdigest(),
        "prompt_contract": "whisper-transcribe-v2", "recipe_version": RECIPE,
        "stop_contract": "greedy-eot-or-sample-limit-v1",
        "execution_settings_hash": execution_settings_identity(payload)}


def validate_whisper_execution(payload: Mapping[str, Any], execution: Mapping[str, Any]) -> None:
    """Keep the isolated worker bound to the exact decode settings."""
    if execution.get("execution_settings_hash") != execution_settings_identity(payload):
        raise AuxiliaryAdmissionError(capability_rejection("The actual Whisper decoding options differ from their execution identity."))


def whisper_cpu_reservation_bytes(model_path: str | Path) -> int:
    """Reserve a bounded local estimate from verified checkpoint size.

    Evaluation latency and host benchmarks do not decide whether a local
    transcription can run. Scheduler still reserves RAM using the verified
    checkpoint size plus model workspace headroom.
    """
    size = Path(model_path).stat().st_size
    if type(size) is not int or size <= 0:
        raise ValueError("Verified Whisper model size is unavailable")
    return size * 3 + 512 * 1024 * 1024


def _pcm(path: Path, maximum_seconds: int) -> tuple[int, bytes]:
    if path.stat().st_size > maximum_seconds * SAMPLE_RATE * 2 + 8192:
        raise ValueError("audio exceeds its bounded duration")
    with wave.open(str(path), "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (SAMPLE_RATE, 1, 2, "NONE"):
            raise ValueError("audio requires conversion to 16 kHz mono PCM")
        frames = audio.getnframes()
        if not 0 < frames <= maximum_seconds * SAMPLE_RATE:
            raise ValueError("audio exceeds its bounded duration")
        data = audio.readframes(frames + 1)
        if len(data) != frames * 2:
            raise ValueError("audio PCM length is inconsistent")
        return frames, data


def _write_pcm(path: Path, data: bytes) -> None:
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        output.writeframes(data)


def transcribe_bounded(services: Any, args: dict[str, Any], path: Path, model: str, language: str,
                       cancel_event: Any = None) -> dict[str, Any]:
    """One bounded greedy decode per audio chunk, never an implicit sweep."""
    config = services.config
    budget = current_execution_budget()
    if budget is None:
        return capability_rejection("Whisper requires a server-owned execution budget.")
    cfg = config.get("transcription", {})
    maximum_seconds = MAX_AUDIO_SECONDS
    requested = args.get("max_tokens", 224)
    if type(requested) is not int or not 1 <= requested <= 444:
        return {"success": False, "error_code": "invalid_request", "error": "max_tokens must be an integer in [1,444]",
                "terminal": True, "retryable": False}
    from .async_jobs import capture_job_cancellation
    from .client import CURRENT_REQUEST_CANCEL_EVENT

    inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()

    class Cancellation(threading.Event):
        def is_set(self) -> bool:
            return bool((cancel_event is not None and cancel_event.is_set()) or
                (inherited is not None and inherited.is_set()) or (job_cancel is not None and job_cancel()))

    cancellation = Cancellation()
    cancellation_token = CURRENT_REQUEST_CANCEL_EVENT.set(cancellation)
    try:
        check_auxiliary_budget("Whisper preparation")
        policy = locate_whisper_model_for_worker(model, cache_dir=cfg.get("cache_dir"),
            device=cfg.get("device", "cpu"), cancel_event=cancellation, deadline=budget.deadline.deadline)
        if not policy.ok or not policy.cached_model:
            if policy.reason == "cancelled":
                return {"success": False, "cancelled": True, "reason": "cancelled",
                        "request_not_sent": True, "terminal": True, "retryable": False}
            if policy.reason == "model_verify_timeout":
                return {"success": False, "error": policy.error, "reason": policy.reason,
                        "error_code": "transcription_model_verify_timeout",
                        "request_not_sent": True, "terminal": False, "retryable": True}
            return {"success": False, "error": policy.error, "reason": policy.reason,
                    "error_code": "transcription_model_unavailable", "request_not_sent": True,
                    "terminal": True, "retryable": False}
        with tempfile.TemporaryDirectory(prefix="local-ai-hub-whisper-") as directory:
            root = Path(directory)
            try:
                frames, pcm = _pcm(path, maximum_seconds)
            except (wave.Error, ValueError, EOFError):
                ffmpeg = shutil.which("ffmpeg")
                if ffmpeg is None:
                    return {"success": False, "error_code": "audio_format_unsupported", "error": "Audio needs ffmpeg conversion or 16 kHz mono PCM WAV.",
                            "terminal": True, "retryable": False}
                converted = root / "audio.wav"
                proc = process_utils.run_hidden([ffmpeg, "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
                    "-t", str(maximum_seconds + 1), "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(converted)],
                    capture_output=True, text=True, timeout=auxiliary_timeout(), check=False,
                    cancel_event=cancellation, cancel_grace_seconds=1.0)
                if proc.returncode:
                    raise ValueError("Audio could not be decoded within its bounded envelope")
                frames, pcm = _pcm(converted, maximum_seconds)
            chunks = [pcm[start:start + CHUNK_SECONDS * SAMPLE_RATE * 2]
                      for start in range(0, len(pcm), CHUNK_SECONDS * SAMPLE_RATE * 2)]
            used = budget.snapshot()["usage"]
            if used["model_calls"] + len(chunks) > budget.limits["max_model_calls"]:
                raise BudgetExceededError("model_calls", budget)
            if used["input_tokens"] + 4 * len(chunks) > budget.limits["max_input_tokens"]:
                raise BudgetExceededError("input_tokens", budget)
            remaining_output = budget.limits["max_output_tokens"] - used["output_tokens"]
            allocation = min(requested, remaining_output // len(chunks))
            if allocation < 1:
                raise BudgetExceededError("output_tokens", budget)
            payload = whisper_payload(language or None, allocation)
            execution = whisper_identity(model, payload)
            validate_whisper_execution(payload, execution)
            scheduler = services.scheduler
            acquire = getattr(scheduler, "acquire_background_cpu", None)
            release = getattr(scheduler, "release_background_cpu", None)
            if not callable(acquire) or not callable(release):
                return capability_rejection("Whisper CPU/RAM admission is unavailable.")
            prime_cpu_status = getattr(scheduler, "prime_cpu_resource_status", None)
            if callable(prime_cpu_status):
                check_auxiliary_budget("Whisper CPU capacity sampling")
                prime_cpu_status(deadline=budget.deadline.deadline, should_stop=cancellation.is_set)
                check_auxiliary_budget("Whisper CPU capacity sampling")
            if cancellation.is_set():
                return {"success": False, "cancelled": True, "operation_not_started": True,
                        "terminal": True, "retryable": False}
            owner = "whisper:" + budget.budget_id
            lease = acquire(owner, whisper_cpu_reservation_bytes(policy.cached_model), cpu_threads=1, allow_during_foreground=True)
            if lease.get("state") != "accepted":
                return {"success": False, "error_code": "cpu_capacity_unavailable", "error": lease.get("reason", "CPU capacity unavailable"),
                        "operation_not_started": True, "terminal": False, "retryable": True}
            cleanup_confirmed = True
            segments = []
            try:
                chunk_specs = []
                tickets = []
                for index, chunk in enumerate(chunks):
                    check_auxiliary_budget("Whisper decode handoff")
                    seconds = math.ceil(len(chunk) / (2 * SAMPLE_RATE))
                    chunk_path = root / f"chunk-{index}.wav"
                    _write_pcm(chunk_path, chunk)
                    chunk_specs.append({"audio": str(chunk_path),
                        "audio_sha256": hashlib.sha256(chunk_path.read_bytes()).hexdigest(), "audio_seconds": seconds})
                    tickets.append(budget.reserve("whisper:" + model, 4, allocation, kind="audio"))
                # The worker rechecks the full execution identity before loading.
                # Re-reading the tokenizer here only revalidated the same settings.
                output = root / "result.json"
                worker_spec = {"model": model, "weights": policy.cached_model, "chunks": chunk_specs,
                    "payload": payload, "execution": execution, "deadline": budget.deadline.deadline, "output": str(output)}
                spec_path = root / "request.json"
                spec_path.write_text(json.dumps(worker_spec, allow_nan=False, separators=(",", ":")), encoding="utf-8")
                worker = Path(__file__).with_name("whisper_worker.py")
                phase_cancel = WorkerPhaseCancellation(cancellation, output.with_suffix(".phase"))
                worker_receipts: list[dict[str, Any]] = []

                def accept_worker_result(proc: Any) -> bool:
                    if not worker_receipts:
                        worker_receipts.append(_read_whisper_worker_result(
                            proc, output, len(chunks) * (allocation * 1024 + 8192),
                            chunk_count=len(chunks), allocation=allocation,
                        ))
                    return worker_receipts[0]["success"] is True

                try:
                    run_auxiliary_inference_attempt(
                        getattr(services, "telemetry", None), action="auxiliary.transcription", model=model,
                        operation=lambda: process_utils.run_hidden(
                            [sys.executable, "-I", str(worker), str(spec_path)],
                            capture_output=True, text=True,
                            timeout=auxiliary_timeout(default=budget.deadline.remaining_seconds), check=False,
                            cancel_event=phase_cancel, cancel_grace_seconds=1.0,
                        ),
                        success_predicate=accept_worker_result,
                    )
                except process_utils.ProcessCancelledError:
                    if phase_cancel.expired and not cancellation.is_set():
                        return {"success": False, "timed_out": True, "reason": "worker_phase_timeout",
                                "phase": phase_cancel.phase, "terminal": True, "retryable": False}
                    raise
                if not worker_receipts:
                    return {"success": False, "error_code": "transcription_worker_failed",
                            "error": "Bounded Whisper worker did not produce a valid result.",
                            "terminal": True, "retryable": False}
                worker_receipt = worker_receipts[0]
                if worker_receipt["success"] is not True:
                    return worker_receipt
                results = worker_receipt["segments"]
                truncated = False
                for index, result in enumerate(results):
                    count = result.get("eval_count")
                    ticket = tickets[index]
                    ticket.complete(input_tokens=4, output_tokens=count, confirmed=True)
                    check_auxiliary_budget("Whisper decode completion")
                    segments.append({"start_seconds": index * CHUNK_SECONDS, "text": result["text"],
                                     "language": result.get("language") or language})
                    truncated = truncated or result.get("output_truncated") is True
                if truncated:
                    return {"success": False, "text": " ".join(item["text"] for item in segments),
                        "incomplete": True, "output_truncated": True, "error_code": "transcription_output_limit",
                        "error": "Transcription reached its admitted token limit.", "terminal": True, "retryable": False}
            except process_utils.ProcessCleanupUnverifiedError as error:
                cleanup_confirmed = False
                if error.tree_termination_confirmed:
                    # The process owner has confirmed tree termination but may
                    # still be draining its pipes. Retain CPU capacity until the
                    # existing child handle confirms exit, never until a timer.
                    process = error.process
                    def release_after_exit() -> None:
                        try:
                            process.wait()
                        except Exception:
                            return
                        release(lease["lease_id"], owner)
                    threading.Thread(target=release_after_exit, name="whisper-cpu-drain", daemon=True).start()
                raise
            finally:
                if cleanup_confirmed:
                    release(lease["lease_id"], owner)
            return {"success": True, "complete": True, "text": " ".join(item["text"] for item in segments),
                "segments": segments, "audio_path": str(path), "audio_seconds": frames / SAMPLE_RATE,
                "model": model, "engine": RECIPE,
                "language": segments[0]["language"] if segments and all(
                    segment["language"] == segments[0]["language"] for segment in segments
                ) else None}
    except (AuxiliaryAdmissionError, BudgetExceededError) as error:
        return error.result()
    except process_utils.ProcessCleanupUnverifiedError:
        raise
    except process_utils.ProcessCancelledError:
        return {"success": False, "cancelled": True, "reason": "cancelled", "terminal": True, "retryable": False}
    except subprocess.TimeoutExpired:
        return {"success": False, "timed_out": True, "reason": "timeout", "terminal": True, "retryable": False}
    except (OSError, ValueError, KeyError, TypeError, importlib.metadata.PackageNotFoundError) as error:
        return {"success": False, "error_code": "transcription_unavailable", "error": str(error), "terminal": True, "retryable": False}
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(cancellation_token)
