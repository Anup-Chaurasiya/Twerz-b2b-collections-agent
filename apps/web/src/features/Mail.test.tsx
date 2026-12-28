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
