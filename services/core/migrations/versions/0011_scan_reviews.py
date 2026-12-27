"""Keep OCR evidence and corrections outside member-readable events."""

from alembic import op

revision = "0011"
down_revision = "0010a"


def upgrade() -> None:
    op.execute("""
    create table issue_scans(
      bid uuid, document uuid not null, event uuid, entry jsonb not null,
      primary key(bid,event),
      foreign key(bid,event) references issue_events,
      foreign key(bid,document) references issue_proofs
    );
    alter table issue_scans owner to twerz_schema;
    alter table issue_scans enable row level security;
    grant insert,select on issue_scans to twerz_runtime;
    create policy own_scan on issue_scans for select using (
      current_role_for(bid) in ('operator','owner') and exists(
        select from issue_events g where g.bid=issue_scans.bid and g.request_id=event
        and g.actor=books_actor() and g.action='grant' and g.fingerprint=document::text
        and g.issued_at + interval '2 minutes' > clock_timestamp()));
    create policy record_scan on issue_scans for insert with check(
      current_role_for(bid) in ('operator','owner') and exists(
        select from issue_events g where g.bid=issue_scans.bid and g.request_id=event
        and g.actor=books_actor() and
        ((g.action='grant' and g.fingerprint=document::text
          and g.issued_at + interval '2 minutes' > clock_timestamp())
         or (g.action='preview' and g.entry->>'document'=document::text))));
    create function scan_history(b uuid, ticket uuid) returns jsonb
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      if read_issue_proof(b,ticket) is null then return null; end if;
      return (select coalesce(jsonb_agg(s.entry order by p.seq),'[]'::jsonb)
        from issue_events g join issue_scans s on s.bid=g.bid and s.document::text=g.fingerprint
        join issue_events p on (p.bid,p.request_id)=(s.bid,s.event)
        where g.bid=b and g.request_id=ticket and p.action='preview');
    end $$;
    alter function scan_history(uuid,uuid) owner to twerz_schema;
    revoke all on function scan_history(uuid,uuid) from public;
    grant execute on function scan_history(uuid,uuid) to twerz_runtime;
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from issue_scans) then raise exception 'Preserve private OCR evidence'; end if;
    end $$;
    drop function scan_history(uuid,uuid);
    drop table issue_scans;
    """)
