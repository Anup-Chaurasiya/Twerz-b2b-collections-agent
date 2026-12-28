// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { Today } from './Today'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const empty = { business: 'one', language: 'English', team: [], day: '2026-12-16', buyers: [] }
const bill = { id: 'i', bill: 'DEMO-080', checked: '2026-12-14T10:00:00Z', as_of: '2026-12-14' }
const buyer = { id: 'b', name: 'B', company: 'Demo', amount: '8000000', bills: [bill],
  history: [], task: { action: 'refresh', invoice: 'i', reason: 'Books need refreshing', priority: 3 } }

function show(data: object, role = 'owner') {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => data }))
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><Today business={{ review_enabled: true, results_enabled: true, simulated_mail: true, bid: 'one', role, name: 'Synthetic' }} csrf="test" /></MemoryRouter>
  </QueryClientProvider>)
}

it('announces loading and empty books without sample buyers', async () => {
  show(empty)
  screen.getByText('Loading Today…')
  await screen.findByText(/No invoices yet/)
  expect(screen.queryByRole('article')).toBeNull()
})

it('routes stale books to imports and respects the preferred language', async () => {
  show({ ...empty, buyers: [buyer], language: 'Hindi' })
  expect((await screen.findByRole('link', { name: 'बही अपडेट करें' })).getAttribute('href')).toBe('/imports')
  expect(screen.queryByText('Review invoice')).toBeNull()
})

it('lets viewers inspect the source without editing', async () => {
  show({ ...empty, buyers: [buyer] }, 'viewer')
  await screen.findByText('See source')
  expect(screen.queryByText('Manage task')).toBeNull()
})

it('rejects a response from a switched business', async () => {
  show({ ...empty, business: 'two', buyers: [buyer] })
  await screen.findByRole('alert')
  expect(screen.queryByRole('article')).toBeNull()
})
