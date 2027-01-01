import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import './results.css'
import { SessionExpired } from './session'

type Report = components['schemas']['Results']
const endpoint = '/api/v1/results'
const money = (v: string) => v.startsWith('-') ? '−' + rupees(v.slice(1)) : rupees(v)

export function Results({ bid, csrf, locked }: { bid: string, csrf: string, locked?: boolean }) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('All')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [enrolled, setEnrolled] = useState(false)
  const pending = useRef(new Map<string, string>())
  const query = useQuery<Report>({
    queryKey: ['results', bid], gcTime: 0, retry: false, networkMode: 'always',
    refetchInterval: q => q.state.data?.packages.some(p => p.state === 'queued') ? 3000 : 60000,
    queryFn: async ({ signal }): Promise<Report> => {
      const response = await fetch(endpoint, { signal, cache: 'no-store' })
      if (response.status === 401) throw new SessionExpired()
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
    finally { await query.refetch(); setBusy(false) }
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
  const t = data.rows.some(x => x.stale) ? null : data.totals
  const opening = data.rows.filter(x => data.frozen ? x.group === 'Opening overdue' : x.due < data.day && x.principal !== '0')
  const weekly = data.rows.filter(x => x.week !== '0' || x.cleared_this_week ||
    (x.promise && x.promise >= data.monday && x.promise <= data.day))
  const groups = new Map([
    ['All', data.rows],
    ['Promises due', data.rows.filter(x => x.promise && x.promise <= data.day && x.shortfall !== '0')],
    ['Missed promises', data.rows.filter(x => x.missed !== '0')],
    ['Still owed', data.rows.filter(x => x.principal !== '0')],
    ['Verified cash', data.rows.filter(x => x.cash !== '0')], ['Held', data.rows.filter(x => x.held)],
  ])
  const selected = t ? filter : 'All'
  const needle = search.trim().normalize().toLocaleLowerCase()
  const rows = (groups.get(selected) ?? []).filter(x =>
    [x.bill, x.buyer, x.company].some(value => (value ?? '').normalize().toLocaleLowerCase().includes(needle)))
  function show(group: string) { setFilter(group); setSearch('') }
  const ledger = (invoice: string) => '/invoices/' + invoice
  return <div className="results">
    <div className="report-line">
      <h1>Results</h1>
      <button className="secondary" disabled={busy || query.isFetching} onClick={() => void query.refetch()}>Refresh</button>
    </div>
    <p>As of {checked(data.cutoff)}{t && ' · Books up to date'}</p>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Processing request…</p>}
    {!data.rows.length ? <p>No invoices yet. <Link to="/imports">Import books</Link></p> : !t ?
      <p className="notice">Totals hidden. Refresh stale or conflicting invoices in <Link to="/imports">Imports</Link>.</p> : <>
      <div className="report-totals">
        <a href="#contributors" onClick={() => show('Still owed')}>Still owed<strong>{money(t.principal)}</strong></a>
        <a href="#contributors" onClick={() => show('Verified cash')}>Verified cash, net<strong>{money(t.cash)}</strong></a>
        <Link to="/bank">Unique bank credits<strong>{money(t.gross)}</strong></Link>
        <Link to="/bank">Unmatched credits<strong>{money(t.unresolved)}</strong></Link>
      </div>
      <p>Verified cash counts approved principal allocations less reversals. Claims, promises and interest are excluded.</p>
      <div className="report-notes">
        <a href="#contributors" onClick={() => show('Held')}>Held within open principal <b>{money(t.held)}</b></a>
        <a href="#contributors" onClick={() => show('Promises due')}>Due on promises through today <b>{money(t.due)}</b></a>
        <a href="#contributors" onClick={() => show('Missed promises')}>Missed at due date <b>{money(t.missed)}</b></a>
      </div>
      <p>Promise amounts can overlap with balances. Unique credits come from bank files. Unmatched credits can include <Link to="/bank" state={{ manual: true }}>manual entries</Link>.</p>
    </>}
    {!!data.rows.length && <section id="contributors">
      <div className="report-line">
        <h2>Invoice evidence</h2>
        {t && <select aria-label="Filter invoices" value={selected} onChange={e => setFilter(e.target.value)}>
          {Array.from(groups.keys(), name => <option key={name} value={name}>{name === 'All' ? 'All invoices' : name}</option>)}
        </select>}
      </div>
      <label>Find an invoice, buyer or company<input type="search" value={search} onChange={e => setSearch(e.target.value)} /></label>
      <p role="status">{rows.length ? rows.length+' of '+data.rows.length+' invoices' : 'No matching invoices.'}
        {(search || selected !== 'All') && <button className="secondary" onClick={() => show('All')}>Clear filters</button>}</p>
      {rows.map(x => <details key={x.invoice}>
        <summary><span>{x.bill} · {x.buyer}
          <small>{x.company} · Due {date(x.due)} {x.held && '· Held'}</small></span>
          <span className="report-value">{x.stale ? 'Check books' : money(selected === 'Verified cash' ? x.cash : x.principal)}
            <small>{selected === 'Verified cash' ? 'Net cash' : 'Still owed'}</small></span>
        </summary>
        <p>{x.group} · {x.open_issues} open issues</p>
        <p>Net cash {money(x.cash)} · Missed {money(x.missed)}</p>
        {x.promise && <p>Promise due {date(x.promise)} · {money(x.shortfall)} remaining</p>}
        {x.group === 'Opening overdue' && <p>Opening {money(x.opening)} · Recovered {money(x.recovered)}</p>}
        <p>Buyer’s next step · <Link to={ledger(x.task.invoice)}>{x.task.action} — {x.task.reason}</Link></p>
        <div className="report-line"><Link to={ledger(x.invoice)}>View ledger and proof</Link>
          <button disabled={busy} onClick={() => submit(data, x.invoice)}>Export case</button></div>
      </details>)}
    </section>}
    {!!data.packages.length && <section aria-label="Private exports">
      <h2>Private exports</h2>
      <p>Each download requests a one-use ticket. Extract the ZIP and open index.html to check evidence and missing files.</p>
      {data.packages.map(p => <div className="report-line" key={p.id}>
        <span>{data.rows.find(x => x.invoice === p.invoice)?.bill ?? 'Case'} · {p.state}
          <small>{checked(p.cutoff)}</small>
          {p.state === 'queued' && <small role="status">Preparing ZIP…</small>}
          {p.expires && p.state === 'ready' && <small>Expires {checked(p.expires)}</small>}
          {p.state !== 'ready' && p.state !== 'queued' && <small>Unavailable. Request a new export from the invoice.</small>}</span>
        {p.state === 'ready' && <button disabled={busy} onClick={() => download(p.id)}>Download ZIP</button>}
      </div>)}
    </section>}
    {t && <>
      <section>
        <h2>This week</h2>
        <p>{data.monday !== data.day && date(data.monday) + ' to '}{date(data.day)} · {money(t.week)} net by bank value date and reversal date · {data.rows.reduce((n, x) => n + x.cleared_this_week, 0)} issues cleared</p>
        {weekly.map(x => <Link className="report-line" key={x.invoice} to={ledger(x.invoice)}>
          <span>{x.bill} · {x.buyer}
            {!!x.cleared_this_week && <small>{x.cleared_this_week} cleared</small>}
            {x.promise && <small>Promise {date(x.promise)} · {money(x.shortfall)} left</small>}
          </span><b>{money(x.week)}</b>
        </Link>)}
        <p>All issues · {data.unresolved_issues} unresolved · Median time to close {data.median_hours === null ? 'unknown' : data.median_hours.toFixed(1) + ' hours'}</p>
      </section>
      <section>
        <h2>Opening overdue invoices</h2>
        {data.frozen && <p>{money(t.recovered)} recovered against {money(data.opening)} frozen on {date(data.frozen)}. First 30 days, capped per invoice.</p>}
        <details>
          <summary>{data.frozen ? 'View frozen invoices' : 'Review opening balances · ' + money(t.overdue)}</summary>
          {opening.map(x => <Link className="report-line" key={x.invoice} to={ledger(x.invoice)}>
            <span>{x.company} · {x.bill}</span><b>{money(data.frozen ? x.opening : x.principal)}</b>
          </Link>)}
          {!data.frozen && <>
            <p>Finish all imports first. Freezing the overdue balance for {date(data.day)} cannot be undone. Later invoices stay separate.</p>
            <button disabled={busy || locked || t.overdue === '0'} onClick={() => submit(data)}>Confirm opening balances</button>
          </>}
        </details>
      </section>
      <section>
        <details>
          <summary>30-day pilot</summary>
          <p>Only enrol an authorised business. This freezes {money(t.overdue)} overdue on {date(data.day)} separately from Results.</p>
          {enrolled ? <p role="status">Pilot opening saved.</p> :
            <button disabled={busy || locked || t.overdue === '0'} onClick={() => submit(data, undefined, true)}>Confirm pilot enrolment</button>}
        </details>
        <details open={enrolled}>
          <summary>Download pilot report</summary>
          <p>For enrolled businesses only. Refresh books before downloading the pseudonymous founder summary. Historical comparison is unknown in this view.</p>
          <button className="secondary" disabled={busy} onClick={exportPilot}>Download pilot summary</button>
        </details>
      </section>
    </>}
  </div>
}
