# INTELLIGENT DRIVE AI
## Software Requirements Specification and Lab Report

| Field | Value |
|---|---|
| Document date | 2026-12-11 |
| Code baseline | Git commit `bc2aa48`, branch `main` (phases 0 to 6) |
| Prepared by | _[Name]_ |
| Student ID | _[ID]_ |
| Course / Lab | _[Course code and title]_ |
| Supervisor | _[Name]_ |

> **Advisory only.** This is a research and demonstration platform. It is not a certified safety system (no ISO 26262 or ISO 21448 assessment) and has no interface to steering, throttle or brakes. The buzzer, seat and display are simulated, and the only SOS channel is a mock: **no sound is produced and nobody is contacted.**

### Summary of results

| Item | Result |
|---|---|
| Backend tests | 173 passed (run for this report, 2026-12-11) |
| Dashboard tests | 6 passed (run for this report, 2026-12-11) |
| 15-minute video run: stability | Passed (recorded 2026-12-08) |
| 15-minute video run: warning accuracy | **Failed.** False collision alarms; improved by road-area crop but still not trustworthy |
| 15 FPS target | **Not fully met:** 14.3 and 13.3 FPS mean in the two long runs |
| 256 MB memory target | **Not met at peak:** 414 to 503 MB; the first long run settled near 220 MB |
| Embedded (Jetson) deployment | Files written; **never built or run** |

Status words used in this document: **Met**, **Partly met**, **Not met**, **Not measured**.

### Contents

1. Project Overview, Objectives and Scope
2. System Architecture
3. Functional Requirements
4. Non-Functional Requirements
5. Hardware and Sensor Specifications
6. Testing and Verification Results
7. Appendix: Core Source Code

---

## 1. Project Overview, Objectives and Scope

### 1.1 Overview

Intelligent Drive AI is a modular vehicle safety platform. It watches the road and the driver through two cameras, reads vehicle sensors, warns of collision risk and drowsiness, detects probable crashes, runs a cancellable SOS countdown, records video around incidents, and shows everything on a web dashboard. Hardware is reached only through an abstraction layer, so the same application code runs with simulated, recorded or real sources.

### 1.2 Problem statement

Rear-end collisions, driver fatigue and delayed emergency response are common road risks. The project investigates how far a single edge computer with cameras and low-cost sensors can detect these conditions and inform the driver, without controlling the vehicle.

### 1.3 Objectives

| ID | Objective |
|---|---|
| O-1 | Detect road users with a custom YOLOv11 model in five classes |
| O-2 | Estimate distance and time to collision, and raise staged warnings |
| O-3 | Monitor the driver for eye closure, yawning and head nodding |
| O-4 | Detect probable crashes by combining more than one signal |
| O-5 | Prepare an SOS with position and nearby hospitals and police, cancellable by the driver |
| O-6 | Preserve video before and after serious events |
| O-7 | Present live state on a web dashboard |
| O-8 | Keep hardware replaceable, and keep personal data minimal and local |

### 1.4 Scope

**In scope**

- A Python backend (FastAPI) running detection, warnings, recording and the SOS countdown.
- Simulators for seven sensors and three outputs; live drivers for cameras; video file replay.
- A React and TypeScript dashboard.
- Local SQLite storage.
- Deployment files for NVIDIA Jetson Orin (JetPack 6).

**Out of scope or not built**

- Any control of the vehicle.
- Contacting emergency services: only a mock dispatcher exists.
- Medical profiles and emergency contacts.
- Drivers for real radar, GPS, IMU, OBD-II, microphone, buzzer, display and seat.
- Rain detection, a visual pothole model, lane detection.
- Model training: the YOLOv11 weights were supplied to the project and not modified.
- HTTPS, a native Android app, GPU or TensorRT packaging.

### 1.5 Users

| User | Interaction |
|---|---|
| Driver | Receives warnings; starts or cancels an SOS |
| Developer or tester | Runs simulation scenarios, replays video, inspects the API |
| Reviewer of incidents | Browses event history and plays clips |

### 1.6 Assumptions and constraints

- BIKE is treated as a motorcycle with a rider.
- The road camera is assumed to have a 70 degree horizontal field of view until calibrated.
- The road camera must look at the road with little of the vehicle cabin in view.
- The model licence recorded in the weights is AGPL-3.0; this must be checked before commercial or closed-source use. The training dataset is CC BY 4.0.
- Code is written to be compatible with Python 3.10 (JetPack 6) but has only been run on Python 3.12.

---

## 2. System Architecture

### 2.1 Overview

The backend is one Python process (a modular monolith). Modules exchange data through an in-process publish/subscribe event bus and run on separate threads. Detection, warnings, recording and the SOS countdown do not depend on any dashboard being open.

```mermaid
flowchart LR
  subgraph HAL["Hardware Abstraction Layer (real, simulated, replay)"]
    CAM[Road and driver cameras]
    SEN[Radar, GPS, IMU, OBD-II, microphone]
    OUT[Buzzer, display, seat]
  end
  subgraph APP["FastAPI backend process"]
    VIS[Vision: YOLOv11 and tracker]
    ADAS[ADAS: distance, TTC, hazards]
    DMS[Driver monitoring]
    FUS[Vehicle state estimator]
    SOS[Crash detector and SOS]
    ARB[Alert arbiter]
    BB[Blackbox recorder]
    DB[(SQLite)]
    API[REST and WebSocket]
  end
  CAM --> VIS --> ADAS
  CAM --> DMS
  CAM --> BB
  SEN --> FUS --> ADAS
  FUS --> SOS
  SEN --> SOS
  ADAS --> ARB
  DMS --> ARB
  SOS --> ARB --> OUT
  ADAS --> DB
  SOS --> DB
  BB --> DB
  SOS --> OVP[Overpass map service]
  API <--> WEB[React dashboard]
```

### 2.2 Backend (FastAPI)

| Package (`backend/app/`) | Responsibility |
|---|---|
| `main.py` | Application factory; starts and stops all services in order |
| `core/` | Layered configuration with strict validation, event bus, rotating logs, clocks |
| `hal/` | Sensor and output contracts, drivers, supervised sensor workers |
| `vision/` | Model verification, ONNX and `.pt` detectors, tracker, pipeline |
| `adas/` | Distance, collision, driver monitoring, road impact, visibility |
| `fusion/` | Vehicle state: speed (OBD-II, then GPS), position, acceleration |
| `safety/` | Alert arbiter, crash rule, SOS state machine, nearby services |
| `blackbox/` | Video ring buffer, clip writer, telemetry logger |
| `storage/` | SQLAlchemy models, repositories, Alembic migration |
| `api/` | REST routes, WebSocket stream, access guard, schemas |

**Threads:** one per sensor plus a supervisor; one each for vision, road analysis, driver monitoring, SOS, video capture, clip writing and telemetry. The web server runs on the asyncio loop. Vision always processes the newest frame and skips stale ones.

**Configuration order:** `config/default.yaml`, then `config/profiles/<profile>.yaml`, then environment variables. Unknown keys stop start-up.

**Profiles:** `mac-sim` (default, all simulated), `mac-webcam` (real webcam as driver camera), `jetson-vehicle` (real cameras only).

### 2.3 Hardware Abstraction Layer (HAL)

All drivers implement the contracts in `hal/interfaces.py` and are selected by name in `hal/registry.py`. Each reading is a `Sample` carrying monotonic time, UTC time, source mode (`real`, `simulated`, `replay`), validity and payload.

- A failed sensor is closed and rebuilt with increasing delays (0.5 s to 5 s).
- A driver call stuck for 5 s causes its thread to be replaced, at most three times.
- A profile that is not a simulation refuses to start with a non-real driver.
- A real sensor is never silently replaced by a simulated one.
- No interface can steer, accelerate or brake; OBD-II is read-only.

### 2.4 Simulator

A single scripted world (`ScenarioPlayer`) drives every simulated sensor so that they agree.

| Scenario | Duration | What it produces |
|---|---|---|
| `cruise` | Continuous | 50 km/h, lead vehicle 27 to 33 m |
| `hard_brake` | 12 s | Braking to 20 km/h, gap closing to 8 m |
| `pothole` | 8 s | Vertical jolt of +1.8 g then -0.9 g |
| `drowsy` | 20 s | Eye closure, yawn, head nod |
| `crash` | 30 s | -6 g impact, speed to zero, loud noise |

Scenarios change simulated readings only and are rejected on non-simulation profiles. The drawn road scene is not recognised by the detector; detections need a replayed video or a real camera.

### 2.5 Frontend (React and TypeScript)

Built with React 19, TypeScript, Vite, Tailwind CSS and Leaflet, and served by the backend.

| Component | Function |
|---|---|
| `LivePage` | Camera views, boxes, distance, TTC, risk stage, warnings, driver state, sensors, SOS button, scenario buttons |
| `MapView` | Vehicle, hazards, hospitals and police; street tiles are opt-in |
| `History` | Event list with filter and paging; clip playback |
| `Settings` | Access token |
| `SosOverlay` | Countdown, cancel button, nearby services, "nobody contacted" notice |
| `live.ts` | One WebSocket; reconnects after 2 s; clears all values after 3 s of silence |

### 2.6 Edge deployment

| File | Content |
|---|---|
| `deploy/docker/Dockerfile.jetson` | Two stages: Node 22 builds the dashboard; Python 3.10 runs the backend as an unprivileged user |
| `deploy/docker/compose.yaml` | Read-only file system, all capabilities dropped, token required, port bound to `127.0.0.1` by default, health check in the image |
| `deploy/docker/compose.cameras.yaml` | Passes two camera devices into the container |
| `deploy/systemd/intelligent-drive.service` | Starts the container at boot |

**Status: never built or run.** Package pins have ARM64 Python 3.10 builds and the compose files parse. On a vehicle today only the two cameras have drivers, so there would be **no position, no crash detection, no radar, no OBD-II speed and no audible warning**.

### 2.7 Data storage

SQLite in WAL mode. Tables: `trips`, `events`, `telemetry`, `clips`, `hazards`, `sos_incidents`, `sos_dispatches`, and `vehicle_profile` (reserved, unused).

### 2.8 External interfaces

**REST (`/api/v1`)**

| Method | Path |
|---|---|
| GET | `/health`, `/system/status`, `/sensors`, `/vision`, `/adas` |
| GET, POST | `/hazards`, `/sim/scenario` |
| GET | `/events`, `/events/{id}`, `/sos`, `/sos/{id}`, `/clips`, `/clips/{id}`, `/telemetry` |
| POST | `/sos/manual`, `/sos/{id}/cancel` |

**WebSocket `/ws/v1/live`**

- Envelope: `{"v", "type", "seq", "ts", "data"}`.
- Video message: 4-byte header length, JSON envelope, JPEG.
- Client messages: `subscribe`, `ping`, `sos_cancel`.

**External service:** OpenStreetMap Overpass (HTTPS), which receives the query position. The dashboard can optionally load OpenStreetMap tiles.

---

## 3. Functional Requirements

Thresholds below are the configured starting values. **None has been validated against real driving or crash data.**

### FR-1: Five-class object detection (YOLOv11)

- The system shall detect `BIKE`, `BUS`, `CAR`, `MAN` and `TRUCK` with the supplied YOLOv11s model (9.4 million parameters).
- Input 512×512, stretched as the training images were; runtime confidence 0.314; export-time NMS IoU 0.45, at most 100 detections.
- The system shall verify the model's SHA-256 and class names before use. If verification fails, vision shall report `offline` and raise a warning; no other model is substituted.
- A track shall be reported only after two matched frames, and dropped after 1 s unseen.
- **Status: Partly met.** The pipeline works; pedestrian (`MAN`) detection is weak (see 6.4).

### FR-2: Road-area region of interest (ROI) crop

- The system shall search only the configured rectangle (`camera.roi`, fractions of the frame) and report boxes in whole-frame coordinates.
- An optional filter (`camera.max_box_width`) shall ignore boxes nearly as wide as that area.
- **Defaults:** whole frame, filter off. The filter can hide a real vehicle that fills the view.
- Overrides: `IDAI_ROAD_ROI`, `IDAI_ROAD_MAX_BOX_WIDTH`.
- **Status: Met** as a feature; the best values depend on the camera mounting.

### FR-3: Distance and time to collision (TTC)

- Distance shall be estimated as `Z = f × H / h` (focal length in pixels, typical object height, box height). Heights: BIKE 1.5 m, BUS 3.0 m, CAR 1.5 m, MAN 1.7 m, TRUCK 3.0 m.
- A radar target within 5° of bearing and 0.5 to 2.0 times the camera range shall replace the camera distance.
- Closing speed shall come from a one-dimensional Kalman filter, trusted after 5 samples and at 0.5 m/s or more. `TTC = distance / closing speed`.
- Only objects within 1.8 m either side of the camera axis raise warnings.

| Stage | TTC | Output |
|---|---|---|
| Caution | ≤ 4.0 s | Visual |
| Warning | ≤ 2.5 s | Visual and sound pattern, repeated every 1.0 s; event recorded |
| Critical | ≤ 1.5 s | Visual and sound pattern, repeated every 0.4 s; event recorded |

- A stage shall rise after 3 consecutive assessments and fall after 8, with 0.5 s hysteresis.
- Below 5 km/h the stage shall not exceed caution. At 20 km/h or more, a headway under 1.0 s is reported as following too closely.
- **Status: Partly met.** Logic is tested; distance accuracy has not been measured.

### FR-4: Driver monitoring system (DMS) with MediaPipe

- MediaPipe Face Landmarker shall provide eye aspect ratio (EAR), mouth aspect ratio (MAR) and head pitch.
- A 3 s calibration shall set the driver's open-eye and head-pitch baseline.

| Condition | Level |
|---|---|
| Eyes closed 0.7 s | 1: notice |
| Single yawn (MAR > 0.55 for 1.5 s) | 1: notice |
| No face for 3 s while moving | 1: notice |
| Eyes closed ≥ 15% of the last 60 s (after 20 s observed), or 3 yawns in 5 min | 2: chime |
| Eyes closed 1.2 s, or head nodding more than 15° for 1.0 s | 3: loud alarm |
| Eyes closed 2.5 s, or nodding with eyes closed 1.2 s | 4: alarm and seat vibration |

- Eyes count as closed below 70% of the baseline EAR.
- A missing face shall be reported as `unknown`, never as `alert`.
- **Status: Partly met.** Tested with simulated values; **MediaPipe has not been tested on a real face**, and the head-pitch direction is unconfirmed. This is not a medical judgement.

### FR-5: Crash detection

- An acceleration of 4 g or more (gravity removed) is required, confirmed within a 2 s window by a speed drop of 20 km/h or more, or an audio peak of 0.9 or more.
- 8 g or more is sufficient on its own.
- Severity is `critical` when the impact is severe or all three signals agree, otherwise `warning`.
- An impact that is not confirmed shall be logged as such.
- **Status: Met in simulation.** Needs an IMU, which has no real driver yet.

### FR-6: Hospital and police lookup by GPS position

- On opening an SOS the system shall query Overpass for hospitals and police within 5 km, widening to 20 km if either kind is missing, and return up to 3 of each with coordinates and straight-line distance.
- On failure it shall use a cached result within 5 km, then an optional local list.
- The lookup shall run on its own thread and never delay the countdown or dispatch.
- Only the position is sent. `IDAI_SERVICES=off` sends nothing.
- Listed services are **not contacted**.
- **Status: Partly met.** Tested with substitute responses; **a live Overpass answer has not been verified** (the service returned HTTP 502 during testing).

### FR-7: Event blackbox

- Both cameras shall be buffered in memory and saved from 30 s before to 15 s after an event, at 10 FPS, at most 640 pixels wide.
- Triggers: crash or SOS (clip locked), and critical collision or drowsiness (unlocked, 60 s cooldown).
- Unlocked clips shall be removed oldest first above 2 GB. Locked clips are never deleted automatically.
- Each clip shall store its SHA-256. Non-real sources shall be labelled in the picture.
- Vehicle telemetry shall be logged once a second and kept 7 days.
- **Status: Met on macOS.** H.264 writing on Linux or Jetson is unverified.

### FR-8: Live dashboard

- The dashboard shall show both cameras, boxes matched to their own frame, distance, TTC, risk stage, driver state, sensor health, warnings, map, history and clips.
- It shall show a SIMULATION banner whenever any sensor is not real, and clear all values when the connection is lost.
- **Status: Met** in a browser on the development Mac. The dashboard produces no sound.

### FR-9: SOS countdown, cancel and dispatch

- A crash or manual request shall start a 15 s server-side countdown that can be cancelled.
- A failed send shall be queued and retried (5 s, doubling to 60 s).
- Data from simulated or recorded sources shall never reach a real channel.
- A countdown interrupted by a restart shall be recorded as `interrupted`, not resumed.

```mermaid
stateDiagram-v2
  [*] --> countdown
  countdown --> cancelled
  countdown --> dispatching
  dispatching --> sent
  dispatching --> queued
  queued --> dispatching
  queued --> cancelled
  countdown --> interrupted: restart
  dispatching --> interrupted: restart
  queued --> interrupted: restart
```

- **Status: Met with the mock dispatcher only.**

### FR-10: Road hazard and visibility monitoring

- A vertical jolt of 0.8 g or more above 10 km/h shall be recorded as `road_impact` on the hazard map. Entries within 15 m are merged.
- Image brightness and contrast shall indicate night or possible fog, filtered over several frames.
- Users may report hazards through the API.
- **Status: Partly met.** Potholes and speed breakers cannot be told apart; the fog rule is experimental; rain is not detected.

### 3.11 Traceability

| Requirement | Main source | Main tests |
|---|---|---|
| FR-1 | `vision/detectors.py`, `tracker.py`, `pipeline.py` | `unit/test_vision.py` |
| FR-2 | `vision/pipeline.py`, `core/config.py` | `unit/test_roi.py` |
| FR-3 | `adas/distance.py`, `adas/collision.py` | `unit/test_collision.py` |
| FR-4 | `adas/dms/` | `unit/test_dms.py` |
| FR-5 | `safety/crash.py` | `unit/test_crash.py` |
| FR-6 | `safety/services.py` | `unit/test_services.py` |
| FR-7 | `blackbox/` | `unit/test_blackbox.py` |
| FR-8 | `dashboard/src/`, `api/ws/live.py` | `integration/test_live.py`, `test_dashboard.py`, `lib.test.ts` |
| FR-9 | `safety/sos.py`, `dispatch.py` | `unit/test_sos.py`, `integration/test_sos_flow.py` |
| FR-10 | `adas/hazards/` | `unit/test_hazards_alerts.py` |

---

## 4. Non-Functional Requirements

### 4.1 Performance

| ID | Requirement | Measured | Status |
|---|---|---|---|
| NFR-1 | Detection inference latency under one 15 FPS frame period (66.7 ms) | ONNX, 15 min run: 56 ms median, 84 ms at the 99th percentile; `.pt` about 60 ms | Partly met |
| NFR-2 | Sustained 15 FPS vision | 14.3 FPS mean (first long run); 13.3 mean, 8 minimum (cropped run, test suite running on the same machine for part of it); 14.7 mean, 12 minimum over 3.5 min | **Not fully met** |
| NFR-3 | Memory within 256 MB | Peak 414 MB (settled near 220 MB), 415 MB (cropped run), 503 MB with clip writing | **Not met at peak** |

Notes:

- The NFR-1 limit is a target set for this report: it is one frame period at 15 FPS.
- End-to-end latency from camera to warning has **not been measured**. By design, a collision stage also needs 3 consecutive assessments before it rises.
- The 256 MB figure is the target set for this report. The approved Phase 0 blueprint set a limit of 1.5 GB, which the measurements satisfy.
- All figures were recorded on an Apple M2 with 8 GB RAM. ONNX used about three CPU cores. Nothing has been measured on a Jetson.

### 4.2 Security

| ID | Requirement | Implementation | Status |
|---|---|---|---|
| NFR-4 | Local-only by default | Binds `127.0.0.1`; checks client address, `Host` and `Origin` | Met |
| NFR-5 | Network access requires a token | At least 16 characters, enforced at start-up; constant-time comparison | Met |
| NFR-6 | WebSocket token security | Sent as subprotocol `bearer.<base64url>`, never in the URL, never echoed back | Met |
| NFR-7 | Transport encryption | None: plain HTTP | **Not met**; trusted networks only |
| NFR-8 | Bounded stream resources | At most 8 clients; a client with 256 pending alerts is disconnected | Met |
| NFR-9 | Model integrity | SHA-256 verified before loading | Met |
| NFR-10 | Hardened dashboard and API | Content Security Policy, `nosniff`, path containment for clips, HTTPS-only map queries | Met |

Base64url is an encoding, not encryption: over plain HTTP the token can be read on the network. The dashboard keeps it in browser `localStorage`.

### 4.3 Privacy by design

| ID | Requirement | Implementation |
|---|---|---|
| NFR-11 | No medical records or emergency contacts | None are collected, stored or sent. The reserved `vehicle_profile` table is unused |
| NFR-12 | Minimal outbound data | Only the query position goes to the map service, with a generic `User-Agent` |
| NFR-13 | Audio privacy | Only loudness levels are handled; no audio is kept |
| NFR-14 | Video stays local | Clips are stored under `data/clips/` |
| NFR-15 | No position in the mock-dispatch log | Only the incident ID is logged |

**Residual risks:** driver clips show the driver's face; locked clips remain until deleted by hand; position history is stored unencrypted in the database and the service cache.

### 4.4 Reliability, safety and maintainability

| ID | Requirement | Implementation |
|---|---|---|
| NFR-16 | A faulty module must not stop warnings | Event handler, output and database errors are caught and logged |
| NFR-17 | Sensor loss is visible | Offline notice, event record and automatic restart |
| NFR-18 | Simulated data is always identifiable | `is_simulated` and mode fields, banners and video labels |
| NFR-19 | One warning at a time | Priority arbiter: crash, critical collision, critical drowsiness, then lower levels |
| NFR-20 | Portability | HAL and profiles; macOS verified, Linux and Jetson not verified |
| NFR-21 | Maintainability | Layered packages, strict configuration, automated tests, lint and format checks |

---

## 5. Hardware and Sensor Specifications

### 5.1 Development platform

| Item | Specification |
|---|---|
| Computer | Apple M2, 8 GB RAM, macOS |
| Software | Python 3.12.16, Node 26.8.2 (as recorded in `DEVELOPMENT_STATUS.md`) |
| Main libraries | FastAPI, Uvicorn, ONNX Runtime 1.23.2, OpenCV 4.14, MediaPipe 1.3.0, SQLAlchemy 2.0 |
| Intended target | NVIDIA Jetson Orin, JetPack 6, Python 3.10 (not tested) |

### 5.2 Input sensors (7)

Rates are those configured in the `mac-sim` profile.

| # | Sensor | Rate | Data | Simulated | Live or replay driver |
|---|---|---|---|---|---|
| 1 | Road camera | 15 Hz | BGR frame, 640×360 simulated | Yes | Webcam; video file |
| 2 | Driver camera | 10 Hz | BGR frame, 640×360 simulated | Yes | Webcam; video file |
| 3 | Radar | 10 Hz | Range, azimuth, relative speed | Yes | Not written |
| 4 | GPS | 5 Hz | Latitude, longitude, speed, heading, accuracy | Yes | Not written |
| 5 | IMU | 100 Hz | 3-axis acceleration (g), 3-axis rotation (deg/s) | Yes | Not written |
| 6 | OBD-II (read-only) | 10 Hz | Speed, RPM, throttle | Yes | Not written |
| 7 | Microphone | 20 Hz | RMS and peak level | Yes | Not written |

A Phase 2 live run recorded all seven simulated sensors at their target rates, with the cameras received at 14.2 and 9.8 FPS.

**Freshness limits:** OBD-II 1.0 s, GPS 2.0 s, IMU and microphone 0.5 s, radar 0.5 s. Simulated radar is ignored when the road camera is real or a recording.

### 5.3 Output alert systems (3)

All three are **simulated**: they record or publish what they were asked to do. Outputs are event-driven, so they have no fixed sampling rate; the table gives repeat rates while a condition is active.

| # | Output | Behaviour | Repeat rate |
|---|---|---|---|
| 1 | Buzzer | Plays a named pattern with a priority (logged only) | Critical collision 2.5 Hz (0.4 s); loud wake-up 2 Hz (0.5 s); collision warning, wake-up and crash countdown 1 Hz; chimes and notices once |
| 2 | Display | Publishes alerts to dashboards | On change of the most urgent alert, and for one-off messages |
| 3 | Haptic seat | Vibration level 1.0 for 1.0 s | Level-4 drowsiness 2 Hz; crash countdown 1 Hz |

### 5.4 Processing and stream rates

| Process | Rate |
|---|---|
| WebSocket send loop (includes video) | Up to 15 Hz |
| `collision` and `dms` messages | 10 Hz |
| `vehicle` messages | 5 Hz |
| `sensors` messages | 1 Hz and on change |
| `road` messages and visibility analysis | 1 Hz |
| Blackbox capture | 10 FPS |
| Telemetry logging | 1 Hz |

---

## 6. Testing and Verification Results

### 6.1 Method

1. Unit tests for calculations, state machines and repositories.
2. Integration tests for REST, WebSocket, scenarios and the SOS flow, without contacting real services.
3. Front-end unit tests for message parsing, token encoding and labels.
4. Live runs with simulators and replayed road video.
5. Model accuracy measured on the validation (199 images) and test (98 images) splits.

Reproduce the automated tests:

```bash
make test
```

```bash
make test-dashboard
```

### 6.2 Backend tests: 173 passed

Run on 2026-12-11: `173 passed, 2 warnings in 46.48s`. Both warnings are deprecation notices from third-party packages.

| Test file | Tests | Test file | Tests |
|---|---|---|---|
| `unit/test_vision.py` | 17 | `unit/test_hazards_alerts.py` | 8 |
| `unit/test_collision.py` | 14 | `unit/test_sos.py` | 8 |
| `unit/test_simulators.py` | 14 | `integration/test_scenarios.py` | 7 |
| `integration/test_api.py` | 13 | `unit/test_blackbox.py` | 6 |
| `integration/test_live.py` | 10 | `unit/test_services.py` | 6 |
| `unit/test_crash.py` | 10 | `unit/test_storage.py` | 5 |
| `unit/test_dms.py` | 10 | `integration/test_sos_flow.py` | 3 |
| `unit/test_drivers.py` | 10 | `unit/test_cleanup.py` | 3 |
| `unit/test_config.py` | 9 | `unit/test_event_bus.py` | 3 |
| `unit/test_roi.py` | 9 | `unit/test_manager.py` | 3 |
| `integration/test_dashboard.py` | 2 | `unit/test_entrypoint.py` | 1 |
| `integration/test_vehicle_profile.py` | 1 | `unit/test_episodes.py` | 1 |

### 6.3 Dashboard tests: 6 passed

Run on 2026-12-11 with Vitest (`lib.test.ts`): frame header and JPEG splitting; rejection of a truncated frame; URL-safe token subprotocol; approximate-distance label; nearest in-lane object; listing of non-real sensors.

### 6.4 Model accuracy

AP50 in percent for `best.pt`, from the model card (not re-run for this report).

| Split | Size | mAP50 | mAP50-95 | BIKE | BUS | CAR | MAN | TRUCK |
|---|---|---|---|---|---|---|---|---|
| Validation | 640 | 74.0 | 52.1 | 88.1 | 68.6 | 91.4 | 32.7 | 89.4 |
| Validation | 512 | 73.7 | 49.8 | 86.9 | 62.3 | 90.0 | 43.5 | 86.0 |
| Test | 640 | 81.9 | 55.5 | 83.7 | 72.7 | 93.6 | 75.1 | 84.6 |
| Test | 512 | 81.9 | 56.0 | 81.5 | 74.7 | 93.2 | 72.4 | 87.9 |

- The previously reported mAP50 of 76.4 was not reproduced exactly.
- The ONNX export matched `best.pt` on all 471 detections over 297 images.
- Pedestrian detection must not be relied on; only 28 people are labelled across both splits.

### 6.5 15-minute video stability test

Input: a 15 min 1080p in-cabin road video, replayed in real time through the ONNX detector on 2026-12-08. Ego speed was simulated. These results are taken from `DEVELOPMENT_STATUS.md`; the run was not repeated for this report.

**Run A: whole frame** (before the Phase 5 code; second attempt, after a tail-light bug found about 5 minutes into the first was fixed)

| Measure | Result |
|---|---|
| Duration, frames | 900 s, 12,894 |
| Frame rate | 14.3 FPS mean (target 15) |
| Inference time | 56 ms median, 84 ms 99th percentile |
| Memory | 414 MB peak, settling near 220 MB |
| Camera restarts, logged errors | None |
| **Stability verdict** | **Passed** |
| **Detection and warning verdict** | **Failed** |

In 180 of 181 sampled frames the driver's own cabin was labelled `CAR` or `BUS`, a clearly visible car ahead was missed, and 173 false critical entries occurred. Fog visible in the video was not reported. Camera framing is the likely cause.

**Run B: road-area crop** (`roi` 0.22,0.05,0.68,0.40; `max_box_width` 0.8; Phase 5 active)

| Time in stage | Run A | Run B |
|---|---|---|
| Critical | 287 s | 17 s (13 entries) |
| Warning | 34 s | 3 s |
| Caution | 579 s | 44 s |
| No warning | 0 s | 836 s |

Run B: 13.3 FPS mean, 8 minimum, 415 MB peak, no logged errors, 18 clips (39 MB). Frames at 12 of the 13 critical moments were reviewed: only about two showed a vehicle ahead in the lane. **Warnings are still not trustworthy**, and the crop values were tuned on the same video.

### 6.6 Other verification

| Check | Result |
|---|---|
| Crash scenario with road video | Confirmed on all three signals; countdown, mock send and 45 s clips for both cameras |
| Manual SOS cancel | Worked |
| Simulated drowsiness | Reached level 4 |
| Simulated pothole | Added to the hazard map |
| Fog heuristic | Flagged 91 of 95 foggy images and 9 of 202 others (tuned on the same images, so optimistic) |
| Dashboard in browser | Live video, cancel, playback, phone width, lost connection, token sign-in |

### 6.7 Not verified

Docker image build; anything on a Jetson; Python 3.10 execution; an Android device; access from another machine; a live webcam road scene; MediaPipe on a real face; distance accuracy; crash thresholds against real data; real IMU, GPS or microphone; a live Overpass reply; sound; a long run on the final code with all features and no other load.

### 6.8 Conclusion

The platform integrates detection, warning logic, driver monitoring, crash handling, recording and a dashboard behind a hardware-independent design, and its automated tests pass. Software stability over 15 minutes was demonstrated. It is **not ready to be relied on in a vehicle**: collision warnings gave many false alarms on the test footage, several features have been exercised only in simulation, and the embedded deployment has not been run.

**Recommended next work:**

1. Mount the road camera to look at the road, calibrate its field of view, and record a new test video.
2. Measure distance error against taped distances and label warning events for precision and recall.
3. Test driver monitoring on a real face, with consent.
4. Build and run the container on the Jetson; measure FPS and memory.
5. Write real IMU and GPS drivers and a real buzzer driver.
6. Reduce memory use and re-measure against the 15 FPS and 256 MB targets.
7. Add HTTPS before use on a shared network.

---

## 7. Appendix: Core Source Code

The listings are excerpts copied from the source files at commit `bc2aa48`. Comments beginning `# [Note]` were added for this report; all other lines are as in the repository. Imports and unrelated members are omitted.

### A.1 YOLOv11 ONNX inference (`backend/app/vision/detectors.py`, `pipeline.py`)

```python
def verify_checksum(model: Path) -> None:
    """Compare with manifest.json written at export, so a swapped file is noticed."""
    if not model.is_file():
        raise ModelError(f"Missing model file {model.name}")
    manifest = model.parent / "manifest.json"
    if not manifest.is_file():
        raise ModelError("Missing manifest.json; run: make export-model")
    # [Note] Refuse to load a model file that differs from the manifest.
    expected = json.loads(manifest.read_text(encoding="utf-8"))["sha256"].get(model.name)
    if expected != hashlib.sha256(model.read_bytes()).hexdigest():
        raise ModelError(f"{model.name} does not match manifest.json; run: make export-model")

def prepare(image: np.ndarray, size: int, resize: Resize):
    """Return the square input and the (scale_x, scale_y, pad_x, pad_y) used."""
    height, width = image.shape[:2]
    # [Note] Default: stretch to a square, matching the training data.
    if resize == "stretch":
        square = cv2.resize(image, (size, size), interpolation=cv2.INTER_LINEAR)
        return square, (size / width, size / height, 0, 0)
    scale = min(size / width, size / height)
    new_width, new_height = round(width * scale), round(height * scale)
    pad_x, pad_y = (size - new_width) // 2, (size - new_height) // 2
    square = np.full((size, size, 3), PAD_VALUE, np.uint8)
    square[pad_y : pad_y + new_height, pad_x : pad_x + new_width] = cv2.resize(
        image, (new_width, new_height), interpolation=cv2.INTER_LINEAR
    )
    return square, (new_width / width, new_height / height, pad_x, pad_y)

def to_detections(
    rows: Sequence[Sequence[float]],
    transform: tuple[float, float, float, float],
    frame_shape: tuple[int, ...],
    names: tuple[str, ...],
    min_conf: float,
) -> list[Detection]:
    """Rows are x1, y1, x2, y2, confidence, class in model-input pixels."""
    scale_x, scale_y, pad_x, pad_y = transform
    height, width = frame_shape[:2]
    detections = []
    for x1, y1, x2, y2, conf, class_id in rows:
        index = int(class_id)
        if conf < min_conf or not 0 <= index < len(names):
            continue
        # [Note] Map the box from model-input pixels back to the original frame.
        box = (
            float(np.clip((x1 - pad_x) / scale_x, 0, width)),
            float(np.clip((y1 - pad_y) / scale_y, 0, height)),
            float(np.clip((x2 - pad_x) / scale_x, 0, width)),
            float(np.clip((y2 - pad_y) / scale_y, 0, height)),
        )
        if box[2] > box[0] and box[3] > box[1]:
            detections.append(Detection(index, names[index], float(conf), box))
    return detections

class OnnxDetector:
    # ...
    def detect(self, image: np.ndarray, min_conf: float) -> list[Detection]:
        square, transform = prepare(image, self._size, self._resize)
        # [Note] BGR to RGB, HWC to CHW, add batch axis, scale to 0..1.
        tensor = square[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255.0
        # [Note] Non-maximum suppression is inside the ONNX graph.
        rows = self._session.run(None, {self._input: np.ascontiguousarray(tensor)})[0][0]
        return to_detections(rows, transform, image.shape, self.names, min_conf)
```

```python
class VisionPipeline:
    # ...
    def _detect(self, detector: Detector, image) -> list:
        """Search the road area only, and report boxes in whole-frame pixels."""
        height, width = image.shape[:2]
        left, top, right, bottom = self._roi
        x0, y0 = round(left * width), round(top * height)
        x1, y1 = round(right * width), round(bottom * height)
        # [Note] Road-area ROI: only this crop is searched.
        found = detector.detect(image[y0:y1, x0:x1], min(LOW_CONF, self._conf))
        if self._max_box_width < 1.0:
            widest = self._max_box_width * (x1 - x0)
            found = [d for d in found if d.xyxy[2] - d.xyxy[0] <= widest]
        # [Note] Shift boxes back into whole-frame coordinates.
        if not (x0 or y0):
            return found
        return [
            replace(d, xyxy=(d.xyxy[0] + x0, d.xyxy[1] + y0, d.xyxy[2] + x0, d.xyxy[3] + y0))
            for d in found
        ]
```

### A.2 Distance and TTC / collision stages (`backend/app/adas/distance.py`, `collision.py`)

```python
def focal_length_px(frame_width: int, horizontal_fov_deg: float) -> float:
    return (frame_width / 2) / math.tan(math.radians(horizontal_fov_deg) / 2)

def estimate_distance(
    box: tuple[float, float, float, float],
    object_height_m: float,
    frame_size: tuple[int, int],
    camera: CameraSettings,
) -> DistanceEstimate:
    width, height = frame_size
    x1, y1, x2, y2 = box
    focal = focal_length_px(width, camera.horizontal_fov_deg)
    # [Note] Pinhole model: Z = f * H / h.
    distance = focal * object_height_m / max(y2 - y1, 1.0)
    offset = (x1 + x2) / 2 - width / 2

    # A box cut by the top or bottom of the searched area is shorter than the object,
    # so Z reads too far.
    top, bottom = camera.roi[1] * height, camera.roi[3] * height
    truncated = y1 <= top + EDGE_PX or y2 >= bottom - EDGE_PX
    # Cross-check with where the object meets a flat road.
    below_horizon = y2 - camera.horizon_ratio * height
    disagrees = False
    if below_horizon > 1.0:
        ground = focal * camera.height_m / below_horizon
        disagrees = abs(ground - distance) / distance > DISAGREEMENT
    return DistanceEstimate(
        distance_m=distance,
        lateral_m=offset * distance / focal,
        azimuth_deg=math.degrees(math.atan2(offset, focal)),
        low_confidence=truncated or disagrees,
    )
```

```python
class RangeFilter:
    """Constant-velocity Kalman filter on distance. Velocity is positive when opening."""

    def __init__(self, distance: float, at: float, noise_m: float) -> None:
        self.distance, self.velocity, self.at = distance, 0.0, at
        self.samples = 1
        self._p = [noise_m**2, 0.0, 0.0, 100.0]  # covariance, row by row

    # [Note] Kalman step on distance; velocity gives closing speed.
    def update(self, measured: float, at: float, noise_m: float, accel_noise: float = 3.0):
        dt = at - self.at
        if dt <= 0:
            return
        p00, p01, p10, p11 = self._p
        q = accel_noise**2
        p00 += dt * (p01 + p10) + dt * dt * p11 + q * dt**4 / 4
        p01 += dt * p11 + q * dt**3 / 2
        p10 += dt * p11 + q * dt**3 / 2
        p11 += q * dt * dt
        predicted = self.distance + self.velocity * dt
        residual = measured - predicted
        s = p00 + noise_m**2
        k0, k1 = p00 / s, p10 / s
        self.distance = predicted + k0 * residual
        self.velocity += k1 * residual
        self._p = [(1 - k0) * p00, (1 - k0) * p01, p10 - k1 * p00, p11 - k1 * p01]
        self.at = at
        self.samples += 1

    @property
    def ttc_s(self) -> float | None:
        # [Note] TTC = distance / closing speed, once trustworthy.
        if self.samples < MIN_SAMPLES or -self.velocity < MIN_CLOSING_MPS:
            return None
        return max(self.distance, 0.0) / -self.velocity

class CollisionAssessor:
    # ...
    def _stage_for(self, ttc: float | None) -> int:
        if ttc is None:
            return 0
        limits = (self.config.ttc_caution_s, self.config.ttc_warning_s, self.config.ttc_critical_s)
        stage = 0
        for level, limit in enumerate(limits, start=1):
            # Leaving a stage needs a margin above its limit.
            # [Note] Hysteresis: leaving a stage needs an extra margin.
            if ttc <= limit + (HYSTERESIS_S if self._stage >= level else 0.0):
                stage = level
        return stage

    def _advance(self, wanted: int) -> None:
        """Require several frames in a row before the stage changes."""
        if wanted == self._stage:
            self._count = 0
            return
        rising = wanted > self._stage
        if (wanted > self._stage) != (self._pending > self._stage):
            self._count = 0
        self._pending = wanted
        self._count += 1
        # [Note] Debounce: 3 frames to escalate, 8 to release.
        if self._count >= (ESCALATE_FRAMES if rising else RELEASE_FRAMES):
            self._stage, self._count = wanted, 0
```

### A.3 Driver drowsiness logic (`backend/app/adas/dms/monitor.py`)

```python
# [Note] Thresholds used by the driver monitor.
CALIBRATION_S = 3.0
DEFAULT_EAR = 0.28
EAR_RANGE = (0.2, 0.4)  # a baseline outside this is not believed
CLOSED_FRACTION = 0.7  # of the driver's open-eye baseline
CLOSED_NOTICE_S, CLOSED_ALARM_S, CLOSED_CRITICAL_S = 0.7, 1.2, 2.5
YAWN_MAR, YAWN_S, YAWN_WINDOW_S = 0.55, 1.5, 300.0
NOD_DEG, NOD_S = 15.0, 1.0
PERCLOS_WINDOW_S, PERCLOS_MIN_S, PERCLOS_LIMIT = 60.0, 20.0, 0.15
FACE_LOST_S = 3.0
MAX_STEP_S = 0.5
```

```python
class DriverMonitor:
    # ...
    def update(self, face: FaceObservation | None, now: float) -> DriverStatus:
        step = 0.0 if self._last is None else min(now - self._last, MAX_STEP_S)
        self._last = now
        # [Note] No face is reported as 'unknown', never as 'alert'.
        if face is None:
            self._closed_since = self._yawn_since = self._nod_since = None
            if self._lost_since is None:
                self._lost_since = now
            lost = now - self._lost_since
            level = 1 if lost >= FACE_LOST_S else 0
            return DriverStatus(
                "unknown",
                level,
                "Driver not visible",
                yawns=len(self._yawns),
                calibrated=self._baseline is not None,
            )
        self._lost_since = None
        self._calibrate(face, now)
        base_ear, base_pitch = self._baseline or (DEFAULT_EAR, 0.0)

        # [Note] Closed means below 70% of this driver's open-eye baseline.
        closed = face.ear < base_ear * CLOSED_FRACTION
        self._closed_since = (self._closed_since or now) if closed else None
        closed_s = now - self._closed_since if closed else 0.0

        # [Note] PERCLOS: share of the last 60 s with eyes closed.
        self._eyes.append((now, step, closed))
        while self._eyes and self._eyes[0][0] < now - PERCLOS_WINDOW_S:
            self._eyes.popleft()
        observed = sum(duration for _, duration, _ in self._eyes)
        perclos = None
        if observed >= PERCLOS_MIN_S:
            perclos = sum(d for _, d, shut in self._eyes if shut) / observed

        # [Note] A yawn counts once, after 1.5 s with the mouth open.
        if face.mar > YAWN_MAR:
            self._yawn_since = self._yawn_since or now
            if not self._yawn_counted and now - self._yawn_since >= YAWN_S:
                self._yawns.append(now)
                self._yawn_counted = True
        else:
            self._yawn_since, self._yawn_counted = None, False
        while self._yawns and self._yawns[0] < now - YAWN_WINDOW_S:
            self._yawns.popleft()

        nodding = face.pitch_deg - base_pitch > NOD_DEG
        self._nod_since = (self._nod_since or now) if nodding else None
        nod_s = now - self._nod_since if nodding else 0.0

        findings = [(0, "No signs of drowsiness")]
        if closed_s >= CLOSED_CRITICAL_S or (nod_s >= NOD_S and closed_s >= CLOSED_ALARM_S):
            findings.append((4, "Eyes closed too long"))
        elif closed_s >= CLOSED_ALARM_S:
            findings.append((3, "Eyes closed"))
        elif closed_s >= CLOSED_NOTICE_S:
            findings.append((1, "Long blink"))
        if nod_s >= NOD_S:
            findings.append((3, "Head nodding"))
        if perclos is not None and perclos >= PERCLOS_LIMIT:
            findings.append((2, "Eyes closed often in the last minute"))
        if len(self._yawns) >= 3:
            findings.append((2, "Repeated yawning"))
        elif self._yawns and now - self._yawns[-1] < 10.0:
            findings.append((1, "Yawning"))
        # [Note] The most urgent finding wins.
        level, reason = max(findings)
        return DriverStatus(
            "drowsy" if level >= 2 else "alert",
            level,
            reason,
            ear=round(face.ear, 3),
            mar=round(face.mar, 3),
            pitch_deg=round(face.pitch_deg - base_pitch, 1),
            perclos=None if perclos is None else round(perclos, 3),
            eyes_closed_s=round(closed_s, 1),
            yawns=len(self._yawns),
            calibrated=self._baseline is not None,
        )

    def _calibrate(self, face: FaceObservation, now: float) -> None:
        if self._baseline is not None:
            return
        if self._calibrating_since is None:
            self._calibrating_since = now
        self._ears.append(face.ear)
        self._pitches.append(face.pitch_deg)
        if now - self._calibrating_since >= CALIBRATION_S:
            # [Note] Upper quartile ignores blinks during calibration.
            ear = statistics.quantiles(self._ears, n=4)[2] if len(self._ears) > 3 else DEFAULT_EAR
            ear = min(max(ear, EAR_RANGE[0]), EAR_RANGE[1])
            self._baseline = (ear, statistics.median(self._pitches))
            self._ears.clear()
            self._pitches.clear()
```

### A.4 Crash detection rule (`backend/app/safety/crash.py`)

```python
class CrashDetector:
    # ...
    def add_impact(self, accel_g: float, at: float, simulated: bool) -> None:
        """``accel_g`` is the acceleration without gravity."""
        # [Note] An impact (4 g by default) is mandatory.
        if accel_g < self._config.impact_g:
            return
        if self._impact_at is None:
            self._impact_at, self._peak_g, self._impact_simulated = at, accel_g, simulated
            self._reported = None
        else:
            self._peak_g = max(self._peak_g, accel_g)
            self._impact_simulated |= simulated

    def evaluate(self, now: float) -> Verdict | None:
        """Return a verdict when something changes, otherwise None."""
        if self._impact_at is None:
            return None
        window = self._config.window_s
        evidence = self._evidence(self._impact_at)
        # [Note] Confirm if severe (8 g) or backed by a second signal.
        severe = self._peak_g >= self._config.severe_g
        confirmed = severe or len(evidence.signals) > 1
        severity = "critical" if severe or len(evidence.signals) == 3 else "warning"
        verdict = None
        if confirmed and self._reported is None:
            verdict = Verdict("confirmed", severity, evidence)
            self._reported = severity
        elif confirmed and severity == "critical" and self._reported == "warning":
            verdict = Verdict("upgraded", severity, evidence)
            self._reported = severity
        # [Note] Window closed: log an unconfirmed impact.
        if now - self._impact_at > window:
            if self._reported is None:
                verdict = Verdict("dismissed", severity, evidence)
            self._impact_at = None
        return verdict

    def _evidence(self, impact_at: float) -> Evidence:
        window = self._config.window_s
        before = [(v, s) for t, v, s in self._speed if impact_at - window <= t <= impact_at]
        after = [(v, s) for t, v, s in self._speed if impact_at < t <= impact_at + window]
        audio = [(v, s) for t, v, s in self._audio if abs(t - impact_at) <= window]
        speed_before = max((v for v, _ in before), default=None)
        speed_after = min((v for v, _ in after), default=None)
        loudest = max((v for v, _ in audio), default=None)

        # [Note] Collect the corroborating signals: speed drop and noise.
        signals = ["impact"]
        if (
            speed_before is not None
            and speed_after is not None
            and speed_before - speed_after >= self._config.speed_drop_kmh
        ):
            signals.append("speed_drop")
        if loudest is not None and loudest >= self._config.audio_peak:
            signals.append("audio")
        return Evidence(
            signals=tuple(signals),
            peak_g=round(self._peak_g, 2),
            speed_before_kmh=None if speed_before is None else round(speed_before, 1),
            speed_after_kmh=None if speed_after is None else round(speed_after, 1),
            audio_peak=None if loudest is None else round(loudest, 2),
            is_simulated=self._impact_simulated or any(s for _, s in before + after + audio),
        )
```

### A.5 WebSocket live stream handler (`backend/app/api/ws/live.py`, `api/security.py`)

```python
class _Client:
    def __init__(self, socket: WebSocket) -> None:
        self.socket = socket
        self.topics = DEFAULT_TOPICS
        self.alerts: deque[dict[str, Any]] = deque()  # appended from sensor threads
        self.overflowed = False
        self._seq = 0
        self._send_lock = asyncio.Lock()

    def push_alert(self, alert: dict[str, Any]) -> None:
        # [Note] Alerts are never silently dropped; flag a slow client.
        if len(self.alerts) >= MAX_PENDING_ALERTS:
            self.overflowed = True
        else:
            self.alerts.append(alert)

    def _envelope(self, kind: str, data: Any) -> str:
        self._seq += 1
        return json.dumps({"v": 1, "type": kind, "seq": self._seq, "ts": utc_ms(), "data": data})

    async def send(self, kind: str, data: Any) -> None:
        async with self._send_lock:
            await self.socket.send_text(self._envelope(kind, data))

    async def send_frame(self, data: dict[str, Any], jpeg: bytes) -> None:
        async with self._send_lock:
            # [Note] Binary video message: length, JSON header, JPEG.
            header = self._envelope("frame", data).encode()
            await self.socket.send_bytes(struct.pack(">I", len(header)) + header + jpeg)

async def _send_loop(client: _Client) -> None:
    state = client.socket.app.state
    last_vehicle = last_sensors = 0.0
    sensor_signature = None
    sent_frames: dict[str, int] = {}
    sent_detections = None
    sent_sos = None
    sent_adas = dict.fromkeys(ADAS_PERIOD_S, 0.0)
    while True:
        started = monotonic()
        # [Note] Disconnect a client that cannot keep up with alerts.
        if client.overflowed:
            await client.socket.close(code=1013)
            return
        while client.alerts:
            alert = client.alerts.popleft()
            if "alert" in client.topics:
                await client.send("alert", alert)
        if "sos" in client.topics:
            sos = await asyncio.to_thread(state.sos.view)
            if sos is not None and sos != sent_sos:
                sent_sos = sos
                await client.send("sos", sos)
        if "vehicle" in client.topics and started - last_vehicle >= 0.2:
            last_vehicle = started
            await client.send("vehicle", asdict(state.vehicle.state()))
        if "sensors" in client.topics:
            sensors = sensor_list(state.sensors, state.outputs)
            signature = [(item.name, item.state) for item in sensors.sensors]
            if signature != sensor_signature or started - last_sensors >= 1.0:
                sensor_signature, last_sensors = signature, started
                await client.send("sensors", sensors.model_dump())
        # Read once, so the road frame sent is the one the boxes were found in.
        # [Note] Keeps boxes and picture on the same frame.
        result = state.vision.latest()
        if "frame" in client.topics:
            for camera in CAMERAS:
                sample = state.sensors.latest(camera)
                if sample is None:
                    continue
                frame, mode = sample.payload, sample.mode
                if camera == "road_camera" and "detections" in client.topics and result:
                    frame, mode = result.frame, result.mode
                if frame.frame_id == sent_frames.get(camera):
                    continue
                jpeg = await asyncio.to_thread(_encode_jpeg, frame.image)
                if jpeg is None:
                    continue
                sent_frames[camera] = frame.frame_id
                header = {
                    "camera": camera,
                    "frame_id": frame.frame_id,
                    "width": frame.width,
                    "height": frame.height,
                    "mode": mode,
                }
                await client.send_frame(header, jpeg)
        if "detections" in client.topics and result and result.frame.frame_id != sent_detections:
            sent_detections = result.frame.frame_id
            await client.send("detections", detections_message(result).model_dump())
        due = [
            topic
            for topic, period in ADAS_PERIOD_S.items()
            if topic in client.topics and started - sent_adas[topic] >= period
        ]
        if due:
            snapshot = state.adas.snapshot()
            parts = {
                "collision": asdict(snapshot.collision),
                "dms": {**asdict(snapshot.driver), "source": snapshot.driver_source},
                "road": asdict(snapshot.road),
            }
            for topic in due:
                sent_adas[topic] = started
                await client.send(topic, parts[topic])
        await asyncio.sleep(max(0.0, TICK_S - (monotonic() - started)))

async def _receive_loop(client: _Client) -> None:
    while True:
        message = await client.socket.receive()
        if message["type"] == "websocket.disconnect":
            return
        try:
            request = json.loads(message.get("text") or "")
            kind = request["type"]
            if kind == "ping":
                await client.send("pong", {})
            elif kind == "subscribe":
                topics = frozenset(request["data"]["topics"])
                if not topics <= TOPICS:
                    raise ValueError(f"Unknown topic. Available: {sorted(TOPICS)}")
                client.topics = topics
                await client.send("subscribed", {"topics": sorted(topics)})
            # [Note] The driver can cancel the countdown over the stream.
            elif kind == "sos_cancel":
                incident_id = str(request["data"]["id"])
                try:
                    await asyncio.to_thread(client.socket.app.state.sos.cancel, incident_id)
                except KeyError:
                    await client.send("error", {"message": "SOS incident not found"})
                except TooLate:
                    await client.send("error", {"message": "Too late to cancel this SOS"})
            else:
                await client.send("error", {"message": "Unsupported message type"})
        except (ValueError, KeyError, TypeError) as error:
            await client.send("error", {"message": f"Invalid message: {error}"})

@router.websocket("/ws/v1/live")
async def live(socket: WebSocket) -> None:
    state = socket.app.state
    if len(state.live_clients) >= MAX_CLIENTS:
        await socket.close(code=1013)
        return
    client = _Client(socket)
    state.live_clients.add(client)
    try:
        # Echo only the plain protocol name; the one carrying the token is never sent back.
        # [Note] The token-bearing subprotocol is never echoed.
        offered = socket.scope.get("subprotocols", [])
        await socket.accept(subprotocol=PROTOCOL if PROTOCOL in offered else None)
        # Whichever loop ends first (usually on disconnect) cancels the other.
        async with anyio.create_task_group() as group:

            async def run(loop) -> None:
                try:
                    await loop(client)
                except (WebSocketDisconnect, RuntimeError, OSError):
                    pass  # sending to a client that has just left
                except Exception:
                    log.exception("Live stream failed")
                group.cancel_scope.cancel()

            group.start_soon(run, _send_loop)
            group.start_soon(run, _receive_loop)
    finally:
        state.live_clients.discard(client)
```

```python
class AccessGuard:
    # ...
    def _refusal(self, scope: Scope) -> tuple[int, str] | None:
        headers = Headers(scope=scope)
        # [Note] With a token configured, require it (constant-time compare).
        if self.token:
            if scope["path"] in PUBLIC_PATHS or _is_dashboard_file(scope):
                return None
            scheme, _, supplied = headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer":
                supplied = _socket_token(scope)
            if supplied and secrets.compare_digest(supplied.encode(), self.token.encode()):
                return None
            return 401, "A valid bearer token is required"

        # [Note] Without a token, serve local clients only.
        client = scope.get("client")
        origin = headers.get("origin")
        if (
            client
            and _is_loopback_ip(client[0])
            and _host_name(headers.get("host", "")) in LOOPBACK_HOSTS
            and (origin is None or _origin_name(origin) in LOOPBACK_HOSTS)
        ):
            return None
        return 403, "Only local access is allowed unless an API token is configured"

def _socket_token(scope: Scope) -> str:
    if scope["type"] != "websocket":
        return ""
    for protocol in scope.get("subprotocols", []):
        if protocol.startswith(SOCKET_TOKEN_PREFIX):
            encoded = protocol[len(SOCKET_TOKEN_PREFIX) :]
            try:
                return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
            except (binascii.Error, ValueError):
                return ""
    return ""
```

---

### References

- `README.md`, `DEVELOPMENT_STATUS.md`, `CHANGELOG.md`
- `docs/PHASE_0_ARCHITECTURE.md`
- `models/vehicle_detection/MODEL_CARD.md`
- `deploy/README.md`
