"""Queue physical deletion only after an unheld export expires."""

from alembic import op

revision = "0015"
down_revision = "0014a"


def upgrade() -> None:
    op.execute("""
    create function reserve_export(b uuid,k uuid,t timestamptz) returns text
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      update case_packages set retry_at=t+interval '2 minutes'
        where bid=b and id=k and state='queued' and claim_xid=pg_current_xact_id()
        returning claim_xid::text
    $$;
    create function resume_export(b uuid,k uuid,token text) returns boolean
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      update case_packages set claim_xid=pg_current_xact_id()
        where bid=b and id=k and state='queued' and claim_xid::text=token returning true
    $$;
    alter function reserve_export(uuid,uuid,timestamptz) owner to twerz_schema;
    alter function resume_export(uuid,uuid,text) owner to twerz_schema;
    revoke all on function reserve_export(uuid,uuid,timestamptz),resume_export(uuid,uuid,text) from public;
    grant execute on function reserve_export(uuid,uuid,timestamptz),resume_export(uuid,uuid,text) to twerz_worker;
    create function preview_export(b uuid,k uuid,t timestamptz) returns bytea
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select x.artifact from case_packages x join package_tickets g
        on (x.bid,x.id,x.actor)=(g.bid,g.package,g.actor)
      join memberships m on (m.bid,m.uid)=(x.bid,x.actor)
      where g.bid=b and g.id=k and g.expires>t and x.expires>t and x.state='ready'
        and x.actor=books_actor() and current_role_for(b)='owner'
        and m.version=x.membership_version and m.active and m.role='owner'
    $$;
    alter function preview_export(uuid,uuid,timestamptz) owner to twerz_schema;
    revoke all on function preview_export(uuid,uuid,timestamptz) from public;
    grant execute on function preview_export(uuid,uuid,timestamptz) to twerz_runtime;
    create table object_cleanup(bid uuid, id uuid, ref bytea not null,
      failures integer not null default 0, retry_at timestamptz, primary key(bid,id));
    alter table object_cleanup owner to twerz_schema;
    grant select,delete,update(failures,retry_at) on object_cleanup to twerz_worker;
    create function queue_object_cleanup() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if old.legal_hold then raise exception 'Held'; end if;
      insert into object_cleanup(bid,id,ref) values(old.bid,old.id,old.artifact);
      return new;
    end $$;
    alter function queue_object_cleanup() owner to twerz_schema;
    revoke all on function queue_object_cleanup() from public;
    create trigger expired_object after update of state on case_packages
      for each row when(new.state='expired' and substring(old.artifact from 1 for 5)=convert_to('TW15:','UTF8'))
      execute function queue_object_cleanup();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from object_cleanup)
      or exists(select from issue_proofs where substring(content from 1 for 5)=convert_to('TW15:','UTF8'))
      or exists(select from case_packages where substring(artifact from 1 for 5)=convert_to('TW15:','UTF8'))
      then raise exception 'Restore object bytes before downgrade'; end if; end $$;
    drop function preview_export(uuid,uuid,timestamptz);
    drop function reserve_export(uuid,uuid,timestamptz),resume_export(uuid,uuid,text);
    drop trigger expired_object on case_packages;
    drop function queue_object_cleanup();
    drop table object_cleanup;
    """)
