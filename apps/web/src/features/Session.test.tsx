// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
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
    return typeof next === 'number' ? new Response(null, { status: next }) : Response.json(next)
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes>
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

it('selects the sole membership once and verifies it before loading Today', async () => {
  const fetch = start('/', { ...anonymous, managed: false }, 200, { csrf: 'fresh', choices: [one] }, 200, active, empty)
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
