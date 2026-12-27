import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes } from 'react-router'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { checkHealth } from './features/health'
import { Access } from './features/Access'
import './style.css'

function Service({ name, state }: { name: string, state?: string }) {
  return <div>
    <dt>{name}</dt>
    <dd data-ok={state === 'Live' || state === 'Ready'}>{state ?? 'Checking…'}</dd>
  </div>
}

function Status() {
  const query = useQuery({
    queryKey: ['health'], queryFn: checkHealth, refetchInterval: 15000,
    networkMode: 'always', retry: false,
  })
  return <main>
    <header>VasooliGuard <small>Local</small></header>
    <section>
      <h1>Service status</h1>
      <button disabled={query.isFetching} onClick={() => void query.refetch()}>
        {query.isFetching ? 'Checking…' : 'Refresh'}
      </button>
    </section>
    <dl aria-live="polite">
      <Service name="API" state={query.data?.api} />
      <Service name="PostgreSQL" state={query.data?.database} />
    </dl>
    <footer>Checks every 15 seconds</footer>
  </main>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={new QueryClient()}>
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Access />} />
        <Route path="/today" element={<Access today />} />
        <Route path="/results" element={<Access books />} />
        <Route path="/buyers/:buyer" element={<Access today />} />
        <Route path="/imports/:batch?" element={<Access books />} />
        <Route path="/bank/:source?" element={<Access books />} />
        <Route path="/invoices/:invoice" element={<Access books />} />
        <Route path="/status" element={<Status />} />
      </Routes>
    </BrowserRouter>
  </QueryClientProvider>,
)
