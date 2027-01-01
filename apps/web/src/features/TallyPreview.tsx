import { useEffect, useEffectEvent, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'

type Schema = components['schemas']
type Report = Schema['TallyPreview']
type Command = Schema['ReadSnapshot'] | Schema['ConfirmSnapshot']
type Props = { bid: string, device: number, csrf: string, checkpoint: Schema['Revision'], status?: Schema['TallyStatus'] }
const versions = ['Opening balances', 'Reported payment', 'Cancellation and missing bill', 'Exceptions for review', 'Reused bill number']
const labels = { new: 'Added', unchanged: 'Unchanged', difference: 'Changed', missing: 'Missing', duplicate: 'Duplicate' }

function Summary({ report }: { report: Report }) {
  return <>
    <h3>{report.company} · {date(report.as_of)}</h3>
    <p>{report.source} · {checked(report.observed)} · {report.pages} verified pages</p>
    <p>Valid source rows · {rupees(report.file_total)}<br />
      Tracked after confirmation · {rupees(report.tracked_total)}</p>
    <BillComparison report={report} />
  </>
}

export function BillComparison({ report }: { report: Pick<Report, 'rows' | 'cancelled' | 'conflicts' | 'csv_overlap'> }) {
  const buyers = new Set([...report.rows.map(r => r.facts.buyer), ...report.conflicts.map(c => c.buyer)])
  return <>
    {[null, ...buyers].map(buyer => {
      const rows = report.rows.filter(r => !buyer || r.facts.buyer === buyer)
      const issues = report.conflicts.filter(c => !buyer || c.buyer === buyer)
      const counts = new Map<string, number>()
      let reported = 0n
      let tracked = 0n
      for (const r of rows) {
        const label = report.cancelled.includes(r.invoice) ? 'Cancelled' : labels[r.status]
        counts.set(label, (counts.get(label) ?? 0) + 1)
        if (r.line) reported += BigInt(r.facts.principal)
        tracked += BigInt((r.current ?? r.facts).principal)
      }
      if (issues.length) counts.set('Conflicted', issues.length)
      const description = [...counts].map(([label, n]) => label + ' ' + n).join(' · ')
      if (!buyer) return <p key="total">{description}</p>
      return <details key={buyer}>
        <summary>Buyer {buyer} · {description}<br />
          Reported {rupees(String(reported))} · {issues.length ? 'Review required' : 'Tracked ' + rupees(String(tracked))}</summary>
        {rows.map(r => <p key={r.invoice}>
          <strong>{r.facts.bill}</strong> · {report.cancelled.includes(r.invoice) ? 'Cancelled' : labels[r.status]}
          {report.csv_overlap.includes(r.invoice) && ' · CSV match'}<br />
          Issued {date(r.facts.issued)} · Due {date(r.facts.due)}<br />
          Original {rupees(r.facts.original)} · Reported {r.line ? rupees(r.facts.principal) : '—'} ·
          Tracked {rupees((r.current ?? r.facts).principal)}
          {r.status === 'missing' && <><br />{report.cancelled.includes(r.invoice)
            ? 'Cancelled at source. Check the cancellation.' : 'Absent from this export. Check the company and period.'}</>}
          {r.status === 'difference' && <><br />{r.current?.principal === r.facts.principal
            ? 'Terms or original amount changed. Check the voucher.'
            : 'Open amounts differ. Check bank evidence and allocations.'}</>}
        </p>)}
        {issues.map((issue, i) => <p key={i}>{issue.bill} · {issue.reason}</p>)}
      </details>
    })}
  </>
}

export function TallyPreview({ bid, device, csrf, checkpoint, status }: Props) {
  const cache = useQueryClient()
  const [revision, setRevision] = useState<Schema['Revision']>(checkpoint)
  const scheduled = status?.refresh_id
  const [failures, setFailures] = useState(0)
  const [report, setReport] = useState<Report>()
  const [saved, setSaved] = useState('')
  const [linked, setLinked] = useState(false)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState<Command>()
  const [error, setError] = useState('')

  function scan(rev: Schema['Revision'], schedule = false) {
    return { business: bid, device, revision: rev, schedule, request_id: crypto.randomUUID() }
  }

  // Retry only an interrupted start request. The API owns all recurring work.
  const retryStart = useEffectEvent(() => {
    if (retry) void send(retry, true)
  })
  useEffect(() => {
    if (!failures || busy) return
    const timer = setTimeout(retryStart, 5000 * 2 ** (failures - 1))
    return () => clearTimeout(timer)
  }, [busy, failures])

  async function pause() {
    if (!scheduled || busy) return
    setBusy(true)
    setError('')
    try {
      const cmd: Schema['Pause'] = { business: bid, generation: scheduled }
      const res = await fetch('/api/v1/tally/pause', {
        method: 'POST', body: JSON.stringify(cmd), signal: AbortSignal.timeout(15000),
        headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' },
      })
      if (!res.ok) throw Error()
      setReport(undefined)
      setRetry(undefined)
      setFailures(0)
    } catch {
      setError('Pause unverified. Refresh status before continuing.')
    } finally {
      await cache.invalidateQueries({ queryKey: ['tally', bid] })
      setBusy(false)
    }
  }

  async function send(cmd: Command, automatic = false) {
    if (busy) return
    const confirm = 'batch' in cmd
    setError('')
    setSaved('')
    if (!navigator.onLine) {
      setFailures(0)
      setError('Offline. Reconnect to continue. Nothing is queued.')
      return
    }
    setBusy(true)
    try {
      const res = await fetch('/api/v1/tally/' + (confirm ? 'confirm' : 'preview'), {
        method: 'POST', body: JSON.stringify(cmd), signal: AbortSignal.timeout(15000),
        headers: { 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' },
      })
      if ([401, 403, 404, 409, 422].includes(res.status)) {
        setFailures(0)
        setReport(undefined)
        setRetry(undefined)
        setLinked(false)
        setError(res.status === 409 ? 'Books changed or the source was restored. Check the company and rescan the latest revision.'
          : 'Check your owner access and paired device, then refresh status.')
        return
      }
      if (!res.ok) throw Error()
      const data = await res.json()
      setFailures(0)
      void cache.invalidateQueries({ queryKey: ['today', bid] })
      await cache.invalidateQueries({ queryKey: ['tally', bid] })
      setRetry(undefined)
      setLinked(false)
      if (!confirm) {
        setReport(data)
        setRevision(cmd.revision)
      }
      else {
        setReport(undefined)
        setSaved(cmd.batch)
        void cache.invalidateQueries({ queryKey: ['books', bid] })
      }
    } catch {
      setRetry(cmd)
      if (automatic && failures < 3) {
        setFailures(failures + 1)
        setError('Refresh interrupted. Retrying in ' + 5 * 2 ** failures + ' seconds.')
        return
      }
      setFailures(0)
      setError('Result unknown. Retry the same request to check it.')
    } finally {
      setBusy(false)
    }
  }

  return <section className="snapshot" aria-label="Mock Tally imports">
    <h2>Preview mock books</h2>
    <p>Synthetic records only. A newer snapshot replaces the previous preview.</p>
    <p>Full rescan checks every bill at the source date. Latest checkpoint · {checkpoint}</p>
    {status?.refresh_notice && <p role="alert">{status.refresh_notice}</p>}
    {scheduled ? <>
      <p role="status">{status?.retrying ? 'Check interrupted. Retrying.' : 'Checking every minute, even with this panel closed.'}
        {' '}Changes pause refresh for review. Closing the API or signing out stops checks.</p>
      {status?.next_refresh && <p>Next check · {checked(status.next_refresh)}</p>}
      <button disabled={busy} onClick={() => void pause()}>Pause refresh</button>
    </> : !retry && !report && <>
      <button className="secondary" disabled={busy} onClick={() => void send(scan(checkpoint))}>Full rescan</button>
      <button className="secondary" disabled={busy} onClick={() => void send(scan(revision, true), true)}>Check every minute</button>
    </>}
    {saved && <p role="status">Snapshot confirmed. <Link to={'/imports/' + saved}>Review import</Link></p>}
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Checking books…</p>}
    {report && <>
      <Summary report={report} />
      {report.conflicts.length > 0
        ? <p role="alert">Import blocked. Follow-ups for this company are paused. Review the flagged references and choose a corrected snapshot.</p>
        : report.rows.some(row => row.status === 'difference' || row.status === 'missing')
          ? <p role="alert">Follow-ups on affected bills are paused. Confirmation saves the differences for review and keeps the last trusted snapshot. No receipt will be posted.</p>
          : <p>No receipt will be posted.</p>}
    </>}
    {scheduled ? null : retry ? <button disabled={busy} onClick={() => void send(retry)}>Retry same request</button>
      : !report ? <>
        <label>Mock snapshot<select value={revision} disabled={busy}
          onChange={e => setRevision(Number(e.target.value) as Schema['Revision'])}>
          {versions.map((name, i) => <option key={name} value={i + 1}>{i + 1} · {name}</option>)}
        </select></label>
        <button disabled={busy} onClick={() => void send(scan(revision))}>
          Preview snapshot</button>
      </> : <>
        {!report.conflicts.length && <>
          {!!report.csv_overlap.length && <label className="tally-confirm">
            <input type="checkbox" checked={linked} disabled={busy} onChange={e => setLinked(e.target.checked)} />
            Use the {report.csv_overlap.length} matching CSV records for {report.company}. Keep their original openings.
          </label>}
          <button disabled={busy || (!!report.csv_overlap.length && !linked)}
            onClick={() => void send({ business: bid, device, batch: report.id, link_csv: linked,
              preview_hash: report.preview_hash, version: report.version, request_id: crypto.randomUUID() })}>
            Confirm snapshot</button>
        </>}
        <button className="secondary" disabled={busy} onClick={() => {
          setReport(undefined); setLinked(false); setError('')
        }}>Change snapshot</button>
      </>}
  </section>
}
