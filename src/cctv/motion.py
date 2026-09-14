"""MotionDetector — MOG2 background subtraction with pre-buffer."""

import collections
import logging

import cv2
import numpy as np

logger = logging.getLogger(__name__)


class MotionDetector:
    def __init__(
        self,
        history: int = 500,
        var_threshold: float = 16.0,
        detect_shadows: bool = True,
        min_contour_area: int = 5000,
        learning_rate: float = -1.0,
        pre_buffer_seconds: int = 3,
        fps: int = 15,
    ) -> None:
        self.min_contour_area = min_contour_area
        self.learning_rate = learning_rate

        self._subtractor = cv2.createBackgroundSubtractorMOG2(
            history=history,
            varThreshold=var_threshold,
            detectShadows=detect_shadows,
        )

        # Store roughly the requested number of seconds at the camera's frame
        # rate; deque eviction automatically keeps only the newest frames.
        buffer_size = max(1, fps * pre_buffer_seconds)
        self._pre_buffer: collections.deque[np.ndarray] = collections.deque(
            maxlen=buffer_size,
        )

    def detect(self, frame: np.ndarray) -> bool:
        """Check if motion is detected in the frame. Also adds frame to pre-buffer.

        Returns True if motion exceeds the min_contour_area threshold.
        """
        self._pre_buffer.append(frame)

        # MOG2 produces a foreground mask; its learning rate controls how
        # quickly the background model adapts to scene changes.
        fg_mask = self._subtractor.apply(frame, learningRate=self.learning_rate)

        # Threshold to remove shadows (shadows are marked as 127 by MOG2)
        _, thresh = cv2.threshold(fg_mask, 200, 255, cv2.THRESH_BINARY)

        # Find contours in the thresholded mask
        contours, _ = cv2.findContours(
            thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE,
        )

        for contour in contours:
            if cv2.contourArea(contour) >= self.min_contour_area:
                return True

        return False

    def get_pre_buffer(self) -> list[np.ndarray]:
        """Return a copy of the current pre-buffer frames."""
        return list(self._pre_buffer)

    def clear_pre_buffer(self) -> None:
        """Clear the pre-buffer (call after flushing to recorder)."""
        self._pre_buffer.clear()
