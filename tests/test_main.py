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

    def test_camera_loop_records_every_frame_continuously(self) -> None:
        with workspace_tempdir() as recordings_dir:
            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=50)
            shutdown_event = threading.Event()
            frames = ["frame-1", "frame-2", "frame-3"]
            written_frames = []
            start_args = []
            stop_paths = []

            class FakeStream:
                def __init__(self, *args, **kwargs) -> None:
                    self.width = 1280
                    self.height = 720
                    self.fps = 15
                    self._calls = 0

                def connect_with_retry(self, shutdown_event) -> bool:
                    return True

                def read_frame(self):
                    frame = frames[self._calls]
                    self._calls += 1
                    if self._calls == len(frames):
                        shutdown_event.set()
                    return frame

                def needs_reconnect(self) -> bool:
                    return False

                def release(self) -> None:
                    return None

            class FakeRecorder:
                def __init__(self, recordings_dir: Path) -> None:
                    self.recordings_dir = recordings_dir
                    self._filepath = None

                def start(self, filename: str, width: int, height: int, fps: int):
                    start_args.append((filename, width, height, fps))
                    self._filepath = self.recordings_dir / filename
                    self._filepath.write_bytes(b"clip")
                    return self._filepath

                def write_frame(self, frame) -> None:
                    written_frames.append(frame)

                def stop(self):
                    filepath = self._filepath
                    self._filepath = None
                    stop_paths.append(filepath)
                    return filepath

            config = types.SimpleNamespace(
                video_fps_fallback=15,
                reconnect_delay=0.01,
                reconnect_max_delay=0.02,
                recordings_dir=recordings_dir,
                max_clip_seconds=10,
            )
            cam_config = types.SimpleNamespace(name="front_door", rtsp_url="rtsp://camera")

            with patch.object(main, "CameraStream", FakeStream), patch.object(
                main, "Recorder", FakeRecorder,
            ):
                main.camera_loop(
                    cam_config,
                    config,
                    upload_queue,
                    storage_manager,
                    shutdown_event,
                )

            self.assertEqual(written_frames, frames)
            self.assertEqual(len(start_args), 1)
            self.assertEqual(upload_queue.get_nowait(), stop_paths[0])
            self.assertTrue(upload_queue.empty())

    def test_camera_loop_splits_continuous_recordings_at_max_clip_seconds(self) -> None:
        with workspace_tempdir() as recordings_dir:
            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=50)
            shutdown_event = threading.Event()
            frames = ["frame-1", "frame-2", "frame-3"]
            frames_by_file = {}
            stop_paths = []

            class FakeStream:
                def __init__(self, *args, **kwargs) -> None:
                    self.width = 1280
                    self.height = 720
                    self.fps = 15
                    self._calls = 0

                def connect_with_retry(self, shutdown_event) -> bool:
                    return True

                def read_frame(self):
                    frame = frames[self._calls]
                    self._calls += 1
                    if self._calls == len(frames):
                        shutdown_event.set()
                    return frame

                def needs_reconnect(self) -> bool:
                    return False

                def release(self) -> None:
                    return None

            class FakeRecorder:
                def __init__(self, recordings_dir: Path) -> None:
                    self.recordings_dir = recordings_dir
                    self._filepath = None

                def start(self, filename: str, width: int, height: int, fps: int):
                    self._filepath = self.recordings_dir / filename
                    self._filepath.write_bytes(b"clip")
                    frames_by_file[filename] = []
                    return self._filepath

                def write_frame(self, frame) -> None:
                    frames_by_file[self._filepath.name].append(frame)

                def stop(self):
                    filepath = self._filepath
                    self._filepath = None
                    stop_paths.append(filepath)
                    return filepath

            config = types.SimpleNamespace(
                video_fps_fallback=15,
                reconnect_delay=0.01,
                reconnect_max_delay=0.02,
                recordings_dir=recordings_dir,
                max_clip_seconds=10,
            )
            cam_config = types.SimpleNamespace(name="front_door", rtsp_url="rtsp://camera")

            with patch.object(main, "CameraStream", FakeStream), patch.object(
                main, "Recorder", FakeRecorder,
            ), patch.object(
                main.time, "time", side_effect=[0.0, 11.0, 12.0],
            ), patch.object(
                main.time,
                "strftime",
                return_value="20240101-000000",
            ):
                main.camera_loop(
                    cam_config,
                    config,
                    upload_queue,
                    storage_manager,
                    shutdown_event,
                )

            queued_paths = []
            while not upload_queue.empty():
                queued_paths.append(upload_queue.get_nowait())

            self.assertEqual(queued_paths, stop_paths)
            self.assertEqual(
                frames_by_file["front_door_20240101-000000_000001.mp4"],
                ["frame-1", "frame-2"],
            )
            self.assertEqual(
                frames_by_file["front_door_20240101-000000_000002.mp4"],
                ["frame-3"],
            )
            self.assertEqual(len(set(queued_paths)), 2)

    def test_camera_loop_protects_active_recording_from_cleanup(self) -> None:
        with workspace_tempdir() as recordings_dir:
            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=0)
            shutdown_event = threading.Event()
            cleanup_ran = False
            active_exists_during_cleanup = False
            stop_paths = []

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
                    shutdown_event.set()
                    return "frame"

                def needs_reconnect(self) -> bool:
                    return False

                def release(self) -> None:
                    return None

            class FakeRecorder:
                def __init__(self, recordings_dir: Path) -> None:
                    self.recordings_dir = recordings_dir
                    self._filepath = None

                def start(self, filename: str, width: int, height: int, fps: int):
                    self._filepath = self.recordings_dir / filename
                    self._filepath.write_bytes(b"active")
                    return self._filepath

                def write_frame(self, frame) -> None:
                    nonlocal cleanup_ran, active_exists_during_cleanup
                    storage_manager.check_and_cleanup()
                    cleanup_ran = True
                    active_exists_during_cleanup = self._filepath.exists()

                def stop(self):
                    filepath = self._filepath
                    self._filepath = None
                    stop_paths.append(filepath)
                    return filepath

            config = types.SimpleNamespace(
                video_fps_fallback=15,
                reconnect_delay=0.01,
                reconnect_max_delay=0.02,
                recordings_dir=recordings_dir,
                max_clip_seconds=10,
            )
            cam_config = types.SimpleNamespace(name="front_door", rtsp_url="rtsp://camera")

            with patch.object(main, "CameraStream", FakeStream), patch.object(
                main, "Recorder", FakeRecorder,
            ):
                main.camera_loop(
                    cam_config,
                    config,
                    upload_queue,
                    storage_manager,
                    shutdown_event,
                )

            self.assertTrue(cleanup_ran)
            self.assertTrue(active_exists_during_cleanup)
            self.assertEqual(upload_queue.get_nowait(), stop_paths[0])
            self.assertTrue(stop_paths[0].exists())

    def test_camera_loop_handles_recorder_error_without_crashing(self) -> None:
        with workspace_tempdir() as recordings_dir:
            upload_queue: queue.Queue[Path | None] = queue.Queue()
            storage_manager = StorageManager(recordings_dir, max_storage_mb=50)
            shutdown_event = threading.Event()
            start_attempts = []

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

            class FailingRecorder:
                def __init__(self, recordings_dir: Path) -> None:
                    return None

                def start(self, filename: str, width: int, height: int, fps: int):
                    start_attempts.append(filename)
                    raise RecorderError("writer failed")

                def write_frame(self, frame) -> None:
                    return None

                def stop(self):
                    return None

            config = types.SimpleNamespace(
                video_fps_fallback=15,
                reconnect_delay=0.01,
                reconnect_max_delay=0.02,
                recordings_dir=recordings_dir,
                max_clip_seconds=10,
            )
            cam_config = types.SimpleNamespace(name="front_door", rtsp_url="rtsp://camera")

            with patch.object(main, "CameraStream", FakeStream), patch.object(
                main, "Recorder", FailingRecorder,
            ):
                main.camera_loop(
                    cam_config,
                    config,
                    upload_queue,
                    storage_manager,
                    shutdown_event,
                )

            self.assertEqual(len(start_attempts), 2)
            self.assertTrue(upload_queue.empty())
