// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Routes, Route } from 'react-router'
import { detail } from '../ui01/sample'
import { Bank } from './Bank'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const preview = {
  id: 'file', version: 3, preview_hash: 'digest', company: 'Demo', account: 'Bank',
  total: '3000000', bound: false, errors: [],
  rows: [{ line: 2, transaction: 'R3', amount: '3000000', status: 'new', confidence: 'ambiguous',
    day: '2026-12-18', booked: '2026-12-18', reasons: ['Amount alone'], narration: 'unknown' }],
}

function show(role = 'owner', path = '/bank/file?preview=1') {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="/bank/:source?" element={<Bank business={{ review_enabled: true, results_enabled: true, access_status: 'existing', simulated_mail: true, bid: 'one', role, name: 'Demo' }} csrf="test" />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>)
}

it('rejects conflicting IDs before an owner can import', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...preview, rows: [{ ...preview.rows[0], status: 'conflict' }] }))
  show()
  await screen.findByRole('alert')
  expect(screen.queryByText('Link account and import')).toBeNull()
})

it('keeps operator previews read-only', async () => {
  vi.stubGlobal('fetch', async () => Response.json(preview))
  show('operator')
  await screen.findByText(/Ask the owner/)
  expect(screen.queryByText('Link account and import')).toBeNull()
})

it('reuses the confirmation key on lost responses and displays stale versions', async () => {
  const commits: string[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (!url.endsWith('/commit')) return Response.json(preview)
    commits.push(String(init.body))
    if (commits.length === 1) throw Error('network')
    return Response.json({ detail: 'Check bank rows and preview again' }, { status: 409 })
  })
  show()
  fireEvent.click(await screen.findByText('Link account and import'))
  await screen.findByText(/Connection lost/)
  fireEvent.click(screen.getByText('Link account and import'))
  await screen.findByText(/preview again/)
  expect(commits).toHaveLength(2)
  expect(commits[0]).toEqual(commits[1])
  expect(JSON.parse(commits[0])).toMatchObject({ preview_hash: 'digest', version: 3 })
})

const credit = { ...preview.rows[0], id:'credit', batch:'file', company:'Demo', account:'Bank',
  state:'unmatched', candidates:[], splits:{}, released:false, excess:'3000000' }
const report = { version:3, today:'2026-12-21', as_of:'2026-12-21', gross:'3000000', allocated:'0',
  unallocated:'3000000', principal:'5000000', reversed:'0', fees:'0', tds:'0', credits:[credit],
  invoices:[{id:'080', company:'Demo', buyer:'Demo buyer', bill:'DEMO-080', opening:'2026-12-14', balance:'5000000'}] }
const invoice = { ...detail, position:{...detail.position, history:[], choices:{'080':['DEMO-080','5000000'],other:['DEMO-081','2000000']}} }

it('leaves an ambiguous transfer unselected and makes past dates read only', async () => {
  vi.stubGlobal('fetch', async (url:string) => Response.json(url.endsWith('/file') ? preview :
    url.includes('as_of') ? {...report, as_of:'2026-12-18'} : report))
  show('owner','/bank')
  expect((await screen.findByLabelText('Verify against invoice') as HTMLSelectElement).value).toBe('')
  fireEvent.change(screen.getByLabelText('As of'), {target:{value:'2026-12-18'}})
  await screen.findByText('Return to today')
  expect(screen.queryByText('Import bank file')).toBeNull()
  expect(screen.queryByLabelText('Verify against invoice')).toBeNull()
  fireEvent.click(screen.getByText('Return to today'))
  await screen.findByLabelText('Verify against invoice')
})
it('lets operators prepare a split with excess but never approve it', async () => {
  const post = vi.fn()
  vi.stubGlobal('fetch', async (url:string, init:RequestInit) => {
    if (init.method === 'POST') {
      post(JSON.parse(init.body as string))
      return Response.json({})
    }
    return Response.json(url.endsWith('/file') ? preview : url.includes('invoices') ? invoice : report)
  })
  show('operator','/bank')
  fireEvent.change(await screen.findByLabelText('Verify against invoice'),{target:{value:'080'}})
  fireEvent.change(await screen.findByLabelText(/Allocate to DEMO-080/),{target:{value:'15000'}})
  fireEvent.change(screen.getByLabelText(/Allocate to DEMO-081/),{target:{value:'10000'}})
  screen.getByText(/Proposed ₹25,000 · Remaining ₹5,000/)
  fireEvent.click(screen.getByText('Review change'))
  expect(screen.queryByText('Verify and approve')).toBeNull()
  fireEvent.click(screen.getByText('Confirm change'))
  await screen.findByText(/Saved\./)
  expect(post).toHaveBeenCalledWith(expect.objectContaining({action:'prepare',transaction:'R3',
    splits:{'080':'1500000',other:'1000000'}}))
})
it('blocks a reversed credit even when the original splits remain', async () => {
  vi.stubGlobal('fetch', async (url:string) => Response.json(url.endsWith('/file') ? preview :
    {...report, credits:[{...credit,state:'reversed',splits:{'080':'3000000'}}]}))
  show('owner','/bank')
  await screen.findByText(/Excluded from receipts/)
  expect(screen.queryByLabelText('Verify against invoice')).toBeNull()
})
it('stops approval when the selected invoice version changed', async () => {
  vi.stubGlobal('fetch', async (url:string) => Response.json(url.endsWith('/file') ? preview :
    url.includes('invoices') ? {...invoice,version:4} : report))
  show('owner','/bank')
  fireEvent.change(await screen.findByLabelText('Verify against invoice'),{target:{value:'080'}})
  await screen.findByText(/Balances changed/)
  expect(screen.queryByText('Review change')).toBeNull()
})
it('separates manual credits from imported credits in Today', async () => {
  const item = {account:'Bank',transaction:'R3',amount:'3000000',day:'2026-12-18',evidence:'Imported'}
  vi.stubGlobal('fetch', async (url:string) => Response.json(url.endsWith('/file') ? preview :
    url.endsWith('/today') ? {business:'one',revision:3,unmatched:[item,{...item,transaction:'M1',request_id:'m'}]} : report))
  show('owner','/bank')
  fireEvent.click(await screen.findByText('Manual entries'))
  await screen.findByText('Unmatched bank credits (1)')
  screen.getByText('₹30,000 · M1')
  expect(screen.queryByText('₹30,000 · R3')).toBeNull()
})
