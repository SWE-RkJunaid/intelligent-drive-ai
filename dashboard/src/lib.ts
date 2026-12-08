// Pure helpers, kept apart so they can be tested without a browser.
import type { Assessed, Collision, FrameHeader, Sensor, Track } from './types'

/** A video message: 4-byte header length, a JSON envelope, then the JPEG. */
export function parseFrame(buffer: ArrayBuffer): { header: FrameHeader; jpeg: Uint8Array } {
  const length = new DataView(buffer).getUint32(0)
  if (length > buffer.byteLength - 4) throw new Error('Truncated frame')
  const envelope = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, length)))
  return { header: envelope.data, jpeg: new Uint8Array(buffer, 4 + length) }
}

/** Browsers cannot set headers on a WebSocket, so the token travels as a subprotocol. */
export function socketProtocols(token: string): string[] {
  if (!token) return ['idai.v1']
  const bytes = new TextEncoder().encode(token)
  const encoded = btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '')
  return ['idai.v1', `bearer.${encoded}`]
}

export function assessmentFor(track: Track, collision: Collision | null): Assessed | undefined {
  return collision?.objects.find((item) => item.track_id === track.id)
}

export function trackLabel(track: Track, found: Assessed | undefined): string {
  let label = `${track.name} #${track.id}`
  if (found) {
    label += ` ${found.low_confidence ? '~' : ''}${found.distance_m.toFixed(0)} m`
    if (found.ttc_s !== null && found.in_path) label += ` ${found.ttc_s.toFixed(1)} s`
  }
  return label
}

export function nearestInPath(collision: Collision | null): number | null {
  const distances = collision?.objects.filter((o) => o.in_path).map((o) => o.distance_m) ?? []
  return distances.length ? Math.min(...distances) : null
}

export function notReal(sensors: Sensor[]): string[] {
  return sensors.filter((s) => s.mode !== 'real').map((s) => s.name.replace('_', ' '))
}
