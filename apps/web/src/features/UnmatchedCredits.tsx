import { useState } from 'react'
import type { components } from '../schema'
import { date, rupees } from './amounts'
import { paise } from './Collections'

type Credit = components['schemas']['Unmatched']
type Props = {
  expanded?: boolean, credits: Credit[], version: number, csrf: string, canEdit: boolean, reload: () => void
}

export function UnmatchedCredits({ expanded, credits, version, csrf, canEdit, reload }: Props) {
  const [review, setReview] = useState<Credit>()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  function prepare(form: FormData) {
    const get = (name: string) => String(form.get(name) ?? '').trim()
    setError('')
    try {
      setReview({ request_id: crypto.randomUUID(), version, account: get('account'),
        transaction: get('transaction'), amount: paise(get('amount')), day: get('day'), evidence: get('evidence') })
    } catch (e) { setError((e as Error).message) }
  }
  async function save(credit: Credit, form: HTMLFormElement) {
    setBusy(true)
    setError('')
    try {
      if (!navigator.onLine) throw Error('Offline. Reconnect to retry.')
      const response = await fetch('/api/v1/collections/unmatched', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(credit),
      })
      if (response.status === 409) throw Error('Books changed or credit already recorded. Refresh and check the transaction.')
      if (response.status === 422) throw Error('Check the amount, date and bank details.')
      if (response.status === 403) throw Error('Access unavailable.')
      if (!response.ok) throw Error('Result unknown. Retry this confirmation.')
      form.reset()
      setReview(undefined)
      reload()
    } catch (e) { setError(e instanceof TypeError ? 'Result unknown. Retry this confirmation.' : (e as Error).message) }
    finally { setBusy(false) }
  }
  const summary = (item: Credit) => <p key={item.request_id}>
    <strong>{rupees(item.amount)} · {item.transaction}</strong>
    <small>{item.account} · {date(item.day)} · {item.evidence}</small>
  </p>
  return <details className="unmatched" open={expanded}>
    <summary>Unmatched bank credits ({credits.length})</summary>
    <p>No invoice assigned. Once verified, use the same account, transaction ID, amount and date on the correct invoice.</p>
    {credits.map(summary)}
    {canEdit && <form onSubmit={event => {
      event.preventDefault()
      if (review) void save(review, event.currentTarget)
      else prepare(new FormData(event.currentTarget))
    }}>
      <fieldset hidden={!!review} disabled={!!review}>
        <label>Bank account reference<input name="account" required maxLength={120} /></label>
        <label>Bank transaction ID<input name="transaction" required maxLength={120} /></label>
        <label>Credit amount (₹)<input name="amount" required inputMode="decimal" /></label>
        <label>Bank value date<input name="day" type="date" required /></label>
        <label>Source evidence<input name="evidence" required maxLength={500} /></label>
      </fieldset>
      {review && <div>{summary(review)}No change to invoice balances or holds.</div>}
      <button disabled={busy}>{review ? 'Save unmatched credit' : 'Review unmatched credit'}</button>
      {review && <button type="button" disabled={busy} onClick={() => { setReview(undefined); setError('') }}>Edit</button>}
      {error && <p role="alert">{error} <button type="button" onClick={() => location.reload()}>Refresh</button></p>}
    </form>}
  </details>
}
