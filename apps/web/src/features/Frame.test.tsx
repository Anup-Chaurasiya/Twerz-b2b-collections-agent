// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { Access } from './Access'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function open(path: string, role: string, enabled: boolean) {
  vi.stubGlobal('scrollTo', vi.fn())
  const fetch = vi.fn(async () => Response.json({
    csrf: 'local', selected: 'one',
    choices: [{ bid: 'one', name: 'Example', role, results_enabled: enabled }],
  }))
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]}><Access books /></MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

it.each([
  ['/bank', 'viewer', true, 'Bank'],
  ['/bank/source', 'viewer', true, 'Bank'],
  ['/results', 'viewer', true, 'Results'],
  ['/results', 'operator', true, 'Results'],
  ['/results', 'owner', false, 'Results'],
] as const)('keeps %s unavailable for %s without loading protected data', async (path, role, enabled, label) => {
  const fetch = open(path, role, enabled)
  await screen.findByRole('alert')
  const nav = within(screen.getByRole('navigation'))
  expect(nav.queryByText(label)).toBeNull()
  expect(screen.getByRole('link', { name: 'Return to Today' }).getAttribute('href')).toBe('/today')
  expect(screen.getAllByRole('banner')).toHaveLength(1)
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(fetch).toHaveBeenCalledWith('/api/v1/session', { cache: 'no-store', signal: expect.any(AbortSignal) })
})
