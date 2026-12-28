import { Download } from 'lucide-react'

const header = 'source_company,buyer_ref,invoice_ref,issued_on,due_on,original_inr,open_inr,as_of'

export function InvoiceTemplate({ compact = false }: { compact?: boolean }) {
  return <a className="template" download="invoice-header.csv"
    href={'data:text/csv;charset=utf-8,' + encodeURIComponent(header + '\r\n')}>
    <Download size={16} aria-hidden="true" />{compact ? 'Download header ↓' : 'Download template'}
  </a>
}

export function ColumnGuide() {
  return <ul>
    <li>Source company</li><li>Buyer reference</li>
    <li>Bill number</li><li>Issue date</li>
    <li>Due date</li><li>Books as of</li>
    <li>Original amount (₹)</li><li>Outstanding (₹)</li>
  </ul>
}
