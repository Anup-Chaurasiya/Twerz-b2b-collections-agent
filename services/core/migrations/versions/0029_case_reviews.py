"""Append-only internal decisions and linked outcomes."""

from alembic import op

revision = "0029"
down_revision = "0028"


def upgrade() -> None:
    op.execute("""
        -- Operators may detect invalidation without reading owner-only mail.
        create function case_contact_revision(b uuid, buyer_id uuid) returns bigint
        language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
          select max(seq) from mail_events
          where bid=b and current_role_for(b) in ('owner','operator')
            and (action='policy' or entry->>'buyer'=buyer_id::text)
        $$;
        alter function case_contact_revision(uuid,uuid) owner to twerz_schema;
        revoke all on function case_contact_revision(uuid,uuid) from public;
        grant execute on function case_contact_revision(uuid,uuid) to twerz_runtime;
        create table case_reviews(
          bid uuid, request_id uuid, actor uuid not null default books_actor(),
          invoice uuid not null, version text not null, parent uuid,
          fingerprint text not null, entry jsonb not null,
          at timestamptz not null default clock_timestamp(),
          primary key(bid,request_id), unique(bid,invoice,request_id),
          unique(bid,parent),
          foreign key(bid,invoice,parent) references case_reviews(bid,invoice,request_id),
          foreign key(bid,invoice) references invoices,
          foreign key(bid,actor) references memberships
        );
        create unique index case_once on case_reviews(bid,invoice,version) where parent is null;
        alter table case_reviews owner to twerz_schema;
        alter table case_reviews enable row level security;
        grant select,insert on case_reviews to twerz_runtime;
        create policy readers on case_reviews for select using(current_role_for(bid) in ('owner','operator'));
        create policy writers on case_reviews for insert with check(
          current_role_for(bid) in ('owner','operator') and actor=books_actor());
        create function audit_case_review() returns trigger language plpgsql security definer
        set search_path=pg_catalog,public,pg_temp as $$
        begin
          insert into audit_events(bid,actor,event,reason,session_id)
          select new.bid,new.actor,'case_review','review '||new.request_id::text,audit_id
          from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
          if not found then raise exception 'Invalid context'; end if;
          return new;
        end $$;
        alter function audit_case_review() owner to twerz_schema;
        revoke all on function audit_case_review() from public;
        create trigger case_audit after insert on case_reviews for each row execute function audit_case_review();
        """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from case_reviews) then raise exception 'Preserve case reviews'; end if;
    end $$;
    drop function case_contact_revision(uuid,uuid);
    drop table case_reviews;
    drop function audit_case_review();
    """)
