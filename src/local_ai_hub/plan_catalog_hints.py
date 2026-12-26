"""Bounded, process-local hints from verified plan catalog pages."""
from collections import OrderedDict
from pathlib import Path
from threading import Lock
import os

_lock = Lock()
_hints: OrderedDict[tuple[str, str], str] = OrderedDict()
_MAX_HINTS = 2048


def _key(root: str | Path, plan_id: str) -> tuple[str, str]:
    return os.path.normcase(os.path.normpath(str(root))), plan_id


def remember_plan_filename(root: str | Path, plan_id: str, filename: str) -> None:
    if Path(filename).name != filename or not filename.endswith(".plan.json"):
        return
    key = _key(root, plan_id)
    with _lock:
        _hints[key] = filename
        _hints.move_to_end(key)
        while len(_hints) > _MAX_HINTS:
            _hints.popitem(last=False)


def plan_filename_hint(root: str | Path, plan_id: str) -> str | None:
    key = _key(root, plan_id)
    with _lock:
        value = _hints.get(key)
        if value is not None:
            _hints.move_to_end(key)
        return value
