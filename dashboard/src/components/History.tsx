import { useCallback, useEffect, useState } from 'react'
import { clipUrl, get } from '../api'
import type { Clip, EventItem } from '../types'

const TYPES = ['', 'crash', 'collision', 'drowsiness', 'hazard', 'sensor', 'system']

export function History() {
  const [type, setType] = useState('')
  const [events, setEvents] = useState<EventItem[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [clips, setClips] = useState<Clip[]>([])
  const [video, setVideo] = useState<string | null>(null)
  const [note, setNote] = useState('')

  const load = useCallback(
    (after: string | null) => {
      const query = new URLSearchParams({ limit: '25' })
      if (type) query.set('type', type)
      if (after) query.set('cursor', after)
      get<{ items: EventItem[]; next_cursor: string | null }>(`/events?${query}`).then(
        (page) => {
          setEvents((old) => (after ? [...old, ...page.items] : page.items))
          setCursor(page.next_cursor)
          setNote('')
        },
        (error: Error) => setNote(error.message),
      )
    },
    [type],
  )

  useEffect(() => load(null), [load])

  // Release the downloaded clip when another is chosen or the page is left.
  useEffect(() => () => void (video && URL.revokeObjectURL(video)), [video])

  const open = (id: string) => {
    setSelected(id)
    setVideo(null)
    setClips([])
    get<Clip[]>(`/clips?event_id=${encodeURIComponent(id)}`).then(setClips, (e: Error) =>
      setNote(e.message),
    )
  }

  return (
    <div className="panel space-y-3">
      <div className="flex gap-2">
        <select className="button" value={type} onChange={(e) => setType(e.target.value)}>
          {TYPES.map((name) => (
            <option key={name} value={name}>
              {name || 'all events'}
            </option>
          ))}
        </select>
        <button className="button" onClick={() => load(null)}>
          Refresh
        </button>
      </div>
      {note && <p className="text-sm text-red-400">{note}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-left text-slate-400">
            <tr>
              <th>Time</th>
              <th>Type</th>
              <th>Severity</th>
              <th>Source</th>
              <th>Details</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr
                key={event.id}
                className={`border-t border-slate-800 ${selected === event.id ? 'bg-slate-800' : ''}`}
              >
                <td className="py-1 whitespace-nowrap">
                  {new Date(event.occurred_at).toLocaleString()}
                </td>
                <td>{event.type}</td>
                <td>{event.severity}</td>
                <td className={event.is_simulated ? 'text-amber-300' : 'text-emerald-400'}>
                  {event.is_simulated ? 'SIM' : 'REAL'}
                </td>
                <td>
                  {event.details?.message}
                  {event.details?.sos_state && ` · SOS ${event.details.sos_state}`}
                  {event.details?.contacts_someone === false && ' · nobody contacted'}
                </td>
                <td>
                  <button className="button" onClick={() => open(event.id)}>
                    Clips
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {events.length === 0 && !note && <p className="text-sm text-slate-500">No events.</p>}
      {cursor && (
        <button className="button" onClick={() => load(cursor)}>
          Older
        </button>
      )}
      {selected && (
        <div className="space-y-2 border-t border-slate-800 pt-3">
          {clips.length === 0 && <p className="text-sm text-slate-500">No clip for this event.</p>}
          <div className="flex gap-2">
            {clips.map((clip) => (
              <button
                key={clip.id}
                className="button"
                onClick={() => clipUrl(clip.id).then(setVideo, (e: Error) => setNote(e.message))}
              >
                ▶ {clip.camera} ({clip.pre_s} s before, {clip.post_s} s after)
                {clip.locked && ' 🔒'}
              </button>
            ))}
          </div>
          {video && <video src={video} controls autoPlay className="w-full max-w-2xl rounded" />}
        </div>
      )}
    </div>
  )
}
