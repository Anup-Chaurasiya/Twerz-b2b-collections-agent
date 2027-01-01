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

it('keeps conflicting findings beside the source and requires a manual amount', async () => {
  const post = vi.fn().mockResolvedValue(Response.json({
    amount: '3000000', day: null, reply: { language:'en', confirm:['amount'], findings:[
      { intent:'claim', source:{ quote:'Paid part' } }, { intent:'dispute', source:{ quote:'dispute' } },
    ] },
  }))
  vi.stubGlobal('fetch',post)
  render(<Review enabled csrf="test" info={info} reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Show local suggestions'))
  await screen.findByText(/Suggested amount/)
  screen.getByText('Original reply')
  expect((screen.getByLabelText(/Claim or promise/) as HTMLInputElement).value).toBe('')
  expect((screen.getByLabelText('Decision') as HTMLSelectElement).value).toBe('')
  fireEvent.click(screen.getByLabelText(/AI off/))
  expect(screen.queryByText(/Suggested amount/)).toBeNull()
  screen.getByText('Original reply')
  expect(post).toHaveBeenCalledOnce()
})

it('keeps an edited greeting visible and clears the draft on language change', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ mode:'local', greeting:'Hello team,', body:'Please check ₹42.05.' })))
  render(<Review enabled csrf="test" info={info} reload={vi.fn()} />)
  fireEvent.click(screen.getByText('Preview balance wording'))
  const greeting = await screen.findByLabelText('Suggested greeting')
  fireEvent.change(greeting, {target:{ value:'Dear team,' }})
  screen.getByDisplayValue('Dear team,')
  screen.getByText('Please check ₹42.05.')
  fireEvent.change(screen.getByLabelText('Draft language'), {target:{ value:'hi' }})
  expect(screen.queryByText('Please check ₹42.05.')).toBeNull()
})
