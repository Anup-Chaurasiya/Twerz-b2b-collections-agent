import { CloudUpload, FileSpreadsheet } from 'lucide-react'
import { ColumnGuide, InvoiceTemplate } from './InvoiceTemplate'
import { Amount, Day, LoadingState, Recovery } from './Frame'
import { Review } from './Review'
import { Results } from './Results'
import { Mail } from './Mail'
import { useEffect, useRef, useState } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import { Link, useLocation, useMatch, useNavigate, useParams } from 'react-router'
import { BillComparison } from './TallyPreview'
import { Tally } from './Tally'
import { Bank } from './Bank'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'
import { Collections } from './Collections'
import { Issues } from './Issues'
import { SessionExpired } from './session'
import './books.css'
import './case-work.css'
import './imports.css'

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

class StaleBooks extends Error {}
class UncertainResult extends Error {}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  if (!navigator.onLine) throw new Error('Offline. Reconnect and retry. No changes are queued.')
  let response: Response
  try {
    response = await fetch('/api/v1/' + path, options)
  } catch {
    throw new UncertainResult('Connection lost. Retry the same action to check the result.')
  }
  if (!response.ok) {
    if (response.status === 401) throw new SessionExpired()
    if ([403, 404].includes(response.status)) throw new Error('Access unavailable. Check your business and sign in again.')
    if (response.status === 409) throw new StaleBooks('Books changed or the file is older. Refresh and preview the latest export.')
    if ([413, 415, 422].includes(response.status)) {
      const data = await response.json().catch(() => null)
      throw new Error(typeof data?.detail === 'string' ? data.detail : 'Check the file and mapping.')
    }
    throw new UncertainResult('Could not verify the result. Retry the same action.')
  }
  return response.json().catch(() => { throw new UncertainResult('Could not read the response. Retry the same action.') })
}

function post(csrf: string, body: Schema['ImportConfirmation'] | Decision): RequestInit {
  return { method: 'POST', headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

function Loading({ query }: { query: UseQueryResult }) {
  return query.isError ? <div role="alert">{query.error.message} <button onClick={() => void query.refetch()}>Retry</button></div>
    : <LoadingState>Checking books…</LoadingState>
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
  const [exceptions, setExceptions] = useState(false)
  const flagged = p.rows.filter(r => ['difference', 'missing'].includes(r.status)).length
  const additions = p.rows.filter(r => r.status === 'new').length
  const count = p.rows.filter(r => r.line).length
  const duplicates = p.rows.filter(r => r.status === 'duplicate').length
  const rows = exceptions ? p.rows.filter(r => ['difference', 'missing', 'duplicate'].includes(r.status)) : p.rows
  return <>
    <h1 tabIndex={-1}>{confirmed ? 'Confirmed import' : 'Verify invoices'}</h1>
    <p>{p.source === 'daily-xml-v1' ? 'TallyPrime · ' : p.source && <>Mock Tally · {p.source} · </>}{p.company} · Books as of {date(p.as_of)} · INR</p>
    <div className="totals">
      <span>{p.source ? 'Snapshot total' : 'File total'} <strong>{rupees(p.file_total)}</strong></span>
      <span>{confirmed ? 'Tracked at confirmation' : 'Tracked after import'} <strong>{rupees(p.tracked_total)}</strong></span>
    </div>
    <p>{count} file {count === 1 ? 'row' : 'rows'} · {additions} new · {duplicates} {duplicates === 1 ? 'duplicate' : 'duplicates'} · {flagged} flagged</p>
    {p.source === 'daily-xml-v1' && <div className="snapshot">
      <h2>Compare by buyer</h2>
      <BillComparison report={{ rows: p.rows, cancelled: p.cancelled ?? [], csv_overlap: p.csv_matches ?? [], conflicts: [] }} />
    </div>}
    {!!duplicates && <p>Exact duplicates count once in the file total.</p>}
    {!!flagged && <p className="notice">Changed and missing invoices keep their recorded balances. Review them after confirmation. No payment is recorded.</p>}
    {flagged + duplicates > 0 && <button className="secondary" aria-pressed={exceptions}
      onClick={() => setExceptions(!exceptions)}>{exceptions ? 'Show all rows' : 'Show only flags and duplicates'}</button>}
    <div className="line captions"><span>Bill / buyer</span><span>Result</span><span>File open</span><span>Tracked</span></div>
    {rows.map(r => <details key={r.invoice + '/' + r.line}>
      <summary className="line">
        <span>{r.facts.bill}<small>Buyer {r.facts.buyer} · {r.line ? 'Row ' + r.line : 'Absent from file'}</small></span>
        <span className={'row-state ' + r.status}>{p.cancelled?.includes(r.invoice) ? 'Cancelled' : labels[r.status]}</span>
        <span>{r.line ? rupees(r.facts.principal) : '—'}</span>
        <span>{r.status === 'duplicate' ? '—' : rupees((r.current ?? r.facts).principal)}</span>
      </summary>
      <div className="extra">
        {r.line ? 'File' : 'Recorded bill'} · Issued {date(r.facts.issued)} · Due {date(r.facts.due)} · Original {rupees(r.facts.original)}
        {r.status === 'difference' && r.current && <p>Recorded · Issued {date(r.current.issued)} · Due {date(r.current.due)} · Original {rupees(r.current.original)}</p>}
        {confirmed && <Link to={'/invoices/' + r.invoice}>Open invoice →</Link>}
      </div>
    </details>)}
  </>
}


function Steps({ step }: { step: number }) {
  return <ol className="import-steps" aria-label="Import progress">
    {['File', 'Map', 'Review', 'Confirm'].map((label, i) =>
      <li key={label} aria-current={i === step ? 'step' : undefined} className={i <= step ? 'reached' : ''}>
        <span aria-hidden="true">{i < step ? '✓' : i + 1}</span>{label}
      </li>)}
  </ol>
}

function ImportForm({ business, csrf }: Access) {
  const navigate = useNavigate()
  const [linkedBatch, setLinkedBatch] = useState<string>()
  const [dragging, setDragging] = useState(false)
  const [draft, setDraft] = useState<Upload>()
  const [issues, setIssues] = useState<Schema['Problem'][]>([])
  const [preview, setPreview] = useState<{ data: Preview, key: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [outcome, setOutcome] = useState<'unknown' | 'stale'>()
  const panel = useRef<HTMLDivElement>(null)
  const step = preview ? 2 : draft ? 1 : 0
  useEffect(() => {
    panel.current?.querySelector('h1')?.focus({ preventScroll: true })
    if (panel.current && panel.current.getBoundingClientRect().top < 0) window.scrollTo(0, 0)
  }, [step])
  useEffect(() => {
    if (error || issues.length) panel.current?.querySelector<HTMLElement>('[role=alert]')?.focus()
  }, [issues, error])
  const headers = { 'Content-Type': 'text/csv', 'X-CSRF-Token': csrf }
  function reset() {
    setOutcome(undefined)
    setDraft(undefined)
    setPreview(undefined)
    setIssues([])
    setError('')
  }
  async function run(action: () => Promise<void>) {
    setBusy(true)
    setIssues([])
    setError('')
    try { await action() } catch (e) {
      if (preview && e instanceof StaleBooks) setOutcome('stale')
      if (preview && e instanceof UncertainResult) setOutcome('unknown')
      setError((e as Error).message)
    }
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
      request_id: key, link_csv: linkedBatch === data.id, preview_hash: data.preview_hash, version: data.version,
    }))
    if (panel.current) navigate('/imports/' + data.id)
  }
  const mapping = draft?.columns.mapping ?? []
  async function checkBatch(id: string) {
    try {
      await request<Preview>('imports/' + id)
    } catch (error) {
      if (error instanceof SessionExpired) throw error
      throw new Error('Could not verify confirmation. Check your connection and access, then retry the same confirmation.')
    }
    if (panel.current) navigate('/imports/' + id)
  }
  const problems = mapping.map(column => column < 0 ? 'Choose a column'
    : mapping.indexOf(column) !== mapping.lastIndexOf(column) ? 'Column used twice' : '')
  const mapped = !problems.some(Boolean)
  return <div ref={panel}>
    {business.role !== 'viewer' && <Steps step={step} />}
    {preview ? <>
      <Report report={preview.data} confirmed={false} />
      {!!preview.data.csv_matches?.length && <label className="tally tally-confirm">
        <input type="checkbox" disabled={busy || !!outcome} checked={linkedBatch === preview.data.id}
          onChange={e => setLinkedBatch(e.target.checked ? preview.data.id : undefined)} />
        I checked the company, ledger IDs, financial years and bill numbers against the existing CSV openings.
      </label>}
      {outcome === 'unknown' && <p className="notice">Confirmation uncertain. Check the batch or retry Confirm import with the same request. Avoid uploading again.
        <button className="secondary" disabled={busy} onClick={() => void run(() => checkBatch(preview.data.id))}>Check batch</button></p>}
      <div className="actions">
        <button className="secondary" disabled={busy || outcome === 'unknown'} onClick={() => {
          setOutcome(undefined)
          setPreview(undefined)
          setError('')
          if (draft) setDraft({ ...draft, key: crypto.randomUUID() })
        }}>{draft ? 'Back to mapping' : 'Back to imports'}</button>
        <button disabled={busy || outcome === 'stale' || (!!preview.data.csv_matches?.length && linkedBatch !== preview.data.id)} onClick={() => void run(() => confirm(preview.data, preview.key))}>Confirm import</button>
      </div>
    </> : draft ? <>
      <h1 tabIndex={-1}>Map columns</h1>
      <p>{draft.file.name} · {draft.columns.saved ? 'Saved mapping applied' : 'Match each field once'}</p>
      <div className="mapping">{draft.columns.fields.map((field, i) =>
        <label key={field}>{labels[field]}
          <select aria-label={labels[field]} aria-invalid={!!problems[i]} aria-describedby={problems[i] ? 'issue-' + i : undefined} disabled={busy} value={mapping[i]} onChange={event => {
            const next = mapping.slice()
            next[i] = Number(event.target.value)
            setDraft({ ...draft, key: crypto.randomUUID(), columns: { ...draft.columns, mapping: next } })
            setIssues([])
            setError('')
          }}>
            <option value={-1}>Choose column</option>
            {draft.columns.headers.map((h, index) => <option key={h} value={index}>{h}</option>)}
          </select>
          {problems[i] && <small id={'issue-' + i}>{problems[i]}</small>}
        </label>)}</div>
      {!mapped && <p>Choose a different source column for each field.</p>}
      {!!issues.length && <div className="import-errors" tabIndex={-1} role="alert">Check the mapping or correct the CSV and choose Change file.
        <ul>{issues.map(e => <li key={e.line}>Row {e.line} · {e.reason}</li>)}</ul>
      </div>}
      <div className="actions">
        <button disabled={busy} className="secondary" onClick={reset}>Change file</button>
        <button disabled={busy || !mapped} onClick={() => void run(() => verify(draft))}>Preview invoices</button>
      </div>
    </> : <>
      <h1 tabIndex={-1}>Invoice imports</h1>
      {business.role === 'viewer' ? <p>Read-only access. An owner or operator can import invoices.</p> : <>
        <p>Upload outstanding bills for one company and one books date. You’ll review the totals before saving.</p>
        <div className="import-intro">
          <div className="dropzone" data-dragging={dragging}
            onDragOver={event => { event.preventDefault(); if (!busy) setDragging(true) }}
            onDragLeave={event => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
            }}
            onDrop={event => {
              event.preventDefault()
              setDragging(false)
              if (busy) return
              const files = event.dataTransfer.files
              if (files.length !== 1) return setError('Choose one CSV file at a time.')
              void run(() => choose(files[0]))
            }}>
            <CloudUpload size={32} strokeWidth={1.6} />
            <h2>Drop your CSV here</h2>
            <small id="file-limit">UTF-8 CSV · Up to 1 MiB and 1,000 rows</small>
            <label className="pick-file">
              <input type="file" aria-label="Outstanding invoices" aria-describedby="file-limit" accept=".csv,text/csv" disabled={busy} onChange={event => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) void run(() => choose(file))
              }} />
              {busy ? 'Checking file…' : 'Choose CSV file'}
            </label>
          </div>
          <aside>
            <FileSpreadsheet size={23} />
            <h2>Invoice template</h2>
            <p>Use YYYY-MM-DD dates and amounts in rupees, such as 80000.00. You can match different column names next.</p>
            <InvoiceTemplate compact />
            <details><summary>Required columns</summary><ColumnGuide /></details>
          </aside>
        </div>
        {business.daily_xml && business.role === 'owner' &&
          <DailyBooks business={business} csrf={csrf} onReview={data => setPreview({ data, key: crypto.randomUUID() })} />}
        {business.tally_fixture && business.role === 'owner' && business.access_status === 'existing' && <Tally business={business} csrf={csrf} />}
      </>}
    </>}
    {busy && <p role="status">{preview ? 'Checking confirmation…' : draft ? 'Checking invoices…' : 'Reading columns…'}</p>}
    {error && <p tabIndex={-1} role="alert">{error}</p>}
    {!draft && <History bid={business.bid} />}
  </div>
}

function Batch({ bid, id }: { bid: string, id: string }) {
  const query = useBooks<Preview>(bid, 'imports/' + encodeURIComponent(id))
  if (!query.data || query.isError) return <Loading query={query} />
  return <>
    <Link to="/imports">← Imports</Link>
    <Steps step={3} />
    <Report key={id} report={query.data} confirmed />
  </>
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
  const mail = business.simulated_mail && business.access_status === 'existing' && business.role === 'owner'
  const context = [business.bid, business.role, info.id, info.version].join('/')
  const held = info.issue_hold || info.position.bank_hold || info.position.held || info.position.blockers.length > 0
  const flagged = latest && !latest.decision && ['difference', 'missing'].includes(latest.status)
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
    <div className="case-head">
      <div className="case-title">
        <div><h1>{bill.bill}</h1><b>{bill.buyer}</b></div>
        <div>Still owed<b><Amount value={bill.principal} /></b></div>
      </div>
      <div className="case-meta">
        <span>Due <Day value={bill.due} /></span>
        <span>Opening balance · {date(info.as_of)}</span>
        {(!latest || flagged) && <b>{latest ? 'Check source' : 'Source history unavailable'}</b>}
        {held ? <b>Buyer on hold</b> : <span>No hold reported</span>}
      </div>
      <nav aria-label="Invoice sections">
        {['Payments', 'Proof', ...(business.role === 'viewer' ? [] : ['Replies']), ...(mail ? ['Mail'] : []), 'Sources'].map(label =>
          <button key={label} onClick={event => {
            const target = document.getElementById('case-' + label)
            const header = event.currentTarget.closest('.case-head')!
            const height = getComputedStyle(header).position === 'sticky' ? header.getBoundingClientRect().height : 0
            if (target) {
              target.style.scrollMarginTop = (height + 12) + 'px'
              target.focus({ preventScroll: true })
              target.scrollIntoView()
            }
          }}>{label}</button>)}
      </nav>
    </div>
    <div className="case-part" id="case-Payments" tabIndex={-1}>
      <Collections key={context} info={info} role={business.role} csrf={csrf} reload={query.refetch} />
    </div>
    <div className="case-part" id="case-Proof" tabIndex={-1}>
      <Issues key={context} info={info} role={business.role} csrf={csrf} reload={query.refetch} />
    </div>
    {business.role !== 'viewer' && <div className="case-part" id="case-Replies" tabIndex={-1}>
      <Review enabled={business.review_enabled} key={context + business.review_enabled} info={info} csrf={csrf} reload={query.refetch} />
    </div>}
    {mail && <div className="case-part" id="case-Mail" tabIndex={-1}>
      <Mail reviewEnabled={business.review_enabled} key={context} held={held} invoice={info.id} version={info.version} csrf={csrf} reload={query.refetch} />
    </div>}
    <div className="case-part" id="case-Sources" tabIndex={-1}>
      <h2>Import sources</h2>
      <p>{info.company} · Business date {date(info.business_date)}<br />
        Original {rupees(bill.original)} · Issued {date(bill.issued)} · Due {date(bill.due)}<br />
        Opening v{info.opening_version} · {date(info.as_of)} · Last checked {checked(info.last_checked)}</p>
      {flagged && <div className="notice">
        <h2>Review difference</h2>
        <p>{latest.reported ? <>Source shows {rupees(latest.reported.principal)} open of {rupees(latest.reported.original)}.
          Issued {date(latest.reported.issued)}, due {date(latest.reported.due)}.</> : 'Missing from the latest import.'} No payment recorded.</p>
        {business.role !== 'viewer' && <button disabled={busy} onClick={() => void decide('keep', info.version)}>Keep recorded details</button>}
        {business.role === 'owner' && !info.position.history.length && latest.reported && latest.as_of === info.as_of &&
          <details><summary>Correct the opening</summary>
            <p>Only confirm a source error on the opening date. This replaces the opening details with the reported values and preserves the previous version.</p>
            <button disabled={busy} onClick={() => void decide('correct', info.version)}>Confirm opening correction</button>
          </details>}
      </div>}
      {error && <p role="alert">{error} <button onClick={() => void query.refetch()}>Refresh</button></p>}
      <h2>Source history</h2>
      {info.history.map(row => <Link className="entry" to={'/imports/' + row.batch} key={row.batch}>
        <span>{date(row.as_of)}<small>{checked(row.checked)}</small></span>
        <span>{row.reported ? rupees(row.reported.principal) : '—'}<small>{labels[row.decision ?? row.status]}</small></span>
      </Link>)}
    </div>
  </>
}

export function Books(props: Access) {
  const { batch, invoice } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const bank = useMatch('/bank/:source?')
  const results = useMatch('/results')
  if (results && (!props.business.results_enabled || props.business.role !== 'owner')) {
    return <Recovery title="Results unavailable" />
  }
  if (bank && props.business.role === 'viewer') return <Recovery title="Bank access unavailable" />
  return <main className={'access books' + (invoice ? ' invoice-case' : bank ? ' bank-page' : results ? ' report-page' : ' imports')}>
    {invoice && (location.state?.fromToday
      ? <button className="secondary" onClick={() => void navigate(-1)}>← Back</button>
      : <Link to="/invoices">← Invoices</Link>)}
    {results ? <Results locked={['pending','expired'].includes(props.business.access_status)} key={props.business.bid + props.csrf} bid={props.business.bid} csrf={props.csrf} />
      : bank ? <Bank key={props.business.bid + props.csrf + props.business.role} {...props} />
      : invoice ? <Invoice key={invoice} {...props} id={invoice} />
      : batch ? <Batch bid={props.business.bid} id={batch} />
      : <ImportForm key={props.business.bid + props.csrf + props.business.role} {...props} />}
  </main>
}

function DailyBooks({ business, csrf, onReview }: Access & { onReview: (data: Preview) => void }) {
  const bid = business.bid
  const [guid, setGuid] = useState('')
  const [company, setCompany] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [issued, setIssued] = useState<Schema['DailyState']>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const query = useQuery({
    queryKey: ['daily', bid, csrf], gcTime: 0, retry: false, refetchInterval: 60000,
    queryFn: () => request<Schema['DailyState']>('daily?business=' + bid),
  })
  const state = query.data
  const editable = !state?.generation || (state.revoked && !state.mapped)
  async function act(action: 'issue' | 'revoke' | 'preview' | 'rescan') {
    if (!state || busy) return
    setBusy(true)
    setError('')
    setIssued(undefined)
    const cmd = { business: bid, request_id: crypto.randomUUID() }
    const options = (body: Schema['Rescan'] | Schema['DailyControl'] | Schema['DailyReview']) => ({
      method: 'POST', headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
    try {
      if (action === 'rescan') {
        if (state.generation) await request('daily/rescan', options({ ...cmd, generation: state.generation }))
      } else if (action === 'preview' && state.pending && state.generation) {
        onReview(await request<Preview>('daily/preview', options({
          ...cmd, generation: state.generation, day: state.pending,
        })))
      } else if (action !== 'preview') {
        setIssued(await request<Schema['DailyState']>('daily', options({
          ...cmd, guid: editable ? guid : state.guid ?? guid, company: editable ? company : state.company ?? company,
          expected: state.generation ?? null, revoke: action === 'revoke',
        })))
      }
    } catch {
      setError('Check owner access, company details and the latest sync date. Revoke any lost code before pairing again.')
    } finally {
      await query.refetch()
      setBusy(false)
      setConfirmed(false)
    }
  }
  return <details id="daily-sync" className="tally">
    <summary>TallyPrime daily sync</summary>
    <p>{business.name} · Read-only invoice snapshots. Review before saving.</p>
    {query.isError && <p role="alert">Could not load device status.</p>}
    {error && <p role="alert">{error}</p>}
    {state && !query.isError && <>
      {state.company && <p>{state.company} · {state.guid}</p>}
      {state.generation && <p>Last trusted books · {state.trusted ? date(state.trusted) : 'No reconciled import yet'}</p>}
      {state.drift && state.last_review && <p className="notice">The last review found differences. Recorded balances are preserved. <Link to={'/imports/' + state.last_review}>Check flagged invoices</Link></p>}
      {state.revoked && <p>Access revoked. Use a current CSV with the same company and buyer references, or pair a replacement device.</p>}
      {!state.generation || state.revoked ? <>
        {editable && <>
          <label>Company GUID<input value={guid} onChange={e => { setGuid(e.target.value); setConfirmed(false) }} /></label>
          <label>Company reference used in CSV<input value={company} onChange={e => { setCompany(e.target.value); setConfirmed(false) }} /></label>
        </>}
        <label className="tally-confirm"><input type="checkbox" checked={confirmed}
          onChange={e => setConfirmed(e.target.checked)} />Allow this company to send daily invoices to {business.name} until revoked.</label>
        <button disabled={busy || !confirmed || (editable && !(guid && company))}
          onClick={() => void act('issue')}>Create daily pairing code</button>
      </> : <>
        <p>Device ID · <code>{state.generation}</code></p>
        {state.expires ? <>
          <p>Pairing expires {checked(state.expires)}. Revoke to replace an expired code.</p>
          {issued?.generation === state.generation && issued.code && <code>{issued.code}</code>}
        </> : <>
          <p>Last device contact · {state.contact ? checked(state.contact) : 'Waiting for the device'}</p>
          {state.observed && <p>Source checked · {checked(state.observed)}</p>}
          <p>Last upload · {state.received ? checked(state.received) : 'Waiting for first sync'}</p>
          {state.offline && <p role="alert">Device offline. Check the Windows service and connection.</p>}
          {!state.pending && !state.rescan && !state.problem && !state.drift && state.trusted !== state.today &&
            <p role="status">Waiting for today’s books. Follow-ups are paused until review.</p>}
          {state.problem && <p role="alert">{state.problem === 'stale' ? 'The upload expired. Waiting for a new scan.' :
            state.problem === 'drift' ? 'The source history or time changed. Check backups and the device clock, then restart the service.' :
            state.problem === 'company' ? 'Open the paired company.' :
            state.problem === 'offline' ? 'Check the local TallyPrime connection.' :
            'Check the XML format, bill references, currency and credit terms.'} Follow-ups are paused. Request a fresh scan after fixing the source.</p>}
          {state.rescan ? <p role="status">Full rescan requested. Follow-ups are paused until review.</p> :
            <button className="secondary" disabled={busy} onClick={() => void act('rescan')}>Request full rescan</button>}
          {state.pending && state.pending !== state.today && <p role="alert">This upload has expired. Request a fresh scan.</p>}
          {!state.rescan && !state.problem && state.pending && state.pending === state.today && <>
            <p>Review the latest upload before resuming follow-ups. Verify buyer references against CSV openings.</p>
            <button disabled={busy} onClick={() => void act('preview')}>Review invoices for {date(state.pending)}</button>
          </>}
        </>}
        <p>To switch to CSV, revoke the device and review a current export. No book change records a bank payment.</p>
        <button className="secondary" disabled={busy} onClick={() => void act('revoke')}>Revoke daily sync</button>
      </>}
    </>}
    <button className="secondary" disabled={busy} onClick={() => void query.refetch()}>Refresh sync status</button>
  </details>
}
