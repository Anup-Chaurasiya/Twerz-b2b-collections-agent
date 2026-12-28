import { CalendarDays, Landmark, ShieldCheck, ChevronRight } from 'lucide-react'
import './collections.css'
import { Link } from 'react-router'
import { useState, useRef } from 'react'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'

type S = components['schemas']
type Input = S['DecisionInput']
const recorded = {
  bank_time: 'Bank time confirmed', promise: 'Promised', claim: 'Payment claimed', hold: 'Hold placed',
  uncertain: 'Manual review requested', prepare: 'Prepared receipt', receipt: 'Verified receipt',
  resolve: 'Resolved', reject: 'Claim rejected', adjust: 'Adjustment posted', reverse: 'Receipt reversed',
}
type Action = Input['action']
const labels = {
  bank_time: 'Confirm bank time', promise: 'Record promise', claim: 'Report payment', hold: 'Place hold',
  uncertain: 'Uncertain match', prepare: 'Prepare receipt', receipt: 'Verify bank receipt',
  resolve: 'Resolve hold or claim', reject: 'Reject claim', adjust: 'Post adjustment', reverse: 'Reverse receipt',
}
const effects = {
  promise: 'No cash received. The promise tracks a commitment only.',
  claim: 'No cash recorded. Reminders pause until the claim is reviewed.',
  hold: 'Reminders pause. No cash changes.',
  uncertain: 'Reminders pause for review. No cash changes.',
  prepare: 'No cash recorded. An owner must verify the bank entry and approve allocations.',
  receipt: 'Only approved allocations reduce the balance. Resolve any claim separately.',
  bank_time: 'Updates promise credit only. No cash changes.',
  resolve: 'Closes this item. Reminders may resume if no other blocks remain. No cash changes.',
  reject: 'Closes this claim without recording cash. Other holds remain.',
  adjust: 'Changes the invoice balance without recording a payment.',
  reverse: 'Restores all allocations on this receipt. Linked claims may reopen.',
}
export function paise(raw: string) {
  if (!/^\d+(\.\d{1,2})?$/.test(raw)) throw Error('Enter rupees with up to two decimal places.')
  const [whole, fraction = ''] = raw.split('.')
  const value = BigInt(whole + fraction.padEnd(2, '0'))
  if (!value) throw Error('Enter a positive amount.')
  return String(value)
}

export function Collections({ info, role, csrf, reload, credit }: {
  credit?: S['Credit']
  info: S['Detail'], role: string, csrf: string, reload: () => Promise<unknown>
}) {
  const heading = useRef<HTMLHeadingElement>(null)
  const [editing, setEditing] = useState(!!credit)
  const [saved, setSaved] = useState(false)
  const [locked, lock] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const [action, choose] = useState<Input['action']>(credit ? (role === 'operator' ? 'prepare' : 'receipt') : 'promise')
  const [review, setReview] = useState<Input>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { position: p, id, version } = info
  const bank = action === 'receipt' || action === 'prepare'
  const proof = action === 'bank_time'
  const promise = [...p.history].reverse().find(e => e.action === 'promise' && e.invoice === id)
  const missed = promise && p.missed[promise.request_id]
  const receipts = p.history.filter(e => e.invoice === id && e.action === 'receipt'
    && !p.history.some(r => r.action === 'reverse' && r.target === e.request_id))
  const untimed = receipts.filter(e => !e.bank_time && !p.history.some(r => r.action === 'bank_time' && r.target === e.request_id))
  const pending = p.history.filter(e => p.open_items.includes(e.request_id) && (!e.suppressed || p.correctable?.includes(e.request_id)))
  const claims = pending.filter(e => e.action === 'claim' && !e.suppressed)
  const targets = proof ? untimed : action === 'reverse' ? receipts : action === 'resolve' ? pending : claims
  const linked = targets.find(t => t.request_id === review?.target)
  const draft = p.history.find(e => e.action === 'prepare' && e.request_id === p.draft && e.invoice === id)
  const [useDraft, setUseDraft] = useState(false)
  const [allocated, setAllocated] = useState<bigint | null>()
  const matchingDraft = credit && draft && credit.account === draft.account && credit.transaction === draft.transaction
    && credit.day === draft.day && credit.amount === draft.amount ? draft : undefined
  const source = matchingDraft ?? (credit ? { ...credit, evidence: 'Bank file ' + credit.batch + ' · row ' + credit.line,
    bank_time: null, splits: { [id]: BigInt(credit.amount) < BigInt(p.choices[id][1]) ? credit.amount : p.choices[id][1] } }
    : useDraft && bank ? draft : undefined)
  const proposed = allocated === undefined && credit ? Object.values(source?.splits ?? {}).reduce((sum, value) => sum + BigInt(value), 0n) : allocated
  function submit(form: FormData) {
    const get = (name: string) => String(form.get(name) ?? '').trim()
    setError('')
    try {
      const splits: Record<string, string> = {}
      for (const key of Object.keys(p.choices)) if (get(key)) splits[key] = paise(get(key))
      const bankDay = proof ? targets.find(t => t.request_id === get('target'))?.day : get('day')
      const body: Input = { request_id: crypto.randomUUID(), invoice: id, action, version,
        evidence: get('evidence'), amount: get('amount') ? paise(get('amount')) : null,
        account: get('account'), transaction: get('transaction'), day: get('day') || null,
        kind: get('kind') as Input['kind'] || null, splits, target: get('target') || null,
        bank_time: get('time') ? new Date(bankDay + 'T' + get('time') + '+05:30').toISOString() : null }
      if (!body.evidence) throw Error('Add evidence or a reason.')
      if (bank && total(body) > BigInt(body.amount!)) throw Error('Allocations exceed the credit.')
      if (changes(body).some(([, value]) => value < 0n)) throw Error('Amount exceeds the outstanding balance.')
      setReview(body)
      if (!credit) heading.current?.focus()
    } catch (e) { setError((e as Error).message) }
  }
  function total(body: Input) {
    return Object.values(body.splits ?? {}).reduce((sum, v) => sum + BigInt(v), 0n)
  }
  function changes(body: Input): [string, bigint][] {
    const splits = action === 'reverse' ? targets.find(t => t.request_id === body.target)?.splits : body.splits
    return Object.entries(p.choices).filter(([k]) => k === id || splits?.[k]).map(([k, [, balance]]) => {
      const adjustment = action === 'adjust' ? BigInt(body.amount!) * (body.kind === 'debit_note' ? 1n : -1n) : 0n
      return [k, BigInt(balance) + adjustment + BigInt(splits?.[k] ?? 0) * (action === 'reverse' ? 1n : action === 'receipt' ? -1n : 0n)]
    })
  }
  async function save(body: Input) {
    setBusy(true)
    setError('')
    if (!navigator.onLine) {
      setError('Offline. Reconnect to retry.')
      setBusy(false)
      return
    }
    let unknown = true
    try {
      const correction = body.action === 'resolve' && targets.some(t => t.request_id === body.target && t.suppressed)
      const response = await fetch('/api/v1/collections' + (correction ? '?correct_opt_out=true' : ''), { method: 'POST', signal: AbortSignal.timeout(30000), headers: {
        'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      unknown = response.status >= 500
      if (response.status === 409 || response.status === 403 || response.status === 401) lock(true)
      if (response.status === 409) throw Error('Invoice or bank entry changed. Refresh before reviewing again.')
      if (response.status === 422) {
        setUncertain(false)
        const { detail } = await response.json()
        throw Error(typeof detail === 'string' ? detail.replaceAll('_', ' ') : 'Check amounts, dates and evidence.')
      }
      if (!response.ok) throw Error(response.status >= 500 ? 'Result unknown. Retry this confirmation.' : 'Access unavailable.')
      lock(true)
      setSaved(true)
      await reload()
    } catch (e) {
      if (unknown) {
        setUncertain(true)
        setError('Result unknown. Retry this confirmation with the same request.')
      } else setError((e as Error).message)
    }
    finally { setBusy(false) }
  }
  const decimal = (v?: string | null) => v ? rupees(v).replace(/[₹,]/g, '') : ''
  function option(key: Action, prepared = false) {
    return <button type="button" key={key + prepared} onClick={() => {
      choose(key)
      setUseDraft(prepared)
      setEditing(true)
      heading.current?.focus()
      setError('')
    }}>{prepared ? 'Load prepared receipt' : labels[key]}<ChevronRight size={16} aria-hidden /></button>
  }
  return <section className="collections">
    {!credit && <h2 ref={heading} tabIndex={-1}>Collections</h2>}
    {p.bank_hold && !credit && <p className="notice">Bank review pending · Reminders paused.
      {role !== 'viewer' && <Link to="/bank"> Review credits</Link>}</p>}
    {p.blockers.map(e => <p className="notice" key={e.request_id}>
      Buyer on hold · {recorded[e.action]} · {e.evidence} · <Link to={'/invoices/' + e.invoice}>Review {p.choices[e.invoice][0]}</Link>
    </p>)}
    {!credit && promise && p.due && p.shortfall != null && <div className="commitment">
      <div>Promised by {date(p.due)}<b>{rupees(promise.amount!)}</b></div>
      <div>{missed == null ? 'Due date review' : 'Missed on ' + date(p.due)}<b className={missed && BigInt(missed) > 0n ? 'miss' : ''}>{missed == null ? 'Not assessed' : rupees(missed)}</b></div>
      <div>Unfulfilled now<b>{rupees(p.shortfall)}</b></div>
      {missed != null && BigInt(missed) > 0n && <small>Later payments reduce what’s due now. The missed amount stays on record.</small>}
    </div>}
    {(role === 'owner' || role === 'operator') && !editing && <div className="decision-menu">
      {role === 'owner' && (draft || pending.length > 0) && <div>
        <h3><ShieldCheck />Owner review</h3>
        {draft && option('receipt', true)}
        {pending.length > 0 && option('resolve')}
        {claims.length > 0 && option('reject')}
      </div>}
      <div><h3><CalendarDays />Buyer update</h3>
        {option('promise')}{option('claim')}{option('hold')}
      </div>
      <div><h3><Landmark />Bank evidence</h3>
        {role === 'owner' && option('receipt')}{option('prepare')}{option('uncertain')}
      </div>
      {role === 'owner' && <div><h3><ShieldCheck />Corrections</h3>
        {option('adjust')}{untimed.length > 0 && option('bank_time')}{receipts.length > 0 && option('reverse')}
      </div>}
    </div>}
    {(role === 'owner' || role === 'operator') && editing && <form onChange={event => {
      if (!credit) return
      const data = new FormData(event.currentTarget)
      try {
        setAllocated(Object.keys(p.choices).reduce((sum, key) => {
          const raw = String(data.get(key) ?? '').trim()
          return sum + (raw ? BigInt(paise(raw)) : 0n)
        }, 0n))
      } catch { setAllocated(null) }
    }} onSubmit={event => { event.preventDefault(); if (!review) submit(new FormData(event.currentTarget)) }}>
      <fieldset hidden={!!review} disabled={!!review}>
        <legend>{labels[action]}</legend>
        <p>{effects[action]}</p>
        <div className="decision-fields" key={action + useDraft}>
          {credit && <>{Object.entries({ amount: decimal(credit.amount), day: credit.day, account: credit.account,
            transaction: credit.transaction }).map(([name, value]) => <input key={name} type="hidden" name={name} value={value} />)}</>}
          {!credit && (bank || ['promise','claim','adjust'].includes(action)) && <label>Amount (₹)<input required name="amount" inputMode="decimal" defaultValue={decimal(source?.amount)} /></label>}
          {!credit && (bank || action === 'promise') && <label>{bank ? 'Bank value date' : 'Promise date'}<input required type="date" name="day" defaultValue={source?.day ?? ''} /></label>}
          {bank && <>
            <label>Bank time (IST, optional)<input name="time" type="time" defaultValue={source?.bank_time ? new Date(Date.parse(source.bank_time) + 330 * 60000).toISOString().slice(11, 16) : ''} /></label>
            {!credit && <><label>Bank account reference<input name="account" required defaultValue={source?.account} /></label>
            <label>Bank transaction ID<input name="transaction" required defaultValue={source?.transaction} /></label></>}
            {Object.entries(p.choices).map(([k, [bill, value]]) => <label key={k}>Allocate to {bill} · {rupees(value)} open
              <input required={k === id} name={k} inputMode="decimal" defaultValue={decimal(source?.splits?.[k])} /></label>)}
          </>}
          {proof && <label>Verified bank time (IST)<input required name="time" type="time" step="1" /></label>}
          {action === 'adjust' && <label>Adjustment<select name="kind">{['tds','fee','credit_note','discount','write_off','debit_note'].map(k => <option key={k} value={k}>{k.replace('_',' ')}</option>)}</select></label>}
          {(['resolve','reject','reverse','bank_time'].includes(action) || (action === 'receipt' && targets.length > 0)) && <label>Linked evidence<select name="target" required={action !== 'receipt'}>
            <option value="">{action === 'receipt' ? 'Separate payment' : 'Choose entry'}</option>
            {targets.map(t => <option key={t.request_id} value={t.request_id}>{t.suppressed && 'Correct false stop detection only · '}{t.transaction} {t.day && date(t.day)} {t.evidence} {t.amount && rupees(t.amount)}</option>)}
          </select></label>}
          <label className="reason">Evidence or reason<input required maxLength={500} name="evidence" defaultValue={source?.evidence} /></label>
        </div>
        {credit && <div className="bank-hint" aria-live="polite">
          {matchingDraft && <p>Prepared receipt loaded · Awaiting owner verification</p>}
          {proposed == null ? 'Check the allocation amounts.' : proposed > BigInt(credit.amount) ? 'Allocations exceed this credit.' :
            <>Proposed {rupees(String(proposed))} · Remaining {rupees(String(BigInt(credit.amount) - proposed))}</>}
        </div>}
        <button>Review change</button>
        {!credit && <button type="button" className="secondary" onClick={() => setEditing(false)}>Cancel</button>}
      </fieldset>
      {review && <div className="decision-review">
        <b>{labels[action]} {review.amount && rupees(review.amount)}</b>
        <p>Evidence or reason · {review.evidence}</p>
        {(review.day || review.kind) && <p>{review.account} {review.transaction} {review.day && date(review.day)} {review.kind?.replace('_', ' ')}</p>}
        {linked && <p>Linked to {recorded[linked.action]} · {linked.transaction} {linked.day && date(linked.day)} {linked.amount && rupees(linked.amount)} · {linked.evidence}</p>}
        <p>{effects[action]}</p>
        {useDraft && <p>Prepared from {draft?.transaction} · {draft?.evidence}</p>}
        {action === 'receipt' && p.held && <p>Approval alone does not lift the hold.</p>}
        <b>Still owed before and after</b>
        {review.bank_time && <p>Bank time {checked(review.bank_time)}</p>}
        {changes(review).map(([k, value]) => <p key={k}>{review.splits?.[k] && <>{action === 'prepare' ? 'Proposed' : 'Allocate'} {rupees(review.splits[k])} · </>}{p.choices[k][0]} · {rupees(p.choices[k][1])} → {rupees(String(value))}</p>)}
        {bank && <p>Unapplied {rupees(String(BigInt(review.amount!) - total(review)))}</p>}
        <button type="button" disabled={busy || locked} onClick={() => void save(review)}>{action === 'receipt' ? 'Verify and approve' : 'Confirm change'}</button>
        <button type="button" className="secondary" disabled={busy || locked || uncertain} onClick={() => { setReview(undefined); setError('') }}>Edit</button>
      </div>}
      {saved && <p role="status">Saved. Refresh to load the latest balance.</p>}
      {error && <p role="alert">{error} <button type="button" onClick={() => location.reload()}>Refresh</button></p>}
    </form>}
    {!credit && !!p.history.length && <h3 className="decision-history">Activity</h3>}
    {!credit && p.history.slice().reverse().map(e => <div className="record" key={e.request_id}>
      <b>{recorded[e.action]} {e.amount && rupees(e.amount)}</b>
      {e.day && <> · {date(e.day)}</>}
      {e.action === 'receipt' && p.history.some(r => r.action === 'reverse' && r.target === e.request_id) && <small>Reversed</small>}
      {e.target && <small>Linked to {p.history.find(t => t.request_id === e.target)?.evidence ?? 'another invoice'}</small>}
      {e.bank_time && <small>Bank time {checked(e.bank_time)}</small>}
      {e.kind && <> · {e.kind}</>}
      {e.transaction && <small>{e.account} · {e.transaction} · Allocated {rupees(e.splits![id])} · Unapplied {rupees(e.excess)}</small>}
      {e.action === 'prepare' && <small>{e.request_id === p.draft ? 'Awaiting owner verification' : 'Draft expired or reviewed'}</small>}
      {p.open_items.includes(e.request_id) && <small>Pending review {p.remaining[e.request_id] && rupees(p.remaining[e.request_id])}</small>}
      {BigInt(p.missed[e.request_id] ?? 0) > 0n && <small>Missed on {date(e.day!)} · {rupees(p.missed[e.request_id])}</small>}
      <small>{e.opt_out_correction && 'False opt-out corrected · '}{e.evidence} · {checked(e.at)} · {e.actor.slice(0, 8)}</small>
    </div>)}
  </section>
}
