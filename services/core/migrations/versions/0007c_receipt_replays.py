"""Bind fresh replay keys without creating another ledger event."""

from alembic import op

revision = "0007c"
down_revision = "0007b"


def upgrade() -> None:
    op.execute("""
    create table receipt_replays(
      bid uuid, request_id uuid, receipt uuid not null,
      actor uuid not null default books_actor(), fingerprint text not null,
      primary key(bid,request_id),
      foreign key(bid,receipt) references collection_events(bid,request_id),
      foreign key(bid,actor) references memberships
    );
    alter table receipt_replays owner to twerz_schema;
    alter table receipt_replays enable row level security;
    grant select,insert on receipt_replays to twerz_runtime;
    create policy scoped on receipt_replays for select using(current_role_for(bid) is not null);
    create policy writes on receipt_replays for insert with check(
        actor=books_actor() and current_role_for(bid)='owner');
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from receipt_replays) then raise exception 'Preserve receipt replay keys'; end if;
    end $$;
    drop table receipt_replays;
    """)
