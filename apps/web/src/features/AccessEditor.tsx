import { useState, type FormEvent } from 'react'
import { ArrowRight, CircleCheck } from 'lucide-react'
import { ChangeError, day, instant, platformWrite, previewPeriod, type BusinessAccess, type Expiry, type Period } from './platformApi'
import { SessionExpired } from './session'

const labels = { approve: 'Approve 14-day trial', activate: 'Activate access', extend: 'Extend trial' }

type Props = {
  business: BusinessAccess, csrf: string, updated: () => void,
  reviewRequest: () => void, refreshSession: () => void,
}

export function AccessEditor({ business, csrf, updated, reviewRequest, refreshSession }: Props) {
  const [action, setAction] = useState<Period['action']>(business.status === 'pending' ? 'approve' : 'activate')
  const [period, setPeriod] = useState('1')
  const [until, setUntil] = useState('')
  const [reason, setReason] = useState('')
  const [review, setReview] = useState<{ result: Expiry, key: string }>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const custom = action === 'extend' || (action === 'activate' && period === 'custom')
  const data: Period = {
    bid: business.bid, version: business.version, action,
    ...(custom ? { end_date: until } : action === 'activate' ? { months: Number(period) as Period['months'] } : {}),
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy || !reason.trim()) return
    setBusy(true)
    setError('')
    try {
      if (!review) {
        const result = await previewPeriod(csrf, data)
        setReview({ result, key: crypto.randomUUID() })
      } else {
        await platformWrite('terms', csrf, {
          ...data, reason: reason.trim(), request_id: review.key, reviewed_day: review.result.last_active_day,
        })
        updated()
      }
    } catch (error) {
      if (error instanceof SessionExpired) refreshSession()
      else if (error instanceof ChangeError) setError(error.message)
      else setError(review ? 'Couldn’t confirm the change. Retry with the same details or refresh to check access.' :
        'Couldn’t check the expiry date. Check your connection and retry.')
    } finally { setBusy(false) }
  }

  if (business.renewal_pending) return <div className="pa-edit">
    <h2>Renewal pending</h2>
    <p>Review the owner’s request before making another access change.</p>
    <button onClick={reviewRequest}>Review renewal <ArrowRight size={17}/></button>
  </div>

  return <form className="pa-edit" onSubmit={submit}>
    <h2>{review ? 'Confirm new access' : 'Manage access'}</h2>
    <fieldset disabled={busy}>
      {review ? <>
        <div className="pa-review">
          <b>{business.name}</b><small>{business.bid}</small>
          <p>{labels[action]}{data.months && ' · ' + data.months + (data.months === 1 ? ' month' : ' months')}</p>
          <b>Last active day · {day(review.result.last_active_day)}</b>
          <small>Access ends {instant(review.result.until_at)}</small>
          <p>{reason.trim()}</p>
        </div>
        <button><CircleCheck size={18}/>{busy ? 'Saving…' : 'Confirm access change'}</button>
        <button type="button" className="pa-secondary" onClick={() => { setReview(undefined); setError('') }}>Edit details</button>
      </> : <>
        <label>Action<select value={action} onChange={e => setAction(e.target.value as Period['action'])}>
          {business.status === 'pending' && <option value="approve">{labels.approve}</option>}
          <option value="activate">{business.status === 'active' ? 'Renew access' : labels.activate}</option>
          {business.trial_eligible && <option value="extend">{labels.extend}</option>}
        </select></label>
        {action === 'activate' && <label>Access period<select value={period} onChange={e => setPeriod(e.target.value)}>
          {[1, 3, 6, 12].map(n => <option key={n} value={n}>{n} month{n > 1 ? 's' : ''}</option>)}
          <option value="custom">Custom end date</option>
        </select></label>}
        {custom && <label>Last active day (IST)<input type="date" required max="9998-12-31" value={until} onChange={e => setUntil(e.target.value)}/></label>}
        <label>Reason for change<textarea required maxLength={180} rows={3} value={reason}
          placeholder="Add a note for the access history" onChange={e => setReason(e.target.value)}/></label>
        <button disabled={!reason.trim() || (custom && !until)}>{busy ? 'Checking…' : 'Review change'} <ArrowRight size={17}/></button>
      </>}
    </fieldset>
    {error && <p role="alert">{error}</p>}
  </form>
}
