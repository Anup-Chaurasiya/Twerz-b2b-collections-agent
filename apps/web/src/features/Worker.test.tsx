// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Worker } from './Worker'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const dead = {
  business: 'one', paused: false, attempts: 5, version: 'original', lag_seconds: 77,
  error_code: 'lease_expired', dead_at: '2026-12-18T09:00:00Z',
}

function open(summary = false) {
  render(<QueryClientProvider client={new QueryClient()}>
    <Worker {...(summary ? { day: '2026-12-18' } : { operations: true as const })} bid="one" csrf="test" />
  </QueryClientProvider>)
  fireEvent.click(screen.getByText(summary ? 'Daily summary' : 'Review schedule'))
}

it('requires a reason and reuses the redrive request on a lost response', async () => {
  const calls: string[] = []
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
    if (!init.method) return Response.json(dead)
    calls.push(String(init.body))
    if (calls.length === 1) throw Error('network')
    return new Response(null, { status: 409 })
  })
  open()
  const retry = await screen.findByText('Retry review')
  fireEvent.change(screen.getByLabelText('Reason for change'), { target: { value: '   ' } })
  expect(retry.hasAttribute('disabled')).toBe(true)
  fireEvent.change(screen.getByLabelText('Reason for change'), { target: { value: 'Reviewed' } })
  fireEvent.click(retry)
  await screen.findByText(/Could not confirm/)
  fireEvent.click(retry)
  await screen.findByText(/review schedule changed/)
  expect(calls).toHaveLength(2)
  expect(calls[0]).toEqual(calls[1])
  expect(JSON.parse(calls[0])).toMatchObject({ action: 'redrive', version: 'original', reason: 'Reviewed' })
})

it('hides operational details after a business switch', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...dead, business: 'two' }))
  open()
  await screen.findByText(/Couldn’t load daily reviews/)
  expect(screen.queryByText('Retry review')).toBeNull()
})

it('shows the owner totals and confirms a pause from refreshed state', async () => {
  let paused = false
  vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => {
    if (init.method) paused = JSON.parse(String(init.body)).action === 'pause'
    return Response.json({
      business: 'one', version: 'current', paused, attempts: 0, lag_seconds: 0,
      due_at: '2026-12-18T18:30:00Z',
      summary: {
        day: '2026-12-18', updated: '2026-12-18T09:00:00Z', reviews: 3,
        missed: 1, outstanding: '35000000', actions: { verify: 2, hold: 1 },
      },
    })
  })
  open()
  open(true)
  await screen.findByText('₹3,50,000 outstanding')
  screen.getByText(/Claims and bank checks 2/)
  fireEvent.change(screen.getByLabelText('Reason for change'), { target: { value: 'Review' } })
  fireEvent.click(screen.getByText('Pause reviews'))
  await screen.findByText('Resume reviews')
})

it('withholds a previous day’s totals while waiting for the new summary', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...dead,
    summary: { day: '2026-12-17', updated: '2026-12-17T09:00:00Z', outstanding: '35000000' },
  }))
  open(true)
  await screen.findByText('Today’s summary is pending.')
  expect(screen.queryByLabelText('Reason for change')).toBeNull()
  expect(screen.queryByText(/outstanding/)).toBeNull()
})
