"""Storage manager — tracks recordings directory and evicts unprotected files."""

import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)


class StorageManager:
    def __init__(self, recordings_dir: Path, max_storage_mb: int) -> None:
        self.recordings_dir = recordings_dir
        self.max_storage_bytes = max_storage_mb * 1024 * 1024
        self._lock = threading.Lock()
        self._protected_files: set[Path] = set()
        self.recordings_dir.mkdir(parents=True, exist_ok=True)

    def mark_pending(self, filepath: Path) -> None:
        """Protect a file from cleanup while active, queued, or uploading."""
        # Resolve relative and absolute spellings to the same key for callers
        # operating from different working directories.
        normalized = filepath.resolve(strict=False)
        with self._lock:
            self._protected_files.add(normalized)

    def mark_complete(self, filepath: Path) -> None:
        """Remove cleanup protection after upload processing completes."""
        normalized = filepath.resolve(strict=False)
        with self._lock:
            self._protected_files.discard(normalized)

    def check_and_cleanup(self) -> None:
        """Delete oldest files until total size is under the limit."""
        with self._lock:
            # Serialize size calculation, protection checks, and deletion so
            # an upload thread cannot unprotect a file mid-cleanup.
            files = sorted(
                self.recordings_dir.iterdir(),
                key=lambda f: f.stat().st_mtime,
            )
            files = [f for f in files if f.is_file()]

            total = sum(f.stat().st_size for f in files)
            protected_only = True

            # Oldest files are evicted first, while protected files remain
            # available to active recordings or pending uploads.
            for oldest in files:
                if total <= self.max_storage_bytes:
                    break
                if oldest.resolve(strict=False) in self._protected_files:
                    continue

                protected_only = False
                size = oldest.stat().st_size
                try:
                    oldest.unlink()
                    total -= size
                    logger.info(
                        "Storage cleanup: deleted %s (%.1f MB freed)",
                        oldest.name,
                        size / (1024 * 1024),
                    )
                except OSError as e:
                    logger.warning("Failed to delete %s: %s", oldest.name, e)

            if total > self.max_storage_bytes and protected_only and files:
                logger.warning(
                    "Storage usage remains above limit because all remaining "
                    "files are protected",
                )

    def get_usage_mb(self) -> float:
        """Return current storage usage in MB."""
        with self._lock:
            total = sum(
                f.stat().st_size
                for f in self.recordings_dir.iterdir()
                if f.is_file()
            )
            return total / (1024 * 1024)
