"""Transaction-scoped mail work. No browser sessions or reusable owner credentials."""

from alembic import op
from sqlalchemy import text

revision = "0032"
down_revision = "0031"


def change(signature: str, old: str, new: str, undo: bool) -> None:
    sql = op.get_bind().scalar(
        text("select pg_get_functiondef(to_regprocedure(:s))"), {"s": signature}
    )
    if undo:
        old, new = new, old
    if sql.count(old) != 1:
        raise RuntimeError("Unexpected function definition")
    op.execute(sql.replace(old, new))


def guards(undo: bool = False) -> None:
    change(
        "worker_bid()",
        "select q.bid from work_queue q",
        "select mail_scope() where mail_scope() is not null union all select q.bid from work_queue q",
        undo,
    )
    change(
        "worker_bid()",
        "where q.lease=",
        "where mail_scope() is null and q.lease=",
        undo,
    )
    change(
        "bank_revision(uuid)",
        "current_role_for(b) is not null",
        "(current_role_for(b) is not null or (session_user='twerz_worker' and b=mail_scope()))",
        undo,
    )
    for kind in ("mail", "collection"):
        old = "insert into audit_events(bid,actor,event,version,reason,session_id)"
        change(
            f"audit_{kind}()",
            old,
            f"""if session_user='twerz_worker' and new.bid=mail_scope() then
          insert into audit_events(bid,actor,db_actor,event,version,reason)
          values(new.bid,new.actor,session_user,'{kind}_'||new.action,new.seq,'local mail job '||new.request_id::text);
          return new;
        end if;
        """
            + old,
            undo,
        )


def upgrade() -> None:
    op.execute("""
    create table mail_jobs(
      token uuid primary key default gen_random_uuid(), bid uuid not null, source uuid not null,
      owner_version bigint not null, fence xid8, unique(bid,source),
      foreign key(bid,source) references mail_events(bid,request_id));
    alter table mail_jobs owner to twerz_schema;
    alter table mail_jobs enable row level security;
    create function schedule_mail() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if new.action='rule' or (new.action='approved' and new.entry->'draft'->>'rule' is not null) then
        insert into mail_jobs(bid,source,owner_version)
        select new.bid,new.request_id,version from memberships where bid=new.bid and uid=new.actor and active and role='owner';
        if not found then raise exception 'Inactive approver'; end if;
      end if;
      return new;
    end $$;
    create trigger schedule_mail after insert on mail_events for each row execute function schedule_mail();
    create function mail_scope() returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select bid from mail_jobs where fence=pg_current_xact_id_if_assigned()
        and token=nullif(current_setting('app.mail_job',true),'')::uuid
    $$;
    create function pending_mail() returns setof uuid language sql security definer
    set search_path=pg_catalog,public,pg_temp as $$
      select j.token from mail_jobs j join mail_events e on (e.bid,e.request_id)=(j.bid,j.source)
      where (e.action='approved' and e.entry->'draft'->>'rule' is not null
        and not exists(select from mail_events x where x.bid=j.bid and x.action in ('blocked','acknowledged','rejected')
        and x.entry->>'submission'=j.source::text))
      or (e.action='rule' and e.entry->>'mode'<>'off' and not exists(
        select from mail_events x where x.bid=j.bid and x.action='rule' and x.invoice=e.invoice and x.seq>e.seq))
      order by e.seq
    $$;
    create function begin_mail(job uuid, account uuid, ref uuid)
    returns table(business uuid,who uuid,source_id uuid,valid boolean) language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare j mail_jobs; a uuid; v bigint;
    begin
      if job is null then
        select * into j from mail_jobs where bid=account and source=ref;
        -- Only the server-registered account can own an unmatched event.
        if not found then
          select * into j from mail_jobs where bid=account order by token limit 1;
        end if;
      else
        select * into j from mail_jobs where token=job;
      end if;
      if j.bid is null then return; end if;
      perform pg_advisory_xact_lock(hashtextextended('books/'||j.bid::text,0));
      select actor into a from mail_events where bid=j.bid and request_id=j.source;
      select version into v from memberships where bid=j.bid and uid=a and active and role='owner' for share;
      valid:=coalesce(v=j.owner_version and can_process(j.bid),false);
      if v is null then
        select uid into a from memberships where bid=j.bid and active and role='owner' order by uid limit 1 for share;
        if a is null then return; end if;
      end if;
      update mail_jobs set fence=pg_current_xact_id() where token=j.token;
      perform set_config('app.mail_job',j.token::text,true);
      business:=j.bid; who:=a; source_id:=j.source; return next;
    end $$;
    grant select(bid) on unmatched_credits to twerz_worker;
    grant select(bid,seq,entry) on mail_events to twerz_worker;
    alter policy scoped on mail_events to twerz_runtime;
    create policy mail_read on mail_events for select to twerz_worker using(bid=(select mail_scope()));
    grant execute on function bank_revision(uuid) to twerz_worker;
    create function record_mail(e jsonb,hold boolean) returns void language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare b uuid:=mail_scope(); u uuid:=(e->>'actor')::uuid; i uuid:=(e->>'invoice')::uuid;
    begin
      if b is null or not exists(select from memberships where bid=b and uid=u and active and role='owner')
      then raise exception 'No mail authority'; end if;
      if hold then
        if e->>'action' is distinct from 'uncertain' then raise exception 'Only holds'; end if;
        insert into collection_events(bid,actor,request_id,invoice,action,fingerprint,entry)
        values(b,u,(e->>'request_id')::uuid,i,'uncertain',encode(sha256(convert_to(e::text,'UTF8')),'hex'),e);
      else
        if e->>'action' not in ('forecast','blocked','waiting','submitting','handoff','accepted','acknowledged',
          'unknown','rejected','delivered','read','reply','manual review','stop','duplicate','hard_bounce',
          'soft_bounce','complaint','unsubscribe','pause','temporary','reconciled')
        then raise exception 'Invalid mail event'; end if;
        insert into mail_events(bid,actor,request_id,invoice,action,entry)
        values(b,u,(e->>'id')::uuid,i,e->>'action',e);
      end if;
    end $$;
    """)
    for fn in (
        "schedule_mail()",
        "mail_scope()",
        "pending_mail()",
        "begin_mail(uuid,uuid,uuid)",
        "record_mail(jsonb,boolean)",
    ):
        op.execute(
            f"alter function {fn} owner to twerz_schema; revoke all on function {fn} from public"
        )
        if fn != "schedule_mail()":
            op.execute(f"grant execute on function {fn} to twerz_worker")
    guards()


def downgrade() -> None:
    op.execute(
        """do $$ begin if exists(select from mail_jobs) then raise exception 'Preserve mail jobs'; end if; end $$;"""
    )
    guards(True)
    op.execute("""
    drop trigger schedule_mail on mail_events;
    alter policy scoped on mail_events to public;
    drop policy mail_read on mail_events;
    revoke select(bid) on unmatched_credits from twerz_worker;
    revoke select(bid,seq,entry) on mail_events from twerz_worker;
    revoke execute on function bank_revision(uuid) from twerz_worker;
    drop function schedule_mail(),pending_mail(),begin_mail(uuid,uuid,uuid),record_mail(jsonb,boolean),mail_scope();
    drop table mail_jobs;
    """)
