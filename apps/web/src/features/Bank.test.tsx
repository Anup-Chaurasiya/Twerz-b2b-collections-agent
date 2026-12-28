// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Routes, Route } from 'react-router'
import { Bank } from './Bank'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

const preview = {
  id: 'file', version: 3, preview_hash: 'digest', company: 'Demo', account: 'Bank',
  total: '3000000', bound: false, errors: [],
  rows: [{ line: 2, transaction: 'R3', amount: '3000000', status: 'new', confidence: 'ambiguous',
    day: '2026-12-18', booked: '2026-12-18', reasons: ['Amount alone'], narration: 'unknown' }],
}

function show(role = 'owner') {
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/bank/file?preview=1']}>
      <Routes><Route path="/bank/:source" element={<Bank business={{ review_enabled: true, results_enabled: true, simulated_mail: true, bid: 'one', role, name: 'Demo' }} csrf="test" />} /></Routes>
    </MemoryRouter>
  </QueryClientProvider>)
}

it('rejects conflicting IDs before an owner can import', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ ...preview, rows: [{ ...preview.rows[0], status: 'conflict' }] }))
  show()
  await screen.findByRole('alert')
  expect(screen.queryByText('Link account and import')).toBeNull()
})

it('keeps operator previews read-only', async () => {
  vi.stubGlobal('fetch', async () => Response.json(preview))
  show('operator')
  await screen.findByText(/Ask the owner/)
  expect(screen.queryByText('Link account and import')).toBeNull()
})

it('reuses the confirmation key on lost responses and displays stale versions', async () => {
  const commits: string[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (!url.endsWith('/commit')) return Response.json(preview)
    commits.push(String(init.body))
    if (commits.length === 1) throw Error('network')
    return Response.json({ detail: 'Check bank rows and preview again' }, { status: 409 })
  })
  show()
  fireEvent.click(await screen.findByText('Link account and import'))
  await screen.findByText(/Connection lost/)
  fireEvent.click(screen.getByText('Link account and import'))
  await screen.findByText(/preview again/)
  expect(commits).toHaveLength(2)
  expect(commits[0]).toEqual(commits[1])
  expect(JSON.parse(commits[0])).toMatchObject({ preview_hash: 'digest', version: 3 })
})
