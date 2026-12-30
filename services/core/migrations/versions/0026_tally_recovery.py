"""Read-only mock reconciliation holds for the session and leased worker."""

from alembic import op

revision = "0026"
down_revision = "0025"


def upgrade() -> None:
    op.execute("""
    -- The watermark survives owner and device replacement. No page payloads.
    create function tally_checkpoint(target uuid, src text)
      returns table(revision integer, source_hash text)
      language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      select p.revision,p.source_hash from tally_pages p
      where p.bid=target and p.source=src and current_role_for(target)='owner'
      order by p.revision desc,p.device desc limit 1
    $$;
    alter function tally_checkpoint(uuid,text) owner to twerz_schema;
    revoke all on function tally_checkpoint(uuid,text) from public;
    grant execute on function tally_checkpoint(uuid,text) to twerz_runtime;

    -- The worker can see held invoice IDs only, never the raw preview.
    create function tally_holds(target uuid) returns setof uuid
    language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      with pending as (
        select b.company,b.preview
        from import_batches b join import_actions a on (a.bid,a.batch)=(b.bid,b.id)
        where b.bid=target and b.layout='tally-v1' and a.action='preview'
        and case when session_user='twerz_worker' then target=worker_bid()
                 else current_role_for(target) is not null end
        and not exists (
          select from import_actions x join import_batches y on (x.bid,x.batch)=(y.bid,y.id)
          where x.bid=target and x.action='commit' and x.version>=a.version
            and y.company=b.company and y.as_of>=b.as_of
        )
      )
      select distinct i.id from pending p join invoices i
        on i.bid=target and i.company=p.company
      where jsonb_array_length(p.preview->'conflicts')>0 or exists(
        select from jsonb_array_elements(p.preview->'rows') item
        where item->>'invoice'=i.id::text and item->>'status' in ('missing','difference')
      )
    $$;
    alter function tally_holds(uuid) owner to twerz_schema;
    revoke all on function tally_holds(uuid) from public;
    grant execute on function tally_holds(uuid) to twerz_runtime,twerz_worker;

    -- Generic previews leave Today alone. A Tally observation can block contact.
    create function tally_invalidate() returns trigger language plpgsql security definer
      set search_path=pg_catalog,public,pg_temp as $$
    begin
      if exists(select from import_batches where bid=new.bid and id=new.batch
                and layout='tally-v1') then
        update work_queue set generation=gen_random_uuid(), today_version=gen_random_uuid(),
          dirty_since=coalesce(dirty_since,least(due_at,clock_timestamp())),
          due_at=case when attempts=0 then least(due_at,clock_timestamp()) else due_at end
          where bid=new.bid;
        if not found then raise exception 'Missing queue'; end if;
      end if;
      return null;
    end $$;
    alter function tally_invalidate() owner to twerz_schema;
    revoke all on function tally_invalidate() from public;
    create trigger observe_tally after insert on import_actions
      for each row when (new.action='preview') execute function tally_invalidate();
    update work_queue set generation=gen_random_uuid(), today_version=gen_random_uuid(),
      dirty_since=coalesce(dirty_since,clock_timestamp()), due_at=least(due_at,clock_timestamp())
      where bid in (select bid from import_batches where layout='tally-v1');
    """)


def downgrade() -> None:
    op.execute("""
    do $$ begin
      if exists(select from import_batches where layout='tally-v1')
      then raise exception 'Preserve Tally page and import history and review holds'; end if;
    end $$;
    drop trigger observe_tally on import_actions;
    drop function tally_checkpoint(uuid,text), tally_invalidate(), tally_holds(uuid);
    """)
