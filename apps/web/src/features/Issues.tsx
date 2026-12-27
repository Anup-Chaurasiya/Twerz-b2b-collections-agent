import { Link } from 'react-router'
import { useEffect, useState, type FormEvent } from 'react'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'

type S = components['schemas']
type Input = S['ReviewCommand']
type Props = { info: S['Detail'], role: string, csrf: string, reload: () => Promise<unknown> }
const reasons = ['Missing signed challan', 'Missing invoice', 'GRN pending', 'PO mismatch', 'Quality dispute', 'Unknown']
const decisions: Record<string, string> = {
  'GRN pending': 'Receipt confirmed', 'PO mismatch': 'PO resolution accepted',
  'Quality dispute': 'Quality resolution accepted', Unknown: 'Cause identified and resolved',
}
const stages = {
  open: 'Issue opened', assign: 'Assigned', attach: 'Proof attached', preview: 'Preview prepared',
  acknowledge: 'Acknowledgement recorded', release: 'Hold released',
}

export function Issues({ info, role, csrf, reload }: Props) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [image, setImage] = useState<{ id: string, url: string, scan?: S['Scan'], scanId?: string, history?: S['ScanReview'][] }>()
  const url = image?.url
  const [retry, setRetry] = useState<{ payload: string, id: string, file?: File }>()
  useEffect(() => {
    if (!url) return
    const timer = setTimeout(() => setImage(undefined), 120000)
    return () => { clearTimeout(timer); URL.revokeObjectURL(url) }
  }, [url])

  async function post(path: string, body: string, file?: File) {
    if (!navigator.onLine) throw Error('Offline. Reconnect and retry.')
    const response = await fetch('/api/v1/issues' + path, {
      method: 'POST', body: file ?? body, headers: {
        'X-CSRF-Token': csrf, 'Content-Type': file ? file.type : 'application/json',
        ...(file ? { 'X-Proof-Metadata': encodeURIComponent(body) } : {}),
      },
    })
    if (!response.ok) {
      const detail = (await response.json().catch(() => ({}))).detail
      throw Error(typeof detail === 'string' ? detail : 'Check the evidence and try again.')
    }
    return response
  }

  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await work() }
    catch (e) { setError(e instanceof TypeError ? 'Connection lost. Retry the same action.' : (e as Error).message) }
    finally { setBusy(false) }
  }

  function view(id: string) {
    void run(async () => {
      const ticket = await (await post('/ticket/' + id, '{}')).json()
      const blob = await (await post('/read', JSON.stringify(ticket))).blob()
      setImage({ id, url: URL.createObjectURL(blob) })
    })
  }

  function submit(action: Input['action'], issue?: string, document?: string) {
    return (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault()
      const data = new FormData(e.currentTarget)
      const upload = data.get('file')
      const file = upload instanceof File ? upload : undefined
      data.delete('file')
    const corrections: Record<string, string> = {}
    if (document && image?.id === document && image.scanId) {
      for (const field of ['buyer', 'invoice', 'date', 'amount']) {
        const value = String(data.get('correct-' + field) ?? '').trim()
        if (value) corrections[field] = value
        data.delete('correct-' + field)
      }
    }
    const fields = { invoice: info.id, version: info.version, action, issue, document, ...Object.fromEntries(data),
      ...(document && image?.id === document && image.scanId ? { scan_id: image.scanId, corrections } : {}) }
      const payload = JSON.stringify(fields)
      const id = retry?.payload === payload && retry.file === file ? retry.id : crypto.randomUUID()
      setRetry({ payload, id, file })
      void run(async () => {
        if (file && (file.type !== 'image/png' || file.size > 2097152)) throw Error('Select a PNG up to 2 MiB.')
        await post(file ? '/proof' : '', JSON.stringify({ ...fields, request_id: id }), file)
        await reload()
      })
    }
  }
  const member = (id: string) => info.members[id] ?? 'Former member · ' + id.slice(0, 8)
  const edit = role !== 'viewer'
  return <section className="issues">
    <h2>Documents & disputes</h2>
    {info.issue_hold && <p className="notice">Routine reminders paused. Receipts can still be recorded.</p>}
    {info.related_issues.map(e => <p className="notice" key={e.request_id}>
      {e.reason} · Entire buyer · <Link to={'/invoices/' + e.invoice}>Review evidence on {info.position.choices[e.invoice][0]}</Link>
    </p>)}
    {error && <p role="alert">{error} <button onClick={() => void reload()}>Refresh case</button></p>}
    <fieldset disabled={busy}>
      {info.issues.map(({ events }) => {
        const first = events[0], last = events[events.length - 1], id = first.request_id
        const assigned = [...events].reverse().find(e => e.action === 'assign')
        const closed = last.action === 'release'
        const decision = decisions[first.reason ?? '']
        const acknowledged = last.action === 'acknowledge'
        const needsEvidence = acknowledged && decision && !last.decision
        const challan = first.reason === 'Missing signed challan'
        return <section key={id} className="case">
          <h3>{first.reason}</h3>
          <p>{closed ? 'Resolved' : 'On hold'} · {first.scope === 'buyer' ? 'Entire buyer' : info.current.bill}</p>
          {assigned?.assignee && <p>{assigned.note} · {member(assigned.assignee)} · Due {date(assigned.deadline!)}</p>}
          <h4>Evidence timeline</h4>
          {events.map(event => <div className="record" key={event.request_id}>
            <b>{stages[event.action]}</b>{event.day && ' · ' + date(event.day)}
            {event.accepted_by && <div>Confirmed by {event.accepted_by}</div>}
            {event.decision && <div>{event.decision}</div>}
            {event.receiving_reference && <div>Receiving reference · {event.receiving_reference}</div>}
            {event.accounts_next_step && <div>Accounts next step · {event.accounts_next_step}</div>}
            {event.mismatch && <div>PO mismatch · {event.mismatch}</div>}
            {event.finding && <div>Finding · {event.finding}</div>}
            {event.check && <div>{event.check}</div>}
            {event.note && <div>{event.note}</div>}
            <small>{checked(event.at)} · {member(event.actor)} · {rupees(event.balance)} open</small>
            {event.action === 'attach' && edit && <button type="button" onClick={() => view(event.request_id)}>View private proof</button>}
            {image?.id === event.request_id && <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(min(100%,16rem),1fr))', gap: '1rem' }}>
              <img src={image.url} alt="Private document preview" />
              <div><button type="button" onClick={() => void run(async () => {
                const ticket = await (await post('/ticket/' + image.id, '{}')).json()
                const scan = await (await post('/ocr', JSON.stringify(ticket))).json()
                setImage(current => current?.url === image.url ? { ...current, scan, scanId: ticket.key } : current)
              })}>Read scan locally</button>
              <button type="button" onClick={() => void run(async () => {
                const ticket = await (await post('/ticket/' + image.id, '{}')).json()
                const history = await (await post('/scan-history', JSON.stringify(ticket))).json()
                setImage(current => current?.url === image.url ? { ...current, history } : current)
              })}>View scan reviews</button>
              {image.history?.length === 0 && <p>No saved scan reviews.</p>}
              {image.history?.map(h => <details key={h.preview}>
                <summary>Reviewed scan · {h.original.version} · {member(events.find(e => e.request_id === h.preview)?.actor ?? '')}</summary>
                {h.original.document.fields.map(f => <p key={f.field}>{f.field} · page {f.source.page}, offset {f.source.start} · <mark>{f.source.quote}</mark></p>)}
                {Object.entries(h.corrections).map(([field, value]) => <p key={field}>Corrected {field} · {value}</p>)}
                <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{h.original.source}</pre>
              </details>)}
              {image.scan && <><p>Check each field against page 1. Enter corrections before preparing the preview.</p>
                {image.scan.document.fields.map(f => <p key={f.field}>{f.field} · <mark>{f.source.quote}</mark></p>)}
                <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{image.scan.source}</pre></>}
              </div>
            </div>}
          </div>)}
          {!closed && edit && <>
            {!acknowledged && <details open={!assigned}><summary>{assigned ? 'Reassign issue' : 'Assign issue'}</summary>
              <form onSubmit={submit('assign', id)}>
                <label>Responsibility<input name="note" defaultValue={challan ? 'Dispatch' : ''} required /></label>
                <label>Responsible member<select name="assignee" required defaultValue="">
                  <option value="">Choose a teammate</option>
                  {Object.entries(info.members).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select></label>
                <label>Deadline<input type="date" name="deadline" min={info.business_date} required /></label>
                <button>Save assignment</button>
              </form>
            </details>}
            {assigned && last.action !== 'acknowledge' && <details open={last.action === 'assign'}>
              <summary>Attach proof</summary>
              <form onSubmit={submit('attach', id)}>
                <label>Buyer reference on proof<input name="buyer" required /></label>
                <label>Invoice number on proof<input name="bill" required /></label>
                <label>Document type and number<input name="note" required /></label>
                <label>Static PNG · up to 2 MiB<input type="file" accept="image/png" name="file" required /></label>
                <button>Scan and attach</button>
              </form>
            </details>}
            {last.action === 'attach' && <form onSubmit={submit('preview', id, last.request_id)}>
              {image?.id === last.request_id && image.scan && <fieldset key={image.scanId}>
                <legend>Scan corrections · leave unchanged fields blank</legend>
                {['buyer', 'invoice', 'date', 'amount'].map(field => <label key={field}>Corrected {field}<input name={'correct-' + field} maxLength={400}/></label>)}
              </fieldset>}
              <p>Check the document number, buyer, invoice{challan && ' and signature'}. This preview stays private.</p>
              <label><input type="checkbox" name="check" value={challan ? 'Signed challan verified' : 'Document verified'} required /> Confirm matching {challan ? 'signed challan' : 'document'}</label>
              <label>Proof checks<input name="note" required /></label>
              <button disabled={image?.id !== last.request_id}>Prepare preview</button>
            </form>}
            {(last.action === 'preview' || needsEvidence) && <form onSubmit={submit('acknowledge', id)}>
              {first.reason === 'GRN pending' && <>
                <label>Confirmed goods receipt reference<input name="receiving_reference" required /></label>
                <label>Payment step confirmed by Accounts<input name="accounts_next_step" required /></label>
              </>}
              {first.reason === 'PO mismatch' && <label>PO and invoice line difference<input name="mismatch" required /></label>}
              {first.reason === 'Quality dispute' && <label>Inspection finding<input name="finding" required /></label>}
              {first.reason === 'Unknown' && <label>Identified cause<input name="finding" required /></label>}
              <label>{first.reason === 'GRN pending' ? 'Receiving contact who confirmed' : decision ? 'Name of person accepting resolution' : 'Acknowledged by'}<input name="accepted_by" maxLength={100} required /></label>
              <label>Agreed resolution<input name="note" required /></label>
              {decision && <label><input type="checkbox" name="decision" value={decision} required /> {decision}</label>}
              <label>Acknowledgement date<input type="date" name="day" max={info.business_date} required /></label>
              <button>Record acknowledgement</button>
            </form>}
            {acknowledged && !needsEvidence && (role === 'owner' ? <form onSubmit={submit('release', id)}>
              <p>Current balance {rupees(info.current.principal)}. Other holds remain. Credits and rate changes require separate approval.</p>
              <label>Owner resolution<input name="note" required /></label>
              <button>Approve and release this hold</button>
            </form> : <p>Awaiting owner approval</p>)}
          </>}
        </section>
      })}
      {edit && <details><summary>Report an issue</summary>
        <form onSubmit={submit('open')}>
          <label>Issue reason<select name="reason">{reasons.map(r => <option key={r}>{r}</option>)}</select></label>
          <label>Pause reminders for<select name="scope"><option value="invoice">This invoice</option><option value="buyer">Entire buyer</option></select></label>
          <button>Open issue and pause reminders</button>
        </form>
      </details>}
    </fieldset>
  </section>
}
