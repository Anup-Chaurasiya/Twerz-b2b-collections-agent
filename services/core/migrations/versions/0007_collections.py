"""Append-only collection decisions and bank identities."""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("""
    create table collection_events(
      bid uuid, request_id uuid, invoice uuid not null, actor uuid not null default books_actor(),
      seq bigint generated always as identity, fingerprint text not null,
      action text not null, entry jsonb not null, account text, txn text,
      primary key(bid,request_id), unique(bid,seq), unique(bid,account,txn),
      foreign key(bid,invoice) references invoices,
      foreign key(bid,actor) references memberships,
      check(action=entry->>'action' and entry->>'action' is not null),
      check((action='receipt')=(account is not null and txn is not null))
    );
    alter table collection_events owner to twerz_schema;
    alter table collection_events enable row level security;
    grant select,insert on collection_events to twerz_runtime;
    create policy scoped on collection_events for select using(current_role_for(bid) is not null);
    create policy writes on collection_events for insert with check(actor=books_actor() and
      (current_role_for(bid)='owner' or (current_role_for(bid)='operator' and
      action in ('promise','claim','hold','prepare','uncertain'))));
    create function collection_guard(b uuid, ids uuid[], replay uuid) returns void
      language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      if coalesce(current_role_for(b),'') not in ('owner','operator') then raise exception 'Denied'; end if;
      perform id from invoices where bid=b and id=any(ids) order by id for update;
      if replay is not null then
        insert into audit_events(bid,actor,event,version,reason,session_id)
        select b,s.uid,'collection_replay',e.seq,'request '||replay::text,s.audit_id
        from sessions s join collection_events e on e.bid=s.selected
        where s.sid=current_setting('app.sid',true) and s.selected=b and e.request_id=replay;
      end if;
    end $$;
    alter function collection_guard(uuid,uuid[],uuid) owner to twerz_schema;
    revoke all on function collection_guard(uuid,uuid[],uuid) from public;
    grant execute on function collection_guard(uuid,uuid[],uuid) to twerz_runtime;
    create function audit_collection() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,version,reason,session_id)
      select new.bid,new.actor,'collection_'||new.action,new.seq,
          'invoice '||new.invoice::text||' request '||new.request_id::text,audit_id
      from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
      if not found then raise exception 'Invalid context'; end if;
      return new;
    end $$;
    alter function audit_collection() owner to twerz_schema;
    revoke all on function audit_collection() from public;
    create trigger collection_audit after insert on collection_events for each row execute function audit_collection();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from collection_events) then raise exception 'Preserve ledger'; end if;
    end $$;
    drop table collection_events;
    drop function audit_collection(),collection_guard(uuid,uuid[],uuid);
    """)
