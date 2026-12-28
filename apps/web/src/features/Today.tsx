import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { UnmatchedCredits } from './UnmatchedCredits'
import { Worker } from './Worker'
import './today.css'

type S = components['schemas']
type Buyer = S['BuyerView']
type Queue = S['Queue']
type Props = { business: S['Business'], csrf: string }
type RowProps = Props & { item: Buyer, data: Queue, hindi: boolean, reload: () => void, detail: boolean }
const path = '/api/v1/today'

async function load(bid: string): Promise<Queue> {
  const result = await fetch(path, { cache: 'no-store' })
  if ([401, 403].includes(result.status)) throw Error('Access denied. Check your account.')
  if (!result.ok) throw Error('Could not load Today.')
  const data: Queue = await result.json()
  if (data.business !== bid) throw Error('Business changed. Reopen your account.')
  return data
}

function Row({ item, data, business, csrf, reload, hindi, detail }: RowProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef<{ value: string, id: string } | null>(null)
  const { task, bills } = item
  const bill = bills.find(b => b.id === task.invoice)!
  const member = (id?: string | null) => id ? data.team.find(m => m.id === id)?.label ?? 'Former member' : 'Unassigned'
  const tr = (en: string, hi: string) => hindi ? hi : en
  const history = tr('Buyer history', 'खरीदार का इतिहास')
  const review = task.action === 'refresh' ? tr('Refresh books', 'बही अपडेट करें')
    : task.action === 'reconcile' ? tr('Review difference', 'अंतर जाँचें')
    : task.action === 'verify' ? tr('Review claim', 'भुगतान का दावा जाँचें')
    : task.action === 'promise' ? tr('Review shortfall', 'बाकी वादा जाँचें')
    : task.action === 'dispute' ? tr('Review dispute', 'विवाद जाँचें')
    : task.action === 'hold' ? tr('Review hold', 'रोक की जाँच करें')
    : tr('Review invoice', 'बिल जाँचें')
  const canRefresh = task.action === 'refresh' && business.role !== 'viewer'

  async function save(action: S['Change']['action'], extra: { note?: string, assignee?: string } = {}) {
    if (!navigator.onLine) return setError('Offline. Nothing queued.')
    const body = { buyer: item.id, version: item.version, action, ...extra }
    const value = JSON.stringify(body)
    if (pending.current?.value !== value) pending.current = { value, id: crypto.randomUUID() }
    setBusy(true)
    setError('')
    try {
      const res = await fetch(path, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ ...body, request_id: pending.current.id }),
      })
      if ([401, 403].includes(res.status)) return location.reload()
      if (res.status === 409) return setError('This task changed. Refresh before continuing.')
      if (!res.ok) throw Error()
      pending.current = null
      reload()
    } catch {
      setError('Could not confirm. Retry the same action.')
    } finally { setBusy(false) }
  }

  return <article>
    <div className="line"><h2>Buyer {item.name}</h2><span className="amount">{rupees(item.amount)}</span></div>
    <div className="line meta"><span>{item.company} · {bills.length} {bills.length === 1 ? 'invoice' : 'invoices'}</span><span>Outstanding</span></div>
    <p className="reason">{task.priority < 5 ? 'Needs attention · ' : ''}{task.reason} · {bill.bill}</p>
    {task.action === 'promise' && <p>Promise shortfall {rupees(String(bill.shortfall))}</p>}
    <small>CSV as of {date(bill.as_of)} · {member(item.assignee)}</small>
    <small>Checked {checked(bill.checked)}</small>
    <div className="tools" lang={hindi ? 'hi' : 'en'}>
      {task.priority < 8 && <Link className="primary" to={canRefresh ? '/imports' : '/invoices/' + bill.id}>
        {business.role === 'viewer' && task.action === 'refresh' ? tr('See source', 'स्रोत देखें') : review} <span aria-hidden="true">→</span>
      </Link>}
      {!detail && <Link to={'/buyers/' + item.id}>{history}</Link>}
    </div>
    {business.role !== 'viewer' && <details>
      <summary lang={hindi ? 'hi' : 'en'}>{tr('Manage task', 'काम प्रबंधित करें')}</summary>
      <fieldset disabled={busy}>
        {!item.snoozed && task.priority < 8 && <button onClick={() => void save('snooze')}>{tr('Snooze until tomorrow', 'कल तक के लिए रोकें')}</button>}
        {item.snoozed && <p>Routine review paused until tomorrow.</p>}
        <form onSubmit={e => {
          e.preventDefault()
          void save('assign', { assignee: String(new FormData(e.currentTarget).get('who')) })
        }}>
          <label>Assign to<select name="who" required defaultValue={item.assignee ?? ''}>
            <option value="">Choose a teammate</option>
            {data.team.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
          </select></label>
          <button>{tr('Assign task', 'काम सौंपें')}</button>
        </form>
        <form onSubmit={e => {
          e.preventDefault()
          const note = String(new FormData(e.currentTarget).get('note')).trim()
          if (note) void save('note', { note })
          else setError('Enter a call note.')
        }}>
          <label>Internal call note<textarea name="note" required maxLength={1000} /></label>
          <button>{tr('Save note', 'नोट सहेजें')}</button>
        </form>
      </fieldset>
      {error && <p role="alert">{error} <button onClick={() => location.reload()}>Refresh</button></p>}
    </details>}
    {detail && <>
      <h3>Outstanding by invoice</h3>
      <p>Current balance after approved entries. Promises and payment claims do not reduce the amount.</p>
      {bills.map(b => <Link className="invoice" key={b.id} to={'/invoices/' + b.id}>
        <div className="line">{b.bill}<b>{rupees(b.principal)}</b></div>
        <small>Due {date(b.due)} · {b.conflict ? 'Check source' : 'CSV ' + date(b.as_of)}</small>
      </Link>)}
      <h3>Activity</h3>
      {!item.history.length && <p>No internal activity yet.</p>}
      {item.history.map((h, i) => <p key={i}>{h.note ?? (h.assignee ? 'Assigned to ' + member(h.assignee) : 'Snoozed until ' + date(h.resume_on!))}
        <small>{member(h.actor)} · {checked(h.at)}</small></p>)}
    </>}
  </article>
}

export function Today(props: Props) {
  const { buyer } = useParams()
  const [show, setShow] = useState(false)
  const [language, setLanguage] = useState<boolean>()
  const [status, setStatus] = useState('')
  const [offline, setOffline] = useState(!navigator.onLine)
  const heading = useRef<HTMLHeadingElement>(null)
  const { bid } = props.business
  const query = useQuery({ queryKey: ['today', bid, props.csrf], queryFn: () => load(bid),
    retry: false, gcTime: 0, networkMode: 'always', refetchOnWindowFocus: true, refetchInterval: 60000 })
  useEffect(() => {
    function update() { setOffline(!navigator.onLine) }
    window.addEventListener('offline', update)
    window.addEventListener('online', update)
    return () => { window.removeEventListener('offline', update); window.removeEventListener('online', update) }
  }, [])
  useEffect(() => { heading.current?.focus() }, [buyer])
  const data = query.data
  const hindi = language ?? /^(hi$|hi-|hindi|हिन्दी|हिंदी)/i.test(data?.language ?? '')
  const all = data?.buyers ?? []
  const active = all.filter(b => b.task.priority < 8)
  const rows = buyer ? all.filter(b => b.id === buyer) : show ? all : active.slice(0, 3)
  function reload() {
    setStatus('Saved. Updating Today…')
    heading.current?.focus()
    void query.refetch().then(result => setStatus(result.isSuccess ? 'Saved.' : 'Saved. Refresh to see changes.'))
  }
  return <main className="access today">
    <header><span>VasooliGuard</span><nav><Link to="/imports">Imports</Link><a href="/">Account</a></nav></header>
    <div className="line">
      <h1 tabIndex={-1} ref={heading}>{buyer ? 'Buyer history' : hindi ? 'आज' : 'Today'}</h1>
      <button className="language" onClick={() => setLanguage(!hindi)}>{hindi ? 'English' : 'हिंदी'}</button>
    </div>
    <p className="context">{props.business.name} {data && ' · ' + date(data.day)}</p>
    {!buyer && props.business.results_enabled && props.business.role === 'owner' && <><Link to="/results">Results</Link> · </>}
    {!buyer && props.business.role !== 'viewer' && <Link to="/bank">Reconcile bank file</Link>}
    {buyer && <Link to="/today">← Today</Link>}
    <div role="status">{status}</div>
    {offline ? <p role="alert">Offline. Reconnect to review your books. No changes queued.</p>
      : query.isError ? <p role="alert">{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></p>
      : !data ? <p role="status">Loading Today…</p>
      : <>
        {!rows.length && <p>{buyer ? 'Buyer unavailable.' : all.length ? 'No reviews due today.' : <>No invoices yet. <Link to="/imports">Open imports</Link></>}</p>}
        {rows.map(item => <Row key={item.id + item.version + buyer} {...props} data={data}
          item={item} detail={!!buyer} reload={reload} hindi={hindi} />)}
        {!buyer && all.length > Math.min(3, active.length) && <button onClick={() => setShow(!show)}>
          {show ? 'Show priority only' : 'Show all buyers (' + all.length + ')'}</button>}
        {!buyer && <UnmatchedCredits key={bid} credits={data.unmatched ?? []} version={data.revision}
          csrf={props.csrf} canEdit={props.business.role !== 'viewer'} reload={reload} />}
        {!buyer && props.business.role === 'owner' && <Worker key={props.csrf + bid} bid={bid} csrf={props.csrf} />}
      </>}
  </main>
}
