import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { ChevronDown, CirclePlay, FileSpreadsheet, ListChecks, Upload } from 'lucide-react'
import { ColumnGuide, InvoiceTemplate } from './InvoiceTemplate'
import { Amount, Day } from './Frame'
import './first-visit.css'

// Standalone illustration from the reference CSV. No upload, query or mutation.
const sample = [
  { bill: 'DEMO-240', open: '24000000' },
  { bill: 'DEMO-080', open: '8000000' },
  { bill: 'DEMO-030', open: '3000000' },
]
const total = sample.reduce((sum, row) => sum + BigInt(row.open), 0n).toString()

function Sample({ close }: { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [step, setStep] = useState(0)
  const review = step === 1
  useEffect(() => { dialog.current?.showModal() }, [])
  return <dialog className="sample" ref={dialog} aria-labelledby="sample-title" onClose={close}>
      <div className="guide-label">Sample only · {step + 1} of 3</div>
      <div aria-live="polite">
        {step === 2 ? <>
          <h2 id="sample-title">Review a missed promise</h2>
          <p>On DEMO-080 the buyer promised ₹50,000. Only ₹30,000 was verified by the promised date.</p>
          <div className="sample-line">Opening balance<Amount value="8000000" /></div>
          <div className="sample-line">Verified payment<Amount value="3000000" /></div>
          <div className="sample-line sample-total">Still owed<Amount value="5000000" /></div>
          <p>₹20,000 of the promise was missed. Check for later bank credits before following up.</p>
        </> : <>
        <h2 id="sample-title">{review ? 'Verify the opening balance' : 'Preview three invoices'}</h2>
        <p>{review ? 'Compare the outstanding total with your books before confirming an import.'
          : 'Match each bill number to its outstanding amount on the books date.'}</p>
        <div className="sample-line">DEMO <Day value="2026-12-14" /></div>
        {sample.map(row => <div className="sample-line" key={row.bill}>{row.bill}<Amount value={row.open} /></div>)}
        {review && <div className="sample-line sample-total">Opening balance<Amount value={total} /></div>}
        </>}
      </div>
      <p>These fictional invoices stay out of your books.</p>
      <button onClick={() => setStep((step + 1) % 3)}>{['Check total', 'See a follow-up', 'Back to preview'][step]}</button>
      <button onClick={() => dialog.current?.close()}>Close sample</button>
  </dialog>
}

export function FirstVisit({ viewer, hindi }: { viewer: boolean, hindi: boolean }) {
  const [open, setOpen] = useState(false)
  return <>
    <div className="first-visit">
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
          <button className="sample-link" aria-haspopup="dialog" onClick={() => setOpen(true)}><CirclePlay size={17} />{hindi ? 'नमूना देखें' : 'View sample'}</button>
        </div>
      </div>
    </div>
    {open && <Sample close={() => setOpen(false)} />}
    {!viewer && <div className="prepare">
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
