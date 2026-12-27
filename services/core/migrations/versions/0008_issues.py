"""Append-only issue events and private proof storage."""

from alembic import op

revision = "0008"
down_revision = "0007c"


def upgrade() -> None:
    op.execute("""
    create table issue_events(
      bid uuid, request_id uuid, invoice uuid not null, issue uuid not null,
      actor uuid not null default books_actor(), seq bigint generated always as identity,
      fingerprint text not null, action text not null, entry jsonb not null,
      proof bytea, primary key(bid,request_id), unique(bid,invoice,request_id),
      foreign key(bid,invoice) references invoices,
      foreign key(bid,invoice,issue) references issue_events(bid,invoice,request_id),
      foreign key(bid,actor) references memberships,
      check(action=entry->>'action' and entry->>'action' is not null),
      check((action='attach')=(proof is not null) and octet_length(proof)<=2097152)
    );
    alter table issue_events owner to twerz_schema;
    alter table issue_events enable row level security;
    grant select,insert on issue_events to twerz_runtime;
    create policy scoped on issue_events for select using(current_role_for(bid) is not null);
    create policy writes on issue_events for insert with check(actor=books_actor() and
      (current_role_for(bid)='owner' or (current_role_for(bid)='operator' and
      action in ('open','assign','attach','preview','acknowledge','grant','access'))));
    create trigger issue_audit after insert on issue_events for each row execute function audit_collection();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from issue_events) then raise exception 'Preserve issue history'; end if;
    end $$;
    drop table issue_events;
    """)
