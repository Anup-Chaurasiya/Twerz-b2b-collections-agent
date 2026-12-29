"""Owner registration review and private access requests."""

from alembic import op

revision = "0019"
down_revision = "0018"

FUNCTIONS = (
    "registration_review(text)",
    "register_reviewed(uuid,text,text,uuid[])",
    "access_requests(uuid,integer)",
    "submit_request(uuid,uuid,text,text)",
    "answer_request(uuid,uuid,uuid,text,text,bigint,integer,timestamptz)",
)


def upgrade() -> None:
    op.execute("""
    revoke execute on function register_business(uuid,text,text) from twerz_runtime;
    create function registration_review(company text)
    returns table(eligible boolean, matches uuid[]) language sql security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select not exists(select from registrations r where r.automatic
                 and (r.uid=s.uid or r.address=lower(s.email)))
             and not exists(select from memberships m where m.uid=s.uid and m.role='owner'),
        array(select c.bid from choices() c where c.role='owner'
          and lower(btrim(regexp_replace(c.name,'[[:space:]]+',' ','g'))) =
              lower(btrim(regexp_replace(company,'[[:space:]]+',' ','g'))) order by c.bid)
      from sessions s where s.sid=current_setting('app.sid',true)
        and s.mfa and s.expires>clock_timestamp()
    $$;
    create function register_reviewed(req uuid,company text,lang text,confirmed uuid[])
    returns uuid language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid;
    begin
      select uid into who from sessions where sid=current_setting('app.sid',true)
        and mfa and expires>clock_timestamp() for update;
      if not found then return null; end if;
      perform 1 from users where id=who for update;
      if not exists(select from registrations where uid=who and request_id=req)
         and confirmed is distinct from (select matches from registration_review(company))
      then return null; end if;
      return register_business(req,company,lang);
    end $$;

    create table workspace_requests(
      bid uuid references registrations, ticket uuid, owner_id uuid not null references users,
      category text not null check(category in ('renewal','support')),
      message text not null check(length(message) between 1 and 1000),
      opened timestamptz not null default clock_timestamp(),
      decision text check(decision in ('approved','declined','resolved')),
      reply text, reviewer uuid references users, answered timestamptz,
      decision_id uuid, term_version bigint, months integer,
      primary key(bid,ticket), unique(reviewer,decision_id));
    create unique index one_pending_renewal on workspace_requests(bid)
      where category='renewal' and decision is null;
    alter table workspace_requests owner to twerz_schema;
    alter table workspace_requests enable row level security;

    create function access_requests(target uuid,skip_rows integer)
    returns table(bid uuid,name text,ticket uuid,category text,message text,opened timestamptz,
       decision text,reply text,answered timestamptz,version bigint,until_at timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select w.bid,b.name,w.ticket,w.category,w.message,w.opened,w.decision,w.reply,w.answered,
        t.version,t.until_at
      from workspace_requests w join businesses b using(bid)
      cross join lateral (select a.version,a.until_at from access_terms a
        where a.bid=w.bid order by a.version desc limit 1) t
      where case when target is null then (select platform from account_info())
        else w.bid=target and current_role_for(target)='owner' end
      order by (w.decision is null) desc,w.opened desc,w.ticket limit 30 offset skip_rows
    $$;

    create function submit_request(target uuid,req uuid,kind text,body text)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; prior workspace_requests;
    begin
      if current_role_for(target) is distinct from 'owner' or btrim(body)='' then return false; end if;
      select s.uid into who from sessions s join memberships m on m.uid=s.uid
        where s.sid=current_setting('app.sid',true) and m.bid=target and m.active
        and m.role='owner' and s.mfa and s.expires>clock_timestamp() for share of m;
      if not found then return false; end if;
      perform 1 from registrations where bid=target for update;
      if not found then return false; end if;
      select * into prior from workspace_requests where bid=target and ticket=req;
      if found then return prior.owner_id=who and prior.category=kind and prior.message=body; end if;
      insert into workspace_requests(bid,ticket,owner_id,category,message)
        values(target,req,who,kind,body) on conflict do nothing;
      if not found then return false; end if;
      insert into audit_events(bid,actor,event,reason)
        values(target,who,kind||'_requested',req::text);
      return true;
    end $$;

    create function answer_request(target uuid,item uuid,req uuid,outcome text,body text,
        expected bigint,duration integer,finish timestamptz)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; prior workspace_requests;
    begin
      select s.uid into who from sessions s join platform_admins p on p.uid=s.uid
        where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
        for share of p;
      if not found or btrim(body)='' or length(body)>1000 then return false; end if;
      perform 1 from registrations where bid=target for update;
      select * into prior from workspace_requests where bid=target and ticket=item for update;
      if not found then return false; end if;
      if prior.decision is not null then
        return prior.reviewer=who and prior.decision_id=req and prior.reply=body
          and prior.decision=outcome and prior.term_version=expected
          and prior.months is not distinct from duration;
      end if;
      if (prior.category='support')<>(outcome='resolved') or
        exists(select from workspace_requests where reviewer=who and decision_id=req)
        then return false; end if;
      if outcome='approved' then
        if duration is null or duration not in (1,3,6,12) or finish is null
          or exists(select from access_terms where actor=who and request_id=req)
          or not set_access(target,expected,req,'activate',finish,'Renewal '||item::text,duration::text)
          then return false; end if;
      end if;
      update workspace_requests set decision=outcome,reply=body,reviewer=who,
        answered=clock_timestamp(),decision_id=req,term_version=expected,months=duration
        where bid=target and ticket=item;
      insert into audit_events(bid,db_actor,event,version,reason)
        values(target,who::text,prior.category||'_'||outcome,2,item::text);
      return true;
    end $$;
    """)
    for sig in FUNCTIONS:
        op.execute(
            f"alter function {sig} owner to twerz_schema; revoke all on function {sig} from public; grant execute on function {sig} to twerz_runtime"
        )


def downgrade() -> None:
    op.execute("""do $$ begin if exists(select from workspace_requests)
      then raise exception 'Preserve requests and restore the pre-upgrade backup'; end if; end $$""")
    for sig in reversed(FUNCTIONS):
        op.execute(f"drop function {sig}")
    op.execute(
        "drop table workspace_requests; grant execute on function register_business(uuid,text,text) to twerz_runtime"
    )
