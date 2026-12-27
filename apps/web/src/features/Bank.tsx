import { useState, type ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { useQuery } from '@tanstack/react-query'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { Collections } from './Collections'

type S = components['schemas']
type Report = S['BankReport']
type Preview = S['BankPreview']
type Access = { business: S['Business'], csrf: string }

async function read<T>(path: string, options?: RequestInit): Promise<T> {
  if (!navigator.onLine) throw Error('Offline. Reconnect and retry.')
  const response = await fetch('/api/v1/' + path, options).catch(() => {
    throw Error('Connection lost. Retry the same action to check the result.')
  })
  if (!response.ok) {
    if ([401, 403, 404].includes(response.status)) throw Error('Access unavailable. Check your business and role.')
    if ([409, 413, 415, 422].includes(response.status)) {
      const { detail } = await response.json().catch(() => ({}))
      throw Error(typeof detail === 'string' ? detail : 'Check the file and refresh the latest balances.')
    }
    throw Error('Could not confirm the result. Retry the same action.')
  }
  return response.json()
}

function useBank<T>(access: Access, path: string) {
  return useQuery({ queryKey: ['bank', access.business.bid, access.csrf, path],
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
  const p = query.data
  if (!p || query.isError) return <p role="status">{query.error?.message ?? 'Opening bank file…'} <Link to="/bank">Back to bank</Link></p>
  const blocked = !!p.errors.length || p.rows.some(r => ['missing ID', 'conflict'].includes(r.status))
  const unique = p.rows.filter(r => ['new','existing'].includes(r.status)).length
  return <>
    <Link to="/bank">← Bank reconciliation</Link>
    <h1>{preview ? 'Check bank file' : 'Bank source'}</h1>
    <p>{p.company} · {p.account} · INR</p>
    <div className="totals"><span>Unique credits<strong>{unique}</strong></span><span>File total<strong>{rupees(p.total)}</strong></span></div>
    <p>{p.rows.length + p.errors.length} rows · {p.rows.filter(r => r.status === 'duplicate').length} duplicates · {p.rows.filter(r => r.status === 'existing').length} previously imported</p>
    {blocked && <p role="alert">Correct the flagged rows and upload the file again. Totals exclude invalid or conflicting credits.</p>}
    {p.errors.map(e => <p key={e.line}>Row {e.line} · {e.reason}</p>)}
    {p.rows.map(r => <details key={r.line} open={String(r.line) === params.get('row')}>
      <summary className="entry"><span>{r.transaction || 'No transaction ID'}<small>Row {r.line} · {r.status}</small></span>
        <span>{rupees(r.amount)}<small className={r.confidence !== 'strong' ? 'flag' : ''}>{r.confidence}</small></span></summary>
      <div className="extra">Booked {date(r.booked)} · Value {date(r.day)}
        <p>{[r.reference, r.buyer_ref, r.invoice_ref, r.narration].filter(Boolean).join(' · ')}</p>
        <p>{r.reasons.join(' · ')}</p></div>
    </details>)}
    {preview && !blocked && <>
      <p className="notice">{!p.bound && <>This links {p.account} to {p.company} for future imports. </>}
        Importing adds credits for review. Balances change only after owner verification.</p>
      {access.business.role === 'owner' ? <button disabled={busy} onClick={() => void run(async () => {
        await read('bank/' + p.id + '/commit', post(access.csrf, { request_id: key, preview_hash: p.preview_hash, version: p.version }))
        navigate('/bank', { replace: true })
      })}>{p.bound ? 'Confirm bank import' : 'Link account and import'}</button>
        : <p>Ask the owner to open this preview link to confirm the import.</p>}
      {error}
    </>}
  </>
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
    <label>Source company<select name="company" defaultValue={companies.length === 1 ? companies[0] : ''}>
      <option value="">Use saved account link</option>
      {companies.map(c => <option key={c}>{c}</option>)}
    </select></label>
    <label>Bank credits<small>UTF-8 CSV · One account · Up to 1 MiB and 1,000 rows</small>
      <input type="file" name="file" required accept=".csv,text/csv" /></label>
    <button disabled={busy}>Preview bank credits</button>{error}
  </form>
}

type Review = { access: Access, report: Report, credit: S['Credit'], reload: () => Promise<unknown> }

function Allocation({ access, report, credit, reload, id }: Review & { id: string }) {
  const { data, error } = useBank<S['Detail']>(access, 'invoices/' + id)
  if (error || !data) return <p>{error?.message ?? 'Checking invoice…'}</p>
  if (data.version !== report.version) return <p role="alert">Balances changed. <button onClick={() => void reload()}>Refresh</button></p>
  return <Collections info={data} csrf={access.csrf} role={access.business.role} credit={credit} reload={reload} />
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
    {!c.released && !!c.candidates.length && <details>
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

// Avoid fetching every suggested invoice on a large statement. Retain the
// confirmation key and any edits when the owner folds a row and returns.
function CreditRow({ credit, children }: { credit: S['Credit'], children: ReactNode }) {
  const [visited, visit] = useState(false)
  return <details onToggle={event => { if (event.currentTarget.open) visit(true) }}>
    <summary className="entry"><span>{credit.transaction}<small>{credit.company} · {date(credit.day)}</small></span>
      <span>{rupees(credit.amount)}<small className={credit.state === 'unmatched' ? 'flag' : ''}>
        {credit.approved_at ? credit.state : credit.confidence}
      </small></span>
    </summary>
    {visited && children}
  </details>
}

function Queue({ access }: { access: Access }) {
  const [day, choose] = useState('')
  const query = useBank<Report>(access, 'bank' + (day ? '?as_of=' + day : ''))
  const r = query.data
  if (!r || query.isError) return <p role="status">{query.error?.message ?? 'Checking bank credits…'}
    {query.isError && <button onClick={() => { choose(''); void query.refetch() }}>Retry</button>}</p>
  const current = r.as_of === r.today
  const invoices = new Map(r.invoices.map(i => [i.id, i]))
  return <>
    <h1>Bank reconciliation</h1>
    <label>As of<input type="date" max={r.today} value={r.as_of} onChange={e => choose(e.target.value)} /></label>
    <div className="totals">
      <span>Imported credits<strong>{rupees(r.gross)}</strong></span>
      <span>Allocated<strong>{rupees(r.allocated)}</strong></span>
      <span>Unallocated<strong>{rupees(r.unallocated)}</strong></span>
      <span>All open principal<strong>{rupees(r.principal)}</strong></span>
    </div>
    <p>Reversed {rupees(r.reversed)}<br />Noncash deductions · Fees {rupees(r.fees)} · TDS {rupees(r.tds)}</p>
    {current ? <details open={!r.credits.length}><summary>Import bank file</summary><Upload access={access} report={r} /></details>
      : <button onClick={() => choose('')}>Return to today</button>}
    {['review','unmatched','approved','reversed'].map(state => {
      const rows = r.credits.filter(c => c.state === state)
      if (!rows.length) return null
      return <section key={state}>
        <h2>{{review: 'For owner review', unmatched: 'Unmatched', approved: 'Approved', reversed: 'Reversed'}[state]} ({rows.length})</h2>
        {rows.map(c => <CreditRow key={c.id + r.version} credit={c}>
          <div className="extra">
            {c.account} · Booked {date(c.booked)}
            <Link to={'/bank/' + c.batch + '?row=' + c.line}>Bank source · Row {c.line}</Link>
            <p>{c.reasons.join(' · ')}</p>
            {c.approved_at ? <>
              <p>Approved {checked(c.approved_at)} · Owner {c.approved_by?.slice(0,8)} · Unapplied {rupees(c.excess)}</p>
              {Object.entries(c.splits).map(([id, amount]) => <Link key={id} to={'/invoices/' + id}>
                {invoices.get(id)?.bill} · {rupees(amount)} · {rupees(invoices.get(id)?.balance ?? '0')} open →</Link>)}
            </> : <>
              {!!c.candidates.length && <p className="notice">{c.released ? 'Bank hold released' : 'Reminders paused for review'} · {c.candidates.map(i => invoices.get(i)?.bill).join(', ')}</p>}
              {current && access.business.role === 'owner' && <Match access={access} report={r} credit={c} reload={query.refetch} />}
            </>}
          </div>
        </CreditRow>)}
      </section>
    })}
  </>
}

export function Bank(access: Access) {
  const { source } = useParams()
  const [params] = useSearchParams()
  return <div className="bank">{source ? <FileView key={source} access={access} preview={params.has('preview')} />
    : <Queue access={access} />}</div>
}
