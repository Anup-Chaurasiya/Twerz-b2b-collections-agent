import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { components } from '../schema'
import { TallyPreview } from './TallyPreview'
import { checked } from './amounts'

type Schema = components['schemas']
type Status = Schema['TallyStatus']
type Command = Schema['TallyCommand']
type Props = { business: Schema['Business'], csrf: string }

const health = {
  unpaired: 'No device paired', pending: 'Waiting for the connector', expired: 'Pairing code expired',
  online: 'Online', offline: 'No contact for five minutes', revoked: 'Access revoked',
  changed: 'Company changed. Access stopped. Pair again.',
}

async function request(bid: string, csrf: string, command?: Command): Promise<Status> {
  if (!navigator.onLine) throw Error('Offline. Reconnect and refresh. Nothing is queued.')
  const response = await fetch('/api/v1/tally' + (command ? '' : '?business=' + bid), {
    method: command ? 'POST' : 'GET', signal: AbortSignal.timeout(10000),
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: command && JSON.stringify(command),
  })
  if (response.status === 409) throw Error('Pairing changed. Refresh before deciding again.')
  if ([401, 403].includes(response.status)) throw Error('Check your sign-in and owner access.')
  if (!response.ok) throw Error('Unable to verify device status. Refresh to check.')
  return response.json()
}

export function Tally({ business, csrf }: Props) {
  const [open, setOpen] = useState(false)
  return <details className="tally" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>TallyPrime · Local test</summary>
    {open && <Device business={business} csrf={csrf} />}
  </details>
}

function Device({ business, csrf }: Props) {
  const [source, setSource] = useState<Command['company']>('fixture-a')
  const [confirmed, setConfirmed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [issued, setIssued] = useState<Status>()
  const query = useQuery({
    queryKey: ['tally', business.bid, csrf], gcTime: 0, retry: false,
    queryFn: () => request(business.bid, csrf), refetchInterval: 10000,
  })
  const state = query.data
  async function change(action: Command['action']) {
    if (!state || busy) return
    setBusy(true)
    setError('')
    setIssued(undefined)
    setConfirmed(false)
    try {
      const result = await request(business.bid, csrf, {
        action, business: business.bid, version: state.version, request_id: crypto.randomUUID(),
        company: action === 'revoke' && state.company ? state.company : source,
      })
      setIssued(result)
    } catch (e) {
      setError(e instanceof Error && e.name === 'Error' ? e.message : 'Result unknown. Refresh before retrying.')
    } finally {
      await query.refetch()
      setBusy(false)
    }
  }
  return <>
    <p>Read-only fixture for {business.name} · {business.bid}. CSV imports remain available.</p>
    {query.isPending && <p role="status">Checking device…</p>}
    {query.isError || error ? <p role="alert">{error || query.error?.message}</p> : state && <>
      <p role="status">Device · {health[state.health]}</p>
      {state.company && <p>Source · Demo Components ({state.company})</p>}
      <p>Last contact · {state.contact ? checked(state.contact) : 'Never'}<br />
        Last trusted Tally snapshot · {state.snapshot ? checked(state.snapshot) : 'None'}</p>
      {state.last_confirmed && state.last_confirmed !== state.snapshot &&
        <p role="alert">The import from {checked(state.last_confirmed)} needs reconciliation. The last trusted snapshot is unchanged.</p>}
      {state.health === 'offline' && <p role="alert">Refresh paused. Restart the connector and refresh status. Review a full rescan before continuing.</p>}
      {state.health === 'online' && <TallyPreview key={state.version} bid={business.bid} device={state.version}
        status={state} checkpoint={state.checkpoint ?? 1} csrf={csrf} />}
      {state.health === 'pending' && state.expires && <>
        <p>Single-use code expires {checked(state.expires)}.</p>
        {issued?.version === state.version && issued.code
          ? <code>{issued.code}</code> : <p>Cancel and pair again if the code was lost.</p>}
      </>}
      {['online', 'offline', 'pending'].includes(state.health)
        ? <button disabled={busy} onClick={() => void change('revoke')}>
          {state.health === 'pending' ? 'Cancel pairing' : 'Revoke device'}</button>
        : <>
          <label>Source company<select value={source} onChange={e => {
            setConfirmed(false)
            setSource(e.target.value === 'fixture-b' ? 'fixture-b' : 'fixture-a')
          }}>
            <option value="fixture-a">Demo Components (fixture-a)</option>
            <option value="fixture-b">Demo Components (fixture-b)</option>
          </select></label>
          <label className="tally-confirm"><input type="checkbox" checked={confirmed}
            onChange={e => setConfirmed(e.target.checked)} />
            Pair {business.name} with Demo Components ({source}) for read-only access.</label>
          <button disabled={!confirmed || busy} onClick={() => void change('issue')}>Create pairing code</button>
        </>}
    </>}
    <button className="secondary" disabled={busy || query.isFetching}
      onClick={() => { setError(''); setConfirmed(false); void query.refetch() }}>Refresh status</button>
  </>
}
