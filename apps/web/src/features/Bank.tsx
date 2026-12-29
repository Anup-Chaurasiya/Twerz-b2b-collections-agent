import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { Collections } from './Collections'
import { ArrowLeft, ChevronRight, FileUp, PenLine } from 'lucide-react'
import { UnmatchedCredits } from './UnmatchedCredits'
import './bank.css'
import { SessionExpired } from './session'

type S = components['schemas']
type Report = S['BankReport']
type Preview = S['BankPreview']
type Access = { business: S['Business'], csrf: string }

function locked(access: Access) {
  return ['expired', 'pending'].includes(access.business.access_status)
}

async function read<T>(path: string, options?: RequestInit): Promise<T> {
  if (!navigator.onLine) throw Error('Offline. Reconnect and retry.')
  const response = await fetch('/api/v1/' + path, options).catch(() => {
    throw Error('Connection lost. Retry the same action to check the result.')
  })
  if (!response.ok) {
    if (response.status === 401) throw new SessionExpired()
    if ([403, 404].includes(response.status)) throw Error('Access unavailable. Check your business and role.')
    if ([409, 413, 415, 422].includes(response.status)) {
      const { detail } = await response.json().catch(() => ({}))
      throw Error(typeof detail === 'string' ? detail : 'Check the file and refresh the latest balances.')
    }
    throw Error('Could not confirm the result. Retry the same action.')
  }
  return response.json()
}

function useBank<T>(access: Access, path: string) {
  return useQuery({ queryKey: ['bank', access.business.bid, access.csrf, access.business.role, path],
    queryFn: ({ signal }) => read<T>(path, { signal }), retry: false, networkMode: 'always',
    gcTime: 0, refetchOnWindowFocus: false })
}

function post(csrf: string, body: S['Confirmation'] | S['Dismiss']) {
  return { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify(body) }
}

function useAction() {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await work() } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  return { busy, run, error: error && <p role="alert">{error} <button type="button" onClick={() => location.reload()}>Refresh</button></p> }
}

function FileView({ access, preview }: { access: Access, preview: boolean }) {
  const { source } = useParams()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const query = useBank<Preview>(access, 'bank/' + encodeURIComponent(source!) + (preview ? '?preview_only=true' : ''))
  const [key] = useState(() => crypto.randomUUID())
  const { run, busy, error } = useAction()
  const { state } = useLocation()
  const p = query.data
  if (!p || query.isError) return <p role="status">{query.error?.message ?? 'Opening bank file…'} <Link to="/bank">Back to bank</Link></p>
  const blocked = !!p.errors.length || p.rows.some(r => ['missing ID', 'conflict'].includes(r.status))
  const duplicates = p.rows.filter(r => r.status === 'duplicate').length
  const unique = p.rows.filter(r => ['new','existing'].includes(r.status)).length
  return <div className="bank-file">
    <Link to="/bank" state={params.has('row') ? { batch: source, row: params.get('row'), day: state?.day } : null}>← Bank reconciliation</Link>
    <h1>{preview ? 'Check bank file' : 'Bank source'}</h1>
    {preview && <p className="bank-step">2 · Check rows and confirm</p>}
    <p>{p.company} · {p.account} · INR</p>
    <div className="totals"><span>Unique credits<strong>{unique}</strong></span><span>File total<strong>{rupees(p.total)}</strong></span></div>
    <p>{p.rows.length + p.errors.length} rows · {duplicates} duplicate{duplicates === 1 ? '' : 's'} · {p.rows.filter(r => r.status === 'existing').length} previously imported</p>
    {p.rows.some(r => r.status === 'duplicate' || r.status === 'existing') &&
      <p className="bank-hint">Repeated credits count once. Reimporting a file cannot restore reversed receipts.</p>}
    {blocked && <p role="alert">Correct the flagged rows and upload the file again. Totals exclude invalid or conflicting credits.</p>}
    {p.errors.map(e => <p key={e.line}>Row {e.line} · {e.reason}</p>)}
    {p.rows.map(r => <details key={r.line} open={String(r.line) === params.get('row')}>
      <summary className="entry"><span>{r.transaction || 'No transaction ID'}<small>Row {r.line} · {r.status}</small></span>
        <span>{rupees(r.amount)}<small className={r.confidence !== 'strong' ? 'flag' : ''}>{r.confidence}</small></span></summary>
      <div className="extra">Booked {date(r.booked)} · Value {date(r.day)}
        <p>{[r.reference, r.buyer_ref, r.invoice_ref, r.narration].filter(Boolean).join(' · ')}</p>
        <p>{r.reasons.join(' · ')}</p></div>
    </details>)}
    {preview && !locked(access) && !blocked && <>
      <p className="notice">{!p.bound && <>This links {p.account} to {p.company} for future imports. </>}
        Importing adds credits for review. Balances change only after owner verification.</p>
      {access.business.role === 'owner' ? <button disabled={busy} onClick={() => void run(async () => {
        await read('bank/' + p.id + '/commit', post(access.csrf, { request_id: key, preview_hash: p.preview_hash, version: p.version }))
        navigate('/bank', { replace: true })
      })}>{p.bound ? 'Confirm bank import' : 'Link account and import'}</button>
        : <p>Ask the owner to open this preview link to confirm the import.</p>}
      {error}
    </>}
  </div>
}

function Upload({ access, report }: { access: Access, report: Report }) {
  const navigate = useNavigate()
  const [key, setKey] = useState(() => crypto.randomUUID())
  const { run, busy, error } = useAction()
  const companies = [...new Set(report.invoices.map(i => i.company))]
  if (!companies.length) return <Link to="/imports">Import outstanding invoices first</Link>
  return <form className="upload" onChange={() => setKey(crypto.randomUUID())} onSubmit={event => {
    event.preventDefault()
    const values = new FormData(event.currentTarget)
    void run(async () => {
      const file = values.get('file') as File
      if (file.size > 1048576 || !/\.csv$/i.test(file.name)) throw Error('Choose a CSV up to 1 MiB.')
      const p = await read<Preview>('bank?company=' + encodeURIComponent(String(values.get('company'))),
        { method: 'POST', body: file, headers: { 'Content-Type': 'text/csv', 'Idempotency-Key': key, 'X-CSRF-Token': access.csrf } })
      navigate('/bank/' + p.id + '?preview=1')
    })
  }}>
    <h2>1 · Select a bank statement</h2>
    <label>Source company<select name="company" defaultValue={companies.length === 1 ? companies[0] : ''}>
      <option value="">Use saved account link</option>
      {companies.map(c => <option key={c}>{c}</option>)}
    </select></label>
    <label>Bank credits<small>UTF-8 CSV · One account · Up to 1 MiB and 1,000 rows</small>
      <input type="file" name="file" required accept=".csv,text/csv" /></label>
    <details><summary>CSV columns</summary>
      <p>account_ref, external_txn_id, value_date, amount_inr, narration</p>
      <p>Use a stable transaction ID for each credit. Check the account before confirming.</p>
    </details>
    <button disabled={busy}>Preview bank credits</button>{error}
  </form>
}

type Review = { access: Access, report: Report, credit: S['Credit'], reload: () => Promise<unknown> }

function Allocation({ access, report, credit, reload, id }: Review & { id: string }) {
  const { data, error, refetch } = useBank<S['Detail']>(access, 'invoices/' + encodeURIComponent(id))
  if (error || !data) return <p role="status">{error?.message ?? 'Checking invoice…'} {error && <button onClick={() => void refetch()}>Retry invoice</button>}</p>
  if (data.version !== report.version) return <p role="alert">Balances changed. <button onClick={() => void Promise.all([reload(), refetch()])}>Refresh</button></p>
  if (data.id !== id || !data.position.choices[id]) return <p role="alert">Invoice unavailable. Check the selection.</p>
  return <Collections key={data.version} info={data} csrf={access.csrf} role={access.business.role} credit={credit} reload={reload} />
}

function Match(props: Review) {
  const { credit: c, report: r, access, reload } = props
  const choices = r.invoices.filter(i => i.company === c.company && i.opening < c.day && BigInt(i.balance) > 0n)
  const [id, select] = useState(c.state === 'review' && choices.some(i => i.id === c.candidates[0]) ? c.candidates[0] : '')
  const [key, setKey] = useState(() => crypto.randomUUID())
  const { run, busy, error } = useAction()
  return <>
    <label>Verify against invoice<select value={id} onChange={e => select(e.target.value)}>
      <option value="">Choose after checking the source</option>
      {choices.map(i => <option key={i.id} value={i.id}>{i.bill} · {i.buyer} · {rupees(i.balance)}</option>)}
    </select></label>
    {id && <Allocation {...props} key={id} id={id} />}
    {access.business.role === 'owner' && !c.released && !!c.candidates.length && <details>
      <summary>Unrelated transfer? Release this hold</summary>
      <form onSubmit={event => {
        event.preventDefault()
        const reason = String(new FormData(event.currentTarget).get('reason'))
        void run(async () => {
          await read('bank/' + c.id + '/dismiss', post(access.csrf, { reason, version: r.version, request_id: key }))
          await reload()
        })
      }}>
        <label>Why is this unrelated?<input name="reason" maxLength={300} required onChange={() => setKey(crypto.randomUUID())} /></label>
        <button disabled={busy}>Release hold and leave unmatched</button>{error}
      </form>
    </details>}
  </>
}

const groups = [
  ['review', 'For owner review'], ['unmatched', 'Unmatched'],
  ['approved', 'Approved'], ['reversed', 'Reversed'],
] as const

function Manual({ access, report, reload }: { access: Access, report: Report, reload: () => Promise<unknown> }) {
  const query = useBank<S['Queue']>(access, 'today')
  const data = query.data
  if (!data || query.error) return <p role="status">{query.error?.message ?? 'Checking manual credits…'}
    {query.error && <button onClick={() => void query.refetch()}>Retry</button>}</p>
  if (data.business !== access.business.bid || data.revision !== report.version) return <p role="alert">
    Books changed. <button onClick={() => void Promise.all([reload(), query.refetch()])}>Refresh</button>
  </p>
  const manual = data.unmatched.filter(item => !report.credits.some(c =>
    c.account === item.account && c.transaction === item.transaction))
  return <div className="manual-bank">
    <h2>Manual entries</h2>
    <p>Use this for credits missing from a statement. These entries are separate from imported totals.</p>
    <UnmatchedCredits key={data.revision} credits={manual} version={data.revision} csrf={access.csrf}
      canEdit reload={() => void Promise.all([reload(), query.refetch()])} expanded />
  </div>
}

function CreditDetail(props: Review) {
  const { credit: c, report: r, access } = props
  const source = useBank<Preview>(access, 'bank/' + encodeURIComponent(c.batch))
  const row = source.data?.account === c.account && source.data.company === c.company &&
    source.data.rows.find(item => item.line === c.line && item.transaction === c.transaction && item.day === c.day && item.amount === c.amount)
  const invoices = new Map(r.invoices.map(i => [i.id, i]))
  const current = r.as_of === r.today && !locked(access)
  const final = c.state === 'reversed' || c.state === 'approved' || !!c.approved_at
  return <div className="credit-detail">
    <small>{groups.find(([status]) => status === c.state)?.[1]}</small>
    <div className="credit-heading"><h2>{c.transaction}</h2><b>{rupees(c.amount)}</b></div>
    <p>{c.company} · {c.account}</p>
    <div className="payer">
      <Link state={{ day: current ? '' : r.as_of }} to={'/bank/' + c.batch + '?row=' + c.line}>Bank source · Row {c.line}</Link>
      <small>Booked {date(c.booked)} · Value {date(c.day)}</small>
      {source.isPending ? <p>Checking payer evidence…</p> : source.error || !row ?
        <p role="alert">Source unavailable. <button onClick={() => void source.refetch()}>Retry source</button></p> :
        <p>{[row.buyer_ref, row.invoice_ref, row.reference, row.narration].filter(Boolean).join(' · ') || 'No payer reference supplied'}</p>}
      <small>{c.confidence} · {c.reasons.join(' · ')}</small>
    </div>
    {final ? <>
      <h3>{c.state === 'reversed' ? 'Reversed · original allocation' : 'Approved allocation'}</h3>
      {c.approved_at && <p>Approved {checked(c.approved_at)} · Owner {c.approved_by?.slice(0,8)}</p>}
      {c.state === 'reversed' ? <p>Excluded from receipts. Reimporting cannot restore this payment.</p> :
        <p>Unapplied {rupees(c.excess)}</p>}
      {Object.entries(c.splits).map(([id, amount]) => {
        const invoice = invoices.get(id)
        return <Link className="split-link" key={id} to={'/invoices/' + id}>
          {invoice?.bill ?? 'Review invoice'} · {rupees(amount)} {invoice && ' · ' + rupees(invoice.balance) + ' open'} →
        </Link>
      })}
    </> : <>
      {!!c.candidates.length && <p className="bank-hint">{c.released ? 'Bank hold released' : 'Reminders paused for review'} · {c.candidates.map(i => invoices.get(i)?.bill).filter(Boolean).join(', ')}</p>}
      {c.state === 'unmatched' && <p>Leave unallocated until the payer is verified. An equal amount alone is insufficient.</p>}
      {current && row && !source.error && <Match {...props} />}
    </>}
  </div>
}

function Queue({ access }: { access: Access }) {
  const navigate = useNavigate()
  const { state } = useLocation()
  const [panel, open] = useState<'upload' | 'manual' | 'closed' | null>(state?.manual ? 'manual' : null)
  const day = state?.day ?? ''
  const workspace = useRef<HTMLDivElement>(null)
  const focused = useRef(false)
  useEffect(() => {
    if (!focused.current || !workspace.current) return
    focused.current = false
    const target = workspace.current.querySelector<HTMLElement>(state?.credit ? '.bank-review' : '.credit-list')
    target?.focus({ preventScroll: true })
    target?.scrollIntoView?.({block: 'start'})
  }, [state])
  const query = useBank<Report>(access, 'bank' + (day ? '?as_of=' + encodeURIComponent(day) : ''))
  const r = query.data
  if (!r || query.isError) return <p role="status">{query.error?.message ?? 'Checking bank credits…'}
    {query.isError && <button onClick={() => void query.refetch()}>Retry</button>}
    {day && <Link to="/bank">Return to today</Link>}</p>
  const current = r.as_of === r.today && !locked(access)
  const ordered = groups.flatMap(([status]) => r.credits.filter(c => c.state === status))
  const selected = ordered.find(c => c.id === state?.credit || (c.batch === state?.batch && String(c.line) === state?.row))
  const active = selected ?? ordered[0]
  const upload = current && (panel === 'upload' || (!r.credits.length && !panel))
  function changeDay(value: string) {
    open(null)
    navigate('/bank', { state: { day: value }, replace: true })
  }
  return <>
    <div className="bank-title">
      <h1>Bank reconciliation</h1>
      <label>As of<input type="date" max={r.today} value={r.as_of} onChange={e => changeDay(e.target.value)} /></label>
    </div>
    <div className="bank-numbers">
      <span>Imported credits<b>{rupees(r.gross)}</b></span>
      <span>Allocated<b>{rupees(r.allocated)}</b></span>
      <span>Unallocated<b>{rupees(r.unallocated)}</b></span>
      <span>All open principal<b>{rupees(r.principal)}</b></span>
    </div>
    <p className="bank-notes">Reversed {rupees(r.reversed)} · Fees {rupees(r.fees)} · TDS {rupees(r.tds)}</p>
    {locked(access) ? null : current ? <div className="bank-tools">
      <button aria-expanded={upload} onClick={() => open(upload ? 'closed' : 'upload')}><FileUp size={17}/>Import bank file</button>
      <button className="secondary" aria-expanded={panel === 'manual'} onClick={() => open(panel === 'manual' ? null : 'manual')}><PenLine size={16}/>Manual entries</button>
    </div> : <p className="bank-hint">Historical view · Read only <button onClick={() => changeDay('')}>Return to today</button></p>}
    {upload && <Upload access={access} report={r} />}
    {current && panel === 'manual' && <Manual access={access} report={r} reload={query.refetch} />}
    {!!active && <>
      <p className="bank-authority">{current ? 'Operators can prepare allocations. Only an owner can approve them.' : 'Balances as of ' + date(r.as_of)}</p>
      <div ref={workspace} className={'bank-work' + (selected ? ' reviewing' : '')}>
        <div className="credit-list" tabIndex={-1}>
          {groups.map(([status, title]) => {
            const rows = ordered.filter(c => c.state === status)
            return rows.length > 0 && <div key={status}>
              <h2>{title} ({rows.length})</h2>
              {rows.map(c => <button key={c.id} aria-current={active.id === c.id}
                onClick={() => { focused.current = true; open(null); navigate('/bank', { state: { day, credit: c.id }, replace: !!selected }) }}>
                <span>{c.transaction}<small>{date(c.day)} · Row {c.line}</small></span>
                <b>{rupees(c.amount)}</b><ChevronRight size={16}/>
              </button>)}
            </div>
          })}
        </div>
        <div className="bank-review" tabIndex={-1}>
          <button className="back-list" onClick={() => { focused.current = true; changeDay(day) }}><ArrowLeft size={16}/>All credits</button>
          <CreditDetail key={active.id + '/' + r.version + '/' + r.as_of} credit={active} report={r} access={access} reload={query.refetch} />
        </div>
      </div>
    </>}
  </>
}

export function Bank(access: Access) {
  const { source } = useParams()
  const [params] = useSearchParams()
  return <div className="bank">{source ? <FileView key={source} access={access} preview={params.has('preview')} />
    : <Queue access={access} />}</div>
}
