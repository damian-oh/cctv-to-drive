"""Uploader - Google Drive upload thread with retry and exponential backoff."""

import logging
import queue
import time
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from cctv.storage import StorageManager

logger = logging.getLogger(__name__)


class Uploader:
    def __init__(
        self,
        upload_queue: queue.Queue[Path | None],
        credentials_file: str,
        drive_folder_id: str,
        storage_manager: StorageManager,
        retry_attempts: int = 5,
        retry_base_delay: float = 2.0,
        delete_after_upload: bool = True,
    ) -> None:
        self.upload_queue = upload_queue
        self.credentials_file = credentials_file
        self.drive_folder_id = drive_folder_id
        self.storage_manager = storage_manager
        self.retry_attempts = retry_attempts
        self.retry_base_delay = retry_base_delay
        self.delete_after_upload = delete_after_upload

        self._service = None

    def _authenticate(self) -> None:
        """Authenticate with Google Drive using service account credentials."""
        # The drive.file scope limits this service account to files created by
        # this application rather than granting unrestricted Drive access.
        scopes = ["https://www.googleapis.com/auth/drive.file"]
        creds = service_account.Credentials.from_service_account_file(
            self.credentials_file, scopes=scopes,
        )
        self._service = build("drive", "v3", credentials=creds)
        logger.info("Google Drive authenticated successfully")

    def _upload_file(self, filepath: Path) -> bool:
        """Upload a single file to Google Drive with retry."""
        if self._service is None:
            # Authentication is lazy so a transient startup failure does not
            # prevent the worker from retrying when the first clip arrives.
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
                    # Client errors generally will not succeed on retry (for
                    # example, invalid credentials or an inaccessible folder).
                    logger.error(
                        "Upload failed (HTTP %d) for %s: %s - skipping",
                        e.resp.status, filepath.name, e,
                    )
                    return False

                logger.warning(
                    "Upload attempt %d/%d failed for %s: %s - retrying in %.1fs",
                    attempt, self.retry_attempts, filepath.name, e, delay,
                )

            except Exception as e:
                logger.warning(
                    "Upload attempt %d/%d failed for %s: %s - retrying in %.1fs",
                    attempt, self.retry_attempts, filepath.name, e, delay,
                )

            if attempt < self.retry_attempts:
                # Exponential backoff reduces pressure on Drive during a
                # temporary outage while preserving a bounded attempt count.
                time.sleep(delay)
                delay *= 2

        logger.error(
            "Upload permanently failed for %s after %d attempts",
            filepath.name, self.retry_attempts,
        )
        return False

    def run(self) -> None:
        """Consume queued uploads until a sentinel is received."""
        logger.info("Uploader thread started")

        try:
            self._authenticate()
        except Exception as e:
            logger.error("Google Drive authentication failed: %s", e)
            logger.error("Uploader will retry auth on first upload")

        while True:
            filepath = self.upload_queue.get()

            try:
                if filepath is None:
                    # The sentinel is inserted only after camera threads have
                    # finished, so all earlier queue items are processed first.
                    break

                if not filepath.exists():
                    logger.warning("File not found, skipping upload: %s", filepath)
                    continue

                success = self._upload_file(filepath)

                if success and self.delete_after_upload:
                    try:
                        filepath.unlink()
                        logger.info("Deleted local file after upload: %s", filepath.name)
                    except OSError as e:
                        logger.warning("Failed to delete %s: %s", filepath.name, e)
            finally:
                if filepath is not None:
                    # Cleanup may delete this file only after upload processing
                    # (successful or failed) has fully finished.
                    self.storage_manager.mark_complete(filepath)
                self.upload_queue.task_done()

        logger.info("Uploader thread stopped")
