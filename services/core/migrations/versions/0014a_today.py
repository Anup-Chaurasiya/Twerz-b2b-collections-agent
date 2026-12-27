"""Transactionally maintain compact Today facts. Canonical history stays append-only."""

from alembic import op

revision = "0014a"
down_revision = "0014"


def upgrade() -> None:
    op.execute("""
    create function today_access(sid_hash text, provider text)
    returns table(business uuid,membership text,epoch uuid) language plpgsql security invoker
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      perform set_config('app.sid',sid_hash,true);
      select selected into business from lock_session(provider);
      if not found then return; end if;
      perform set_config('app.bid',business::text,true);
      select role into membership from choices() where bid=business;
      epoch:=today_version(business);
      return next;
    end $$;
    revoke all on function today_access(text,text) from public;
    grant execute on function today_access(text,text) to twerz_runtime;
    create table today_positions(
      bid uuid, invoice uuid, primary key(bid,invoice),
      foreign key(bid,invoice) references invoices,
      buyer uuid not null, name text not null, company text not null, bill text not null,
      issued date not null, original bigint not null, last_payment date,
      due date not null, opening date not null, principal bigint not null,
      checked timestamptz, as_of date not null, conflict boolean not null default false,
      made date, promised bigint, promise_due date, paid bigint not null default 0,
      valid boolean not null default true
    );
    alter table today_positions owner to twerz_schema;
    alter table today_positions enable row level security;
    create policy scoped on today_positions for select using(bid=(select active_books_bid()));
    grant select on today_positions to twerz_runtime;

    create function today_open() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into today_positions(bid,invoice,buyer,name,company,bill,issued,original,due,opening,principal,checked,as_of,valid)
      select i.bid,i.id,i.buyer,b.source_id,i.company,i.bill,r.issued,r.original,r.due,m.as_of,r.principal,a.at,m.as_of,
        new.version=1 and not exists(select from collection_events e where e.bid=i.bid and e.invoice=i.id)
      from invoices i join buyers b on b.bid=i.bid and b.id=i.buyer
      join source_rows r on r.bid=i.bid and r.invoice=i.id and r.batch=new.batch
      join import_batches m on m.bid=r.bid and m.id=r.batch
      left join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
      where i.bid=new.bid and i.id=new.invoice
      on conflict(bid,invoice) do update set valid=false;
      return null;
    end $$;

    create function today_check() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if new.action='commit' then
        update today_positions p set checked=new.at, conflict=r.status in ('difference','missing'),
          as_of=case when r.status in ('new','unchanged') then greatest(p.as_of,m.as_of) else p.as_of end
        from source_rows r join import_batches m on m.bid=r.bid and m.id=r.batch
        where r.bid=new.bid and r.batch=new.batch and p.bid=r.bid and p.invoice=r.invoice;
      elsif new.action in ('keep','correct') then
        update today_positions set valid=false where bid=new.bid and invoice=new.invoice;
      end if;
      return null;
    end $$;

    -- Reduce only unambiguous independent allocations. A split, reversal,
    -- replacement promise or any other linked decision requires full replay.
    create function today_apply(e collection_events) returns void language plpgsql
    set search_path=pg_catalog,public,pg_temp as $$
    declare
      posted date := ((e.entry->>'at')::timestamptz at time zone 'Asia/Kolkata')::date;
      d date := (e.entry->>'day')::date;
      amount numeric := (e.entry->>'amount')::numeric;
      part numeric := (e.entry->'splits'->>e.invoice::text)::numeric;
    begin
      if e.entry->>'invoice'=e.invoice::text and amount>0 then
        if e.action='promise' and d>=posted then
          update today_positions set made=posted, promised=amount, promise_due=d
          where bid=e.bid and invoice=e.invoice and valid and made is null
          and paid=0 and posted>=opening and amount<=principal;
          if found then return; end if;
        elsif e.action='receipt' and d<=posted and part between 1 and amount
          and e.entry->>'bank_time' is null and (e.entry->'splits')-e.invoice::text='{}'::jsonb then
          update today_positions set paid=paid+part,last_payment=greatest(last_payment,d) where bid=e.bid and invoice=e.invoice
          and valid and d>opening and (made is null or d>made) and part<=principal-paid;
          if found then return; end if;
        end if;
      end if;
      update today_positions set valid=false where bid=e.bid and invoice=e.invoice;
    end $$;
    create function today_post() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      perform today_apply(new);
      return null;
    end $$;
    alter function today_apply(collection_events) owner to twerz_schema;
    alter function today_post() owner to twerz_schema;
    alter function today_open() owner to twerz_schema;
    alter function today_check() owner to twerz_schema;
    revoke all on function today_apply(collection_events),today_post(),today_open(),today_check() from public;
    create trigger project_open after insert on invoice_snapshots for each row execute function today_open();
    create trigger project_check after insert on import_actions for each row execute function today_check();
    create trigger project_post after insert on collection_events for each row execute function today_post();

    insert into today_positions(bid,invoice,buyer,name,company,bill,issued,original,due,opening,principal,checked,as_of,conflict,valid)
    select distinct on (i.bid,i.id) i.bid,i.id,i.buyer,b.source_id,i.company,i.bill,o.issued,o.original,o.due,m.as_of,
      o.principal,a.at,max(f.as_of) filter(where r.status in ('new','unchanged'))
        over (partition by i.bid,i.id),r.status in ('difference','missing'),
      not exists(select from import_actions x where x.bid=i.bid and x.invoice=i.id)
    from invoices i join buyers b on b.bid=i.bid and b.id=i.buyer
    join source_rows o on o.bid=i.bid and o.invoice=i.id and o.status='new'
    join import_batches m on m.bid=o.bid and m.id=o.batch
    join source_rows r on r.bid=i.bid and r.invoice=i.id
    join import_batches f on f.bid=r.bid and f.id=r.batch
    join import_actions a on a.bid=r.bid and a.batch=r.batch and a.action='commit'
    order by i.bid,i.id,a.version desc;
    do $$ declare e collection_events; begin
      for e in select * from collection_events order by seq loop
        perform today_apply(e);
      end loop;
    end $$;
    """)


def downgrade() -> None:
    op.execute("""
    drop trigger project_post on collection_events;
    drop trigger project_check on import_actions;
    drop trigger project_open on invoice_snapshots;
    drop function today_post(),today_apply(collection_events),today_check(),today_open();
    drop table today_positions;
    drop function today_access(text,text);
    """)
