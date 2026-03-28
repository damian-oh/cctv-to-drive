"""Shared test helpers and dependency stubs."""

from __future__ import annotations

import sys
import types
from contextlib import contextmanager
import itertools
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TMP_ROOT = ROOT / "test_runtime"
_TEMP_COUNTER = itertools.count()

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@contextmanager
def workspace_tempdir():
    """Create a temporary directory inside the writable workspace."""
    TMP_ROOT.mkdir(exist_ok=True)
    temp_dir = TMP_ROOT / f"case_{next(_TEMP_COUNTER)}"
    temp_dir.mkdir()
    try:
        yield temp_dir
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def install_dependency_stubs() -> None:
    """Install lightweight stubs for optional third-party dependencies."""
    try:
        import dotenv  # noqa: F401
    except ModuleNotFoundError:
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *args, **kwargs: None
        sys.modules["dotenv"] = dotenv

    try:
        import numpy  # noqa: F401
    except ModuleNotFoundError:
        numpy = types.ModuleType("numpy")
        numpy.ndarray = object
        sys.modules["numpy"] = numpy

    try:
        import cv2  # noqa: F401
    except ModuleNotFoundError:
        cv2 = types.ModuleType("cv2")

        class DummyVideoWriter:
            def __init__(self, *args, **kwargs) -> None:
                self._opened = True

            def isOpened(self) -> bool:
                return self._opened

            def write(self, frame) -> None:
                return None

            def release(self) -> None:
                self._opened = False

        class DummyVideoCapture:
            def __init__(self, *args, **kwargs) -> None:
                self._opened = True

            def isOpened(self) -> bool:
                return self._opened

            def get(self, _prop: int) -> int:
                return 0

            def read(self):
                return False, None

            def release(self) -> None:
                self._opened = False

        class DummySubtractor:
            def apply(self, frame, learningRate=-1):
                return frame

        cv2.VideoWriter = DummyVideoWriter
        cv2.VideoCapture = DummyVideoCapture
        cv2.VideoWriter_fourcc = lambda *args: 0
        cv2.createBackgroundSubtractorMOG2 = (
            lambda **kwargs: DummySubtractor()
        )
        cv2.threshold = lambda fg_mask, thresh, maxval, mode: (None, fg_mask)
        cv2.findContours = lambda thresh, mode, method: ([], None)
        cv2.contourArea = lambda contour: 0
        cv2.CAP_PROP_FRAME_WIDTH = 3
        cv2.CAP_PROP_FRAME_HEIGHT = 4
        cv2.CAP_PROP_FPS = 5
        cv2.THRESH_BINARY = 0
        cv2.RETR_EXTERNAL = 0
        cv2.CHAIN_APPROX_SIMPLE = 0
        sys.modules["cv2"] = cv2

    try:
        from google.oauth2 import service_account  # noqa: F401
        from googleapiclient.discovery import build  # noqa: F401
        from googleapiclient.errors import HttpError  # noqa: F401
        from googleapiclient.http import MediaFileUpload  # noqa: F401
    except ModuleNotFoundError:
        google = sys.modules.setdefault("google", types.ModuleType("google"))
        oauth2 = sys.modules.setdefault(
            "google.oauth2", types.ModuleType("google.oauth2"),
        )
        service_account = sys.modules.setdefault(
            "google.oauth2.service_account",
            types.ModuleType("google.oauth2.service_account"),
        )

        class Credentials:
            @staticmethod
            def from_service_account_file(*args, **kwargs):
                return object()

        service_account.Credentials = Credentials
        oauth2.service_account = service_account
        google.oauth2 = oauth2

        googleapiclient = sys.modules.setdefault(
            "googleapiclient", types.ModuleType("googleapiclient"),
        )
        discovery = sys.modules.setdefault(
            "googleapiclient.discovery",
            types.ModuleType("googleapiclient.discovery"),
        )
        http = sys.modules.setdefault(
            "googleapiclient.http",
            types.ModuleType("googleapiclient.http"),
        )
        errors = sys.modules.setdefault(
            "googleapiclient.errors",
            types.ModuleType("googleapiclient.errors"),
        )

        class StubService:
            def files(self):
                return self

            def create(self, **kwargs):
                return self

            def execute(self):
                return {"id": "stub-id"}

        discovery.build = lambda *args, **kwargs: StubService()

        class MediaFileUpload:
            def __init__(self, *args, **kwargs) -> None:
                return None

        class HttpError(Exception):
            def __init__(self, resp=None, content=None) -> None:
                self.resp = resp or types.SimpleNamespace(status=500)
                super().__init__("HTTP error")

        http.MediaFileUpload = MediaFileUpload
        errors.HttpError = HttpError
        googleapiclient.discovery = discovery
        googleapiclient.http = http
        googleapiclient.errors = errors
