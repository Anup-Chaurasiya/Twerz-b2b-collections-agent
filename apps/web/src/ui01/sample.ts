import type { components } from '../schema'
type S = components['schemas']
const day = '2026-12-21'
const checked = day + 'T04:12:00Z'
export const company = 'Arora Precision Works'
const team = ['Aditi Shah', 'Rohan Mehta', 'Neha Joshi'].map((label, i) => ({ id: 'staff' + i, label }))

function buyer(name: string, id: string, amount: string, due: string, i: number): S['BuyerView'] {
  const dispute = id === '030'
  const promise = id === '080'
  const task = dispute ? { priority: 1, action: 'dispute', reason: 'Disputed invoice' }
    : promise ? { priority: 4, action: 'promise', reason: 'Promise due date passed · check shortfall' }
    : { priority: 5, action: 'review', reason: (21 - Number(due)) + ' days overdue' }
  return {
    id: 'buyer' + id, name, company, amount, version: '1', assignee: team[i].id,
    snoozed: false, history: [], task: { ...task, invoice: id },
    bills: [{ id, bill: 'DEMO-' + id, principal: amount, due: '2026-12-' + due, as_of: day, checked,
      conflict: false, dispute, claim: false,
      ...(promise && { promise_due: '2026-12-18', shortfall: '2000000' }) }],
  }
}

export const queue: S['Queue'] = {
  revision: 1, business: 'demo', language: 'English', day, team, unmatched: [],
  buyers: [
    buyer('Kaveri Auto Parts', '030', '3000000', '07', 2),
    buyer('Mehta Engineering', '080', '5000000', '05', 1),
    buyer('Sahyadri Industrial Components & Fasteners Pvt Ltd', '240', '14000000', '02', 0),
    buyer('Triveni Castings', '116', '6245000', '08', 2),
    buyer('Prakash Hydraulics', '151', '1875025', '12', 1),
    buyer('Lotus Machine Tools', '184', '9300000', '17', 0),
  ],
}
const current = { buyer: queue.buyers[1].name, bill: 'DEMO-080', issued: '2026-11-05',
  due: '2026-12-05', original: '8000000', principal: '5000000' }
const base = { invoice: '080', actor: team[1].id, opt_out_correction: false, inbound: false,
  suppressed: false, day: '2026-12-18', attribution: {}, balances: {}, excess: '0' }
export const detail: S['Detail'] = {
  id: '080', company, current, business_date: day, as_of: day, last_checked: checked,
  version: 3, opening_version: 1, issues: [], related_issues: [], issue_hold: false, members: {},
  history: [{ batch: 'sample', as_of: day, checked, status: 'unchanged', reported: current, decision: null }],
  position: {
    correctable: [], bank_hold: false, held: false, blockers: [], open_items: [], remaining: {},
    choices: {}, shortfall: '2000000', due: base.day, missed: { commitment: '2000000' },
    history: [
      { ...base, version: 1, action: 'promise', request_id: 'commitment', amount: '5000000',
        evidence: 'Buyer confirmed by phone', at: '2026-12-15T05:30:00Z', account: '', transaction: '' },
      { ...base, actor: team[0].id, version: 2, action: 'receipt', request_id: 'credit', amount: '3000000',
        evidence: 'Verified bank credit', at: '2026-12-18T07:10:00Z', account: 'Demo bank',
        transaction: 'DEMO-R2', splits: { '080': '3000000' } },
    ],
  },
}
