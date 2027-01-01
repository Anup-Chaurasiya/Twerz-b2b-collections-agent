"""Restricted first-owner issuance and reviewed customer factor replacement."""

from alembic import op

revision = "0028"
down_revision = "0027"


def upgrade() -> None:
    op.execute("""
    create function invite_first_owner(address text, proof text) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      perform pg_advisory_xact_lock(hashtextextended(lower(address),28));
      if exists(select from invitations where email=lower(address) and bid is null
          and used_at is null and expires>clock_timestamp()) then return false; end if;
      insert into invitations(token,email,role) values(proof,lower(address),'owner');
      return true;
    end $$;
    alter function invite_first_owner(text,text) owner to twerz_schema;
    revoke all on function invite_first_owner(text,text) from public;

    create table recovery_events(
      id uuid primary key default gen_random_uuid(), uid uuid not null references users,
      case_id uuid not null, binding text not null,
      event text not null check(event in ('approved','completed')),
      happened timestamptz not null default clock_timestamp(),
      operator_name text not null default session_user,
      unique(binding,event), unique(case_id,event)
    );
    create table recovery_outbox(id uuid primary key references recovery_events);
    alter table recovery_events owner to twerz_schema;
    alter table recovery_outbox owner to twerz_schema;
    revoke all on recovery_events,recovery_outbox from public,twerz_runtime,twerz_identity,twerz_worker;

    -- Approval is restricted to the independently authorised operator. A
    -- reference identifies one pending primary check, never a reusable grant.
    create function approve_recovery(target uuid, ref text, review uuid) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare b text; entry uuid;
    begin
      select f.binding into b from users u join login_factors f
        on (f.issuer,f.principal)=(u.issuer,u.subject)
        where u.id=target and u.issuer='https://accounts.google.com'
          and f.enrolled is not null and f.expires>clock_timestamp()
          and left(encode(sha256(convert_to(f.binding,'UTF8')),'hex'),24)=ref
        for update of f,u;
      if not found or exists(select from platform_admins where uid=target)
         or exists(select from platform_role_events where uid=target) then return false; end if;
      insert into recovery_events(uid,case_id,binding,event)
        values(target,review,b,'approved') on conflict do nothing returning id into entry;
      if not found then return false; end if;
      insert into recovery_outbox values(entry);
      update login_factors set pending=null where binding=b;
      delete from sessions where uid=target;
      return true;
    end $$;

    create function recovery_approved(finish boolean) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare approval recovery_events; entry uuid;
    begin
      select a.* into approval from recovery_events a join login_factors f on f.binding=a.binding
        join users u on u.id=a.uid and (u.issuer,u.subject)=(f.issuer,f.principal)
        where a.binding=current_setting('app.binding',true) and a.event='approved'
          and f.expires>clock_timestamp() and u.issuer='https://accounts.google.com'
          and not exists(select from recovery_events x where x.binding=a.binding and x.event='completed')
        for update of u;
      if not found or exists(select from platform_admins where uid=approval.uid)
         or exists(select from platform_role_events where uid=approval.uid) then return false; end if;
      if finish then
        insert into recovery_events(uid,case_id,binding,event)
          values(approval.uid,approval.case_id,approval.binding,'completed') returning id into entry;
        insert into recovery_outbox values(entry);
        delete from sessions where uid=approval.uid;
      end if;
      return true;
    end $$;
    alter function approve_recovery(uuid,text,uuid) owner to twerz_schema;
    alter function recovery_approved(boolean) owner to twerz_schema;
    revoke all on function approve_recovery(uuid,text,uuid), recovery_approved(boolean) from public;
    grant execute on function recovery_approved(boolean) to twerz_identity;
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from recovery_events)
      then raise exception 'Preserve recovery history and restore the matching backup';
    end if; end $$;
    drop function invite_first_owner(text,text), approve_recovery(uuid,text,uuid), recovery_approved(boolean);
    drop table recovery_outbox,recovery_events;
    """)
