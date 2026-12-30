"""Durable synthetic source pages. Confirmed import actions are the watermark."""

from alembic import op

revision = "0025"
down_revision = "0024"


def upgrade() -> None:
    op.execute("""
    create function tally_bound(target uuid, generation bigint, as_at timestamptz)
    returns text language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare source text;
    begin
      if current_database() !~ '^twerz_(local|test_[0-9a-f]{32})$'
         or current_role_for(target) is distinct from 'owner' then return null; end if;
      perform pg_advisory_xact_lock(hashtextextended('tally/'||target::text,0));
      select d.company into source from tally_devices d
        join memberships m on (m.bid,m.uid)=(d.bid,d.actor)
        join users u on u.id=m.uid
        where d.bid=target and d.version=generation and d.state='paired'
          and d.actor=books_actor() and m.active and m.role='owner'
          and m.version=d.membership_version and u.issuer='local-fixture'
          and d.contact>as_at-interval '5 minutes' and d.contact<=as_at
          and not exists(select from access_terms where bid=target)
        for share of d,m;
      return source;
    end $$;
    alter function tally_bound(uuid,bigint,timestamptz) owner to twerz_schema;
    revoke all on function tally_bound(uuid,bigint,timestamptz) from public;
    grant execute on function tally_bound(uuid,bigint,timestamptz) to twerz_runtime;

    create table tally_pages(
      bid uuid references tally_devices, device bigint, source text not null,
      revision integer check(revision between 1 and 5), part integer check(part between 0 and 49),
      source_hash text not null, checksum text not null, payload text not null,
      actor uuid not null default books_actor(), staged_at timestamptz not null,
      primary key(bid,device,revision,part), foreign key(bid,actor) references memberships,
      check(octet_length(payload)<=65536)
    );
    alter table tally_pages owner to twerz_schema;
    alter table tally_pages enable row level security;
    revoke all on tally_pages from public,twerz_runtime,twerz_identity,twerz_worker;
    grant select,insert on tally_pages to twerz_runtime;
    create policy tally_read on tally_pages for select to twerz_runtime
      using(current_role_for(bid)='owner' and actor=books_actor());
    create policy tally_write on tally_pages for insert to twerz_runtime
      with check(actor=books_actor() and source=tally_bound(bid,device,staged_at));
    create function audit_tally_page() returns trigger language plpgsql security definer
      set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,version,reason,occurred_at)
        values(new.bid,new.actor,'tally_page',new.device,
          'Revision '||new.revision||' page '||new.part,new.staged_at);
      return new;
    end $$;
    alter function audit_tally_page() owner to twerz_schema;
    revoke all on function audit_tally_page() from public;
    create trigger tally_page_audit after insert on tally_pages for each row execute function audit_tally_page();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from tally_pages) or exists(select from import_batches where layout='tally-v1')
      then raise exception 'Preserve Tally page and import history'; end if;
    end $$;
    drop table tally_pages;
    drop function audit_tally_page(),tally_bound(uuid,bigint,timestamptz);
    """)
