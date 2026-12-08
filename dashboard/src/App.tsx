import { useEffect, useState } from 'react'
import { get } from './api'
import { History } from './components/History'
import { LivePage } from './components/LivePage'
import { MapView } from './components/MapView'
import { Settings } from './components/Settings'
import { SosOverlay } from './components/SosOverlay'
import { useLive } from './live'
import { notReal } from './lib'

const TABS = ['Live', 'Map', 'History', 'Settings'] as const
type Tab = (typeof TABS)[number]

export interface System {
  simulation: boolean
  profile: string
  vehicle_id: string
}

export function App() {
  const [tab, setTab] = useState<Tab>('Live')
  const [tokenVersion, setTokenVersion] = useState(0)
  const [system, setSystem] = useState<System | null>(null)
  const [problem, setProblem] = useState('')
  const live = useLive(tokenVersion)

  useEffect(() => {
    get<System>('/system/status')
      .then((status) => {
        setSystem(status)
        setProblem('')
      })
      .catch((error: Error) => setProblem(error.message))
  }, [tokenVersion, live.connected])

  const simulated = notReal(live.sensors?.sensors ?? [])
  const speed = live.vehicle?.speed_kmh

  return (
    <div className="mx-auto max-w-7xl p-3">
      <header className="mb-3 flex flex-wrap items-center gap-x-6 gap-y-2">
        <h1 className="text-lg font-bold">INTELLIGENT DRIVE AI</h1>
        <span className={live.connected ? 'text-emerald-400' : 'font-semibold text-red-400'}>
          ● {live.connected ? 'Connected' : 'No connection'}
        </span>
        <span>Speed {speed == null ? '--' : `${Math.round(speed)} km/h`}</span>
        <span className="text-slate-400">Advisory only</span>
        <nav className="ml-auto flex gap-1">
          {TABS.map((name) => (
            <button
              key={name}
              className={`button ${tab === name ? 'border-sky-500 text-sky-300' : ''}`}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </nav>
      </header>

      {!live.connected && (
        <p className="mb-3 rounded border border-red-700 bg-red-950 p-2 text-sm">
          Live values are hidden until the connection returns.
          {problem && ` ${problem}. If this server needs a token, enter it under Settings.`}
        </p>
      )}
      {simulated.length > 0 && (
        <p className="mb-3 rounded border border-amber-600 bg-amber-950 p-2 text-sm text-amber-200">
          <strong>SIMULATION.</strong> Not real: {simulated.join(', ')}. No sound is produced and no
          one is contacted.
        </p>
      )}

      {tab === 'Live' && <LivePage live={live} simulation={system?.simulation ?? false} />}
      {tab === 'Map' && <MapView live={live} />}
      {tab === 'History' && <History />}
      {tab === 'Settings' && (
        <Settings system={system} onTokenChange={() => setTokenVersion((v) => v + 1)} />
      )}

      <SosOverlay sos={live.sos} />
    </div>
  )
}
