import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { QueryCache, QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { Navigate, useLocation, useNavigate } from 'react-router'
import type { components } from '../schema'
import { Books } from './Books'
import { Brand, Frame, Icon, LoadingState } from './Frame'
import { initialFilters } from './Directory'
import { Today } from './Today'
import { rememberLogin, SessionExpired, takeLogin } from './session'
import { Worker } from './Worker'
import './access.css'
import './account.css'

type Profile = components['schemas']['Profile']
type Page = { account?: boolean, books?: boolean, today?: boolean }
const sessionKey = ['session']

class AccessProblem extends Error {}

async function profile(expected?: string) {
  let response = await fetch('/api/v1/session', { cache: 'no-store' })
  // A 401 expires the cookie. Only the anonymous profile supplies login options.
  const expired = response.status === 401
  if (expired) response = await fetch('/api/v1/session', { cache: 'no-store' })
  if (!response.ok) throw new AccessProblem([401, 403].includes(response.status)
    ? 'Your access has changed. Check with the business owner, then retry.'
    : 'Check your connection and try again.')
  const user: Profile = await response.json()
  const current = user.choices.find(b => b.bid === user.selected)
  if (user.csrf && ((expected && expected !== user.selected) ||
    (user.selected && !current) || user.choices.some(b => !['owner', 'operator', 'viewer'].includes(b.role)))) {
    throw new AccessProblem('We couldn’t verify your business. Retry to check your current access.')
  }
  return { user, current, expired }
}

function Entry({ children, logout }: { children: ReactNode, logout?: ReactNode }) {
  return <div className="entry">
    <div className="entry-bar"><Brand />{logout}</div>
    <main className="access gate">{children}</main>
    <a className="service-link" href="/status"><Icon name="Status" />Service status</a>
  </div>
}

export function Access(page: Page) {
  const client = useQueryClient()
  const changes = useRef<BroadcastChannel | null>(null)
  const expected = useRef<string | undefined>(undefined)
  const [incoming, setIncoming] = useState(takeLogin)
  const [allowAuto, setAllowAuto] = useState(true)
  const session = useQuery({
    queryKey: sessionKey, queryFn: () => profile(expected.current),
    networkMode: 'always', retry: false, gcTime: 0,
  })
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return
    const channel = new BroadcastChannel('vg-session')
    changes.current = channel
    channel.onmessage = () => {
      // Discard the old workspace immediately. No identity crosses tabs.
      expected.current = undefined
      setIncoming(undefined)
      // Only the tab that signed in should rotate a single-business session.
      setAllowAuto(false)
      void client.resetQueries({ queryKey: sessionKey })
    }
    return () => {
      changes.current = null
      channel.close()
    }
  }, [client])

  const returning = incoming && session.data?.user.csrf && !page.account && !page.books && !page.today
  useEffect(() => {
    if (returning) changes.current?.postMessage('refresh')
    if (session.data && incoming) setIncoming(undefined)
  }, [returning, session.data, incoming])

  if (session.isError) return <Entry>
    <h1>Session unavailable</h1>
    <p role="alert">{session.error instanceof AccessProblem ? session.error.message : 'Check your connection and try again.'}</p>
    <button disabled={session.isFetching} onClick={() => {
      expected.current = undefined
      void session.refetch()
    }}>Retry</button>
  </Entry>
  if (!session.data) return <Entry><LoadingState>Checking access…</LoadingState></Entry>
  if (returning) return <Navigate replace to={incoming} />

  const { user, current } = session.data
  // Hide during focus checks without throwing away drafts in an unchanged session.
  return <>
    {session.isFetching && <Entry><LoadingState>Checking access…</LoadingState></Entry>}
    <div hidden={session.isFetching}>
      <AccessForm key={[user.csrf, current?.bid, current?.role].join('/')} allowAuto={allowAuto}
        {...session.data} {...page} refresh={async ({ business, changed, login } = {}) => {
          if (login) setAllowAuto(true)
          if (changed) changes.current?.postMessage('refresh')
          expected.current = business
          await session.refetch()
          expected.current = undefined
        }} />
    </div>
  </>
}

type Refresh = { business?: string, changed?: boolean, login?: boolean }
type Props = Page & Awaited<ReturnType<typeof profile>> & {
  allowAuto: boolean, refresh: (options?: Refresh) => Promise<void>
}

function AccessForm({ account, books, today, user, current, expired, refresh, allowAuto }: Props) {
  const navigate = useNavigate()
  const { pathname, search } = useLocation()
  // A rotated session gets a fresh cache, including requests keyed only by business.
  const [workspace] = useState(() => new QueryClient({
    queryCache: new QueryCache({ onError: error => {
      if (error instanceof SessionExpired) void refresh()
    } }),
  }))
  const pending = useRef<{ fingerprint: string, id: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [action, setAction] = useState('')
  const [code, setCode] = useState('')
  const [first, setFirst] = useState(false)
  const [all, setAll] = useState(false)
  const [directories, setDirectories] = useState(initialFilters)
  const [lookup, setLookup] = useState('')
  const [language, setLanguage] = useState<boolean>()
  const auto = allowAuto && user.csrf && !current && user.choices.length === 1 ? user.choices[0] : undefined
  const attempted = useRef(false)

  async function submit(path: string, body: Record<string, string> = {}) {
    if (busy) return
    setAction(path)
    setBusy(true)
    setCode('')
    setError('')
    try {
      const result = await fetch('/api/v1/' + path, {
        method: 'POST', body: JSON.stringify(body),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': user.csrf },
      })
      if (!result.ok) {
        setError(path === 'accept' && [403, 409, 422].includes(result.status)
          ? 'Check your account and code. This invitation may have expired or already been used.'
          : 'Could not complete that action. Check your access and try again.')
        if ([401, 403, 409].includes(result.status)) await refresh()
      } else if (path === 'invite') {
        setCode((await result.json()).code)
        pending.current = null
      } else {
        await refresh({ business: path === 'select' ? body.business : undefined, changed: true, login: path.startsWith('local?') })
        if (path === 'logout' || current) void navigate('/', { replace: true })
      }
    } catch {
      if (path === 'invite') {
        setError('Connection lost. Retry with the same details to recover your invitation.')
      } else {
        // The server may already have rotated the cookie. Check before retrying.
        setError('Connection lost. Check your access and try again.')
        await refresh({ changed: true })
      }
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    if (auto && !attempted.current) {
      attempted.current = true
      void submit('select', { business: auto.bid })
    }
  }, [auto, submit])

  function form(event: FormEvent<HTMLFormElement>, path: 'invite' | 'accept') {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>
    if (path === 'accept') return void submit(path, values)
    const fingerprint = JSON.stringify(values)
    if (pending.current?.fingerprint !== fingerprint) {
      pending.current = { fingerprint, id: crypto.randomUUID() }
    }
    void submit(path, { ...values, business: current!.bid, request_id: pending.current.id })
  }

  const feedback = busy ? <p role="status">Checking access…</p> : error && <p role="alert">{error}</p>
  if (!user.csrf) return <Entry>
    <h1>Sign in</h1>
    {expired && <p role="status">Your session expired. Sign in again to continue.</p>}
    {user.managed ? <>
      <p>Use the work account that received your invitation.</p>
      <a className="action" href="/api/v1/login" onClick={() => rememberLogin(pathname, search)}>Continue to sign in <span aria-hidden="true">→</span></a>
    </> : user.local ? <>
      <p>Choose a test identity for this local workspace.</p>
      <form onSubmit={event => {
        event.preventDefault()
        void submit('local?person=' + new FormData(event.currentTarget).get('person'))
      }}>
        <label>Local test account<select name="person">{['owner', 'accounts', 'viewer'].map(p =>
          <option key={p} value={p}>{p}@example.test</option>)}</select></label>
        <button disabled={busy}>Continue</button>
      </form>
    </> : <p role="status">Sign-in is disabled. Contact your administrator for access.</p>}
    {feedback}
  </Entry>

  const logout = <button className="sign-out" disabled={busy} onClick={() => void submit('logout')}>Sign out</button>
  const choices = user.choices.filter(b => b.bid !== current?.bid)
  const join = <form onSubmit={e => form(e, 'accept')}>
    <label>Invitation code<input required autoComplete="off" minLength={32} maxLength={128} name="code" /></label>
    <label className="setup"><input type="checkbox" checked={first} onChange={e => setFirst(e.target.checked)} /> I’m setting up a new business</label>
    {first && <><label>Business name<input required name="company" maxLength={120} pattern=".*\S.*" /></label>
      <label>Preferred language<input required name="language" maxLength={48} pattern=".*\S.*" /></label></>}
    <button disabled={busy}>Accept invitation</button>
  </form>
  const switcher = choices.map(b =>
    <button className="choice" key={b.bid} disabled={busy} onClick={() => void submit('select', { business: b.bid })}>
      <span>{b.name}<small>{b.role}</small></span><span aria-hidden="true">→</span></button>)
  const add = <details><summary>Join another business</summary>{join}</details>

  if (!current) return <Entry logout={logout}>
    {auto && !error ? <LoadingState>Opening your business…</LoadingState> : <>
      {choices.length ? <>
        <h1>Choose a business</h1>
        <p>Your choice applies to all open tabs.</p>
        {switcher}{add}
      </> : <>
        <h1>Join a business</h1>
        <p>This account has no business yet. Enter your invitation code or ask the owner for one.</p>
        {join}
      </>}
      {feedback}
    </>}
  </Entry>
  if (!account && !books && !today) return <Navigate to="/today" replace />

  return <QueryClientProvider client={workspace}><Frame business={current}>
    {today ? <Today directories={directories} onFilter={setDirectories} business={current} csrf={user.csrf} filter={{ all, setAll, language, setLanguage, lookup, setLookup }} />
      : books ? <Books business={current} csrf={user.csrf} />
      : <main className="access gate account">
        <div className="account-title"><h1>Account</h1>{logout}</div>
        {action !== 'invite' && action !== 'accept' && feedback}
        <div className="account-layout">
          <div className="account-settings">
            <div className="account-panel">
              <h2>Business access</h2>
              <div className="current-business"><Icon name="Account" />
                <b>{current.name}</b><span>{current.role}</span>
              </div>
              <p>{current.role === 'owner' ? 'You manage invitations, background reviews and payment approvals.'
                : current.role === 'operator' ? 'You can import invoices and prepare receipts. An owner approves payments.'
                : 'You can read records. Ask an owner for permission to make changes.'}</p>
              {choices.length > 0 && <>
                <h3>Switch business</h3><p>Switching clears unsaved work in all tabs.</p>{switcher}
              </>}
              <details><summary>Join another business</summary>{join}
                {action === 'accept' && feedback}
              </details>
            </div>
            <div className="account-panel">
              <h2>Today language</h2>
              <p>Choose the language for Today in this session.</p>
              <div className="locale-options">
                <button aria-pressed={language === undefined} onClick={() => setLanguage(undefined)}>Business default</button>
                <button aria-pressed={language === false} onClick={() => setLanguage(false)}>English</button>
                <button lang="hi" aria-pressed={language === true} onClick={() => setLanguage(true)}>हिंदी</button>
              </div>
            </div>
          </div>
          {current.role === 'owner' && <div className="account-settings">
            <div className="account-panel">
              <h2>Invite a teammate</h2>
              <p>Share a single-use code privately. It expires in 24 hours.</p>
              <form onSubmit={e => form(e, 'invite')} onChange={() => { setCode(''); setError('') }}>
                <label>Email address<input required disabled={busy} name="email" type="email" /></label>
                <label>Access<select disabled={busy} name="role"><option value="viewer">Viewer</option><option value="operator">Operator</option></select></label>
                <p className="role-help">Viewers can read records. Operators can also import invoices and prepare receipts. Only owners approve payments.</p>
                <button disabled={busy || !!code}>Create invitation</button>
                {action === 'invite' && feedback}
                {code && <output>Invitation ready. No email sent.<strong>{code}</strong>
                  <button type="button" className="sign-out" onClick={() => setCode('')}>Hide code</button>
                </output>}
              </form>
            </div>
            <div className="account-panel">
              <h2>Owner operations</h2>
              <Worker operations bid={current.bid} csrf={user.csrf} />
            </div>
          </div>}
        </div>
      </main>}
  </Frame></QueryClientProvider>
}
