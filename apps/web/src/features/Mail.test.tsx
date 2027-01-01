// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { Mail } from './Mail'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('keeps an accepted submission available for reconciliation even after a legacy cancellation', async () => {
  const submission = 'local-send'
  const events = [
    { action: 'approved', target: 'preview', submission },
    { action: 'submitting', submission },
    { action: 'accepted', submission },
    { action: 'cancel', target: 'preview' },
  ].map((event, id) => ({ ...event, id: String(id), invoice: 'bill', at: '2026-12-15T09:00:00Z' }))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ version: 1, events, policy: {}, proofs: {} })))
  render(<Mail invoice="bill" version={1} csrf="test" reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Refresh email'))
  await screen.findByText('Local inbox · accepted')
  expect(screen.getByText('Dispatch or reconcile')).toBeTruthy()
  expect(screen.queryByText('Cancel approval')).toBeNull()
})

it('blocks owner approval while held even when the preview has no reasons', async () => {
  const thread = { version:1, events:[], policy:{}, proofs:{} }
  vi.stubGlobal('fetch', async (url:string) => Response.json(url.includes('/thread/') ? thread : {
    id:'p', action:'preview', draft:{subject:'Balance',body:'Check',expires:'2026-12-15T09:00:00Z'},
  }))
  render(<Mail held invoice="bill" version={1} csrf="test" reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Refresh email'))
  fireEvent.click(await screen.findByText('Preview exact email'))
  expect((await screen.findByText('Approve and queue')).hasAttribute('disabled')).toBe(true)
})
it('keeps a failed simulated dispatch out of the local inbox', async () => {
  const events = [{action:'approved', invoice:'bill', id:'approved', submission:'local', at:'2026-12-15T09:00:00Z'}]
  vi.stubGlobal('fetch', async (url:string) => url.includes('/thread/') ?
    Response.json({version:1, events, policy:{}, proofs:{}}) :
    Response.json({detail:'Local delivery unavailable'}, {status:503}))
  render(<Mail invoice="bill" version={1} csrf="test" reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Refresh email'))
  fireEvent.click(await screen.findByText('Dispatch or reconcile'))
  await screen.findByText('Local delivery unavailable')
  screen.getByText('No simulated deliveries.')
  expect(screen.queryByText('Local inbox · accepted')).toBeNull()
})

it('uses the suggested greeting only after editing and previewing, without approval', async () => {
  const post = vi.fn(async (url:string, options: RequestInit) => {
    if (url.includes('/thread/')) return Response.json({version:1,events:[],policy:{},proofs:{}})
    if (url.includes('/draft/')) return Response.json({mode:'simulation',greeting:'Namaste ji,',body:'Locked facts'})
    const data = JSON.parse(String(options.body))
    return Response.json({id:'p',action:data.action,draft:{body:data.message,expires:'2026-12-15T09:00:00Z'}})
  })
  vi.stubGlobal('fetch',post)
  render(<Mail invoice="bill" reviewEnabled version={1} csrf="test" reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Refresh email'))
  fireEvent.change(await screen.findByLabelText('Email language'),{target:{value:'hi-Latn'}})
  fireEvent.click(screen.getByText('Suggest courtesy line'))
  const field = await screen.findByDisplayValue('Namaste ji,')
  expect(screen.queryByText('Approve and queue')).toBeNull()
  fireEvent.change(field,{target:{value:'Namaste team,'}})
  fireEvent.click(screen.getByText('Preview exact email'))
  await screen.findByText('Owner review')
  const body = JSON.parse(String(post.mock.calls.find(([url]) => url.endsWith('/mail'))?.[1].body))
  expect(body).toMatchObject({message:'Namaste team,',action:'preview',language:'hi-Latn'})
  expect(body.body).toBeUndefined()
})

it('shows the scheduled balance and exclusions without a browser dispatch action', async () => {
  const plan = {day:'2026-12-15',decision:'2026-12-15T05:30:00Z',bill:'Demo 1',address:'a@example.test',amount:'24000000',mode:'review',reasons:['holiday']}
  const events = [{id:'approval',action:'approved',invoice:'bill',target:'p',submission:'job',at:plan.decision,draft:{rule:'r',expires:plan.decision}}]
  const post = vi.fn(async () => Response.json({version:1,policy:{},proofs:{},events,rule:{id:'r',address:plan.address,overdue:8},week:[plan]}))
  vi.stubGlobal('fetch',post)
  render(<Mail invoice="bill" version={1} csrf="test" reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Refresh email'))
  await screen.findByText('holiday')
  screen.getByText(/₹2,40,000 open today/)
  screen.getByDisplayValue('8')
  screen.getByText('Cancel approval')
  expect(screen.queryByText('Dispatch or reconcile')).toBeNull()
  expect(post).toHaveBeenCalledTimes(1)
})
