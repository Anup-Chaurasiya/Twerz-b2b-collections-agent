import { createRoot } from 'react-dom/client'
import { Navigate, BrowserRouter, Route, Routes } from 'react-router'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Access } from './features/Access'
import './style.css'
import './frame.css'
import './workspace.css'
import { Recovery } from './features/Frame'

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
        <Route path="/status" element={<Navigate to="/" replace />} />
        <Route path="*" element={<Recovery title="Page not found" />} />
      </Routes>
    </BrowserRouter>
  </QueryClientProvider>,
)
