"""Coalesce immutable outbox notifications into one fenced refresh per business."""

from alembic import op

revision = "0010"
down_revision = "0009"

# Only columns used by the shared ledger and Today projection.
FACTS = {
    "buyers": "bid,id,source_id",
    "invoices": "bid,id,company,buyer,bill",
    "invoice_snapshots": "bid,invoice,version,batch",
    "source_rows": "bid,batch,invoice,status,issued,due,original,principal",
    "import_batches": "bid,id,as_of",
    "import_actions": "bid,batch,invoice,action,version,at",
    "buyer_activity": "bid,buyer,resume_on",
    "collection_events": "bid,entry,seq,account,txn",
    "issue_events": "bid,issue,entry,action,seq",
    "unmatched_credits": "bid,entry,account,txn",
}
WORKER = (
    "claim_work()",
    "start_work(uuid)",
    "worker_bid()",
    "fail_work(uuid,text)",
    "finish_work(uuid,date,timestamptz,jsonb,numeric,integer)",
)
CONTROL = "control_work(uuid,uuid,uuid,text,text)"


def upgrade() -> None:
    op.execute("""
    create table work_queue(
      bid uuid primary key references businesses,
      version uuid not null default gen_random_uuid(),
      paused boolean not null default false,
      due_at timestamptz not null default clock_timestamp(),
      dirty_since timestamptz default clock_timestamp(),
      attempts int not null default 0 check(attempts between 0 and 5),
      lease uuid unique, expires timestamptz, error_code text, dead_at timestamptz,
      check((lease is null)=(expires is null))
    );
    create index work_ready on work_queue((coalesce(expires,due_at)))
      where not paused and dead_at is null;
    create table work_attempts(
      bid uuid references work_queue, lease uuid, attempt int not null,
      started timestamptz not null default clock_timestamp(), ended timestamptz,
      outcome text, primary key(bid,lease)
    );
    create table work_controls(
      bid uuid references work_queue, request_id uuid, actor uuid not null,
      expected uuid not null, action text not null, reason text not null,
      primary key(bid,request_id), foreign key(bid,actor) references memberships
    );
    create table internal_tasks(
      bid uuid references work_queue, buyer uuid, invoice uuid not null,
      action text not null, valid_until timestamptz not null,
      primary key(bid,buyer), foreign key(bid,buyer) references buyers,
      foreign key(bid,invoice) references invoices
    );
    create table owner_days(
      bid uuid references work_queue, day date, outstanding numeric(38,0) not null,
      reviews int not null, missed int not null, updated timestamptz not null,
      primary key(bid,day)
    );
    """)
    for table in (
        "work_queue",
        "work_attempts",
        "work_controls",
        "internal_tasks",
        "owner_days",
    ):
        op.execute(f"""
        alter table {table} owner to twerz_schema;
        alter table {table} enable row level security;
        """)
    op.execute("""
    grant select(bid,version,paused,due_at,dirty_since,attempts,expires,error_code,dead_at)
      on work_queue to twerz_runtime;
    grant select on owner_days to twerz_runtime;
    grant select(bid,action,valid_until) on internal_tasks to twerz_runtime;
    create policy owner_only on internal_tasks for select to twerz_runtime
      using(current_role_for(bid)='owner' and valid_until>statement_timestamp());
    create policy owner_only on work_queue for select to twerz_runtime using(current_role_for(bid)='owner');
    create policy owner_only on owner_days for select to twerz_runtime using(current_role_for(bid)='owner');

    create function schedule_work() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare kind text;
    begin
      select event into strict kind from audit_events where (bid,id)=(new.bid,new.id);
      if kind='joined' or (split_part(kind,'_',1) in ('import','buyer','collection','bank')
        and kind not in ('import_preview','bank_preview','collection_grant','collection_access',
                         'collection_preview','collection_replay')) then
        insert into work_queue(bid) values(new.bid) on conflict(bid) do update set
          dirty_since=coalesce(work_queue.dirty_since,least(work_queue.due_at,clock_timestamp())),
          due_at=case when work_queue.attempts=0 then least(work_queue.due_at,clock_timestamp())
                      else work_queue.due_at end;
        delete from internal_tasks where bid=new.bid;
      end if;
      return new;
    end $$;
    create trigger schedule_after_outbox after insert on outbox
      for each row execute function schedule_work();
    insert into work_queue(bid) select bid from businesses;

    create function fail_work(token uuid, code text) returns void language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare job work_queue;
    begin
      if code is null or code not in ('lease_expired','access_changed','database_error','evaluation_error')
        then raise exception 'Invalid failure'; end if;
      update work_queue set lease=null,expires=null,error_code=code,version=gen_random_uuid(),
        dirty_since=coalesce(dirty_since,due_at),
        dead_at=case when attempts=5 then clock_timestamp() end,
        due_at=clock_timestamp()+interval '1 second' * (power(2,attempts) * (1+random()))
        where lease=token returning * into job;
      if not found then return; end if;
      update work_attempts set ended=clock_timestamp(),outcome=code
        where (bid,lease)=(job.bid,token);
      if job.dead_at is not null then
        insert into audit_events(bid,db_actor,event,version,reason)
          values(job.bid,session_user,'work_dead',job.attempts,code);
      end if;
    end $$;

    -- The dispatcher returns an opaque capability only. No tenant list or job payload.
    create function claim_work() returns uuid language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare job work_queue;
    begin
      select * into job from work_queue where not paused and dead_at is null
        and coalesce(expires,due_at)<=statement_timestamp()
        order by coalesce(expires,due_at),bid limit 1 for update skip locked;
      if not found then return null; end if;
      if job.lease is not null then
        perform fail_work(job.lease,'lease_expired');
        return null;
      end if;
      update work_queue set attempts=attempts+1,lease=gen_random_uuid(),
        expires=clock_timestamp()+interval '30 seconds',
        dirty_since=coalesce(dirty_since,due_at)
        where bid=job.bid returning * into job;
      insert into work_attempts(bid,lease,attempt) values(job.bid,job.lease,job.attempts);
      return job.lease;
    end $$;

    create function worker_bid() returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select q.bid from work_queue q
      where q.lease=nullif(current_setting('app.work',true),'')::uuid
        and not paused and expires>statement_timestamp()
        and exists(select from memberships m where m.bid=q.bid and active and role='owner')
    $$;

    create function start_work(token uuid) returns uuid language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid;
    begin
      select bid into b from work_queue where lease=token and not paused and expires>clock_timestamp();
      if not found then return null; end if;
      perform pg_advisory_xact_lock_shared(hashtextextended('books/'||b::text,0));
      perform 1 from memberships where bid=b and active and role='owner' for share;
      if not found then perform fail_work(token,'access_changed'); return null; end if;
      perform 1 from work_queue where bid=b and lease=token and not paused and expires>clock_timestamp()
        for update;
      if not found then return null; end if;
      perform set_config('app.work',token::text,true);
      return b;
    end $$;
    """)
    op.execute("""
    create function finish_work(token uuid, d date, wake timestamptz, tasks jsonb,
                                principal numeric, misses int)
    returns void language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid:=worker_bid();
    begin
      if b is null or token is distinct from current_setting('app.work')::uuid
        then raise exception 'Lost lease'; end if;
      delete from internal_tasks where bid=b;
      insert into internal_tasks(bid,buyer,invoice,action,valid_until)
        select b,t.buyer,t.invoice,t.action,wake
        from jsonb_to_recordset(tasks) as t(buyer uuid,invoice uuid,action text)
        join invoices i on (i.bid,i.buyer,i.id)=(b,t.buyer,t.invoice);
      if (select count(*) from internal_tasks where bid=b)<>jsonb_array_length(tasks)
        then raise exception 'Invalid tasks'; end if;
      insert into owner_days values(b,d,principal,jsonb_array_length(tasks),misses,clock_timestamp())
        on conflict(bid,day) do update set outstanding=excluded.outstanding,reviews=excluded.reviews,
          missed=excluded.missed,updated=excluded.updated;
      update work_attempts set ended=clock_timestamp(),outcome='completed' where bid=b and lease=token;
      insert into audit_events(bid,db_actor,event,reason)
        values(b,session_user,'work_completed',d::text);
      update work_queue set attempts=0,lease=null,expires=null,error_code=null,
        dirty_since=null,due_at=wake
        where bid=b and lease=token and not paused and expires>clock_timestamp();
      if not found then raise exception 'Lost lease'; end if;
    end $$;

    create function control_work(b uuid, req uuid, expected_version uuid, command text, why text)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare prior work_controls; job work_queue; who uuid:=books_actor();
    begin
      if current_role_for(b) is distinct from 'owner' or who is null or
        command not in ('pause','resume','redrive') or length(trim(why)) not between 1 and 240
        then return false; end if;
      select * into strict job from work_queue where bid=b for update;
      select * into prior from work_controls where bid=b and request_id=req;
      if found then
        return (prior.actor,prior.expected,prior.action,prior.reason)=(who,expected_version,command,why);
      end if;
      if job.version<>expected_version or (command='redrive' and job.dead_at is null)
        or (command='pause' and job.paused) or (command='resume' and not job.paused)
        then return false; end if;
      insert into work_controls values(b,req,who,expected_version,command,why);
      if command='redrive' then
        update work_queue set version=gen_random_uuid(),dead_at=null,attempts=0,
          due_at=clock_timestamp(),error_code=null where bid=b;
      else
        -- Cancel a claim that has not started. An owner pause is not a failure.
        if command='pause' and job.lease is not null then
          update work_attempts set outcome='paused',ended=clock_timestamp()
            where bid=b and lease=job.lease;
          update work_queue set lease=null,expires=null,attempts=attempts-1 where bid=b;
        end if;
        update work_queue set version=gen_random_uuid(),paused=(command='pause') where bid=b;
      end if;
      insert into audit_events(bid,actor,event,reason)
        values(b,who,'work_'||command,why);
      return true;
    end $$;
    """)
    for signature in (*WORKER, CONTROL, "schedule_work()"):
        op.execute(f"""
        alter function {signature} owner to twerz_schema;
        revoke all on function {signature} from public;
        """)
    for signature in WORKER:
        op.execute(f"grant execute on function {signature} to twerz_worker")
    op.execute(f"grant execute on function {CONTROL} to twerz_runtime")
    for table, columns in FACTS.items():
        op.execute(f"""
        alter policy scoped on {table} to twerz_runtime;
        grant select({columns}) on {table} to twerz_worker;
        create policy leased on {table} for select to twerz_worker using(bid=(select worker_bid()));
        """)
    bank_policy(
        "case when session_user='twerz_worker' then b=worker_bid() else current_role_for(b) is not null end"
    )
    op.execute("grant execute on function bank_holds(uuid) to twerz_worker")


def bank_policy(guard: str) -> None:
    # Keep the bank source itself private to accounts.
    op.execute(f"""
    create or replace function bank_holds(b uuid) returns table(invoice uuid) language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select distinct candidate::uuid from bank_sources s
      cross join lateral jsonb_array_elements_text(s.entry->'candidates') candidate
      where s.bid=b and ({guard})
      and not exists(select from collection_events e where (e.bid,e.account,e.txn)=(s.bid,s.account,s.txn))
      and not exists(select from bank_events d where d.bid=b and d.action='dismiss' and d.target=s.source)
    $$;
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from work_attempts) or exists(select from work_controls)
        then raise exception 'Preserve worker history'; end if;
    end $$;
    revoke execute on function bank_holds(uuid) from twerz_worker;
    drop trigger schedule_after_outbox on outbox;
    """)
    bank_policy("current_role_for(b) is not null")
    for table, columns in FACTS.items():
        op.execute(f"""
        drop policy leased on {table};
        revoke select({columns}) on {table} from twerz_worker;
        alter policy scoped on {table} to public;
        """)
    for signature in (*WORKER, CONTROL, "schedule_work()"):
        op.execute(f"drop function {signature}")
    op.execute(
        "drop table owner_days,internal_tasks,work_controls,work_attempts,work_queue"
    )
