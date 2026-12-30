"""Device-scoped daily imports. Devices never acquire sessions or posting rights."""

from alembic import op

revision = "0027"
down_revision = "0026"

FUNCTIONS = [
    "daily_control(uuid,uuid,uuid,text,text,text,timestamptz)",
    "daily_receive(text,uuid,text,text,date,bigint,jsonb,text,timestamptz)",
    "daily_review(uuid,uuid)",
]


def upgrade() -> None:
    op.execute("""
    create table daily_devices(
      bid uuid primary key, actor uuid not null, membership bigint not null,
      generation uuid unique not null, guid text not null, company text not null,
      capability text unique, expires timestamptz, received timestamptz,
      foreign key(bid,actor) references memberships
    );
    create table daily_reports(
      bid uuid references daily_devices, generation uuid, day date, watermark bigint not null,
      payload jsonb not null, fingerprint text not null, reviewed uuid,
      primary key(bid,generation,day), foreign key(bid,reviewed) references import_batches,
      check(jsonb_typeof(payload)='array' and jsonb_array_length(payload) between 1 and 1000)
    );
    create table daily_operations(bid uuid references daily_devices, id uuid, actor uuid not null,
      primary key(bid,id),foreign key(bid,actor) references memberships);
    alter table daily_devices owner to twerz_schema;
    alter table daily_reports owner to twerz_schema;
    alter table daily_operations owner to twerz_schema;
    alter table daily_devices enable row level security;
    alter table daily_reports enable row level security;
    alter table daily_operations enable row level security;
    revoke all on daily_devices,daily_reports,daily_operations from public,twerz_runtime,twerz_identity,twerz_worker;
    create policy daily_owner on daily_devices for select to twerz_runtime using(current_role_for(bid)='owner');
    create policy daily_read on daily_reports for select to twerz_runtime using(current_role_for(bid)='owner');
    grant select(bid,generation,guid,company,expires,received) on daily_devices to twerz_runtime;
    grant select on daily_reports to twerz_runtime;
    alter table daily_devices add column revoked boolean not null default false;
    grant select(revoked) on daily_devices to twerz_runtime;

    create function daily_control(b uuid,expected uuid,req uuid,src text,label text,proof text,t timestamptz)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare d daily_devices; who uuid:=books_actor(); mv bigint;
    begin
      if current_role_for(b) is distinct from 'owner' or who is null then return false; end if;
      select version into mv from memberships where bid=b and uid=who and active and role='owner' for share;
      if not found then return false; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||b::text,0));
      select * into d from daily_devices where bid=b for update;
      if d.generation is distinct from expected or exists(select from daily_operations where bid=b and id=req)
        then return false; end if;
      if proof is null then
        if d.bid is null or d.revoked then return false; end if;
        update daily_devices set revoked=true,capability=null,expires=null,generation=req where bid=b;
      else
        if not can_process(b) or (d.bid is not null and (not d.revoked or d.guid<>src or d.company<>label))
          then return false; end if;
        insert into daily_devices(bid,actor,membership,generation,guid,company,capability,expires)
          values(b,who,mv,req,src,label,proof,t+interval '5 minutes')
          on conflict(bid) do update set actor=who,membership=mv,generation=req,capability=proof,
            expires=excluded.expires,revoked=false,received=null;
      end if;
      insert into daily_operations values(b,req,who);
      insert into audit_events(bid,actor,event,version,reason,occurred_at)
        values(b,who,case when proof is null then 'daily_revoke' else 'daily_issue' end,mv,'Daily XML device',t);
      return true;
    end $$;

    create function daily_receive(proof text,g uuid,src text,replacement text,cutoff date,mark bigint,
        rows_json jsonb,fp text,t timestamptz)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare d daily_devices; b uuid; prior daily_reports;
    begin
      select bid into b from daily_devices where capability=proof and generation=g and guid=src;
      if not found then return false; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||b::text,0));
      select x.* into d from daily_devices x join memberships m on (x.bid,x.actor)=(m.bid,m.uid)
        where x.bid=b and x.capability=proof and x.generation=g and not x.revoked
        and m.active and m.role='owner' and m.version=x.membership for share of m for update of x;
      if not found or not can_process(b) then return false; end if;
      if replacement is not null then
        if d.expires is null or d.expires<=t or replacement=proof then return false; end if;
        update daily_devices set capability=replacement,expires=null where bid=b;
      else
        if d.expires is not null or cutoff is distinct from (t at time zone 'Asia/Kolkata')::date
          then return false; end if;
        select * into prior from daily_reports where bid=b and generation=g and day=cutoff;
        if found then return prior.fingerprint=fp; end if;
        if exists(select from daily_reports where bid=b and (day>cutoff or watermark>mark))
          then return false; end if;
        -- Compare with the last full scan, even across device replacement.
        select * into prior from daily_reports where bid=b order by day desc limit 1;
        if found and exists(
          select from jsonb_array_elements(prior.payload) old_row
          join jsonb_array_elements(rows_json) new_row
          on old_row->>'voucher'=new_row->>'voucher'
          where (old_row->>'alteration')::bigint>(new_row->>'alteration')::bigint
            or old_row->>'ledger'<>new_row->>'ledger'
            or old_row->>'reference'<>new_row->>'reference'
            or (old_row->>'alteration'=new_row->>'alteration' and
                old_row-'outstanding'<>new_row-'outstanding')
        ) then return false; end if;
        insert into daily_reports values(b,g,cutoff,mark,rows_json,fp,null);
        update daily_devices set received=t where bid=b;
        update work_queue set generation=gen_random_uuid(),today_version=gen_random_uuid(),
          dirty_since=coalesce(dirty_since,t),due_at=least(due_at,t) where bid=b;
        if not found then raise exception 'Missing queue'; end if;
      end if;
      insert into audit_events(bid,db_actor,event,version,reason,occurred_at)
        values(b,'tally_device',case when replacement is null then 'daily_received' else 'daily_paired' end,
            d.membership,'Read-only device',t);
      return true;
    end $$;

    create function daily_review(b uuid,batch_id uuid) returns boolean language plpgsql security definer
      set search_path=pg_catalog,public,pg_temp as $$
    begin
      if current_role_for(b) is distinct from 'owner' or not can_process(b) then return false; end if;
      update daily_reports r set reviewed=batch_id from daily_devices d, import_batches p,memberships m
      where r.bid=b and d.bid=b and p.bid=b and p.id=batch_id and p.layout='daily-xml-v1'
        and m.bid=b and m.uid=d.actor and m.active and m.role='owner' and m.version=d.membership
        and not d.revoked and d.generation=r.generation and p.file_hash=r.fingerprint
        and p.company=d.company and p.as_of=r.day and r.reviewed is null
        and not exists(select from daily_reports where bid=b and day>r.day);
      return found;
    end $$;

    alter function tally_holds(uuid) rename to fixture_holds;
    create function tally_holds(target uuid) returns setof uuid
    language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      select fixture_holds(target) union
      select i.id from invoices i join daily_devices d on i.bid=d.bid and i.company=d.company
      where i.bid=target and case when session_user='twerz_worker' then target=worker_bid()
                 else current_role_for(target) is not null end
      and exists(select from daily_reports r where r.bid=target and r.reviewed is null
        and not exists(select from daily_reports x where x.bid=target and x.day>=r.day and x.reviewed is not null
                       and (x.day>r.day or x.generation=d.generation)))
    $$;
    """)
    for signature in [*FUNCTIONS, "tally_holds(uuid)"]:
        op.execute(f"alter function {signature} owner to twerz_schema")
        op.execute(f"revoke all on function {signature} from public")
        op.execute(f"grant execute on function {signature} to twerz_runtime")
    op.execute("grant execute on function tally_holds(uuid) to twerz_worker")


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from daily_devices) then raise exception 'Preserve daily device history'; end if;
    end $$;
    drop function tally_holds(uuid);
    alter function fixture_holds(uuid) rename to tally_holds;
    """)
    for signature in FUNCTIONS:
        op.execute(f"drop function {signature}")
    op.execute("drop table daily_operations,daily_reports,daily_devices")
