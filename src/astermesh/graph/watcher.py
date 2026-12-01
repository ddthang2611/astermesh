import contextlib
import os
import sys
import threading
import unicodedata
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from astermesh.graph.builder import GraphBuilder
from astermesh.graph.filters import (
    is_ignored_dir,
    is_ignored_file,
    is_saved_webpage_dir,
    is_vendor_js_path,
)

_HANDLED_EVENT_TYPES: frozenset[str] = frozenset({
    "created",
    "modified",
    "deleted",
    "moved",
})
_BASE_CONFIG_FILES: frozenset[str] = frozenset({
    "tsconfig.json",
    "jsconfig.json",
    "tsconfig.app.json",
    "package.json",
})


# file system change event handler
class GraphEventHandler(FileSystemEventHandler):
    def __init__(
        self,
        builder: GraphBuilder,
        on_updated: Callable[[], None] | None = None,
        debounce_sec: float = 0.3,
        on_dir_created: Callable[[Path], None] | None = None,
    ) -> None:
        self.builder = builder
        self.on_updated = on_updated
        self.debounce_sec = debounce_sec
        self._on_dir_created = on_dir_created
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def _is_supported_file(self, fpath: Path) -> bool:
        if is_ignored_file(fpath.name):
            return False
        ext = fpath.suffix.lower()
        return (
            self.builder.registry.plugin_for_extension(ext) is not None
            or self.builder.parser.supports(ext)
            or self.builder.satellite.supports(fpath)
        )

    # reload resolver config under builder lock
    def _maybe_reload_config(self, *paths: Path) -> bool:
        watch_files = self.builder.registry.all_config_watch_files() | _BASE_CONFIG_FILES
        if not any(p.name in watch_files for p in paths):
            return False
        if any(p.name in _BASE_CONFIG_FILES for p in paths):
            with self.builder.lock:
                self.builder.resolver.reload_config()
        return True

    def _is_in_saved_webpage_dir(self, rel: str, is_dir: bool) -> bool:
        parts = rel.split("/")
        limit = len(parts) if is_dir else len(parts) - 1
        for idx in range(limit):
            seg = parts[idx]
            if not seg.lower().endswith("_files"):
                continue
            parent_dir = self.builder.root_path.joinpath(*parts[:idx])
            try:
                siblings = set(os.listdir(parent_dir))
            except OSError:
                continue
            if is_saved_webpage_dir(seg, siblings):
                return True
        return False

    def _relative_to_root(self, path: Path) -> str | None:
        try:
            raw_rel = path.resolve().relative_to(self.builder.root_path).as_posix()
        except (OSError, ValueError):
            return None
        rel = unicodedata.normalize("NFC", raw_rel)
        if is_ignored_dir(rel):
            return None
        plugin_ignores = self.builder.registry.all_ignore_dirs()
        if any(seg in plugin_ignores for seg in Path(rel).parts):
            return None
        if is_vendor_js_path(rel):
            return None
        is_dir = path.is_dir()
        if self.builder.is_excluded(rel, is_dir=is_dir):
            return None
        if self._is_in_saved_webpage_dir(rel, is_dir=is_dir):
            return None
        return rel

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in _HANDLED_EVENT_TYPES:
            return

        src_path = Path(os.fsdecode(event.src_path))
        rel_path = self._relative_to_root(src_path)
        if rel_path is None:
            return

        if event.event_type == "deleted":
            reloaded = self._maybe_reload_config(src_path)
            if not event.is_directory and self._is_supported_file(src_path):
                self.builder.update_file(src_path)
                self._schedule_callback()
            else:
                self.builder.remove_path(rel_path)
                if reloaded:
                    self._schedule_callback()
        elif event.event_type in ("created", "modified"):
            reloaded = self._maybe_reload_config(src_path)
            if not event.is_directory and self._is_supported_file(src_path):
                self.builder.update_file(src_path)
                self._schedule_callback()
            elif event.is_directory and event.event_type == "created":
                with self.builder.lock:
                    self.builder.ensure_folder(src_path)
                if self._on_dir_created is not None:
                    self._on_dir_created(src_path)
                self._schedule_callback()
            elif reloaded:
                self._schedule_callback()
        elif event.event_type == "moved":
            raw_dest = getattr(event, "dest_path", "")
            dest_str = os.fsdecode(raw_dest) if raw_dest else ""
            dest_path = Path(dest_str) if dest_str else None
            dest_rel = self._relative_to_root(dest_path) if dest_path is not None else None
            if dest_path is not None and dest_rel is not None:
                reloaded = self._maybe_reload_config(src_path, dest_path)
            else:
                reloaded = self._maybe_reload_config(src_path)

            if not event.is_directory and self._is_supported_file(src_path):
                self.builder.update_file(src_path)
            else:
                self.builder.remove_path(rel_path)
            if (
                dest_path is not None
                and dest_rel is not None
                and dest_path.exists()
                and not event.is_directory
                and self._is_supported_file(dest_path)
            ):
                self.builder.update_file(dest_path)
            if reloaded or self._is_supported_file(src_path) or dest_rel is not None:
                self._schedule_callback()

    def cancel_timer(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None

    def _schedule_callback(self) -> None:
        if not self.on_updated:
            return
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_sec, self.on_updated)
            self._timer.daemon = True
            self._timer.start()


# workspace watchdog observer manager
class WorkspaceWatcher:
    def __init__(
        self,
        builder: GraphBuilder,
        on_updated: Callable[[], None] | None = None,
        debounce_sec: float = 0.3,
    ) -> None:
        self.builder = builder
        self.observer = Observer()
        self._per_dir_mode = sys.platform.startswith("linux")
        self._watched_dirs: set[Path] = set()
        self.handler = GraphEventHandler(
            builder,
            on_updated=on_updated,
            debounce_sec=debounce_sec,
            on_dir_created=self._schedule_dir_if_needed if self._per_dir_mode else None,
        )
        self._started = False

    def _schedule_dir_if_needed(self, dir_path: Path) -> None:
        if not self._started:
            return
        try:
            resolved = dir_path.resolve()
        except OSError:
            return
        if resolved in self._watched_dirs or not resolved.is_dir():
            return
        with contextlib.suppress(OSError, RuntimeError):
            self.observer.schedule(self.handler, str(resolved), recursive=False)
            self._watched_dirs.add(resolved)

    def _iter_watched_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        root = self.builder.root_path
        plugin_ignores = self.builder.registry.all_ignore_dirs()
        root_len = len(str(root))
        for dirpath, dirnames, filenames in os.walk(root):
            curr_dir = Path(dirpath)
            rel_dir = (
                "."
                if curr_dir == root
                else (dirpath[root_len:].replace(os.sep, "/").lstrip("/") or ".")
            )
            dirs.append(curr_dir)
            sibling_lower = {f.lower() for f in filenames}
            kept: list[str] = []
            for d in dirnames:
                if (
                    is_ignored_dir(d)
                    or d in plugin_ignores
                    or is_saved_webpage_dir(d, sibling_lower)
                ):
                    continue
                rel_sub = d if rel_dir == "." else f"{rel_dir}/{d}"
                if self.builder.is_excluded(rel_sub, is_dir=True):
                    continue
                kept.append(d)
            dirnames[:] = kept
        return dirs

    def start(self) -> bool:
        if self._started:
            return True
        try:
            if self._per_dir_mode:
                for watch_dir in self._iter_watched_dirs():
                    resolved = watch_dir.resolve()
                    if resolved not in self._watched_dirs:
                        self.observer.schedule(self.handler, str(resolved), recursive=False)
                        self._watched_dirs.add(resolved)
            else:
                self.observer.schedule(self.handler, str(self.builder.root_path), recursive=True)
            self.observer.daemon = True
            self.observer.start()
            self._started = True
            return True
        except (OSError, RuntimeError):
            with contextlib.suppress(OSError, RuntimeError):
                self.observer.unschedule_all()
            self._watched_dirs.clear()
            return False

    def stop(self) -> None:
        self.handler.cancel_timer()
        self._watched_dirs.clear()
        if not self._started:
            return
        self._started = False
        try:
            self.observer.unschedule_all()
            self.observer.stop()
            if self.observer.is_alive():
                self.observer.join(timeout=2.0)
        except (OSError, RuntimeError):
            return
