"""Frozen opening group and private case packages."""

from alembic import op

revision = "0013"
down_revision = "0012"


def upgrade() -> None:
    op.execute("""
    create table result_openings(
      bid uuid primary key, actor uuid not null default books_actor(), id uuid not null,
      cutoff timestamptz not null, version bigint not null, items jsonb not null,
      foreign key(bid,actor) references memberships);
    create table case_packages(
      bid uuid, id uuid, actor uuid not null default books_actor(), invoice uuid not null,
      version bigint not null, cutoff timestamptz not null, membership_version bigint not null,
      snapshot jsonb, artifact bytea, expires timestamptz not null check(expires=cutoff+interval '168 hours'),
      state text not null default 'queued', failures integer not null default 0, retry_at timestamptz,
      claim_xid xid8,
      primary key(bid,id), foreign key(bid,actor) references memberships,
      foreign key(bid,invoice) references invoices);
    create index pending_packages on case_packages(cutoff) where state='queued';
    create index expiring_packages on case_packages(expires) where state in ('ready','queued');
    create table package_tickets(
      bid uuid, id uuid, package uuid not null, actor uuid not null default books_actor(),
      expires timestamptz not null, primary key(bid,id),
      foreign key(bid,package) references case_packages, foreign key(bid,actor) references memberships);
    alter table result_openings owner to twerz_schema;
    alter table case_packages owner to twerz_schema;
    alter table package_tickets owner to twerz_schema;
    alter table result_openings enable row level security;
    alter table case_packages enable row level security;
    alter table package_tickets enable row level security;
    create policy opening_owner on result_openings using(current_role_for(bid)='owner')
      with check(current_role_for(bid)='owner' and actor=books_actor());
    create policy package_owner on case_packages using(current_role_for(bid)='owner' and actor=books_actor()
      and exists(select from memberships m where m.bid=case_packages.bid and m.uid=books_actor()
        and m.active and m.version=membership_version));
    create policy ticket_owner on package_tickets using(current_role_for(bid)='owner' and actor=books_actor());
    grant select,insert on result_openings to twerz_runtime;
    grant select(bid,id,actor,invoice,version,cutoff,expires,state,membership_version),
      insert(bid,id,invoice,version,cutoff,expires,snapshot,membership_version) on case_packages to twerz_runtime;
    grant insert on package_tickets to twerz_runtime;

    create function record_result() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,actor,event,reason)
      values(new.bid,new.actor,tg_argv[0],new.id::text);
      return new;
    end $$;
    create trigger opening_audit after insert on result_openings for each row execute function record_result('opening_frozen');
    create trigger package_audit after insert on case_packages for each row execute function record_result('export_requested');
    create trigger ticket_audit after insert on package_tickets for each row execute function record_result('export_ticket');

    create function expire_packages(t timestamptz) returns void
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare p record;
    begin
      delete from package_tickets where expires<=t;
      for p in select bid,id from case_packages where state in ('ready','queued') and expires<=t limit 20 for update skip locked loop
        update case_packages set snapshot=null,artifact=null,state='expired' where bid=p.bid and id=p.id;
        insert into audit_events(bid,db_actor,event,reason) values(p.bid,session_user,'export_expired',p.id::text);
      end loop;
    end $$;

    create function next_package(t timestamptz) returns table(business uuid,job uuid,payload jsonb)
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare p case_packages;
    begin
      select * into p from case_packages where state='queued' and expires>t and (retry_at is null or retry_at<=t)
        order by cutoff limit 1 for update skip locked;
      if not found then return; end if;
      if not exists(select from memberships where bid=p.bid and uid=p.actor and active and role='owner' and version=p.membership_version) then
        update case_packages set snapshot=null,state='denied' where bid=p.bid and id=p.id;
        insert into audit_events(bid,db_actor,event,reason) values(p.bid,session_user,'export_denied',p.id::text);
        return;
      end if;
      update case_packages set claim_xid=pg_current_xact_id() where bid=p.bid and id=p.id;
      return query select p.bid,p.id,p.snapshot;
    end $$;

    create function package_files(b uuid,k uuid) returns table(doc uuid,content bytea,corrections jsonb)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select f.document,f.content,(select jsonb_agg(s.entry order by v.seq) from issue_scans s
        join issue_events v on (v.bid,v.request_id)=(s.bid,s.event)
        where s.bid=b and s.document=f.document and v.action='preview' and (p.snapshot->'events') ? v.request_id::text)
      from case_packages p join issue_events e on (p.bid,p.invoice)=(e.bid,e.invoice)
      join issue_proofs f on (f.bid,f.document)=(e.bid,e.request_id)
      join memberships m on (p.bid,p.actor)=(m.bid,m.uid)
      where p.bid=b and p.id=k and p.state='queued' and m.active and m.role='owner' and m.version=p.membership_version
      and p.claim_xid=pg_current_xact_id() and (p.snapshot->'events') ? e.request_id::text
    $$;

    create function finish_package(b uuid,k uuid,data bytea,t timestamptz) returns void
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare outcome text;
    begin
      perform 1 from memberships m join case_packages p on (p.bid,p.actor)=(m.bid,m.uid)
        where p.bid=b and p.id=k and m.active and m.role='owner' and m.version=p.membership_version for share of m;
      if not found then outcome='denied'; data=null;
      elsif data is null then outcome='failed'; else outcome='ready'; end if;
      if exists(select from case_packages where bid=b and id=k and expires<=t) then
        outcome='expired'; data=null;
      end if;
      update case_packages set artifact=data,snapshot=null,state=outcome
        where bid=b and id=k and state='queued' and claim_xid=pg_current_xact_id();
      if not found then raise exception 'Invalid job'; end if;
      insert into audit_events(bid,db_actor,event,reason) values(b,session_user,'export_'||outcome,k::text);
    end $$;

    create function retry_package(b uuid,k uuid,t timestamptz) returns void
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare terminal boolean;
    begin
      update case_packages set failures=failures+1,retry_at=t+interval '1 minute'
        where bid=b and id=k and state='queued' and claim_xid=pg_current_xact_id()
        returning failures>=3 or expires<=t into terminal;
      if not found then raise exception 'Invalid job'; end if;
      if terminal then
        perform finish_package(b,k,null,t);
      else
        insert into audit_events(bid,db_actor,event,reason) values(b,session_user,'export_retry',k::text);
      end if;
    end $$;

    create function download_package(b uuid,k uuid,t timestamptz) returns bytea
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare p case_packages;
    begin
      select x.* into p from case_packages x join package_tickets g on (x.bid,x.id,x.actor)=(g.bid,g.package,g.actor)
      join memberships m on (m.bid,m.uid)=(x.bid,x.actor)
      where g.bid=b and g.id=k and g.expires>t and x.expires>t and x.state='ready'
        and x.actor=books_actor() and current_role_for(b)='owner' and m.version=x.membership_version and m.active and m.role='owner'
      for share of m,x;
      if not found then return null; end if;
      delete from package_tickets where bid=b and id=k;
      if not found then return null; end if;
      insert into audit_events(bid,actor,event,reason) values(b,p.actor,'export_download',p.id::text);
      return p.artifact;
    end $$;
    """)
    for signature in (
        "record_result()",
        "expire_packages(timestamptz)",
        "retry_package(uuid,uuid,timestamptz)",
        "next_package(timestamptz)",
        "package_files(uuid,uuid)",
        "finish_package(uuid,uuid,bytea,timestamptz)",
        "download_package(uuid,uuid,timestamptz)",
    ):
        op.execute(
            f"alter function {signature} owner to twerz_schema; revoke all on function {signature} from public"
        )
        if not signature.startswith("record"):
            role = (
                "twerz_runtime" if signature.startswith("download") else "twerz_worker"
            )
            op.execute(f"grant execute on function {signature} to {role}")


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from case_packages) or exists(select from result_openings)
      then raise exception 'Preserve results history'; end if; end $$;
    drop function download_package, retry_package, finish_package, package_files, next_package, expire_packages;
    drop table package_tickets, case_packages, result_openings;
    drop function record_result;
    """)
