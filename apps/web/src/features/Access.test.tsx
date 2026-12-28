// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, focusManager } from '@tanstack/react-query'
import { Access } from './Access'
import { MemoryRouter } from 'react-router'

afterEach(() => { cleanup(); vi.unstubAllGlobals(); focusManager.setFocused(undefined) })

function setup(lose = false) {
  vi.stubGlobal('scrollTo', vi.fn())
  let selected = 'a'
  const requests: Record<string, string>[] = []
  vi.stubGlobal('fetch', async (url: string, options?: RequestInit) => {
    if (url.endsWith('session')) return Response.json({
      selected, csrf: 'csrf-' + selected, choices: ['a', 'b'].map(bid => ({ bid, name: 'Company ' + bid, role: 'owner' })),
    })
    requests.push(JSON.parse(String(options?.body)))
    if (lose && requests.length === 1) throw new Error('lost response')
    return Response.json({ code: 'synthetic-code' })
  })
  const query = new QueryClient()
  render(<QueryClientProvider client={query}><MemoryRouter initialEntries={['/account']}>
    <Access account />
  </MemoryRouter></QueryClientProvider>)
  return { requests, changeBusiness: () => { selected = 'b' }, switchTab: async () => {
    focusManager.setFocused(false)
    selected = 'b'
    focusManager.setFocused(true)
    await screen.findAllByText('Company b')
  } }
}

async function draft() {
  const email = await screen.findByLabelText('Email address')
  fireEvent.change(email, { target: { value: 'a@example.test' } })
  return () => fireEvent.click(screen.getByText('Create invitation'))
}

it('clears an unsent draft after another tab switches business', async () => {
  const { switchTab } = setup()
  await draft()
  await switchTab()
  expect((screen.getByLabelText('Email address') as HTMLInputElement).value).toBe('')
})

it('refreshes a background tab on a session signal without trusting message data', async () => {
  let notify = () => {}
  vi.stubGlobal('BroadcastChannel', class {
    set onmessage(handler: () => void) { notify = handler }
    close() {}
  })
  const { changeBusiness } = setup()
  await draft()
  changeBusiness()
  const request = globalThis.fetch
  let resume!: () => void
  const gate = new Promise<void>(resolve => { resume = resolve })
  vi.stubGlobal('fetch', async (...args: Parameters<typeof fetch>) => {
    await gate
    return request(...args)
  })
  notify()
  await screen.findByText('Checking access…')
  expect(screen.queryByText('Company a')).toBeNull()
  expect(screen.queryByLabelText('Email address')).toBeNull()
  resume()
  await screen.findAllByText('Company b')
  expect((screen.getByLabelText('Email address') as HTMLInputElement).value).toBe('')
})

it('removes the displayed code after a shared session changes business', async () => {
  const { switchTab } = setup()
  const send = await draft()
  send()
  await screen.findByText('synthetic-code')
  await switchTab()
  expect(screen.queryByText('synthetic-code')).toBeNull()
})

it('reuses the same request after losing the response', async () => {
  const { requests } = setup(true)
  const send = await draft()
  send()
  await screen.findByRole('alert')
  send()
  await waitFor(() => expect(requests.length).toBe(2))
  expect(requests[0]).toEqual(requests[1])
  expect(requests[0].business).toBe('a')
  await screen.findByText('synthetic-code')
})

it.each(['operator', 'viewer'])('keeps owner actions off the direct account route for %s', async role => {
  const fetch = vi.fn(async () => Response.json({
    selected: 'a', csrf: 'local', choices: [{ bid: 'a', role, name: 'Example' }],
  }))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('scrollTo', vi.fn())
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={['/account']}>
    <Access account />
  </MemoryRouter></QueryClientProvider>)
  await screen.findByText('Business access')
  expect(screen.queryByText('Background tasks')).toBeNull()
  expect(screen.queryByText('Create invitation')).toBeNull()
  expect(fetch).toHaveBeenCalledTimes(1)
})
