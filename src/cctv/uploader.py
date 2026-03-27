"""Uploader — Google Drive upload thread with retry and exponential backoff."""

import logging
import os
import queue
import threading
import time
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)


class Uploader:
    def __init__(
        self,
        upload_queue: queue.Queue,
        credentials_file: str,
        drive_folder_id: str,
        shutdown_event: threading.Event,
        retry_attempts: int = 5,
        retry_base_delay: float = 2.0,
        delete_after_upload: bool = True,
    ) -> None:
        self.upload_queue = upload_queue
        self.credentials_file = credentials_file
        self.drive_folder_id = drive_folder_id
        self.shutdown_event = shutdown_event
        self.retry_attempts = retry_attempts
        self.retry_base_delay = retry_base_delay
        self.delete_after_upload = delete_after_upload

        self._service = None

    def _authenticate(self) -> None:
        """Authenticate with Google Drive using service account credentials."""
        scopes = ["https://www.googleapis.com/auth/drive.file"]
        creds = service_account.Credentials.from_service_account_file(
            self.credentials_file, scopes=scopes,
        )
        self._service = build("drive", "v3", credentials=creds)
        logger.info("Google Drive authenticated successfully")

    def _upload_file(self, filepath: Path) -> bool:
        """Upload a single file to Google Drive with retry.

        Returns True on success, False on permanent failure.
        """
        if self._service is None:
            self._authenticate()

        file_metadata = {
            "name": filepath.name,
            "parents": [self.drive_folder_id],
        }
        media = MediaFileUpload(str(filepath), mimetype="video/mp4", resumable=True)

        delay = self.retry_base_delay
        for attempt in range(1, self.retry_attempts + 1):
            try:
                result = self._service.files().create(
                    body=file_metadata, media_body=media, fields="id",
                ).execute()
                logger.info(
                    "Uploaded %s (Drive ID: %s)", filepath.name, result.get("id"),
                )
                return True

            except HttpError as e:
                if 400 <= e.resp.status < 500:
                    # Client error — don't retry
                    logger.error(
                        "Upload failed (HTTP %d) for %s: %s — skipping",
                        e.resp.status, filepath.name, e,
                    )
                    return False

                logger.warning(
                    "Upload attempt %d/%d failed for %s: %s — retrying in %.1fs",
                    attempt, self.retry_attempts, filepath.name, e, delay,
                )

            except Exception as e:
                logger.warning(
                    "Upload attempt %d/%d failed for %s: %s — retrying in %.1fs",
                    attempt, self.retry_attempts, filepath.name, e, delay,
                )

            if attempt < self.retry_attempts:
                time.sleep(delay)
                delay *= 2

        logger.error(
            "Upload permanently failed for %s after %d attempts",
            filepath.name, self.retry_attempts,
        )
        return False

    def run(self) -> None:
        """Main loop — consume from upload queue until shutdown."""
        logger.info("Uploader thread started")

        try:
            self._authenticate()
        except Exception as e:
            logger.error("Google Drive authentication failed: %s", e)
            logger.error("Uploader will retry auth on first upload")

        while not self.shutdown_event.is_set():
            try:
                filepath = self.upload_queue.get(timeout=1.0)
            except queue.Empty:
                continue

            filepath = Path(filepath)
            if not filepath.exists():
                logger.warning("File not found, skipping upload: %s", filepath)
                self.upload_queue.task_done()
                continue

            success = self._upload_file(filepath)

            if success and self.delete_after_upload:
                try:
                    filepath.unlink()
                    logger.info("Deleted local file after upload: %s", filepath.name)
                except OSError as e:
                    logger.warning("Failed to delete %s: %s", filepath.name, e)

            self.upload_queue.task_done()

        # Drain remaining items on shutdown
        while not self.upload_queue.empty():
            try:
                filepath = self.upload_queue.get_nowait()
            except queue.Empty:
                break

            filepath = Path(filepath)
            if filepath.exists():
                self._upload_file(filepath)
                if self.delete_after_upload:
                    try:
                        filepath.unlink()
                    except OSError:
                        pass
            self.upload_queue.task_done()

        logger.info("Uploader thread stopped")
