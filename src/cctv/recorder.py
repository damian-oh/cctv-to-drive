"""Recorder — cv2.VideoWriter wrapper for recording clips to disk."""

import logging
from pathlib import Path

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class RecorderError(Exception):
    """Raised when a recording cannot be started."""


class Recorder:
    def __init__(self, recordings_dir: Path) -> None:
        self.recordings_dir = recordings_dir
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        self._writer: cv2.VideoWriter | None = None
        self._filepath: Path | None = None
        self._frame_count: int = 0

    @property
    def is_recording(self) -> bool:
        return self._writer is not None

    def start(self, filename: str, width: int, height: int, fps: int) -> Path:
        """Start a new recording. Returns the full file path."""
        # Starting a clip is also the boundary between segments, so close any
        # previous writer before replacing its path and frame counter.
        self.stop()  # close any existing recording

        self._filepath = self.recordings_dir / filename
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self._writer = cv2.VideoWriter(
            str(self._filepath), fourcc, fps, (width, height),
        )
        if not self._writer.isOpened():
            # OpenCV may return a writer object that failed to initialize;
            # release it and clear state before reporting the failure.
            self._writer.release()
            self._writer = None
            self._filepath = None
            raise RecorderError(
                f"Failed to open video writer for {filename}",
            )
        self._frame_count = 0
        logger.info("Recording started: %s", filename)
        return self._filepath

    def write_frame(self, frame: np.ndarray) -> None:
        """Write a single frame to the current recording."""
        if self._writer is not None:
            # Ignore writes outside an active clip so callers can share the
            # same frame loop with recorder lifecycle transitions.
            self._writer.write(frame)
            self._frame_count += 1

    def stop(self) -> Path | None:
        """Stop recording, release writer. Returns filepath of the completed clip."""
        if self._writer is None:
            return None

        self._writer.release()
        self._writer = None

        # Save the completed path before clearing it so the caller can enqueue
        # the finished file for storage management and upload.
        filepath = self._filepath
        self._filepath = None
        logger.info(
            "Recording stopped: %s (%d frames)",
            filepath.name if filepath else "unknown",
            self._frame_count,
        )
        self._frame_count = 0
        return filepath
