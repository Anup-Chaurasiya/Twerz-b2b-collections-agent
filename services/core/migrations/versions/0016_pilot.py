"""One immutable pilot opening per business, independent of Results."""

from alembic import op

revision = "0016"
down_revision = "0015"


def upgrade() -> None:
    op.execute("""
    create table pilot_openings(
      bid uuid primary key, actor uuid not null default books_actor(), id uuid not null,
      alias uuid not null default gen_random_uuid(), cutoff timestamptz not null,
      version bigint not null, items jsonb not null,
      foreign key(bid,actor) references memberships);
    alter table pilot_openings owner to twerz_schema;
    alter table pilot_openings enable row level security;
    create policy pilot_owner on pilot_openings using(current_role_for(bid)='owner')
      with check(current_role_for(bid)='owner' and actor=books_actor());
    grant select,insert(bid,id,cutoff,version,items) on pilot_openings to twerz_runtime;
    create trigger pilot_audit after insert on pilot_openings
      for each row execute function record_result('pilot_enrolled');
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from pilot_openings)
      then raise exception 'Preserve pilot openings'; end if; end $$;
    drop table pilot_openings;
    """)
