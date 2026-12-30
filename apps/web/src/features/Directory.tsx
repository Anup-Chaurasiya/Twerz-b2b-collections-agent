import { ChevronRight, Search } from 'lucide-react'
import { Link } from 'react-router'
import type { components } from '../schema'
import { Amount, Day } from './Frame'
import './directory.css'

const defaults = { search: '', conflicts: false, latest: false }
export const initialFilters = { buyers: defaults, invoices: defaults }
export type DirectoryProps = {
  directories: typeof initialFilters
  onFilter: (filters: typeof initialFilters) => void
}

type Props = Partial<DirectoryProps> & {
  page: keyof typeof initialFilters
  data?: components['schemas']['Queue']
  viewer: boolean
}

export function Directory({ page, data, viewer, directories = initialFilters, onFilter }: Props) {
  const invoices = page === 'invoices'
  const filters = directories[page]
  const update = (patch: Partial<typeof defaults>) =>
    onFilter?.({ ...directories, [page]: { ...filters, ...patch } })
  const term = filters.search.trim().toLowerCase()
  const matches = (text: string) => text.toLowerCase().includes(term)
  const team = new Map(data?.team.map(m => [m.id, m.label]))
  const rows = (data?.buyers ?? []).flatMap(buyer => {
    const byName = matches(buyer.name)
    const bills = buyer.bills.filter(b => (byName || matches(b.bill)) && (!filters.conflicts || b.conflict))
    if (!invoices) bills.sort((a, b) => a.due.localeCompare(b.due))
    return (invoices ? bills : bills.slice(0, 1)).map(bill => ({ buyer, bill }))
  }).sort((a, b) => (filters.latest ? -1 : 1) * a.bill.due.localeCompare(b.bill.due))
  const total = data?.buyers.reduce((n, b) => n + (invoices ? b.bills.length : 1), 0)
  return <>
    <div className="line day-title">
      <h1>{invoices ? 'Invoices' : 'Buyers'}</h1>
      {invoices && <Link className="import-link" to="/imports">{viewer ? 'Import history' : 'Import & history'}</Link>}
    </div>
    {data && !total && <div className="directory-empty">
      <h2>{invoices ? 'No invoices yet' : 'No buyers yet'}</h2>
      <p>{viewer ? 'An owner or operator can import invoices. Buyers and their balances will appear here after confirmation.'
        : 'Import your invoices to add buyers and see their outstanding balances.'}</p>
      {!viewer && <Link className="primary" to="/imports">Import invoices</Link>}
    </div>}
    {data && !!total && <>
      <p>From Today’s queue · <Day value={data.day} /></p>
      <div className="directory-tools">
        <label><Search size={18} aria-hidden="true" />
          <input type="search" aria-label="Find a buyer or invoice" placeholder="Find buyer or invoice"
            value={filters.search} onChange={e => update({ search: e.target.value })} />
        </label>
        <select aria-label="Due order" value={filters.latest ? 'latest' : 'first'}
          onChange={e => update({ latest: e.target.value === 'latest' })}>
          <option value="first">Earliest due</option><option value="latest">Latest due</option>
        </select>
        <button aria-pressed={filters.conflicts} onClick={() => update({ conflicts: !filters.conflicts })}>Source conflicts</button>
      </div>
      <div className="result-count" role="status">{rows.length} of {total} {page}</div>
      <div className="register">
        <div className="register-head" aria-hidden="true">
          <span>{invoices ? 'Invoice' : 'Buyer'}</span><span>{invoices ? 'Buyer' : 'Assigned to'}</span>
          <span>{invoices ? 'Due date' : 'First due'}</span><span>{invoices ? 'Still owed' : 'Buyer total'}</span>
        </div>
        {rows.map(({ buyer, bill }) => {
          const id = invoices ? bill.id : buyer.id
          const conflict = invoices ? bill.conflict : buyer.bills.some(b => b.conflict)
          return <Link key={id} to={'/' + page + '/' + id} state={{ fromToday: true }}>
            <span><b>{invoices ? bill.bill : buyer.name}</b>
              <small>{invoices ? buyer.company : buyer.company + ' · ' + bill.bill}</small>
              {conflict && <small className="conflict">Check source</small>}
            </span>
            <span>{invoices ? buyer.name : buyer.assignee ? team.get(buyer.assignee) ?? 'Former member' : 'Unassigned'}</span>
            <span><span className="compact">Due </span><Day value={bill.due} /></span>
            <b><Amount value={invoices ? bill.principal : buyer.amount} /><small className="compact">{invoices ? 'Still owed' : 'Buyer total'}</small></b>
            <ChevronRight size={18} aria-hidden="true" />
          </Link>
        })}
        {!rows.length && <div className="no-results">No matching {page}. <button onClick={() => update(defaults)}>Clear filters</button></div>}
      </div>
    </>}
  </>
}
