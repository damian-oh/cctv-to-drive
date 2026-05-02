# Tapo CCTV - Continuous Recording System

A Python-based CCTV system that monitors Tapo C500 camera streams via RTSP, records continuous segmented video clips, and automatically uploads them to Google Drive.

## Features

- **Continuous recording** - records every camera stream to segmented MP4 clips
- **Timed clip splitting** - uses `MAX_CLIP_SECONDS` to keep uploaded files bounded
- **Multi-camera support** - run multiple cameras simultaneously, each in its own thread
- **Google Drive upload** - automatic upload with retry and exponential backoff
- **Storage management** - auto-deletes oldest recordings when disk usage exceeds the configured limit
- **Graceful shutdown** - Ctrl+C finishes the current clip, queues it for upload, and waits for queued uploads before exiting
- **Cross-platform** - works on macOS, Linux, and Windows

## Architecture

```text
main.py (entry point)
`-- src/cctv/
    |-- config.py         - .env loader and validation
    |-- logger_setup.py   - console + rotating file logging
    |-- camera.py         - RTSP stream with auto-reconnect
    |-- motion.py         - legacy MOG2 motion detector
    |-- recorder.py       - OpenCV VideoWriter wrapper
    |-- uploader.py       - Google Drive upload thread
    `-- storage.py        - disk usage monitor and cleanup
```

**Data flow (per camera):**

```text
RTSP Stream -> CameraStream.read_frame()
  -> Recorder writes every frame
    -> MAX_CLIP_SECONDS reached, reconnect, or shutdown
    -> Clip saved -> StorageManager cleanup -> upload queue
    -> Uploader thread uploads to Google Drive
```

## Prerequisites

- Python 3.10+
- Tapo C500 camera (or any camera with RTSP support)
- Google Cloud project with Drive API enabled and a service account

## Setup

### 1. Camera

1. Open the Tapo App -> Camera Settings -> Advanced Settings -> Camera Account
2. Create a local username and password
3. Note the camera's IP address and ideally reserve it in your router

### 2. Google Drive

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create a project and enable the **Google Drive API**
3. Create a **Service Account** and download the JSON key file
4. Rename the key to `credentials.json` and place it in the project root
5. In Google Drive, create a folder such as "Tapo Recordings" and share it with the service account email as Editor
6. Copy the folder ID from the URL, which is the string after `/folders/`

### 3. Install and Configure

```bash
git clone <your-repo-url>
cd cctv
pip install -r requirements.txt
```

Copy `.env.example` to `.env`, then edit `.env` with your credentials and camera details.

### 4. Run

```bash
python main.py
```

Press `Ctrl+C` to stop gracefully.

## Configuration

All settings are in `.env`. Copy `.env.example` to get started.

| Variable | Default | Description |
|----------|---------|-------------|
| `GOOGLE_CREDENTIALS_FILE` | `credentials.json` | Path to service account key |
| `GOOGLE_DRIVE_FOLDER_ID` | - | Google Drive folder ID (required) |
| `CAMERAS` | - | Camera list: `name,ip,user,pass` separated by `;` |
| `RTSP_PORT` | `554` | RTSP port |
| `RTSP_PATH` | `stream1` | RTSP stream path (`stream1` = HD, `stream2` = SD) |
| `RTSP_RECONNECT_DELAY` | `2` | Initial reconnect delay (seconds) |
| `RTSP_RECONNECT_MAX_DELAY` | `60` | Max reconnect delay cap (seconds) |
| `MOG2_HISTORY` | `500` | Legacy motion setting, currently unused |
| `MOG2_VAR_THRESHOLD` | `16` | Legacy motion setting, currently unused |
| `MOG2_DETECT_SHADOWS` | `true` | Legacy motion setting, currently unused |
| `MIN_CONTOUR_AREA` | `5000` | Legacy motion setting, currently unused |
| `MOG2_LEARNING_RATE` | `-1` | Legacy motion setting, currently unused |
| `PRE_BUFFER_SECONDS` | `3` | Legacy motion setting, currently unused |
| `POST_MOTION_SECONDS` | `10` | Legacy motion setting, currently unused |
| `MAX_CLIP_SECONDS` | `300` | Continuous recording segment length before forced split |
| `VIDEO_FPS_FALLBACK` | `15` | FPS fallback if camera reports 0 |
| `RECORDINGS_DIR` | `recordings` | Local recording directory |
| `MAX_STORAGE_MB` | `5000` | Max local storage before oldest files are deleted |
| `DELETE_AFTER_UPLOAD` | `true` | Delete local file after successful upload |
| `UPLOAD_RETRY_ATTEMPTS` | `5` | Number of upload retry attempts |
| `UPLOAD_RETRY_BASE_DELAY` | `2` | Base delay for upload retry backoff (seconds) |
| `LOG_LEVEL` | `INFO` | Logging level (DEBUG, INFO, WARNING, ERROR) |
| `LOG_DIR` | `logs` | Log file directory |
| `LOG_MAX_BYTES` | `10485760` | Maximum log file size before rotation |
| `LOG_BACKUP_COUNT` | `5` | Number of rotated log files to keep |

## Multi-Camera Example

```ini
CAMERAS=front_door,192.168.1.50,admin,pass123;backyard,192.168.1.51,admin,pass456
```

Each camera runs in its own thread with independent continuous recording. All cameras share a single upload thread to avoid Google API rate limits.
