"""Account-bound trials and private, append-only access terms."""

from alembic import op

revision = "0017"
down_revision = "0016"

FUNCTIONS = {
    "platform_terms(text,uuid,integer)": "twerz_runtime",
    "set_access(uuid,bigint,uuid,text,timestamptz,text,text)": "twerz_runtime",
    "account_info()": "twerz_runtime",
    "register_business(uuid,text,text)": "twerz_runtime",
    "terms_for_member()": "twerz_runtime",
    "record_term()": "",
    "can_process(uuid)": "",
    "expire_access()": "twerz_worker",
}

# Preserve the existing lease, recovery and publication logic. Refuse to migrate
# if a target function has drifted from the reviewed version.
GUARDS = [
    ("dispatch_work()", "and lease is null and due_at", "and can_process(bid) "),
    ("start_work(uuid)", "where lease=token and not paused", " and can_process(bid)"),
    (
        "publish_work(uuid,uuid,date,timestamptz,jsonb,numeric,integer)",
        "where lease=token;",
        " and can_process(bid)",
    ),
    (
        "next_package(timestamptz)",
        "where state='queued' and expires>t",
        " and can_process(bid)",
    ),
    (
        "finish_package(uuid,uuid,bytea,timestamptz)",
        "if not found then outcome='denied'",
        " or not can_process(b)",
    ),
]


def guards(reverse: bool = False) -> None:
    import sqlalchemy as sa

    c = op.get_bind()
    for signature, old, extra in GUARDS:
        sql = c.scalar(
            sa.text("select pg_get_functiondef(to_regprocedure(:sig))"),
            {"sig": signature},
        )
        if signature == "dispatch_work()":
            new = extra + old
        elif "outcome" in old:
            new = old.replace(" then", extra + " then")
        else:
            new = old.rstrip(";") + extra + (";" if old.endswith(";") else "")
        if reverse:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError("Unexpected definition: " + signature)
        c.exec_driver_sql(sql.replace(old, new).replace("%", "%%"))


def upgrade() -> None:
    op.execute("""
    -- Older sessions have no evidence of the specific second factor.
    delete from sessions where mfa;
    create table platform_admins(uid uuid primary key references users);
    create table registrations(
      bid uuid primary key references businesses, uid uuid not null references users,
      request_id uuid not null, address text not null, automatic boolean not null,
      unique(uid,request_id));
    create unique index trial_by_owner on registrations(uid) where automatic;
    create unique index trial_by_address on registrations(address) where automatic;
    create table access_terms(
      bid uuid references registrations, version bigint check(version>0),
      kind text not null check(kind in ('trial','pending','active','expired')),
      until_at timestamptz, changed_at timestamptz not null default clock_timestamp(),
      actor uuid references users, reason text not null, request_id uuid, period text, expected_version bigint,
      primary key(bid,version), unique(actor,request_id),
      check((kind='pending')=(until_at is null)));
    create function account_info() returns table(strong boolean, platform boolean)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select s.mfa,s.mfa and exists(select from platform_admins a where a.uid=s.uid)
      from sessions s where s.sid=current_setting('app.sid',true) and s.expires>clock_timestamp()
    $$;
    create function platform_terms(q text,target uuid,skip_rows integer)
    returns table(bid uuid,name text,version bigint,kind text,until_at timestamptz,
        changed_at timestamptz,actor uuid,reason text)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select b.bid,b.name,t.version,
        case when target is null and t.until_at<=clock_timestamp() then 'expired' else t.kind end,
        t.until_at,t.changed_at,t.actor,t.reason
      from businesses b cross join lateral
        (select * from access_terms a where a.bid=b.bid order by a.version desc
          limit case when target is null then 1 else 30 end offset case when target is null then 0 else skip_rows end) t
      where (select platform from account_info()) and
        (case when target is null then strpos(lower(b.name),lower(q))>0 or b.bid::text=q else b.bid=target end)
      order by b.name,b.bid,t.version desc limit 30 offset case when target is null then skip_rows else 0 end
    $$;
    create function set_access(target uuid,expected bigint,req uuid,operation text,
        finish timestamptz,why text,duration text) returns boolean language plpgsql
    security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; prior access_terms; desired text; n bigint;
    begin
      select s.uid into who from sessions s join platform_admins a on s.uid=a.uid
        where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
        for share of a;
      if not found or operation not in ('activate','extend') or btrim(why)='' then return false; end if;
      perform 1 from registrations where bid=target for update;
      if not found then return false; end if;
      desired:=case when operation='activate' then 'active' else 'trial' end;
      select * into prior from access_terms where actor=who and request_id=req;
      if found then
        return prior.bid=target and prior.kind=desired and prior.reason=why
          and prior.period=duration and prior.expected_version=expected;
      end if;
      select * into strict prior from access_terms where bid=target order by version desc limit 1;
      if prior.version<>expected or finish<=clock_timestamp() or finish<=prior.until_at then return false; end if;
      n:=prior.version;
      if prior.kind in ('active','trial') and prior.until_at<=clock_timestamp() then
        n:=n+1;
        insert into access_terms(bid,version,kind,until_at,reason)
          values(target,n,'expired',prior.until_at,'Access period ended');
      end if;
      insert into access_terms(bid,version,kind,until_at,actor,reason,request_id,period,expected_version)
        values(target,n+1,desired,finish,who,why,req,duration,expected);
      return true;
    end $$;
    create function record_term() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into audit_events(bid,db_actor,event,version,reason)
        values(new.bid,coalesce(new.actor::text,'system'),'access_'||new.kind,new.version,'workspace access');
      return new;
    end $$;
    create trigger term_audit after insert on access_terms for each row execute function record_term();
    create function register_business(req uuid,company text,lang text) returns uuid
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare s sessions; target uuid; eligible boolean;
    begin
      select * into s from sessions where sid=current_setting('app.sid',true)
        and expires>clock_timestamp() and mfa for update;
      if not found or btrim(company)='' or btrim(lang)='' then return null; end if;
      perform 1 from users where id=s.uid for update;
      perform pg_advisory_xact_lock(hashtextextended(lower(s.email),17));
      select r.bid into target from registrations r where uid=s.uid and request_id=req;
      if found then
        return (select bid from businesses where bid=target and name=company and language=lang);
      end if;
      eligible:=not exists(select from registrations where automatic and
          (uid=s.uid or address=lower(s.email)))
          and not exists(select from memberships where uid=s.uid and role='owner');
      insert into businesses(name,language) values(company,lang) returning bid into target;
      insert into memberships(bid,uid,role) values(target,s.uid,'owner');
      -- The membership event also initializes the Today queue via the outbox.
      insert into audit_events(bid,actor,event,target_uid,assigned_role,reason)
        values(target,s.uid,'joined',s.uid,'owner','Owner registration');
      insert into registrations values(target,s.uid,req,lower(s.email),eligible);
      insert into access_terms(bid,version,kind,until_at,actor,reason)
        values(target,1,case when eligible then 'trial' else 'pending' end,
          case when eligible then clock_timestamp()+interval '336 hours' end,s.uid,'Registration');
      return target;
    end $$;
    create function terms_for_member() returns table(business uuid,status text,ends timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select c.bid,case when t.until_at<=clock_timestamp() then 'expired' else t.kind end,t.until_at
      from choices() c cross join lateral
        (select * from access_terms where bid=c.bid order by version desc limit 1) t
    $$;
    create function can_process(target uuid) returns boolean language sql security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select not exists(select from (select * from access_terms where bid=target
        order by version desc limit 1) t where until_at is null or until_at<=clock_timestamp())
    $$;
    create function expire_access() returns void language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into access_terms(bid,version,kind,until_at,reason)
        select r.bid,t.version+1,'expired',t.until_at,'Access period ended'
        from registrations r cross join lateral
        (select * from access_terms where bid=r.bid order by version desc limit 1) t
        where t.kind in ('trial','active') and t.until_at<=clock_timestamp()
        limit 50 for update of r skip locked on conflict do nothing;
    end $$;
    """)
    for table in ("platform_admins", "registrations", "access_terms"):
        op.execute(
            f"alter table {table} owner to twerz_schema; alter table {table} enable row level security"
        )
    for sig, role in FUNCTIONS.items():
        op.execute(
            f"alter function {sig} owner to twerz_schema; revoke all on function {sig} from public"
        )
        if role:
            op.execute(f"grant execute on function {sig} to {role}")
    guards()


def downgrade() -> None:
    op.execute("""do $$ begin if exists(select from registrations) or exists(select from platform_admins)
        then raise exception 'Restore pre-registration backup to preserve access history'; end if; end $$""")
    guards(True)
    op.execute("drop trigger term_audit on access_terms")
    for sig in FUNCTIONS:
        op.execute(f"drop function {sig}")
    op.execute("drop table access_terms,registrations,platform_admins")
