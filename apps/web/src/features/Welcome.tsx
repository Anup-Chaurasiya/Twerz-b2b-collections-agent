import { ArrowRight, CircleHelp, Mail } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Brand } from './Frame'
import './welcome.css'

const notes = {
  Help: 'Return with the same sign-in method you used the first time. If you received an invitation, sign in with the invited address and enter your code.',
  Privacy: 'Google verifies your identity when you choose Google. For email sign-in, Twerz sends a one-time code to your work address through its email service.',
  Terms: 'The first eligible business gets a 14-day trial per verified owner. Additional trials need approval. When access expires, your records stay available to view.',
}

export function Welcome({children, logout, support}: {children: ReactNode, logout?: ReactNode, support?: ReactNode}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [topic, setTopic] = useState<keyof typeof notes>('Help')
  function explain(key: keyof typeof notes) {
    setTopic(key)
    dialog.current?.showModal()
  }
  return <div className="vg-welcome">
    <div className="vg-top">
      <Brand/>
      {logout ?? <button onClick={() => explain('Help')}><CircleHelp size={23}/> Help</button>}
    </div>
    <main className="access gate">{children}</main>
    <div className="vg-story">
      <div className="vg-pitch">
        <h2>Get paid without <span>losing track of</span> <em>relationships.</em></h2>
        <p>AI-powered receivables management to track overdue invoices, follow up on payment commitments and resolve payment issues while keeping buyer relationships on track.</p>
      </div>
    </div>
    <div className="vg-foot">
      <button onClick={() => explain('Privacy')}>Privacy</button> ·
      <button onClick={() => explain('Terms')}>Terms</button> ·
      <a href="/status">Service status</a>
    </div>
    <dialog ref={dialog} aria-labelledby="vg-topic">
      <h2 id="vg-topic">{topic === 'Terms' ? 'Trial terms' : topic === 'Privacy' ? 'Sign-in privacy' : 'Sign-in help'}</h2>
      <p>{notes[topic]}</p>
      {support}
      <form method="dialog"><button>Close</button></form>
    </dialog>
  </div>
}

export function Methods({remember, migration, email:enabled, signup, google, sent, setSent}: {
  remember: (moving?: boolean) => void, migration: boolean, email: boolean, signup: boolean, google: boolean
  sent: boolean, setSent: (sent: boolean) => void
}) {
  const field = useRef<HTMLInputElement>(null)
  const recovery = useRef<HTMLDetailsElement>(null)
  const [email,setEmail] = useState('')
  const [needsTransfer,setNeedsTransfer] = useState(false)
  const [busy,setBusy] = useState<'start'|'verify'|null>(null)
  const sending = busy === 'start'
  const request = useRef<AbortController | null>(null)
  useEffect(() => () => request.current?.abort(), [])
  const [error,setError] = useState('')
  const [cooldown,setCooldown] = useState(0)
  const resendAt = useRef(0)
  const code = useRef<HTMLInputElement>(null)
  const ticket = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!cooldown) return
    const timer = window.setTimeout(() => setCooldown(Math.max(0, Math.ceil((resendAt.current - Date.now()) / 1000))), 1000)
    return () => window.clearTimeout(timer)
  },[cooldown])
  useEffect(() => {
    if (busy !== 'verify') {
      if (sent) code.current?.focus()
      else if (needsTransfer) field.current?.focus()
    }
  },[sent,busy,needsTransfer])

  async function submit(action:'start'|'verify') {
    if (busy || !enabled || (needsTransfer && !migration)) return
    const controller = new AbortController()
    request.current = controller
    const timeout = window.setTimeout(() => controller.abort(), 15000)
    setBusy(action)
    if (action === 'start') setSent(true)
    setError('')
    const transfer = action === 'verify' ? ticket.current?.value.trim() : undefined
    const body = action === 'start' ? {email: email.trim()} : {code: code.current?.value, ticket: transfer || undefined}
    if (code.current) code.current.value = ''
    if (ticket.current) ticket.current.value = ''
    try {
      const response = await fetch('/api/v1/email/' + action, {
        method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(body), signal: controller.signal,
      })
      if (action === 'start' && response.status !== 204) setSent(false)
      const detail = response.status === 403 && action === 'verify'
        ? (await response.json().catch(() => null))?.detail : undefined
      controller.signal.throwIfAborted()
      if (detail === 'Account transfer required or unavailable') {
        setSent(false)
        setNeedsTransfer(true)
        if (transfer) setError('The transfer code is invalid or expired. Contact support for a new one.')
      }
      else if (response.status === 429) setError('Too many requests. Wait a while before trying again.')
      else if (response.status >= 500 && action === 'verify') setError('Verification is temporarily unavailable. Please try again later.')
      else if (response.status !== 204) setError(action === 'start'
        ? 'We couldn’t send a code. Please try again.'
        : transfer ? 'Check your email and migration codes. If either expired, request a new one.'
        : 'Check your latest code. If it expired, request a new one.')
      else if (action === 'start') {
        resendAt.current = Date.now() + 60000
        setCooldown(60)
      } else {
        remember(!!transfer)
        window.location.replace('/')
      }
    } catch {
      if (action === 'start') setSent(false)
      setError(controller.signal.aborted
        ? action === 'start' ? 'Sending timed out. Wait one minute, then request a new code.'
          : 'Verification timed out. Refresh to check your sign-in before trying again.'
        : 'Connection lost. Check your connection and try again.')
    } finally {
      window.clearTimeout(timeout)
      request.current = null
      setBusy(null)
    }
  }

  return <div className="vg-methods">
    <form method="post" onSubmit={event => {
    event.preventDefault()
    void submit(sent ? 'verify' : 'start')
  }}>
    {sent ? <>
      <div className="vg-recipient" role="status">
        <Mail size={20} aria-hidden="true"/>
        <div>{sending ? 'Sending a code to' : 'Code sent to'} <b>{email}</b><small>Enter the code in this tab within 5 minutes.</small></div>
      </div>
      <label>Email code<input className="vg-code" placeholder="------" ref={code} autoComplete="one-time-code" inputMode="numeric"
        pattern="[0-9]{6}" maxLength={6} required disabled={busy === 'verify'}/></label>
      {migration && <details open={needsTransfer || undefined}>
        <summary>Move an existing email account</summary>
        <p>Enter the one-time code from support. You’ll also need your existing passkey or authenticator.</p>
        <label>{needsTransfer ? 'Email migration code' : 'Email migration code (optional)'}<input ref={ticket} type="password" required={needsTransfer} autoComplete="off" disabled={!!busy}/></label>
      </details>}
    </> : <label>Work email
      <span><Mail size={25}/><input type="email" autoComplete="email" required maxLength={254}
        ref={field} value={email} onChange={event => {setEmail(event.target.value); setNeedsTransfer(false); setError('')}} disabled={!!busy || !enabled}
        aria-describedby={enabled ? undefined : 'email-unavailable'}
        pattern=".+@.+[.].+" placeholder="you@company.com" name="email"/></span>
    </label>}
    {needsTransfer && !sent && <p role="status">Email verified. This address belongs to an earlier account. {migration
      ? 'Get a transfer code from support first. Then request a fresh email code and enter both codes.'
      : 'Contact support to transfer your account. Another email code alone won’t sign you in.'}</p>}
    {error && <p role="alert">{error}</p>}
    {enabled ? <button disabled={!!busy || (needsTransfer && !sent && (!migration || !!cooldown))}>{sending ? 'Sending code…' : busy ? 'Verifying code…' : sent ? 'Verify email' : needsTransfer && !migration ? 'Account transfer required' : 'Email me a code'} <ArrowRight size={25}/></button>
      : <p id="email-unavailable" role="status">Email codes are unavailable on this server. If you signed up with email, contact your administrator.</p>}
    {sent && <div className="vg-help">
      <button type="button" disabled={!!busy || !!cooldown} onClick={() => void submit('start')}>
        {cooldown ? `Resend in ${cooldown}s` : 'Resend code'}
      </button>
      <button type="button" disabled={!!busy} onClick={() => { setSent(false); setError('') }}>Change email</button>
    </div>}
  </form>
  {!sent && !signup && !needsTransfer && <details className="vg-migration" ref={recovery}>
    <summary>Forgot your password?</summary>
    {enabled && <>
      <p>Work email uses a new code each time. There’s no password to reset. Use the address you signed up with.</p>
      <div className="vg-help"><button type="button" disabled={!!busy} onClick={() => {
        if (recovery.current) recovery.current.open = false
        field.current?.focus()
      }}>Get a sign-in code</button></div>
    </>}
    {google && <p>Signed up with Google? <a href="https://accounts.google.com/signin/recovery">Recover your Google account</a></p>}
    <p>If you lost your passkey or authenticator, contact support for identity verification.</p>
  </details>}
  {!sent && google && <>
    {enabled && <div className="vg-or">or</div>}
    <a onClick={() => remember()} href="/api/v1/login?method=google">
      <svg width="28" height="28" viewBox="0 0 24 24" aria-hidden="true">
        <path fill="#4285f4" d="M22.6 12.3c0-.8-.1-1.5-.2-2.2H12v4.2h6a5.2 5.2 0 0 1-2.2 3.4l3.5 2.7c2.1-2 3.3-4.7 3.3-8.1"/>
        <path fill="#34a853" d="M12 23c3 0 5.5-1 7.3-2.6l-3.5-2.7A6.6 6.6 0 0 1 5.7 14L2 16.8A11 11 0 0 0 12 23"/>
        <path fill="#fbbc05" d="M5.7 14a7 7 0 0 1 0-4L2 7.2a11 11 0 0 0 0 9.6Z"/>
        <path fill="#ea4335" d="M12 5.3c1.7 0 3.1.6 4.3 1.7l3.2-3.1A11 11 0 0 0 2 7.2L5.7 10A6.6 6.6 0 0 1 12 5.3"/>
      </svg>{signup ? 'Sign up with Google' : 'Continue with Google'}</a>
  </>}
  </div>
}
