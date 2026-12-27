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
