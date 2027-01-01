import { useState } from 'react'
import type { components } from '../schema'

type Step = components['schemas']['Step']
type Proof = components['schemas']['Proof']

export function Security({method, csrf, signup, finished, check, reference, recovering}: {
  method: 'setup' | 'passkey' | 'totp', csrf: string, signup: boolean, finished: (signedIn:boolean) => Promise<void>
  reference?: string, recovering?: boolean, check: () => Promise<void>
}) {
  const [step, setStep] = useState<Step>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const setup = method === 'setup'
  const supported = typeof PublicKeyCredential !== 'undefined' &&
    !!PublicKeyCredential.parseCreationOptionsFromJSON && !!PublicKeyCredential.parseRequestOptionsFromJSON

  async function send(body: Partial<Proof>): Promise<Step> {
    const response = await fetch('/api/v1/security', {
      method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},
      body:JSON.stringify(body), signal:AbortSignal.timeout(15000),
    })
    if (!response.ok) throw response.status
    return response.json()
  }

  async function run(action: Proof['action'], code = '') {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      let next = await send({action, code})
      for (let i = 0; i < 2 && next.options; i++) {
        const credential = next.action === 'create'
          ? await navigator.credentials.create({publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(
            next.options as unknown as PublicKeyCredentialCreationOptionsJSON)})
          : await navigator.credentials.get({publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(
            next.options as unknown as PublicKeyCredentialRequestOptionsJSON)})
        if (!(credential instanceof PublicKeyCredential)) throw Error()
        next = await send({action:'confirm', credential:credential.toJSON() as Record<string, unknown>})
      }
      if (next.action === 'done') await finished(action !== 'cancel')
      else setStep(next)
    } catch (reason) {
      if (reason === 401 || (reason === 403 && !code) || reason instanceof TypeError ||
          (reason instanceof DOMException && reason.name === 'TimeoutError')) await check()
      setError(reason === 429 ? 'Too many attempts. Sign in again in 15 minutes.' :
        reason === 403 && code ? 'Check the code and your device clock. Wait for a new code if you already used this one.' :
        'Verification didn’t finish. Please retry or start sign-in again.')
    } finally {
      setBusy(false)
    }
  }

  return <>
    <h1>{recovering ? 'Replace your security method' : setup ? 'Secure your account' : 'Verify your identity'}</h1>
    {recovering && <p role="status">Recovery approved. Other sessions have been signed out. Verify your new method to replace the old one.</p>}
    {signup && <ol className="vg-steps" aria-label="Workspace setup"><li>Account</li><li aria-current="step">Security</li><li>Business</li></ol>}
    {step?.action === 'code' ? <>
      {step.secret && <>
        <p>Scan this QR code in your authenticator app. Keep the setup key private.</p>
        <img width="184" height="184" src={step.qr} alt="Authenticator setup QR code"/>
        <details><summary>Enter a setup key instead</summary><strong>{step.secret}</strong></details>
      </>}
      <form onSubmit={event => {
        event.preventDefault()
        const form = event.currentTarget
        void run('confirm', String(new FormData(form).get('code')))
        form.reset()
      }}>
        <label>Authenticator code<input required name="code" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} placeholder="6 digits"/></label>
        <button disabled={busy}>Verify code</button>
      </form>
    </> : <>
      <p>{setup ? 'Choose one method for future sign-ins. A passkey uses your device lock. An authenticator app generates six-digit codes.' :
        method === 'passkey' ? 'Use your saved passkey to continue.' : 'Open your authenticator app to get your code.'}</p>
      {method !== 'totp' && (supported ? <button className="choice" disabled={busy} onClick={() => void run('passkey')}>
        {setup ? 'Create a passkey' : 'Use passkey'}
      </button> : <p>Use a current browser on a secure connection for passkeys.</p>)}
      {method !== 'passkey' && <button className="choice" disabled={busy} onClick={() => void run('totp')}>Use authenticator app</button>}
    </>}
    {busy && <p role="status">Checking security…</p>}
    {error && <p role="alert">{error}</p>}
    {reference && <details>
      <summary>Lost your security device?</summary>
      <p>Contact support through your agreed channel for an identity check. Share only this reference during the review.</p>
      <code>{reference}</code>
      <p>Keep this tab open. Sign-in expires five minutes after the first check. If it expires, sign in again for a new reference.</p>
      <button type="button" disabled={busy} onClick={() => void check()}>Check recovery approval</button>
    </details>}
    <div className="vg-help"><button disabled={busy} onClick={() => void run('cancel')}>Cancel sign-in</button></div>
  </>
}
