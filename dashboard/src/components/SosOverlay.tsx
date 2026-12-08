import { useEffect, useState } from 'react'
import { post } from '../api'
import type { Sos } from '../types'

function Services({ sos }: { sos: Sos }) {
  const { status, services } = sos.services
  if (!services.length) {
    return (
      <p className="text-sm text-slate-300">
        Nearby services: {status === 'pending' ? 'looking…' : status.replace('_', ' ')}
      </p>
    )
  }
  return (
    <ul className="max-h-48 space-y-1 overflow-auto text-sm">
      {services.map((s) => (
        <li key={`${s.kind}-${s.lat}-${s.lon}`}>
          <span className="uppercase">{s.kind}</span> · {s.name} · {(s.distance_m / 1000).toFixed(1)}{' '}
          km straight line · {s.lat.toFixed(5)}, {s.lon.toFixed(5)}
          {s.phone && ` · ${s.phone}`}
        </li>
      ))}
    </ul>
  )
}

export function SosOverlay({ sos }: { sos: Sos | null }) {
  const [dismissed, setDismissed] = useState('')
  const [error, setError] = useState('')
  const key = sos ? `${sos.id}:${sos.state}` : ''

  useEffect(() => setError(''), [sos?.id])

  if (!sos || (sos.state !== 'countdown' && dismissed === key)) return null
  const counting = sos.state === 'countdown'
  const heading = {
    countdown: `${sos.trigger === 'crash' ? 'Crash detected' : 'SOS requested'}: sending in ${sos.seconds_remaining} s`,
    cancelled: 'SOS cancelled',
    dispatching: 'Sending SOS…',
    queued: 'SOS not sent yet: retrying',
    sent: sos.contacts_someone ? 'SOS sent' : 'SOS not delivered: nobody was contacted',
  }[sos.state]

  const cancel = () =>
    post(`/sos/${encodeURIComponent(sos.id)}/cancel`).catch((e: Error) => setError(e.message))

  return (
    <div
      role="alertdialog"
      aria-label="SOS"
      className="fixed inset-x-0 bottom-0 z-[2000] border-t-4 border-red-500 bg-red-950/95 p-4"
    >
      <div className="mx-auto max-w-3xl space-y-3">
        <h2 className="text-xl font-bold">{heading ?? `SOS ${sos.state}`}</h2>
        {!sos.contacts_someone && sos.state !== 'cancelled' && (
          <p className="rounded bg-amber-300 px-2 py-1 font-semibold text-black">
            No real SOS channel is in use. Nobody will be contacted: call for help yourself.
          </p>
        )}
        <Services sos={sos} />
        <p className="text-xs text-slate-300">Hospitals and police listed here are not contacted.</p>
        {(counting || sos.state === 'queued') && (
          <button
            className="w-full cursor-pointer rounded bg-white py-4 text-xl font-bold text-red-900"
            onClick={() => void cancel()}
          >
            I'M OK: CANCEL
          </button>
        )}
        {!counting && (
          <button className="button" onClick={() => setDismissed(key)}>
            Close
          </button>
        )}
        {error && <p className="text-sm text-amber-300">{error}</p>}
      </div>
    </div>
  )
}
