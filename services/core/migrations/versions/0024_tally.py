"""Synthetic local Tally enrolment. Never store bearer values."""

from alembic import op

revision = "0024"
down_revision = "0023"

SIGNATURE = "tally_step(uuid,text,text,uuid,bigint,text,text,text,timestamptz)"


def upgrade() -> None:
    op.execute("""
    create table tally_devices(
      bid uuid primary key, actor uuid not null, membership_version bigint not null,
      company text not null check(company in ('fixture-a','fixture-b')),
      version bigint not null, state text not null check(state in ('pending','paired','revoked','changed')),
      capability text unique, expires timestamptz, contact timestamptz,
      foreign key(bid,actor) references memberships
    );
    create table tally_actions(
      bid uuid references tally_devices, request_id uuid, fingerprint text not null,
      version bigint not null, primary key(bid,request_id)
    );
    alter table tally_devices owner to twerz_schema;
    alter table tally_actions owner to twerz_schema;
    alter table tally_devices enable row level security;
    alter table tally_actions enable row level security;
    revoke all on tally_devices,tally_actions from public,twerz_runtime,twerz_identity,twerz_worker;
    create policy owner_read on tally_devices for select to twerz_runtime
      using(current_role_for(bid)='owner');
    grant select(bid,company,version,state,expires,contact) on tally_devices to twerz_runtime;

    create function tally_step(target uuid, source text, intent text, req uuid, expected bigint,
       proof text, replacement text, fp text, at_time timestamptz) returns text
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare d tally_devices; prev tally_actions; who uuid; mv bigint; v bigint;
      owner_op boolean := intent in ('issue','revoke');
    begin
      if current_database() !~ '^twerz_(local|test_[0-9a-f]{32})$' then return 'denied'; end if;
      if owner_op then
        if current_role_for(target) is distinct from 'owner' then return 'denied'; end if;
        who := books_actor();
      else
        select t.actor into who from tally_devices t where t.capability=proof and t.bid=target;
        if who is null then return 'denied'; end if;
      end if;
      select m.version into mv from memberships m join users u on u.id=m.uid
        where m.uid=who and m.bid=target and m.active and m.role='owner'
        and u.issuer='local-fixture' for share of m;
      if not found or exists(select from access_terms where bid=target) then return 'denied'; end if;
      perform pg_advisory_xact_lock(hashtextextended('tally/'||target::text,0));
      select * into d from tally_devices where bid=target for update;
      v := coalesce(d.version,0);
      if not owner_op then
        if proof is null or d.capability is distinct from proof or d.actor<>who
          or d.membership_version<>mv then return 'denied'; end if;
        if intent='pair' then
          if d.state<>'pending' or d.expires<=at_time or d.company<>source then return 'denied'; end if;
        elsif intent='contact' and d.state='paired' then
          if d.company<>source then intent:='changed'; end if;
        else return 'denied'; end if;
      end if;
      select * into prev from tally_actions where bid=target and request_id=req;
      if found then
        if prev.fingerprint=fp and prev.version=v then return 'replay'; end if;
        return 'conflict';
      end if;
      if owner_op and expected is distinct from v then return 'conflict'; end if;
      if intent<>'contact' then v:=v+1; end if;
      if intent='issue' then
        if d.state='paired' then return 'conflict'; end if;
        insert into tally_devices values(target,who,mv,source,v,'pending',replacement,
           at_time+interval '5 minutes',null)
        on conflict(bid) do update set actor=who,membership_version=mv,company=source,
          version=v,state='pending',capability=replacement,expires=excluded.expires,contact=null;
      elsif intent='pair' then
        update tally_devices set state='paired',version=v,capability=replacement,
          expires=null,contact=greatest(contact,at_time) where bid=target;
      elsif intent='contact' then
        update tally_devices set contact=greatest(contact,at_time) where bid=target;
      else
        if d.company is distinct from source and intent='revoke' then return 'conflict'; end if;
        update tally_devices set state=case when intent='changed' then 'changed' else 'revoked' end,
          version=v,capability=null,expires=null where bid=target;
      end if;
      insert into tally_actions values(target,req,fp,v);
      insert into audit_events(bid,actor,db_actor,event,version,reason,occurred_at)
        values(target,case when owner_op then who end,case when not owner_op then 'tally_device' end,
          'tally_'||intent,v,'Synthetic connector',at_time);
      return intent;
    end $$;
    """)
    op.execute(f"alter function {SIGNATURE} owner to twerz_schema")
    op.execute(f"revoke all on function {SIGNATURE} from public")
    op.execute(f"grant execute on function {SIGNATURE} to twerz_runtime")


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from tally_devices) then
        raise exception 'Keep Tally history. Disable access and retain 0024.';
      end if;
    end $$;
    """)
    op.execute(f"drop function {SIGNATURE}")
    op.execute("drop table tally_actions,tally_devices")
