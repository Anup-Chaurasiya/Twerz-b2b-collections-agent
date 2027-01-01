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

function show(role = 'operator', path = '/imports', enabled = true, daily = false) {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/imports/:batch?" element={
        <Books business={{ daily_xml: daily, review_enabled: true, results_enabled: enabled, access_status: 'existing', simulated_mail: true, bid: 'test', role, name: 'Test books' }} csrf="test" />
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

it('rejects multiple dropped files and accepts one CSV through the same mapping flow', async () => {
  const fetch = vi.fn(async (url: string) => Response.json(url.endsWith('/columns') ? columns : []))
  vi.stubGlobal('fetch', fetch)
  show()
  const zone = screen.getByText('Drop your CSV here')
  const file = new File(['Bill,Buyer'], 'test.csv', { type: 'text/csv' })
  fireEvent.drop(zone, { dataTransfer: { files: [file, file] } })
  screen.getByText('Choose one CSV file at a time.')
  fireEvent.drop(zone, { dataTransfer: { files: [file] } })
  await screen.findByText('Preview invoices')
  expect(fetch.mock.calls.filter(([url]) => url.endsWith('/columns'))).toHaveLength(1)
})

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
  expect(screen.getByText(/Confirmation uncertain/)).toBeTruthy()
  expect((screen.getByText('Back to mapping') as HTMLButtonElement).disabled).toBe(true)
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
  expect((screen.getByText('Confirm import') as HTMLButtonElement).disabled).toBe(true)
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

it('checks a lost confirmation without submitting again', async () => {
  let commits = 0
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (url.endsWith('/columns')) return Response.json(columns)
    if (url.endsWith('/commit')) { commits++; throw new Error('network') }
    return Response.json(url.endsWith('/imports') && !init.method ? [] : report)
  })
  show()
  select()
  fireEvent.click(await screen.findByText('Preview invoices'))
  fireEvent.click(await screen.findByText('Confirm import'))
  fireEvent.click(await screen.findByText('Check batch'))
  await screen.findByText('Confirmed import')
  expect(commits).toBe(1)
})

it('keeps the opening total visible when filtering repeated and missing rows', async () => {
  const item = { ...report.rows[0], facts: { ...facts, principal: '8000000' } }
  const preview = { ...report, file_total: '32000000', tracked_total: '35000000', rows: [
    { ...item, status: 'unchanged' },
    { ...item, line: 3, status: 'duplicate' },
    { ...item, line: 4, status: 'new', invoice: 'large', facts: { ...facts, bill: 'DEMO-240', principal: '24000000' }, current: null },
    { ...item, line: 0, status: 'missing', invoice: 'absent', facts: { ...facts, bill: 'DEMO-030', principal: '3000000' }, current: null },
  ] }
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) =>
    Response.json(url.endsWith('/columns') ? columns : init.method ? preview : []))
  show('owner')
  expect(screen.getByText('Download header ↓').getAttribute('href')).toContain('source_company%2Cbuyer_ref%2Cinvoice_ref')
  select()
  fireEvent.click(await screen.findByText('Preview invoices'))
  fireEvent.click(await screen.findByText('Show only flags and duplicates'))
  expect(screen.queryByText('New')).toBeNull()
  expect(screen.getByText('Duplicate')).toBeTruthy()
  expect(screen.getByText(/Absent from file/)).toBeTruthy()
  expect(screen.getByText(/No payment is recorded/)).toBeTruthy()
  expect(screen.getByText('₹3,50,000')).toBeTruthy()
  expect(screen.getByText('₹3,20,000')).toBeTruthy()
})

it('requires an owner to check CSV matches before confirming a daily scan', async () => {
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.includes('daily?')) return Response.json({ generation: 'device', guid: 'company-1',
      company: 'Demo', today: report.as_of, pending: report.as_of, offline: true })
    if (url.endsWith('daily/preview')) return Response.json({ ...report, source: 'daily-xml-v1', csv_matches: ['bill'] })
    return Response.json([])
  })
  show('owner', '/imports', true, true)
  fireEvent.click(screen.getByText('TallyPrime daily sync'))
  await screen.findByText(/Device offline/)
  fireEvent.click(await screen.findByText(/Review invoices for/))
  const confirm = await screen.findByText('Confirm import') as HTMLButtonElement
  expect(confirm.disabled).toBe(true)
  fireEvent.click(screen.getByLabelText(/I checked the company/))
  expect(confirm.disabled).toBe(false)
})

it('keeps CSV available if daily status fails', async () => {
  vi.stubGlobal('fetch', async (url: string) => url.includes('daily?') ? new Response('', { status: 503 }) : Response.json([]))
  show('owner', '/imports', true, true)
  fireEvent.click(screen.getByText('TallyPrime daily sync'))
  await screen.findByText('Could not load device status.')
  expect(screen.queryByText('Revoke daily sync')).toBeNull()
  expect(screen.getByLabelText('Outstanding invoices')).toBeTruthy()
})
