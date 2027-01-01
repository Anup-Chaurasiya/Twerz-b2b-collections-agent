import { useState, type FormEvent } from 'react'
import type { components } from '../schema'
import { rupees, checked } from './amounts'

type Item = components['schemas']['QueueItem']
type Change = components['schemas']['PlanChange']

export function PlanForm({bid,csrf,item,staff,saved,refreshSession}:{
  bid:string, csrf:string, item?:Item, staff?:boolean, saved:()=>void, refreshSession?:()=>void
}) {
  const [key,setKey] = useState(()=>crypto.randomUUID())
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const plan = item?.plan
  const action = !item?'order':!staff?'cancel':plan?.ends?'refund':'settle'
  const remaining = 149900-(plan?.refunded ?? 0)
  const label = {
    order:'Approve 30 days for ₹1,499', cancel:item?.decision?'Cancel at period end':'Withdraw renewal',
    settle:'Verified settlement', refund:'Record verified refund',
  }[action]
  const available = remaining>0 && item?.decision!=='declined' && (staff || !plan?.cancelled)
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault()
    if (busy) return
    const data = new FormData(e.currentTarget)
    const [whole,fraction=''] = String(data.get('amount') ?? '1499').split('.')
    const paise = action==='cancel'?0:Number(whole)*100+Number(fraction.padEnd(2,'0'))
    if (paise>remaining || (action==='refund' && !paise)) return setError('Check the remaining refundable amount.')
    const body:Change = {action,bid,request_id:key,ticket:item?.ticket ?? key,
      access_version:staff?item?.version:null,version:plan?.plan_version ?? 0,paise,message:label,
      reference:staff?String(data.get('reference')).trim().toUpperCase():null}
    setBusy(true)
    setError('')
    try {
      const response = await fetch('/api/v1/billing',{method:'POST',body:JSON.stringify(body),
        headers:{'Content-Type':'application/json','X-CSRF-Token':csrf}})
      if (response.status===401) refreshSession?.()
      if (!response.ok && !staff) return setError('Refresh requests and check for an existing renewal before trying again.')
      if (!response.ok) return setError('Check the request, amount and reference. Refresh requests before retrying.')
      saved()
      if (!staff && action==='cancel') refreshSession?.()
    } catch {
      setError('Connection interrupted. Retry without editing or refresh requests to check the outcome.')
    } finally { setBusy(false) }
  }
  return <div className="plan-action">
    {!item && <p>Proposed price · ₹1,499 for 30 days. Your term starts when payment is verified or current access ends, whichever is later. No automatic charge.</p>}
    {plan && <p>30 days · ₹1,499 {plan.ends && plan.starts && <>· {checked(plan.starts)} to {checked(plan.ends)}</>}
      {plan.cancelled && <strong> · Cancelled</strong>}
      {!!plan.refunded && <> · Refunded {rupees(String(plan.refunded))}</>}</p>}
    {available && <details>
      <summary>{label}</summary>
      <form onSubmit={submit} onChange={()=>{setKey(crypto.randomUUID());setError('')}}>
        <fieldset disabled={busy}>
          {staff && <>
            <small>Check the business and settled amount in private records. Enter only a unique internal verification ID. No money moves here.</small>
            <label>Verification ID<input required name="reference" pattern="[a-zA-Z0-9_\-]{6,80}" title="6–80 letters, digits, underscores or hyphens"/></label>
            {action==='refund' && <label>Refund in rupees (up to {rupees(String(remaining))})
              <input required inputMode="decimal" name="amount" pattern="[0-9]{1,4}([.][0-9]{1,2})?" /></label>}
          </>}
          {!staff && <small>Cancellation preserves paid days. A full refund ends the refunded term immediately. You can still export records and get support.</small>}
          <button>{busy?'Saving…':'Confirm · '+label}</button>
          {error && <p role="alert">{error}</p>}
        </fieldset>
      </form>
    </details>}
  </div>
}
