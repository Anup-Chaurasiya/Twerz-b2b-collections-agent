// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Routes, Route } from 'react-router'
import { Books } from './Books'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const facts = { buyer: 'B', bill: 'DEMO-080', original: '8000000', principal: '7000000', issued: '2026-11-05', due: '2026-12-05' }
const report = {
  id: 'batch', company: 'Demo', as_of: '2026-12-14', version: 2, preview_hash: 'abc',
  rows: [{ line: 2, invoice: 'bill', status: 'difference', facts, current: { ...facts, principal: '8000000' } }],
  file_total: '7000000', tracked_total: '8000000',
}

function show(role = 'operator', path = '/imports', enabled = true) {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/imports/:batch?" element={
        <Books business={{ review_enabled: true, results_enabled: enabled, simulated_mail: true, bid: 'test', role, name: 'Test books' }} csrf="test" />
      } /></Routes>
    </MemoryRouter>
  </QueryClientProvider>)
}
it('hides results when disabled for the owner', async () => {
  vi.stubGlobal('fetch', async () => Response.json([]))
  show('owner', '/imports', false)
  await screen.findByLabelText(/Outstanding invoices/)
  expect(screen.queryByText('Results')).toBeNull()
})

function select() {
  const file = new File(['test'], 'test.csv', { type: 'text/csv' })
  fireEvent.change(screen.getByLabelText(/Outstanding invoices/), { target: { files: [file] } })
}
const columns = { fields: ['buyer_ref', 'invoice_ref'], headers: ['Bill', 'Buyer'], mapping: [1, 0], saved: true }

it('shows a saved mapping and keeps the confirmation key after a lost response', async () => {
  const confirmations: string[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/columns')) return Response.json(columns)
    if (url.endsWith('/commit')) {
      confirmations.push(String(init.body))
      if (confirmations.length === 1) throw new Error('network')
      return Response.json(report)
    }
    if (url.endsWith('/batch')) return Response.json(report)
    if (!init.method) return Response.json([])
    expect((init.headers as Record<string, string>)['X-Columns']).toBe('1,0')
    return Response.json(report)
  })
  show()
  select()
  await screen.findByText(/Saved mapping applied/)
  fireEvent.click(screen.getByText('Preview invoices'))
  await screen.findByText('Difference')
  expect(screen.getAllByText('₹80,000')).toHaveLength(2)
  expect(screen.getAllByText('₹70,000')).toHaveLength(2)
  fireEvent.click(screen.getByText('Confirm import'))
  await screen.findByRole('alert')
  fireEvent.click(screen.getByText('Confirm import'))
  await screen.findByText('Confirmed import')
  expect(confirmations).toHaveLength(2)
  expect(confirmations[0]).toEqual(confirmations[1])
  expect(JSON.parse(confirmations[0])).toMatchObject({ version: 2, preview_hash: 'abc' })
  expect(screen.getByText(/Open invoice/).getAttribute('href')).toBe('/invoices/bill')
})

it('blocks duplicate column mappings and keeps invalid rows out of confirmation', async () => {
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => Response.json(
    url.endsWith('/columns') ? columns : init.method ? { errors: [{ line: 3, reason: 'Invalid calendar date' }] } : [],
  ))
  show()
  select()
  const buyer = await screen.findByLabelText('Buyer reference')
  fireEvent.change(buyer, { target: { value: 0 } })
  expect((screen.getByText('Preview invoices') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.change(buyer, { target: { value: 1 } })
  fireEvent.click(screen.getByText('Preview invoices'))
  await screen.findByText('Row 3 · Invalid calendar date')
  expect(screen.queryByText('Confirm import')).toBeNull()
})

it('requires a fresh preview after a stale response and never queues offline writes', async () => {
  let requests = 0
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/columns')) return Response.json(columns)
    if (url.endsWith('/commit')) { requests++; return new Response(null, { status: 409 }) }
    return Response.json(init.method ? report : [])
  })
  show()
  select()
  fireEvent.click(await screen.findByText('Preview invoices'))
  fireEvent.click(await screen.findByText('Confirm import'))
  await screen.findByText(/Books changed/)
  fireEvent.click(screen.getByText('Back to mapping'))
  vi.stubGlobal('navigator', { onLine: false })
  fireEvent.click(screen.getByText('Preview invoices'))
  await screen.findByText(/Offline/)
  expect(requests).toBe(1)
})

it('allows history for viewers without exposing an upload', async () => {
  vi.stubGlobal('fetch', async () => Response.json([]))
  show('viewer')
  await waitFor(() => expect(screen.getByText(/Confirmed imports will/)).toBeTruthy())
  expect(screen.queryByLabelText(/Outstanding invoices/)).toBeNull()
})
