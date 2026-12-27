"""Privileged hold on generated export copies. Access expiry is unchanged."""

from alembic import op

revision = "0014"
down_revision = "0013"


def expiry(predicate: str) -> None:
    op.execute(f"""
    create or replace function expire_packages(t timestamptz) returns void
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare p record;
    begin
      delete from package_tickets where expires<=t;
      for p in select bid,id from case_packages where state in ('ready','queued') and expires<=t
        {predicate} limit 20 for update skip locked loop
        update case_packages set snapshot=null,artifact=null,state='expired' where bid=p.bid and id=p.id;
        insert into audit_events(bid,db_actor,event,reason) values(p.bid,session_user,'export_expired',p.id::text);
      end loop;
    end $$;
    """)


def upgrade() -> None:
    op.execute("""
    grant select on alembic_version to twerz_runtime;
    select retry_at,claim_xid,failures from case_packages limit 0;
    alter table case_packages add column legal_hold boolean not null default false;
    create function record_hold() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if new.state <> 'ready' then raise exception 'Only completed copies'; end if;
      insert into audit_events(bid,db_actor,event,reason)
      values(new.bid,session_user,case when new.legal_hold then 'export_held' else 'export_released' end,new.id::text);
      return new;
    end $$;
    revoke all on function record_hold() from public;
    alter function record_hold() owner to twerz_schema;
    create trigger package_hold after update of legal_hold on case_packages
      for each row when(old.legal_hold <> new.legal_hold) execute function record_hold();
    """)
    expiry("and not legal_hold")


def downgrade() -> None:
    op.execute("""
    revoke select on alembic_version from twerz_runtime;
    lock table case_packages in access exclusive mode;
    do $$ begin if exists(select from case_packages where legal_hold)
    then raise exception 'Preserve held copies'; end if; end $$;
    drop trigger package_hold on case_packages;
    drop function record_hold();
    alter table case_packages drop column legal_hold;
    """)
    expiry("")
