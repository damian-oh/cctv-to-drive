"""Main entry point — wires all components, manages threads, handles shutdown."""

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
from cctv.recorder import Recorder
from cctv.storage import StorageManager
from cctv.uploader import Uploader

logger = logging.getLogger(__name__)


def camera_loop(
    cam_config: CameraConfig,
    config: Config,
    upload_queue: queue.Queue,
    storage_manager: StorageManager,
    shutdown_event: threading.Event,
) -> None:
    """Per-camera thread: connect → detect motion → record → enqueue upload."""
    name = cam_config.name
    logger.info("[%s] Camera thread started", name)

    stream = CameraStream(
        name=name,
        rtsp_url=cam_config.rtsp_url,
        fps_fallback=config.video_fps_fallback,
        reconnect_delay=config.reconnect_delay,
        reconnect_max_delay=config.reconnect_max_delay,
    )

    if not stream.connect_with_retry(shutdown_event):
        logger.error("[%s] Could not connect — thread exiting", name)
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
                # Finish current recording before reconnecting
                if recording:
                    filepath = recorder.stop()
                    recording = False
                    if filepath:
                        storage_manager.check_and_cleanup()
                        upload_queue.put(str(filepath))
                if not stream.connect_with_retry(shutdown_event):
                    break
                # Reset detector for new stream session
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
            # Start recording — flush pre-buffer first
            timestamp = time.strftime("%Y%m%d-%H%M%S")
            filename = f"{name}_{timestamp}.mp4"
            recorder.start(filename, stream.width, stream.height, stream.fps)
            recording = True
            clip_start_time = now

            for buffered_frame in detector.get_pre_buffer():
                recorder.write_frame(buffered_frame)
            detector.clear_pre_buffer()

            logger.info("[%s] Motion detected — recording started", name)

        if recording:
            recorder.write_frame(frame)

            # Check stop conditions
            time_since_motion = now - last_motion_time
            clip_duration = now - clip_start_time

            if time_since_motion >= config.post_motion_seconds:
                # No motion for post_motion_seconds — stop
                filepath = recorder.stop()
                recording = False
                logger.info("[%s] Motion ended — clip saved", name)
                if filepath:
                    storage_manager.check_and_cleanup()
                    upload_queue.put(str(filepath))

            elif clip_duration >= config.max_clip_seconds:
                # Hit max clip length — split
                filepath = recorder.stop()
                recording = False
                logger.info("[%s] Max clip length reached — splitting", name)
                if filepath:
                    storage_manager.check_and_cleanup()
                    upload_queue.put(str(filepath))
                # Immediately start a new clip if motion is still active
                if time_since_motion < config.post_motion_seconds:
                    timestamp = time.strftime("%Y%m%d-%H%M%S")
                    filename = f"{name}_{timestamp}.mp4"
                    recorder.start(filename, stream.width, stream.height, stream.fps)
                    recording = True
                    clip_start_time = now

    # Clean up on shutdown
    if recording:
        filepath = recorder.stop()
        if filepath:
            upload_queue.put(str(filepath))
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
    upload_queue: queue.Queue = queue.Queue()
    storage_manager = StorageManager(config.recordings_dir, config.max_storage_mb)

    # Signal handler for graceful shutdown
    def signal_handler(signum, frame):
        sig_name = signal.Signals(signum).name
        logger.info("Received %s — shutting down gracefully...", sig_name)
        shutdown_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Start uploader thread
    uploader = Uploader(
        upload_queue=upload_queue,
        credentials_file=config.credentials_file,
        drive_folder_id=config.drive_folder_id,
        shutdown_event=shutdown_event,
        retry_attempts=config.upload_retry_attempts,
        retry_base_delay=config.upload_retry_base_delay,
        delete_after_upload=config.delete_after_upload,
    )
    uploader_thread = threading.Thread(
        target=uploader.run, name="uploader", daemon=True,
    )
    uploader_thread.start()

    # Start camera threads
    camera_threads = []
    for cam_config in config.cameras:
        t = threading.Thread(
            target=camera_loop,
            args=(cam_config, config, upload_queue, storage_manager, shutdown_event),
            name=f"camera-{cam_config.name}",
            daemon=True,
        )
        t.start()
        camera_threads.append(t)
        logger.info("Started thread for camera: %s", cam_config.name)

    # Wait for shutdown signal
    try:
        while not shutdown_event.is_set():
            shutdown_event.wait(timeout=1.0)
    except KeyboardInterrupt:
        shutdown_event.set()

    # Join camera threads (they should exit once shutdown_event is set)
    for t in camera_threads:
        t.join(timeout=30)
        if t.is_alive():
            logger.warning("Camera thread %s did not exit cleanly", t.name)

    # Wait for upload queue to drain
    logger.info("Waiting for pending uploads to complete...")
    uploader_thread.join(timeout=60)

    logger.info("CCTV system stopped")


if __name__ == "__main__":
    main()
