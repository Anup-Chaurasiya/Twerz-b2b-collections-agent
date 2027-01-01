/// <reference types="vite/client" />
import { ArrowRight, CalendarDays, History, Languages, Search, X } from 'lucide-react'
import { CaseReview } from './CaseReview'
import { Amount, Day, LoadingState } from './Frame'
import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Directory, type DirectoryProps } from './Directory'
import { Link, useLocation, useNavigate, useParams } from 'react-router'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { Worker } from './Worker'
import { FirstVisit } from './FirstVisit'
import { SessionExpired } from './session'
import './today.css'

type S = components['schemas']
type Buyer = S['BuyerView']
type Queue = S['Queue']
type Props = { business: S['Business'], csrf: string }
type RowProps = Props & { item: Buyer, data: Queue, hindi: boolean, reload: () => void, detail: boolean }
const path = '/api/v1/today'

async function load(bid: string): Promise<Queue> {
  const result = await fetch(path, { cache: 'no-store' })
  if (result.status === 401) throw new SessionExpired()
  if (result.status === 403) throw Error('Access denied. Check your account.')
  if (!result.ok) throw Error('Could not load Today.')
  const data: Queue = await result.json()
  if (data.business !== bid) throw Error('Business changed. Reopen your account.')
  if (!Array.isArray(data.buyers)) throw Error('Could not verify your invoices.')
  return data
}

function Row({ item, data, business, csrf, reload, hindi, detail }: RowProps) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef<{ value: string, id: string } | null>(null)
  const { task, bills } = item
  const bill = bills.find(b => b.id === task.invoice)!

  const tr = (en: string, hi: string) => hindi ? hi : en
  const member = (id?: string | null) => id
    ? data.team.find(m => m.id === id)?.label ?? tr('Former member', 'पूर्व सदस्य')
    : tr('Unassigned', 'किसी को नहीं सौंपा गया')
  const history = tr('Buyer history', 'खरीदार का इतिहास')
  const bankReview = task.action === 'verify' && task.reason === 'Bank credit awaiting review'
  const review = task.action === 'refresh' ? tr('Refresh books', 'बही अपडेट करें')
    : task.action === 'reconcile' ? tr('Review difference', 'अंतर जाँचें')
    : bankReview ? business.role === 'viewer' ? tr('Review invoice', 'बिल जाँचें') : tr('Review bank credits', 'बैंक जमा जाँचें')
    : task.action === 'verify' ? tr('Review claim', 'भुगतान का दावा जाँचें')
    : task.action === 'promise' ? tr('Review shortfall', 'बाकी वादा जाँचें')
    : task.action === 'dispute' ? tr('Review dispute', 'विवाद जाँचें')
    : task.action === 'hold' ? tr('Review hold', 'रोक की जाँच करें')
    : tr('Review invoice', 'बिल जाँचें')
  const reason: Partial<Record<Buyer['task']['action'], string>> = {
    refresh: tr('Books need refreshing', 'बही अपडेट करें'),
    reconcile: tr('File differs or invoice is missing', 'फ़ाइल अलग है या बिल नहीं मिला'),
    hold: tr('Buyer on hold', 'संपर्क रुका है'),
    verify: bankReview ? tr('Bank credit awaiting review', 'बैंक जमा की जाँच बाकी है') : task.reason === 'Payment claim needs bank verification'
      ? tr('Payment reported · check bank', 'भुगतान का दावा · बैंक जाँचें') : task.reason,
    promise: tr('Missed promise', 'वादा पूरा नहीं हुआ'),
  }
  const overdue = task.reason.match(/^(\d+) days? overdue$/)
  const translated: Record<string, string> = {
    'Due today': 'आज देय', 'Not yet due': 'अभी देय नहीं', 'Disputed invoice': 'विवादित बिल',
    'No outstanding balance': 'कोई बकाया नहीं', 'Snoozed until tomorrow': 'कल तक रोका गया',
    'Contact limit reached': 'संपर्क सीमा पूरी हुई', 'Promise still active': 'भुगतान का वादा अभी लागू है',
  }
  const label = reason[task.action] ?? (hindi && overdue ? overdue[1] + ' दिन से बकाया'
    : hindi ? translated[task.reason] ?? task.reason : task.reason)
  const actionLabel = business.role === 'viewer' && task.action === 'refresh' ? tr('See source', 'स्रोत देखें') : review
  const [changed, setChanged] = useState(false)
  const canRefresh = task.action === 'refresh' && business.role !== 'viewer'

  const destination = canRefresh ? '/imports' : bankReview && business.role !== 'viewer' ? '/bank' : '/invoices/' + bill.id

  async function save(action: S['Change']['action'], extra: { note?: string, assignee?: string } = {}) {
    if (changed || busy) return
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
      if (res.status === 409) return setChanged(true)
      if (!res.ok) throw Error()
      pending.current = null
      reload()
    } catch {
      setError('Could not confirm. Retry the same action.')
    } finally { setBusy(false) }
  }

  return <article lang={hindi ? 'hi' : 'en'} aria-label={item.name} className="task" data-buyer={item.id}>
    <div className="decision">
      <div className="buyer-name">
        <span className="initials" aria-hidden="true">{item.name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join('')}</span>
        <div><h2>{item.name}</h2>
          <small>{item.company} · {bill.bill}{bills.length > 1 && ` +${bills.length - 1}`}</small>
          <small>{!item.assignee && business.role !== 'viewer'
            ? tr('Owner', 'मालिक') : member(item.assignee)}</small>
        </div>
      </div>
      <div className="reason" data-action={task.action}><span>{label}</span>
        {task.action === 'promise' && bill.shortfall != null && <small>{tr('Short', 'कमी')}{bill.promise_due && <> · <Day value={bill.promise_due} /></>} · <Amount value={bill.shortfall} /></small>}
      </div>
      <div className="amount"><Amount value={item.amount} /><small>{tr('Still owed', 'कुल बकाया')}</small></div>
      <div className="tools" lang={hindi ? 'hi' : 'en'}>
        {task.priority < 8 && <Link className="primary" aria-label={[actionLabel, item.name, bill.bill].join(' · ')} state={{ fromToday: true }} to={destination}>
          {actionLabel} <ArrowRight size={16} aria-hidden="true" />
        </Link>}
      </div>
    </div>
    <div className="task-footer">
      <small className="source">{tr('Books', 'बही')} · {date(bill.as_of)} <span>{tr('Checked', 'जाँच')} {checked(bill.checked)}</span></small>
      {!detail && <Link aria-label={history + ' · ' + item.name} state={{ fromToday: true }} to={'/buyers/' + item.id}><History size={15} />{history}</Link>}
    </div>
    {business.role !== 'viewer' &&
      <CaseReview item={item} data={data} csrf={csrf} hindi={hindi} />}
    {business.role !== 'viewer' && <details>
      <summary lang={hindi ? 'hi' : 'en'}>{tr('Manage task', 'काम प्रबंधित करें')}</summary>
      <fieldset lang="en" disabled={busy || changed}>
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
      {busy && <p role="status">Saving…</p>}
      {changed && <p role="alert">This task changed. Refresh before continuing. <button onClick={() => location.reload()}>Refresh</button></p>}
      {error && <p role="alert">{error}</p>}
    </details>}
    {detail && <>
      <h3>Outstanding by invoice</h3>
      <p>Current balance after approved entries. Promises and payment claims do not reduce the amount.</p>
      {bills.map(b => <Link className="invoice" state={{ fromToday: true }} key={b.id} to={'/invoices/' + b.id}>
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

type Filter = {
  all: boolean, setAll: (all: boolean) => void
  language?: boolean, setLanguage: (hi: boolean) => void
  lookup: string, setLookup: (text: string) => void
}

export function Today(props: Props & Partial<DirectoryProps> & { filter?: Filter }) {
  const { buyer } = useParams()
  const { pathname, state } = useLocation()
  const navigate = useNavigate()
  const page = pathname.replace(/\/$/, '').slice(1)
  const [localQuery, updateQuery] = useState('')
  const { lookup, setLookup } = props.filter ?? { lookup: localQuery, setLookup: updateQuery }
  const [localAll, updateAll] = useState(false)
  const [localLanguage, updateLanguage] = useState<boolean>()
  const { all: show, setAll: setShow, language, setLanguage } = props.filter ??
    { all: localAll, setAll: updateAll, language: localLanguage, setLanguage: updateLanguage }
  const [status, setStatus] = useState('')
  const [offline, setOffline] = useState(!navigator.onLine)
  const [connection, setConnection] = useState(0)
  const heading = useRef<HTMLHeadingElement>(null)
  const { bid } = props.business
  const query = useQuery({ queryKey: ['today', bid, props.csrf, props.business.role, connection], queryFn: () => load(bid),
    enabled: !offline, retry: false, gcTime: 0, networkMode: 'always', refetchOnReconnect: false,
    refetchOnWindowFocus: true, refetchInterval: 60000 })
  useEffect(() => {
    function update() {
      setOffline(!navigator.onLine)
      // Discard the previous connection's queue before showing actions again.
      if (!navigator.onLine) setConnection(n => n + 1)
    }
    window.addEventListener('offline', update)
    window.addEventListener('online', update)
    return () => { window.removeEventListener('offline', update); window.removeEventListener('online', update) }
  }, [])
  const data = query.isError || offline ? undefined : query.data
  const hindi = language ?? /^(hi$|hi-|hindi|हिन्दी|हिंदी)/i.test(data?.language ?? '')
  const tr = (en: string, hi: string) => hindi ? hi : en
  const all = data?.buyers ?? []
  const active = all.filter(b => b.task.priority < 8)
  const queryText = buyer ? '' : lookup.trim().normalize().toLocaleLowerCase()
  const matches = (value: string) => value.normalize().toLocaleLowerCase().includes(queryText)
  const rows = buyer ? all.filter(b => b.id === buyer)
    : queryText ? all.filter(b => matches(b.name) || b.bills.some(bill => matches(bill.bill)))
    : show ? all : active.slice(0, 3)
  function reload() {
    setStatus('Saved. Updating Today…')
    heading.current?.focus()
    void query.refetch().then(result => setStatus(result.isSuccess ? 'Saved.' : 'Saved. Refresh to see changes.'))
  }
  if (page === 'buyers' || page === 'invoices') {
    return <main className="access today directory">
      <Directory page={page} data={data} directories={props.directories} onFilter={props.onFilter}
        viewer={props.business.role === 'viewer'} />
      {offline ? <p role="alert">Offline. Reconnect to check your books.</p>
        : query.isError ? <p role="alert">{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></p>
        : !data && <LoadingState>Loading {page}…</LoadingState>}
    </main>
  }
  return <main className="access today">
    <div className="line day-title">
      <h1 lang={hindi && !buyer ? 'hi' : 'en'} tabIndex={-1} ref={heading}>{buyer ? 'Buyer history' : hindi ? 'आज' : 'Today'}</h1>
      <div className="page-actions">{data && <span className="day-date"><CalendarDays size={16} /><Day value={data.day} /></span>}<button className="language" lang={hindi ? 'en' : 'hi'} onClick={() => setLanguage(!hindi)}><Languages size={16} />{hindi ? 'English' : 'हिंदी'}</button>
        {!buyer && all.length > 0 && props.business.role !== 'viewer' && <Link className="import-link" to="/imports">{tr('+ Import', '+ आयात करें')}</Link>}</div>
    </div>
    {buyer && (state?.fromToday ? <button className="secondary" onClick={() => void navigate(-1)}>← Back</button>
      : <Link to="/buyers">← Buyers</Link>)}
    <div role="status">{status}</div>
    {offline ? <p role="alert">Offline. Reconnect to review your books. No changes queued.</p>
      : query.isError ? <p role="alert">{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></p>
      : !data ? <LoadingState>Loading Today…</LoadingState>
      : <>
        {!buyer && !all.length && <FirstVisit key={props.business.bid} setupId={props.business.role==='owner' && ['trial','active'].includes(props.business.access_status) ? props.business.bid : undefined} viewer={props.business.role === 'viewer'} hindi={hindi} />}
        {buyer && !rows.length && <p>Buyer unavailable.</p>}
        {(!!rows.length || (!buyer && !!all.length)) && <div className="queue">
          {!buyer && <div className="queue-heading" lang={hindi ? 'hi' : 'en'}>
            {queryText ? <h2 aria-live="polite">{tr('Search results', 'खोज परिणाम')} <span>{rows.length}</span></h2>
              : <div className="queue-views" role="group" aria-label={tr('Buyer list', 'खरीदारों की सूची')}>
                <button aria-pressed={!show} onClick={() => setShow(false)}>{tr('Priorities', 'प्राथमिकताएँ')} <span>{Math.min(3, active.length)}</span></button>
                <button aria-pressed={show} onClick={() => setShow(true)}>{tr('All buyers', 'सभी खरीदार')} <span>{all.length}</span></button>
              </div>}
            <div className="lookup">
              <Search size={16} />
              <input type="search" aria-label={tr('Find a buyer or invoice', 'खरीदार या बिल खोजें')} value={lookup}
                placeholder={hindi ? 'खरीदार या बिल खोजें' : 'Find buyer or invoice'} onChange={event => setLookup(event.target.value)} />
              {lookup && <button aria-label={tr('Clear search', 'खोज हटाएँ')} onClick={() => setLookup('')}><X size={16} /></button>}
            </div>
          </div>}
          {!rows.length && <p className="empty-queue">{queryText ? tr('No matching buyers or invoices.', 'कोई खरीदार या बिल नहीं मिला।') : tr('No reviews due today.', 'आज कोई समीक्षा बाकी नहीं है।')}</p>}
          {rows.map(item => <Row key={[item.id, item.version, buyer, props.business.role].join(':')} {...props} data={data}
            item={item} detail={!!buyer} reload={reload} hindi={hindi} />)}
          {!buyer && !queryText && !show && active.length > 3 &&
            <button className="all-buyers" onClick={() => setShow(true)}>{tr('View all buyers · Reviews due', 'सभी खरीदार · समीक्षा बाकी')} ({active.length})</button>}
        </div>}
        {!buyer && props.business.role !== 'viewer' && <Link to="/bank" state={{ manual: true }}>
          {tr('Manual bank entries', 'मैन्युअल बैंक एंट्री')}
        </Link>}
        {!buyer && props.business.role === 'owner' && <Worker key={props.csrf + bid} bid={bid} csrf={props.csrf} day={data.day} />}
      </>}
  </main>
}
