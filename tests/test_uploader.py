from __future__ import annotations

import queue
import unittest
from pathlib import Path

from tests.support import install_dependency_stubs, workspace_tempdir

install_dependency_stubs()

from cctv.storage import StorageManager
from cctv.uploader import Uploader


class UploaderTests(unittest.TestCase):
    def test_run_processes_items_before_sentinel_exit(self) -> None:
        with workspace_tempdir() as recordings_dir:
            clip = recordings_dir / "clip.mp4"
            clip.write_bytes(b"clip-data")

            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=10)
            storage_manager.mark_pending(clip)
            upload_queue.put(clip)
            upload_queue.put(None)

            uploader = Uploader(
                upload_queue=upload_queue,
                credentials_file="credentials.json",
                drive_folder_id="folder-id",
                storage_manager=storage_manager,
                delete_after_upload=False,
            )

            processed: list[Path] = []
            uploader._authenticate = lambda: None
            uploader._upload_file = lambda filepath: processed.append(filepath) or True

            uploader.run()

            self.assertEqual(processed, [clip])
            self.assertNotIn(clip.resolve(strict=False), storage_manager._pending_uploads)
