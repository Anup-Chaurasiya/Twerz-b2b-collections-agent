"""Account factors and short-lived, browser-bound primary authentication."""

from alembic import op

revision = "0018"
down_revision = "0017"


def upgrade() -> None:
    op.execute("""
    create table login_factors(
      issuer text, principal text, handle uuid unique not null default gen_random_uuid(),
      binding text unique, expires timestamptz, address text,
      enrolled text check(enrolled in ('passkey','totp')),
      credential text unique, material text, counter bigint not null default -1,
      pending text, failures integer not null default 0, blocked_until timestamptz,
      primary key(issuer,principal)
    );
    create table factor_events(
      handle uuid not null references login_factors(handle),
      happened timestamptz not null default clock_timestamp(),
      event text not null check(event in ('enrolled','verified','failed','cancelled'))
    );
    alter table login_factors owner to twerz_schema;
    alter table factor_events owner to twerz_schema;
    alter table login_factors enable row level security;
    alter table factor_events enable row level security;
    create policy bound_login on login_factors for select to twerz_identity
      using(binding=current_setting('app.binding',true) and expires>clock_timestamp());
    create policy change_login on login_factors for update to twerz_identity
      using(binding=current_setting('app.binding',true) and expires>clock_timestamp())
      with check(binding is null or binding=current_setting('app.binding',true));
    grant select,update(enrolled,credential,material,counter,pending,failures,blocked_until)
      on login_factors to twerz_identity;
    create function has_factor(i text,p text) returns boolean
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select exists(select from login_factors where issuer=i and principal=p and enrolled is not null)
    $$;
    create function pending_login(i text,p text,b text,a text) returns void
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      insert into login_factors(issuer,principal,binding,address,expires)
        values(i,p,b,a,clock_timestamp()+interval '5 minutes')
        on conflict(issuer,principal) do update set binding=b,address=a,pending=null,
          expires=excluded.expires
    $$;
    create function factor_event(b text,e text) returns void
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare h uuid;
    begin
      select handle into strict h from login_factors where binding=b and expires>clock_timestamp() for update;
      insert into factor_events(handle,event) values(h,e);
      if e!='failed' then
        update login_factors set binding=null,expires=null,address=null,pending=null where handle=h;
      end if;
    end $$;
    """)
    for signature in (
        "pending_login(text,text,text,text)",
        "factor_event(text,text)",
        "has_factor(text,text)",
    ):
        op.execute(f"""
        alter function {signature} owner to twerz_schema;
        revoke all on function {signature} from public;
        grant execute on function {signature} to twerz_identity
        """)


def downgrade() -> None:
    op.execute("""
    do $$ begin if exists(select from login_factors)
      then raise exception 'Preserve authentication records and restore a matching backup';
    end if; end $$;
    drop function pending_login(text,text,text,text),factor_event(text,text),has_factor(text,text);
    drop table factor_events,login_factors;
    """)
