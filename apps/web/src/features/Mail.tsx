import { useEffect, useState } from 'react'
import { checked, rupees } from './amounts'
import type { components } from '../schema'

type Command = components['schemas']['MailCommand']
type Draft = { rule?: string, address: string, subject: string, body: string, expires: string, proof?: string, proof_version?: string }
type Event = { mode?:string, rule?:string, id: string, at: string, invoice?: string, wake?: string, action: string, address?: string, sender?: string, message?: string,
  purpose?: string, draft?: Draft, fingerprint?: string, reasons?: string[], submission?: string, target?: string }
type PlanDay = {day:string, decision:string, amount:string, address:string, bill:string, reasons:string[], mode:string}
type Thread = { rule?:Partial<Command> & {id?: string}, week?: PlanDay[], revision: number, version: number, events: Event[], policy: Partial<Command>, proofs: Record<string,string> }

function Envelope({ draft }: {draft: Draft}) {
  return <article className="envelope">
    <small>From · collections@example.test</small><small>To · {draft.address}</small>
    <h3>{draft.subject}</h3>
    <p style={{ whiteSpace: 'pre-wrap' }}>{draft.body}</p>
    <small>{draft.proof ? 'Proof ' + draft.proof + ' · version ' + draft.proof_version : 'No attachments'}</small>
    <small>Approval expires {new Date(draft.expires).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST</small>
  </article>
}

export function Mail({ reviewEnabled, invoice, version, csrf, reload, held = false }: {reviewEnabled?: boolean, held?: boolean, invoice: string, version: number, csrf: string, reload: () => Promise<unknown>}) {
  const [thread, setThread] = useState<Thread>()
  const [preview, setPreview] = useState<Event>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [status, setStatus] = useState('')
  const [address, setAddress] = useState('')
  const [language, setLanguage] = useState('en')
  const [message, setMessage] = useState('')
  const [proof, setProof] = useState('')
  const [retry, setRetry] = useState<{payload: string, id: string}>()
  async function suggest() {
    setBusy(true)
    setError('')
    setPreview(undefined)
    setStatus('')
    try {
      const response = await fetch('/api/v1/draft/' + invoice + '?version=' + version + '&language=' + language, {
        method: 'POST', headers: { 'X-CSRF-Token': csrf },
      })
      if (!response.ok) throw Error('Refresh the invoice and check holds. You can edit the courtesy line manually.')
      const draft: components['schemas']['Wording'] = await response.json()
      setMessage(draft.greeting)
      setStatus((draft.mode === 'manual' ? 'Manual fallback' : draft.mode) + ' · Check the wording and preview the exact email.')
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  async function post(path: string, body?: object) {
    if (!navigator.onLine) throw Error('Reconnect to review email.')
    const response = await fetch('/api/v1/mail' + path, { method: 'POST', headers: {'Content-Type':'application/json','X-CSRF-Token':csrf}, body:JSON.stringify(body) })
    const data = await response.json()
    if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Check the fictional address and fields.')
    return data
  }
  async function run(fields?: Partial<Command>, path = '') {
    setBusy(true)
    setError('')
    setStatus('')
    try {
      if (fields || path) {
        const body = { ...fields, invoice, version, revision: thread?.revision }
        const payload = JSON.stringify(body)
        const id = retry?.payload === payload ? retry.id : crypto.randomUUID()
        if (fields) setRetry({ payload, id })
        const e: Event = await post(path, fields && { ...body, request_id: id })
        setRetry(undefined)
        setPreview(e.action === 'preview' ? e : undefined)
        setStatus([e.action, ...(e.reasons ?? [])].join(' · '))
      }
      const next: Thread = await post('/thread/' + invoice)
      if (!thread && next.rule?.address) {
        setAddress(next.rule.address)
        setLanguage(next.rule.language ?? 'en')
      }
      setThread(next)
      if (version !== next.version) await reload()
    } catch (e) { setError((e as Error).message) }
    finally { setBusy(false) }
  }
  const rule = thread?.rule
  const forecast = [...(thread?.events ?? [])].reverse().find(e=>e.action==='forecast' && e.rule===rule?.id && e.mode==='shadow')
  const started = new Set(thread?.events.filter(e => e.action === 'submitting').map(e => e.submission))
  const queued = thread?.events.filter(e => e.invoice === invoice && e.action === 'approved' && !thread.events.some(x =>
    (x.action === 'cancel' && x.target === e.target && !started.has(e.submission)) ||
    (x.submission === e.submission && ['blocked','acknowledged','rejected'].includes(x.action))))
  const waiting = [...(thread?.events ?? [])].reverse().find(e => e.wake && queued?.some(q => q.submission === e.submission))
  useEffect(() => {
    if (!waiting?.wake || queued?.some(q => q.submission === waiting.submission && q.draft?.rule) || busy || error) return
    const delay = Math.max(1000, Date.parse(waiting.wake) - Date.now())
    const timer = window.setTimeout(() => void run(undefined, '/dispatch/' + waiting.submission), delay)
    return () => window.clearTimeout(timer)
  })
  return <details className="mail reply-review" onToggle={e => { if (e.currentTarget.open && !thread) void run() }}>
    <summary>Simulated email · owner review</summary>
    <p>Local inbox only. Use a fictional address ending in @example.test.</p>
    {held && <p className="notice">Buyer on hold. Balance reminders cannot be approved.</p>}
    {error && <p role="alert">{error}</p>}
    <button disabled={busy} className="secondary" onClick={() => void run()}>Refresh email</button>
    {thread && <fieldset disabled={busy}>
      <p>Check all bank accounts for this buyer through today (IST). This confirmation expires when the ledger changes or the day ends. It records no payment.</p>
      <button type="button" onClick={() => void run({action:'bank_check'})}>I checked today’s bank records</button>
      <legend>Business email · {thread.policy.enabled ? 'enabled' : 'off'}</legend>
      <form className="mail-policy" key={JSON.stringify(thread.policy)} onSubmit={e => {
        e.preventDefault()
        const f = new FormData(e.currentTarget)
        void run({action:'policy', enabled:true, start:Number(f.get('start')), end:Number(f.get('end')), cap:Number(f.get('cap'))})
      }}>
        <label>Weekdays from (IST hour)<input type="number" name="start" required min="0" max="23" defaultValue={thread.policy.start ?? 9}/></label>
        <label>Until (IST hour)<input type="number" name="end" required min="1" max="24" defaultValue={thread.policy.end ?? 18}/></label>
        <label>Emails per buyer in 24 hours<input type="number" name="cap" required min="1" max="3" defaultValue={thread.policy.cap ?? 1}/></label>
        <button>Enable simulated email</button>
        <button type="button" className="secondary" onClick={() => void run({action:'policy',enabled:false})}>Disable business email</button>
      </form>
      <h3>Recipient and permissions</h3>
      <label>Fictional email<input type="email" placeholder="accounts@example.test" value={address} onChange={e => {setAddress(e.target.value); setPreview(undefined)}}/></label>
      <div className="mail-actions">
        <button onClick={() => void run({action:'grant',address})}>Grant balance permission</button>
        <button className="secondary" onClick={() => void run({action:'revoke',address})}>Revoke</button>
        <button className="secondary" onClick={() => void run({action:'grant',address,purpose:'documents'})}>Allow checked attachments</button>
        <button className="secondary" onClick={() => void run({action:'revoke',address,purpose:'documents'})}>Revoke attachments</button>
        <button className="secondary" onClick={() => void run({action:'stop'})}>Record buyer opt-out</button>
      </div>
      <button className="secondary" onClick={() => void run({action:'contact'})}>Count a manual contact</button>
      <h3>Reminder schedule</h3>
      <p>One bill per reminder. Set the recipient above and language below. Daily checks use the business hours and buyer limit above.</p>
      <form key={rule?.id} className="mail-policy" onSubmit={e => {
        e.preventDefault()
        const f = new FormData(e.currentTarget)
        void run({action:'rule',address,language:language as Command['language'],mode:f.get('mode') as Command['mode'],
          template:f.get('template') as Command['template'],overdue:Number(f.get('days')),ceiling:String(f.get('limit')),
          snooze:String(f.get('snooze')) || null,standing_until:String(f.get('expiry')) || null,
          holidays:String(f.get('holidays')).split(',').map(v=>v.trim()).filter(Boolean)})
      }}>
        <label>Mode<select name="mode" defaultValue={thread.week?.[0]?.mode ?? 'off'}>
          <option value="off">Off</option><option value="shadow">Shadow · preview only</option><option value="review">Owner review · local inbox</option>
        </select></label>
        <label>Template<select name="template" defaultValue={rule?.template}><option value="balance-v1">Balance review</option><option value="confirm-v1">Confirm balance</option></select></label>
        <label>Days overdue<input name="days" type="number" min="1" max="365" required defaultValue={rule?.overdue ?? 1}/></label>
        <label>Buyer limit in paise<input name="limit" inputMode="numeric" pattern="[1-9][0-9]{0,13}" required defaultValue={rule?.ceiling ?? "100000000"}/></label>
        <label>Skip dates (YYYY-MM-DD, comma separated)<input name="holidays" defaultValue={rule?.holidays?.join(", ")}/></label>
        <label>Snooze until<input name="snooze" type="date" defaultValue={rule?.snooze ?? ""}/></label>
        <label>Approve fixed template through (shadow only)<input name="expiry" type="date" defaultValue={rule?.standing_until ?? ""}/></label>
        <button>Save schedule</button>
        <button type="button" className="secondary" onClick={() => void run({action:'rule',mode:'off'})}>Stop schedule</button>
      </form>
      {!!thread.week?.length && <section aria-label="Seven day preview">
        <h3>Next seven days · {thread.week[0].mode}</h3>
        <p>{thread.week[0].bill} · {thread.week[0].address} · {rupees(thread.week[0].amount)} open today. Recheck the bank each day.</p>
        {thread.week.map(d => <div className="record" key={d.day}><b>{checked(d.decision)}</b>
          <p>{d.reasons.join(' · ') || (d.mode==='shadow'?'Would qualify · no delivery':'Ready for owner review')}</p></div>)}
      </section>}
      {forecast && <div>
        <p>Shadow check · {checked(forecast.at)} · {forecast.reasons?.join(' · ') || 'Would qualify'}</p>
        {forecast.message && <p>{forecast.message}</p>}
        <button onClick={()=>void run({action:'compare',target:forecast.id,enabled:true})}>I would send</button>
        <button className="secondary" onClick={()=>void run({action:'compare',target:forecast.id,enabled:false})}>I would skip</button>
      </div>}
      {[...thread.events].reverse().find(e=>['pause','resume'].includes(e.action))?.action==='pause' &&
        <form onSubmit={e=>{e.preventDefault(); void run({action:'resume',message:String(new FormData(e.currentTarget).get('review'))})}}>
          <label>Email paused · document the incident review<textarea name="review" required maxLength={500}/></label>
          <button>Resume manual review</button>
        </form>}
      <h3>Wording preview</h3>
      <form onChange={() => setPreview(undefined)} onSubmit={e => {
        e.preventDefault()
        void run({action:'preview',address,language:language as Command['language'],message,proof:proof || null})
      }}>
        <label>Email language<select value={language} onChange={e => setLanguage(e.target.value)}>
          <option value="en">English</option><option value="hi">Hindi</option><option value="hi-Latn">Hinglish</option>
        </select></label>
        <label>Checked attachment<select value={proof} onChange={e => setProof(e.target.value)}>
          <option value="">No attachment</option>{Object.keys(thread.proofs).map(id => <option key={id}>{id}</option>)}
        </select></label>
        {reviewEnabled && <button type="button" className="secondary" disabled={held || !!message} onClick={() => void suggest()}>Suggest courtesy line</button>}
        <label>Courtesy line<textarea maxLength={180} placeholder="Hello team, thank you for your time." value={message} onChange={e => setMessage(e.target.value)}/></label>
        <p>The server adds the balance and date. A new preview replaces any previous approval.</p>
        <button>Preview exact email</button>
      </form>
      {status && <p role="status">{status}</p>}
      {waiting?.wake && <p>Waiting until {new Date(waiting.wake).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST. Scheduled checks run in the local worker. Reopen manual email to resume manual checks.</p>}
      {preview?.draft && <><h3>Owner review</h3><Envelope draft={preview.draft}/>
        <button disabled={held || !!preview.reasons?.length} onClick={() => void run({action:'approve',target:preview.id,fingerprint:preview.fingerprint})}>Approve and queue</button></>}
      {queued?.map(e => <div key={e.id}>
        {e.draft && <Envelope draft={e.draft}/>}
        <div className="mail-actions">
          {e.draft?.rule ? <p>Local worker queue · refresh to check the outcome.</p> : <button onClick={() => void run(undefined,'/dispatch/'+e.submission)}>Dispatch or reconcile</button>}
          {!started.has(e.submission) && <button className="secondary" onClick={() => void run({action:'cancel',target:e.target})}>Cancel approval</button>}
        </div>
      </div>)}
      <form onSubmit={e => {
        e.preventDefault()
        const f = new FormData(e.currentTarget)
        const text = String(f.get('text'))
        void run(f.get('kind')==='reply' ? {action:'reply',message:text,address} : {action:'note',message:text})
      }}>
        <label>Log activity<select name="kind"><option value="note">Private call note</option><option value="reply">Simulate reply from address above</option></select></label>
        <label>Activity text<textarea name="text" maxLength={500} required/></label><button>Record activity</button>
      </form>
      <div className="case-columns">
      {['Thread', 'Local inbox'].map((title, index) => {
        const events = [...thread.events].reverse().filter(e => (e.action === 'accepted') === (index === 1))
        return <div key={title}><h3>{title}</h3>
        {!events.length && <p>{index ? 'No simulated deliveries.' : 'No activity yet.'}</p>}
        {events.map(e => <div className="record" key={e.id}>
        <b>{e.action === 'accepted' ? 'Local inbox · accepted' : e.action}</b>
        <small>{new Date(e.at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST · {e.sender || e.address} {e.purpose}</small>
        {e.submission && <small>{e.submission}</small>}
        {e.message}{e.reasons?.join(' · ')}
        {e.action === 'accepted' && e.draft && <Envelope draft={e.draft}/>}
      </div>)}
        </div>
      })}
      </div>
    </fieldset>}
  </details>
}
