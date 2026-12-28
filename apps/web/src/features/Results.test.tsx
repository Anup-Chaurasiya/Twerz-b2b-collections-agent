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
