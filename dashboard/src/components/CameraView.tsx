import { useEffect, useRef, useState } from 'react'
import { get } from '../api'
import type { Picture } from '../live'
import { assessmentFor, trackLabel } from '../lib'
import type { Collision, Detections } from '../types'

const COLOUR: Record<string, string> = {
  caution: '#fde047',
  warning: '#fb923c',
  critical: '#ef4444',
}

interface Props {
  picture: Picture | null
  detections?: Detections | null
  collision?: Collision | null
}

/** A camera picture with boxes drawn on it. Boxes are drawn only on the frame they belong to. */
export function CameraView({ picture, detections, collision }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [roi, setRoi] = useState<number[] | null>(null)
  const road = detections !== undefined

  useEffect(() => {
    if (road) get<{ roi: number[] }>('/vision').then((v) => setRoi(v.roi), () => setRoi(null))
  }, [road])

  useEffect(() => {
    const element = canvas.current
    if (!element || !picture) return
    const { width, height } = picture.header
    element.width = width
    element.height = height
    const draw = element.getContext('2d')
    if (!draw) return
    draw.drawImage(picture.bitmap, 0, 0)
    if (roi && (roi[0] > 0 || roi[1] > 0 || roi[2] < 1 || roi[3] < 1)) {
      draw.strokeStyle = '#38bdf8'
      draw.setLineDash([6, 4])
      draw.strokeRect(
        roi[0] * width,
        roi[1] * height,
        (roi[2] - roi[0]) * width,
        (roi[3] - roi[1]) * height,
      )
      draw.setLineDash([])
    }
    if (!detections || detections.frame_id !== picture.header.frame_id) return
    draw.font = '13px sans-serif'
    for (const track of detections.tracks) {
      const found = assessmentFor(track, collision ?? null)
      const threat = collision?.threat?.track_id === track.id ? collision.stage : ''
      const colour = COLOUR[threat] ?? '#4ade80'
      const [x1, y1, x2, y2] = track.box
      draw.strokeStyle = colour
      draw.lineWidth = 2
      draw.strokeRect(x1, y1, x2 - x1, y2 - y1)
      const label = trackLabel(track, found)
      const top = Math.max(0, y1 - 16)
      draw.fillStyle = '#000000b0'
      draw.fillRect(x1, top, draw.measureText(label).width + 6, 16)
      draw.fillStyle = colour
      draw.fillText(label, x1 + 3, top + 12)
    }
  }, [picture, detections, collision, roi])

  if (!picture) {
    return (
      <div className="flex aspect-video items-center justify-center rounded bg-black text-sm text-slate-500">
        No picture
      </div>
    )
  }
  return <canvas ref={canvas} className="w-full rounded bg-black" />
}
