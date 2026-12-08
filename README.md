# INTELLIGENT DRIVE AI

Modular, hardware-agnostic vehicle safety platform for macOS, web and NVIDIA Jetson / embedded Linux, with Android as a dashboard client.

**Advisory only.** Not a certified safety system. It does not control steering, throttle or brakes.

**Current state:** Phase 6 (web dashboard and a Jetson deployment package). The buzzer, seat and display are simulated, so **no sound is produced**, and the only SOS channel is a mock: **nobody is ever contacted**.

**Pedestrian detection is weak** and must not be relied on. See the [model card](models/vehicle_detection/MODEL_CARD.md).

## Quick start (macOS, Python 3.12)

```bash
make setup
```

```bash
make run
```

The API listens on http://127.0.0.1:8010, with interactive docs at http://127.0.0.1:8010/docs (the docs page loads its scripts from a CDN, so it needs internet).

The default port is 8010. Use `make run PORT=9000` for another one.

## Dashboard

Needs Node 20.19 or newer. Install once:

```bash
make setup-dashboard
```

```bash
make dashboard
```

Then `make run` and open http://127.0.0.1:8010. Tabs: Live (cameras, boxes, warnings, sensors, SOS), Map, History (events and clips), Settings (access token). `make clean` removes the build, so run `make dashboard` again afterwards.

The street map is off until you tick it, because loading tiles tells OpenStreetMap the area you are viewing. The dashboard makes no sound. To reach it from a phone, see **Network access** below.

For deployment on a Jetson see [deploy/README.md](deploy/README.md) (never built or run yet).

| Command | Does |
|---------|------|
| `make test` | run the tests |
| `make lint` | lint and format check |
| `make clean` | delete caches, build output and `data/tmp` only |
| `make camera-check` | check the webcam opens; saves nothing |

## API

| Method | Path |
|--------|------|
| GET | `/api/v1/health` |
| GET | `/api/v1/system/status` |
| GET | `/api/v1/sensors` |
| GET | `/api/v1/vision` |
| GET | `/api/v1/adas` |
| GET, POST | `/api/v1/hazards` |
| GET, POST | `/api/v1/sim/scenario` (simulation profiles only) |
| GET | `/api/v1/events` (`type`, `severity`, `cursor`, `limit`) |
| GET | `/api/v1/events/{id}` |
| GET | `/api/v1/sos`, `/api/v1/sos/{id}` |
| POST | `/api/v1/sos/manual`, `/api/v1/sos/{id}/cancel` |
| GET | `/api/v1/clips` (`event_id`), `/api/v1/clips/{id}` |
| GET | `/api/v1/telemetry` (`since`, `until`, `limit`) |
| WebSocket | `/ws/v1/live` |

### Scenarios

`cruise` (default), `hard_brake`, `pothole`, `drowsy`, `crash`. They change simulated sensor readings only. Collision, road-impact, drowsiness and crash detection react to them.

```bash
curl -X POST http://127.0.0.1:8010/api/v1/sim/scenario -H 'content-type: application/json' -d '{"name":"crash"}'
```

### Live stream

A new connection receives `vehicle`, `sensors` and `alert` messages as `{"v", "type", "seq", "ts", "data"}`. Video is off until requested:

```json
{"type": "subscribe", "data": {"topics": ["vehicle", "sensors", "alert", "sos", "frame", "detections", "collision", "dms", "road"]}}
```

A video message is binary: 4-byte big-endian header length, the JSON envelope, then a JPEG.

## Vehicle detection

Files in `models/vehicle_detection/` (weights are not stored in git):

| File | Purpose |
|------|---------|
| `best.pt`, `data.yaml` | your model and class list |
| `best.onnx`, `manifest.json` | export used at runtime, with checksums |

The drawn road scene contains nothing the model recognises. To see detections, play a road video instead:

```bash
IDAI_ROAD_VIDEO=/path/to/road.mp4 make run
```

Replace `/path/to/road.mp4` with your file. Then open http://127.0.0.1:8010/api/v1/vision for the latest boxes. Detections from a recording are marked `replay`.

**Camera framing matters.** The camera must look at the road, with little of your own cabin in view. On wide in-cabin footage (windscreen in the top third) the model labelled the cabin itself as CAR or BUS and missed real vehicles, which produced constant false collision warnings.

If the camera cannot be moved, limit the search to the road area (`camera.roi`: left, top, right, bottom as fractions of the picture). `camera.max_box_width` below 1.0 also ignores boxes nearly as wide as that area. **The second setting hides a real vehicle that is close enough to fill the view**, so it is off by default. Both can be set for one run; these values suit one particular in-cabin video, not cameras in general:

```bash
IDAI_ROAD_ROI=0.22,0.05,0.68,0.40 IDAI_ROAD_MAX_BOX_WIDTH=0.8 IDAI_ROAD_VIDEO="$HOME/Downloads/road_test.mp4.mp4" make run
```

Distances still assume the lens in `camera.horizontal_fov_deg`. Fog and night checks use the whole picture.

| Command | Does |
|---------|------|
| `make setup-model` | create `.venv-model` with PyTorch and Ultralytics (about 1.2 GB) |
| `make export-model` | verify `best.pt` and export `best.onnx` again |
| `make run-pt` | run with `best.pt` instead of ONNX |

`make run` needs neither PyTorch nor `.venv-model`. If the model is missing or fails its checks, vision reports `offline` and a warning is raised; no other model is substituted.

To re-check accuracy on a folder with `images/` and `labels/`:

```bash
.venv-model/bin/python scripts/compare_models.py /path/to/split
```

## Warnings

With the backend running, watch warnings in a second terminal:

```bash
make watch
```

| Feature | How it works | Limits |
|---------|--------------|--------|
| Distance | object height in the image and typical real heights; radar replaces it when available | **uncalibrated estimate** until you set your lens in `config/default.yaml` |
| Collision | time to collision for objects in the lane ahead: caution 4 s, warning 2.5 s, critical 1.5 s | advisory only; not measured on real driving |
| Driver | eye closure, yawning, head nodding (MediaPipe face landmarks) | not tested on a real face yet; not a medical judgement |
| Road impact | vertical jolt while moving, saved to the hazard map | cannot tell a pothole from a speed breaker |
| Fog, night | image brightness and contrast | experimental; bright washed-out scenes can read as fog; rain is not detected |

Simulated radar is ignored when the road camera is a real camera or a recording. The face model is `models/driver_monitoring/face_landmarker.task` (not stored in git; source and checksum in `manifest.json` beside it). With `make run-pt`, MediaPipe is not installed, so driver monitoring with a real camera is offline.

## Crash, SOS and blackbox

With the backend running and `make watch` in a second terminal:

```bash
curl -X POST http://127.0.0.1:8010/api/v1/sim/scenario -H 'content-type: application/json' -d '{"name":"crash"}'
```

**Detection.** An impact of 4 g or more, confirmed within 2 s by a speed drop or a loud noise; 8 g or more is enough on its own. These are starting values, not validated against real crashes.

**Countdown.** 15 s. Cancel with `POST /api/v1/sos/{id}/cancel` (the ID is printed by `make watch`), or `{"type":"sos_cancel","data":{"id":"..."}}` on the live stream. A countdown interrupted by a restart is not resumed; it is recorded as `interrupted`.

**SOS.** Position, vehicle ID, severity, evidence and nearby services. No medical profile or contacts are stored. The only channel is a mock.

**Nearby services.** Hospitals and police with coordinates and straight-line distance, from OpenStreetMap's Overpass service, which receives the position and nothing else. The lookup starts with the countdown, so it runs even if you then cancel. If it fails, an earlier result within 5 km is used, then your own list in `config/emergency_services.yaml` if you create one:

```yaml
- {kind: hospital, name: Example Hospital, lat: 23.75, lon: 90.39, phone: null}
```

Set `IDAI_SERVICES=off` to send nothing.

**Blackbox.** Both cameras are kept from 30 s before to 15 s after a crash, SOS, or critical collision or drowsiness warning, in `data/clips/`. The driver clip shows the driver's face. Crash and SOS clips are locked, including cancelled ones; other clips are removed oldest first above 2 GB. Delete locked clips yourself if you no longer need them. Vehicle data is logged once a second and kept 7 days.

## Sensors and profiles

| Profile | Cameras | Other sensors |
|---------|---------|---------------|
| `mac-sim` (default) | drawn scenes | simulated |
| `mac-webcam` | real webcam as driver camera, drawn road | simulated |

To use the webcam, run `make camera-check` once and allow access if macOS asks, then:

```bash
IDAI_PROFILE=mac-webcam make run
```

A recorded video can stand in for either camera (`opencv.video_file`, see `config/profiles/mac-webcam.yaml`). Real radar, GPS, IMU, OBD-II, microphone, buzzer, display and seat drivers are not written yet; they plug into `backend/app/hal/interfaces.py` and `hal/registry.py`.

## Configuration

`config/default.yaml`, overridden by `config/profiles/<profile>.yaml`, then by the environment variables listed in `.env.example`. Runtime data (database, logs) goes to `data/`, which git ignores.

Web pages may call the API without a token only when they are served from this machine.

**Network access:** the server is local-only by default. To reach it from another device, set `IDAI_HOST` and an `IDAI_API_TOKEN` of 16 or more characters, and send `Authorization: Bearer <token>` (in the dashboard, enter the token under Settings; the live stream carries it as a WebSocket subprotocol). Traffic is plain HTTP, so use only a trusted network.

## Documents

- [Technical blueprint](docs/PHASE_0_ARCHITECTURE.md)
- [Jetson deployment](deploy/README.md)
- [Model card](models/vehicle_detection/MODEL_CARD.md)
- [Development status](DEVELOPMENT_STATUS.md)
- [Changelog](CHANGELOG.md)
