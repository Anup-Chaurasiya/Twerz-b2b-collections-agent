import { useState, type FormEvent } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChangeError, day, platformRead, platformWrite, previewPeriod, type Expiry } from './platformApi'
import { SessionExpired } from './session'
import type { components } from '../schema'
import './requests.css'
import { PlanForm } from './PlanForm'

type Item = components['schemas']['QueueItem']
type Answer = components['schemas']['Answer']
type OwnerRequest = components['schemas']['OwnerRequest']
type Props = { csrf:string, bid?:string, business?:string, refreshSession?:()=>void }
const date = (iso:string) => new Date(iso).toLocaleString('en-IN',{
  dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata',
})+' IST'

function RequestForm({csrf,bid,item,saved,refreshSession}:Props & {item?:Item,saved:()=>void}) {
  const [review,setReview] = useState<Expiry>()
  const [custom,setCustom] = useState(false)
  const [key,setKey] = useState(()=>crypto.randomUUID())
  const [category,setCategory] = useState<OwnerRequest['category']>('support')
  const [decision,setDecision] = useState<Answer['decision']>(item?.category==='support'?'resolved':item?.plan?'declined':'approved')
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  async function send(event:FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const message = String(data.get('message')).trim()
    if (!message) return setError('Enter a message.')
    const body:Answer | OwnerRequest = item ? {
      ticket:item.ticket,bid:item.bid,version:item.version,request_id:key,decision,reply:message,
      ...(decision==='approved'?{
        ...(custom?{end_date:String(data.get('until'))}:{months:Number(data.get('months')) as Answer['months']}),
        reviewed_day:review?.last_active_day,
      }:{}),
    } : {bid:bid!,category,ticket:key,message}
    setBusy(true)
    setError('')
    try {
      if ('decision' in body) {
        if (body.decision==='approved' && !review) {
          setReview(await previewPeriod(csrf,{bid:body.bid,version:body.version,action:'activate',months:body.months,end_date:body.end_date}))
          return
        }
        await platformWrite('requests',csrf,body)
        saved()
        return
      }
      const response = await fetch('/api/v1/requests',{
        method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body),
      })
      if (response.status===401) throw new SessionExpired()
      if (response.ok) saved()
      else if (response.status>=500) setError('Couldn’t confirm submission. Refresh requests or retry the same message.')
      else setError(response.status===409 ?
        'Check your requests. Only one renewal can be pending.' : 'Couldn’t save. Check your permissions and refresh.')
    } catch (error) {
      if (error instanceof SessionExpired) refreshSession?.()
      else setError(error instanceof ChangeError ? error.message : 'Connection interrupted. Retry the same message or refresh to check its status.')
    }
    finally { setBusy(false) }
  }

  return <form onSubmit={send} onChange={()=>{setKey(crypto.randomUUID());setReview(undefined);setError('')}}>
    <fieldset disabled={busy}>
      {!item && <label>Request type<select value={category} onChange={e=>setCategory(e.target.value as OwnerRequest['category'])}>
        <option value="renewal">Request an unpaid access exception</option><option value="support">Get support</option>
      </select></label>}
      {item?.category==='renewal' && <>
        <label>Decision<select value={decision} onChange={e=>{setDecision(e.target.value as Answer['decision']);setCustom(false)}}>
          {!item.plan && <option value="approved">Approve unpaid exception</option>}<option value="declined">Decline renewal</option>
        </select></label>
        {decision==='approved' && <label>Extend access by<select name="months" onChange={e=>setCustom(e.target.value==='custom')}>
          {[1,3,6,12].map(n=><option key={n} value={n}>{n} month{n>1?'s':''}</option>)}
          <option value="custom">Custom end date</option>
        </select></label>}
        {decision==='approved' && custom && <label>Last active day (IST)<input type="date" name="until" required max="9998-12-31"/></label>}
      </>}
      <label>{item?'Reply to owner':'Message'}<textarea name="message" maxLength={1000} required rows={3}
        placeholder={item?'Explain the outcome':category==='support'?'What do you need help with?':'Explain the exception and dates.'}/></label>
      <small>Leave out passwords, financial records and customer details.</small>
      {review && <b>Last active day · {day(review.last_active_day)} IST</b>}
      <button disabled={busy}>{busy?'Saving…':!item?'Submit request':decision==='resolved'?'Reply and resolve':
        decision==='approved'?review?'Approve and renew':'Review renewal':'Decline and reply'}</button>
      {error && <p role="alert">{error}</p>}
    </fieldset>
  </form>
}

export function Requests({csrf,bid,business,refreshSession}:Props) {
  const client = useQueryClient()
  const [state,setState] = useState(business?'renewal':'all')
  const [offset,setOffset] = useState(0)
  const [revision,setRevision] = useState(0)
  const [notice,setNotice] = useState('')
  const query = useQuery<Item[]>({
    queryKey:['requests',bid,business,state,offset],
    queryFn:async ({signal})=>{
      if (!bid) return platformRead<Item[]>('requests?'+new URLSearchParams({
        offset:String(offset),state,...(business?{business}:{}),
      }),signal)
      const path = '/api/v1/requests?bid='+bid+'&'
      const result = await fetch(path+'offset='+offset,{signal,cache:'no-store'})
      if (result.status===401) throw new SessionExpired()
      if (!result.ok) throw new Error()
      return result.json()
    },retry:false,gcTime:0,refetchOnWindowFocus:false,
  })
  function saved() {
    if (!bid) void client.invalidateQueries({queryKey:['platform']})
    setRevision(n=>n+1)
    setNotice(bid?'Request submitted for review.':'Decision saved.')
    if (offset) setOffset(0)
    else void query.refetch()
  }
  return <section className="requests" id="requests" tabIndex={-1}>
    {bid ? <h2>Renewal and support</h2> : <label>Show requests<select value={state}
      onChange={e=>{setState(e.target.value);setOffset(0);setNotice('')}}>
      <option value="all">All requests</option><option value="open">Open requests</option>
      <option value="renewal">Open renewals</option><option value="support">Open support</option>
      <option value="closed">Closed requests</option>
    </select></label>}
    {bid && <>
      <PlanForm key={'plan'+revision} csrf={csrf} bid={bid} saved={saved} refreshSession={refreshSession}/>
      <p>For help, a refund or account closure, choose Get support. Check replies here. Before leaving, download case files from Results if enabled, or ask for an assisted export.</p>
      <RequestForm key={revision} bid={bid} csrf={csrf} saved={saved} refreshSession={refreshSession}/>
    </>}
    {notice && <p role="status">{notice}</p>}
    <h3>{bid?'Your requests':'Review queue'}</h3>
    {query.isFetching ? <p role="status">Checking requests…</p> : query.isError ?
      <p role="alert">Couldn’t load requests. Check your access and retry.</p> : <>
        {!query.data?.length && <p>No requests on this page.</p>}
        {query.data?.map(item=><article key={item.bid+item.ticket}>
          {!bid && <><strong>{item.name}</strong><small>{item.bid} · {item.until_at?'Access ends '+date(item.until_at):'Awaiting activation'}</small></>}
          <b>{item.plan?'Paid renewal':item.category==='renewal'?'Access exception':'Support'} · {item.decision || 'pending'}</b>
          <small>{date(item.opened)}</small>
          <p>{item.message}</p>
          {item.plan && <PlanForm key={item.plan.plan_version} item={item} staff={!bid} bid={item.bid} csrf={csrf} saved={saved} refreshSession={refreshSession}/>}
          {item.answered && <><small>Administrator · {date(item.answered)}</small><p>{item.reply}</p></>}
          {!bid && !item.decision && <RequestForm item={item} csrf={csrf} saved={saved} refreshSession={refreshSession}/>}
        </article>)}
      </>}
    {offset>0 && <button onClick={()=>setOffset(offset-30)}>Previous requests</button>}
    {query.data?.length===30 && <button onClick={()=>setOffset(offset+30)}>Next requests</button>}
    <button disabled={query.isFetching} onClick={()=>{
      setNotice('')
      void query.refetch()
      if (bid) refreshSession?.()
    }}>Refresh requests</button>
  </section>
}
