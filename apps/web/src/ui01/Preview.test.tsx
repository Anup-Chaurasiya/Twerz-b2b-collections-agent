// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { Preview } from './Preview'

afterEach(cleanup)
const pick = (value: string) => fireEvent.change(screen.getByRole('combobox'), { target: { value } })
const click = (name: RegExp) => fireEvent.click(screen.getByRole('button', { name }))

it.each(['Focus','Split'])('preserves priority and separates principal from the missed promise in %s', mode => {
  render(<Preview />)
  click(new RegExp(mode))
  expect(screen.getAllByRole('button', { name: /Review dispute|Review promise/ })[0].textContent).toContain('Contact paused')
  click(/Review promise/)
  const invoice = screen.getByRole('region', { name: 'Selected invoice' })
  expect(invoice.textContent).toContain('Still owed₹50,000')
  expect(invoice.textContent).toContain('Short on 18 Dec₹20,000')
  click(/Check payment history/)
  expect(invoice.textContent).toContain('DEMO-R2')
  fireEvent.keyDown(invoice, { key: 'Escape' })
  expect(screen.queryByText(/Short on 18 Dec/)).toBeNull()
})

it('clears selection and hides balances on stale, denied and offline screens', () => {
  render(<Preview />)
  click(/Review promise/)
  for (const story of ['Stale books', 'Offline', 'Access denied', 'First visit', 'Loading', 'Load error']) {
    pick(story)
    expect(document.body.textContent).not.toContain('₹')
  }
  click(/Retry/)
  click(/View all 6/)
  screen.getByText('₹18,750.25')
  click(/← Today/)
  expect(screen.queryByText('₹18,750.25')).toBeNull()
})

it.each(['Viewer','Operator'])('shows a read-only history without approval for %s', role => {
  render(<Preview />)
  pick(role)
  click(/Review promise/)
  click(/Check payment history/)
  screen.getByText(role === 'Viewer' ? /Read only/ : /Prepare for owner review/)
  expect(screen.queryByRole('button', { name: /approve/i })).toBeNull()
})
