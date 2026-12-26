"""Invoice-independent bank review within Phase 07."""

from alembic import op

revision = "0007b"
down_revision = "0007"


def upgrade() -> None:
    op.execute("""
    create table unmatched_credits(
      bid uuid, request_id uuid, actor uuid not null default books_actor(),
      account text not null, txn text not null, entry jsonb not null,
      primary key(bid,request_id), unique(bid,account,txn),
      foreign key(bid,actor) references memberships,
      check(entry->>'account'=account and entry->>'transaction'=txn)
    );
    alter table unmatched_credits owner to twerz_schema;
    alter table unmatched_credits enable row level security;
    grant select,insert on unmatched_credits to twerz_runtime;
    create policy scoped on unmatched_credits for select using(current_role_for(bid) is not null);
    create policy writes on unmatched_credits for insert with check(actor=books_actor() and
      current_role_for(bid) in ('owner','operator'));
    create function audit_unmatched() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,version,reason,session_id)
      select new.bid,new.actor,'collection_unmatched',(new.entry->>'version')::bigint,
          'request '||new.request_id::text,audit_id
      from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
      if not found then raise exception 'Invalid context'; end if;
      return new;
    end $$;
    alter function audit_unmatched() owner to twerz_schema;
    revoke all on function audit_unmatched() from public;
    create trigger unmatched_audit after insert on unmatched_credits for each row execute function audit_unmatched();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from unmatched_credits) or exists(select from collection_events where action='bank_time')
      then raise exception 'Preserve Phase 07 review evidence'; end if;
    end $$;
    drop table unmatched_credits;
    drop function audit_unmatched();
    """)
