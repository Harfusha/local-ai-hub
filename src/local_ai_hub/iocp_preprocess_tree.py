"""Watch a Hub root without watching its own mutable state recursively."""

from __future__ import annotations

import os
from pathlib import Path
from threading import Event, RLock
from types import SimpleNamespace
from typing import Any, Callable, Iterable

from .iocp_file_watcher import IOCPFileWatcher


class IOCPPreprocessTree:
    """One shallow root watch plus recursive watches on relevant children.

    Windows cannot exclude a subtree from a recursive directory notification.
    Watching the Hub's own SQLite files can overflow the notification buffer
    while reconciliation writes those same files. Keep those writes outside
    the native watch instead of discarding events after buffer overflow.
    """

    def __init__(self, root: str, excluded: str, receive: Callable[[Any], None], *,
                 watcher_factory: Callable[..., Any] = IOCPFileWatcher,
                 ignored_names: Iterable[str] = ()) -> None:
        self.root = Path(root).resolve()
        self.excluded = Path(excluded).resolve()
        self.receive = receive
        self.factory = watcher_factory
        self.ignored = {str(name).casefold() for name in ignored_names}
        self._lock = RLock()
        self._lifecycle = RLock()
        self._armed = Event()
        self._announced_ready = False
        self._watches: dict[Path, dict[str, Any]] = {}
        self._desired: set[Path] = set()
        self._running = False
        self._initializing = False
        self._scan_failed = False

    def _ready(self) -> bool:
        return (self._running and not self._initializing and not self._scan_failed
                and self.root in self._watches
                and self._desired <= self._watches.keys()
                and all(item["ready"] for item in self._watches.values()))

    def is_ready(self) -> bool:
        with self._lock:
            return self._ready()

    def _control(self, action: str) -> None:
        self.receive(SimpleNamespace(action=action, path=str(self.root)))

    def _announce_ready(self) -> None:
        with self._lock:
            if not self._ready() or self._announced_ready:
                return
            self._announced_ready = True
            self._armed.set()
        self._control("watcher_rearmed")

    def _lost(self, action: str) -> None:
        with self._lock:
            self._announced_ready = False
            self._armed.clear()
        self._control(action)

    def _event(self, path: Path, item: dict[str, Any], event: Any) -> None:
        action = event.action
        with self._lock:
            if not self._running or self._watches.get(path) is not item:
                return
            if action == "watcher_rearmed":
                item["ready"] = True
            elif action in {"watcher_error", "rescan_required"}:
                item["ready"] = False
        if action in {"watcher_error", "rescan_required"}:
            self._lost(action)
        elif action == "watcher_rearmed":
            self._announce_ready()
        else:
            # Root notifications for ignored children must not invalidate work.
            try:
                changed = Path(event.path).resolve(strict=False)
                relative = changed.relative_to(self.root)
            except (OSError, ValueError, RuntimeError):
                return
            if (changed.is_relative_to(self.excluded)
                    or (relative.parts and relative.parts[0].casefold() in self.ignored)):
                return
            self.receive(event)

    def _add(self, path: Path, recursive: bool) -> None:
        item: dict[str, Any] = {"ready": False, "watcher": None}
        with self._lock:
            self._watches[path] = item
        try:
            watcher = self.factory(str(path), recursive=recursive,
                                   callback=lambda event: self._event(path, item, event),
                                   notify_initial_arm=True, queue_events=False)
            item["watcher"] = watcher
            watcher.start()
        except (OSError, RuntimeError, ValueError):
            with self._lock:
                self._watches.pop(path, None)
            if item["watcher"] is not None:
                item["watcher"].stop()
            self._lost("watcher_error")

    def start(self) -> None:
        with self._lifecycle:
            if self._running:
                return
            with self._lock:
                self._running = True
                self._initializing = True
            self._add(self.root, False)
            self.refresh()
            with self._lock:
                self._initializing = False
                ready = self._ready()
            if ready:
                self._announce_ready()

    def refresh(self) -> None:
        with self._lifecycle:
            if not self._running:
                return
            try:
                children = set()
                with os.scandir(self.root) as entries:
                    for entry in entries:
                        child = self.root / entry.name
                        if (entry.name.casefold() in self.ignored or child == self.excluded
                                or entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            children.add(child)
            except OSError:
                with self._lock:
                    failed_before = self._scan_failed
                    self._scan_failed = True
                if not failed_before:
                    self._lost("watcher_error")
                return
            with self._lock:
                was_ready = self._ready()
                self._scan_failed = False
                self._desired = children
                existing = set(self._watches) - {self.root}
                removed, added = existing - children, children - existing
                retired = [self._watches.pop(path)["watcher"] for path in removed]
                # Prevent a synchronous arm callback from announcing partial coverage.
                initializing = self._initializing
                self._initializing = True
            if was_ready and (removed or added):
                self._lost("rescan_required")
            for watcher in retired:
                if watcher is not None:
                    watcher.stop()
            if self.root not in self._watches:
                self._add(self.root, False)
            for path in sorted(added):
                self._add(path, True)
            with self._lock:
                self._initializing = initializing
                ready = self._ready()
            if ready:
                self._announce_ready()
            elif not initializing:
                self._armed.wait(3.0)

    def stop(self) -> None:
        with self._lifecycle:
            with self._lock:
                self._running = False
                self._armed.clear()
                self._announced_ready = False
                watches = list(self._watches.values())
                self._watches.clear()
            workers = [item["watcher"] for item in watches if item["watcher"] is not None]
            if workers:
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=min(16, len(workers))) as pool:
                    list(pool.map(lambda watcher: watcher.stop(), workers))
