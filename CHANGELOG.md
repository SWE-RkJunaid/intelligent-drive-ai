# Changelog

## [Unreleased]

### Added — Phase 6 (2026-12-08)
- Web dashboard (React, TypeScript, Vite, Tailwind, Leaflet), served by the backend.
- Token on the live stream as a WebSocket subprotocol; security headers on the dashboard.
- Jetson profile, ARM64 Dockerfile, compose files, systemd unit.
- Road-area crop (`camera.roi`) and optional wide-box filter (`camera.max_box_width`).

### Fixed
- A mock SOS on real data would have been shown as sent; the stream now says whether anyone is contacted.

### Added — Phase 5 (2026-12-08)
- Crash detection, SOS countdown with cancel, mock dispatcher.
- Nearest hospitals and police with coordinates, cached and offline fallback.
- Blackbox clips around events, telemetry, SOS, clip and telemetry endpoints.

### Fixed
- Video replay now plays at the video's own speed (a 30 fps video ran at half speed).
- A night frame with tail-lights broke the live stream.
- A repeated collision escalation was not recorded while the stage stayed at caution.

### Added — Phase 4 (2026-12-08)
- Distance estimate, radar fusion and staged collision warnings.
- Driver monitoring, road-impact hazards, fog and night heuristics.
- Alert arbiter, ADAS and hazard endpoints, `make watch`.

### Changed
- OpenCV package is now `opencv-contrib-python` (required by MediaPipe).

### Added — Phase 3 (2026-12-07)
- Your YOLOv11 model verified and exported to `best.onnx`; model card and checksums.
- ONNX and `.pt` detection, object tracking, vision endpoint and detection stream.
- Road video replay, export and comparison scripts.

### Added — Phase 2 (2026-12-07)
- Hardware abstraction layer, sensor simulators, scenario player, webcam and video-file drivers.
- Supervised sensor workers, offline notices, vehicle state estimate.
- Sensor and scenario endpoints; live WebSocket stream.
- `make camera-check`, `mac-webcam` profile.

### Changed
- Default port is 8010; start-up reports a busy port before doing anything.
- Dependency pins support Python 3.10.

### Security
- Requests and WebSockets from non-local web pages are refused.

### Added — Phase 1 (2026-12-07)
- FastAPI backend with health, system status and event history endpoints.
- Layered YAML and environment configuration with strict validation.
- SQLite schema and initial migration; trip and event repositories.
- Local-only access by default; bearer token required for network access.
- In-process event bus, rotating logs, safe cleanup script, Makefile, tests.

### Added — Phase 0 (2026-12-07)
- Technical blueprint: architecture, folder structure, HAL and fusion, model integration, database and API contract, dashboard wireframe, testing and cleanup strategy.
- README and development status.
