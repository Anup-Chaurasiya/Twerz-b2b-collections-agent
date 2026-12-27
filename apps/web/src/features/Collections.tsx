import { Link } from 'react-router'
import { useState } from 'react'
import type { components } from '../schema'
import { checked, date, rupees } from './amounts'

type S = components['schemas']
type Input = S['DecisionInput']
const recorded = {
  bank_time: 'Bank time confirmed', promise: 'Promised', claim: 'Payment claimed', hold: 'Hold placed',
  uncertain: 'Manual review requested', prepare: 'Prepared receipt', receipt: 'Verified receipt',
  resolve: 'Resolved', reject: 'Claim rejected', adjust: 'Adjustment posted', reverse: 'Receipt reversed',
}
const labels = {
  bank_time: 'Confirm bank time', promise: 'Record promise', claim: 'Payment claimed', hold: 'Place hold',
  uncertain: 'Uncertain match', prepare: 'Prepare receipt', receipt: 'Verify bank receipt',
  resolve: 'Resolve hold or claim', reject: 'Reject claim', adjust: 'Post adjustment', reverse: 'Reverse receipt',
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
  const [action, choose] = useState<Input['action']>(credit ? 'receipt' : 'promise')
  const [review, setReview] = useState<Input>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const { position: p, id, version } = info
  const bank = action === 'receipt' || action === 'prepare'
  const proof = action === 'bank_time'
  const targets = p.history.filter(e => (action === 'reverse' || proof)
    ? e.invoice === id && e.action === 'receipt' && !p.history.some(r => r.action === 'reverse' && r.target === e.request_id)
      && (!proof || (!e.bank_time && !p.history.some(r => r.action === 'bank_time' && r.target === e.request_id)))
    : (!p.blockers.some(b => b.request_id === e.request_id && b.suppressed) || p.correctable?.includes(e.request_id)) && p.open_items.includes(e.request_id) && (action === 'resolve' || e.action === 'claim'))
  const draft = p.history.find(e => e.action === 'prepare' && e.request_id === p.draft && e.invoice === id)
  const [useDraft, setUseDraft] = useState(false)
  const source = credit ? { ...credit, evidence: 'Bank file ' + credit.batch + ' · row ' + credit.line,
    bank_time: null, splits: { [id]: BigInt(credit.amount) < BigInt(p.choices[id][1]) ? credit.amount : p.choices[id][1] } }
    : useDraft && bank ? draft : undefined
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
      if (bank && total(body) > BigInt(body.amount!)) throw Error('Allocations exceed the credit.')
      if (changes(body).some(([, value]) => value < 0n)) throw Error('Amount exceeds the outstanding balance.')
      setReview(body)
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
    try {
      if (!navigator.onLine) throw Error('Offline. Reconnect to retry.')
      const correction = body.action === 'resolve' && targets.some(t => t.request_id === body.target && t.suppressed)
      const response = await fetch('/api/v1/collections' + (correction ? '?correct_opt_out=true' : ''), { method: 'POST', headers: {
        'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
      if (response.status === 409) throw Error('Invoice or bank entry changed. Refresh before reviewing again.')
      if (response.status === 422) {
        const { detail } = await response.json()
        throw Error(typeof detail === 'string' ? detail.replaceAll('_', ' ') : 'Check amounts, dates and evidence.')
      }
      if (!response.ok) throw Error(response.status >= 500 ? 'Result unknown. Retry this confirmation.' : 'Access unavailable.')
      await reload()
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  const decimal = (v?: string | null) => v ? rupees(v).replace(/[₹,]/g, '') : ''
  return <section className="collections">
    {!credit && <h2>Collections</h2>}
    {p.bank_hold && !credit && <p className="notice">Bank review pending · Reminders paused.
      {role !== 'viewer' && <Link to="/bank"> Review credits</Link>}</p>}
    {p.blockers.map(e => <p className="notice" key={e.request_id}>
      Buyer on hold · {recorded[e.action]} · {e.evidence} · <Link to={'/invoices/' + e.invoice}>Review {p.choices[e.invoice][0]}</Link>
    </p>)}
    {p.due && <p>Promise due {date(p.due)} · Shortfall {rupees(p.shortfall!)}</p>}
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
    {role !== 'viewer' && <form onSubmit={event => { event.preventDefault(); submit(new FormData(event.currentTarget)) }}>
      <fieldset hidden={!!review} disabled={!!review}>
        {!credit && <label>Collection action<select value={action} onChange={e => { choose(e.target.value as Input['action']); setUseDraft(false); setError('') }}>
          {Object.entries(labels).filter(([key]) => role === 'owner' || ['promise','claim','hold','prepare','uncertain'].includes(key))
            .map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>}
        {!credit && action === 'receipt' && draft && <button type="button" onClick={() => setUseDraft(true)}>Load prepared receipt</button>}
        <div key={action + useDraft}>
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
          <label>Evidence or reason<input required maxLength={500} name="evidence" defaultValue={source?.evidence} /></label>
        </div>
        <button>Review change</button>
      </fieldset>
      {review && <div className="notice">
        <b>{labels[action]} {review.amount && rupees(review.amount)}</b>
        <p>{review.evidence} {review.account} {review.transaction} {review.day && date(review.day)} {review.kind}</p>
        {proof && <p>{targets.find(t => t.request_id === review.target)?.transaction} · Updates promise credit only</p>}
        {review.target && <p>Linked to {targets.find(t => t.request_id === review.target)?.evidence}</p>}
        {review.bank_time && <p>Bank time {checked(review.bank_time)}</p>}
        {changes(review).map(([k, value]) => <p key={k}>{p.choices[k][0]} · {rupees(p.choices[k][1])} → {rupees(String(value))}</p>)}
        {bank && <p>Unapplied {rupees(String(BigInt(review.amount!) - total(review)))}</p>}
        <button type="button" disabled={busy} onClick={() => void save(review)}>{action === 'receipt' ? 'Verify and approve' : 'Confirm change'}</button>
        <button type="button" className="secondary" disabled={busy} onClick={() => setReview(undefined)}>Edit</button>
      </div>}
      {error && <p role="alert">{error} <button type="button" onClick={() => location.reload()}>Refresh</button></p>}
    </form>}
  </section>
}
