"""CameraStream — RTSP connection with automatic reconnection and backoff."""

import logging
import time

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class CameraStream:
    def __init__(
        self,
        name: str,
        rtsp_url: str,
        fps_fallback: int = 15,
        reconnect_delay: float = 2.0,
        reconnect_max_delay: float = 60.0,
    ) -> None:
        self.name = name
        self.rtsp_url = rtsp_url
        self.fps_fallback = fps_fallback
        self.reconnect_delay = reconnect_delay
        self.reconnect_max_delay = reconnect_max_delay

        self._cap: cv2.VideoCapture | None = None
        self._width: int = 0
        self._height: int = 0
        self._fps: int = 0
        self._consecutive_failures: int = 0
        self._max_failures = 30  # trigger reconnect after this many read failures

    @property
    def width(self) -> int:
        return self._width

    @property
    def height(self) -> int:
        return self._height

    @property
    def fps(self) -> int:
        return self._fps

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def connect(self) -> bool:
        """Open the RTSP stream. Returns True on success."""
        # Always tear down the previous capture first so reconnects do not
        # leave an OpenCV handle or stale stream metadata behind.
        self.release()
        logger.info("[%s] Connecting to %s", self.name, self._safe_url())
        self._cap = cv2.VideoCapture(self.rtsp_url)

        if not self._cap.isOpened():
            logger.error("[%s] Failed to open RTSP stream", self.name)
            return False

        self._width = int(self._cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self._height = int(self._cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        self._fps = int(self._cap.get(cv2.CAP_PROP_FPS))
        if self._fps == 0:
            # Some RTSP sources do not report an FPS value even though frames
            # can be read, so use the configured value for the writer.
            self._fps = self.fps_fallback

        self._consecutive_failures = 0
        logger.info(
            "[%s] Connected: %dx%d @ %d fps",
            self.name, self._width, self._height, self._fps,
        )
        return True

    def connect_with_retry(self, shutdown_event) -> bool:
        """Keep trying to connect with exponential backoff until success or shutdown."""
        delay = self.reconnect_delay
        while not shutdown_event.is_set():
            if self.connect():
                return True
            logger.warning(
                "[%s] Retrying in %.1fs...", self.name, delay,
            )
            # Waiting on the event makes shutdown interruptible instead of
            # forcing the thread to sleep through the entire retry delay.
            shutdown_event.wait(delay)
            delay = min(delay * 2, self.reconnect_max_delay)
        return False

    def read_frame(self) -> np.ndarray | None:
        """Read a single frame. Returns None on failure."""
        if self._cap is None:
            return None

        ret, frame = self._cap.read()
        if ret:
            self._consecutive_failures = 0
            return frame

        # A single dropped frame is tolerated; sustained failures indicate
        # that the capture should be rebuilt by the caller.
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._max_failures:
            logger.warning(
                "[%s] %d consecutive read failures — stream lost",
                self.name, self._consecutive_failures,
            )
        return None

    def needs_reconnect(self) -> bool:
        """Check if the stream has failed enough to warrant reconnection."""
        return self._consecutive_failures >= self._max_failures

    def release(self) -> None:
        """Release the capture device."""
        if self._cap is not None:
            self._cap.release()
            self._cap = None

    def _safe_url(self) -> str:
        """Return RTSP URL with password masked for logging."""
        # Mask the password between ':' and '@' in rtsp://user:pass@host
        # without changing the URL used to open the actual stream.
        url = self.rtsp_url
        try:
            at_idx = url.index("@")
            colon_idx = url.index(":", url.index("//") + 2)
            return url[:colon_idx + 1] + "****" + url[at_idx:]
        except ValueError:
            return url
