import { useState } from 'react'
import type { System } from '../App'
import { getToken, setToken } from '../api'

export function Settings({
  system,
  onTokenChange,
}: {
  system: System | null
  onTokenChange: () => void
}) {
  const [value, setValue] = useState('')
  const [stored, setStored] = useState(() => getToken() !== '')

  const save = (token: string) => {
    setToken(token)
    setStored(token !== '')
    setValue('')
    onTokenChange()
  }

  return (
    <div className="panel max-w-xl space-y-3 text-sm">
      <div className="title">Access token</div>
      <p className="text-slate-400">
        Needed only when the dashboard is opened from another device. It is kept in this browser.
        Without HTTPS it crosses the network unencrypted, so use a trusted network.
      </p>
      <p>{stored ? 'A token is saved.' : 'No token saved.'}</p>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault()
          if (value.trim()) save(value.trim())
        }}
      >
        <input
          type="password"
          autoComplete="off"
          aria-label="Access token"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="flex-1 rounded border border-slate-700 bg-slate-950 px-2"
        />
        <button className="button">Save</button>
        <button type="button" className="button" disabled={!stored} onClick={() => save('')}>
          Forget
        </button>
      </form>
      {system && (
        <p className="text-slate-400">
          Vehicle {system.vehicle_id} · profile {system.profile}
        </p>
      )}
    </div>
  )
}
