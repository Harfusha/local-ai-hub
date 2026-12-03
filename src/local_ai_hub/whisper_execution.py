"""Owned, qualified Whisper decoding with finite audio and token envelopes."""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any, Mapping
import wave

from . import process_utils
from .auxiliary_execution import AuxiliaryAdmissionError, auxiliary_timeout, check_auxiliary_budget
from .execution_admission import capability_rejection
from .model_capability_matrix import execution_settings_identity, load_execution_manifest, select_task_route
from .request_budget import BudgetExceededError, current_execution_budget
from .whisper_policy import MODEL_SHA256, prepare_whisper_model

RECIPE = "whisper-bounded-v1"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30
MAX_AUDIO_SECONDS = 300


def whisper_payload(language: str, max_tokens: int) -> dict[str, Any]:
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
    return {"model_digest": MODEL_SHA256.get(model), "provider": "whisper", "device": "cpu",
        "runtime_version": importlib.metadata.version("openai-whisper"), "quantization": "fp32",
        "tokenizer_digest": hashlib.sha256(tokenizer.read_bytes()).hexdigest(),
        "template_digest": hashlib.sha256(b"explicit-language/transcribe/no-timestamps").hexdigest(),
        "prompt_contract": "whisper-transcribe-v1", "recipe_version": RECIPE,
        "stop_contract": "greedy-eot-or-sample-limit-v1",
        "execution_settings_hash": execution_settings_identity(payload)}


def admit_whisper(config: Mapping[str, Any], model: str, language: str, payload: Mapping[str, Any],
                  execution: Mapping[str, Any], *, audio_seconds: int, input_tokens: int = 4) -> dict[str, Any]:
    if execution.get("execution_settings_hash") != execution_settings_identity(payload):
        raise AuxiliaryAdmissionError(capability_rejection("The actual Whisper decoding options differ from their execution identity."))
    manifest = load_execution_manifest(config)
    tasks = dict(manifest.get("tasks", {}))
    cell = dict(tasks.get("transcription", {}))
    cell["routes"] = [route for route in cell.get("routes", ())
        if route.get("device") == "cpu" and route.get("device_kind") == "cpu"
        and route.get("runtime_version") == execution.get("runtime_version")]
    tasks["transcription"] = cell
    budget = current_execution_budget()
    selected = select_task_route({**manifest, "tasks": tasks}, "transcription", purpose="transcribe",
        language=language, modality="audio", domain="general", input_tokens=input_tokens,
        output_tokens=payload["options"]["num_predict"], audio_seconds=audio_seconds,
        variant="whisper:" + model, execution=execution,
        max_total_ms=budget.deadline.remaining_seconds * 1000 if budget else None)
    if selected is None:
        raise AuxiliaryAdmissionError(capability_rejection("No current qualification covers this Whisper checkpoint, language, CPU recipe and audio envelope."))
    return selected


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
    """One qualified greedy decode per bounded audio chunk, never an implicit sweep."""
    config = services.config
    budget = current_execution_budget()
    if budget is None:
        return capability_rejection("Whisper requires a server-owned execution budget.")
    cfg = config.get("transcription", {})
    if not language:
        return {**capability_rejection("Bounded transcription requires an explicit qualified language."),
                "error_code": "transcription_language_required", "reason": "language_required"}
    model_id = "whisper:" + model
    # Reject absent receipts before verification, audio conversion or worker setup.
    candidates = load_execution_manifest(config).get("tasks", {}).get("transcription", {}).get("routes", ())
    candidates = [route for route in candidates if route.get("model") == model_id and route.get("language") == language
                  and route.get("purpose") == "transcribe" and route.get("recipe_version") == RECIPE]
    if not candidates:
        return capability_rejection("The requested bounded Whisper recipe has no current qualification.")
    maximum_seconds = min(MAX_AUDIO_SECONDS, max(int(route.get("limits", {}).get("max_audio_seconds", 0)) for route in candidates))
    if maximum_seconds < 1:
        return capability_rejection("Whisper audio-duration qualification is unavailable.")
    requested = args.get("max_tokens", 224)
    if type(requested) is not int or not 1 <= requested <= 444:
        return {"success": False, "error_code": "invalid_request", "error": "max_tokens must be an integer in [1,444]",
                "terminal": True, "retryable": False}
    from .async_jobs import capture_job_cancellation
    from .client import CURRENT_REQUEST_CANCEL_EVENT

    inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()

    class Cancellation:
        def is_set(self) -> bool:
            return bool((cancel_event is not None and cancel_event.is_set()) or
                (inherited is not None and inherited.is_set()) or (job_cancel is not None and job_cancel()))

    cancellation = Cancellation()
    cancellation_token = CURRENT_REQUEST_CANCEL_EVENT.set(cancellation)
    try:
        check_auxiliary_budget("Whisper preparation")
        policy = prepare_whisper_model(model, cache_dir=cfg.get("cache_dir"), allow_downloads=False,
            device=cfg.get("device", "cpu"), cancel_event=cancellation, deadline=budget.deadline.deadline)
        if not policy.ok or not policy.cached_model:
            return {"success": False, "error": policy.error, "reason": policy.reason,
                    "error_code": "transcription_model_unavailable", "terminal": True, "retryable": False}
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
            payload = whisper_payload(language, allocation)
            execution = whisper_identity(model, payload)
            selected = admit_whisper(config, model, language, payload, execution, audio_seconds=math.ceil(frames / SAMPLE_RATE))
            if selected["p95_total_ms"] * len(chunks) > budget.deadline.remaining_seconds * 1000:
                return capability_rejection("The measured cold decoding cost of all audio chunks does not fit the remaining deadline.")
            scheduler = services.scheduler
            acquire = getattr(scheduler, "acquire_background_cpu", None)
            release = getattr(scheduler, "release_background_cpu", None)
            if not callable(acquire) or not callable(release):
                return capability_rejection("Whisper CPU/RAM admission is unavailable.")
            owner = "whisper:" + budget.budget_id
            lease = acquire(owner, int(selected["performance"]["peak_memory_bytes"]), cpu_threads=1, allow_during_foreground=True)
            if lease.get("state") != "accepted":
                return {"success": False, "error_code": "cpu_capacity_unavailable", "error": lease.get("reason", "CPU capacity unavailable"),
                        "operation_not_started": True, "terminal": False, "retryable": True}
            cleanup_confirmed = True
            segments = []
            try:
                for index, chunk in enumerate(chunks):
                    check_auxiliary_budget("Whisper decode handoff")
                    seconds = math.ceil(len(chunk) / (2 * SAMPLE_RATE))
                    admit_whisper(config, model, language, payload, whisper_identity(model, payload), audio_seconds=seconds)
                    chunk_path = root / f"chunk-{index}.wav"
                    _write_pcm(chunk_path, chunk)
                    output = root / f"result-{index}.json"
                    worker_spec = {"config": {"server": {"state_dir": config["server"]["state_dir"]},
                        "_execution_manifest": {}, "_capability_host_id": config.get("_capability_host_id"),
                        "_hardware": config.get("_hardware", config.get("hardware", {}))},
                        "model": model, "weights": policy.cached_model, "audio": str(chunk_path),
                        "audio_sha256": hashlib.sha256(chunk_path.read_bytes()).hexdigest(),
                        "audio_seconds": seconds, "payload": payload, "execution": execution,
                        "deadline": budget.deadline.deadline, "output": str(output)}
                    spec_path = root / f"request-{index}.json"
                    spec_path.write_text(
                        json.dumps(worker_spec, allow_nan=False, separators=(",", ":")), encoding="utf-8",
                    )
                    ticket = budget.reserve(model_id, 4, allocation, kind="audio")
                    worker = Path(__file__).with_name("whisper_worker.py")
                    proc = process_utils.run_hidden([sys.executable, "-I", str(worker), str(spec_path)],
                        capture_output=True, text=True, timeout=auxiliary_timeout(), check=False,
                        cancel_event=cancellation, cancel_grace_seconds=1.0)
                    if proc.returncode or not output.is_file() or output.stat().st_size > allocation * 1024 + 8192:
                        ticket.complete()
                        return {"success": False, "error_code": "transcription_worker_failed", "error": "Bounded Whisper worker did not produce a valid result.",
                                "terminal": True, "retryable": False}
                    result = json.loads(output.read_text(encoding="utf-8"))
                    if result.get("success") is not True:
                        ticket.complete()
                        return result
                    count = result.get("eval_count")
                    if type(count) is not int or not 0 <= count <= allocation or not isinstance(result.get("text"), str):
                        raise ValueError("Whisper worker usage or output contract is invalid")
                    ticket.complete(input_tokens=4, output_tokens=count, confirmed=True)
                    check_auxiliary_budget("Whisper decode completion")
                    segments.append({"start_seconds": index * CHUNK_SECONDS, "text": result["text"]})
                    if result.get("output_truncated") is True:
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
                "model": model, "engine": RECIPE, "qualification_id": selected["qualification_id"]}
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
