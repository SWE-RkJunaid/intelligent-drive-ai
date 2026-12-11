# Intelligent Drive AI: Diagrams and Workflows

Diagrams describe the code at commit `bc2aa48`. Thresholds are configured starting values that have **not** been validated on real driving or crash data.

> **Advisory only.** The platform does not control the vehicle. The buzzer, seat and display are simulated, and the only SOS channel is a mock: nobody is contacted.

See also: [SRS and Lab Report](SRS_Lab_Report.md) and [Code Documentation](Code_Documentation.md).

## Contents

1. [High-Level System Architecture](#1-high-level-system-architecture)
2. [Road Hazard and Collision Detection](#2-road-hazard-and-collision-detection)
3. [Driver Monitoring System](#3-driver-monitoring-system)
4. [Crash Detection and Auto-SOS](#4-crash-detection-and-auto-sos)
5. [Use Cases and Real-Time Telemetry Streaming](#5-use-cases-and-real-time-telemetry-streaming)

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
  subgraph SRC["Sources: real, simulated or replay"]
    RC["Road camera"]
    DC["Driver camera"]
    SEN["Radar, GPS, IMU, OBD-II, microphone"]
  end

  HAL["HAL: sensor manager and supervisor"]

  subgraph CORE["FastAPI backend: one process"]
    BUS{{"Event bus"}}
    VIS["Vision: YOLOv11 and tracker"]
    VEH["Vehicle state estimator"]
    ADAS["ADAS: collision, road hazards"]
    DMS["Driver monitoring"]
    SOS["Crash detector and SOS"]
    ARB["Alert arbiter"]
    BB["Blackbox and telemetry logger"]
    API["REST and WebSocket with access guard"]
  end

  DB[("SQLite and video clips")]
  OUT["Buzzer, display, seat: simulated"]
  WEB["React dashboard"]
  OSM["Overpass map service"]
  MOCK["Mock SOS dispatcher"]

  RC --> HAL
  DC --> HAL
  SEN --> HAL
  HAL -- "samples" --> BUS
  HAL -- "latest road frame" --> VIS
  HAL -- "latest driver frame" --> DMS
  HAL -- "latest frames" --> BB
  BUS --> VEH
  BUS --> SOS
  BUS -- "IMU samples" --> ADAS
  VIS --> ADAS
  VEH --> ADAS
  VEH --> SOS
  ADAS --> ARB
  DMS --> ARB
  SOS --> ARB
  ARB --> OUT
  ADAS --> DB
  SOS --> DB
  BB --> DB
  SOS --> OSM
  SOS --> MOCK
  DB --> API
  OUT -- "display alerts via bus" --> API
  API <--> WEB
```

### Workflow

1. **Start-up.** Configuration is loaded and validated, the database is migrated, a trip is opened, and services are started.
2. **Acquisition.** Each sensor is polled on its own thread. A failed or stalled driver is restarted by the supervisor.
3. **Distribution.** Samples are published on the event bus. Camera frames are read as "latest frame", so old frames are skipped.
4. **Analysis.** Vision, ADAS, driver monitoring and crash detection run independently of one another.
5. **Warning.** All modules declare conditions to one alert arbiter, which sounds only the most urgent.
6. **Recording.** Events, telemetry and clips are stored locally.
7. **Presentation.** The dashboard reads history over REST and live data over a WebSocket. Closing it does not stop any warning.

---

## 2. Road Hazard and Collision Detection

### 2.1 Collision detection

```mermaid
flowchart TD
  F["Newest road frame"] --> R["Crop to road-area ROI"]
  R --> Y["YOLOv11 detection: BIKE, BUS, CAR, MAN, TRUCK"]
  Y --> T["Tracker: report after 2 matched frames"]
  T --> D["Camera distance: f x H / h"]
  RAD["Radar scan, if usable"] --> M{"Matches a track in bearing and range?"}
  D --> M
  M -- "yes" --> U["Use radar range"]
  M -- "no" --> K["Keep camera distance; unmatched radar target assessed alone"]
  U --> KF["Kalman filter: distance and closing speed"]
  K --> KF
  KF --> L{"Within 1.8 m of the camera axis?"}
  L -- "no" --> IGN["Shown, but no warning"]
  L -- "yes" --> TTC["TTC = distance / closing speed"]
  TTC --> S{"Lowest TTC in lane"}
  S -- "over 4.0 s or unknown" --> N["none"]
  S -- "4.0 s or less" --> C["caution"]
  S -- "2.5 s or less" --> W["warning"]
  S -- "1.5 s or less" --> X["critical"]
  N --> H["Debounce: 3 assessments to rise, 8 to fall"]
  C --> H
  W --> H
  X --> H
  H --> A["Alert arbiter"]
  H -- "warning or critical" --> E["Record event"]
  E -- "critical" --> B["Blackbox clip"]
```

#### Steps

1. The vision thread takes the newest road frame and searches the configured road area.
2. Detections are tracked from frame to frame.
3. Distance is estimated from box height. A radar target at the same bearing and a plausible range replaces it. Simulated radar is ignored with a real or recorded camera.
4. A filter estimates closing speed. It is trusted after 5 samples and at 0.5 m/s or more.
5. Time to collision is computed for objects in the lane ahead.
6. The stage has 0.5 s hysteresis. Below 5 km/h it cannot exceed caution.
7. At 20 km/h or more, a headway under 1.0 s raises at least caution ("Following too closely").
8. With no camera result and no usable radar, the stage is `unavailable`.

> **Known limit.** On the test video this logic produced many false alarms. Cropping to the road reduced them, but the warnings are still not trustworthy.

### 2.2 Road hazard detection

```mermaid
flowchart TD
  subgraph IMPACT["Road impact: on each IMU sample"]
    I["IMU reading"] --> G{"Total jolt 4 g or more?"}
    G -- "yes" --> CR["Left to crash detection; impacts muted for 5 s"]
    G -- "no" --> V{"Vertical 0.8 g or more and speed 10 km/h or more?"}
    V -- "no" --> Z["Ignore"]
    V -- "yes" --> RI["road_impact: caution alert and event"]
  end
  subgraph VISION["Visibility: once a second"]
    P["Road frame"] --> Q["Brightness, contrast, dark channel"]
    Q --> CL{"Condition"}
    CL -- "dark" --> NI["night: status only"]
    CL -- "hazy and flat" --> FG["fog candidate"]
    CL -- "otherwise" --> OK["clear"]
    NI --> MJ["Majority of last 5 observations"]
    FG --> MJ
    OK --> MJ
    MJ -- "fog" --> FA["Caution: possible fog"]
  end
  RI --> MAP[("Hazard map: merged within 15 m")]
  FA -- "when fog first appears" --> MAP
```

#### Steps

1. A vertical jolt while moving is recorded as `road_impact`. A pothole cannot be told apart from a speed breaker.
2. Further impacts are ignored for 1 s.
3. Brightness below 60 is classed as night. A dark channel above 150 with contrast below 32 is classed as fog.
4. A hazard is placed on the map only when a position is available.
5. The fog rule is experimental. Rain is not detected.

---

## 3. Driver Monitoring System

```mermaid
flowchart TD
  S["Driver camera sample"] --> A{"Present and under 1 s old?"}
  A -- "no" --> U1["unknown: camera unavailable; clear alert"]
  A -- "yes" --> SRC{"Sample source"}
  SRC -- "simulated" --> SIM["Simulated analyzer"]
  SRC -- "real or replay" --> MP["MediaPipe Face Landmarker"]
  SIM --> OBS["EAR, MAR, head pitch"]
  MP --> FACE{"Face found?"}
  FACE -- "yes" --> OBS
  FACE -- "no" --> LOST["unknown: level 1 after 3 s"]
  OBS --> CAL["Calibrate for 3 s: eye and pitch baseline"]
  CAL --> EYE["Eye closure time"]
  CAL --> PER["PERCLOS over 60 s"]
  CAL --> YAW["Yawn count over 5 min"]
  CAL --> NOD["Head nod time"]
  EYE --> MAX["Highest level wins: 0 to 4"]
  PER --> MAX
  YAW --> MAX
  NOD --> MAX
  LOST --> PARK{"Speed under 5 km/h or unknown?"}
  PARK -- "yes" --> CLR["Clear alert"]
  PARK -- "no, level 1" --> ARB["Alert arbiter"]
  MAX -- "level 0" --> CLR
  MAX -- "level 1 to 4" --> ARB
  ARB -- "level 2 or more" --> EV["Record event"]
  EV -- "level 4: critical" --> BB["Blackbox clip"]
```

### Warning levels

```mermaid
stateDiagram-v2
  state "0: Alert" as L0
  state "1: Notice" as L1
  state "2: Chime" as L2
  state "3: Loud alarm" as L3
  state "4: Alarm and seat vibration" as L4
  [*] --> L0
  L0 --> L1: eyes closed 0.7 s or yawn
  L1 --> L2: PERCLOS 15 percent or 3 yawns
  L1 --> L3: eyes closed 1.2 s or head nod 1 s
  L3 --> L4: eyes closed 2.5 s, or nod with eyes closed
  L1 --> L0: signs clear
  L2 --> L0: signs clear
  L3 --> L0: signs clear
  L4 --> L0: signs clear
```

The level is recalculated for every frame, so it can jump directly between any two levels. The arrows show the typical progression.

### Steps

1. The monitor processes each new driver frame.
2. A face analyzer produces the eye aspect ratio (EAR), mouth aspect ratio (MAR) and head pitch.
3. The first 3 s set the driver's baseline. Eyes count as closed below 70% of baseline EAR.
4. Eye closure, PERCLOS, yawning and nodding are evaluated, and the highest level applies.
5. A missing face is reported as `unknown`, never as `alert`.
6. If MediaPipe cannot start, driver monitoring is reported offline and a warning is raised.

> **Known limit.** MediaPipe has not been tested on a real face. This is not a medical or fatigue diagnosis.

---

## 4. Crash Detection and Auto-SOS

### 4.1 Decision flow

```mermaid
flowchart TD
  IMU["IMU: acceleration without gravity"] --> T{"4 g or more?"}
  T -- "no" --> M["Keep monitoring"]
  T -- "yes" --> SEV{"8 g or more?"}
  SEV -- "yes" --> CONF["Crash confirmed: critical"]
  SEV -- "no" --> CORR{"Within 2 s: speed drop of 20 km/h or noise peak of 0.9?"}
  CORR -- "one of them" --> CONFW["Crash confirmed: warning"]
  CORR -- "both" --> CONF
  CORR -- "neither" --> DIS["Logged as unconfirmed impact"]
  MAN["Manual SOS button or API"] --> CD
  CONF --> CD["15 s countdown"]
  CONFW --> CD
  CD --> CAN{"Cancelled in time?"}
  CAN -- "yes" --> CX["cancelled"]
  CAN -- "no" --> REAL{"Real channel exists and no simulated data?"}
  REAL -- "no: always the case today" --> MOCK["Mock dispatcher: nothing sent"]
  REAL -- "yes" --> CH["Real channel: not implemented"]
  MOCK --> OKS{"Send succeeded?"}
  CH --> OKS
  OKS -- "yes" --> SENT["sent"]
  OKS -- "no" --> Q["queued: retry after 5 s, doubling to 60 s"]
  Q --> REAL
```

### 4.2 Sequence of an automatic SOS

```mermaid
sequenceDiagram
  autonumber
  participant IMU as IMU, GPS, microphone
  participant SOS as SOS service
  participant DB as SQLite
  participant BB as Blackbox
  participant OSM as Overpass
  participant UI as Dashboard
  participant DSP as Mock dispatcher

  IMU->>SOS: samples through the event bus
  SOS->>SOS: crash rule confirms
  SOS->>DB: crash event and incident (countdown)
  SOS->>BB: event.recorded, lock clip
  SOS->>UI: alert and countdown
  par Lookup on its own thread
    SOS->>OSM: position only
    OSM-->>SOS: hospitals and police, or failure
    SOS->>UI: nearby services
  and Countdown
    alt Driver cancels within 15 s
      UI->>SOS: sos_cancel
      SOS->>DB: state cancelled
      SOS->>UI: SOS cancelled
    else Countdown ends
      SOS->>DSP: payload without personal or medical data
      DSP-->>SOS: accepted
      SOS->>DB: state sent
      SOS->>UI: nobody was contacted
    end
  end
  BB->>DB: clips, 30 s before and 15 s after
```

### Steps

1. An impact of at least 4 g is required. It is confirmed by a speed drop or loud noise, unless it reaches 8 g.
2. The server starts the countdown, so it runs even without an open dashboard.
3. The event is recorded and the blackbox locks the clip.
4. Hospitals and police are looked up in parallel. The lookup never delays the countdown. If it fails, a cached result or local list is used.
5. The driver can cancel during the countdown, or while a failed send is queued.
6. A countdown interrupted by a restart is recorded as `interrupted` and is not resumed.
7. Listed hospitals and police are **not** contacted.

---

## 5. Use Cases and Real-Time Telemetry Streaming

### 5.1 Use case diagram

Mermaid has no dedicated use case diagram type, so a flowchart is used: rounded shapes are use cases and the box is the system boundary.

```mermaid
flowchart LR
  DRV["Actor: Driver"]
  DEV["Actor: Developer or tester"]
  REV["Actor: Incident reviewer"]

  subgraph SYS["Intelligent Drive AI"]
    U1(["View live cameras and telemetry"])
    U2(["Receive warnings"])
    U3(["Start manual SOS"])
    U4(["Cancel SOS countdown"])
    U5(["View map and hazards"])
    U6(["Report a hazard through the API"])
    U7(["Browse event history"])
    U8(["Play incident clips"])
    U9(["Enter access token"])
    U10(["Run a simulation scenario"])
    U11(["Replay a road video"])
    U12(["Look up nearby services"])
    U13(["Dispatch SOS"])
  end

  OSM["Actor: Overpass map service"]
  MOCK["Actor: Mock dispatcher"]

  DRV --- U1
  DRV --- U2
  DRV --- U3
  DRV --- U4
  DRV --- U5
  DRV --- U9
  DEV --- U6
  DEV --- U10
  DEV --- U11
  REV --- U7
  REV --- U8
  U3 -. "include" .-> U12
  U3 -. "include" .-> U13
  U4 -. "extend" .-> U13
  U12 --- OSM
  U13 --- MOCK
```

### 5.2 Sequence diagram: real-time telemetry streaming

```mermaid
sequenceDiagram
  autonumber
  participant S as Sensors (HAL)
  participant V as Vehicle state
  participant G as Access guard
  participant W as WebSocket handler
  participant D as Dashboard (useLive)
  participant DB as SQLite

  S->>V: samples through the event bus

  D->>G: connect /ws/v1/live with idai.v1 and bearer subprotocols
  alt Not authorised
    G-->>D: close 1008
  else Authorised
    G->>W: pass connection
    alt 8 clients already connected
      W-->>D: close 1013
    else Accepted
      W-->>D: accept, subprotocol idai.v1
      D->>W: subscribe (topics, including frame)
      W-->>D: subscribed
      loop Send loop, up to 15 times a second
        W->>V: read state
        W-->>D: vehicle (5 Hz)
        W-->>D: collision and dms (10 Hz)
        W-->>D: sensors (1 Hz and on change), road (1 Hz)
        W-->>D: new camera frames (binary) and detections
        opt Pending alert or SOS change
          W-->>D: alert, sos
        end
      end
    end
  end

  loop Once a second, with or without a dashboard
    V->>DB: telemetry row (kept 7 days)
  end

  D->>D: no message for 3 s, clear values and close
  D->>G: reconnect after 2 s
```

### Steps

1. Sensor samples update the vehicle state: speed from OBD-II, falling back to GPS.
2. The dashboard opens one WebSocket. With a token configured, it is sent as a subprotocol, never in the URL. Without a token, only local connections are served.
3. The server starts with all topics except video; the dashboard then subscribes to include `frame`.
4. State and video are always the newest available, so a slow client skips old values.
5. Alerts are queued instead. A client with 256 pending alerts is disconnected with code 1013.
6. The dashboard clears all values when the link is lost, so stale readings are never shown as current.
7. Telemetry is also logged once a second and can be read later with `GET /api/v1/telemetry`.
