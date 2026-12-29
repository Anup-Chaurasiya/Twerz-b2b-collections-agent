"""Support custom renewal dates without bypassing the owner request queue."""

from alembic import op

revision = "0021"
down_revision = "0020"

ANSWER = "answer_request(uuid,uuid,uuid,text,text,bigint,integer,timestamptz)"
REVIEW = "platform_answer(uuid,uuid,uuid,text,text,bigint,integer,date,timestamptz)"


def upgrade() -> None:
    op.execute(f"revoke execute on function {ANSWER} from twerz_runtime")
    op.execute("""
    -- Presets and support replies retain the existing request transaction.
    -- For a custom renewal, the original day is stored in the term's period.
    create function platform_answer(target uuid,item uuid,req uuid,outcome text,body text,
       expected bigint,duration integer,last_day date,finish timestamptz)
    returns boolean language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare who uuid; prior workspace_requests;
    begin
      select s.uid into who from sessions s join platform_admins p on p.uid=s.uid
        where s.sid=current_setting('app.sid',true) and s.mfa and s.expires>clock_timestamp()
        for share of p;
      if not found or btrim(body)='' or length(body)>1000 then return false; end if;
      perform 1 from registrations where bid=target for update;
      select * into prior from workspace_requests where bid=target and ticket=item for update;
      if not found then return false; end if;
      if prior.decision is null and expected is distinct from
        (select max(version) from access_terms where bid=target) then return false; end if;
      if last_day is null then
        if outcome='approved' and duration is null then return false; end if;
        return answer_request(target,item,req,outcome,body,expected,duration,finish);
      end if;
      if prior.category<>'renewal' or outcome<>'approved' or duration is not null
        or finish is distinct from ((last_day+1)::timestamp at time zone 'Asia/Kolkata')
        then return false; end if;
      if prior.decision is not null then
        return prior.reviewer=who and prior.decision_id=req and prior.reply=body
          and prior.decision=outcome and prior.term_version=expected and prior.months is null
          and exists(select from access_terms where actor=who and request_id=req and until_at=finish);
      end if;
      if exists(select from workspace_requests where reviewer=who and decision_id=req)
         or exists(select from access_terms where actor=who and request_id=req)
         or not set_access(target,expected,req,'activate',finish,'Renewal '||item::text,
           to_char(last_day,'YYYY-MM-DD')) then return false; end if;
      update workspace_requests set decision=outcome,reply=body,reviewer=who,
        answered=clock_timestamp(),decision_id=req,term_version=expected
        where bid=target and ticket=item;
      insert into audit_events(bid,db_actor,event,version,reason)
        values(target,who::text,'renewal_approved',2,item::text);
      return true;
    end $$;
    """)
    op.execute(f"""
      alter function {REVIEW} owner to twerz_schema;
      revoke all on function {REVIEW} from public;
      grant execute on function {REVIEW} to twerz_runtime
    """)


def downgrade() -> None:
    op.execute(f"drop function {REVIEW}")
    op.execute(f"grant execute on function {ANSWER} to twerz_runtime")
