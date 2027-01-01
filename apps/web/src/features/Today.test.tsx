// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { Today } from './Today'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const empty = { business: 'one', language: 'English', team: [], day: '2026-12-16', buyers: [] }
const bill = { id: 'i', bill: 'DEMO-080', checked: '2026-12-14T10:00:00Z', as_of: '2026-12-14' }
const buyer = { id: 'b', name: 'B', company: 'Demo', amount: '8000000', bills: [bill],
  history: [], task: { action: 'refresh', invoice: 'i', reason: 'Books need refreshing', priority: 3 } }

function show(data: object, role = 'owner') {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => Response.json(url.endsWith('/decisions') ? { business: 'one', cases: [], records: [] } : data)))
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><Today business={{ review_enabled: true, results_enabled: true, access_status: 'existing', simulated_mail: true, bid: 'one', role, name: 'Synthetic' }} csrf="test" /></MemoryRouter>
  </QueryClientProvider>)
}

it('announces loading and empty books without sample buyers', async () => {
  show(empty)
  screen.getByText('Loading Today…')
  expect(screen.queryByText('View sample')).toBeNull()
  await screen.findByText(/No invoices yet/)
  expect(screen.queryByRole('article')).toBeNull()
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.queryByText('DEMO-240')).toBeNull()
  expect(screen.getAllByRole('listitem')).toHaveLength(8)
})

it('directs an operator to import without fictional balances', async () => {
  show(empty, 'operator')
  expect((await screen.findByText('Import invoices')).getAttribute('href')).toBe('/imports')
  expect(screen.queryByText('View sample')).toBeNull()
  screen.getByText('Required columns')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('finds an invoice outside the priority list and restores the queue', async () => {
  show({ ...empty, buyers: [{ ...buyer, task: { ...buyer.task, priority: 8 } }] }, 'viewer')
  const field = await screen.findByRole('searchbox')
  fireEvent.change(field, { target: { value: 'demo-080' } })
  screen.getByRole('article')
  fireEvent.change(field, { target: { value: 'no match' } })
  screen.getByText('No matching buyers or invoices.')
  fireEvent.click(screen.getByLabelText('Clear search'))
  screen.getByText('No reviews due today.')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('explains read-only access without offering uploads to viewers', async () => {
  show(empty, 'viewer')
  await screen.findByText(/read-only access/)
  expect(screen.queryByRole('link')).toBeNull()
  expect(screen.queryByText('Required columns')).toBeNull()
})

it('keeps setup hidden when invoices exist but none need review', async () => {
  show({ ...empty, buyers: [{ ...buyer, task: { ...buyer.task, priority: 8 } }] })
  await screen.findByText('No reviews due today.')
  expect(screen.queryByText('View sample')).toBeNull()
})

it('does not treat an incomplete response as empty books', async () => {
  show({ ...empty, buyers: undefined })
  await screen.findByRole('alert')
  expect(screen.queryByText('View sample')).toBeNull()
})

it('routes stale books to imports and respects the preferred language', async () => {
  show({ ...empty, buyers: [buyer], language: 'Hindi' })
  expect((await screen.findByRole('link', { name: 'बही अपडेट करें · B · DEMO-080' })).getAttribute('href')).toBe('/imports')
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

it('keeps server order and limits priorities without hiding other buyers', async () => {
  const buyers = ['reconcile', 'hold', 'verify', 'refresh'].map((action, i) => ({
    ...buyer, id: String(i), name: 'Buyer ' + i,
    task: { ...buyer.task, action, priority: i },
  }))
  show({ ...empty, buyers })
  expect((await screen.findAllByRole('article')).map(row => row.dataset.buyer)).toEqual(['0', '1', '2'])
  screen.getByText('File differs or invoice is missing')
  screen.getByText('Buyer on hold')
  fireEvent.click(screen.getByRole('button', { name: /All buyers/ }))
  expect(screen.getAllByRole('article')).toHaveLength(4)
  expect(vi.mocked(fetch).mock.calls.map(([url]) => url)).toEqual(['/api/v1/today', '/api/v1/today/decisions'])
})

it('keeps a retry id after a lost save and blocks stale edits after a conflict', async () => {
  show({ ...empty, buyers: [{ ...buyer, version: 'v1' }] }, 'operator')
  fireEvent.click(await screen.findByText('Manage task'))
  const save = screen.getByText('Snooze until tomorrow')
  const request = vi.mocked(fetch)
  request.mockRejectedValueOnce(Error()).mockResolvedValueOnce(new Response(null, { status: 409 }))
  fireEvent.click(save)
  await screen.findByText(/Could not confirm/)
  fireEvent.click(save)
  await screen.findByText(/This task changed/)
  expect(save.closest('fieldset')?.disabled).toBe(true)
  const posts = request.mock.calls.filter(([, init]) => init?.method === 'POST')
  expect(posts).toHaveLength(2)
  expect(posts[0][1]?.body).toEqual(posts[1][1]?.body)
  expect(JSON.parse(String(posts[0][1]?.body))).toMatchObject({ version: 'v1', request_id: expect.any(String) })
})

it('removes edit controls and the internal draft after a role downgrade', async () => {
  const client = new QueryClient()
  vi.stubGlobal('fetch', async () => Response.json({ ...empty, buyers: [buyer] }))
  const view = (role: string) => <QueryClientProvider client={client}><MemoryRouter>
    <Today business={{ bid: 'one', role, name: 'Synthetic', review_enabled: false, results_enabled: false, access_status: 'existing', simulated_mail: false }} csrf="test" />
  </MemoryRouter></QueryClientProvider>
  const app = render(view('operator'))
  fireEvent.click(await screen.findByText('Manage task'))
  fireEvent.change(screen.getByLabelText('Internal call note'), { target: { value: 'synthetic draft' } })
  app.rerender(view('viewer'))
  await screen.findByText('See source')
  expect(screen.queryByText('Manage task')).toBeNull()
  expect(screen.queryByDisplayValue('synthetic draft')).toBeNull()
})

it('shows a retry after a failed read and hides the queue offline', async () => {
  show({ ...empty, buyers: [buyer] }, 'operator')
  await screen.findByText('Refresh books')
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
  try {
    fireEvent(window, new Event('offline'))
    await screen.findByText(/Offline. Reconnect/)
    expect(screen.queryByRole('article')).toBeNull()
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 403 }))
    vi.restoreAllMocks()
    fireEvent(window, new Event('online'))
    fireEvent.click(await screen.findByText('Retry'))
    await screen.findByText('Refresh books')
  } finally {
    vi.restoreAllMocks()
  }
})

it('identifies the buyer and invoice in Hindi review links', async () => {
  show({ ...empty, language: 'Hindi', buyers: [{ ...buyer,
    task: { ...buyer.task, action: 'review', reason: '13 days overdue' } }] })
  await screen.findByText('13 दिन से बकाया')
  screen.getByRole('link', { name: 'बिल जाँचें · B · DEMO-080' })
})

it.each([['owner', '/bank'], ['operator', '/bank'], ['viewer', '/invoices/i']])(
  'distinguishes a bank hold from a payment claim for %s', async (role, href) => {
    show({ ...empty, buyers: [{ ...buyer, task: {
      ...buyer.task, action: 'verify', reason: 'Bank credit awaiting review',
    } }] }, role)
    const link = await screen.findByRole('link', { name: /Review (bank credits|invoice) · B/ })
    expect(link.getAttribute('href')).toBe(href)
    expect(screen.queryByText('Review claim')).toBeNull()
  })
