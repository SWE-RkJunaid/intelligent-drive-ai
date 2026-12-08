# Development Status

| Phase | Title | Status |
|-------|-------|--------|
| 0 | Architecture and blueprint | Approved 2026-12-07, with its default decisions |
| 1 | Foundation and FastAPI backend | Approved 2026-12-07 |
| 2 | HAL and simulators | Approved 2026-12-07 |
| 3 | YOLOv11 integration | Approved 2026-12-08 |
| 4 | ADAS intelligence | Approved 2026-12-08 |
| 5 | Crash, SOS, blackbox | Approved 2026-12-08 |
| 6 | Dashboard and Jetson deployment | Dashboard built and tested; Jetson files never built or run. Awaiting approval |

## Development machine (checked 2026-12-07)

Apple M2, 8 GB RAM, 62 GiB free disk. Python 3.12.16 (system `python3` is 3.9.6), Node 26.8.2, npm 11.19.1, Git 2.54.0, Docker 29.9.3, FFmpeg 9.0.2.

## Storage and Cleanup Report — Phase 0

- Created: four Markdown files.
- Installed packages: none. Downloaded models: none.
- Temporary files, caches or build output: none created, nothing deleted.

## Phase 1 results (2026-12-07)

**Built:** layered configuration, rotating logs, event bus, eight-table SQLite schema with an Alembic migration, trip and event repositories, four REST endpoints, access guard, cleanup script, local git repository (nothing committed yet).

**Verified:** 33 tests pass; lint and format checks pass; the server was started, queried and stopped cleanly. Peak memory was about 86 MB.

**Not verified:** Python 3.10 (only 3.12 is installed; lint targets 3.10 syntax), Linux/Jetson, long-running behaviour.

**Moved to later phases:** worker supervisor and `/ws/v1/live` (Phase 2); the other REST endpoints (with the features that feed them); `jetson-vehicle` profile (Phase 6).

**Known items:** the test client warns that `httpx` is deprecated in favour of `httpx2`; transitive dependencies are not locked.

## Storage and Cleanup Report — Phase 1

- Installed into `.venv`: 91 MB (runtime and test packages; no PyTorch, no models).
- Source, config and docs: under 200 KB.
- Removed: `.pytest_cache`, `.ruff_cache`, and temporary live-run data kept outside the project.
- Kept: `.venv`.
- Dependencies: every direct entry in the requirements files is used.

## Phase 2 results (2026-12-07)

**Built:** sensor interfaces; simulators for two cameras, radar, GPS, IMU, OBD-II and microphone; simulated buzzer, display and seat; webcam and video-file camera drivers; five scenarios; one thread per sensor with a supervisor; vehicle state with OBD-II to GPS speed fallback; sensor and scenario endpoints; `/ws/v1/live`.

**Also changed:** default port 8010, with a clear message when the port is busy.

**Fixed from Phase 1:** FastAPI, SQLAlchemy and Uvicorn pins required Python 3.11 or newer; they now resolve for Python 3.10 on ARM Linux.

**Verified:** 69 tests, repeated seven times; lint and format; `make run` on 8010. Live run: all seven simulated sensors at their target rates, cameras received at 14.2 and 9.8 fps, about 235 KiB/s with video, 125 MB peak memory, about 14% of one CPU core.

**Not verified:** a real webcam (tested with a stand-in only); actually running on Python 3.10 or Jetson (package resolution only); long-running behaviour; simulated cameras against the detector.

**Deferred:** hardware drivers other than the camera; telemetry recording (Phase 5); radar and camera distance fusion (Phase 4).

**Known items:** browsers cannot send an `Authorization` header on a WebSocket, so network access to the live stream needs another token method (Phase 6). On Jetson, OpenCV with GStreamer must come from the system, not from pip. Two deprecation warnings from third-party packages appear in tests.

## Storage and Cleanup Report — Phase 2

- Added packages: NumPy, OpenCV (headless), websockets. `.venv` grew from 91 MB to 243 MB.
- Removed: lint and test caches, temporary live-run data, and three pytest temporary folders (about 7.5 MB). Pytest no longer keeps them.
- Kept: `.venv`, and `data/` (your database and logs).
- Dependencies: every direct entry in the requirements files is used.

## Phase 3 results (2026-12-07)

**Built:** file verification and ONNX export; ONNX and `.pt` detectors; ByteTrack-style tracker; vision pipeline that skips stale frames; offline warning; `/api/v1/vision` and the `detections` stream; `IDAI_ROAD_VIDEO`.

**Model:** accuracy tables and limits are in `models/vehicle_detection/MODEL_CARD.md`. `best.onnx` matched `best.pt` on 297 images. The reported 76.4 mAP50 was not reproduced (valid 74.0, test 81.9). Confirmed 2026-12-08: keep this `best.pt`.

**Verified:** 87 tests; lint and format; live runs of both backends on a video made from test images. ONNX: 15 fps (camera rate), about 55 ms per frame, 342 MB peak memory, about 3 CPU cores. `.pt`: about 60 ms, 520 MB.

**Not verified:** real road video or camera; effect of stretching 16:9 frames; Python 3.10 execution; Jetson, TensorRT and CUDA; long-running behaviour.

**Differs from the blueprint:** CoreML is not offered (with NMS in the graph it fails on frames with no detections); PyTorch lives in a separate `.venv-model`; the tracker uses an alpha-beta filter rather than a Kalman filter.

## Storage and Cleanup Report — Phase 3

- Added: `onnxruntime` to `.venv`; new `.venv-model` (about 1.2 GB); model files (about 55 MB).
- Removed: temporary copy of the validation and test images, test video, live-run data, empty `runs/` folders, Ultralytics settings, caches.
- Kept: `best.pt` (unchanged, read-only), `data.yaml`, `best.onnx`, your files in `~/Downloads`.
- `.venv-model` can be deleted if you will not export or use `.pt`; `make setup-model` recreates it.

## Phase 4 results (2026-12-08)

**Built:** camera distance with radar fusion; time-to-collision stages with hysteresis and tailgating; driver monitoring (MediaPipe and a simulated source); road-impact detection and hazard map; fog, night and tail-light heuristics; alert arbiter; `/api/v1/adas`, `/api/v1/hazards`, three stream topics; `make watch`.

**Verified:** 125 tests, repeated three times; lint and format; live scenarios: hard braking gave caution, warning, critical; the pothole was mapped; the drowsy driver reached level 4; recorded video gave camera distances and a fog hazard. Peak memory 337 MB. Fog rule on your valid and test images: 91 of 95 `foggy_` images, 9 of 202 others (tuned on the same images, so optimistic).

**Not verified:** MediaPipe on a real face, including the direction of head pitch; distance accuracy; collision warnings on real driving; thresholds in general; sound; Jetson.

**Assumed:** BIKE is a motorcycle with a rider; 70 degree camera lens.

**Not built:** visual pothole model (interface only), rain detection, real buzzer or seat drivers.

**Observed:** a sudden jump in simulated distance when scenarios change can raise a brief visual caution.

**Changed:** `opencv-python-headless` replaced by `opencv-contrib-python`, which MediaPipe requires. On Linux it needs the system OpenGL library (Phase 6).

## Storage and Cleanup Report — Phase 4

- Added: MediaPipe and its dependencies (`.venv` grew from 393 MB to about 600 MB); face model (3.8 MB, downloaded with your approval).
- Removed: temporary test video, live-run databases and logs, probe scripts, caches.
- Kept: `.venv`, `.venv-model` (1.2 GB), all model files.

## Road video test (2026-12-08)

Your 15 min 1080p in-cabin video, played in real time through the ONNX detector. Run before the Phase 5 code was added.

**Stability: passed** on the second run. 900 s, 12,894 frames, 14.3 fps mean of 15, inference 56 ms median and 84 ms at the 99th percentile, peak memory 414 MB settling near 220 MB, no camera restarts or logged errors. The first run found the tail-light bug after about 5 minutes (fixed).

**Detection and warnings: failed on this footage.** In 180 of 181 sampled frames a box over 60% of the frame height covered your own cabin, labelled CAR or BUS; a clearly visible car ahead was missed. The stage was `critical` for 287 s and `caution` for 579 s, with 173 critical entries: false alarms. The same car is found at 0.86-0.92 when the input is cropped to the road, so framing is the likely cause. Fog visible in the video was also not reported. No region-of-interest crop exists yet.

**Not measured:** accuracy against labels; distance accuracy. Ego speed was simulated, not taken from the video.

## Phase 5 results (2026-12-08)

**Built:** crash rule; SOS countdown, cancel, retry and mock dispatch; interlock that keeps simulated data off any real channel; Overpass lookup with cache and optional local list; blackbox for both cameras; 1 Hz telemetry; REST and live-stream additions.

**Left out at your request:** medical profile, emergency contacts, `/profile`, any new package. The `vehicle_profile` table and `payload_enc` column stay unused.

**Verified:** 161 tests, three times; lint and format. Live run with the road video: crash confirmed on all three signals, 15 s countdown, mock send, 45 s H.264 clips for both cameras, manual SOS cancelled. About 3.5 min: 14.7 fps mean, 12 minimum, peak memory 503 MB.

**Not verified:** a live Overpass answer (the service returned 502, including its status page); crash thresholds against real data; real IMU, microphone or GPS; clip writing on Linux or Jetson, where H.264 may be unavailable and the fallback format may not play in a browser; a long run with Phase 5 active.

## Storage and Cleanup Report — Phase 5

- Added packages: none. Downloads: none.
- Removed: test databases, clips, logs, extracted frames and test scripts, caches.
- Kept: `.venv`, `.venv-model`, all model files, your video in `~/Downloads`.
- Runtime data grows in `data/`: clips are capped at 2 GB, plus locked crash clips.

## Road-area crop test (2026-12-08)

Same video, `roi` 0.22,0.05,0.68,0.40 and `max_box_width` 0.8, Phase 5 active, 15 min.

| | Whole frame | Cropped and filtered |
|---|---|---|
| critical | 287 s | 17 s (13 entries) |
| warning | 34 s | 3 s |
| caution | 579 s | 44 s |
| no warning | 0 s | 836 s |

**Still not trustworthy.** Frames at 12 of the 13 critical moments were reviewed: about half show an empty foggy road, others oncoming or distant cars, and only about two a vehicle ahead in the lane. The crop values were chosen on this same video. Cars are sometimes labelled BUS.

**Long run:** 13.3 fps mean, 8 minimum (the test suite ran on the same machine during part of it), peak memory 415 MB, no logged errors, 18 clips (39 MB).

## Phase 6 results (2026-12-08)

**Built:** dashboard (Live, Map, History, Settings, SOS panel); served by the backend with security headers; token as a WebSocket subprotocol; Jetson profile, Dockerfile, compose files, systemd unit; road-area crop.

**Verified:** 173 backend and 6 dashboard tests; type check and build. In the browser on this Mac: live video with boxes, crash and cancel, clip playback, map without tiles, phone width, lost connection, token sign-in. Compose files parse. Every Python pin has an ARM64 Python 3.10 build.

**Not verified:** Docker image build; anything on a Jetson; Android device; access from another machine; street-map tiles; SOS panel with real lookup results (the map service did not answer).

**Not built:** hardware drivers other than cameras, GPU or TensorRT packaging, dashboard sound, HTTPS, an Android app.

## Storage and Cleanup Report — Phase 6

- Downloaded with your approval: npm packages, 87 MB in `dashboard/node_modules`. No Docker images, no new Python packages.
- Removed: dashboard build output, test databases, clips, logs, extracted frames, test scripts, caches.
- Kept: `.venv`, `.venv-model`, `dashboard/node_modules`, model files, your video.
