"""Move a verified account in place without changing its UUID or factor handle."""

from alembic import op

revision = "0023"
down_revision = "0022"


def upgrade() -> None:
    op.execute("""
    create table account_transfers(
      ticket text primary key, uid uuid not null references users,
      legacy_sid text not null, expires timestamptz not null,
      binding text unique, target text, used_at timestamptz
    );
    create table transfer_history(
      id uuid primary key default gen_random_uuid(), uid uuid not null unique references users,
      old_issuer text not null, old_subject text not null, new_subject text not null unique,
      occurred_at timestamptz not null default clock_timestamp()
    );
    create table transfer_outbox(id uuid primary key references transfer_history);
    alter table account_transfers owner to twerz_schema;
    alter table transfer_history owner to twerz_schema;
    alter table transfer_outbox owner to twerz_schema;
    revoke all on account_transfers,transfer_history,transfer_outbox from public,twerz_identity,twerz_runtime,twerz_worker;

    create function direct_primary(p text,a text,b text,t text) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare g constant text := 'https://accounts.google.com'; old users; x account_transfers;
    begin
      perform pg_advisory_xact_lock(hashtextextended(p,42));
      if t='' then
        if not exists(select from users where issuer=g and subject=p) and exists(
          select from users u where u.issuer not in (g,'local-fixture') and (
            exists(select from registrations r where r.uid=u.id and r.address=a)
            or exists(select from sessions s where s.uid=u.id and lower(s.email)=a)
          )
        ) then return false; end if;
        perform pending_login(g,p,b,a);
        return true;
      end if;
      select * into x from account_transfers where ticket=t and binding is null
        and expires>clock_timestamp() for update;
      if not found or exists(select from users where issuer=g and subject=p)
        or exists(select from login_factors where issuer=g and principal=p)
        then return false; end if;
      select u.* into old from users u join sessions s on u.id=s.uid
        where s.sid=x.legacy_sid and s.uid=x.uid and s.mfa and lower(s.email)=a
        and s.expires>clock_timestamp() and u.issuer not in (g,'local-fixture') for update of u,s;
      if not found or not has_factor(old.issuer,old.subject) then return false; end if;
      update account_transfers set binding=b,target=p where ticket=t;
      perform pending_login(old.issuer,old.subject,b,a);
      return true;
    end $$;

    create function bound_transfer(b text) returns boolean
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select exists(select from account_transfers where binding=b and expires>clock_timestamp() and used_at is null)
    $$;

    create function finish_transfer(b text) returns text
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare g constant text := 'https://accounts.google.com'; old users; x account_transfers; event_id uuid;
    begin
      select * into x from account_transfers where binding=b and used_at is null
        and expires>clock_timestamp() for update;
      if not found then return null; end if;
      perform pg_advisory_xact_lock(hashtextextended(x.target,42));
      select u.* into old from users u join sessions s on s.uid=u.id
        where u.id=x.uid and s.sid=x.legacy_sid and s.mfa and s.expires>clock_timestamp()
        and u.issuer not in (g,'local-fixture') for update of u,s;
      if not found or exists(select from login_factors where issuer=g and principal=x.target)
         or exists(select from users where issuer=g and subject=x.target)
         then return null; end if;
      update login_factors set issuer=g, principal=x.target where issuer=old.issuer
        and principal=old.subject and binding=b and enrolled is not null and expires>clock_timestamp();
      if not found then return null; end if;
      delete from sessions where uid=old.id;
      update users set issuer=g,subject=x.target where id=old.id;
      update account_transfers set used_at=clock_timestamp() where uid=old.id;
      insert into transfer_history(uid,old_issuer,old_subject,new_subject)
        values(old.id,old.issuer,old.subject,x.target) returning id into event_id;
      insert into transfer_outbox values(event_id);
      return x.target;
    end $$;
    """)
    for signature in (
        "direct_primary(text,text,text,text)",
        "bound_transfer(text)",
        "finish_transfer(text)",
    ):
        op.execute(f"""
            alter function {signature} owner to twerz_schema;
            revoke all on function {signature} from public;
            grant execute on function {signature} to twerz_identity;
        """)


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from transfer_history) or exists(
      select from login_factors where issuer='https://accounts.google.com'
    ) then raise exception 'Preserve direct sign-in history and restore the matching backup'; end if; end $$;
    drop function finish_transfer(text),bound_transfer(text),direct_primary(text,text,text,text);
    drop table transfer_outbox,transfer_history,account_transfers;
    """)
