// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router'
import { Access } from './Access'
import { detail, queue } from '../ui01/sample'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function openPage(path: string, role = 'owner', info: object | null = detail) {
  vi.stubGlobal('scrollTo', vi.fn())
  Element.prototype.scrollIntoView = vi.fn()
  const data = structuredClone(queue)
  data.buyers[0].name = data.buyers[1].name
  data.buyers[0].bills[0].conflict = true
  const requests: string[] = []
  vi.stubGlobal('fetch', async (url: string) => {
    if (url.endsWith('session')) return Response.json({
      selected: 'demo', csrf: 'test', choices: [{ bid: 'demo', name: 'Demo', role }],
    })
    if (url.endsWith('today')) return Response.json(data)
    requests.push(url)
    return info ? Response.json(info) : new Response(null, { status: 403 })
  })
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}>
    <Routes>
      <Route path="/buyers/:buyer?" element={<Access today />} />
      <Route path="/invoices" element={<Access today />} />
      <Route path="/invoices/:invoice" element={<Access books />} />
    </Routes>
  </MemoryRouter></QueryClientProvider>)
  return requests
}

it('finds one of two same-name buyers by bill, then restores the row and filters', async () => {
  const requests = openPage('/buyers')
  const search = await screen.findByRole('searchbox')
  expect(screen.getAllByText('Mehta Engineering')).toHaveLength(2)
  fireEvent.change(search, { target: { value: 'demo-080' } })
  screen.getByText('1 of 6 buyers')
  expect(requests).toEqual([])
  fireEvent.click(screen.getByText('Mehta Engineering'))
  fireEvent.click(await screen.findByText('DEMO-080'))
  await screen.findByText('Collections')
  fireEvent.click(screen.getByText('← Back'))
  await screen.findByText('Activity')
  fireEvent.click(screen.getByText('← Back'))
  await screen.findByText('1 of 6 buyers')
  expect((screen.getByRole('searchbox') as HTMLInputElement).value).toBe('demo-080')
  await waitFor(() => expect(document.activeElement?.getAttribute('href')).toBe('/buyers/buyer080'))
})

it('orders bills by due date and clears empty conflict searches without detail requests', async () => {
  const requests = openPage('/invoices', 'viewer')
  const search = await screen.findByRole('searchbox')
  expect(screen.getAllByText(/^DEMO-/)[0].textContent).toBe('DEMO-240')
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'latest' } })
  expect(screen.getAllByText(/^DEMO-/)[0].textContent).toBe('DEMO-184')
  fireEvent.click(screen.getByText('Source conflicts'))
  screen.getByText('1 of 6 invoices')
  fireEvent.change(search, { target: { value: '080' } })
  fireEvent.click(screen.getByText('Clear filters'))
  screen.getByText('6 of 6 invoices')
  expect(requests).toEqual([])
})

it('reports unknown buyers', async () => {
  openPage('/buyers/unknown')
  await screen.findByText('Buyer unavailable.')
})

it('shows denial without a balance', async () => {
  openPage('/invoices/080', 'operator', null)
  await screen.findByText(/Access unavailable/)
  expect(screen.queryByText('Still owed')).toBeNull()
})

it('keeps missing source history separate from the amount owed', async () => {
  openPage('/invoices/080', 'viewer', { ...detail, history: [] })
  await screen.findByText('Source history unavailable')
  expect(screen.getByText('Still owed').textContent).toContain('₹50,000')
  expect(screen.queryByText('Keep recorded details')).toBeNull()
  expect(screen.queryByText('Replies')).toBeNull()
})

it.each(['operator', 'owner', 'viewer'])('restricts opening corrections for %s', async role => {
  openPage('/invoices/080', role, { ...detail, history: [{ ...detail.history[0], status: 'difference' }],
    position: { ...detail.position, history: [] } })
  await screen.findByText('Review difference')
  expect(Boolean(screen.queryByText('Keep recorded details'))).toBe(role !== 'viewer')
  expect(Boolean(screen.queryByText('Confirm opening correction'))).toBe(role === 'owner')
})
