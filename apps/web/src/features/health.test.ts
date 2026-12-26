import { afterEach, expect, it, vi } from 'vitest'
import { api } from '../client'
import { checkHealth } from './health'

afterEach(() => { vi.restoreAllMocks() })

it('keeps liveness visible during a database outage', async () => {
  vi.spyOn(api, 'GET')
    .mockResolvedValueOnce({ data: { status: 'live' }, response: new Response() })
    .mockResolvedValueOnce({ error: { status: 'unavailable' }, response: new Response(null, { status: 503 }) })
  expect(await checkHealth()).toEqual({ api: 'Live', database: 'Unavailable' })
})

it('reports unknown database state when the API cannot be reached', async () => {
  vi.spyOn(api, 'GET').mockRejectedValue(new Error('offline'))
  expect(await checkHealth()).toEqual({ api: 'Unreachable', database: 'Unknown' })
})
