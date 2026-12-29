import { createRoot } from 'react-dom/client'
import { Link, BrowserRouter, Route, Routes } from 'react-router'
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { checkHealth } from './features/health'
import { Access } from './features/Access'
import './style.css'
import './frame.css'
import './workspace.css'
import { checked } from './features/amounts'
import { Brand, Recovery } from './features/Frame'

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
  const healthy = query.data?.api === 'Live' && query.data.database === 'Ready'
  return <main className="health">
    <Brand />
    <div className="health-title">
      <h1>Service status</h1>
      <button disabled={query.isFetching} onClick={() => void query.refetch()}>
        {query.isFetching ? 'Checking…' : healthy ? 'Refresh' : 'Retry'}
      </button>
    </div>
    <p role="status">{!query.data ? 'Checking services…' : healthy ? 'API and database available' :
      query.data.api === 'Live' ? 'Some services are unavailable. Wait for recovery before saving changes.' :
        'Cannot reach the service. Check your connection and retry.'}</p>
    <dl aria-live="polite">
      <Service name="API" state={query.data?.api} />
      <Service name="PostgreSQL" state={query.data?.database} />
    </dl>
    <footer>{!!query.dataUpdatedAt && <div>Last checked {checked(new Date(query.dataUpdatedAt).toISOString())}</div>}
      Checks every 15 seconds</footer>
    <Link to="/">← Back to Twerz</Link>
  </main>
}

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={new QueryClient()}>
    <BrowserRouter>
      <Routes>
        <Route path="/admin" element={<Access />} />
        <Route path="/login" element={<Access />} />
        <Route path="/signup" element={<Access />} />
        <Route path="/join" element={<Access />} />
        <Route path="/" element={<Access />} />
        <Route path="/account" element={<Access account />} />
        <Route path="/today" element={<Access today />} />
        <Route path="/results" element={<Access books />} />
        <Route path="/buyers/:buyer?" element={<Access today />} />
        <Route path="/imports/:batch?" element={<Access books />} />
        <Route path="/bank/:source?" element={<Access books />} />
        <Route path="/invoices" element={<Access today />} />
        <Route path="/invoices/:invoice" element={<Access books />} />
        <Route path="/status" element={<Status />} />
        <Route path="*" element={<Recovery title="Page not found" />} />
      </Routes>
    </BrowserRouter>
  </QueryClientProvider>,
)
