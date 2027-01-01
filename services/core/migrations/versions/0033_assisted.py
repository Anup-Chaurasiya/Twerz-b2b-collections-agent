"""Assisted plan, immutable commercial records and owner exit exports."""

from alembic import op
from sqlalchemy import text

revision = "0033"
down_revision = "0032"


def guards(undo: bool = False) -> None:
    db = op.get_bind()
    for signature, old, new in [
        (
            "today_access(text,text)",
            "if not found then return; end if;",
            "if not found or (business is not null and (select platform from account_info())) then return; end if;",
        ),
        (
            "next_package(timestamptz)",
            "where state='queued' and expires>t and can_process(bid)",
            "where state='queued' and expires>t",
        ),
        (
            "finish_package(uuid,uuid,bytea,timestamptz)",
            "if not found or not can_process(b) then outcome='denied'",
            "if not found then outcome='denied'",
        ),
        (
            "platform_answer(uuid,uuid,uuid,text,text,bigint,integer,date,timestamptz)",
            "if last_day is null then",
            """if outcome='approved' and exists(select from plan_events where bid=target and ticket=item)
          then return false; end if;
      if last_day is null then""",
        ),
    ]:
        sql = db.scalar(
            text("select pg_get_functiondef(to_regprocedure(:sig))"), {"sig": signature}
        )
        if undo:
            old, new = new, old
        if sql.count(old) != 1:
            raise RuntimeError(signature)
        db.exec_driver_sql(sql.replace(old, new).replace("%", "%%"))


def upgrade() -> None:
    op.execute("""
    create table plan_events(
      bid uuid, ticket uuid, id uuid, actor uuid not null references users,
      kind text not null check(kind in ('order','settle','refund','cancel')),
      paise integer not null check(paise between 0 and 149900),
      reference text unique, expected bigint not null, reviewed bigint, note text not null,
      starts timestamptz, ends timestamptz, recorded timestamptz not null default clock_timestamp(),
      primary key(bid,id), foreign key(bid,ticket) references workspace_requests(bid,ticket));
    create unique index plan_once on plan_events(bid,ticket,kind) where kind <> 'refund';
    create index plan_history on plan_events(bid,ticket);
    alter table plan_events owner to twerz_schema;
    alter table plan_events enable row level security;

    create function plan_status(target uuid,item uuid)
    returns table(plan_version bigint, refunded bigint, cancelled boolean, starts timestamptz, ends timestamptz)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select count(*),coalesce(sum(paise) filter(where kind='refund'),0),
        bool_or(kind='cancel'),max(starts),max(ends) from plan_events
      where bid=target and ticket=item and
       (current_role_for(target)='owner' or exists(select from platform_overview()))
      having count(*)>0
    $$;

    create function plan_change(target uuid,item uuid,req uuid,action text,amount integer,
      ref text,v bigint,term bigint,body text) returns boolean language plpgsql security definer
      set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; w workspace_requests; a access_terms; p plan_events; n bigint;
      first_day timestamptz; finish timestamptz; total bigint;
    begin
      if action in ('order','cancel') then
        if current_role_for(target) is distinct from 'owner' then return false; end if;
        select s.uid into who from sessions s join memberships m on m.uid=s.uid
          where s.sid=current_setting('app.sid',true) and m.bid=target and m.active
          and m.role='owner' and s.mfa and s.expires>clock_timestamp() for share of m;
      else
        select s.uid into who from sessions s join platform_admins x on x.uid=s.uid
          where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
          for share of x;
      end if;
      if who is null or body is null or btrim(body)='' or length(body)>1000 then return false; end if;
      perform 1 from registrations where bid=target for update;
      if not found then return false; end if;
      select * into p from plan_events where bid=target and id=req;
      if found then return p.actor=who and p.ticket=item and p.kind=action and p.expected=v and p.reviewed is not distinct from term
        and p.paise=amount and p.reference is not distinct from ref and p.note=body; end if;
      select * into w from workspace_requests where bid=target and ticket=item for update;
      select count(*),coalesce(sum(paise) filter(where kind='refund'),0) into n,total
        from plan_events where bid=target and ticket=item;
      select * into strict a from access_terms where bid=target order by version desc limit 1;
      if action='order' then
        if w.ticket is not null or v<>0 or amount<>149900 or ref is not null
          or not submit_request(target,item,'renewal',body) then return false; end if;
      else
        if n=0 or v<>n then return false; end if;
        select * into p from plan_events where bid=target and ticket=item and kind='settle';
        if action='cancel' then
          if ref is not null or amount<>0 or w.decision='declined' or exists(
            select from plan_events where bid=target and ticket=item and kind='cancel')
            then return false; end if;
          if w.decision is null then
            update workspace_requests set decision='declined',answered=clock_timestamp(),
              reply='Withdrawn by owner' where bid=target and ticket=item;
          end if;
        else
          if term is distinct from a.version or ref is null or ref !~ '^[A-Z0-9_-]{6,80}$' or amount<=0 then return false; end if;
          if action='settle' then
            if w.decision is not null or amount<>149900 then return false; end if;
            perform 1 from memberships where bid=target and uid=w.owner_id and active and role='owner'
              for share;
            if not found then return false; end if;
            first_day:=greatest(clock_timestamp(),a.until_at);
            finish:=first_day+interval '720 hours';
            if not set_access(target,a.version,req,'activate',finish,'Verified renewal '||item::text,'30 days')
              then return false; end if;
            update workspace_requests set decision='approved',reviewer=who,answered=clock_timestamp(),
              reply=body,decision_id=req,term_version=a.version where bid=target and ticket=item;
          elsif action='refund' then
            if p.id is null or total+amount>149900 then return false; end if;
            if total+amount=149900 and p.ends>clock_timestamp() then
              -- Remove this period only. Preserve unused earlier or subsequent access.
              insert into access_terms(bid,version,kind,until_at,actor,reason,request_id,expected_version)
              select target,a.version+1,case when stop_at<=clock_timestamp() then 'expired' else 'active' end,
                stop_at,who,'Full refund '||item::text,req,a.version
              from (select greatest(clock_timestamp(),a.until_at-interval '720 hours') stop_at) d;
            end if;
          else return false; end if;
        end if;
      end if;
      insert into plan_events(bid,ticket,id,actor,kind,paise,reference,expected,reviewed,note,starts,ends)
        values(target,item,req,who,action,amount,ref,v,term,body,first_day,finish);
      insert into audit_events(bid,db_actor,event,version,reason)
        values(target,who::text,'subscription_'||action,n+1,item::text);
      return true;
    exception when unique_violation then return false;
    end $$;
    """)
    for sig in (
        "plan_status(uuid,uuid)",
        "plan_change(uuid,uuid,uuid,text,integer,text,bigint,bigint,text)",
    ):
        op.execute(f"""alter function {sig} owner to twerz_schema;
          revoke all on function {sig} from public;
          grant execute on function {sig} to twerz_runtime""")
    guards()


def downgrade() -> None:
    op.execute("""do $$ begin if exists(select from plan_events) then
      raise exception 'Preserve commercial history'; end if; end $$""")
    guards(True)
    op.execute("""drop function plan_status(uuid,uuid),plan_change(uuid,uuid,uuid,text,integer,text,bigint,bigint,text);
      drop table plan_events""")
