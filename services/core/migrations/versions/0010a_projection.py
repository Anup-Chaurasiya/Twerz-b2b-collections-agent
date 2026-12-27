"""Separate leased reads from conditional publication. Preserve the 0010 rollback path."""

from alembic import op

revision = "0010a"
down_revision = "0010"

SCOPED = (
    "invoices",
    "buyers",
    "source_rows",
    "import_batches",
    "import_actions",
    "invoice_snapshots",
    "collection_events",
    "buyer_activity",
    "issue_events",
    "unmatched_credits",
)

OLD = {
    "claim_work": "",
    "start_work": "uuid",
    "finish_work": "uuid,date,timestamptz,jsonb,numeric,integer",
}
NEW = (
    "dispatch_work()",
    "start_work(uuid)",
    "work_generation()",
    "publish_work(uuid,uuid,date,timestamptz,jsonb,numeric,integer)",
    "queue_health()",
)


def upgrade() -> None:
    # Authorize once per statement instead of joining sessions for each row.
    op.execute("""
    create function active_books_bid() returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select selected from sessions where sid=current_setting('app.sid',true)
        and current_role_for(selected) is not null
    $$;
    alter function active_books_bid() owner to twerz_schema;
    revoke all on function active_books_bid() from public;
    grant execute on function active_books_bid() to twerz_runtime;
    """)
    for table in SCOPED:
        op.execute(
            f"alter policy scoped on {table} using(bid=(select active_books_bid()))"
        )
    for name, args in OLD.items():
        op.execute(f"""
        revoke execute on function {name}({args}) from twerz_worker;
        alter function {name}({args}) rename to legacy_{name};
        """)
    op.execute("""
    revoke select(bid,entry,account,txn) on unmatched_credits from twerz_worker;
    grant select(action) on collection_events to twerz_worker;
    alter table work_queue add column generation uuid not null default gen_random_uuid(),
      add column today_version uuid not null default gen_random_uuid(),
      add column scheduled_xid xid8, add column today_xid xid8,
      add column scheduled_tx timestamptz, add column today_tx timestamptz;
    create function today_version(b uuid) returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select q.today_version from work_queue q where q.bid=b and current_role_for(b) is not null
    $$;
    alter function today_version(uuid) owner to twerz_schema;
    revoke all on function today_version(uuid) from public;
    grant execute on function today_version(uuid) to twerz_runtime;
    alter table owner_days add column actions jsonb not null default '{}';
    -- One scoped FK proves business, invoice and buyer together. No queue-row
    -- FK locks while preparing a large batch of tasks.
    alter table invoices add constraint invoice_task_identity unique(bid,id,buyer);
    alter table internal_tasks add constraint task_identity foreign key(bid,invoice,buyer)
        references invoices(bid,id,buyer),
      drop constraint internal_tasks_bid_fkey,
      drop constraint internal_tasks_bid_buyer_fkey,
      drop constraint internal_tasks_bid_invoice_fkey;
    create index invoice_buyer_posting on invoices(bid,buyer);
    create index collection_posting on collection_events(bid,invoice,seq);
    create index work_available on work_queue(due_at,bid)
      where not paused and dead_at is null and lease is null;
    create index work_expiring on work_queue(expires,bid)
      where not paused and dead_at is null and lease is not null;
    create index work_history on work_attempts using brin(started);
    create index issue_order on issue_events(bid,seq) where action not in ('grant','access');
    create index active_snooze on buyer_activity(bid,resume_on) where resume_on is not null;

    -- Reuse clean rows across refreshes. Hide them immediately on invalidation.
    alter policy owner_only on internal_tasks using (
      current_role_for(bid)='owner' and valid_until>statement_timestamp()
      and exists(select 1 from work_queue q where q.bid=internal_tasks.bid and q.dirty_since is null)
    );
    do $$ begin
      if exists(select from work_queue where lease is not null) then
        raise exception 'Drain workers before upgrading';
      end if;
    end $$;
    update work_queue set dirty_since=coalesce(dirty_since,least(due_at,clock_timestamp())),
      due_at=case when attempts=0 then least(due_at,clock_timestamp()) else due_at end;

    drop trigger schedule_after_outbox on outbox;
    create function invalidate_work() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare kind text;
    begin
      select event into strict kind from audit_events where (bid,id)=(new.bid,new.id);
      if kind='joined' then
        insert into work_queue(bid) values(new.bid) on conflict do nothing;
      end if;
      if kind in ('import_commit','import_correct','import_keep','buyer_snooze',
                     'bank_commit','bank_dismiss','collection_open','collection_release',
                     'collection_promise','collection_claim','collection_hold','collection_resolve',
                     'collection_reject','collection_uncertain','collection_receipt',
                     'collection_adjust','collection_reverse','collection_bank_time') then
        update work_queue set generation=gen_random_uuid(),scheduled_xid=pg_current_xact_id(),scheduled_tx=transaction_timestamp(),
          today_version=gen_random_uuid(),today_xid=pg_current_xact_id(),today_tx=transaction_timestamp(),
          dirty_since=coalesce(dirty_since,least(due_at,clock_timestamp())),
          due_at=case when attempts=0 then least(due_at,clock_timestamp()) else due_at end
          where bid=new.bid and (scheduled_xid,scheduled_tx) is distinct from (pg_current_xact_id(),transaction_timestamp());
        if not found and not exists(select from work_queue where bid=new.bid) then
          raise exception 'Missing queue';
        end if;
      elsif kind in ('joined','removed','reactivated','admin_reactivated','role_changed')
          or (split_part(kind,'_',1) in ('collection','buyer','bank','import')
              and kind not in ('import_preview','bank_preview','collection_grant','collection_access','collection_replay')) then
        update work_queue set today_version=gen_random_uuid(),today_xid=pg_current_xact_id(),today_tx=transaction_timestamp()
          where bid=new.bid and (today_xid,today_tx) is distinct from (pg_current_xact_id(),transaction_timestamp());
      end if;
      return new;
    end $$;
    create trigger schedule_after_outbox after insert on outbox
      for each row execute function invalidate_work();

    create function dispatch_work() returns uuid language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare job work_queue; expired uuid;
    begin
      for expired in select lease from work_queue where not paused and dead_at is null
        and lease is not null and expires<=statement_timestamp()
        order by expires,bid limit 16 for update skip locked
      loop
        perform fail_work(expired,'lease_expired');
      end loop;
      select * into job from work_queue where not paused and dead_at is null
        and lease is null and due_at<=statement_timestamp()
        order by due_at,bid limit 1 for update skip locked;
      if not found then return null; end if;
      update work_queue set attempts=attempts+1,lease=gen_random_uuid(),
        expires=clock_timestamp()+interval '30 seconds',dirty_since=coalesce(dirty_since,due_at)
        where bid=job.bid returning * into job;
      insert into work_attempts(bid,lease,attempt) values(job.bid,job.lease,job.attempts);
      return job.lease;
    end $$;

    create function start_work(token uuid) returns uuid language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid;
    begin
      select bid into b from work_queue where lease=token and not paused and expires>clock_timestamp();
      if not found then return null; end if;
      if not exists(select from memberships where bid=b and active and role='owner') then
        perform fail_work(token,'access_changed');
        return null;
      end if;
      perform set_config('app.work',token::text,true);
      return b;
    end $$;

    create function work_generation() returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select generation from work_queue where bid=worker_bid()
    $$;

    create function publish_work(token uuid, expected uuid, d date, wake timestamptz,
      tasks jsonb, principal numeric, misses int) returns boolean language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid; counts jsonb; n int;
    begin
      select bid into b from work_queue where lease=token;
      if not found then return false; end if;
      if not exists(select from work_queue where bid=b and lease=token and not paused
          and expires>clock_timestamp() and generation=expected) then
        raise sqlstate 'TW001';
      end if;
      if tasks is null or jsonb_typeof(tasks)<>'array' or principal<0 or misses<0
        or wake is distinct from ((d+1)::timestamp at time zone 'Asia/Kolkata') then
        raise exception 'Invalid projection';
      end if;
      with incoming as materialized (
        select b as bid,t.buyer,t.invoice,t.action
        from jsonb_to_recordset(tasks) as t(buyer uuid,invoice uuid,action text)
        where t.action in ('hold','dispute','verify','review','refresh','promise','reconcile')
      ), removed as (
        delete from internal_tasks old where old.bid=b
          and not exists(select from incoming x where x.buyer=old.buyer)
      ), written as (
        insert into internal_tasks(bid,buyer,invoice,action,valid_until)
        select bid,buyer,invoice,action,wake from incoming
        on conflict(bid,buyer) do update set invoice=excluded.invoice,action=excluded.action,
          valid_until=excluded.valid_until
        where (internal_tasks.invoice,internal_tasks.action,internal_tasks.valid_until)
          is distinct from (excluded.invoice,excluded.action,excluded.valid_until)
      )
      select coalesce(sum(total),0),coalesce(jsonb_object_agg(action,total),'{}')
        into n,counts from (select action,count(*) total from incoming group by action) totals;
      if n<>jsonb_array_length(tasks) then raise exception 'Invalid tasks'; end if;
      -- Lock only after the batch is staged. A pause or changed generation
      -- rolls back the whole block, including all staged task changes.
      perform 1 from memberships where bid=b and active and role='owner' for share;
      if not found then raise sqlstate 'TW002'; end if;
      perform 1 from work_queue where bid=b and lease=token and not paused
        and expires>clock_timestamp() and generation=expected for update;
      if not found then raise sqlstate 'TW001'; end if;
      insert into owner_days(bid,day,outstanding,reviews,missed,updated,actions)
        values(b,d,principal,n,misses,clock_timestamp(),counts)
        on conflict(bid,day) do update set outstanding=excluded.outstanding,reviews=excluded.reviews,
          missed=excluded.missed,updated=excluded.updated,actions=excluded.actions;
      update work_attempts set ended=clock_timestamp(),outcome='completed' where bid=b and lease=token;
      insert into audit_events(bid,db_actor,event,reason)
        values(b,session_user,'work_completed',d::text);
      update work_queue set attempts=0,lease=null,expires=null,error_code=null,
        dirty_since=null,due_at=wake
        where bid=b and lease=token and not paused and expires>clock_timestamp();
      if not found then raise exception 'Lost lease'; end if;
      return true;
    exception
      when sqlstate 'TW002' then
        perform fail_work(token,'access_changed');
        return false;
      when sqlstate 'TW001' then
        update work_queue set lease=null,expires=null,attempts=attempts-1,due_at=clock_timestamp()
          where lease=token and expires>clock_timestamp() and generation<>expected
          returning bid into b;
        if found then
          update work_attempts set ended=clock_timestamp(),outcome='superseded'
            where bid=b and lease=token;
        end if;
        return false;
    end $$;

    create function queue_health() returns table(ready bigint,expired bigint,dead bigint,
      lag_seconds bigint,queue_bytes bigint) language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select count(*) filter(where not paused and dead_at is null and lease is null
           and due_at<=statement_timestamp()),
        count(*) filter(where expires<=statement_timestamp()),
        count(*) filter(where dead_at is not null),
        greatest(0,extract(epoch from statement_timestamp()-min(coalesce(dirty_since,due_at))
          filter(where not paused and dead_at is null)))::bigint,
        pg_total_relation_size('work_queue')+pg_total_relation_size('work_attempts')
          +pg_total_relation_size('owner_days')+pg_total_relation_size('internal_tasks')
          +pg_total_relation_size('work_controls')+pg_total_relation_size('outbox')
      from work_queue
    $$;
    """)
    for signature in (*NEW, "invalidate_work()"):
        op.execute(f"""
        alter function {signature} owner to twerz_schema;
        revoke all on function {signature} from public;
        """)
    for signature in NEW:
        op.execute(f"grant execute on function {signature} to twerz_worker")


def downgrade() -> None:
    for table in SCOPED:
        op.execute(
            f"alter policy scoped on {table} using(current_role_for(bid) is not null)"
        )
    op.execute("drop function active_books_bid()")
    op.execute("""
    lock table work_queue in access exclusive mode;
    do $$ begin
      if exists(select from work_queue where lease is not null) then
        raise exception 'Drain workers before downgrade';
      end if;
    end $$;
    delete from internal_tasks t using work_queue q where t.bid=q.bid and q.dirty_since is not null;
    alter policy owner_only on internal_tasks using(
      current_role_for(bid)='owner' and valid_until>statement_timestamp());
    drop trigger schedule_after_outbox on outbox;
    create trigger schedule_after_outbox after insert on outbox
      for each row execute function schedule_work();
    alter table internal_tasks drop constraint task_identity,
      add foreign key(bid) references work_queue,
      add foreign key(bid,buyer) references buyers,
      add foreign key(bid,invoice) references invoices;
    alter table invoices drop constraint invoice_task_identity;
    drop index invoice_buyer_posting,collection_posting,work_available,work_expiring,work_history,issue_order,active_snooze;
    """)
    for signature in (*NEW, "invalidate_work()"):
        op.execute(f"drop function {signature}")
    for name, args in OLD.items():
        op.execute(f"""
        alter function legacy_{name}({args}) rename to {name};
        grant execute on function {name}({args}) to twerz_worker;
        """)
    op.execute("""
    revoke select(action) on collection_events from twerz_worker;
    grant select(bid,entry,account,txn) on unmatched_credits to twerz_worker;
    drop function today_version(uuid);
    alter table work_queue drop column generation,drop column today_version,drop column today_xid,drop column scheduled_xid,drop column today_tx,drop column scheduled_tx;
    alter table owner_days drop column actions;
    """)
