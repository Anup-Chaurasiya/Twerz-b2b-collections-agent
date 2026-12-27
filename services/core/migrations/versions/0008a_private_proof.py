"""Keep proof bytes outside the member-readable timeline."""

from alembic import op

revision = "0008a"
down_revision = "0008"


def upgrade() -> None:
    op.execute("""
    create table issue_proofs(
      bid uuid, document uuid, content bytea not null check(octet_length(content) between 1 and 2097152),
      primary key(bid,document), foreign key(bid,document) references issue_events
    );
    insert into issue_proofs select bid,request_id,proof from issue_events where action='attach';
    alter table issue_proofs owner to twerz_schema;
    alter table issue_proofs enable row level security;
    grant insert on issue_proofs to twerz_runtime;
    create policy uploads on issue_proofs for insert with check(
      current_role_for(bid) in ('owner','operator') and exists(
        select from issue_events e where e.bid=issue_proofs.bid and e.request_id=document
        and e.action='attach' and e.actor=books_actor()));
    alter table issue_events drop column proof, add column issued_at timestamptz;
    -- Existing grants expire on upgrade. Only PostgreSQL stamps new grants.
    alter table issue_events alter column issued_at set default clock_timestamp();
    revoke insert on issue_events from twerz_runtime;
    grant insert(bid,invoice,issue,request_id,fingerprint,action,entry) on issue_events to twerz_runtime;
    create policy audited_reads on issue_events as restrictive for insert with check(action <> 'access');

    create function read_issue_proof(b uuid, ticket uuid) returns bytea
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare item record;
    begin
      select d.invoice,d.issue,d.request_id,p.content into item
      from issue_events g join issue_events d
        on (g.bid,g.invoice,g.issue,g.fingerprint)=(d.bid,d.invoice,d.issue,d.request_id::text)
      join issue_proofs p on (p.bid,p.document)=(d.bid,d.request_id)
      where g.bid=b and g.request_id=ticket and g.actor=books_actor()
        and current_role_for(b) in ('owner','operator')
        and g.action='grant' and d.action='attach'
        and g.issued_at + interval '2 minutes' > clock_timestamp();
      if not found then return null; end if;
      insert into issue_events(bid,invoice,issue,request_id,fingerprint,action,entry)
      values(b,item.invoice,item.issue,gen_random_uuid(),ticket::text,'access',
        jsonb_build_object('action','access','document',item.request_id,'at',clock_timestamp()));
      return item.content;
    end $$;
    alter function read_issue_proof(uuid,uuid) owner to twerz_schema;
    revoke all on function read_issue_proof(uuid,uuid) from public;
    grant execute on function read_issue_proof(uuid,uuid) to twerz_runtime;
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from issue_events) then raise exception 'Preserve private issue history'; end if;
    end $$;
    drop function read_issue_proof(uuid,uuid);
    drop policy audited_reads on issue_events;
    drop table issue_proofs;
    alter table issue_events drop column issued_at, add column proof bytea;
    alter table issue_events add check((action='attach')=(proof is not null) and octet_length(proof)<=2097152);
    grant insert on issue_events to twerz_runtime;
    """)
