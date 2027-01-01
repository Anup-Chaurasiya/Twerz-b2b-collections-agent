"""Append full rescans and fence owner reviews to the newest device observation."""

from alembic import op

revision = "0031"
down_revision = "0030"

OLD = "daily_receive(text,uuid,text,text,date,bigint,jsonb,text,timestamptz)"
NEW = [
    "daily_configure(uuid,uuid,uuid,text,text,text,timestamptz)",
    "daily_sync(text,uuid,text,jsonb,text,timestamptz)",
    "daily_rescan(uuid,uuid,uuid,timestamptz)",
    "tally_holds(uuid,date)",
]


def upgrade() -> None:
    op.execute(f"revoke execute on function {OLD} from twerz_runtime")
    op.execute("""
    alter table daily_devices add column contact timestamptz, add column rescan uuid,
      add column problem text, add column stopped bigint;
    grant select(contact,rescan,problem,stopped) on daily_devices to twerz_runtime;
    alter table daily_reports drop constraint daily_reports_payload_check,
      drop constraint daily_reports_pkey,
      add column seq bigserial, add column scan uuid, add column observed timestamptz,
      add column books_from date, add column cancellations jsonb not null default '{}',
      add primary key(bid,seq), add unique(bid,fingerprint);
    alter table daily_reports add constraint daily_reports_payload_check check(
      jsonb_typeof(payload)='array' and jsonb_array_length(payload)<=1000
      and (jsonb_array_length(payload)>0 or cancellations<>'{}'::jsonb));
    create unique index daily_once on daily_reports(bid,generation,day) where scan is null;
    create unique index daily_requested on daily_reports(bid,scan) where scan is not null;
    grant usage on sequence daily_reports_seq_seq to twerz_schema;
    create function daily_fence() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if exists(select from daily_reports where bid=new.bid and (day,seq)>(new.day,new.seq))
        or exists(select from daily_devices where bid=new.bid and (rescan is not null or problem is not null))
        then return null; end if;
      return new;
    end $$;
    alter function daily_fence() owner to twerz_schema;
    revoke all on function daily_fence() from public;
    create trigger daily_latest before update of reviewed on daily_reports for each row execute function daily_fence();
    create function daily_change() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if new.generation<>old.generation then
        new.contact=null; new.rescan=null; new.problem=null;
        new.stopped=case when new.revoked then (select max(version) from import_actions
          where bid=new.bid and action='commit') else null end;
      end if;
      if new.generation<>old.generation or new.rescan is distinct from old.rescan
        or new.problem is distinct from old.problem or new.received is distinct from old.received
        or (old.expires is not null and new.expires is null) then
        update work_queue set generation=gen_random_uuid(),today_version=gen_random_uuid(),
          dirty_since=coalesce(dirty_since,clock_timestamp()),due_at=least(due_at,clock_timestamp())
          where bid=new.bid;
        if not found then raise exception 'Missing queue'; end if;
      end if;
      return new;
    end $$;
    alter function daily_change() owner to twerz_schema;
    revoke all on function daily_change() from public;
    create trigger daily_changed before update on daily_devices for each row execute function daily_change();

    create function daily_configure(b uuid,g uuid,req uuid,src text,label text,proof text,t timestamptz)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      if current_role_for(b) is distinct from 'owner' then return false; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||b::text,0));
      -- Correct a mistyped enrolment only before any source history exists.
      if proof is not null and can_process(b) and not exists(select from daily_reports where bid=b)
         and not exists(select from daily_operations where bid=b and id=req) then
        update daily_devices set guid=src,company=label where bid=b and generation=g and revoked;
      end if;
      return daily_control(b,g,req,src,label,proof,t);
    end $$;

    create function daily_rescan(b uuid,g uuid,req uuid,t timestamptz) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid:=books_actor();
    begin
      if current_role_for(b) is distinct from 'owner' or who is null or not can_process(b) then return false; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||b::text,0));
      if exists(select from daily_operations where bid=b and id=req) then
        return exists(select from daily_devices d join daily_operations o using(bid)
          where bid=b and generation=g and rescan=req and o.id=req and o.actor=who);
      end if;
      update daily_devices set rescan=req where bid=b and generation=g and not revoked
        and expires is null and rescan is null;
      if not found then return false; end if;
      insert into daily_operations values(b,req,who);
      insert into audit_events(bid,actor,event,version,reason,occurred_at)
        select b,who,'daily_rescan',version,'Full read-only scan',t from memberships where bid=b and uid=who;
      return true;
    end $$;

    create function daily_sync(proof text,g uuid,src text,msg jsonb,fp text,t timestamptz)
    returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid; d daily_devices; cutoff date:=(msg->>'day')::date; mark bigint:=(msg->>'watermark')::bigint;
      ticket uuid:=(msg->>'scan')::uuid; stamp timestamptz:=(msg->>'observed')::timestamptz;
      start_day date:=(msg->>'books_from')::date; prior daily_reports; problem_code text:=msg->>'problem';
    begin
      if msg ? 'replacement' then
        if daily_receive(proof,g,src,msg->>'replacement',null,null,null,fp,t) then
          update daily_devices set contact=t where generation=g;
          return 'accepted';
        end if;
        return null;
      end if;
      select bid into b from daily_devices where capability=proof and generation=g and guid=src;
      if not found then return null; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||b::text,0));
      select x.* into d from daily_devices x join memberships m on (x.bid,x.actor)=(m.bid,m.uid)
        where x.bid=b and x.capability=proof and x.generation=g and not x.revoked and x.expires is null
        and m.active and m.role='owner' and m.version=x.membership for share of m for update of x;
      if not found or not can_process(b) then return null; end if;
      if msg ? 'pulse' then
        update daily_devices set contact=t,problem=coalesce(problem_code,problem) where bid=b;
        return coalesce(d.rescan::text,'idle');
      end if;
      if cutoff is distinct from (t at time zone 'Asia/Kolkata')::date then return null; end if;
      if exists(select from daily_reports where bid=b and generation=g and fingerprint=fp) then return 'accepted'; end if;
      if ticket is distinct from d.rescan then return 'refresh'; end if;
      if (ticket is null and exists(
        select from daily_reports where bid=b and generation=g and day=cutoff)) then return null; end if;
      select * into prior from daily_reports where bid=b order by day desc,seq desc limit 1;
      if stamp<t-interval '15 minutes' then
        update daily_devices set contact=t,problem='stale' where bid=b;
        return 'refresh';
      end if;
      if stamp>t+interval '2 minutes' or prior.day>cutoff
        or prior.watermark>mark or (prior.observed is not null and (stamp is null or prior.observed>stamp))
        or (prior.books_from is not null and prior.books_from is distinct from start_day)
        or exists(
          select from jsonb_array_elements(prior.payload) x join jsonb_array_elements(msg->'bills') y
          on x->>'voucher'=y->>'voucher'
          where (x->>'alteration')::bigint>(y->>'alteration')::bigint
            or x->>'ledger'<>y->>'ledger' or x->>'reference'<>y->>'reference' or x->>'fy'<>y->>'fy'
            or (x->>'alteration'=y->>'alteration' and x-'outstanding'<>y-'outstanding'))
        or exists(
          select from jsonb_array_elements(prior.payload) x join jsonb_array_elements(msg->'bills') y
          on (x->>'ledger',x->>'fy',x->>'reference')=(y->>'ledger',y->>'fy',y->>'reference')
          where x->>'voucher'<>y->>'voucher')
        or exists(select from jsonb_array_elements(prior.payload) x
          where (msg->'cancellations'->>(x->>'voucher'))::bigint <= (x->>'alteration')::bigint)
        or exists(select from jsonb_array_elements(msg->'bills') x
          where (prior.cancellations->>(x->>'voucher'))::bigint >= (x->>'alteration')::bigint)
      then
        update daily_devices set contact=t,problem='drift' where bid=b;
        return 'drift';
      end if;
      insert into daily_reports(bid,generation,day,watermark,payload,fingerprint,scan,observed,books_from,cancellations)
        values(b,g,cutoff,mark,msg->'bills',fp,ticket,stamp,start_day,msg->'cancellations');
      update daily_devices set contact=t,received=t,rescan=null,problem=null where bid=b;
      insert into audit_events(bid,db_actor,event,version,reason,occurred_at)
        values(b,'tally_device','daily_received',d.membership,'Read-only device',t);
      return 'accepted';
    end $$;

    create function tally_holds(target uuid,cutoff date) returns setof uuid
    language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      select fixture_holds(target) union
      select i.id from invoices i join daily_devices d on i.bid=d.bid and i.company=d.company
      left join lateral (select * from daily_reports where bid=target order by day desc,seq desc limit 1) r on true
      where i.bid=target and case when session_user='twerz_worker' then target=worker_bid()
                 else current_role_for(target) is not null end
      and case when d.revoked then
        r.seq is not null and r.reviewed is null and not exists(
          select from import_actions a join import_batches p on (p.bid,p.id)=(a.bid,a.batch)
          where p.bid=target and p.company=d.company and p.layout not in ('daily-xml-v1','tally-v1')
          and a.action='commit' and a.version>coalesce(d.stopped,0) and p.as_of>=r.day)
      else d.rescan is not null or d.problem is not null or (d.expires is null and
        (r.generation is distinct from d.generation or r.day<>cutoff or r.reviewed is null))
        or (r.seq is not null and r.reviewed is null) end
    $$;
    """)
    for signature in NEW:
        op.execute(f"alter function {signature} owner to twerz_schema")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to twerz_runtime")
    op.execute("grant execute on function tally_holds(uuid,date) to twerz_worker")


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from daily_devices) then raise exception 'Preserve daily device history'; end if;
    end $$;
    drop trigger daily_latest on daily_reports;
    drop function daily_fence();
    drop trigger daily_changed on daily_devices;
    drop function daily_change();
    """)
    for signature in NEW:
        op.execute(f"drop function {signature}")
    op.execute(f"grant execute on function {OLD} to twerz_runtime")
    op.execute("""
    alter table daily_reports drop constraint daily_reports_payload_check,
      add constraint daily_reports_payload_check check(jsonb_typeof(payload)='array' and jsonb_array_length(payload) between 1 and 1000);
    drop index daily_once;
    drop index daily_requested;
    alter table daily_reports drop constraint daily_reports_pkey, drop constraint daily_reports_bid_fingerprint_key,
      drop column seq, drop column observed, drop column scan, drop column cancellations, drop column books_from,
      add primary key(bid,generation,day);
    alter table daily_devices drop column contact,drop column rescan,drop column problem,drop column stopped;
    """)
