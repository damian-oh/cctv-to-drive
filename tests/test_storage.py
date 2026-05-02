from __future__ import annotations

import unittest
from pathlib import Path

from tests.support import install_dependency_stubs, workspace_tempdir

install_dependency_stubs()

from cctv.storage import StorageManager


class StorageManagerTests(unittest.TestCase):
    def test_cleanup_keeps_protected_files(self) -> None:
        with workspace_tempdir() as recordings_dir:
            old_clip = recordings_dir / "old.mp4"
            pending_clip = recordings_dir / "pending.mp4"
            old_clip.write_bytes(b"a" * 700_000)
            pending_clip.write_bytes(b"b" * 700_000)

            manager = StorageManager(recordings_dir, max_storage_mb=1)
            manager.mark_pending(pending_clip)

            manager.check_and_cleanup()

            self.assertFalse(old_clip.exists())
            self.assertTrue(pending_clip.exists())
