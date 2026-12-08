// Shapes sent by the backend. Keep in step with backend/app/api/schemas.py.
export type Mode = 'real' | 'simulated' | 'replay'

export interface Vehicle {
  speed_kmh: number | null
  speed_source: string | null
  lat: number | null
  lon: number | null
  accel_g: number | null
  is_simulated: boolean
}

export interface Sensor {
  name: string
  mode: Mode
  state: 'ok' | 'degraded' | 'offline'
  measured_hz: number
  error: string | null
}

export interface Sensors {
  sensors: Sensor[]
  outputs: { name: string; mode: Mode }[]
}

export interface Alert {
  level: 'info' | 'caution' | 'warning' | 'critical'
  type: string
  message: string
  is_simulated: boolean
}

export interface Track {
  id: number
  name: string
  conf: number
  box: [number, number, number, number]
}

export interface Detections {
  frame_id: number
  width: number
  height: number
  mode: Mode
  inference_ms: number
  tracks: Track[]
}

export interface Assessed {
  track_id: number | null
  name: string
  distance_m: number
  ttc_s: number | null
  in_path: boolean
  source: string
  low_confidence: boolean
}

export interface Collision {
  stage: 'unavailable' | 'none' | 'caution' | 'warning' | 'critical'
  objects: Assessed[]
  threat: Assessed | null
  headway_s: number | null
  tailgating: boolean
  calibrated: boolean
}

export interface Driver {
  state: string
  level: number
  reason: string
  ear: number | null
  mar: number | null
  pitch_deg: number | null
  source: string | null
}

export interface Road {
  condition: string
}

export interface Service {
  kind: 'hospital' | 'police'
  name: string
  lat: number
  lon: number
  distance_m: number
  phone: string | null
}

export interface Sos {
  id: string
  state: string
  severity: string
  trigger: string
  seconds_remaining: number | null
  position: { lat: number; lon: number } | null
  services: { status: string; services: Service[]; error: string | null }
  is_simulated: boolean
  contacts_someone: boolean
}

export interface FrameHeader {
  camera: 'road_camera' | 'driver_camera'
  frame_id: number
  width: number
  height: number
  mode: Mode
}

export interface EventItem {
  id: string
  type: string
  severity: string
  occurred_at: number
  lat: number | null
  lon: number | null
  is_simulated: boolean
  details: { message?: string; sos_state?: string; contacts_someone?: boolean } | null
}

export interface Clip {
  id: string
  camera: string
  pre_s: number | null
  post_s: number | null
  locked: boolean
}

export interface Hazard {
  id: string
  type: string
  lat: number
  lon: number
  sightings: number
  is_simulated: boolean
}
