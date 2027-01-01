import { useState } from 'react'
import type { components } from '../schema'
import { paise } from './Collections'
import { date, rupees } from './amounts'

type S = components['schemas']
const checks: Record<string, string> = {
  suppress: 'Keep contact blocked.', hold: 'Review the issue before any reminder.',
  hold_and_verify: 'Review the dispute and check bank evidence separately.',
  verify_bank: 'Verify the reported transfer.', confirm_date: 'Confirm the intended date with a person.',
  confirm_promise: 'Check the invoice, date and amount.', review: 'Review the original reply manually.',
}
type Props = { enabled?: boolean, info: S['Detail'], csrf: string, reload: () => Promise<unknown> }

export function Review({ info, csrf, reload, enabled = false }: Props) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [draft, setDraft] = useState<S['Wording']>()
  const [selected, select] = useState('')
  const [suggestion, setSuggestion] = useState<S['Proposal']>()
  const [retry, setRetry] = useState({ payload: '', key: '' })
  const [optOut, setManual] = useState(false)
  const manual = !enabled || optOut
  const { id, version, position } = info
  const replies = position.blockers.filter(e => e.inbound && e.invoice === id)
  const source = replies.find(e => e.request_id === selected)
  const reply = suggestion?.reply
  const conflict = !!reply && (reply.findings.length > 1 || reply.confirm.length > 0)
  async function post(path: string, fields?: object) {
    if (!navigator.onLine) throw Error('Reconnect before continuing.')
    const payload = JSON.stringify([path, fields])
    const key = payload === retry.payload ? retry.key : crypto.randomUUID()
    if (fields) setRetry({ payload, key })
    const response = await fetch('/api/v1/' + path, { method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: fields ? JSON.stringify({ ...fields, invoice: id, version, request_id: key }) : undefined })
    if (!response.ok) throw Error(response.status === 409 ? 'Refresh and check current facts and holds.' :
      response.status === 422 ? 'Check the evidence, date and amount.' : 'Review unavailable. Check access or use manual review.')
    return response.json()
  }
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError('')
    try { await work() }
    catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  return <section className="reply-review">
    <h2>Reply review</h2>
    <p>Logging a reply pauses routine follow-up for this buyer. Only the owner can release the review hold.</p>
    {error && <p role="alert">{error} <button onClick={() => void reload()}>Refresh</button></p>}
    <fieldset disabled={busy}>
      <form onSubmit={event => {
        event.preventDefault()
        const evidence = new FormData(event.currentTarget).get('reply')
        void run(async () => { await post('replies', { evidence, action: 'uncertain' }); await reload() })
      }}>
        <label>Buyer reply<textarea required name="reply" maxLength={500} /></label>
        <button>Log reply and pause buyer</button>
      </form>
      {enabled && <label><input type="checkbox" checked={manual} onChange={e => {
        setManual(e.target.checked); setSuggestion(undefined); setDraft(undefined)
      }} /> Manual review · AI off</label>}
      {replies.length > 0 && <h3>Awaiting review · {replies.length}</h3>}
      {replies.map(e => <div key={e.request_id} className="record">
        <p>{e.suppressed ? 'Opt-out · contact blocked' : 'Pending review'} · {e.evidence}</p>
        <button type="button" onClick={() => void run(async () => {
          setSuggestion(undefined); select(e.request_id)
          if (!manual) setSuggestion(await post('review/' + id + '/' + e.request_id + '?version=' + version))
        })}>{manual ? 'Review manually' : 'Show local suggestions'}</button>
      </div>)}
      {source && <div key={selected + String(!!reply)} className="case-columns reply-check">
        <div><h3>Original reply</h3><blockquote dir="auto">{source.evidence}</blockquote>
          {source.suppressed && <p className="notice">Opt-out active. Contact stays blocked.</p>}
          {!reply && <p>Review manually against the original message.</p>}
          {reply && <><h3>Suggested findings · {reply.language}</h3>
            <p>{suggestion?.mode === 'simulation' ? 'Simulated assistant' : suggestion?.mode === 'manual' ? 'Assistant unavailable. Check local rules manually.' : 'Local rules'}</p>
            {reply.findings.some(f => f.intent === 'paid_claim') && <p className="notice">Check the bank. A reported payment leaves the balance unchanged.</p>}
            {suggestion?.check && <p>{checks[suggestion.check]}</p>}
            {conflict && <p className="notice">Check {reply.confirm.join(', ') || 'each intent'} before choosing a decision. Enter the facts manually.</p>}
            {suggestion?.amount && <p>Suggested amount · {rupees(suggestion.amount)}</p>}
            {suggestion?.day && <p>Suggested date · {date(suggestion.day)}</p>}
            {reply.findings.map(f => <p key={f.intent}><b>{f.intent}</b> · <mark>{f.source.quote}</mark> · offset {f.source.start}</p>)}
            {[reply.amount, reply.when, reply.invoice].map((s,i) => s && <p key={i}><mark>{s.quote}</mark></p>)}</>}
        </div>
        <form onSubmit={event => {
          event.preventDefault()
          const data = new FormData(event.currentTarget)
          void run(async () => {
            const action = String(data.get('decision'))
            const note = 'Reply ' + selected + ' · ' + String(data.get('reason'))
            if (action === 'promise' || action === 'claim') {
              await post('collections?review_id=' + selected, { action, amount: paise(String(data.get('amount'))), day: action === 'promise' ? data.get('date') : null, evidence: note })
            } else if (action === 'opt_out') {
              await post('replies?review_id=' + selected, { action: 'uncertain', evidence: 'Do not contact · ' + note })
            } else await post('issues?review_id=' + selected, { action: 'open', scope: data.get('scope'), reason: action, note })
            await reload()
          })
        }}>
          <h3>Confirm one finding</h3>
          <p>Claims and promises leave the balance unchanged. Resolve the review hold separately in Collections. Opt-outs stay active.</p>
          <label>Decision<select required name="decision" defaultValue="">
            <option disabled value="">Select after checking</option>
            <option value="promise">Record promise</option><option value="claim">Claim for bank verification</option>
            <option>Quality dispute</option><option>Missing invoice</option><option>Missing signed challan</option><option>Unknown</option>
            {!source.suppressed && <option value="opt_out">Record opt-out</option>}
          </select></label>
          <label>Issue scope<select name="scope"><option value="buyer">Entire buyer</option><option value="invoice">This invoice</option></select></label>
          <label>Claim or promise (₹)<input name="amount" inputMode="decimal" defaultValue={!conflict && suggestion?.amount ? rupees(suggestion.amount).replace(/[₹,]/g,'') : ''}/></label>
          <label>Promise date<input type="date" name="date" defaultValue={conflict ? '' : suggestion?.day ?? ''}/></label>
          <label>Confirmation or correction<input required name="reason" maxLength={300}/></label>
          <button>Record reviewed decision</button>

        </form>
      </div>}
      {!manual && <form onSubmit={e => {
        e.preventDefault()
        const lang = new FormData(e.currentTarget).get('language')
        setDraft(undefined)
        void run(async () => setDraft(await post('draft/' + id + '?version=' + version + '&language=' + lang)))
      }}>
        <h3>Wording preview</h3>
        <label>Draft language<select name="language" onChange={() => setDraft(undefined)}><option value="en">English</option><option value="hi">Hindi</option><option value="hi-Latn">Hinglish</option></select></label>
        <button>Preview balance wording</button>
        {draft && <div role="status">
          <p>{draft.mode === 'manual' ? 'Manual fallback' : draft.mode} · Check the invoice before using this wording.</p>
          <label>Suggested greeting<input key={draft.greeting} defaultValue={draft.greeting} maxLength={180}/></label>
          <p>{draft.body}</p>
        </div>}
      </form>}
    </fieldset>
  </section>
}
