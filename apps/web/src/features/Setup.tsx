import { useState, type FormEvent } from 'react'
import type { components } from '../schema'

type Review = components['schemas']['RegistrationReview']
type Props = {
  csrf: string
  busy: boolean
  refresh: () => Promise<void>
  open: (bid: string) => void
  create: (details: Record<string,string>, confirmed: string[]) => Promise<void>
}

export function Setup({csrf, busy, refresh, open, create}: Props) {
  const [company, setCompany] = useState('')
  const [language, setLanguage] = useState('English')
  const [review, setReview] = useState<Review>()
  const [checking, setChecking] = useState(false)
  const [error, setError] = useState('')
  const [id, setId] = useState(() => crypto.randomUUID())
  const details = { company: company.trim(), language, request_id: id }

  async function check(event: FormEvent) {
    event.preventDefault()
    if (checking || busy) return
    setChecking(true)
    setError('')
    try {
      const response = await fetch('/api/v1/register/review', {
        method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
        signal:AbortSignal.timeout(15000),
        body:JSON.stringify(details),
      })
      if (response.status === 401 || response.status === 403) await refresh()
      if (!response.ok) throw new Error()
      setReview(await response.json())
    } catch {
      setError('Couldn’t check trial eligibility. Retry or refresh to verify your session.')
    } finally { setChecking(false) }
  }

  if (!review) return <form onSubmit={check} onChange={() => setId(crypto.randomUUID())}>
    <p>Step 1 of 2 · Business details</p>
    <label>Business name<input required maxLength={120} autoComplete="organization" disabled={checking}
      value={company} onChange={e=>setCompany(e.target.value)}/></label>
    <label>Preferred language<select disabled={checking} value={language} onChange={e=>setLanguage(e.target.value)}>
      <option>English</option><option>Hindi</option>
    </select></label>
    <button disabled={checking || !details.company}>{checking?'Checking…':'Review details'}</button>
    {error && <p role="alert">{error}</p>}
  </form>

  const duplicate = review.matches.length > 0
  return <form onSubmit={e=>{
    e.preventDefault()
    void create(details, review.matches).then(()=>setReview(undefined))
  }}>
    <p>Step 2 of 2 · Review</p>
    <strong style={{overflowWrap:'anywhere'}}>{details.company} · {language}</strong>
    <p>{review.eligible ? 'Your 14-day trial starts when you create this workspace.' :
      'This workspace will be read-only until an administrator approves access. You can request access from Account.'}</p>
    {duplicate && <>
      <p role="alert">You already own a business with this name. A separate workspace starts empty and needs its own approval.</p>
      {review.matches.map(bid=><button key={bid} type="button" disabled={busy} onClick={()=>open(bid)}>
        Open existing business · {bid.slice(0,8)}
      </button>)}
      <label className="setup"><input type="checkbox" required/> I want a separate business with the same name</label>
    </>}
    <button disabled={busy}>{duplicate?'Create separate workspace':'Create workspace'}</button>
    <button type="button" disabled={busy} onClick={()=>setReview(undefined)}>Edit details</button>
  </form>
}
