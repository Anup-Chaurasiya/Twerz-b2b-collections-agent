import { useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { components } from '../case-schema'
import type { components as App } from '../schema'
import { checked, date, rupees } from './amounts'
import './case-review.css'

type S = components['schemas']
type Props = { item: App['schemas']['BuyerView'], data: App['schemas']['Queue'], csrf: string, hindi: boolean }
type Command = S['Decision'] | S['Resolution']
type Choice = S['Action'] | 'accept' | 'dismiss'
const url = '/api/v1/today/decisions'
const labels: Record<S['Action'], [string, string]> = {
  verify_transfer: ['Verify transfer', 'बैंक में भुगतान जाँचें'],
  retrieve_proof: ['Find proof', 'दस्तावेज़ खोजें'],
  resolve_mismatch: ['Resolve mismatch', 'अंतर सुलझाएँ'],
  review_draft: ['Review draft', 'मसौदा जाँचें'],
  refresh: ['Refresh records', 'रिकॉर्ड अपडेट करें'],
  wait: ['Wait', 'प्रतीक्षा करें'],
  ask_person: ['Ask a colleague', 'सहकर्मी से पूछें'],
}
const actions = Object.keys(labels) as S['Action'][]
const reasons: Record<string, string> = {
  'The import differs or the invoice is missing.': 'फ़ाइल में अंतर है या बिल नहीं मिला।',
  'Refresh the books before reviewing this balance.': 'बकाया जाँचने से पहले बही अपडेट करें।',
  'Ask the owner to review the hold.': 'रोक की जाँच के लिए मालिक से पूछें।',
  'Find the missing signed challan.': 'हस्ताक्षर वाला चालान नहीं मिला। उसे खोजें।',
  'Find the missing invoice copy.': 'बिल की कॉपी नहीं मिली। उसे खोजें।',
  'Check the invoice against the purchase order.': 'खरीद आदेश से बिल मिलाएँ।',
  'An unresolved dispute needs review.': 'विवाद अभी सुलझा नहीं है। जाँच करें।',
  'Check the reported transfer against the bank.': 'भुगतान के दावे को बैंक रिकॉर्ड से मिलाएँ।',
  'Review the remaining shortfall with accounts.': 'लेखा टीम से वादे की बाकी रकम जाँचें।',
  'Today has paused follow-up on this invoice.': 'इस बिल पर अभी संपर्क रुका हुआ है।',
  'The invoice is due. Review a draft internally.': 'भुगतान देय है। भेजे बिना मसौदा जाँचें।',
  'Check the case with the owner.': 'मालिक के साथ मामला जाँचें।',
}

export function CaseReview({ item, data, csrf, hindi }: Props) {
  const tr = (en: string, hi: string) => hindi ? hi : en
  const query = useQuery({
    queryKey: ['case-review', data.business, csrf, data.day, data.revision, data.buyers.slice(0, 3).map(b => b.version)],
    retry: false, gcTime: 0, staleTime: 10000, refetchInterval: 60000,
    queryFn: async ({ signal }) => {
      const response = await fetch(url, { cache: 'no-store', signal })
      if (!response.ok) throw Error()
      const board: S['Board'] = await response.json()
      if (board.business !== data.business || !Array.isArray(board.cases) || !Array.isArray(board.records)) throw Error()
      return board
    },
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [stale, setStale] = useState(false)
  const pending = useRef<Command | null>(null)
  const saving = useRef(false)
  const refresh = <button onClick={() => location.reload()}>{tr('Refresh Today', 'आज की सूची अपडेट करें')}</button>
  if (query.isError || stale) return <div role="alert" className="case-review">
    {tr('Refresh before recording a decision.', 'निर्णय से पहले सूची अपडेट करें।')} {refresh}
  </div>
  if (!query.data) return <small role="status">{tr('Checking suggestions…', 'सुझाव जाँच रहे हैं…')}</small>
  const suggestion = query.data.cases.find(s => s.key.buyer === item.id)
  if (suggestion && (suggestion.key.version !== item.version || suggestion.key.invoice !== item.task.invoice ||
      suggestion.key.business !== data.business)) return <div className="case-review">{refresh}</div>
  const records = query.data.records.filter(r => r.key.buyer === item.id && r.key.business === data.business)
  const current = records.some(r => r.key.version === item.version && r.key.invoice === item.task.invoice)
  if (!suggestion && !records.length) return null

  async function save(command: Command) {
    if (saving.current || stale) return
    if (!navigator.onLine) return setError(tr('Offline. Nothing queued.', 'ऑफ़लाइन हैं। कुछ सहेजा नहीं गया।'))
    saving.current = true
    pending.current = command
    setBusy(true)
    setError('')
    try {
      const response = await fetch(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(command),
      })
      if ([401, 403, 404, 409].includes(response.status)) return setStale(true)
      if (!response.ok || await response.json() !== command.request_id) throw Error()
      pending.current = null
      await query.refetch()
    } catch {
      setError(tr('Could not confirm the save.', 'सहेजने की पुष्टि नहीं हुई।'))
    } finally {
      saving.current = false
      setBusy(false)
    }
  }

  const name = (action: S['Action']) => labels[action][hindi ? 1 : 0]
  return <section className="case-review" aria-label={tr('Decision review', 'निर्णय की समीक्षा')}>
    <fieldset disabled={busy || !!pending.current}>
      {suggestion && !current && <Suggestion suggestion={suggestion} hindi={hindi} save={save} />}
      {records.map(r => {
        const bill = item.bills.find(b => b.id === r.key.invoice)
        if (!bill) return null
        const outcome = r.outcome === 'resolved' ? tr('Resolved', 'हल हुआ')
          : r.outcome === 'unresolved' ? tr('Unresolved', 'अनसुलझा') : tr('Superseded', 'स्थिति बदली')
        return <div key={r.request_id} className="case-record">
          <strong>{bill.bill} · {r.decision === 'accept' ? tr('Accepted', 'स्वीकार किया')
            : r.decision === 'correct' ? tr('Changed', 'बदला') : tr('Dismissed', 'हटाया')}</strong>
          <small>{name(r.correction ?? r.suggested)} · {checked(r.at)} · {(r.elapsed_ms / 1000).toFixed(1)} {tr('sec', 'सेकंड')}</small>
          {r.outcome ? <span>{outcome}</span> : <form onSubmit={event => {
            event.preventDefault()
            const outcome = new FormData(event.currentTarget).get('outcome') as S['Resolution']['outcome']
            void save({ request_id: crypto.randomUUID(), key: { ...r.key, version: item.version }, parent: r.request_id, outcome })
          }}>
            <label>{tr('Later outcome', 'बाद का परिणाम')}
              <select name="outcome" required defaultValue="">
                <option value="" disabled>{tr('Choose after checking', 'जाँच के बाद चुनें')}</option>
                <option value="resolved">{tr('Resolved', 'हल हुआ')}</option>
                <option value="unresolved">{tr('Unresolved', 'अनसुलझा')}</option>
                <option value="superseded">{tr('Superseded', 'स्थिति बदली')}</option>
              </select>
            </label>
            <button>{tr('Record outcome', 'परिणाम सहेजें')}</button>
          </form>}
        </div>
      })}
    </fieldset>
    {busy && <small role="status">{tr('Saving…', 'सहेज रहे हैं…')}</small>}
    {error && <div role="alert">{error} {pending.current && <button onClick={() => {
      if (pending.current) void save(pending.current)
    }}>{tr('Retry', 'फिर कोशिश करें')}</button>}</div>}
  </section>
}

function Suggestion({ suggestion: s, hindi, save }: { suggestion: S['Snapshot'], hindi: boolean, save: (c: Command) => Promise<void> }) {
  const [start] = useState(() => performance.now())
  const tr = (en: string, hi: string) => hindi ? hi : en
  const f = s.trusted
  return <>
    <strong>{labels[s.action][hindi ? 1 : 0]}</strong>
    <small>{hindi ? reasons[s.reason] ?? s.reason : s.reason}</small>
    <small>{f.invoice_number} · {tr('Invoice balance', 'बिल का बकाया')} {rupees(f.outstanding_paise)}</small>
    {f.cutoff_shortfall_paise !== null && f.promise_due && <small>
      {tr('Short on', 'कमी')} {date(f.promise_due)} · {rupees(f.cutoff_shortfall_paise)}
      {' · '}{tr('Short now', 'अब कमी')} {rupees(f.current_shortfall_paise!)}</small>}
    {s.evidence.map(ref => <small key={ref.source.id}>
      {ref.page ? tr('Document page', 'दस्तावेज़ पृष्ठ') + ' ' + ref.page
        : tr('Reply characters', 'जवाब के अक्षर') + ' 1–' + ref.span?.[1]}
      {' · '}{ref.source.id.slice(0, 8)} · v{ref.source.version}</small>)}
    <form onSubmit={event => {
      event.preventDefault()
      const choice = new FormData(event.currentTarget).get('choice') as Choice
      const correct = choice !== 'accept' && choice !== 'dismiss'
      void save({ key: s.key, request_id: crypto.randomUUID(), elapsed_ms: Math.round(performance.now() - start),
        decision: correct ? 'correct' : choice, correction: correct ? choice : null })
    }}>
      <label>{tr('Your decision', 'आपका निर्णय')}
        <select name="choice" required defaultValue="">
          <option value="" disabled>{tr('Choose an action', 'कार्रवाई चुनें')}</option>
          <option value="accept">{tr('Accept suggestion', 'सुझाव स्वीकार करें')}</option>
          <optgroup label={tr('Change to', 'बदलें')}>
            {actions.filter(a => a !== s.action).map(a => <option key={a} value={a}>{labels[a][hindi ? 1 : 0]}</option>)}
          </optgroup>
          <option value="dismiss">{tr('Dismiss', 'हटाएँ')}</option>
        </select>
      </label>
      <button>{tr('Record decision', 'निर्णय सहेजें')}</button>
    </form>
    <small>{tr('Internal record only. No message or payment is sent.', 'सिर्फ आंतरिक रिकॉर्ड। कोई संदेश या भुगतान नहीं भेजा जाएगा।')}</small>
  </>
}
