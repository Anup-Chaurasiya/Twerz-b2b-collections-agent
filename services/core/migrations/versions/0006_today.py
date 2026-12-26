"""Internal buyer activity, scoped and append only."""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("""
    create table buyer_activity(
      bid uuid, buyer uuid not null, request_id uuid, actor uuid not null default books_actor(),
      seq bigint generated always as identity, fingerprint text not null,
      at timestamptz not null default clock_timestamp(),
      action text not null check(action in ('note','assign','snooze')),
      note text check(length(trim(note)) between 1 and 1000),
      assignee uuid, resume_on date,
      primary key(bid,request_id), unique(bid,buyer,seq),
      foreign key(bid,buyer) references buyers,
      foreign key(bid,actor) references memberships,
      foreign key(bid,assignee) references memberships,
      check((action='assign')=(assignee is not null)
        and (action='snooze')=(resume_on is not null)
        and (action='note')=(note is not null))
    );
    alter table buyer_activity owner to twerz_schema;
    alter table buyer_activity enable row level security;
    grant select,insert on buyer_activity to twerz_runtime;
    create policy scoped on buyer_activity for select using(current_role_for(bid) is not null);
    create policy writers on buyer_activity for insert with check(
      current_role_for(bid) in ('owner','operator') and actor=books_actor());
    create function audit_activity() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
      if new.assignee is not null and not exists(
        select from memberships where bid=new.bid and uid=new.assignee
        and active and role in ('operator','owner') for share
      ) then raise exception 'Invalid assignment'; end if;
      insert into audit_events(bid,actor,event,version,reason,session_id,target_uid)
      select new.bid,new.actor,'buyer_'||new.action,new.seq,
          'buyer '||new.buyer::text||' request '||new.request_id::text,audit_id,new.assignee
      from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
      if not found then raise exception 'Invalid context'; end if;
      return new;
    end $$;
    alter function audit_activity() owner to twerz_schema;
    revoke all on function audit_activity() from public;
    create trigger activity_audit after insert on buyer_activity for each row execute function audit_activity();
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from buyer_activity) then raise exception 'Preserve activity history'; end if;
    end $$;
    drop table buyer_activity;
    drop function audit_activity();
    """)
