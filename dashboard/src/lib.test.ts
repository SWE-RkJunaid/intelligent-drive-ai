import { describe, expect, it } from 'vitest'
import { nearestInPath, notReal, parseFrame, socketProtocols, trackLabel } from './lib'
import type { Assessed, Collision, Sensor } from './types'

const car: Assessed = {
  track_id: 7,
  name: 'CAR',
  distance_m: 18.4,
  ttc_s: 2.14,
  in_path: true,
  source: 'camera',
  low_confidence: true,
}

describe('video messages', () => {
  it('splits the header from the picture', () => {
    const header = new TextEncoder().encode(JSON.stringify({ data: { camera: 'road_camera' } }))
    const message = new Uint8Array(4 + header.length + 2)
    new DataView(message.buffer).setUint32(0, header.length)
    message.set(header, 4)
    message.set([0xff, 0xd8], 4 + header.length)
    const { header: parsed, jpeg } = parseFrame(message.buffer)
    expect(parsed.camera).toBe('road_camera')
    expect([...jpeg]).toEqual([0xff, 0xd8])
  })

  it('rejects a truncated message', () => {
    expect(() => parseFrame(new Uint8Array([0, 0, 1, 0]).buffer)).toThrow()
  })
})

describe('token', () => {
  it('is sent as a URL-safe subprotocol, never in the address', () => {
    expect(socketProtocols('')).toEqual(['idai.v1'])
    expect(socketProtocols('a+b/c?d>e-token!')[1]).toMatch(/^bearer\.[A-Za-z0-9_-]+$/)
  })
})

describe('labels', () => {
  it('shows an uncalibrated distance as approximate', () => {
    const track = { id: 7, name: 'CAR', conf: 0.9, box: [0, 0, 1, 1] as [number, number, number, number] }
    expect(trackLabel(track, car)).toBe('CAR #7 ~18 m 2.1 s')
    expect(trackLabel(track, undefined)).toBe('CAR #7')
  })

  it('takes the nearest object in the lane only', () => {
    const collision = {
      objects: [car, { ...car, distance_m: 3, in_path: false }],
    } as Collision
    expect(nearestInPath(collision)).toBe(18.4)
    expect(nearestInPath(null)).toBeNull()
  })

  it('names every sensor that is not real', () => {
    const sensors = [
      { name: 'road_camera', mode: 'replay' },
      { name: 'gps', mode: 'real' },
    ] as Sensor[]
    expect(notReal(sensors)).toEqual(['road camera'])
  })
})
