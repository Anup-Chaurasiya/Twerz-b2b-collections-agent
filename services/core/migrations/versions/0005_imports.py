"""Append-only books previews, confirmations and opening corrections."""

from alembic import op

revision = "0005"
down_revision = "0004"

TABLES = (
    "import_batches",
    "invoices",
    "source_rows",
    "invoice_snapshots",
    "import_actions",
)


def upgrade() -> None:
    op.execute("""
    alter table buyers add column source_company text not null default '',
        drop constraint buyers_bid_source_id_key,
        add unique(bid,source_company,source_id),
        add unique(bid,source_company,id);

    create table import_batches(
        bid uuid references businesses, id uuid, company text not null,
        as_of date not null, file_hash text not null, layout text not null,
        mapping integer[] not null, preview jsonb not null,
        primary key(bid,id), unique(bid,company,id)
    );
    create table invoices(
        bid uuid, id uuid, company text not null, buyer uuid not null,
        fy integer not null, bill text not null,
        primary key(bid,id), unique(bid,company,id),
        unique(bid,company,buyer,fy,bill),
        foreign key(bid,company,buyer) references buyers(bid,source_company,id)
    );
    create table source_rows(
        bid uuid, company text not null, batch uuid, invoice uuid, line integer not null,
        status text not null check(status in ('new','difference','missing','unchanged')),
        issued date, due date, original bigint, principal bigint,
        primary key(bid,batch,invoice),
        foreign key(bid,company,batch) references import_batches(bid,company,id),
        foreign key(bid,company,invoice) references invoices(bid,company,id),
        check((status='missing' and line=0) or (status<>'missing' and line>0
            and issued is not null and due>=issued and due is not null
            and original>0 and original is not null and principal is not null
            and principal between 0 and original))
    );
    create index invoice_sources on source_rows(bid,invoice);
    create table invoice_snapshots(
        bid uuid, invoice uuid, version integer check(version>0),
        batch uuid not null, previous integer,
        primary key(bid,invoice,version),
        foreign key(bid,batch,invoice) references source_rows,
        foreign key(bid,invoice,previous) references invoice_snapshots,
        check((version=1 and previous is null) or
              (previous is not null and previous=version-1))
    );

    create function books_actor() returns uuid language sql stable security definer
    set search_path=pg_catalog,public,pg_temp as $$
        select uid from sessions where sid=current_setting('app.sid',true)
        and expires>now() and current_role_for(selected) in ('owner','operator')
    $$;
    alter function books_actor() owner to twerz_schema;
    revoke all on function books_actor() from public;
    grant execute on function books_actor() to twerz_runtime;
    create table import_actions(
        bid uuid, request_id uuid, actor uuid not null default books_actor(),
        action text not null check(action in ('preview','commit','keep','correct')),
        batch uuid not null, invoice uuid, fingerprint text not null,
        version bigint not null, at timestamptz not null default clock_timestamp(),
        primary key(bid,request_id),
        foreign key(bid,actor) references memberships,
        foreign key(bid,batch) references import_batches,
        foreign key(bid,batch,invoice) references source_rows,
        check((action in ('keep','correct'))=(invoice is not null))
    );
    create unique index once_per_batch on import_actions(bid,batch,action) where invoice is null;
    create unique index once_per_difference on import_actions(bid,batch,invoice) where invoice is not null;
    create index books_history on import_actions(bid,version desc) where action<>'preview';
    create function audit_import() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    begin
        insert into audit_events(bid,actor,event,version,reason,session_id)
        select new.bid,new.actor,'import_'||new.action,new.version,
               'batch '||new.batch::text||coalesce(' invoice '||new.invoice::text,''),audit_id
        from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
        if not found then raise exception 'Invalid import context'; end if;
        return new;
    end $$;
    alter function audit_import() owner to twerz_schema;
    revoke all on function audit_import() from public;
    create trigger import_audit after insert on import_actions
        for each row execute function audit_import();
    """)
    for table in TABLES:
        guard = "current_role_for(bid) in ('owner','operator')"
        if table == "import_actions":
            guard += " and actor=books_actor() and (action<>'correct' or current_role_for(bid)='owner')"
        if table == "invoice_snapshots":
            guard += " and (version=1 or current_role_for(bid)='owner')"
        op.execute(f"""
        alter table {table} owner to twerz_schema;
        alter table {table} enable row level security;
        grant select,insert on {table} to twerz_runtime;
        create policy scoped on {table} for select using(current_role_for(bid) is not null);
        create policy writers on {table} for insert with check({guard});
        """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
        if exists(select from import_batches) or exists(select from buyers where source_company<>'')
        then raise exception 'Preserve books history before rollback'; end if;
    end $$;
    drop table import_actions,invoice_snapshots,source_rows,invoices,import_batches;
    drop function audit_import(),books_actor();
    alter table buyers drop column source_company, add unique(bid,source_id);
    """)
