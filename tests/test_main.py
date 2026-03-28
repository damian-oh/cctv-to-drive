from __future__ import annotations

import queue
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import install_dependency_stubs, workspace_tempdir

install_dependency_stubs()

import main
from cctv.recorder import RecorderError
from cctv.storage import StorageManager


class MainFlowTests(unittest.TestCase):
    def test_main_processes_final_clip_queued_after_shutdown(self) -> None:
        with workspace_tempdir() as root:
            recordings_dir = root / "recordings"
            recordings_dir.mkdir()
            processed: list[Path] = []

            class FakeUploader:
                def __init__(
                    self,
                    upload_queue,
                    credentials_file,
                    drive_folder_id,
                    storage_manager,
                    retry_attempts=5,
                    retry_base_delay=2.0,
                    delete_after_upload=True,
                ) -> None:
                    self.upload_queue = upload_queue
                    self.storage_manager = storage_manager

                def run(self) -> None:
                    while True:
                        filepath = self.upload_queue.get()
                        try:
                            if filepath is None:
                                break
                            processed.append(filepath)
                            self.storage_manager.mark_complete(filepath)
                        finally:
                            self.upload_queue.task_done()

            def fake_camera_loop(
                cam_config,
                config,
                upload_queue,
                storage_manager,
                shutdown_event,
            ) -> None:
                clip = config.recordings_dir / "final.mp4"
                clip.write_bytes(b"clip")
                shutdown_event.set()
                storage_manager.mark_pending(clip)
                upload_queue.put(clip)

            config = types.SimpleNamespace(
                cameras=[types.SimpleNamespace(name="front_door")],
                recordings_dir=recordings_dir,
                max_storage_mb=50,
                credentials_file="credentials.json",
                drive_folder_id="folder-id",
                upload_retry_attempts=1,
                upload_retry_base_delay=0.01,
                delete_after_upload=False,
                log_level="INFO",
                log_dir=root / "logs",
                log_max_bytes=1024,
                log_backup_count=1,
            )

            with patch.object(main, "load_config", return_value=config), patch.object(
                main, "setup_logging",
            ), patch.object(main, "Uploader", FakeUploader), patch.object(
                main, "camera_loop", new=fake_camera_loop,
            ), patch.object(main.signal, "signal"):
                main.main()

            self.assertEqual(processed, [recordings_dir / "final.mp4"])

    def test_camera_loop_handles_recorder_error_without_crashing(self) -> None:
        with workspace_tempdir() as recordings_dir:
            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=50)
            shutdown_event = threading.Event()

            class FakeStream:
                def __init__(self, *args, **kwargs) -> None:
                    self.width = 1280
                    self.height = 720
                    self.fps = 15
                    self._calls = 0

                def connect_with_retry(self, shutdown_event) -> bool:
                    return True

                def read_frame(self):
                    self._calls += 1
                    if self._calls == 2:
                        shutdown_event.set()
                    return object()

                def needs_reconnect(self) -> bool:
                    return False

                def release(self) -> None:
                    return None

            class FakeMotionDetector:
                def __init__(self, *args, **kwargs) -> None:
                    self._calls = 0

                def detect(self, frame) -> bool:
                    self._calls += 1
                    return self._calls == 1

                def get_pre_buffer(self):
                    return []

                def clear_pre_buffer(self) -> None:
                    return None

            class FailingRecorder:
                def __init__(self, recordings_dir: Path) -> None:
                    return None

                def start(self, filename: str, width: int, height: int, fps: int):
                    raise RecorderError("writer failed")

                def write_frame(self, frame) -> None:
                    return None

                def stop(self):
                    return None

            config = types.SimpleNamespace(
                video_fps_fallback=15,
                reconnect_delay=0.01,
                reconnect_max_delay=0.02,
                mog2_history=10,
                mog2_var_threshold=16,
                mog2_detect_shadows=True,
                min_contour_area=100,
                mog2_learning_rate=-1.0,
                pre_buffer_seconds=1,
                recordings_dir=recordings_dir,
                post_motion_seconds=1,
                max_clip_seconds=10,
            )
            cam_config = types.SimpleNamespace(name="front_door", rtsp_url="rtsp://camera")

            with patch.object(main, "CameraStream", FakeStream), patch.object(
                main, "MotionDetector", FakeMotionDetector,
            ), patch.object(main, "Recorder", FailingRecorder):
                main.camera_loop(
                    cam_config,
                    config,
                    upload_queue,
                    storage_manager,
                    shutdown_event,
                )

            self.assertTrue(upload_queue.empty())
