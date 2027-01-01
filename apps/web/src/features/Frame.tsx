import { RefreshCw, ArrowUpRight, Building2, ChartNoAxesCombined, ChevronDown, CircleUserRound, Ellipsis, FileUp, Users, Files, Landmark, LayoutDashboard, Search, X } from 'lucide-react'
import { useEffect, useState, useRef, type ReactNode } from 'react'
import { Link, useLocation, useNavigationType } from 'react-router'
import type { components } from '../schema'
import { date, rupees } from './amounts'
import logo from '../twerz.png'

const paths = {
  Today: LayoutDashboard, Buyers: Users, Invoices: Files, Imports: FileUp, Bank: Landmark, Results: ChartNoAxesCombined,
  TallyPrime: RefreshCw, Account: CircleUserRound, More: Ellipsis,
}

export function Icon({ name }: { name: keyof typeof paths }) {
  const Symbol = paths[name]
  return <Symbol aria-hidden="true" size={19} strokeWidth={1.8} />
}

export function Brand() {
  return <div className="brand"><img src={logo} width="38" height="38" alt="" />Twerz</div>
}

export function Amount({ value }: { value: string }) {
  return <span className="money">{rupees(value)}</span>
}

export function Day({ value }: { value: string }) {
  return <time dateTime={value}>{date(value)}</time>
}

export function LoadingState({ children }: { children: ReactNode }) {
  return <p className="loading" role="status">{children}</p>
}

export function Recovery({ title }: { title: string }) {
  return <main className="access recovery">
    <h1>{title}</h1>
    <p role="alert">Check the link or your access to this business.</p>
    <Link className="action" to="/today">Return to Today</Link>
  </main>
}

type Business = components['schemas']['Business']
type Origin = { href: string, top: number, buyer?: string }

export function Frame({ business, children }: { business: Business, children: ReactNode }) {
  const { pathname, key, hash } = useLocation()
  const action = useNavigationType()
  const dialog = useRef<HTMLDialogElement>(null)
  const finder = useRef<HTMLDialogElement>(null)
  const [term, setTerm] = useState('')
  const content = useRef<HTMLDivElement>(null)
  const origins = useRef(new Map<string, Origin>())
  const reports = business.role === 'owner' && business.results_enabled
  const daily = business.daily_xml && business.role === 'owner' && !['expired','pending'].includes(business.access_status)
  const active = pathname.startsWith('/imports') ? '/invoices' : '/' + pathname.split('/')[1]

  const pages = [
    ['Today', '/today', 'Priority reviews and tasks'],
    ['Buyers', '/buyers', 'Buyer history and call notes'],
    ['Invoices', '/invoices', 'Find a bill or review sources'],
    ['Imports', '/imports', 'Invoices and import history'],
    ...(business.role !== 'viewer' ? [['Bank', '/bank', 'Reconcile payments']] : []),
    ...(reports ? [['Results', '/results', 'Reports and exports']] : []),
    ...(daily ? [['TallyPrime', '/imports#daily-sync', 'Daily sync']] : []),
    ...(business.role === 'owner' && business.access_status !== 'existing'
      ? [['Renewal and support', '/account#requests', 'Subscription, refunds and cancellation']] : []),
    ['Account', '/account', 'Team and business settings'],
  ].filter(([name, , info]) => (name + ' ' + info).toLowerCase().includes(term.trim().toLowerCase()))

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k' && !document.querySelector('dialog[open]')) {
        event.preventDefault()
        finder.current?.showModal()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])

  // Wait for the origin row to load, but never steal focus after another interaction.
  useEffect(() => {
    if (dialog.current?.open) dialog.current.close()
    if (finder.current?.open) finder.current.close()
    const root = content.current!
    const sync = hash === '#daily-sync' && root.querySelector<HTMLDetailsElement>('#daily-sync')
    if (sync) {
      sync.open = true
      sync.querySelector('summary')?.focus({ preventScroll: true })
      sync.scrollIntoView({ block: 'start' })
      return
    }
    const requests = hash === '#requests' && root.querySelector<HTMLElement>('#requests')
    if (requests) {
      requests.focus({ preventScroll: true })
      requests.scrollIntoView({ block: 'start' })
      return
    }
    const origin = action === 'POP' && origins.current.get(key)
    if (!origin) {
      root.focus({ preventScroll: true })
      window.scrollTo(0, 0)
      return
    }
    const observer = new MutationObserver(restore)
    function stop() {
      observer.disconnect()
      document.removeEventListener('focusin', stop)
    }
    function restore() {
      if (!origin) return
      const target = Array.from(root.querySelectorAll('a')).find(a =>
        a.href === origin.href && (!origin.buyer || a.closest('article')?.dataset.buyer === origin.buyer))
      if (!target) return
      stop()
      const details = target.closest('details')
      if (details) details.open = true
      window.scrollTo(0, origin.top)
      target.focus({ preventScroll: true })
      target.scrollIntoView({ block: 'nearest' })
    }
    root.focus({ preventScroll: true })
    observer.observe(root, { childList: true, subtree: true })
    document.addEventListener('focusin', stop)
    restore()
    return stop
  }, [action, key, hash])

  function link(name: keyof typeof paths, to: string) {
    return <Link to={to} aria-current={active === to ? 'page' : undefined}
      onClick={() => { if (dialog.current?.open) dialog.current.close() }}><Icon name={name} />{name}</Link>
  }
  const extras = <>
    {daily && link('TallyPrime', '/imports#daily-sync')}
    {reports && link('Results', '/results')}
    {link('Account', '/account')}
  </>
  return <div className="frame">
    <aside className="rail">
      <Brand />
      <div className="rail-label">Workspace</div>
      <nav aria-label="Workspace">
        {link('Today', '/today')}
        {link('Buyers', '/buyers')}
        {link('Invoices', '/invoices')}
        {business.role !== 'viewer' && link('Bank', '/bank')}
        <div className="secondary-links">
          {reports && link('Results', '/results')}
          <div className="rail-label">Manage</div>
          {link('Account', '/account')}
        </div>
        <button className="more" aria-haspopup="dialog" aria-current={active === '/results' || active === '/account' ? 'page' : undefined}
          onClick={() => dialog.current?.showModal()}><Icon name="More" />More</button>
      </nav>
    </aside>
    <div className="workspace">
      <header className="business">
        <button className="find-page" aria-label="Find a page" onClick={() => finder.current?.showModal()}>
          <Search size={17} /><span>Jump to a page</span><kbd>Ctrl K</kbd>
        </button>
        <Link to="/account" className="company"><img src={logo} alt="" width="30" height="30" /><Building2 size={17} /><span>{business.name}</span><ChevronDown size={14} /></Link>
        <button className="profile" aria-label="Account menu" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}>
          <span aria-hidden="true">{business.name.trim().split(/\s+/).slice(0, 2).map(word => word[0]).join('')}</span>
          <em>{business.role}</em><ChevronDown size={15} />
        </button>
      </header>
      <div className="surface" tabIndex={-1} ref={content} onClickCapture={event => {
        const a = (event.target as Element).closest('a')
        if (a) origins.current.set(key, { href: a.href, top: window.scrollY, buyer: a.closest('article')?.dataset.buyer })
      }}>{children}</div>
    </div>
    <dialog ref={finder} className="finder" aria-label="Find a page" onClose={() => setTerm('')}>
      <div><Search size={18} />
        <input autoFocus type="search" aria-label="Search pages" placeholder="Search pages" value={term} onChange={e => setTerm(e.target.value)} />
        <button aria-label="Close search" onClick={() => finder.current?.close()}><X size={18} /></button>
      </div>
      {pages.map(([name, url, info]) => <Link key={url} to={url} onClick={() => finder.current?.close()}>
        <span>{name}<small>{info}</small></span><ArrowUpRight size={16} />
      </Link>)}
      {!pages.length && <p role="status">No matching pages.</p>}
    </dialog>
    <dialog ref={dialog} aria-labelledby="more-title">
      <h2 id="more-title">More</h2>
      {extras}
      <button onClick={() => dialog.current?.close()}>Close</button>
    </dialog>
  </div>
}
