"""Invitation-only identity and tenant records."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.execute("""
 create table users(id uuid primary key default gen_random_uuid(), issuer text not null, subject text not null, unique(issuer,subject));
 create table roles(role text primary key);
 insert into roles values ('owner'),('operator'),('viewer');
 create table businesses(bid uuid primary key default gen_random_uuid(), name text not null, language text not null);
 create table memberships(bid uuid references businesses, uid uuid references users, role text not null references roles, active boolean not null default true, version bigint not null default 1, primary key(bid,uid));
 create table sessions(sid text primary key, uid uuid not null references users, email text not null, mfa boolean not null, selected uuid, expires timestamptz not null default now()+interval '8 hours', foreign key(selected,uid) references memberships);
 create table challenges(state text primary key, binding text not null, verifier text not null, nonce text not null, expires timestamptz not null default now()+interval '5 minutes');
 create table invitations(token text primary key, email text not null, role text not null references roles, bid uuid references businesses, actor uuid, request_id uuid, expires timestamptz not null default now()+interval '24 hours', used_at timestamptz, foreign key(bid,actor) references memberships, unique(bid,actor,request_id), check ((bid is null and role='owner' and actor is null) or (bid is not null and role!='owner' and actor is not null and request_id is not null)));
 create table buyers(bid uuid references businesses, id uuid default gen_random_uuid(), source_id text not null, name text not null, version bigint not null default 1, primary key(bid,id), unique(bid,source_id));
 create table verified_contacts(bid uuid, id uuid default gen_random_uuid(), buyer uuid not null, channel text not null, destination text not null, purpose text not null, suppressed boolean not null default true, verified_at timestamptz not null, verified_by uuid not null, primary key(bid,id), foreign key(bid,buyer) references buyers, foreign key(bid,verified_by) references memberships);
 create table audit_events(bid uuid, id uuid default gen_random_uuid(), actor uuid not null, event text not null, version bigint not null default 1, occurred_at timestamptz not null default now(), primary key(bid,id), foreign key(bid,actor) references memberships);
 create table outbox(bid uuid, id uuid, primary key(bid,id), foreign key(bid,id) references audit_events);
 create function enqueue() returns trigger language plpgsql security definer set search_path=pg_catalog,public as $$
 begin insert into outbox values(new.bid,new.id); return new; end $$;
 create trigger audit_queue after insert on audit_events for each row execute function enqueue();
 create function remove_access() returns trigger language plpgsql security definer set search_path=pg_catalog,public as $$
 begin
 if not new.active or new.role<>old.role then
 delete from sessions where uid=new.uid;
 update invitations set expires=now() where bid=new.bid and actor=new.uid and used_at is null;
 end if; return new; end $$;
 create trigger revoke_sessions after update on memberships for each row execute function remove_access();

 create function choices() returns table(bid uuid,name text,role text) language sql stable security definer set search_path=pg_catalog,public as $$
 select b.bid,b.name,m.role from sessions s join memberships m on m.uid=s.uid join businesses b on b.bid=m.bid
 where s.sid=current_setting('app.sid',true) and s.expires>now() and m.active and (m.role!='owner' or s.mfa) $$;

 create function current_role_for(target uuid) returns text language sql stable security definer set search_path=pg_catalog,public as $$
 select m.role from memberships m join sessions s on s.uid=m.uid and s.selected=m.bid
 where s.sid=current_setting('app.sid',true) and s.expires>now() and m.active and (m.role!='owner' or s.mfa)
 and m.bid=target and target::text=current_setting('app.bid',true) $$;

 create function accept_invite(code text, company text, lang text) returns uuid language plpgsql security definer set search_path=pg_catalog,public as $$
 declare s sessions; i invitations; target uuid;
 begin
 select * into strict s from sessions where sid=current_setting('app.sid',true) and expires>now() for update;
 select * into i from invitations where token=code and email=s.email and used_at is null and expires>clock_timestamp() for update;
 if not found or (i.role='owner' and not s.mfa) then return null; end if;
 target:=i.bid;
 if target is null then
 if btrim(company)='' or btrim(lang)='' then return null; end if;
 insert into businesses(name,language) values(company,lang) returning bid into target;
 elsif not exists(select from memberships where bid=target and uid=i.actor and active and role='owner' for share) then return null;
 end if;
 insert into memberships(bid,uid,role) values(target,s.uid,i.role);
 update invitations set used_at=clock_timestamp() where token=code;
 insert into audit_events(bid,actor,event) values(target,s.uid,'joined');
 return target;
 end $$;
 revoke all on function choices(),current_role_for(uuid),accept_invite(text,text,text),enqueue(),remove_access() from public;
 grant execute on function choices(),current_role_for(uuid),accept_invite(text,text,text) to twerz_runtime;
 grant select,insert on users to twerz_runtime;
 grant select,insert,delete on challenges,sessions to twerz_runtime;
 grant update(sid,selected) on sessions to twerz_runtime;
 alter table sessions enable row level security;
 create policy own on sessions using(sid=current_setting('app.sid',true)) with check(sid=current_setting('app.sid',true));
 grant select on businesses,memberships,buyers,verified_contacts,audit_events to twerz_runtime;
 grant insert on buyers,verified_contacts,audit_events,invitations to twerz_runtime;
 alter table invitations enable row level security;
 create policy invite on invitations for insert with check(current_role_for(bid)='owner' and actor=(select uid from sessions));
 """)
    for table in (
        "businesses",
        "memberships",
        "buyers",
        "verified_contacts",
        "audit_events",
        "outbox",
    ):
        op.execute(f"alter table {table} enable row level security")
        op.execute(
            f"create policy scoped on {table} for select using(current_role_for(bid) is not null)"
        )
    for table in ("buyers", "verified_contacts", "audit_events"):
        actor = (
            " and actor=(select uid from sessions)" if table == "audit_events" else ""
        )
        op.execute(
            f"create policy writers on {table} for insert with check(current_role_for(bid) in ('owner','operator'){actor})"
        )


def downgrade() -> None:
    op.execute("""
 drop table outbox,audit_events,verified_contacts,buyers,invitations,challenges,sessions,memberships,businesses,roles,users;
 drop function choices(),current_role_for(uuid),accept_invite(text,text,text),enqueue(),remove_access();
 """)
