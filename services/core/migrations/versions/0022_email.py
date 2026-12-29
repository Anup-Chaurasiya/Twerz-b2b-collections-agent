"""Short-lived work-email challenges. Never store mail addresses or raw codes."""

from alembic import op

revision = "0022"
down_revision = "0021"

ISSUE = "issue_email_code(text,text,text,text,text)"
REDEEM = "redeem_email_code(text,text)"


def upgrade() -> None:
    op.execute("""
    create table email_challenges (
        binding text primary key,
        mailbox text not null,
        browser text not null,
        network text not null,
        proof text,
        attempts integer not null default 0,
        issued timestamptz not null default clock_timestamp(),
        verified timestamptz
    );
    alter table email_challenges owner to twerz_schema;
    alter table email_challenges enable row level security;
    create index email_mailbox on email_challenges(mailbox,issued);
    create index email_browser on email_challenges(browser,issued);
    create index email_network on email_challenges(network,issued);
    create index email_expiry on email_challenges(issued);

    create function issue_email_code(b text,m text,d text,n text,p text) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare cutoff timestamptz;
    begin
        -- Serialize only requests sharing a quota. Always take locks in the same order.
        perform pg_advisory_xact_lock(2201,hashtext(m));
        perform pg_advisory_xact_lock(2202,hashtext(d));
        perform pg_advisory_xact_lock(2203,hashtext(n));
        cutoff := clock_timestamp() - interval '1 hour';
        if exists(select from email_challenges where mailbox=m
                  and issued>clock_timestamp()-interval '1 minute')
           or (select count(*) from email_challenges where mailbox=m and issued>cutoff)>=5
           or (select count(*) from email_challenges where browser=d and issued>cutoff)>=10
           or (select count(*) from email_challenges where network=n and issued>cutoff)>=60
        then return false; end if;
        delete from email_challenges where binding in
          (select binding from email_challenges where issued<=cutoff
           order by issued limit 50 for update skip locked);
        update email_challenges set proof=null where mailbox=m and proof is not null;
        insert into email_challenges(binding,mailbox,browser,network,proof)
            values(b,m,d,n,p);
        return true;
    end $$;

    create function redeem_email_code(b text,p text) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare item email_challenges;
    begin
        select * into item from email_challenges where binding=b for update;
        if not found or item.proof is null or item.issued<=clock_timestamp()-interval '5 minutes'
        then return false; end if;
        if item.proof=p then
            update email_challenges set verified=clock_timestamp(),proof=null where binding=b;
            return true;
        end if;
        update email_challenges set attempts=attempts+1,
            proof=case when attempts<4 then proof end where binding=b;
        return false;
    end $$;
    """)
    for signature in (ISSUE, REDEEM):
        op.execute(f"""
        alter function {signature} owner to twerz_schema;
        revoke all on function {signature} from public;
        grant execute on function {signature} to twerz_identity;
        """)


def downgrade() -> None:
    op.execute(f"""
    drop function {ISSUE},{REDEEM};
    drop table email_challenges;
    """)
