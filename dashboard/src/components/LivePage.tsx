import { useEffect, useState } from 'react'
import { post } from '../api'
import type { Live } from '../live'
import { nearestInPath } from '../lib'
import { CameraView } from './CameraView'

const STAGE_COLOUR: Record<string, string> = {
  none: 'text-emerald-400',
  caution: 'text-yellow-300',
  warning: 'text-orange-400',
  critical: 'text-red-500',
}
const LEVEL_STYLE: Record<string, string> = {
  info: 'border-slate-600',
  caution: 'border-yellow-500',
  warning: 'border-orange-500',
  critical: 'border-red-500 bg-red-950',
}
const SCENARIOS = ['cruise', 'hard_brake', 'pothole', 'drowsy', 'crash']

function Metric({ label, value, colour }: { label: string; value: string; colour?: string }) {
  return (
    <div className="panel">
      <div className="title">{label}</div>
      <div className={`text-2xl font-semibold ${colour ?? ''}`}>{value}</div>
    </div>
  )
}

export function LivePage({ live, simulation }: { live: Live; simulation: boolean }) {
  const [note, setNote] = useState('')
  const [armed, setArmed] = useState(false)
  const { collision, driver, sensors } = live
  const nearest = nearestInPath(collision)
  const ttc = collision?.threat?.ttc_s

  useEffect(() => {
    if (!armed) return
    const timer = window.setTimeout(() => setArmed(false), 4000)
    return () => window.clearTimeout(timer)
  }, [armed])

  const act = (path: string, body?: unknown) =>
    post(path, body)
      .then(() => setNote(''))
      .catch((error: Error) => setNote(error.message))

  return (
    <div className="grid gap-3 lg:grid-cols-3">
      <div className="space-y-3 lg:col-span-2">
        <div className="panel">
          <div className="title">
            Road camera {live.roadPicture && `· ${live.roadPicture.header.mode}`}
            {live.detections && ` · ${live.detections.inference_ms.toFixed(0)} ms`}
            {live.road && ` · ${live.road.condition}`}
          </div>
          <CameraView
            picture={live.roadPicture}
            detections={live.detections}
            collision={collision}
          />
        </div>
        <div className="grid grid-cols-3 gap-3">
          <Metric
            label={`Nearest in lane${collision && !collision.calibrated ? ' (rough)' : ''}`}
            value={nearest === null ? '--' : `${nearest.toFixed(0)} m`}
          />
          <Metric label="Time to collision" value={ttc == null ? '--' : `${ttc.toFixed(1)} s`} />
          <Metric
            label="Risk"
            value={collision?.stage ?? '--'}
            colour={STAGE_COLOUR[collision?.stage ?? '']}
          />
        </div>
        <div className="panel">
          <div className="title">Warnings</div>
          {live.alerts.length === 0 && <p className="text-sm text-slate-500">None yet.</p>}
          <ul className="space-y-1">
            {live.alerts.map((alert) => (
              <li
                key={alert.key}
                className={`rounded border-l-4 px-2 py-1 text-sm ${LEVEL_STYLE[alert.level]}`}
              >
                {new Date(alert.at).toLocaleTimeString()} · {alert.message}
                {alert.is_simulated && <span className="text-slate-400"> (simulated)</span>}
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="space-y-3">
        <div className="panel">
          <div className="title">
            Driver {live.driverPicture && `· ${live.driverPicture.header.mode}`}
          </div>
          <CameraView picture={live.driverPicture} />
          <p className={`mt-2 text-lg font-semibold ${driver && driver.level >= 2 ? 'text-red-400' : ''}`}>
            {driver ? `${driver.state.toUpperCase()} · level ${driver.level}` : '--'}
          </p>
          <p className="text-sm text-slate-400">{driver?.reason}</p>
          <p className="text-sm text-slate-400">
            Eyes {driver?.ear?.toFixed(2) ?? '--'} · Mouth {driver?.mar?.toFixed(2) ?? '--'} · Head{' '}
            {driver?.pitch_deg?.toFixed(0) ?? '--'}°
          </p>
        </div>

        <div className="panel">
          <div className="title">Sensors and outputs</div>
          <table className="w-full text-sm">
            <tbody>
              {sensors?.sensors.map((s) => (
                <tr key={s.name} title={s.error ?? ''}>
                  <td>{s.name.replace('_', ' ')}</td>
                  <td className={s.mode === 'real' ? 'text-emerald-400' : 'text-amber-300'}>
                    {s.mode.toUpperCase()}
                  </td>
                  <td className={s.state === 'ok' ? 'text-emerald-400' : 'text-red-400'}>
                    {s.state}
                  </td>
                  <td className="text-right text-slate-400">{s.measured_hz.toFixed(0)} Hz</td>
                </tr>
              ))}
              {sensors?.outputs.map((o) => (
                <tr key={o.name}>
                  <td>{o.name}</td>
                  <td className={o.mode === 'real' ? 'text-emerald-400' : 'text-amber-300'}>
                    {o.mode.toUpperCase()}
                  </td>
                  <td />
                  <td />
                </tr>
              ))}
            </tbody>
          </table>
          {!sensors && <p className="text-sm text-slate-500">--</p>}
        </div>

        <div className="panel space-y-2">
          <div className="title">Controls</div>
          <button
            className="button w-full border-red-700 bg-red-900 font-semibold hover:bg-red-800"
            disabled={!live.connected}
            onClick={() => {
              if (!armed) return setArmed(true)
              setArmed(false)
              void act('/sos/manual')
            }}
          >
            {armed ? 'Press again to start the SOS countdown' : 'SOS'}
          </button>
          {simulation && (
            <div className="flex flex-wrap gap-1">
              {SCENARIOS.map((name) => (
                <button
                  key={name}
                  className="button"
                  disabled={!live.connected}
                  onClick={() => void act('/sim/scenario', { name })}
                >
                  {name.replace('_', ' ')}
                </button>
              ))}
            </div>
          )}
          {note && <p className="text-sm text-red-400">{note}</p>}
        </div>
      </div>
    </div>
  )
}
