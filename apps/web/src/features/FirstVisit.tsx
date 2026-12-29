import { useState } from 'react'
import { Link } from 'react-router'
import { ChevronDown, FileSpreadsheet, ListChecks, Upload } from 'lucide-react'
import { ColumnGuide, InvoiceTemplate } from './InvoiceTemplate'
import './first-visit.css'

export function FirstVisit({ viewer, hindi, setupId }: { viewer: boolean, hindi: boolean, setupId?: string }) {
  const storageKey='vg.setup.'+setupId
  const [skipped,setSkipped]=useState(()=>{
    try { return !!setupId && localStorage.getItem(storageKey)==='skipped' } catch { return false }
  })
  function toggle() {
    setSkipped(!skipped)
    try { localStorage.setItem(storageKey,skipped?'open':'skipped') } catch { /* Session only */ }
  }
  return <>
    {setupId && <section className="setup-list">
      <strong>{hindi?'शुरुआती सेटअप':'Workspace setup'}</strong>
      <button onClick={toggle} aria-expanded={!skipped}>{skipped?(hindi?'जारी रखें':'Resume setup'):(hindi?'अभी छोड़ें':'Skip for now')}</button>
      {!skipped && <ul>
        <li>✓ {hindi?'व्यवसाय बनाया गया':'Business created'}</li>
        <li><Link to="/imports">{hindi?'पहली फ़ाइल आयात करें':'Import your first invoice file'}</Link></li>
      </ul>}
    </section>}
    {(!setupId || !skipped) && <div className="first-visit">
      <div className="scene" aria-hidden="true" />
      <div className="welcome" lang={hindi ? 'hi' : 'en'}>
        <div className="guide-label"><span />{hindi ? 'अभी कोई बिल नहीं है' : 'No invoices yet'}</div>
        <h2>{hindi ? 'बकाया बिलों का हिसाब रखें' : 'Track unpaid invoices'}</h2>
        {viewer ? <p>{hindi ? 'आप सिर्फ़ देख सकते हैं। मालिक या अकाउंट्स ऑपरेटर के बिल आयात करने के बाद वे यहाँ दिखेंगे।'
          : 'You have read-only access. An owner or accounts operator can import invoices. You’ll see them here once confirmed.'}</p>
          : <p>{hindi ? 'अपने बिल आयात करें और देखें कि किससे कितना पैसा लेना है और पहले किससे बात करनी है।'
            : 'Import your outstanding bills to see who owes you money, what’s overdue and who to follow up with first.'}</p>}
        <div className="first-actions">
          {!viewer && <Link className="primary" to="/imports"><Upload size={16} />{hindi ? 'बिल आयात करें' : 'Import invoices'}</Link>}
        </div>
      </div>
    </div>}
    {skipped && <p>{hindi?'अभी कोई बिल नहीं है':'No invoices yet'}</p>}
    {!viewer && !skipped && <div className="prepare">
      <h2>Prepare your file</h2>
      <div className="resources">
        <div><span className="resource-icon"><FileSpreadsheet size={21} /></span>
          <div><h3>Invoice template</h3><p>Start with a blank CSV for one company and one books date.</p>
          <InvoiceTemplate /></div>
        </div>
        <div><span className="resource-icon"><ListChecks size={21} /></span>
          <div><h3>Using your own CSV?</h3><p>Match your column names and check the total before you confirm.</p>
          <details><summary>Required columns <ChevronDown size={15} /></summary>
            <ColumnGuide />
          </details></div>
        </div>
      </div>
    </div>}
  </>
}
