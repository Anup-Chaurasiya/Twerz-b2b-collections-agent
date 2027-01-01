"""Immutable daily reservations and validated review references. No reply text."""

from alembic import op

revision = "0030"
down_revision = "0029"


def upgrade() -> None:
    op.execute("""
    create table case_ai(
      bid uuid, request_id uuid, actor uuid not null default books_actor(),
      invoice uuid not null, day date not null, fingerprint text not null,
      stage text check(stage in ('reserve','ready','manual')),
      charge numeric not null check(charge>=0), policy text not null,
      primary key(bid,request_id,stage),
      foreign key(bid,invoice) references invoices,
      foreign key(bid,actor) references memberships
    );
    create index ai_day on case_ai(bid,day);
    alter table case_ai owner to twerz_schema;
    alter table case_ai enable row level security;
    grant select,insert on case_ai to twerz_runtime;
    create policy readers on case_ai for select using(current_role_for(bid) in ('owner','operator'));
    create policy writers on case_ai for insert with check(
      current_role_for(bid) in ('owner','operator') and actor=books_actor());
    create trigger ai_audit after insert on case_ai for each row execute function audit_case_review();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from case_ai) then raise exception 'Preserve assistant history'; end if;
    end $$;
    drop table case_ai;
    """)
