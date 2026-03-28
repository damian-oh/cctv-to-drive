from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import install_dependency_stubs, workspace_tempdir

install_dependency_stubs()

from cctv.recorder import Recorder, RecorderError


class RecorderTests(unittest.TestCase):
    def test_start_raises_if_writer_does_not_open(self) -> None:
        class ClosedWriter:
            def isOpened(self) -> bool:
                return False

            def release(self) -> None:
                return None

        with workspace_tempdir() as temp_dir:
            recorder = Recorder(temp_dir)
            with patch("cctv.recorder.cv2.VideoWriter", return_value=ClosedWriter()):
                with self.assertRaises(RecorderError):
                    recorder.start("clip.mp4", 1920, 1080, 15)

            self.assertFalse(recorder.is_recording)
