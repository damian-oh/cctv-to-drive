"""Main entry point - wires all components, manages threads, handles shutdown."""

import logging
import queue
import signal
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from cctv.camera import CameraStream
from cctv.config import CameraConfig, Config, load_config
from cctv.logger_setup import setup_logging
from cctv.motion import MotionDetector
from cctv.recorder import Recorder, RecorderError
from cctv.storage import StorageManager
from cctv.uploader import Uploader

logger = logging.getLogger(__name__)


def camera_loop(
    cam_config: CameraConfig,
    config: Config,
    upload_queue: queue.Queue[Path | None],
    storage_manager: StorageManager,
    shutdown_event: threading.Event,
) -> None:
    """Per-camera thread: connect, detect motion, record, and queue uploads."""
    name = cam_config.name
    logger.info("[%s] Camera thread started", name)

    stream = CameraStream(
        name=name,
        rtsp_url=cam_config.rtsp_url,
        fps_fallback=config.video_fps_fallback,
        reconnect_delay=config.reconnect_delay,
        reconnect_max_delay=config.reconnect_max_delay,
    )

    def finalize_clip(filepath: Path | None) -> None:
        if filepath is None:
            return
        storage_manager.mark_pending(filepath)
        storage_manager.check_and_cleanup()
        upload_queue.put(filepath)

    if not stream.connect_with_retry(shutdown_event):
        logger.error("[%s] Could not connect - thread exiting", name)
        return

    detector = MotionDetector(
        history=config.mog2_history,
        var_threshold=config.mog2_var_threshold,
        detect_shadows=config.mog2_detect_shadows,
        min_contour_area=config.min_contour_area,
        learning_rate=config.mog2_learning_rate,
        pre_buffer_seconds=config.pre_buffer_seconds,
        fps=stream.fps,
    )

    recorder = Recorder(recordings_dir=config.recordings_dir)

    recording = False
    last_motion_time = 0.0
    clip_start_time = 0.0

    while not shutdown_event.is_set():
        frame = stream.read_frame()

        if frame is None:
            if stream.needs_reconnect():
                logger.warning("[%s] Reconnecting...", name)
                if recording:
                    filepath = recorder.stop()
                    recording = False
                    finalize_clip(filepath)
                if not stream.connect_with_retry(shutdown_event):
                    break
                detector = MotionDetector(
                    history=config.mog2_history,
                    var_threshold=config.mog2_var_threshold,
                    detect_shadows=config.mog2_detect_shadows,
                    min_contour_area=config.min_contour_area,
                    learning_rate=config.mog2_learning_rate,
                    pre_buffer_seconds=config.pre_buffer_seconds,
                    fps=stream.fps,
                )
            continue

        motion = detector.detect(frame)
        now = time.time()

        if motion:
            last_motion_time = now

        if motion and not recording:
            timestamp = time.strftime("%Y%m%d-%H%M%S")
            filename = f"{name}_{timestamp}.mp4"
            try:
                recorder.start(filename, stream.width, stream.height, stream.fps)
            except RecorderError as exc:
                logger.error("[%s] Failed to start recording: %s", name, exc)
            else:
                recording = True
                clip_start_time = now

                for buffered_frame in detector.get_pre_buffer():
                    recorder.write_frame(buffered_frame)
                detector.clear_pre_buffer()

                logger.info("[%s] Motion detected - recording started", name)

        if recording:
            recorder.write_frame(frame)

            time_since_motion = now - last_motion_time
            clip_duration = now - clip_start_time

            if time_since_motion >= config.post_motion_seconds:
                filepath = recorder.stop()
                recording = False
                logger.info("[%s] Motion ended - clip saved", name)
                finalize_clip(filepath)

            elif clip_duration >= config.max_clip_seconds:
                filepath = recorder.stop()
                recording = False
                logger.info("[%s] Max clip length reached - splitting", name)
                finalize_clip(filepath)
                if time_since_motion < config.post_motion_seconds:
                    timestamp = time.strftime("%Y%m%d-%H%M%S")
                    filename = f"{name}_{timestamp}.mp4"
                    try:
                        recorder.start(filename, stream.width, stream.height, stream.fps)
                    except RecorderError as exc:
                        logger.error("[%s] Failed to continue split recording: %s", name, exc)
                    else:
                        recording = True
                        clip_start_time = now

    if recording:
        filepath = recorder.stop()
        finalize_clip(filepath)
    stream.release()
    logger.info("[%s] Camera thread stopped", name)


def main() -> None:
    config = load_config()

    setup_logging(
        log_level=config.log_level,
        log_dir=config.log_dir,
        log_max_bytes=config.log_max_bytes,
        log_backup_count=config.log_backup_count,
    )

    logger.info("CCTV system starting with %d camera(s)", len(config.cameras))

    shutdown_event = threading.Event()
    upload_queue: queue.Queue[Path | None] = queue.Queue()
    storage_manager = StorageManager(config.recordings_dir, config.max_storage_mb)

    def signal_handler(signum, frame):
        sig_name = signal.Signals(signum).name
        logger.info("Received %s - shutting down gracefully...", sig_name)
        shutdown_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    uploader = Uploader(
        upload_queue=upload_queue,
        credentials_file=config.credentials_file,
        drive_folder_id=config.drive_folder_id,
        storage_manager=storage_manager,
        retry_attempts=config.upload_retry_attempts,
        retry_base_delay=config.upload_retry_base_delay,
        delete_after_upload=config.delete_after_upload,
    )
    uploader_thread = threading.Thread(
        target=uploader.run,
        name="uploader",
    )
    uploader_thread.start()

    camera_threads = []
    for cam_config in config.cameras:
        thread = threading.Thread(
            target=camera_loop,
            args=(cam_config, config, upload_queue, storage_manager, shutdown_event),
            name=f"camera-{cam_config.name}",
        )
        thread.start()
        camera_threads.append(thread)
        logger.info("Started thread for camera: %s", cam_config.name)

    try:
        while not shutdown_event.is_set():
            shutdown_event.wait(timeout=1.0)
    except KeyboardInterrupt:
        shutdown_event.set()

    for thread in camera_threads:
        thread.join()

    logger.info("Waiting for pending uploads to complete...")
    upload_queue.put(None)
    upload_queue.join()
    uploader_thread.join()

    logger.info("CCTV system stopped")


if __name__ == "__main__":
    main()
