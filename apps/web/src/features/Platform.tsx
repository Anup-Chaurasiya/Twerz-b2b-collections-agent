import { useEffect, useState, type ReactNode } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, Building2, CalendarClock, CheckCheck, ChevronRight, Clock3, Inbox,
  RefreshCw, Search, ShieldCheck, Timer, X,
} from 'lucide-react'
import { AccessEditor } from './AccessEditor'
import { Requests } from './Requests'
import { Brand } from './Frame'
import { day, instant, platformRead, type BusinessAccess, type Dashboard, type Entry } from './platformApi'
import './platform.css'

type Props = { csrf: string, logout: ReactNode, refreshSession: () => void }
type Status = Entry['status'] | 'all' | 'expiring'
type View = 'businesses' | 'requests' | 'security'
const counts = [
  ['all', 'Registered', 'registered'], ['trial', 'On trial', 'trial'], ['active', 'Active', 'active'],
  ['pending', 'Awaiting approval', 'pending'], ['expired', 'Expired', 'expired'],
] as const
const names: Record<string, string> = { pending: 'Pending', trial: 'Trial', active: 'Active', expired: 'Expired' }
const filters = { all: 'All businesses', trial: 'On trial', active: 'Active businesses',
  pending: 'Trial approvals', expired: 'Expired access', expiring: 'Trials ending in 7 days' }
const queryOptions = { retry: false, gcTime: 0, networkMode: 'always', refetchOnWindowFocus: false } as const

function Badge({ entry }: { entry: Entry }) {
  return <span className={'pa-badge ' + entry.status}>{names[entry.status]}</span>
}

function Pager({ offset, total, page }: { offset: number, total: number, page: (offset: number) => void }) {
  return <div className="pa-pager">
    <span>{total ? (offset + 1) + '–' + Math.min(offset + 30, total) + ' of ' + total : '0 results'}</span>
    {(offset > 0 || total > 30) && <>
      <button className="pa-secondary" disabled={!offset} onClick={() => page(offset - 30)}>Previous</button>
      <button className="pa-secondary" disabled={offset + 30 >= total} onClick={() => page(offset + 30)}>Next</button>
    </>}
  </div>
}

function Retry({ reload }: { reload: () => void }) {
  return <div role="alert" className="pa-empty">Couldn’t verify access. Check your connection.
    <button onClick={reload}>Retry</button></div>
}

function History({ business }: { business: BusinessAccess }) {
  function term(kind: string, until: string | null) {
    return names[kind] + (until ? ' · ' + instant(until) : '')
  }
  return <div className="pa-history">
    <h2>Access history</h2>
    {business.history.map(item => <article key={item.version}>
      <small>{instant(item.changed_at)} · v{item.version}</small>
      {item.previous_kind && <div className="pa-previous">From {term(item.previous_kind, item.previous_until)}</div>}
      <strong>{term(item.kind, item.until_at)}</strong>
      <p>{item.reason}</p>
      <small>{!item.actor ? 'System' : item.version === 1 ? 'Registered owner' : 'Administrator'}{item.actor && ' · ' + item.actor}</small>
    </article>)}
  </div>
}

function Detail({ bid, csrf, back, reviewRequest, refreshSession }: Omit<Props, 'logout'> & {
  bid: string, back: () => void, reviewRequest: () => void,
}) {
  const client = useQueryClient()
  const [offset, setOffset] = useState(0)
  const [saved, setSaved] = useState(false)
  const detail = useQuery({
    ...queryOptions, queryKey: ['businessAccess', bid, offset],
    queryFn: ({ signal }) => platformRead<BusinessAccess>('businesses/' + bid + '?offset=' + offset, signal),
  })
  const business = detail.data
  function updated() {
    setSaved(true)
    setOffset(0)
    void client.invalidateQueries({ queryKey: ['platform'] })
    if (!offset) void detail.refetch()
  }
  return <>
    <div className="pa-actions">
      <button className="pa-back" onClick={back}><ArrowLeft size={17}/> Back to businesses</button>
      <button className="pa-secondary" onClick={() => { setSaved(false); void detail.refetch() }}><RefreshCw size={16}/> Refresh</button>
    </div>
    {detail.isError ? <Retry reload={() => void detail.refetch()}/> : detail.isFetching || !business ?
      <p role="status">Checking access…</p> : <>
        <div className="pa-title"><h1>{business.name}</h1><Badge entry={business}/></div>
        <div className="pa-id">Business ID · {business.bid}</div>
        {saved && <p role="status" className="pa-saved"><CheckCheck size={18}/> Access updated.</p>}
        <div className="pa-detail">
          <div className="pa-record">
            <div className="pa-info">
              <div><small>Registered owner</small><b>{business.owner_address}</b><small>{business.owner_id}</small></div>
              <div><small>Registered</small><b>{instant(business.registered_at)}</b></div>
              <div><small>{business.status === 'expired' ? 'Expired' : 'Access ends'}</small>
                <b>{business.until_at ? instant(business.until_at) : 'Awaiting approval'}</b></div>
            </div>
            <History business={business}/>
            <Pager offset={offset} total={business.version} page={setOffset}/>
          </div>
          <AccessEditor business={business} csrf={csrf} updated={updated} reviewRequest={reviewRequest} refreshSession={refreshSession}/>
        </div>
      </>}
  </>
}

export function Platform({ csrf, logout, refreshSession }: Props) {
  const [view, setView] = useState<View>('businesses')
  const [bid, setBid] = useState('')
  const [queueBusiness, setQueueBusiness] = useState('')
  const [status, setStatus] = useState<Status>('all')
  const [offset, setOffset] = useState(0)
  const [search, setSearch] = useState('')
  const [draft, setDraft] = useState('')
  const [order, setOrder] = useState('newest')
  const dashboard = useQuery({
    ...queryOptions, queryKey: ['platform', status, search, order, offset],
    queryFn: ({ signal }) => platformRead<Dashboard>('dashboard?' + new URLSearchParams({
      status, search, ordering: order, offset: String(offset),
    }), signal),
    refetchInterval: 60000,
  })
  const data = dashboard.data
  const remaining = data && Date.parse(data.session_end) - Date.parse(data.as_of)
  useEffect(() => {
    if (remaining === undefined) return
    const timer = window.setTimeout(refreshSession, Math.max(1000, Math.min(remaining + 300, 86400000)))
    return () => window.clearTimeout(timer)
  }, [remaining, refreshSession])
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [bid, view, offset])

  function show(next: View, filter: Status = 'all', target = '') {
    setBid('')
    setView(next)
    setQueueBusiness(target)
    setStatus(filter)
    setOffset(0)
    setSearch('')
    setDraft('')
  }

  const directory = view === 'businesses'
  return <div className="vg-admin">
    <aside className="pa-rail">
      <Brand/>
      <div className="pa-label">Platform admin</div>
      <nav aria-label="Administration">
        <button aria-current={directory && status !== 'pending' && status !== 'expiring' ? 'page' : undefined}
          onClick={() => show('businesses')}><Building2/>Businesses</button>
        <button aria-current={directory && status === 'pending' ? 'page' : undefined}
          onClick={() => show('businesses', 'pending')}><Timer/>Trial approvals<span>{data?.pending}</span></button>
        <button aria-current={directory && status === 'expiring' ? 'page' : undefined}
          onClick={() => show('businesses', 'expiring')}><CalendarClock/>Expiring trials<span>{data?.expiring}</span></button>
        <button aria-current={view === 'requests' ? 'page' : undefined} onClick={() => show('requests')}>
          <Inbox/>Requests<span>{data?.open_requests}</span></button>
        <button aria-current={view === 'security' ? 'page' : undefined} onClick={() => show('security')}><ShieldCheck/>Security</button>
      </nav>
      <div className="pa-account">{logout}</div>
    </aside>
    <main>
      {dashboard.isError ? <Retry reload={() => void dashboard.refetch()}/> :
        bid ? <Detail bid={bid} csrf={csrf} back={() => setBid('')} refreshSession={refreshSession}
          reviewRequest={() => show('requests', 'all', bid)}/> :
        view === 'requests' ? <>
          <h1>Renewal and support</h1>
          {queueBusiness && <button className="pa-back" onClick={() => show('requests')}>All businesses <X size={16}/></button>}
          <Requests key={queueBusiness} csrf={csrf} business={queueBusiness} refreshSession={refreshSession}/>
        </> : view === 'security' ? <>
          <h1>Security</h1>
          {data && <div className="pa-security">
            <h2><ShieldCheck/> Platform administrator</h2>
            <small>Account ID</small><p>{data.administrator}</p>
            <small>Current session</small><p>Second factor verified · Ends {instant(data.session_end)}</p>
            <small>Permissions</small><p>Review registered businesses, manage access periods and answer owner requests.</p>
            <p>Customer invoices, buyers and bank records require separate business membership.</p>
            <a href="/">Return to account</a>
          </div>}
        </> : <>
          <div className="pa-actions">
            <div><h1>Business access</h1>
              <div className="pa-time"><Clock3 size={14}/>{data ? 'Updated ' + instant(data.as_of) : 'Checking access…'}</div>
            </div>
            <button className="pa-secondary pa-refresh" aria-label="Refresh" onClick={() => void dashboard.refetch()} disabled={dashboard.isFetching}>
              <RefreshCw size={16}/><span>Refresh</span></button>
          </div>
          <div className="pa-totals" aria-label="Access overview">
            {counts.map(([filter, label, metric]) => <button key={filter} aria-pressed={filter === status}
              onClick={() => show('businesses', filter)}>
              {label}<strong>{data?.[metric].toLocaleString('en-IN') ?? '–'}</strong>
            </button>)}
          </div>
          <div className="pa-toolbar">
            <h2>{filters[status]}</h2>
            <form role="search" onSubmit={e => { e.preventDefault(); setOffset(0); setSearch(draft.trim()) }}>
              <input type="search" aria-label="Business name or ID" placeholder="Business name or ID" maxLength={120} value={draft}
                onChange={e => { setDraft(e.target.value); if (!e.target.value) { setOffset(0); setSearch('') } }}/>
              <button aria-label="Search"><Search size={18}/></button>
            </form>
            <select aria-label="Sort businesses" value={order} onChange={e => { setOrder(e.target.value); setOffset(0) }}>
              <option value="newest">Newest first</option><option value="oldest">Oldest first</option>
              <option value="name">Name A–Z</option><option value="expiry">Expiry first</option>
            </select>
          </div>
          {search && <button className="pa-back" onClick={() => { setSearch(''); setDraft(''); setOffset(0) }}>Clear “{search}” <X size={16}/></button>}
          {!data ? <p role="status">Loading businesses…</p> : <>
            <div className="pa-list">
              <div className="pa-row pa-columns"><span>Business</span><span>Status</span><span>Registered</span><span>Access ends · IST</span></div>
              {data.entries.map(entry => <button key={entry.bid} className="pa-row" onClick={() => setBid(entry.bid)}>
                <span><b>{entry.name}</b><small>{entry.bid.slice(0, 8)}{entry.renewal_pending && ' · Renewal pending'}</small></span>
                <Badge entry={entry}/>
                <span className="pa-registered">{day(entry.registered_at)}</span>
                <span className="pa-due">{entry.until_at ? day(entry.until_at) : 'Awaiting approval'}
                  {entry.expiring && <small>Within 7 days</small>}</span>
                <ChevronRight size={18}/>
              </button>)}
              {!data.entries.length && <div className="pa-empty">
                <b>{!data.registered ? 'No businesses registered yet' : 'No matching businesses'}</b>
                {(status !== 'all' || search || offset > 0) && <button onClick={() => show('businesses')}>Show all businesses</button>}
              </div>}
            </div>
            <Pager offset={offset} total={data.matches} page={setOffset}/>
          </>}
        </>}
    </main>
  </div>
}
