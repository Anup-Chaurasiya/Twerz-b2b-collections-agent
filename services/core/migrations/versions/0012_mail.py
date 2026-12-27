"""Local email journal. Approval rows are the durable outbox."""

from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    op.execute("""
    create table mail_events(
      bid uuid, request_id uuid, actor uuid not null default books_actor(),
      seq bigint generated always as identity, invoice uuid,
      action text not null, entry jsonb not null,
      primary key(bid,request_id), unique(bid,seq),
      foreign key(bid,actor) references memberships,
      foreign key(bid,invoice) references invoices
    );
    create unique index one_mail on mail_events(bid,(entry->>'submission'),action)
      where action in ('approved','submitting','accepted','acknowledged','delivered','read');
    alter table mail_events owner to twerz_schema;
    alter table mail_events enable row level security;
    grant select,insert on mail_events to twerz_runtime;
    create policy scoped on mail_events using(current_role_for(bid)='owner')
      with check(current_role_for(bid)='owner' and actor=books_actor());
    create function audit_mail() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,version,reason,session_id)
      select new.bid,new.actor,'mail_'||new.action,new.seq,'request '||new.request_id::text,audit_id
      from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
      if not found then raise exception 'Invalid context'; end if;
      return new;
    end $$;
    alter function audit_mail() owner to twerz_schema;
    revoke all on function audit_mail() from public;
    create trigger mail_audit after insert on mail_events for each row execute function audit_mail();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from mail_events) then raise exception 'Preserve email history'; end if;
    end $$;
    drop table mail_events;
    drop function audit_mail();
    """)
