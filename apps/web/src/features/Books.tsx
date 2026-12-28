import { Review } from './Review'
import { Results } from './Results'
import { Mail } from './Mail'
import { useState } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { Link, useMatch, useNavigate, useParams } from 'react-router'
import { Bank } from './Bank'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { Collections } from './Collections'
import { Issues } from './Issues'
import './books.css'

type Schema = components['schemas']
type Access = { business: Schema['Business'], csrf: string }
type Preview = Schema['Preview']
type Columns = Schema['Columns']
type Upload = { file: File, columns: Columns, key: string }
type Decision = Schema['Decision']

const labels: Record<string, string> = {
  source_company: 'Source company', buyer_ref: 'Buyer reference', invoice_ref: 'Bill number',
  issued_on: 'Issue date', due_on: 'Due date', original_inr: 'Original amount (₹)',
  open_inr: 'Outstanding (₹)', as_of: 'Books as of',
  new: 'New', unchanged: 'Unchanged', duplicate: 'Duplicate', missing: 'Missing',
  difference: 'Difference', keep: 'Kept recorded balance', correct: 'Opening corrected',
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  if (!navigator.onLine) throw new Error('Offline. Reconnect and retry. No changes are queued.')
  let response: Response
  try {
    response = await fetch('/api/v1/' + path, options)
  } catch {
    throw new Error('Connection lost. Retry the same action to check the result.')
  }
  if (!response.ok) {
    if ([401, 403, 404].includes(response.status)) throw new Error('Access unavailable. Check your business and sign in again.')
    if (response.status === 409) throw new Error('Books changed or the file is older. Refresh and preview the latest export.')
    if ([413, 415, 422].includes(response.status)) {
      const data = await response.json().catch(() => null)
      throw new Error(typeof data?.detail === 'string' ? data.detail : 'Check the file and mapping.')
    }
    throw new Error('Could not verify the result. Retry the same action.')
  }
  return response.json()
}

function post(csrf: string, body: Schema['Confirmation'] | Decision): RequestInit {
  return { method: 'POST', headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

function Loading({ query }: { query: UseQueryResult }) {
  return query.isError ? <div role="alert">{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></div>
    : <p role="status">Checking books…</p>
}

function useBooks<T>(business: string, path: string) {
  return useQuery<T>({ queryKey: ['books', business, path], gcTime: 0, retry: false,
    networkMode: 'always', refetchOnWindowFocus: !path.startsWith('invoices/'), queryFn: ({ signal }) => request<T>(path, { signal }) })
}

function History({ bid }: { bid: string }) {
  const [before, setBefore] = useState<number>()
  const query = useBooks<Schema['Summary'][]>(bid, before ? 'imports?before=' + before : 'imports')
  const batches = query.data
  return <div className="history">
    <h2>Import history</h2>
    {!batches || query.isError ? <Loading query={query} /> : <>
      {!batches.length && <p>{before ? 'No older imports.' : 'Confirmed imports will appear here.'}</p>}
      {batches.map(b => <Link className="entry" to={'/imports/' + b.id} key={b.id}>
        <span>{b.company} · {date(b.as_of)}<small>Confirmed {checked(b.checked)}</small></span>
        <span>{rupees(b.tracked_total)}<small>{b.differences ? b.differences + ' flagged' : 'No differences'}</small></span>
      </Link>)}
      {before && <button className="secondary" onClick={() => setBefore(undefined)}>Latest</button>}
      {batches.length === 25 && <button className="secondary" onClick={() => setBefore(batches.at(-1)?.version)}>Older imports</button>}
    </>}
  </div>
}

function Report({ report: p, confirmed }: { report: Preview, confirmed: boolean }) {
  const flagged = p.rows.filter(r => ['difference', 'missing'].includes(r.status)).length
  const additions = p.rows.filter(r => r.status === 'new').length
  const duplicates = p.rows.filter(r => r.status === 'duplicate').length
  return <>
    <h1>{confirmed ? 'Confirmed import' : 'Verify invoices'}</h1>
    <p>{p.company} · Books as of {date(p.as_of)} · INR</p>
    <div className="totals">
      <span>File total <strong>{rupees(p.file_total)}</strong></span>
      <span>{confirmed ? 'Tracked at confirmation' : 'Tracked after import'} <strong>{rupees(p.tracked_total)}</strong></span>
    </div>
    <p>{p.rows.filter(r => r.line).length} file rows · {additions} new · {duplicates} duplicates · {flagged} flagged</p>
    {!!duplicates && <p>Exact duplicates count once in the file total.</p>}
    {!!flagged && <p className="notice">Changed and missing invoices keep their recorded balances. Review them after confirmation. No payment is recorded.</p>}
    <div className="line captions"><span>Bill / buyer</span><span>Result</span><span>File open</span><span>Tracked</span></div>
    {p.rows.map(r => <details key={r.invoice + '/' + r.line}>
      <summary className="line">
        <span>{r.facts.bill}<small>Buyer {r.facts.buyer}</small></span>
        <span className={['missing', 'difference'].includes(r.status) ? 'flag' : ''}>{labels[r.status]}</span>
        <span>{r.line ? rupees(r.facts.principal) : '—'}</span>
        <span>{r.status === 'duplicate' ? '—' : rupees((r.current ?? r.facts).principal)}</span>
      </summary>
      <div className="extra">
        {r.line ? 'Row ' + r.line : 'Recorded bill'} · Issued {date(r.facts.issued)} · Due {date(r.facts.due)} · Original {rupees(r.facts.original)}
        {r.status === 'difference' && r.current && <p>Recorded · Issued {date(r.current.issued)} · Due {date(r.current.due)} · Original {rupees(r.current.original)}</p>}
        {confirmed && <Link to={'/invoices/' + r.invoice}>Open invoice →</Link>}
      </div>
    </details>)}
  </>
}

function ImportForm({ business, csrf }: Access) {
  const navigate = useNavigate()
  const [draft, setDraft] = useState<Upload>()
  const [issues, setIssues] = useState<Schema['Problem'][]>([])
  const [preview, setPreview] = useState<{ data: Preview, key: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const headers = { 'Content-Type': 'text/csv', 'X-CSRF-Token': csrf }
  function reset() {
    setDraft(undefined)
    setPreview(undefined)
    setIssues([])
    setError('')
  }
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await action() } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function choose(file: File) {
    reset()
    if (!/\.csv$/i.test(file.name) || file.size > 1048576) throw new Error('Choose a CSV file up to 1 MiB.')
    const columns = await request<Columns>('imports/columns', { method: 'POST', headers, body: file })
    setDraft({ file, columns, key: crypto.randomUUID() })
  }
  async function verify({ columns, file, key }: Upload) {
    const result = await request<Preview | Schema['Invalid']>('imports', { method: 'POST', body: file,
      headers: { ...headers, 'Idempotency-Key': key, 'X-Columns': columns.mapping.join(',') } })
    if ('errors' in result) return setIssues(result.errors)
    setPreview({ data: result, key: crypto.randomUUID() })
  }
  async function confirm(data: Preview, key: string) {
    await request('imports/' + data.id + '/commit', post(csrf, {
      request_id: key, preview_hash: data.preview_hash, version: data.version,
    }))
    navigate('/imports/' + data.id)
  }
  const mapping = draft?.columns.mapping ?? []
  const mapped = !mapping.includes(-1) && new Set(mapping).size === mapping.length
  return <>
    {preview && draft ? <>
      <Report report={preview.data} confirmed={false} />
      <div className="actions">
        <button className="secondary" disabled={busy} onClick={() => {
          setPreview(undefined)
          setError('')
          setDraft({ ...draft, key: crypto.randomUUID() })
        }}>Back to mapping</button>
        <button disabled={busy} onClick={() => void run(() => confirm(preview.data, preview.key))}>Confirm import</button>
      </div>
    </> : draft ? <>
      <h1>Map columns</h1>
      <p>{draft.file.name} · {draft.columns.saved ? 'Saved mapping applied' : 'Match each field once'}</p>
      <div className="mapping">{draft.columns.fields.map((field, i) =>
        <label key={field}>{labels[field]}
          <select disabled={busy} value={mapping[i]} onChange={event => {
            const next = mapping.slice()
            next[i] = Number(event.target.value)
            setDraft({ ...draft, key: crypto.randomUUID(), columns: { ...draft.columns, mapping: next } })
            setIssues([])
            setError('')
          }}>
            <option value={-1}>Choose column</option>
            {draft.columns.headers.map((h, index) => <option key={h} value={index}>{h}</option>)}
          </select>
        </label>)}</div>
      {!mapped && <p>Choose a different source column for each field.</p>}
      {!!issues.length && <div role="alert">Correct the file and upload it again.
        <ul>{issues.map(e => <li key={e.line}>Row {e.line} · {e.reason}</li>)}</ul>
      </div>}
      <div className="actions">
        <button disabled={busy} className="secondary" onClick={reset}>Change file</button>
        <button disabled={busy || !mapped} onClick={() => void run(() => verify(draft))}>Preview invoices</button>
      </div>
    </> : <>
      <h1>Invoice imports</h1>
      {business.role !== 'viewer' && <div className="upload">
        <label>Outstanding invoices
          <small>UTF-8 CSV · Up to 1 MiB and 1,000 rows · One company and books date</small>
          <input type="file" accept=".csv,text/csv" disabled={busy} onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void run(() => choose(file))
          }} />
        </label>
      </div>}
    </>}
    {busy && <p role="status">Checking import…</p>}
    {error && <p role="alert">{error}</p>}
    {!draft && <History bid={business.bid} />}
  </>
}

function Batch({ bid, id }: { bid: string, id: string }) {
  const query = useBooks<Preview>(bid, 'imports/' + encodeURIComponent(id))
  if (!query.data || query.isError) return <Loading query={query} />
  return <Report report={query.data} confirmed />
}

function Invoice({ business, csrf, id }: Access & { id: string }) {
  const path = 'invoices/' + encodeURIComponent(id)
  const query = useBooks<Schema['Detail']>(business.bid, path)
  const [pending, setPending] = useState<Decision>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const info = query.data
  if (!info || query.isError) return <Loading query={query} />
  const bill = info.current
  const latest = info.history[0]
  const flagged = !latest.decision && ['difference', 'missing'].includes(latest.status)
  async function decide(action: Decision['action'], version: number) {
    const body = pending?.action === action && pending.version === version ? pending
      : { action, version, batch: latest.batch, request_id: crypto.randomUUID() }
    setPending(body)
    setBusy(true)
    setError('')
    try {
      await request(path + '/review', post(csrf, body))
      await query.refetch()
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  return <>
    <h1>{bill.bill}</h1>
    <p>Buyer {bill.buyer} · {info.company} · Business date {date(info.business_date)}</p>
    <div className="totals">
      <span>Outstanding<strong>{rupees(bill.principal)}</strong></span>
      <span>Original<strong>{rupees(bill.original)}</strong></span>
    </div>
    <p>Issued {date(bill.issued)} · Due {date(bill.due)}</p>
    <p>CSV opening v{info.opening_version} · {date(info.as_of)}<br />Last checked {checked(info.last_checked)}</p>
    {business.simulated_mail && business.role === 'owner' && <Mail key={'mail-' + info.id + info.version} invoice={info.id} version={info.version} csrf={csrf} reload={query.refetch} />}
    {business.role !== 'viewer' && <Review enabled={business.review_enabled} key={'review-' + business.review_enabled + info.id + info.version} info={info} csrf={csrf} reload={query.refetch} />}
    <Issues key={'issues-' + info.id + info.version} info={info} role={business.role} csrf={csrf} reload={query.refetch} />
    <Collections key={info.version} info={info} role={business.role} csrf={csrf} reload={query.refetch} />
    {flagged && <div className="notice">
      <h2>Review difference</h2>
      <p>{latest.reported ? <>File shows {rupees(latest.reported.principal)} open of {rupees(latest.reported.original)}.
        Issued {date(latest.reported.issued)}, due {date(latest.reported.due)}.</> : 'Missing from the latest file.'} No payment recorded.</p>
      {business.role !== 'viewer' && <button disabled={busy} onClick={() => void decide('keep', info.version)}>Keep recorded details</button>}
      {business.role === 'owner' && !info.position.history.length && latest.reported && latest.as_of === info.as_of &&
        <details><summary>Correct the opening</summary>
          <p>Only confirm a source error on the opening date. This replaces the opening details with the file values and preserves the previous version.</p>
          <button disabled={busy} onClick={() => void decide('correct', info.version)}>Confirm opening correction</button>
        </details>}
    </div>}
    {error && <p role="alert">{error} <button onClick={() => void query.refetch()}>Refresh</button></p>}
    <h2>Source history</h2>
    {info.history.map(row => <Link className="entry" to={'/imports/' + row.batch} key={row.batch}>
      <span>{date(row.as_of)}<small>{checked(row.checked)}</small></span>
      <span>{row.reported ? rupees(row.reported.principal) : '—'}<small>{labels[row.decision ?? row.status]}</small></span>
    </Link>)}
  </>
}

export function Books(props: Access) {
  const { batch, invoice } = useParams()
  const bank = useMatch('/bank/:source?')
  const results = useMatch('/results')
  return <main className="access books">
    <header><span>VasooliGuard</span><a href="/">Account</a></header>
    <nav><Link to="/today">Today</Link>{(batch || invoice || bank) && <Link to="/imports">← Imports</Link>}
      {results && <Link to="/imports">Imports</Link>}
      {!results && props.business.results_enabled && props.business.role === 'owner' && <Link to="/results">Results</Link>}
      {!bank && props.business.role !== 'viewer' && <Link to="/bank">Bank</Link>} {props.business.name} · {props.business.role}</nav>
    {results ? props.business.results_enabled && props.business.role === "owner" && <Results key={props.business.bid + props.csrf} bid={props.business.bid} csrf={props.csrf} /> : bank ? <Bank key={props.business.bid + props.csrf} {...props} /> : invoice ? <Invoice key={invoice} {...props} id={invoice} /> : batch
      ? <Batch bid={props.business.bid} id={batch} /> : <ImportForm {...props} />}
  </main>
}
