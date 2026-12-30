// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { TallyPreview } from './TallyPreview'

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })

async function start(status: number, resumed = false) {
  vi.useFakeTimers()
  const calls: string[] = []
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    calls.push(path + init.body)
    if (status !== 200) return new Response(null, { status })
    return Response.json({
      rows: [{ facts: { buyer: 'A', bill: 'Test', principal: '10000', original: '10000',
        issued: '2026-12-01', due: '2026-12-10' }, invoice: 'one', status: 'unchanged', line: 1 }],
      file_total: '10000', tracked_total: '10000', conflicts: [], cancelled: [], csv_overlap: [],
      as_of: '2026-12-14', observed: '2026-12-14T08:00:00Z',
    })
  })
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter><TallyPreview bid="fixture" csrf="test" device={2} checkpoint={1}
      status={resumed ? { health: 'online', version: 2, refresh_id: 'active', retrying: false } : undefined} /></MemoryRouter>
  </QueryClientProvider>)
  if (!resumed) await act(async () => { fireEvent.click(screen.getByText('Check every minute')) })
  return calls
}

async function advance(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms) })
}

it('bounds transient retries and reuses the preview key', async () => {
  const calls = await start(503)
  for (const delay of [5000, 10000, 20000]) {
    const count = calls.length
    await advance(delay - 1)
    expect(calls).toHaveLength(count)
    await advance(1)
    expect(calls).toHaveLength(count + 1)
  }
  await advance(120000)
  expect(calls).toHaveLength(4)
  expect(new Set(calls).size).toBe(1)
  expect(screen.getByText('Retry same request')).toBeTruthy()
})

it('stops immediately on lost access', async () => {
  const calls = await start(403)
  await advance(120000)
  expect(calls).toHaveLength(1)
  expect(screen.getByRole('alert').textContent).toContain('owner access')
})

it('requests a server schedule once without a browser polling timer', async () => {
  const calls = await start(200)
  await advance(120000)
  expect(calls).toHaveLength(1)
  expect(calls[0]).toContain('/api/v1/tally/preview')
  expect(calls[0]).toContain('"schedule":true')
})

it('can pause the existing schedule after reopening', async () => {
  const calls = await start(200, true)
  expect(screen.queryByText('Confirm snapshot')).toBeNull()
  await act(async () => { fireEvent.click(screen.getByText('Pause refresh')) })
  await advance(120000)
  expect(calls).toEqual(['/api/v1/tally/pause{"business":"fixture","generation":"active"}'])
})
