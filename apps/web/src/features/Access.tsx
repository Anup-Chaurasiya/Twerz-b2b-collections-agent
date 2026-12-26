import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useQuery, type UseQueryResult } from '@tanstack/react-query'
import type { components } from '../schema'
import { Books } from './Books'
import { Today } from './Today'
import './access.css'

type Profile = components['schemas']['Profile']

async function profile(): Promise<Profile> {
  const response = await fetch('/api/v1/session')
  if (!response.ok) throw new Error('Session unavailable')
  return response.json()
}

export function Access({ books = false, today = false }: { books?: boolean, today?: boolean }) {
  const session = useQuery({ queryKey: ['session'], queryFn: profile, retry: false, gcTime: 0 })
  const refresh = session.refetch
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel('vg-session')
    // Only a change signal crosses tabs. Fetch identity and permissions from the server.
    channel.onmessage = () => { void refresh() }
    return () => channel.close()
  }, [refresh])
  // A shared cookie can rotate in another tab. Discard every draft and code.
  return <AccessForm key={session.data?.csrf + '/' + session.data?.selected} session={session} books={books} today={today} />
}

function AccessForm({ session, books, today }: { session: UseQueryResult<Profile>, books: boolean, today: boolean }) {
  const user = session.data
  const pending = useRef<{ fingerprint: string, id: string } | null>(null)
  const current = user?.choices.find(item => item.bid === user.selected)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [code, setCode] = useState('')
  const [first, setFirst] = useState(false)

  async function submit(path: string, body: object = {}) {
    setBusy(true)
    setCode('')
    setError('')
    try {
      const result = await fetch('/api/v1/' + path, {
        method: 'POST', body: JSON.stringify(body),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': user?.csrf ?? '' },
      })
      if (result.status === 401) return location.reload()
      if (!result.ok) {
        if (result.status === 403 || result.status === 409) void session.refetch()
        setError(path === 'accept' ? 'Check the code and account. The invitation may have expired or already been used.'
          : 'Could not complete that action. Check your access and try again.')
      } else if (path === 'invite') {
        setCode((await result.json()).code)
        pending.current = null
        setError('')
      } else {
        if (typeof BroadcastChannel !== 'undefined') {
          const channel = new BroadcastChannel('vg-session')
          channel.postMessage('refresh')
          channel.close()
        }
        location.reload()
      }
    } catch {
      setError(path === 'invite' ? 'Connection lost. Retry with the same details to recover your invitation.' : 'Connection lost. Refresh to check your session.')
    } finally {
      setBusy(false)
    }
  }

  function form(event: FormEvent<HTMLFormElement>, path: string) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    if (path !== 'invite') return void submit(path, values)
    const fingerprint = JSON.stringify(values)
    if (pending.current?.fingerprint !== fingerprint) {
      pending.current = { fingerprint, id: crypto.randomUUID() }
    }
    void submit(path, { ...values, business: user?.selected, request_id: pending.current.id })
  }

  if ((books || today) && current && user?.csrf && !session.isError) {
    if (today) return <Today business={current} csrf={user.csrf} />
    return <Books business={current} csrf={user.csrf} />
  }
  return <main className="access">
    <header><span>VasooliGuard</span>{user?.csrf && <button disabled={busy} onClick={() => void submit('logout')}>Sign out</button>}</header>
    {session.isError ? <><p role="alert">Session unavailable. Sign in again or check the connection.</p>
      <button onClick={() => void session.refetch()}>Retry</button></> :
      !user ? <p role="status">Checking access…</p> :
      !user.csrf ? <>
        <h1>Sign in</h1>
        <p>Use the account that received your invitation.</p>
        {user.managed ? <a className="action" href="/api/v1/login">Continue to sign in</a> :
          user.local ? <form onSubmit={event => {
            event.preventDefault()
            void submit('local?person=' + new FormData(event.currentTarget).get('person'))
          }}>
            <label>Local test account<select name="person">{['owner', 'accounts', 'viewer'].map(p =>
              <option key={p} value={p}>{p}@example.test</option>)}</select></label>
            <button disabled={busy}>Continue</button>
          </form> : <p role="status">Sign-in is disabled. Contact your administrator for access.</p>}
      </> : <>
        <h1>{current?.name ?? (user.choices.length ? 'Choose a business' : 'Accept an invitation')}</h1>
        {current && <p>Signed in as {current.role}</p>}
        {current && <a className="action" href="/today">Today</a>}
        {current && <a className="action" href="/imports">Invoice imports</a>}
        {user.choices.filter(b => b.bid !== user.selected).map(b =>
          <button className="choice" key={b.bid} disabled={busy} onClick={() => void submit('select', { business: b.bid })}>
            {b.name} · {b.role}</button>)}
        {current?.role === 'owner' && <form onSubmit={e => form(e, 'invite')}>
          <h2>Invite a teammate</h2>
          <label>Email address<input required name="email" type="email" /></label>
          <label>Access<select name="role"><option value="viewer">Viewer</option><option value="operator">Operator</option></select></label>
          <button disabled={busy}>Create invitation</button>
          {code && <output>Single-use code, valid for 24 hours. No email sent.<strong>{code}</strong></output>}
        </form>}
        <details open={!user.choices.length}>
          <summary>Join a business</summary>
          <form onSubmit={e => form(e, 'accept')}>
            <label>Invitation code<input required autoComplete="off" minLength={32} name="code" /></label>
            <label><input type="checkbox" checked={first} onChange={e => setFirst(e.target.checked)} /> I’m setting up a new business</label>
            {first && <><label>Business name<input required name="company" maxLength={120} /></label>
              <label>Preferred language<input required name="language" maxLength={48} /></label></>}
            <button disabled={busy}>Accept invitation</button>
          </form>
        </details>
      </>}
    {error && <p role="alert">{error}</p>}
    <footer><a href="/status">Service status</a></footer>
  </main>
}
