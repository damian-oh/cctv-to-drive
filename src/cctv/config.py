"""Configuration loader — reads .env and exposes typed settings."""

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


@dataclass
class CameraConfig:
    name: str
    ip: str
    username: str
    password: str

    @property
    def rtsp_url(self) -> str:
        port = int(os.getenv("RTSP_PORT", "554"))
        path = os.getenv("RTSP_PATH", "stream1")
        return f"rtsp://{self.username}:{self.password}@{self.ip}:{port}/{path}"


@dataclass
class Config:
    # Google Drive
    credentials_file: str = "credentials.json"
    drive_folder_id: str = ""

    # Cameras
    cameras: list[CameraConfig] = field(default_factory=list)

    # RTSP reconnection
    reconnect_delay: float = 2.0
    reconnect_max_delay: float = 60.0

    # Motion detection
    mog2_history: int = 500
    mog2_var_threshold: float = 16.0
    mog2_detect_shadows: bool = True
    min_contour_area: int = 5000
    mog2_learning_rate: float = -1.0

    # Recording
    pre_buffer_seconds: int = 3
    post_motion_seconds: int = 10
    max_clip_seconds: int = 300
    video_fps_fallback: int = 15

    # Storage
    recordings_dir: Path = field(default_factory=lambda: Path("recordings"))
    max_storage_mb: int = 5000
    delete_after_upload: bool = True

    # Upload
    upload_retry_attempts: int = 5
    upload_retry_base_delay: float = 2.0

    # Logging
    log_level: str = "INFO"
    log_dir: Path = field(default_factory=lambda: Path("logs"))
    log_max_bytes: int = 10_485_760
    log_backup_count: int = 5


def _parse_bool(value: str) -> bool:
    # Treat only the documented truthy spellings as true; all other values
    # intentionally fall back to false.
    return value.strip().lower() in ("true", "1", "yes")


def _parse_cameras(raw: str) -> list[CameraConfig]:
    cameras = []
    # Cameras are separated by semicolons, while each camera's four fields
    # are separated by commas: name, IP, username, password.
    for entry in raw.split(";"):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(",")
        if len(parts) != 4:
            print(
                f"Error: Invalid camera entry '{entry}'. "
                "Expected format: name,ip,username,password",
                file=sys.stderr,
            )
            sys.exit(1)
        cameras.append(CameraConfig(
            name=parts[0].strip(),
            ip=parts[1].strip(),
            username=parts[2].strip(),
            password=parts[3].strip(),
        ))
    return cameras


def load_config(env_path: str | None = None) -> Config:
    """Load configuration from .env file and return a Config instance."""
    load_dotenv(env_path or ".env")

    # Validate required fields before converting optional values, so startup
    # fails with a useful configuration message rather than a later error.
    drive_folder_id = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "")
    if not drive_folder_id or drive_folder_id == "your_folder_id_here":
        print("Error: GOOGLE_DRIVE_FOLDER_ID is not set in .env", file=sys.stderr)
        sys.exit(1)

    cameras_raw = os.getenv("CAMERAS", "")
    if not cameras_raw:
        print("Error: CAMERAS is not set in .env", file=sys.stderr)
        sys.exit(1)

    cameras = _parse_cameras(cameras_raw)
    if not cameras:
        print("Error: No valid cameras found in CAMERAS config", file=sys.stderr)
        sys.exit(1)

    return Config(
        credentials_file=os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json"),
        drive_folder_id=drive_folder_id,
        cameras=cameras,
        reconnect_delay=float(os.getenv("RTSP_RECONNECT_DELAY", "2")),
        reconnect_max_delay=float(os.getenv("RTSP_RECONNECT_MAX_DELAY", "60")),
        mog2_history=int(os.getenv("MOG2_HISTORY", "500")),
        mog2_var_threshold=float(os.getenv("MOG2_VAR_THRESHOLD", "16")),
        mog2_detect_shadows=_parse_bool(os.getenv("MOG2_DETECT_SHADOWS", "true")),
        min_contour_area=int(os.getenv("MIN_CONTOUR_AREA", "5000")),
        mog2_learning_rate=float(os.getenv("MOG2_LEARNING_RATE", "-1")),
        pre_buffer_seconds=int(os.getenv("PRE_BUFFER_SECONDS", "3")),
        post_motion_seconds=int(os.getenv("POST_MOTION_SECONDS", "10")),
        max_clip_seconds=int(os.getenv("MAX_CLIP_SECONDS", "300")),
        video_fps_fallback=int(os.getenv("VIDEO_FPS_FALLBACK", "15")),
        recordings_dir=Path(os.getenv("RECORDINGS_DIR", "recordings")),
        max_storage_mb=int(os.getenv("MAX_STORAGE_MB", "5000")),
        delete_after_upload=_parse_bool(os.getenv("DELETE_AFTER_UPLOAD", "true")),
        upload_retry_attempts=int(os.getenv("UPLOAD_RETRY_ATTEMPTS", "5")),
        upload_retry_base_delay=float(os.getenv("UPLOAD_RETRY_BASE_DELAY", "2")),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        log_dir=Path(os.getenv("LOG_DIR", "logs")),
        log_max_bytes=int(os.getenv("LOG_MAX_BYTES", "10485760")),
        log_backup_count=int(os.getenv("LOG_BACKUP_COUNT", "5")),
    )
