// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { Access } from './Access'
import { rememberLogin, takeLogin } from './session'

afterEach(() => { cleanup(); sessionStorage.clear(); vi.unstubAllGlobals() })

const one = { bid: 'a', name: 'Alpha', role: 'owner' }
const two = { bid: 'b', name: 'Beta', role: 'viewer' }
const active = { choices: [one, two], selected: 'a', csrf: 'session-a' }
const empty = { business: 'a', buyers: [], day: '2026-12-21' }
const anonymous = { choices: [], local: true, managed: true, csrf: '' }

function start(path: string, ...answers: (object | number)[]) {
  vi.stubGlobal('scrollTo', vi.fn())
  const fetch = vi.fn<(url: string, options?: RequestInit) => Promise<Response>>(async () => {
    const next = answers.shift()
    if (next === undefined) throw Error('Unexpected request')
    if (next instanceof Response) return next
    return typeof next === 'number' ? new Response(null, { status: next }) : Response.json(next)
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/admin" element={<Access />} />
        <Route path="/signup" element={<Access />} />
        <Route path="/login" element={<Access />} />
        <Route path="/join" element={<Access />} />
        <Route path="/" element={<Access />} />
        <Route path="/today" element={<Access today />} />
        <Route path="/account" element={<Access account />} />
        <Route path="/imports" element={<Access books />} />
        <Route path="/bank" element={<Access books />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

it('recovers an expired cookie using the anonymous profile and prefers managed access', async () => {
  const fetch = start('/', 401, anonymous)
  await screen.findByText(/session expired/)
  expect(screen.getByText(/Continue to sign in/).getAttribute('href')).toBe('/api/v1/login')
  expect(screen.queryByLabelText('Local test account')).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('keeps login disabled until the server enables a provider', async () => {
  start('/', 503, { choices: [], csrf: '', local: false, managed: false })
  await screen.findByRole('alert')
  fireEvent.click(screen.getByText('Retry'))
  await screen.findByText(/Sign-in is disabled/)
  expect(screen.queryByText(/Continue/)).toBeNull()
})

it('lets a verified invitee reach redemption when registration is enabled', async () => {
  start('/signup', {choices: [], csrf:'verified', signup:true, strong:true})
  fireEvent.click(await screen.findByText('Have an invitation?'))
  await screen.findByLabelText('Invitation code')
  fireEvent.click(screen.getByLabelText(/setting up a new business/))
  await screen.findByLabelText('Business name')
})

it('recovers a lost join redirect after cancelled consent', async () => {
  rememberLogin('/join','')
  start('/?auth=cancelled', {...anonymous,signup:true})
  await screen.findByText('Join your team')
  expect(screen.getByRole('alert').textContent).toMatch(/didn’t finish/)
})

it('checks access again when the business review session expires', async () => {
  start('/signup', {choices:[],csrf:'verified',signup:true,strong:true},401,anonymous)
  fireEvent.change(await screen.findByLabelText('Business name'),{target:{value:'Test'}})
  fireEvent.click(screen.getByText('Review details'))
  await screen.findByText('Sign in')
})

it('preserves a returning customer’s business when they started at signup', async () => {
  const owner = {...active, signup:true,strong:true,choices:[one],selected:null}
  start('/signup', {...anonymous,csrf:'pending',signup:true,factor:'totp'},
    {action:'code'},{action:'done'},owner,200,{...owner,selected:'a'},empty)
  fireEvent.click(await screen.findByText('Use authenticator app'))
  const field = await screen.findByLabelText<HTMLInputElement>('Authenticator code')
  fireEvent.change(field,{target:{value:'123456'}})
  fireEvent.submit(field.form!)
  await screen.findByText('No invoices yet')
})

it('hides unavailable provider actions and the fictional dashboard on local login', async () => {
  const fetch = start('/', { ...anonymous, managed: false, signup: true })
  await screen.findByText(/Sign-in is disabled/)
  expect(screen.queryByText('Continue with Google')).toBeNull()
  expect(screen.queryByLabelText('Work email')).toBeNull()
  expect(screen.queryByText('Sample workspace')).toBeNull()
  expect(screen.queryByLabelText('Local test account')).toBeNull()
  expect(screen.queryByText(/Start a free/)).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(takeLogin()).toBeUndefined()
})

it('selects the sole membership once and verifies it before loading Today', async () => {
  const fetch = start('/?local=1', { ...anonymous, managed: false }, 200, { csrf: 'fresh', choices: [one] }, 200, active, empty)
  fireEvent.click(await screen.findByText('Continue'))
  await screen.findByText('No invoices yet')
  expect(fetch.mock.calls.map(([path]) => path)).toEqual([
    '/api/v1/session', '/api/v1/local?person=owner', '/api/v1/session', '/api/v1/select', '/api/v1/session', '/api/v1/today',
  ])
  expect(fetch.mock.calls[3][1]).toMatchObject({ headers: { 'X-CSRF-Token': 'fresh' }, body: '{"business":"a"}' })
  expect(screen.queryByText('Invite a teammate')).toBeNull()
})

it('does not load a workspace if the server selected a different business', async () => {
  const fetch = start('/', { ...active, selected: null }, 200, active)
  fireEvent.click(await screen.findByText('Beta'))
  await screen.findByText(/couldn’t verify/)
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(screen.queryByRole('navigation')).toBeNull()
})

it('keeps revoked membership and unknown roles outside the workspace', async () => {
  const fetch = start('/today', 403, { ...active, choices: [{ ...one, role: 'unknown' }] })
  await screen.findByText(/access has changed/)
  fireEvent.click(screen.getByText('Retry'))
  await screen.findByText(/couldn’t verify/)
  expect(screen.queryByRole('navigation')).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('resumes a managed link after the chooser and applies the new role', async () => {
  rememberLogin('/bank', '?code=discard')
  const fetch = start('/', { ...active, selected: null }, 200, { ...active, selected: 'b', csrf: 'new' })
  fireEvent.click(await screen.findByText('Beta'))
  await screen.findByText('Bank access unavailable')
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(takeLogin()).toBeUndefined()
})

it('keeps only known routes and the bank preview flag for a single login', () => {
  rememberLogin('/bank/abc', '?preview=1&code=discard')
  expect(sessionStorage.getItem('vg-login-route')).not.toContain('discard')
  expect(takeLogin()).toBe('/bank/abc?preview=1')
  expect(takeLogin()).toBeUndefined()
  sessionStorage.setItem('vg-login-route', JSON.stringify({ route: '//other.test', until: Date.now() + 1000 }))
  expect(takeLogin()).toBeUndefined()
  sessionStorage.setItem('vg-login-route', JSON.stringify({ route: '/imports', until: Date.now() - 1 }))
  expect(takeLogin()).toBeUndefined()
})

it('recovers a rejected invitation and resumes the original import link after acceptance', async () => {
  const join = { choices: [], csrf: 'join' }
  const fetch = start('/imports', join, 403, join, 200, active, [])
  fireEvent.change(await screen.findByLabelText('Invitation code'), { target: { value: 'x'.repeat(32) } })
  fireEvent.click(screen.getByLabelText(/setting up/))
  fireEvent.change(screen.getByLabelText('Business name'), { target: { value: 'Demo' } })
  fireEvent.change(screen.getByLabelText('Preferred language'), { target: { value: 'Hindi' } })
  fireEvent.click(screen.getByText('Accept invitation'))
  await screen.findByText(/already been used/)
  fireEvent.click(screen.getByText('Accept invitation'))
  await screen.findByText('Invoice imports')
  expect(JSON.parse(String(fetch.mock.calls[3][1]?.body))).toEqual({ code: 'x'.repeat(32), company: 'Demo', language: 'Hindi' })
})

it('removes the account and checks the anonymous session on sign out', async () => {
  const fetch = start('/account', active, 200, anonymous)
  fireEvent.click(await screen.findByText('Sign out'))
  await screen.findByText('Sign in')
  expect(fetch.mock.calls[1][0]).toBe('/api/v1/logout')
  expect(screen.queryByText('Alpha')).toBeNull()
})

it('rechecks a session that expires while reading Today', async () => {
  start('/today', active, 401, anonymous)
  await screen.findByText('Sign in')
  expect(screen.queryByText('Alpha')).toBeNull()
  expect(screen.queryByText('No invoices yet')).toBeNull()
})

it.each(['/', '/today'])('opens business setup after a first sign-in at %s without an invitation', async path => {
  const fetch = start(path, { choices: [], csrf: 'verified', signup: true, strong: true, managed: false })
  await screen.findByLabelText('Business name')
  expect(screen.queryByLabelText('Invitation code')).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('explains why work email is disabled alongside Google', async () => {
  start('/signup', {...anonymous, signup:true})
  expect((await screen.findByText('Sign up with Google')).getAttribute('href')).toBe('/api/v1/login?method=google')
  expect(screen.getByLabelText<HTMLInputElement>('Work email').disabled).toBe(true)
  expect(screen.getByText(/Email codes are unavailable/)).toBeTruthy()
  expect(screen.queryByText('Join with an invitation')).toBeNull()
  expect(screen.queryByText('Move an existing account')).toBeNull()
  expect(screen.queryByLabelText('Local test account')).toBeNull()
})

it('helps returning users get a fresh email code without a password', async () => {
  const fetch = start('/login', {...anonymous, signup:true, email_enabled:true}, 204)
  fireEvent.click(await screen.findByText('Forgot your password?'))
  fireEvent.click(screen.getByText('Get a sign-in code'))
  const field = screen.getByLabelText<HTMLInputElement>('Work email')
  expect(document.activeElement).toBe(field)
  fireEvent.change(field, {target:{value:'owner@example.test'}})
  fireEvent.submit(field.form!)
  await screen.findByLabelText('Email code')
  expect(fetch.mock.calls[1][0]).toBe('/api/v1/email/start')
})

it('posts private migration tickets only when enabled and returns to existing businesses', async () => {
  start('/signup', {...anonymous, signup:true, migration_enabled:true})
  fireEvent.click(await screen.findByText('Move an existing account'))
  const ticket = screen.getByLabelText<HTMLInputElement>('Migration code')
  expect(ticket.type).toBe('password')
  expect(ticket.name).toBe('ticket')
  expect(ticket.form?.method).toBe('post')
  expect(ticket.form?.getAttribute('action')).toBe('/api/v1/auth/google/migrate')
  ticket.form!.addEventListener('submit', e => e.preventDefault())
  fireEvent.submit(ticket.form!)
  expect(takeLogin()).toBe('/today')
})

it('opens code entry immediately and recovers when delivery stalls', async () => {
  const fetch = start('/signup', {...anonymous, signup:true, email_enabled:true})
  const email = await screen.findByLabelText<HTMLInputElement>('Work email')
  fireEvent.change(email, {target:{value:'team@example.test'}})
  fetch.mockImplementationOnce((_, options) => new Promise((_, reject) => {
    options?.signal?.addEventListener('abort', () => reject(Error('timeout')))
  }))
  vi.useFakeTimers()
  try {
    fireEvent.submit(email.form!)
    const code = screen.getByLabelText<HTMLInputElement>('Email code')
    expect(code.disabled).toBe(false)
    expect(screen.queryByText(/Code sent to/)).toBeNull()
    fireEvent.submit(code.form!)
    expect(fetch).toHaveBeenCalledTimes(2)
    await act(() => vi.advanceTimersByTimeAsync(15000))
    expect(screen.getByRole('alert').textContent).toMatch(/timed out/)
    expect(screen.getByLabelText<HTMLInputElement>('Work email').disabled).toBe(false)
  } finally { vi.useRealTimers() }
})

it('verifies a work email in the current browser and clears rejected codes', async () => {
  const fetch = start('/signup', {...anonymous, signup:true, email_enabled:true}, 503, 204, 403)
  await screen.findByText('Sign up with Google')
  const email = screen.getByLabelText<HTMLInputElement>('Work email')
  expect(email.checkValidity()).toBe(false)
  fireEvent.change(email, {target: {value: 'team@example.test'}})
  expect(email.checkValidity()).toBe(true)
  fireEvent.submit(email.form!)
  await screen.findByText(/couldn’t send/)
  expect(fetch.mock.calls[1]).toMatchObject(['/api/v1/email/start', {
    method: 'POST', body: JSON.stringify({email:'team@example.test'}),
  }])
  fireEvent.submit(screen.getByLabelText<HTMLInputElement>('Work email').form!)
  await screen.findByText('Verify email')
  const code = await screen.findByLabelText<HTMLInputElement>('Email code')
  expect(code.checkValidity()).toBe(false)
  fireEvent.change(code, { target: { value: '012345' } })
  fireEvent.submit(code.form!)
  await screen.findByText(/Check your latest code/)
  expect(fetch.mock.calls[3]).toMatchObject(['/api/v1/email/verify', {
    method: 'POST', body: JSON.stringify({code:'012345'}),
  }])
  expect(code.value).toBe('')
  expect(takeLogin()).toBeUndefined()
  fireEvent.click(screen.getByText('Change email'))
  expect(screen.getByLabelText<HTMLInputElement>('Work email').value).toBe('team@example.test')
})

it('distinguishes a verified older account from an incorrect code', async () => {
  start('/login', {...anonymous, signup:true, email_enabled:true}, 204,
    Response.json({detail:'Account transfer required or unavailable'}, {status:403}))
  const field = await screen.findByLabelText<HTMLInputElement>('Work email')
  fireEvent.change(field, {target:{value:'team@example.test'}})
  fireEvent.submit(field.form!)
  const code = await screen.findByLabelText<HTMLInputElement>('Email code')
  fireEvent.change(code, {target:{value:'012345'}})
  fireEvent.submit(code.form!)
  await screen.findByText(/Email verified/)
  expect(screen.queryByLabelText('Email code')).toBeNull()
  expect(screen.queryByText(/Check your latest code/)).toBeNull()
})

it('sends an optional migration ticket with the email code and clears both on failure', async () => {
  const fetch = start('/signup', {...anonymous, managed:false, signup:true, email_enabled:true, migration_enabled:true}, 204, 403)
  const email = await screen.findByLabelText<HTMLInputElement>('Work email')
  fireEvent.change(email, {target: {value:'team@example.test'}})
  fireEvent.submit(email.form!)
  await screen.findByText('Verify email')
  fireEvent.click(await screen.findByText('Move an existing email account'))
  const ticket = screen.getByLabelText<HTMLInputElement>('Email migration code (optional)')
  const code = screen.getByLabelText<HTMLInputElement>('Email code')
  fireEvent.change(ticket, {target:{value:'synthetic'}})
  fireEvent.change(code, {target:{value:'012345'}})
  fireEvent.submit(code.form!)
  await screen.findByText(/Check your email and migration codes/)
  expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toEqual({code:'012345', ticket:'synthetic'})
  expect(ticket.value).toBe('')
  expect(code.value).toBe('')
  expect(takeLogin()).toBeUndefined()
})

it('supports work email when Google is unavailable', async () => {
  start('/signup', {...anonymous, signup:true, managed:false, email_enabled:true}, 429)
  const email = await screen.findByLabelText<HTMLInputElement>('Work email')
  expect(screen.queryByText('Sign up with Google')).toBeNull()
  fireEvent.change(email, {target: {value:'team@example.test'}})
  fireEvent.submit(email.form!)
  await screen.findByText(/Too many requests/)
})

it('requires verification before setup', async () => {
  start('/signup', { ...active, signup:true, strong:false })
  await screen.findByText('Set up or verify security')
  expect(screen.queryByLabelText('Business name')).toBeNull()
})

it('keeps a failed authenticator challenge separate from business setup', async () => {
  const fetch = start('/signup', {...anonymous, csrf:'pending', signup:true, factor:'totp'},
    {action:'code'}, 403, {action:'done'}, anonymous)
  fireEvent.click(await screen.findByText('Use authenticator app'))
  const field = await screen.findByLabelText<HTMLInputElement>('Authenticator code')
  fireEvent.change(field, {target:{value:'123456'}})
  fireEvent.submit(field.form!)
  await screen.findByText(/Check the code/)
  expect(field.value).toBe('')
  expect(screen.queryByLabelText('Business name')).toBeNull()
  expect(fetch.mock.calls[2][1]?.headers).toMatchObject({'X-CSRF-Token':'pending'})
  fireEvent.click(screen.getByText('Cancel sign-in'))
  await screen.findByText('Sign in')
})

it('disables invitations but preserves sign out after expiry', async () => {
  start('/account', {...active, choices:[{...one,access_status:'expired'}]})
  await screen.findByText(/records are read-only/)
  expect(screen.queryByText('Create invitation')).toBeNull()
  expect(screen.getByText('Sign out')).toBeTruthy()
})

it('never requests platform data for a customer owner', async () => {
  const fetch = start('/admin', active)
  await screen.findByText('Access denied')
  expect(fetch).toHaveBeenCalledTimes(1)
})

const staff = {csrf:'staff',platform:true,strong:true,choices:[]}
const term = {bid:'demo-id',name:'Synthetic Co',version:4,status:'trial',until_at:'2030-01-15T01:00:00Z',
  registered_at:'2026-12-28T01:00:00Z',owner_address:'owner@example.test',history:[],trial_eligible:true}
const overview = {entries:[term],matches:1,registered:1,trial:1,active:0,pending:0,expired:0,expiring:0,
  as_of:term.registered_at,session_end:'2026-12-28T09:00:00Z'}
const preview = {last_active_day:'2030-02-15',until_at:'2030-02-15T01:00:00Z'}

it('does not select a customer workspace while denying administrator access', async () => {
  const fetch = start('/admin',{choices:[one],csrf:'customer'})
  await screen.findByText('Access denied')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('requires confirmation and sends the reviewed version on activation', async () => {
  const fetch = start('/admin',staff,overview,term,preview,409)
  fireEvent.click(await screen.findByText('Synthetic Co'))
  const reason = await screen.findByLabelText('Reason for change')
  fireEvent.change(reason,{target:{value:'Approved'}})
  fireEvent.click(screen.getByText('Review change'))
  await screen.findByText(/Last active day/)
  expect(fetch.mock.calls[3][0]).toBe('/api/v1/platform/terms/preview')
  fireEvent.click(screen.getByText('Confirm access change'))
  await screen.findByText(/record changed/)
  expect(JSON.parse(String(fetch.mock.calls[4][1]?.body))).toMatchObject({bid:'demo-id',version:4,action:'activate',months:1,reason:'Approved',reviewed_day:'2030-02-15'})
})

it('retains the confirmed request on a lost response and removes private details on revocation', async () => {
  const fetch=start('/admin',staff,overview,term,preview,503,403,{...staff,platform:false})
  fireEvent.click(await screen.findByText('Synthetic Co'))
  fireEvent.change(await screen.findByLabelText('Reason for change'),{target:{value:'Manual renewal'}})
  fireEvent.click(screen.getByText('Review change'))
  fireEvent.click(await screen.findByText('Confirm access change'))
  await screen.findByText(/Retry with the same details/)
  fireEvent.click(screen.getByText('Confirm access change'))
  await screen.findByText('Access denied')
  expect(screen.queryByText('owner@example.test')).toBeNull()
  expect(fetch.mock.calls[4][1]?.body).toBe(fetch.mock.calls[5][1]?.body)
})

it('recovers a failed dashboard read and routes pending renewals to the right queue', async () => {
  const fetch=start('/admin',staff,503,overview,{...term,renewal_pending:true},[])
  fireEvent.click(await screen.findByText('Retry'))
  fireEvent.click(await screen.findByText('Synthetic Co'))
  fireEvent.click(await screen.findByText('Review renewal'))
  expect(screen.queryByLabelText('Reason for change')).toBeNull()
  expect(fetch.mock.calls.some(([url])=>url.includes('state=renewal&business=demo-id'))).toBe(true)
})

it('shows existing businesses before confirming a duplicate and handles a stale review', async () => {
  const profile = {...active,signup:true,strong:true}
  const fetch = start('/signup',profile,{eligible:false,matches:['a']},409,profile)
  fireEvent.change(await screen.findByLabelText('Business name'),{target:{value:'Alpha'}})
  fireEvent.click(screen.getByText('Review details'))
  await screen.findByText(/Open existing business/)
  fireEvent.click(screen.getByText('Create separate workspace'))
  expect(fetch).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(screen.getByText('Create separate workspace'))
  await screen.findByText(/Business details changed/)
  expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toMatchObject({company:'Alpha',confirmed:['a']})
})

it('preserves a request key on retry and limits the request to the selected business', async () => {
  const fetch=start('/account',{...active,choices:[{...one,access_status:'expired'}]},[],503,200,[])
  await screen.findByText('No requests on this page.')
  fireEvent.change(screen.getByLabelText('Request type'),{target:{value:'support'}})
  fireEvent.change(screen.getByLabelText('Message'),{target:{value:'Access help'}})
  fireEvent.click(screen.getByText('Submit request'))
  await screen.findByText(/retry the same message/)
  fireEvent.click(screen.getByText('Submit request'))
  await screen.findByText('Request submitted for review.')
  expect(fetch.mock.calls[2][1]?.body).toBe(fetch.mock.calls[3][1]?.body)
  expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toMatchObject({bid:'a',category:'support',message:'Access help'})
})

it.each(['/buyers', '/invoices'])('restores the directory after sign-in at %s', path => {
  rememberLogin(path, '')
  expect(takeLogin()).toBe(path)
  expect(takeLogin()).toBeUndefined()
})

it.each(['read', 'write'])('returns to sign-in on an expired support %s', async action => {
  const owner = {...active, choices:[{...one, access_status:'trial'}]}
  start('/account', owner, ...(action === 'write' ? [[]] : []), 401, anonymous)
  if (action === 'write') {
    await screen.findByText('No requests on this page.')
    fireEvent.change(screen.getByLabelText('Message'), {target:{value:'Renew access'}})
    fireEvent.click(screen.getByText('Submit request'))
  }
  await screen.findByText(/Continue to sign in/)
  expect(screen.queryByLabelText('Message')).toBeNull()
})

it('keeps skipped setup local to the selected business', async () => {
  const trial = {...one,access_status:'trial'}
  start('/today',{...active,choices:[trial]},empty)
  fireEvent.click(await screen.findByText('Skip for now'))
  expect(localStorage.getItem('vg.setup.a')).toBe('skipped')
  cleanup()
  start('/today',{...active,selected:'b',choices:[{...trial,bid:'b'}]},{...empty,business:'b'})
  await screen.findByText('Skip for now')
  localStorage.removeItem('vg.setup.a')
})
