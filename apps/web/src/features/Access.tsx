import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { QueryCache, QueryClient, QueryClientProvider, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, Navigate, useLocation, useNavigate } from 'react-router'
import type { components } from '../schema'
import { Platform } from './Platform'
import { Security } from './Security'
import { LegalLinks, Methods, Welcome } from './Welcome'
import { Books } from './Books'
import { Frame, Icon, LoadingState } from './Frame'
import { initialFilters } from './Directory'
import { Today } from './Today'
import { rememberLogin, SessionExpired, takeLogin } from './session'
import { Setup } from './Setup'
import { Requests } from './Requests'
import { Worker } from './Worker'
import './access.css'
import './account.css'

type Profile = components['schemas']['Profile']
type Page = { account?: boolean, books?: boolean, today?: boolean }
const sessionKey = ['session']

class AccessProblem extends Error {}

async function profile(expected?: string) {
  const options = { cache: 'no-store', signal: AbortSignal.timeout(15000) } as const
  let response = await fetch('/api/v1/session', options)
  // A 401 expires the cookie. Only the anonymous profile supplies login options.
  const expired = response.status === 401
  if (expired) response = await fetch('/api/v1/session', options)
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
  return <Welcome logout={logout}>{children}</Welcome>
}

export function Access(page: Page) {
  const { search } = useLocation()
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

  const until = session.data?.current?.access_until
  const refetch = session.refetch
  useEffect(() => {
    if (!until || session.data?.current?.access_status === 'expired') return
    let timer: number
    const check = () => {
      const delay = Date.parse(until) - Date.now()
      timer = window.setTimeout(() => {
        if (delay > 86400000) check()
        else void refetch()
      }, Math.min(86400000, Math.max(1000, delay + 500)))
    }
    check()
    return () => window.clearTimeout(timer)
  }, [until, refetch, session.data?.current?.access_status])

  const returning = incoming && session.data?.user.csrf && !page.account && !page.books && !page.today
  const interrupted = incoming && session.data && !session.data.user.csrf &&
    new URLSearchParams(search).has('auth')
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
  if (interrupted && (incoming === '/join' || incoming === '/signup' || incoming === '/admin'))
    return <Navigate replace to={incoming + '?auth=retry'} />

  const { user, current } = session.data
  // Hide during focus checks without throwing away drafts in an unchanged session.
  return <>
    {session.isFetching && <Entry><LoadingState>Checking access…</LoadingState></Entry>}
    <div hidden={session.isFetching}>
      <AccessForm key={[user.csrf, user.factor, current?.bid, current?.role, current?.access_status].join('/')} allowAuto={allowAuto}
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

function TrialDays({until}:{until:string}) {
  const [now,setNow]=useState(()=>Date.now())
  useEffect(()=>{
    const timer=window.setInterval(()=>setNow(Date.now()),60000)
    return ()=>window.clearInterval(timer)
  },[])
  const days=Math.max(0,Math.ceil((Date.parse(until)-now)/86400000))
  return <span>{days} {days===1?'day':'days'} left. </span>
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
  const [checkingEmail, setCheckingEmail] = useState(false)
  const [first, setFirst] = useState(false)
  const [all, setAll] = useState(false)
  const [directories, setDirectories] = useState(initialFilters)
  const [lookup, setLookup] = useState('')
  const [language, setLanguage] = useState<boolean>()
  const signInEnabled = user.managed || user.email_enabled
  const localOnly = user.local && !signInEnabled
  const samples = localOnly && new URLSearchParams(search).get('local') === '1'
  const joining = pathname === '/join'
  // The provider returns to / and a saved login route may be missing or point to Today.
  const firstBusiness = user.csrf && !user.factor && !user.platform && !joining &&
    pathname !== '/admin' && user.choices.length === 0
  const signup = user.signup && !user.platform && (firstBusiness ||
    (pathname === '/signup' && !!(user.csrf || signInEnabled || samples)))
  const auto = pathname !== '/admin' && !signup && !joining && !user.platform && allowAuto && user.csrf && !current && user.choices.length === 1 ? user.choices[0] : undefined
  const attempted = useRef(false)

  async function submit(path: string, body: Record<string, string> = {}, confirmed?:string[]) {
    if (busy) return
    setAction(path)
    setBusy(true)
    setCode('')
    setError('')
    try {
      const result = await fetch('/api/v1/' + path, {
        method: 'POST', body: JSON.stringify({...body,confirmed}),
        signal: AbortSignal.timeout(15000),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': user.csrf },
      })
      if (!result.ok) {
        setError(path === 'register' && result.status===409 ? 'Business details changed. Review again before creating a workspace.' :
          path === 'accept' && [403, 409, 422].includes(result.status)
          ? 'Check your account and code. This invitation may have expired or already been used.'
          : 'Could not complete that action. Check your access and try again.')
        if ([401, 403, 409].includes(result.status)) await refresh()
      } else if (path === 'invite') {
        setCode((await result.json()).code)
        pending.current = null
      } else {
        await refresh({ business: path === 'select' ? body.business : undefined, changed: true, login: path.startsWith('local?') })
        if (path === 'logout' || path === 'select' || current || path === 'register' || (joining && path === 'accept')) void navigate('/', { replace: true })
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
  const support = user.support_email && <a href={'mailto:' + user.support_email}>Contact support</a>
  if (user.factor) return <Entry>
    <Security method={user.factor} csrf={user.csrf} signup={!!signup}
      reference={user.recovery_reference} recovering={user.recovering}
      check={() => refresh()} finished={async signedIn => {
        // An existing member using the signup link should return to their
        // workspace. New owners still reach setup through firstBusiness.
        if (signedIn && signup) await navigate('/', {replace:true})
        await refresh({changed:true,login:true})
      }}/>
    {support}
  </Entry>
  if (!user.csrf) return <Welcome support={support}>
    <h1>{checkingEmail ? 'Check your email' : pathname === '/admin' ? 'Administrator sign-in' : signup ? 'Start your free trial' : joining ? 'Join your team' : user.signup && signInEnabled ? 'Welcome back' : 'Sign in'}</h1>
    {!checkingEmail && new URLSearchParams(search).has('auth') && <p role="alert">Sign-in didn’t finish. Try again with your original method.</p>}
    {!checkingEmail && <p>{pathname === '/admin' ? 'Use your staff account and second factor.' : signup ? '14 days. No credit card required.' : joining ? 'Sign in with the invited email, then enter your invitation code.' : 'Sign in to your Twerz workspace.'}</p>}
    {signup && <ol className="vg-steps" aria-label="Workspace setup"><li aria-current="step">Account</li><li>Security</li><li>Business</li></ol>}
    {expired && <p role="status">Your session expired. Sign in again to continue.</p>}
    {user.email_enabled || (user.managed && user.signup) ? <Methods signup={!!signup} google={!!user.managed} email={!!user.email_enabled}
      migration={!!user.migration_enabled} sent={checkingEmail} setSent={setCheckingEmail}
      remember={moving => moving ? rememberLogin('/today','') : rememberLogin(pathname,search)}/> : user.managed ? <>
      {pathname !== '/admin' && <p>Use the work account that received your invitation.</p>}
      <a className="action" href="/api/v1/login" onClick={() => rememberLogin(pathname, search)}>Continue to sign in <span aria-hidden="true">→</span></a>
    </> : samples ? <>
      <p className="vg-local">Local preview · Sample accounts only</p>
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
    {user.managed && user.migration_enabled && ['/login','/signup','/'].includes(pathname) &&
      <details className="vg-migration">
        <summary>Move an existing account</summary>
        <p>Use the one-time code issued after support verifies your identity. You’ll need your existing passkey or authenticator.</p>
        <form action="/api/v1/auth/google/migrate" method="post" autoComplete="off" onSubmit={() => rememberLogin('/today','')}>
          <label>Migration code<input type="password" name="ticket" required autoComplete="off"/></label>
          <button>Move account to Google</button>
        </form>
      </details>}
    {!checkingEmail && pathname !== '/admin' && (user.signup && signInEnabled) && <p className="vg-links">{signup || joining ? <>Already a member? <a href="/login">Sign in</a></> :
      <>New business? <a href="/signup">Start a free 14-day trial</a></>}</p>}
  </Welcome>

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
      <span>{b.name}<small>{b.role} · {b.bid.slice(0,8)} · {b.access_status}</small></span><span aria-hidden="true">→</span></button>)
  const add = <details><summary>Join another business</summary>{join}</details>

  if (pathname === '/admin') return user.platform ?
    <QueryClientProvider client={workspace}><Platform csrf={user.csrf} logout={logout} refreshSession={refresh}/>{feedback}</QueryClientProvider> :
    <Entry logout={logout}><h1>Access denied</h1><a href="/">Return to your workspace</a></Entry>
  if (user.platform) return <Navigate replace to="/admin" />
  const verify = !user.strong && user.signup && <p><a href="/api/v1/login?method=verify" onClick={() => rememberLogin('/account','')}>Verify owner access</a></p>
  const registerLink = <>
    {verify}
    {user.signup && <p><a href="/signup">Create a business</a></p>}
  </>
  if (signup) return <Entry logout={logout}>
    <h1>Set up your business</h1>
    {user.strong ? <Setup csrf={user.csrf} busy={busy} refresh={refresh} open={business=>void submit('select',{business})}
      create={(details,confirmed)=>submit('register',details,confirmed)}/> : <>
      <p>Verify with a passkey or authenticator app to continue.</p>
      <a className="action" href="/api/v1/login?method=verify" onClick={() => rememberLogin('/signup','')}>Set up or verify security</a>
    </>}
    {feedback}<div className="vg-help">{firstBusiness ? <Link to="/join">Have an invitation?</Link> : <a href="/">Back</a>}{support}</div>
  </Entry>
  if (joining) return <Entry logout={logout}><h1>Join your team</h1>{join}{feedback}<a href="/">Back</a></Entry>
  if (!current) return <Entry logout={logout}>
    {auto && !error ? <LoadingState>Opening your business…</LoadingState> : <>
      {choices.length ? <>
        <h1>Choose a business</h1>
        <p>Your choice applies to all open tabs.</p>
        {switcher}{add}{registerLink}
      </> : <>
        <h1>Join a business</h1>
        <p>Use the code from your business owner to join an existing workspace.</p>
        {join}{registerLink}
      </>}
      {feedback}
    </>}
  </Entry>
  if (!account && !books && !today) return <Navigate to="/today" replace />

  const locked = ['pending','expired'].includes(current.access_status)
  const visible = locked && !pathname.startsWith('/bank') && pathname !== '/results' ? {...current,role:'viewer'} : current
  const managedOwner = current.role==='owner' && current.access_status && current.access_status!=='existing'
  const ends = current.access_until && new Date(current.access_until).toLocaleString('en-IN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata'})
  return <QueryClientProvider client={workspace}><Frame business={current}>
    {current.access_status && current.access_status !== 'existing' && <div className={'vg-term' + (locked ? ' locked' : '')} role="status">
      {locked ? (current.access_status === 'pending' ? 'Trial approval pending. Read-only access.' : 'Access expired. Your records are read-only.') :
        (current.access_status === 'trial' ? 'Free trial' : 'Access') + ' ends ' + ends + ' IST.'} {current.access_status==='trial' && current.access_until && <TrialDays until={current.access_until}/>}
      {managedOwner && <Link to="/account#requests">Renewal and support</Link>}
    </div>}
    {today ? <Today directories={directories} onFilter={setDirectories} business={visible} csrf={user.csrf} filter={{ all, setAll, language, setLanguage, lookup, setLookup }} />
      : books ? <Books business={visible} csrf={user.csrf} />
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
              <p>{locked ? 'You can still view records while this workspace is read-only.' : current.role === 'owner' ? 'You manage invitations, background reviews and payment approvals.'
                : current.role === 'operator' ? 'You can import invoices and prepare receipts. An owner approves payments.'
                : 'You can read records. Ask an owner for permission to make changes.'}</p>
              {choices.length > 0 && <>
                <h3>Switch business</h3><p>Switching clears unsaved work in all tabs.</p>{switcher}
              </>}
              {registerLink}
              <details><summary>Join another business</summary>{join}
                {action === 'accept' && feedback}
              </details>
            </div>
            {managedOwner && <div className="account-panel"><Requests csrf={user.csrf} bid={current.bid} refreshSession={refresh}/></div>}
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
          {!locked && current.role === 'owner' && <div className="account-settings">
            <div className="account-panel">
              <h2>Invite a teammate</h2>
              <p>Ask your teammate to open <a href="/join">{window.location.origin}/join</a> with the invited address. Share the single-use code privately. It expires in 24 hours.</p>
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
              <h2>Daily reviews</h2>
              <Worker operations bid={current.bid} csrf={user.csrf} />
            </div>
          </div>}
        </div>
        <LegalLinks/>
      </main>}
  </Frame></QueryClientProvider>
}
