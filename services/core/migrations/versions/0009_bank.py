"""Private bank previews, owner bindings and immutable credit identities."""

from alembic import op

revision = "0009"
down_revision = "0008a"


def upgrade() -> None:
    op.execute("""
    create table bank_events(
      bid uuid, request_id uuid, actor uuid not null default books_actor(),
      seq bigint generated always as identity, action text not null,
      fingerprint text not null, entry jsonb not null, target uuid not null,
      at timestamptz not null, primary key(bid,request_id),
      unique(bid,action,target), foreign key(bid,actor) references memberships,
      check(action in ('preview','commit','dismiss'))
    );
    create table bank_accounts(
      bid uuid, account text, company text not null, binding uuid not null,
      primary key(bid,account), foreign key(bid,binding) references bank_events
    );
    create table bank_sources(
      bid uuid, account text, txn text, source uuid not null, batch uuid not null,
      entry jsonb not null, primary key(bid,account,txn), unique(bid,source),
      foreign key(bid,account) references bank_accounts,
      foreign key(bid,batch) references bank_events,
      check(entry->>'transaction'=txn and entry->>'id'=source::text)
    );
    create function audit_bank() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,version,reason,session_id)
      select new.bid,new.actor,'bank_'||new.action,new.seq,'request '||new.request_id::text,audit_id
      from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
      if not found then raise exception 'Invalid context'; end if;
      return new;
    end $$;
    alter function audit_bank() owner to twerz_schema;
    revoke all on function audit_bank() from public;
    create trigger bank_audit after insert on bank_events for each row execute function audit_bank();
    """)
    for table in ("bank_accounts", "bank_events", "bank_sources"):
        op.execute(f"""
        alter table {table} owner to twerz_schema;
        alter table {table} enable row level security;
        grant select,insert on {table} to twerz_runtime;
        create policy scoped on {table} for select using(current_role_for(bid) in ('owner','operator'));
        """)
    op.execute("""
    create policy writes on bank_events for insert with check(actor=books_actor() and
      (current_role_for(bid)='owner' or (current_role_for(bid)='operator' and action='preview')));
    create policy writes on bank_accounts for insert with check(current_role_for(bid)='owner');
    create policy writes on bank_sources for insert with check(current_role_for(bid)='owner');
    create function bank_revision(b uuid) returns bigint language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select count(*) from bank_events where bid=b and action<>'preview' and current_role_for(b) is not null
    $$;
    create function bank_holds(b uuid) returns table(invoice uuid) language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select distinct candidate::uuid from bank_sources s
      cross join lateral jsonb_array_elements_text(s.entry->'candidates') candidate
      where s.bid=b and current_role_for(b) is not null
      and not exists(select from collection_events e where (e.bid,e.account,e.txn)=(s.bid,s.account,s.txn))
      and not exists(select from bank_events d where d.bid=b and d.action='dismiss' and d.target=s.source)
    $$;
    alter function bank_revision(uuid) owner to twerz_schema;
    alter function bank_holds(uuid) owner to twerz_schema;
    revoke all on function bank_revision(uuid), bank_holds(uuid) from public;
    grant execute on function bank_revision(uuid), bank_holds(uuid) to twerz_runtime;
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from bank_events) then raise exception 'Preserve bank history'; end if;
    end $$;
    drop function bank_revision(uuid), bank_holds(uuid);
    drop table bank_sources,bank_accounts,bank_events;
    drop function audit_bank();
    """)
