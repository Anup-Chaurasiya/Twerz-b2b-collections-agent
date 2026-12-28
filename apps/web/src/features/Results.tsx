import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'

type Report = components['schemas']['Results']
const endpoint = '/api/v1/results'
const money = (v: string) => v.startsWith('-') ? '−' + rupees(v.slice(1)) : rupees(v)

export function Results({ bid, csrf }: { bid: string, csrf: string }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [enrolled, setEnrolled] = useState(false)
  const pending = useRef(new Map<string, string>())
  const query = useQuery<Report>({
    queryKey: ['results', bid], gcTime: 0, retry: false, networkMode: 'always',
    refetchInterval: q => q.state.data?.packages.some(p => p.state === 'queued') ? 3000 : 60000,
    queryFn: async ({ signal }): Promise<Report> => {
      const response = await fetch(endpoint, { signal, cache: 'no-store' })
      if (!response.ok) throw new Error()
      const data: Report = await response.json()
      if (data.business !== bid) throw new Error()
      return data
    },
  })
  async function post(path: string, payload?: unknown) {
    const response = await fetch(endpoint + path, {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify(payload),
    })
    if (!response.ok) throw new Error()
    return response
  }
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() }
    catch { setError('Could not complete that request. Check access and expiry, then refresh and retry.') }
    finally { setBusy(false); await query.refetch() }
  }
  function submit({ version, day }: Report, invoice?: string, pilot = false) {
    const key = String(version) + (invoice ?? (pilot ? 'pilot' : 'opening') + day)
    const request_id = pending.current.get(key) ?? crypto.randomUUID()
    pending.current.set(key, request_id)
    void run(async () => {
      await post(invoice ? '/exports' : pilot ? '/pilot' : '/freeze', { request_id, version, business: bid, invoice, day: invoice ? undefined : day })
      if (pilot) setEnrolled(true)
      pending.current.delete(key)
    })
  }
  function exportPilot() {
    void run(async () => {
      const response = await fetch(endpoint + '/pilot?business=' + encodeURIComponent(bid), { cache: 'no-store' })
      if (!response.ok) throw new Error()
      const link = document.createElement('a')
      link.href = URL.createObjectURL(await response.blob())
      link.download = 'pilot.json'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    })
  }
  function download(id: string) {
    void run(async () => {
      const ticket = await (await post('/exports/' + id + '/ticket')).json()
      const blob = await (await post('/exports/download', ticket)).blob()
      const link = document.createElement('a')
      link.href = URL.createObjectURL(blob)
      link.download = 'case-' + id + '.zip'
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    })
  }
  const data = query.data
  if (query.isError) return <p role="alert">Results unavailable. Check your connection and owner access. <button onClick={() => void query.refetch()}>Retry</button></p>
  if (!data) return <p role="status">Checking the ledger…</p>
  const t = data.totals
  return <div className="results">
    <div className="actions"><h1>Results</h1><button className="secondary" onClick={() => void query.refetch()}>Refresh</button></div>
    <p>As of {checked(data.cutoff)} · Principal only, excluding statutory estimates</p>
    {error && <p role="alert">{error}</p>}
    {!data.rows.length ? <p>No invoices yet. <Link to="/imports">Import books</Link></p> : !t ?
      <p className="notice">Totals hidden. Refresh stale or conflicting invoices in <Link to="/imports">Imports</Link>.</p> : <>
      <div className="totals">
        <span>Open principal<strong>{money(t.principal)}</strong></span>
        <span>Verified cash, net<strong>{money(t.cash)}</strong></span>
      </div>
      <p>Cash includes approved allocations less reversals. Held balances and promise shortfalls can overlap with open principal.</p>
      <div className="entry">Held principal <span>{money(t.held)}</span></div>
      <div className="entry">Promises due through today <span>{money(t.due)}</span></div>
      <div className="entry">Missed at due date <span>{money(t.missed)}</span></div>
      <Link className="entry" to="/bank">Unique imported credits <span>{money(t.gross)}</span></Link>
      <div className="entry"><span>Unresolved credits <small><Link to="/bank">Bank file</Link> · <Link to="/today">Manual credits</Link></small></span><span>{money(t.unresolved)}</span></div>
      <h2>Opening overdue invoices</h2>
      {data.frozen ? <p>{money(t.recovered)} recovered against {money(data.opening)} frozen on {date(data.frozen)}. First 30 days, capped per invoice.</p> :
        <details><summary>Review opening balances · {money(t.overdue)}</summary>
          {data.rows.filter(x => x.due < data.day && x.principal !== '0').map(x => <p key={x.invoice}>{x.company} · {x.bill} · {money(x.principal)}</p>)}
          <p>Confirm once after all imports. Later invoices stay separate.</p>
          <button disabled={busy || t.overdue === '0'} onClick={() => submit(data)}>Confirm opening balances</button>
        </details>}
      <details>
        <summary>30-day pilot</summary>
        <p>Freeze {money(t.overdue)} overdue on {date(data.day)} once, separately from Results. Confirm only for an authorised pilot.</p>
        {enrolled ? <p role="status">Pilot opening saved.</p> :
          <button disabled={busy || t.overdue === '0'} onClick={() => submit(data, undefined, true)}>Confirm pilot enrolment</button>}
        <p>Already enrolled? Download a pseudonymous summary for the founder. Refresh books before exporting.</p>
        <button className="secondary" disabled={busy} onClick={exportPilot}>Download pilot summary</button>
      </details>
      <h2>This week · {date(data.monday)} to {date(data.day)}</h2>
      <p>{money(t.week)} net by bank value date and reversal date · {data.rows.reduce((n, x) => n + x.cleared_this_week, 0)} issues cleared</p>
      {data.rows.filter(x => x.week !== '0' || x.cleared_this_week || (x.promise && x.promise >= data.monday && x.promise <= data.day)).map(x =>
        <Link className="entry" key={x.invoice} to={'/invoices/' + x.invoice}>
          <span>{x.bill} · {x.buyer}
            {!!x.cleared_this_week && <small>{x.cleared_this_week} cleared</small>}
            {x.promise && <small>Promise {date(x.promise)} · {money(x.shortfall)} left</small>}
          </span><span>{money(x.week)}</span>
        </Link>)}
    </>}
    {!!data.rows.length && <>
      <p>Median time to clear issues · {data.median_hours === null ? 'None closed' : data.median_hours.toFixed(1) + ' hours'} · {data.unresolved_issues} unresolved</p>
      <h2>Invoice detail</h2>
      {data.rows.map(x => <details key={x.invoice}>
        <summary>{x.bill} · {x.buyer} · {x.stale ? 'Check books' : money(x.principal)} {x.held && '· Held'}</summary>
        <p>{x.company} · {x.group} · Due {date(x.due)} · {x.open_issues} open issues</p>
        <p>Net cash {money(x.cash)} · Missed {money(x.missed)}</p>
        {x.promise && <p>Promise due {date(x.promise)} · {money(x.shortfall)} remaining</p>}
        {x.group === 'Opening overdue' && <p>Opening {money(x.opening)} · Recovered {money(x.recovered)}</p>}
        <p>Buyer’s next step · <Link to={'/invoices/' + x.task.invoice}>{x.task.action} — {x.task.reason}</Link></p>
        <div className="actions"><Link to={'/invoices/' + x.invoice}>View ledger and proof</Link>
          <button disabled={busy} onClick={() => submit(data, x.invoice)}>Export case</button></div>
      </details>)}
    </>}
    {!!data.packages.length && <><h2>Private exports</h2>
      <p>Exports expire seven days after request. Extract the ZIP and open index.html to review missing evidence and originals.</p>
      {data.packages.map(p => <div className="entry" key={p.id}>
        <span>{data.rows.find(x => x.invoice === p.invoice)?.bill} · {p.state}<small>{checked(p.cutoff)}</small>
          {p.expires && p.state === 'ready' && <small>Expires {checked(p.expires)}</small>}</span>
        {p.state === 'ready' && <button disabled={busy} onClick={() => download(p.id)}>Download ZIP</button>}
      </div>)}</>}
  </div>
}
