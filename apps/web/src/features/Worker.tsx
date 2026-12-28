import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { components } from '../schema'
import { SessionExpired } from './session'
import { checked, date, rupees } from './amounts'

type Status = components['schemas']['WorkerStatus']
type Control = components['schemas']['WorkControl']
const path = '/api/v1/worker'
const errors: Record<string, string> = {
  access_changed: 'Owner access changed.',
  evaluation_error: 'Could not calculate the daily summary.',
  database_error: 'Database update failed.',
  lease_expired: 'The last review timed out.',
}

type Props = { bid: string, csrf: string } & ({ day: string } | { operations: true })

export function Worker(props: Props) {
  const { bid, csrf } = props
  const operations = 'operations' in props
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [reason, setReason] = useState('')
  const pending = useRef<Control | null>(null)
  const query = useQuery({
    queryKey: ['worker', bid, csrf], enabled: open, retry: false, gcTime: 0,
    refetchInterval: 15000, networkMode: 'always',
    queryFn: async ({ signal }) => {
      const res = await fetch(path, { cache: 'no-store', signal })
      if (res.status === 401) throw new SessionExpired()
      if (!res.ok) throw Error()
      const state: Status = await res.json()
      if (state.business !== bid) throw Error()
      return state
    },
  })
  const data = query.data
  const snapshot = data?.summary
  const summary = !operations && snapshot && snapshot.day === props.day && Number.isFinite(Date.parse(snapshot.updated)) ? snapshot : null

  async function change(action: Control['action']) {
    if (!data || busy || !reason.trim()) return
    const version = data.version
    const old = pending.current
    if (!old || old.version !== version || old.action !== action || old.reason !== reason) {
      pending.current = { version, action, reason, request_id: crypto.randomUUID() }
    }
    setBusy(true)
    setError('')
    try {
      const res = await fetch(path, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(pending.current),
      })
      if (res.status === 409) {
        setError('The queue changed. Check the latest status before trying again.')
      } else if (res.ok) {
        pending.current = null
        setReason('')
      } else throw Error()
      await query.refetch()
    } catch {
      setError('Could not confirm the change. Refresh or retry the same action.')
    } finally { setBusy(false) }
  }

  return <details className={operations ? 'operations' : 'daily-review'} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{operations ? 'Background tasks' : 'Daily summary'}</summary>
    {open && (query.isError ? <p role="alert">Queue unavailable. Check your account.
      <button onClick={() => void query.refetch()}>Retry</button></p>
      : !data ? <p role="status">Checking queue…</p>
      : !operations ? <div>
        {summary ? <>
          <div className="line"><strong>{date(summary.day)}</strong>
            <span>{rupees(summary.outstanding)} outstanding</span></div>
          <p>Buyers to review {summary.reviews} · Missed promises {summary.missed}</p>
          <small>Claims and bank checks {summary.actions.verify ?? 0} · Disputes {summary.actions.dispute ?? 0} · Holds {summary.actions.hold ?? 0}</small>
          <small>Updated {checked(summary.updated)}</small>
        </> : <p>Today’s summary is pending.</p>}
      </div> : <fieldset disabled={busy}>
        <legend>Background reviews</legend>
        <div className="line" aria-live="polite">
          <strong>{data.paused ? 'Paused' : data.dead_at ? 'Needs review' : data.expires ? 'Running' : 'Scheduled'}</strong>
          <span>Queue lag {data.lag_seconds}s · Attempt {data.attempts}/5</span>
        </div>
        {data.error_code && <p className="reason">{errors[data.error_code] ?? 'Review the last failure.'}</p>}
        {data.dead_at ? <p>Retries stopped {checked(data.dead_at)}. Check the cause before requeuing.</p>
          : !data.paused && <small>{data.expires ? 'Lease ends ' + checked(data.expires) : 'Next run ' + checked(data.due_at)}</small>}
        <small>Pausing affects this business’s background reviews only. Today stays available.</small>
        <label>Reason for change<input required maxLength={240} value={reason}
          onChange={event => setReason(event.target.value)} /></label>
        <div className="tools">
          <button disabled={!reason.trim()} onClick={() => void change(data.paused ? 'resume' : 'pause')}>
            {data.paused ? 'Resume reviews' : 'Pause reviews'}</button>
          {data.dead_at && <button disabled={!reason.trim()} onClick={() => void change('redrive')}>Requeue failed job</button>}
          <button className="language" onClick={() => { setError(''); void query.refetch() }}>Refresh queue</button>
        </div>
        {busy && <p role="status">Updating reviews…</p>}
        {error && <p role="alert">{error}</p>}
      </fieldset>)}
  </details>
}
