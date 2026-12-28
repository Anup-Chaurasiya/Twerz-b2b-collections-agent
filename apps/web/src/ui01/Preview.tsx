import { useState, useRef } from 'react'
import { company, queue, detail } from './sample'
import { rupees, date } from '../features/amounts'

const paths = {
  today: 'M4 5h16v16H4z M8 3v4m8-4v4M4 10h16m-12 5 3 3 5-5',
  people: 'M15 21v-2a6 5 0 0 0-12 0v2M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M17 4q6 3 0 7m1 4q4 1 3 6',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  check: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6',
  file: 'M6 3h8l5 5v13H6zM14 3v6h5M10 13h5m-5 4h4',
  close: 'M6 6l12 12M6 18 18 6',
  split: 'M3 4h18v16H3zM11 4v16',
  list: 'M4 6h16M4 12h16M4 18h16',
}
function Icon({ name }: { name: keyof typeof paths }) {
  return <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>
}

const stories = ['Owner', 'First visit', 'Stale books', 'Operator', 'Viewer', 'Hindi labels', 'Offline', 'Access denied', 'Load error', 'Loading']
type Buyer = typeof queue.buyers[number]
const initials = (s: string) => s.split(' ').slice(0, 2).map(word => word[0]).join('')

export function Preview() {
  const [story, change] = useState(stories[0])
  return <Workspace key={story} story={story} change={change} />
}

function Workspace({ story, change }: { story: string, change: (s: string) => void }) {
  const [split, layout] = useState(false)
  const [all, show] = useState(false)
  const [selected, select] = useState<Buyer>()
  const origin = useRef<HTMLButtonElement | null>(null)
  const hindi = story === 'Hindi labels'
  const blocked = ['First visit','Stale books','Offline','Access denied','Load error','Loading'].includes(story)
  const role = ['Operator','Viewer'].includes(story) ? story : 'Owner'
  const rows = all ? queue.buyers : queue.buyers.slice(0, 3)
  const navigate = (all: boolean) => { show(all); select(undefined) }
  function close() {
    select(undefined)
    requestAnimationFrame(() => origin.current?.focus())
  }
  const picker = <select aria-label="Sample scenario" value={story} onChange={e => change(e.target.value)}>
    {stories.map(s => <option key={s}>{s}</option>)}
  </select>
  return <div className="lab" onKeyDown={e => { if (selected && e.key === 'Escape') close() }}>
    <aside>
      <div className="logo"><svg width="31" height="34" viewBox="0 0 32 36" aria-hidden="true">
        <path fill="#8de6bb" d="M1 2h30v13Q31 27 16 35 1 27 1 15Z"/>
        <path fill="#103733" d="M6 9h6l4 9 5-12h6L16 28Z"/></svg>VasooliGuard</div>
      <small>Workspace</small>
      {!blocked && <nav>{[hindi ? 'आज' : 'Today','All buyers'].map((title,i) =>
        <button key={title} aria-pressed={all === !!i} onClick={() => navigate(!!i)}>
          <Icon name={i ? 'people' : 'today'} />{title}<span>{i ? queue.buyers.length : 3}</span>
        </button>)}</nav>}
      <div className="scenario"><small>Sample workspace</small>{picker}</div>
      <div className="identity"><b>{role === 'Owner' ? 'AS' : initials(role)}</b><div>{role === 'Owner' ? 'Aditi Shah' : 'Sample user'}<sub>{role}</sub></div></div>
    </aside>
    <main>
      <header><strong>{company}</strong><span>Sample data</span><time>Monday, 21 December 2026</time></header>
      <div className="page">
        <div className="bar">
          <h1>{all ? 'All buyers' : hindi ? 'आज' : 'Today'}</h1>
          {!blocked && <div className="switch">{['Focus','Split'].map((label,i) =>
            <button key={label} aria-pressed={split === !!i} onClick={() => layout(!!i)}>
              <Icon name={i ? 'split' : 'list'} />{label}</button>)}</div>}
        </div>
        {blocked ? <Notice story={story} reset={() => change('Owner')} /> : <>
          {all && !selected && <button className="back" onClick={() => navigate(false)}>← Today</button>}
          <div className="sync"><Icon name="check" />CSV checked 21 Dec · 9:42 am IST</div>
          <div className={'work ' + (split ? 'split' : 'focus') + (selected ? ' chosen' : '')}>
            <section className="queue">
              <h2>{all ? 'Buyer list' : 'Needs attention'} <em>{rows.length}</em></h2>
              {rows.map(item => {
                const bill = item.bills[0]
                const text = bill.dispute ? 'Review dispute' : bill.promise_due ? 'Review promise' : 'View invoice'
                const label = !hindi ? text : bill.dispute ? 'विवाद जाँचें' : bill.promise_due ? 'बाकी वादा जाँचें' : 'चालान देखें'
                return <div className="pair" key={item.id}>
                  <button className="row" aria-expanded={selected === item} onClick={e => {
                    origin.current = e.currentTarget
                    if (selected === item) close()
                    else select(item)
                  }}>
                    <b>{initials(item.name)}</b>
                    <div className="buyer"><strong>{item.name}</strong>
                      <sub>{bill.bill} · {queue.team.find(m => m.id === item.assignee)?.label}</sub>
                    </div>
                    <div className="reason"><span>{bill.dispute ? 'Missing challan' : bill.promise_due ? 'Promise missed' : item.task.reason}</span>
                      <sub>{bill.dispute ? 'Contact paused' : bill.promise_due ? rupees(bill.shortfall!) + ' short now' : 'Due ' + date(bill.due)}</sub></div>
                    <div className="sum">{rupees(item.amount)}<sub>Still owed</sub></div>
                    <span className="action" lang={hindi ? 'hi' : 'en'}>{label}<Icon name="arrow" /></span>
                  </button>
                  {selected === item && <Invoice item={item} role={role} close={close} />}
                </div>
              })}
              {!all && <button className="more" onClick={() => navigate(true)}>View all {queue.buyers.length} buyers <Icon name="arrow" /></button>}
            </section>
            {split && !selected && <section className="placeholder"><Icon name="file" />Select a buyer to inspect an invoice</section>}
          </div>
        </>}
      </div>
    </main>
  </div>
}

function Invoice({ item, role, close }: { item: Buyer, role: string, close: () => void }) {
  const bill = item.bills[0]
  const promise = bill.id === detail.id
  const [pledge, receipt] = detail.position.history
  const [open, expand] = useState(false)
  return <section className="invoice" aria-label="Selected invoice" ref={node => {
    if (node && !node.contains(document.activeElement)) node.focus()
  }} tabIndex={-1}>
    <div className="top"><Icon name="file" />{bill.bill}<button aria-label="Back to queue" onClick={close}><Icon name="close" /></button></div>
    <h2>{item.name}</h2>
    <sub>Due {date(bill.due)} · {queue.team.find(m => m.id === item.assignee)?.label}</sub>
    <div className="money">
      <div>Still owed<strong>{rupees(promise ? detail.current.principal : bill.principal)}</strong></div>
      {promise && <div>Short on 18 Dec<strong>{rupees(detail.position.missed[pledge.request_id])}</strong></div>}
    </div>
    {promise ? <>
      <div className="meter" aria-hidden="true" />
      <div className="legend"><span>{rupees(receipt.splits![bill.id])} verified</span><span>{rupees(detail.current.original)} invoice</span></div>
      <p>Only {rupees(receipt.splits![bill.id])} of the {rupees(pledge.amount!)} promised was verified and allocated by 18 Dec. The missed amount is part of the balance.</p>
    </> : <p>{bill.dispute ? 'The buyer reported a missing delivery challan. Contact is paused while Neha checks the signed copy.' : 'Check the source and latest receipts before deciding on a follow-up.'}</p>}
    <button className="primary" aria-expanded={open} onClick={() => expand(!open)}>
      {open ? 'Hide details' : promise ? 'Check payment history' : bill.dispute ? 'Check proof status' : 'Check invoice source'} <Icon name="arrow" /></button>
    {open && <div className="facts">
      {promise ? <>18 Dec · {receipt.transaction} · {rupees(receipt.amount!)} verified<br />15 Dec · {rupees(pledge.amount!)} promised for 18 Dec</>
        : bill.dispute ? 'Signed copy pending · Keep contact paused' : 'CSV · Checked 21 Dec at 9:42 am IST'}
      <sub>{role === 'Viewer' ? 'Read only' : role === 'Operator' ? 'Prepare for owner review' : 'Owner review'} · Sample only</sub>
    </div>}
  </section>
}

function Notice({ story, reset }: { story: string, reset: () => void }) {
  const copy: Record<string,string> = {
    'First visit': 'Start with your opening balances',
    'Stale books': 'Refresh your books before reviewing payments',
    Offline: 'Offline. Reconnect to check your books.',
    'Access denied': 'Access denied. Check your business membership.',
    'Load error': 'Could not load Today.',
    Loading: 'Checking your books…',
  }
  return <section className="notice" role="status"><h2>{copy[story]}</h2>
    {['First visit','Stale books'].includes(story) ? <details>
      <summary>{story === 'First visit' ? 'Prepare your first import' : 'How to refresh'}</summary>
      Export one company’s outstanding invoices as a UTF-8 CSV with a single statement date. In the app, open Imports to check the file before confirming.
    </details> : story === 'Load error' && <button className="primary" onClick={reset}>Retry</button>}
  </section>
}

