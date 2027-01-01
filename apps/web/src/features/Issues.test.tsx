// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { detail } from '../ui01/sample'
import { Issues } from './Issues'
import type { components } from '../schema'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
type Event = components['schemas']['IssueEvent']
function show(role = 'operator', count = 4) {
  const info = structuredClone(detail)
  info.id = '030'
  info.current.bill = 'DEMO-030'
  info.current.principal = '3000000'
  info.issue_hold = true
  info.members = { staff: 'Dispatch team' }
  const actions: Event['action'][] = ['open','assign','attach','attach','preview','acknowledge','release']
  info.issues = [{ events: actions.slice(0,count).map((action,i) => ({
    action, format: 'png', request_id: String(i), invoice: info.id, actor: 'staff', scope: 'invoice',
    balance: '3000000', version: i, note: '', at: '2026-12-15T07:00:00Z',
    reason: 'Missing signed challan', assignee: 'staff', deadline: '2026-12-18',
  })) }]
  const reload = vi.fn()
  return { reload, ...render(<Issues info={info} role={role} reload={reload} csrf="test" />) }
}
it('shows the original and corrected copy without viewer access to proof', () => {
  show('viewer')
  screen.getByText(/Original · Version 1/)
  screen.getByText(/Replacement · Version 2/)
  expect(screen.queryByRole('button')).toBeNull()
})
it.each([410,422])('keeps the hold and blocks verification for failed proof access %s', async status => {
  const post = vi.fn().mockResolvedValueOnce(Response.json({key:'ticket'}))
    .mockResolvedValueOnce(Response.json({detail:'Unreadable proof'}, {status}))
  vi.stubGlobal('fetch',post)
  const { reload } = show()
  fireEvent.click(screen.getByText('Open latest proof'))
  expect((await screen.findByRole('alert')).textContent).toMatch(status === 410 ? /expired/ : /Unreadable/)
  expect(screen.getByText('Prepare preview').hasAttribute('disabled')).toBe(true)
  expect(post.mock.calls[0][0]).toBe('/api/v1/issues/ticket/3')
  expect(reload).not.toHaveBeenCalled()
})
it('requires acknowledgement then owner release without posting cash', async () => {
  const post = vi.fn().mockResolvedValue(Response.json({}))
  vi.stubGlobal('fetch',post)
  const operator = show('operator',5)
  for (const [label,value] of [['Acknowledged by','Demo buyer'],['Agreed resolution','Copy received'],['Acknowledgement date','2026-12-18']]) {
    fireEvent.change(screen.getByLabelText(label),{target:{value}})
  }
  fireEvent.click(screen.getByText('Record acknowledgement'))
  await waitFor(() => expect(operator.reload).toHaveBeenCalledOnce())
  operator.unmount()
  const pending = show('operator',6)
  screen.getByText('Awaiting owner approval')
  expect(screen.queryByText('Approve and release this hold')).toBeNull()
  pending.unmount()
  const owner = show('owner',6)
  screen.getByText(/₹30,000 still owed/)
  fireEvent.change(screen.getByLabelText('Owner resolution'),{target:{value:'Checked'}})
  fireEvent.click(screen.getByText('Approve and release this hold'))
  await waitFor(() => expect(owner.reload).toHaveBeenCalledOnce())
  expect(post.mock.calls.map(([url,options]) => [url,JSON.parse(options.body).action]))
    .toEqual([['/api/v1/issues','acknowledge'],['/api/v1/issues','release']])
})

it('reads a cited second page through a private image ticket', async () => {
  vi.stubGlobal('URL', { createObjectURL:vi.fn().mockReturnValueOnce('blob:first').mockReturnValueOnce('blob:second'), revokeObjectURL:vi.fn() })
  const post = vi.fn(async (url:string) => {
    if (url.includes('/ticket/')) return Response.json({key:'ticket'})
    if (url.endsWith('/ocr')) return Response.json({source:'Buyer C\fChallan DC30',warnings:['Check the invoice.'],document:{fields:[{field:'challan',source:{quote:'DC30',page:2,start:8}}]}})
    return new Response('raster', {headers:{'Content-Type':'image/png','X-Proof-Pages':'2'}})
  })
  vi.stubGlobal('fetch',post)
  show()
  fireEvent.click(screen.getByText('Open latest proof'))
  fireEvent.click(await screen.findByText('Read scan locally'))
  await screen.findByText('Check the invoice.')
  screen.getByText(/challan · page 2, offset 8/)
  fireEvent.click(screen.getByText('Next page'))
  await screen.findByText('Page 2 of 2')
  screen.getByText('Challan DC30')
  expect(post.mock.calls.at(-1)?.[0]).toBe('/api/v1/issues/read?page=2')
  expect(screen.getByAltText('Private document preview').getAttribute('src')).toBe('blob:second')
})
