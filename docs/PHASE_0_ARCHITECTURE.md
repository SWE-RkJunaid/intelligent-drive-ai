# INTELLIGENT DRIVE AI — Phase 0 Technical Blueprint

Status: **approved 2026-12-07** with the defaults in section 8. Progress is tracked in `DEVELOPMENT_STATUS.md`. All thresholds below are starting values to tune, not validated figures.

> **Advisory only.** This is a research and demonstration platform, not a certified ADAS (no ISO 26262 / ISO 21448 assessment). It has no interface to steering, throttle or brakes.

## 0. Constraints that shape the design

| # | Finding | Design response |
|---|---------|-----------------|
| 1 | Five-class mAP50 of 76.4% with CAR 91.5, TRUCK 90.9 and BIKE 87.1 implies **BUS and MAN average about 56%**. | Pedestrian warnings may miss people. Phase 3 reports per-class results, Phase 4 allows per-class thresholds, and the UI makes no "all clear" claim. |
| 2 | Android cannot reasonably host this Python backend. | v1: Android is a **dashboard client** (PWA) connected to the Mac or Jetson. On-device Android inference would be a separate native port. |
| 3 | Docker on macOS has no access to the webcam or Apple GPU. | Run natively on the Mac. Docker is for Jetson/Linux. |
| 4 | JetPack 6 ships Python 3.10; this Mac has 3.12.16 (system `python3` is 3.9.6). | Develop in a 3.12 venv, keep code **3.10-compatible**, and test on 3.10 before Phase 6. The original Jetson Nano is not a target. |
| 5 | `best.pt` has no pothole, lane or face classes. | Those need separate optional modules and, for some, third-party model files that need your approval. |
| 6 | One MacBook has one webcam. | The webcam serves the driver camera or the road camera; the other plays a video file or a synthetic source. |

## 1. System architecture and data flow

One Python process (modular monolith). Modules talk through a typed in-process event bus, never through each other's internals.

```mermaid
flowchart LR
  subgraph HAL["HAL (real | simulated | replay)"]
    RC[Road camera]
    DC[Driver camera]
    RL[Radar / LiDAR]
    GPS[GPS]
    IMU[IMU]
    OBD[OBD-II read-only]
    MIC[Cabin mic]
  end
  subgraph CORE["Edge process"]
    VIS[Vision: YOLOv11 + tracker]
    HZ[Hazard pipeline]
    DMS[Driver monitoring]
    FUS[Sensor fusion + vehicle state]
    COL[Distance / TTC]
    CR[Crash detector]
    SOS[SOS state machine]
    ALR[Alert arbiter]
    BB[Blackbox ring buffer]
    DB[(SQLite)]
    API[FastAPI REST + WebSocket]
  end
  RC --> VIS --> COL
  RC --> HZ
  DC --> DMS
  RL --> FUS
  GPS --> FUS
  IMU --> FUS
  OBD --> FUS
  MIC --> FUS
  FUS --> COL
  FUS --> CR
  FUS --> HZ
  COL --> ALR
  DMS --> ALR
  HZ --> ALR
  CR --> SOS --> ALR
  ALR --> OUT[Buzzer / Display / simulated seat]
  ALR --> BB
  CR --> BB
  HZ --> DB
  BB --> DB
  SOS --> DB
  SOS --> EXT[Overpass API + dispatch adapter]
  API <--> DB
  API <--> WEB[React dashboard: Mac / Web / Android]
```

**Autonomy:** detection, alerts, recording and the SOS countdown run in the edge process. The dashboard is a viewer and remote control; closing it changes nothing.

**Execution model**

| Worker | Type | Rate (target) | Rule |
|--------|------|---------------|------|
| Road capture | thread | 30 Hz | keep only the latest frame |
| Vision inference + tracking | thread | as fast as measured | never queue stale frames |
| Driver capture + DMS | thread | 10–15 Hz | independent of road vision |
| Sensor polling + fusion | thread / async | 10–100 Hz | IMU fastest |
| Hazard analysis | thread | 2–5 Hz | lowest priority |
| API, WebSocket, SOS timers | asyncio loop | — | no blocking calls |

All samples carry a monotonic timestamp (for fusion) and UTC time (for logs). FPS and latency are measured and displayed, never assumed.

**Alert arbiter:** one owner for sound and display. Priority: crash/SOS > collision critical > drowsiness critical > collision warning > hazard > info.

**Failure behaviour:** a supervisor restarts a stalled worker. A lost sensor is shown as `offline` with an audible notice. On the vehicle profile a failed real sensor is **never silently replaced by a simulator**.

## 2. Monorepo structure

```text
intelligent-drive-ai/
├── README.md  DEVELOPMENT_STATUS.md  CHANGELOG.md
├── .gitignore  .env.example  Makefile
├── docs/
│   └── PHASE_0_ARCHITECTURE.md
├── config/
│   ├── default.yaml
│   ├── profiles/            # mac-sim.yaml, jetson-vehicle.yaml
│   └── camera/              # calibration per camera
├── models/
│   └── vehicle_detection/   # best.pt, data.yaml, best.onnx, MODEL_CARD.md
├── backend/
│   ├── pyproject.toml
│   ├── requirements.txt          # runtime, no torch
│   ├── requirements-model.txt    # ultralytics + torch: export and .pt mode
│   ├── requirements-dev.txt
│   ├── app/
│   │   ├── main.py
│   │   ├── core/            # config, event bus, logging, supervisor, types
│   │   ├── hal/             # interfaces/, simulated/, replay/, hardware/
│   │   ├── vision/          # detectors (onnx, ultralytics), tracker, pipeline
│   │   ├── fusion/          # time sync, filters, vehicle state
│   │   ├── adas/            # distance, ttc, hazards/, dms/
│   │   ├── safety/          # alerts, crash, sos
│   │   ├── blackbox/
│   │   ├── storage/         # models, repositories, migrations
│   │   └── api/             # rest/, ws/, schemas
│   └── tests/               # unit/, integration/, fixtures/ (tiny)
├── dashboard/               # React + TypeScript + Vite + Tailwind
│   └── src/                 # components/, panels/, hooks/, api/, types/
├── deploy/
│   ├── docker/              # Dockerfile.jetson, compose.yaml
│   └── systemd/             # intelligent-drive.service
├── scripts/                 # verify_model.py, export_onnx.py, cleanup.py
└── data/                    # git-ignored: db, clips, logs
```

Folders are created in the phase that first needs them. The optional Flutter wrapper is not scaffolded until requested.

## 3. HAL and sensor fusion

### 3.1 Common contract

```text
SensorAdapter
  info()    -> {id, kind, mode: real|simulated|replay, driver, version}
  start() / stop()
  health()  -> {state: ok|degraded|offline, last_sample_age_ms, error}
  read()    -> Sample{t_monotonic, t_utc, mode, valid, payload} | None
```

| Interface | Payload | Mac/Web adapter | Vehicle adapter (candidate) |
|-----------|---------|-----------------|------------------------------|
| Camera (road, driver) | BGR frame | webcam, video file, synthetic | V4L2 / CSI via GStreamer |
| Radar/LiDAR | targets: range, azimuth, rel. speed | scripted targets | mmWave over UART/CAN |
| GPS | lat, lon, speed, heading, fix, accuracy | route playback | NMEA serial / gpsd |
| IMU | accel (g), gyro, orientation | noise + injected spikes | I2C IMU |
| OBD-II | speed, RPM, throttle position | scripted drive cycle | ELM327 / SocketCAN, **read requests only** |
| Microphone | RMS and peak level; no stored speech by default | scripted levels | USB/I2S mic |
| Audio/Buzzer | `play(pattern, priority)` | system sound / log | GPIO or USB audio |
| Display | `show(alert)` | dashboard | HDMI kiosk |
| Haptic seat | `vibrate(level, duration)` | simulated only | warning device only |

I added **Microphone** and **Haptic seat** to your list because crash verification and driver wake-up need them. There is deliberately no actuator interface for vehicle control.

Adapters are selected by profile:

```yaml
sensors:
  gps:  {driver: simulated.route, route: demo}
  imu:  {driver: simulated.imu}
  obd:  {driver: simulated.drive_cycle}
```

A scenario player drives all simulators from one script (cruise, hard brake, pothole, drowsy, crash), so tests are repeatable.

### 3.2 Fusion

| Quantity | Priority | Method |
|----------|----------|--------|
| Ego speed | OBD-II, then GPS | freshness-checked fallback |
| Object distance | radar/LiDAR matched by bearing, then camera | gated association, 1-D Kalman filter on distance and closing speed |
| Motion/impact | IMU | gravity-compensated magnitude |

Every fused value reports `source`, `confidence` and `simulated`. If any input is simulated, the output is marked simulated.

### 3.3 Distance and TTC

- **Distance:** `Z = f_px × H_class / h_px`, with `f_px` from camera calibration and scaled to the processed frame size.
- **Starting height priors:** CAR 1.5 m, BUS 3.0 m, TRUCK 3.0 m, BIKE 1.5 m (with rider), MAN 1.7 m.
- **Limits:** error grows with range; truck and bus sizes vary widely; boxes cut by the frame edge are marked low-confidence. A ground-plane estimate is a cross-check. Accuracy is unknown until measured against taped distances.
- **TTC:** `distance / closing_speed` when closing speed is positive, from filtered track history; box-growth rate is a cross-check.
- **In-path filter:** only objects inside a configurable forward corridor raise collision warnings.

| Stage | TTC (s) | Output |
|-------|---------|--------|
| Safe | > 4.0 | none |
| Caution | ≤ 4.0 | visual |
| Warning | ≤ 2.5 | visual + beep |
| Critical | ≤ 1.5 | continuous alarm |

Stages need several consecutive frames and use hysteresis to avoid flicker. Headway time (`distance / ego_speed`) flags tailgating.

### 3.4 Road hazards (Rastar Gortho)

| Source | Phase 4 deliverable |
|--------|---------------------|
| Pothole / speed breaker from IMU vertical spike + speed + GPS | working on simulated and real IMU |
| Visual pothole/defect detector | plug-in interface and stub; real model later, with your approval |
| Fog / night | brightness and contrast heuristics, experimental |
| Rain, tail-lights | interface; heuristic marked experimental |

Hazards are de-duplicated by location (about 15 m) and type, with a sighting count. "Shared" means a sync-ready table; a central server is out of scope for now.

### 3.5 Driver monitoring

Face landmarks give EAR (eye closure), mouth aspect ratio (yawn) and head pitch (nodding), with a short per-driver calibration and PERCLOS over a rolling window.

Escalation: notice → chime → loud alarm → alarm + simulated seat vibration. No face or poor light reports `unknown`, not `alert`.

The landmark model is a third-party file (candidate: MediaPipe Face Landmarker). Nothing is downloaded without your approval, and its Jetson support must be checked first.

### 3.6 Crash detection and SOS

```mermaid
stateDiagram-v2
  [*] --> Monitoring
  Monitoring --> Verifying: IMU spike
  Verifying --> Monitoring: not corroborated
  Verifying --> Countdown: corroborated
  Countdown --> Cancelled: driver cancels within 15 s
  Countdown --> Dispatching: timeout
  Dispatching --> Sent
  Dispatching --> Queued: no network
  Queued --> Dispatching: retry
  Cancelled --> Monitoring
  Sent --> Monitoring: acknowledged
```

- **Proposed rule:** IMU spike (start: ≥ 4 g) is required, plus speed drop **or** audio spike within 2 s. All three raise severity. A very high spike (≥ 8 g) alone also starts the countdown. Requiring all three would miss crashes when a sensor fails. **Please confirm.**
- **Nearby services:** Overpass query for hospitals and police, with timeout, cached results and an offline fallback list. It never delays the countdown or dispatch.
- **Payload:** incident ID, UTC time, GPS and accuracy, vehicle ID, severity, evidence, medical profile, nearest services, `is_simulated`.
- **Dispatch adapters:** `mock` (default) and `webhook`/SMS to contacts you configure. Nearby hospitals and police are listed in the payload, not contacted automatically: map data is no verified emergency channel.
- **Safety interlock:** if any triggering input is simulated, only the mock dispatcher can run.
- **Privacy:** the medical profile is encrypted at rest and leaves the device only in a real SOS. Overpass receives the query location and nothing else.

## 4. YOLOv11 integration and ONNX strategy

**Your model stays the primary detector. No training, no replacement, no generic fallback.** If the model is missing or fails its check, vision reports `offline`.

### 4.1 Files requested at the start of Phase 3 (not now)

| File | Why |
|------|-----|
| `best.pt` | the trained weights: source for `.pt` inference and ONNX export |
| `data.yaml` | authoritative class order; checked against names stored in the weights |
| Optional: validation images + labels | to reproduce mAP50 and compare `.pt` with ONNX |
| Optional: sample road video or images | realistic sample inference and distance checks |

Also useful then: training `imgsz`, and whether BIKE means motorcycle, bicycle or both.

### 4.2 Verification gate

1. Record SHA-256 of both files and make `best.pt` read-only. A `.pt` file can run code when loaded, so only your own file is loaded.
2. Check names equal `{0:BIKE, 1:BUS, 2:CAR, 3:MAN, 4:TRUCK}` in both the weights and `data.yaml`.
3. Check Ultralytics loads it as a YOLOv11 detection model; pin the working version.
4. Run sample inference at confidence 0.314.
5. Export:
   ```python
   model.export(format="onnx", imgsz=512, nms=True, simplify=True,
                conf=0.25, iou=0.45, max_det=100)
   ```
6. Compare `.pt` and ONNX on the same images (class, box IoU, score).
7. Confirm the `best.pt` hash is unchanged and write `MODEL_CARD.md`.

**Export detail:** with `nms=True` the NMS thresholds are fixed inside the graph. Exporting at `conf=0.25` and filtering at 0.314 at runtime keeps the threshold adjustable upward. `iou=0.45` is a proposal; tell me your validation value if different.

**Resolution:** if training used 640, the 512 export may score lower than your 76.4%. Phase 3 measures it. Without a validation set, accuracy cannot be re-verified and will be labelled "reported".

### 4.3 Runtime backends

| Target | Default | Alternative |
|--------|---------|-------------|
| Mac M2 | ONNX Runtime (CoreML or CPU, whichever measures faster) | `.pt` on MPS |
| Jetson | TensorRT engine **built on the device** from `best.pt` | ONNX Runtime GPU |
| Generic Linux | ONNX Runtime CPU | — |

```yaml
vision:
  backend: onnx          # onnx | pt | tensorrt
  weights: models/vehicle_detection/best.onnx
  data: models/vehicle_detection/data.yaml
  imgsz: 512
  conf: 0.314
```

Embedded NMS does not always convert cleanly to TensorRT, so the Jetson engine is a separate export validated by the same comparison. All backends return the same `Detection{class_id, name, conf, xyxy}`. Tracking is a small ByteTrack-style tracker in NumPy, so the ONNX path needs no PyTorch.

**Licence:** Ultralytics is AGPL-3.0 or commercial. Check this before any commercial or closed-source use.

## 5. Database schema and API contract

### 5.1 SQLite (PostgreSQL-ready)

SQLAlchemy with migrations; UUID text keys; times as UTC epoch milliseconds (`BIGINT`); JSON stored as text; WAL mode.

```sql
CREATE TABLE trips (
  id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL, profile TEXT NOT NULL,
  started_at BIGINT NOT NULL, ended_at BIGINT);

CREATE TABLE events (
  id TEXT PRIMARY KEY, trip_id TEXT REFERENCES trips(id),
  type TEXT NOT NULL,          -- collision|drowsiness|hazard|crash|sensor|system
  severity TEXT NOT NULL,      -- info|caution|warning|critical
  occurred_at BIGINT NOT NULL, lat REAL, lon REAL,
  is_simulated INTEGER NOT NULL, details_json TEXT);

CREATE TABLE telemetry (
  id INTEGER PRIMARY KEY, trip_id TEXT REFERENCES trips(id),
  recorded_at BIGINT NOT NULL, lat REAL, lon REAL, speed_kmh REAL,
  accel_g REAL, fps REAL, min_ttc_s REAL, is_simulated INTEGER NOT NULL);

CREATE TABLE clips (
  id TEXT PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
  camera TEXT NOT NULL, path TEXT NOT NULL, pre_s REAL, post_s REAL,
  bytes BIGINT, sha256 TEXT, locked INTEGER NOT NULL DEFAULT 0,
  created_at BIGINT NOT NULL);

CREATE TABLE hazards (
  id TEXT PRIMARY KEY, type TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,
  confidence REAL, source TEXT NOT NULL, sightings INTEGER NOT NULL DEFAULT 1,
  first_seen BIGINT NOT NULL, last_seen BIGINT NOT NULL,
  is_simulated INTEGER NOT NULL, sync_state TEXT NOT NULL DEFAULT 'pending');

CREATE TABLE sos_incidents (
  id TEXT PRIMARY KEY, event_id TEXT REFERENCES events(id),
  state TEXT NOT NULL, severity TEXT NOT NULL, countdown_ends_at BIGINT,
  cancelled_at BIGINT, payload_enc BLOB, services_json TEXT,
  is_simulated INTEGER NOT NULL, created_at BIGINT NOT NULL);

CREATE TABLE sos_dispatches (
  id TEXT PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES sos_incidents(id),
  channel TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL,
  last_error TEXT, updated_at BIGINT NOT NULL);

CREATE TABLE vehicle_profile (
  vehicle_id TEXT PRIMARY KEY, plate TEXT, medical_enc BLOB,
  contacts_enc BLOB, updated_at BIGINT NOT NULL);

CREATE INDEX ix_events_time ON events(occurred_at);
CREATE INDEX ix_telemetry_trip ON telemetry(trip_id, recorded_at);
CREATE INDEX ix_hazards_geo ON hazards(lat, lon);
```

Telemetry is written at 1 Hz with retention limits.

### 5.2 Blackbox

An in-memory ring of JPEG frames (640×360, 10 fps) holds 30 s before an event and records 15 s after: roughly 12 MB of RAM per camera. Crash clips are locked; other clips rotate under a configurable disk cap (start: 2 GB).

### 5.3 REST (`/api/v1`)

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | liveness, version |
| GET | `/system/status` | workers, FPS, latency, memory, model state |
| GET | `/sensors` | each sensor's mode and health |
| GET | `/events`, `/events/{id}` | history; filters and cursor paging |
| GET | `/clips/{id}` | stream a clip |
| GET | `/telemetry` | time-range query |
| GET/POST | `/hazards` | map query (bounding box); manual report |
| GET | `/sos`, `/sos/{id}` | incidents and dispatch status |
| POST | `/sos/{id}/cancel` | cancel countdown (idempotent; 409 if too late) |
| POST | `/sos/manual` | manual SOS, starts a countdown |
| GET/PUT | `/profile` | vehicle and medical profile |
| POST | `/sim/scenario` | run a scenario; simulation profiles only |

Errors use `{"error": {"code", "message"}}`. The server binds to `127.0.0.1` by default; LAN access (Android, in-car screen) requires a token.

### 5.4 WebSocket (`/ws/v1/live`)

Envelope: `{"v": 1, "type": "...", "seq": 0, "ts": 0, "data": {}}`

| Server → client | Rate | Content |
|-----------------|------|---------|
| `frame` (binary) | ≤ 15 Hz | camera ID + frame ID header + JPEG |
| `detections` | per frame | frame ID, tracks `{id, class, conf, box, distance_m, ttc_s, source}` |
| `dms` | 10 Hz | EAR, yawn, head pose, state |
| `vehicle` | 5 Hz | speed, GPS, IMU, FPS |
| `sensors` | on change + 1 Hz | mode and health |
| `alert` | on event | level, type, message |
| `sos` | on change | state, seconds remaining |

Client → server: `subscribe`, `alert_ack`, `sos_cancel`, `ping`. Boxes are drawn in the browser and matched to frames by frame ID. Slow clients drop frames, never alerts. The countdown is owned by the server.

## 6. Dashboard, testing and cleanup

### 6.1 Wireframe

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ INTELLIGENT DRIVE AI   [SIMULATION]   FPS --   Speed --   ● Link   ⚙     │
├───────────────────────────────────────────┬──────────────────────────────┤
│ ROAD CAMERA HUD                           │ DRIVER (DMS)                 │
│   ┌─CAR #12──┐                            │   [video]                    │
│   │ 18 m 2.1s│     ┌─MAN #7┐              │   EAR --  Yawn --  Head --   │
│   └──────────┘     └───────┘              │   State: ALERT/DROWSY/UNKNOWN│
│        \      forward corridor      /     ├──────────────────────────────┤
│ ▌WARNING: closing on CAR — TTC 2.1 s      │ SENSORS                      │
├──────────────┬──────────────┬─────────────┤ Camera  REAL  ●              │
│ Nearest dist │ Min TTC      │ Risk stage  │ GPS     SIM   ●              │
│              │              │             │ IMU/OBD SIM   ●              │
├──────────────┴──────────────┴─────────────┤ Radar   SIM   ○              │
│ MAP (Leaflet): route, hazards, services   │ Buzzer  SIM   ●              │
├───────────────────────────────────────────┴──────────────────────────────┤
│ BLACKBOX: time | type | severity | SIM? | clip ▶ | details               │
└──────────────────────────────────────────────────────────────────────────┘
   SOS overlay: "Crash detected — sending in 12 s"   [ I'M OK — CANCEL ]
```

Tabs: Live, Map, History, Settings. Narrow screens stack panels. A SIMULATION banner stays visible whenever any safety input is simulated, and a lost connection greys out values instead of leaving stale ones.

### 6.2 Testing

| Level | Tool | Covers |
|-------|------|--------|
| Unit | pytest | TTC and distance maths, EAR, state machines, repositories |
| Scenario | pytest + simulators | crash/cancel/dispatch, sensor loss, false positives (pothole, hard brake, door slam) |
| Contract | pytest, TypeScript types | REST and WebSocket schemas |
| Model | verification script | class map, `.pt`/ONNX parity, latency |
| Frontend | Vitest, type check, build | panels, SOS overlay |
| Soak | script | memory growth and FPS over 30+ minutes |

Memory target on the Mac: backend under 1.5 GB with ONNX (to be measured). Network calls are mocked in tests; no test contacts a real service.

**Phase exit criteria:** tests pass, a demo command works, documents are updated, cleanup has run, you approve.

### 6.3 Cleanup

- `scripts/cleanup.py` (Phase 1) removes only an **allowlist**: `__pycache__`, `.pytest_cache`, `.ruff_cache`, `dashboard/dist`, Vite cache, temporary test media and logs.
- It never touches `models/`, `config/`, source, documents or `data/` clips and database.
- Anything broader (`.venv`, `node_modules`, global caches, recorded data) needs your permission.
- Unused dependencies are removed from the manifests after a usage check.
- Model-file hashes are verified after cleanup once they exist.
- Each phase adds a Storage & Cleanup Report to `DEVELOPMENT_STATUS.md`.

## 7. Roadmap

| Phase | Deliverable | Needs from you |
|-------|-------------|----------------|
| 1 | Repo scaffold, config, FastAPI, storage, health endpoints, tests | approval |
| 2 | HAL, simulators, scenario player | — |
| 3 | Model verification, export, detector, tracker | `best.pt`, `data.yaml` |
| 4 | Distance/TTC, hazards, DMS | face-landmark model approval |
| 5 | Crash, SOS, blackbox | SOS test contacts (optional) |
| 6 | Dashboard, Jetson Docker + systemd | Jetson model and JetPack version |

The dashboard arrives in Phase 6, as in your roadmap; until then, phases are demonstrated through the API docs page and scripts.

## 8. Decisions to confirm (defaults apply if you just approve)

1. **Android:** dashboard client only in v1.
2. **Crash rule:** IMU required plus one corroborating signal (section 3.6).
3. **SOS dispatch:** mock by default; no automatic contact with hospitals or police.
4. **Git:** initialise a local repository in Phase 1, with model weights git-ignored.
5. **Jetson model:** assume Orin family with JetPack 6 until you say otherwise.
