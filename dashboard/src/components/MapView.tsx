import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { useEffect, useRef, useState } from 'react'
import { get } from '../api'
import type { Live } from '../live'
import type { Hazard } from '../types'

const TILES = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const TILES_KEY = 'idai.tiles'

/** Names come from public map data, so they are inserted as text and never as HTML. */
function text(value: string): HTMLElement {
  const element = document.createElement('span')
  element.textContent = value
  return element
}

function dot(lat: number, lon: number, colour: string, label: string, radius = 6): L.CircleMarker {
  return L.circleMarker([lat, lon], {
    radius,
    color: colour,
    fillColor: colour,
    fillOpacity: 0.8,
  }).bindTooltip(text(label))
}

export function MapView({ live }: { live: Live }) {
  const holder = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map | null>(null)
  const layers = useRef({ here: L.layerGroup(), hazards: L.layerGroup(), services: L.layerGroup() })
  const centred = useRef(false)
  const [tiles, setTiles] = useState(() => localStorage.getItem(TILES_KEY) === 'on')
  const [hazards, setHazards] = useState<Hazard[]>([])
  const { lat, lon } = live.vehicle ?? { lat: null, lon: null }

  useEffect(() => {
    const created = L.map(holder.current!, { center: [0, 0], zoom: 2 })
    Object.values(layers.current).forEach((layer) => layer.addTo(created))
    map.current = created
    centred.current = false
    return () => {
      created.remove()
      map.current = null
    }
  }, [])

  useEffect(() => {
    localStorage.setItem(TILES_KEY, tiles ? 'on' : 'off')
    if (!tiles || !map.current) return
    const layer = L.tileLayer(TILES, {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors',
    }).addTo(map.current)
    return () => void layer.remove()
  }, [tiles])

  useEffect(() => {
    const load = () => get<Hazard[]>('/hazards').then(setHazards, () => undefined)
    load()
    const timer = window.setInterval(load, 5000)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    layers.current.here.clearLayers()
    if (lat == null || lon == null || !map.current) return
    dot(lat, lon, '#38bdf8', 'Vehicle', 8).addTo(layers.current.here)
    if (!centred.current) {
      map.current.setView([lat, lon], 14)
      centred.current = true
    }
  }, [lat, lon])

  useEffect(() => {
    layers.current.hazards.clearLayers()
    for (const hazard of hazards) {
      const label = `${hazard.type.replace('_', ' ')} · seen ${hazard.sightings}×${hazard.is_simulated ? ' · simulated' : ''}`
      dot(hazard.lat, hazard.lon, '#fb923c', label).addTo(layers.current.hazards)
    }
  }, [hazards])

  const found = live.sos?.services.services
  useEffect(() => {
    layers.current.services.clearLayers()
    for (const service of found ?? []) {
      const colour = service.kind === 'hospital' ? '#ef4444' : '#6366f1'
      dot(service.lat, service.lon, colour, `${service.kind}: ${service.name}`).addTo(
        layers.current.services,
      )
    }
  }, [found])

  return (
    <div className="panel space-y-2">
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={tiles} onChange={(e) => setTiles(e.target.checked)} />
        Show street map (sends the area you view to OpenStreetMap)
      </label>
      <p className="text-sm text-slate-400">
        <span className="text-sky-400">●</span> vehicle{' '}
        <span className="text-orange-400">●</span> hazard <span className="text-red-500">●</span>{' '}
        hospital <span className="text-indigo-400">●</span> police (after an SOS)
      </p>
      <div ref={holder} className="h-[65vh] rounded !bg-slate-800" />
    </div>
  )
}
