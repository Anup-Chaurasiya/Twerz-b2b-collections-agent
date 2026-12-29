"""Restricted administration directory, audit comparisons and guarded grants."""

from alembic import op

revision = "0020"
down_revision = "0019"

SETTER = "set_access(uuid,bigint,uuid,text,timestamptz,text,text)"
FUNCTIONS = (
    "platform_overview()",
    "platform_directory(uuid)",
    "platform_history(uuid,integer)",
    "platform_basis(uuid,bigint,uuid)",
    "platform_queue(uuid,text,integer)",
    "platform_change(uuid,bigint,uuid,text,timestamptz,text,text)",
)


def upgrade() -> None:
    op.execute(f"revoke execute on function {SETTER} from twerz_runtime")
    op.execute("""
    -- Role changes have no business owner or tenant. Keep their maintenance
    -- history separate from customer-visible access events.
    create table platform_role_events(
      id uuid primary key default gen_random_uuid(), uid uuid not null references users,
      operation text not null check(operation in ('grant','revoke')),
      changed_at timestamptz not null default clock_timestamp(),
      operator_name text not null default session_user, reason text not null
    );
    alter table platform_role_events owner to twerz_schema;
    alter table platform_role_events enable row level security;
    create function record_platform_role() returns trigger language plpgsql
    security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into platform_role_events(uid,operation,reason) values(
        case when tg_op='INSERT' then new.uid else old.uid end,
        case when tg_op='INSERT' then 'grant' else 'revoke' end,
        coalesce(nullif(current_setting('app.role_reason',true),''),'Database maintenance'));
      return null;
    end $$;
    alter function record_platform_role() owner to twerz_schema;
    revoke all on function record_platform_role() from public;
    create trigger log_platform_role after insert or delete on platform_admins
      for each row execute function record_platform_role();

    create index platform_open_requests on workspace_requests(opened, bid)
        where decision is null;

    create function platform_overview()
    returns table(administrator uuid, session_end timestamptz, open_requests bigint)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select s.uid,s.expires,(select count(*) from workspace_requests where decision is null)
      from sessions s join platform_admins p on p.uid=s.uid
      where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
    $$;

    -- Omit the owner's verified address and account ID from directory searches.
    -- Registration is the first term. Expiry is effective even before the worker runs.
    create function platform_directory(target uuid)
    returns table(bid uuid,name text,registered_at timestamptz,version bigint,
                  status text,until_at timestamptz,expiring boolean,
                  renewal_pending boolean,trial_eligible boolean,
                  owner_id uuid,owner_address text)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select b.bid,b.name,first_term.changed_at,t.version,
        case when t.until_at<=statement_timestamp() then 'expired' else t.kind end,
        t.until_at,coalesce(t.kind='trial' and t.until_at>statement_timestamp()
            and t.until_at<=statement_timestamp()+interval '168 hours',false),
        exists(select from workspace_requests w where w.bid=b.bid
            and w.category='renewal' and w.decision is null),
        case when t.kind='expired' then coalesce(prev.kind='trial',false) else t.kind='trial' end,
        case when target is not null then r.uid end,
        case when target is not null then r.address end
      from registrations r join businesses b using(bid)
      join access_terms first_term on first_term.bid=b.bid and first_term.version=1
      cross join lateral (select a.* from access_terms a where a.bid=b.bid
          order by a.version desc limit 1) t
      left join access_terms prev on prev.bid=b.bid and prev.version=t.version-1
      where (select platform from account_info()) and (target is null or b.bid=target)
    $$;

    create function platform_history(target uuid,skip_rows integer)
    returns table(version bigint,kind text,until_at timestamptz,changed_at timestamptz,
                  actor uuid,reason text,previous_kind text,previous_until timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select t.version,t.kind,t.until_at,t.changed_at,t.actor,t.reason,p.kind,p.until_at
      from access_terms t left join access_terms p on p.bid=t.bid and p.version=t.version-1
      where (select platform from account_info()) and t.bid=target
      order by t.version desc limit 30 offset skip_rows
    $$;

    -- Retrying a committed request uses its original expiry even across a
    -- date boundary or after the prior term has moved off the first page.
    create function platform_basis(target uuid,expected bigint,req uuid)
    returns table(until_at timestamptz,granted timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select t.until_at,a.until_at
      from access_terms t cross join platform_overview() p
      left join access_terms a on a.bid=t.bid and a.actor=p.administrator
          and a.request_id=req and a.expected_version=expected
      where t.bid=target and t.version=expected
    $$;

    create function platform_queue(target uuid,filter_by text,skip_rows integer)
    returns table(bid uuid,name text,ticket uuid,category text,message text,opened timestamptz,
       decision text,reply text,answered timestamptz,version bigint,until_at timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select w.bid,b.name,w.ticket,w.category,w.message,w.opened,w.decision,w.reply,w.answered,
        t.version,t.until_at
      from workspace_requests w join businesses b using(bid)
      cross join lateral (select a.version,a.until_at from access_terms a
        where a.bid=w.bid order by a.version desc limit 1) t
      where (select platform from account_info()) and (target is null or target=w.bid)
        and (filter_by='all' or (filter_by='closed' and w.decision is not null)
          or (w.decision is null and filter_by in ('open',w.category)))
      order by (w.decision is null) desc,
        case when w.decision is null then w.opened end,w.answered desc,w.bid,w.ticket
      limit 30 offset skip_rows
    $$;

    -- answer_request retains its internal permission to use set_access. Direct
    -- changes must serialize with both request submission and resolution.
    create function platform_change(target uuid,expected bigint,req uuid,operation text,
        finish timestamptz,why text,duration text) returns boolean language plpgsql
    security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; current_term access_terms; action text;
    begin
      select s.uid into who from sessions s join platform_admins p on p.uid=s.uid
        where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
        for share of p;
      if not found or operation not in ('activate','extend','approve') or btrim(why)=''
        then return false; end if;
      perform 1 from registrations where bid=target for update;
      if not found then return false; end if;
      if exists(select from workspace_requests where reviewer=who and decision_id=req)
        then return false; end if;
      action:=case when operation='approve' then 'extend' else operation end;
      if not exists(select from access_terms where actor=who and request_id=req) then
        if exists(select from workspace_requests where bid=target
            and category='renewal' and decision is null) then return false; end if;
        select * into strict current_term from access_terms where bid=target
          order by version desc limit 1;
        if current_term.version<>expected or finish is null then return false; end if;
        if operation='approve' and current_term.kind<>'pending' then return false; end if;
        -- Keep the 0019 custom trial approval path for existing clients.
        if operation='extend' and current_term.kind not in ('trial','pending') and
           not (current_term.kind='expired' and exists(select from access_terms
             where bid=target and version=expected-1 and kind='trial'))
           then return false; end if;
      end if;
      return set_access(target,expected,req,action,finish,why,duration);
    end $$;
    """)
    for signature in FUNCTIONS:
        op.execute(f"""
            alter function {signature} owner to twerz_schema;
            revoke all on function {signature} from public;
            grant execute on function {signature} to twerz_runtime
        """)


def downgrade() -> None:
    op.execute("""
      do $$ begin if exists(select from platform_role_events) then
        raise exception 'Preserve administrator history and restore a matching backup';
      end if; end $$;
      drop trigger log_platform_role on platform_admins;
      drop function record_platform_role();
      drop table platform_role_events;
    """)
    for signature in reversed(FUNCTIONS):
        op.execute(f"drop function {signature}")
    op.execute("drop index platform_open_requests")
    op.execute(f"grant execute on function {SETTER} to twerz_runtime")
