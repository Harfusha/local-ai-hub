"""Per-job required inference-device contract propagated to backend calls."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from collections.abc import Iterator


_required_device: ContextVar[str | None] = ContextVar(
    "local_ai_required_inference_device", default=None,
)


def required_inference_device() -> str | None:
    return _required_device.get()


def set_required_inference_device(device: str | None) -> Token[str | None]:
    if device is not None and (not isinstance(device, str) or not device.strip()):
        raise ValueError("required inference device must be a non-empty string or None")
    return _required_device.set(device)


def reset_required_inference_device(token: Token[str | None]) -> None:
    _required_device.reset(token)


@contextmanager
def scoped_required_inference_device(device: str | None) -> Iterator[None]:
    token = set_required_inference_device(device)
    try:
        yield
    finally:
        reset_required_inference_device(token)
