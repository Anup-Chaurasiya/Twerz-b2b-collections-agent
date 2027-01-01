// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { Today } from './Today'

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs() })

const key = { business: 'one', buyer: 'b', invoice: 'i', version: 'v1' }
const bill = { id: 'i', bill: 'DEMO-240', principal: '24000000', checked: '2026-12-14T10:00:00Z', as_of: '2026-12-14' }
const item = { id: 'b', version: 'v1', name: 'Demo buyer', company: 'Demo', amount: '24000000', bills: [bill],
  history: [], task: { action: 'verify', invoice: 'i', reason: 'Payment claim needs bank verification', priority: 2 } }
const queue = { business: 'one', team: [], day: '2026-12-15', buyers: [item] }
const suggestion = { key, action: 'verify_transfer', reason: 'Check bank', evidence: [],
  trusted: { invoice_number: bill.bill, outstanding_paise: bill.principal, cutoff_shortfall_paise: null } }

function show(post: (body: string) => Response, role = 'operator', business = 'one', enabled = false) {
  const calls: string[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    if (init?.method === 'POST') {
      calls.push(String(init.body))
      return post(String(init.body))
    }
    return Response.json(url.endsWith('decisions') ? { business, cases: [enabled ? { ...suggestion,
      evidence: [{ source: { id: 'reply123', kind: 'reply', version: 2 }, span: [0, 18] }] } : suggestion],
      explainable: enabled ? ['i'] : [], records: [] } : queue)
  }))
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><Today business={{ review_enabled: false, results_enabled: false, access_status: 'existing',
      simulated_mail: true, bid: 'one', role, name: 'Synthetic' }} csrf="test" /></MemoryRouter>
  </QueryClientProvider>)
  return calls
}

it('keeps the same command and timing on retry and stops on stale version', async () => {
  const calls = show(() => new Response(null, { status: calls.length === 1 ? 503 : 409 }))
  fireEvent.change(await screen.findByLabelText('Your decision'), { target: { value: 'ask_person' } })
  const button = screen.getByText('Record decision')
  fireEvent.click(button)
  fireEvent.click(button)
  fireEvent.click(await screen.findByText('Retry'))
  await screen.findByText('Refresh Today')
  expect(calls).toHaveLength(2)
  expect(calls[0]).toBe(calls[1])
  expect(JSON.parse(calls[0])).toMatchObject({ key, decision: 'correct', correction: 'ask_person' })
  expect(screen.queryByText('Record decision')).toBeNull()
})

it('hides feedback after a business switch', async () => {
  show(() => new Response(), 'operator', 'other')
  await screen.findByText('Refresh Today')
  expect(screen.queryByText('Verify transfer')).toBeNull()
})

it('does not request decision records as a viewer', async () => {
  show(() => new Response(), 'viewer')
  await screen.findByText('Demo buyer')
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1))
  expect(screen.queryByText('Record decision')).toBeNull()
})
it('only explains on demand and links the simulation to the correction', async () => {
  const calls = show(body => {
    const { request_id, decision } = JSON.parse(body)
    return Response.json(decision ? request_id : { mode: 'simulation', explanation_id: request_id,
      quote: 'will pay', reason: 'promise', source: 'reply123', version: 2, start: 3, end: 11 })
  }, 'operator', 'one', true)
  const button = await screen.findByText('Explain this action')
  expect(calls).toHaveLength(0)
  fireEvent.click(button)
  fireEvent.click(button)
  await screen.findByText(/Simulation/)
  await screen.findByText('will pay')
  expect(calls).toHaveLength(1)
  fireEvent.change(screen.getByLabelText('Your decision'), { target: { value: 'ask_person' } })
  fireEvent.click(screen.getByText('Record decision'))
  await waitFor(() => expect(calls).toHaveLength(2))
  expect(JSON.parse(calls[1]).explanation_id).toBe(JSON.parse(calls[0]).request_id)
})

it('keeps manual controls after provider failure', async () => {
  show(() => new Response(null, { status: 503 }), 'operator', 'one', true)
  fireEvent.click(await screen.findByText('Explain this action'))
  await screen.findByText(/Explanation unavailable/)
  expect(screen.getByText('Record decision')).toBeTruthy()
})
