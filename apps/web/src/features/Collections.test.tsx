// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { detail } from '../ui01/sample'
import { Collections } from './Collections'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function example() {
  const info = structuredClone(detail)
  info.position.choices = { '080': ['DEMO-080', '5000000'] }
  return info
}
function show(info = example(), role = 'owner') {
  const reload = vi.fn(async () => undefined)
  const view = render(<MemoryRouter><Collections info={info} role={role} csrf="test" reload={reload} /></MemoryRouter>)
  return { reload, ...view }
}
const button = (name: string) => screen.getByRole('button', { name })
const click = (name: string) => fireEvent.click(button(name))
const fill = (name: RegExp, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
function review() {
  fill(/Evidence or reason/, 'Sample evidence')
  click('Review change')
}
it('keeps a reported payment out of cash until the owner verifies and allocates it', () => {
  const info = example()
  info.id = '240'
  info.position.choices = { '240': ['DEMO-240', '24000000'], '080': ['DEMO-080', '5000000'] }
  info.current.bill = 'DEMO-240'
  info.current.principal = '24000000'
  info.position.history = []
  const operator = show(info, 'operator')
  expect(screen.queryByText('Verify bank receipt')).toBeNull()
  click('Report payment')
  fill(/Amount/, '100000')
  review()
  screen.getByText(/₹2,40,000 → ₹2,40,000/)
  operator.unmount()
  const claim = { ...detail.position.history[0], invoice: '240', action: 'claim' as const,
    amount: '10000000', evidence: 'Buyer screenshot', request_id: 'claim', day: null }
  Object.assign(info.position, { history: [claim], blockers: [claim], held: true, open_items: ['claim'] })
  show(info)
  button('Resolve hold or claim')
  button('Reject claim')
  click('Verify bank receipt')
  fill(/Amount/, '130000')
  fill(/Bank value/, '2026-12-18')
  fill(/Bank account/, 'Demo')
  fill(/transaction ID/, 'DEMO-R1')
  fill(/Allocate to DEMO-240/, '100000')
  fill(/Allocate to DEMO-080/, '30000')
  fill(/Linked evidence/, 'claim')
  review()
  screen.getByText(/₹2,40,000 → ₹1,40,000/)
  screen.getByText(/₹50,000 → ₹20,000/)
  screen.getByText(/Approval alone does not lift/)
  button('Verify and approve')
})
it('keeps the Friday miss visible after late payment and gives viewers no actions', () => {
  const info = example()
  const first = show(info, 'viewer')
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.getByText('Unfulfilled now').textContent).toContain('₹20,000')
  first.unmount()
  info.position.shortfall = '0'
  info.position.choices['080'][1] = '3000000'
  info.current.principal = '3000000'
  show(info)
  expect(screen.getByText('Unfulfilled now').textContent).toContain('₹0')
  within(screen.getByText(/^Missed on/, { selector: 'div' })).getByText('₹20,000')
})
it('links a reversal to the original transaction and restores principal', () => {
  show()
  click('Reverse receipt')
  fill(/Linked evidence/, 'credit')
  review()
  screen.getByText(/Linked to Verified receipt.*DEMO-R2/)
  screen.getByText(/₹50,000 → ₹80,000/)
})
it('retains all six adjustments', () => {
  show()
  click('Post adjustment')
  expect(screen.getAllByRole('option').map(o => o.getAttribute('value')))
    .toEqual(['tds','fee','credit_note','discount','write_off','debit_note'])
})
it('prevents double submission and retries a timeout with the same body', async () => {
  const post = vi.fn().mockRejectedValueOnce(new DOMException('timeout', 'TimeoutError')).mockResolvedValue(new Response())
  vi.stubGlobal('fetch', post)
  const { reload } = show()
  click('Place hold')
  review()
  click('Confirm change')
  click('Confirm change')
  await screen.findByRole('alert')
  expect(post).toHaveBeenCalledTimes(1)
  expect(button('Edit').hasAttribute('disabled')).toBe(true)
  click('Confirm change')
  await screen.findByText(/Saved\./)
  expect(reload).toHaveBeenCalledOnce()
  expect(post.mock.calls[1][1].body).toBe(post.mock.calls[0][1].body)
})
it.each([403,409])('blocks repeated confirmation after HTTP %s', async status => {
  vi.stubGlobal('fetch', async () => new Response(null, { status }))
  show()
  click('Place hold')
  review()
  click('Confirm change')
  await screen.findByRole('alert')
  expect(button('Confirm change').hasAttribute('disabled')).toBe(true)
})
