// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { components } from '../schema'
import { Review } from './Review'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
const info = { id: 'bill', version: 4, position: { blockers: [{
  invoice: 'bill', request_id: 'reply', inbound: true, evidence: 'Paid part today. We dispute the rest.',
}] } } as components['schemas']['Detail']

it('keeps manual holds available with suggestions disabled', () => {
  render(<Review csrf="test" info={info} reload={vi.fn()} />)
  expect(screen.getByText('Log reply and pause buyer')).toBeTruthy()
  expect(screen.getByText('Review manually')).toBeTruthy()
  expect(screen.queryByText('Show local suggestions')).toBeNull()
  expect(screen.queryByText('Preview balance wording')).toBeNull()
})

it('lets a reviewer record a dispute without a provider and retry a lost result', async () => {
  const send = vi.fn().mockRejectedValueOnce(Error('offline')).mockResolvedValueOnce(Response.json({}))
  vi.stubGlobal('fetch', send)
  const reload = vi.fn().mockResolvedValue(undefined)
  render(<Review enabled csrf="test" info={info} reload={reload} />)
  fireEvent.click(screen.getByLabelText(/AI off/))
  fireEvent.click(screen.getByText('Review manually'))
  fireEvent.change(await screen.findByLabelText('Decision'), { target: { value: 'Quality dispute' } })
  fireEvent.change(screen.getByLabelText(/Confirmation or correction/), { target: { value: 'Reviewed' } })
  expect(send).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Record reviewed decision'))
  await screen.findByRole('alert')
  fireEvent.click(screen.getByText('Record reviewed decision'))
  await waitFor(() => expect(reload).toHaveBeenCalledOnce())
  expect(send.mock.calls[0][0]).toBe('/api/v1/issues?review_id=reply')
  expect(send.mock.calls[0][1].body).toBe(send.mock.calls[1][1].body)
  expect(JSON.parse(send.mock.calls[1][1].body)).toMatchObject({ invoice: 'bill', version: 4, action: 'open', scope: 'buyer' })
})
