// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'
import { Results } from './Results'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function show() {
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}>
    <Results bid="current" csrf="local" />
  </QueryClientProvider></MemoryRouter>)
}

const report = {
  business: 'current', cutoff: '2026-12-18T09:00:00Z',
  packages: [], rows: [], totals: null, median_hours: null, unresolved_issues: 0,
}

it.each([
  ['Confirm opening balances', 'freeze'],
  ['Confirm pilot enrolment', 'pilot'],
])('confirms the business date for %s', async (button, path) => {
  const data = { ...report, day: '2026-12-18', monday: '2026-12-14', version: 7,
    rows: [{ invoice: 'i', bill: 'A', buyer: 'B', due: '2026-12-01', principal: '100',
      cash: '0', week: '0', missed: '0', task: { invoice: 'i', action: 'review' } }],
    totals: { principal: '100', overdue: '100', cash: '0', held: '0', due: '0',
      missed: '0', gross: '0', unresolved: '0', week: '0' } }
  const fetch = vi.fn().mockImplementation(async () => Response.json(data))
  vi.stubGlobal('fetch', fetch)
  show()
  const confirm = await screen.findByText(button)
  if (path === 'pilot') fetch.mockResolvedValueOnce(new Response(null, { status: 409 }))
  fireEvent.click(confirm)
  expect(fetch.mock.calls[1][0]).toBe('/api/v1/results/' + path)
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ day: data.day, version: 7 })
  if (path === 'pilot') expect(await screen.findByRole('alert')).toBeTruthy()
})

it('rejects a response for another business and retries into the empty state', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json({ ...report, business: 'other' }))
    .mockResolvedValueOnce(Response.json(report)))
  show()
  fireEvent.click(await screen.findByText('Retry'))
  expect(await screen.findByText('Import books')).toBeTruthy()
})

it('withholds totals and keeps invoice evidence reachable when stale', async () => {
  const rows = [{ invoice: 'i', bill: 'A', buyer: 'B', due: '2026-12-01', stale: true,
    cash: '0', missed: '0', task: { invoice: 'i', action: 'refresh', reason: 'Stale' } }]
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ ...report, rows })))
  show()
  expect(await screen.findByText(/Totals hidden/)).toBeTruthy()
  expect(screen.queryByText(/Open principal/)).toBeNull()
  expect(screen.getByText('View ledger and proof').getAttribute('href')).toBe('/invoices/i')
})

it('links S8 amounts to evidence and hides the report after revocation', async () => {
  const rows = ['14000000', '5000000', '3000000'].map((principal, i) => ({
    invoice: String(i), bill: ['DEMO-240', 'DEMO-080', 'DEMO-030'][i], buyer: 'Buyer',
    principal, cash: ['10000000', '3000000', '0'][i], held: i === 2, week: '0', missed: '0',
    task: { invoice: String(i), action: 'Check' }, due: '2026-12-01', cleared_this_week: 0,
  }))
  const totals = { principal: '22000000', cash: '13000000', gross: '16000000', unresolved: '3000000',
    held: '3000000', due: '0', missed: '0', overdue: '22000000', week: '0' }
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(Response.json({ ...report, day: '2026-12-21', monday: '2026-12-21', rows, totals }))
    .mockResolvedValueOnce(new Response(null, { status: 403 })))
  show()
  await screen.findByRole('link', { name: /Still owed.*₹2,20,000/ })
  expect(screen.getByRole('link', { name: /Unique bank credits.*₹1,60,000/ }).getAttribute('href')).toBe('/bank')
  expect(screen.getByRole('link', { name: /Unmatched credits.*₹30,000/ })).toBeTruthy()
  const search = screen.getByRole('searchbox')
  fireEvent.change(search, {target:{value:'demo-030'}})
  expect(screen.queryByText(/DEMO-240 · Buyer/)).toBeNull()
  expect(screen.getByText(/DEMO-030 · Buyer/)).toBeTruthy()
  fireEvent.change(search, {target:{value:'लंबा नाम'}})
  expect(screen.getByText(/No matching invoices/)).toBeTruthy()
  fireEvent.click(screen.getByRole('link', { name: /Verified cash.*₹1,30,000/ }))
  expect(screen.getByText(/DEMO-240 · Buyer/)).toBeTruthy()
  expect(screen.getByText(/DEMO-080 · Buyer/)).toBeTruthy()
  expect(screen.queryByText(/DEMO-030 · Buyer/)).toBeNull()
  fireEvent.click(screen.getByText('Refresh'))
  await screen.findByRole('alert')
  expect(screen.queryByText('₹2,20,000')).toBeNull()
})

it('only offers tickets for ready packages', async () => {
  const packages = ['failed', 'expired', 'queued', 'ready'].map(state => ({
    id: state, state, cutoff: report.cutoff, expires: '2026-12-25T09:00:00Z',
  }))
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ ...report, packages }))
    .mockResolvedValueOnce(Response.json({ ticket: 'single' }))
    .mockResolvedValueOnce(new Response(null, { status: 403 }))
    .mockResolvedValueOnce(Response.json(report))
  vi.stubGlobal('fetch', fetch)
  show()
  await screen.findByText(/Case · expired/)
  expect(screen.getByText(/Case · failed/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Download ZIP' }))
  await screen.findByRole('alert')
  expect(fetch.mock.calls[1][0]).toBe('/api/v1/results/exports/ready/ticket')
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ ticket: 'single' })
})
