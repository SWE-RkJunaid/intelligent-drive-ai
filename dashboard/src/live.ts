import { useEffect, useRef, useState } from 'react'
import { getToken } from './api'
import { parseFrame, socketProtocols } from './lib'
import type {
  Alert,
  Collision,
  Detections,
  Driver,
  FrameHeader,
  Road,
  Sensors,
  Sos,
  Vehicle,
} from './types'

export interface Picture {
  header: FrameHeader
  bitmap: ImageBitmap
}

export interface Live {
  connected: boolean
  vehicle: Vehicle | null
  sensors: Sensors | null
  collision: Collision | null
  driver: Driver | null
  road: Road | null
  detections: Detections | null
  sos: Sos | null
  alerts: (Alert & { key: number; at: number })[]
  roadPicture: Picture | null
  driverPicture: Picture | null
}

const EMPTY: Live = {
  connected: false,
  vehicle: null,
  sensors: null,
  collision: null,
  driver: null,
  road: null,
  detections: null,
  sos: null,
  alerts: [],
  roadPicture: null,
  driverPicture: null,
}

const TOPICS = [
  'vehicle',
  'sensors',
  'alert',
  'sos',
  'frame',
  'detections',
  'collision',
  'dms',
  'road',
]
const SILENCE_MS = 3000 // the server sends several messages a second

/** One connection to the backend. When it drops, every value is cleared, never left stale. */
export function useLive(tokenVersion: number): Live {
  const [live, setLive] = useState<Live>(EMPTY)
  const alertKey = useRef(0)

  useEffect(() => {
    let socket: WebSocket | null = null
    let retry: number | undefined
    let closed = false
    let heard = 0
    const decoding = new Set<string>()

    const update = (change: (old: Live) => Live) => {
      if (!closed) setLive(change)
    }

    const picture = async (buffer: ArrayBuffer) => {
      const { header, jpeg } = parseFrame(buffer)
      // Skip a frame rather than queue it if the previous one is still being decoded.
      if (decoding.has(header.camera)) return
      decoding.add(header.camera)
      try {
        const blob = new Blob([jpeg as BlobPart], { type: 'image/jpeg' })
        const bitmap = await createImageBitmap(blob)
        const field = header.camera === 'road_camera' ? 'roadPicture' : 'driverPicture'
        update((old) => ({ ...old, [field]: { header, bitmap } }))
      } finally {
        decoding.delete(header.camera)
      }
    }

    const connect = () => {
      const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
      socket = new WebSocket(`${scheme}://${location.host}/ws/v1/live`, socketProtocols(getToken()))
      socket.binaryType = 'arraybuffer'
      socket.onopen = () => {
        heard = Date.now()
        socket?.send(JSON.stringify({ type: 'subscribe', data: { topics: TOPICS } }))
        update((old) => ({ ...old, connected: true }))
      }
      socket.onmessage = (message) => {
        heard = Date.now()
        if (message.data instanceof ArrayBuffer) {
          picture(message.data).catch(() => undefined)
          return
        }
        const { type, data } = JSON.parse(message.data)
        if (type === 'alert') {
          const alert = { ...data, key: ++alertKey.current, at: Date.now() }
          update((old) => ({ ...old, alerts: [alert, ...old.alerts].slice(0, 6) }))
          return
        }
        const field = (
          {
            vehicle: 'vehicle',
            sensors: 'sensors',
            collision: 'collision',
            dms: 'driver',
            road: 'road',
            detections: 'detections',
            sos: 'sos',
          } as Record<string, keyof Live>
        )[type]
        if (field) update((old) => ({ ...old, [field]: data }))
      }
      socket.onclose = () => {
        update(() => EMPTY)
        if (!closed) retry = window.setTimeout(connect, 2000)
      }
    }

    // A link that has gone quiet is treated as lost, so old values do not look current.
    const watchdog = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN && Date.now() - heard > SILENCE_MS) {
        update(() => EMPTY)
        socket.close()
      }
    }, 1000)

    connect()
    return () => {
      closed = true
      window.clearTimeout(retry)
      window.clearInterval(watchdog)
      socket?.close()
      setLive(EMPTY)
    }
  }, [tokenVersion])

  return live
}
