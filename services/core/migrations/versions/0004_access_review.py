"""Restrict authentication and record tenant access decisions."""

from alembic import op

revision = "0004"
down_revision = "0003"

AUTH = (
    "begin_login(text,text,text,text)",
    "finish_login(text,text)",
    "start_session(text,text,text,text,boolean)",
)
ACCESS = (
    "lock_session(text)",
    "move_session(uuid,text)",
    "end_session()",
    "issue_team(uuid,text,text,uuid,text)",
    "redeem(text,text,text)",
)


def role_checks(predicate: str) -> None:
    op.execute(f"""
    create or replace function choices() returns table(bid uuid,name text,role text)
    language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      select b.bid,b.name,m.role from sessions s
      join memberships m on m.uid=s.uid join businesses b on b.bid=m.bid
      where s.sid=current_setting('app.sid',true) and s.expires>now() and m.active
      and ({predicate}) and (m.role!='owner' or s.mfa)
    $$;
    create or replace function current_role_for(target uuid) returns text
    language sql stable security definer set search_path=pg_catalog,public,pg_temp as $$
      select m.role from memberships m join sessions s on s.uid=m.uid and s.selected=m.bid
      where s.sid=current_setting('app.sid',true) and s.expires>now() and m.active
      and ({predicate}) and (m.role!='owner' or s.mfa)
      and m.bid=target and target::text=current_setting('app.bid',true)
    $$;
    """)


def upgrade() -> None:
    role_checks("m.role in ('owner','operator','viewer')")
    op.execute("""
    revoke all on challenges,sessions,users,invitations,audit_events from twerz_runtime;
    revoke update(selected) on sessions from twerz_runtime;
    revoke execute on function accept_invite(text,text,text) from twerz_runtime;
    grant select on audit_events to twerz_runtime;
    alter table challenges enable row level security;
    alter table invitations add column id uuid not null default gen_random_uuid() unique,
        add column issued_at timestamptz not null default clock_timestamp(),
        add column issued_by text;
    alter table invitations alter column issued_by set default session_user;
    alter table memberships add column revoked_at timestamptz;
    update memberships set revoked_at=clock_timestamp() where not active;
    alter table sessions add column audit_id uuid not null default gen_random_uuid();
    alter table audit_events alter column actor drop not null,
        add column db_actor text, add column target_uid uuid,
        add column invitation_id uuid, add column assigned_role text,
        add column previous_role text, add column session_id uuid, add column reason text,
        add constraint actor_known check(actor is not null or db_actor is not null),
        add foreign key(bid,target_uid) references memberships;
    create index challenges_expiry on challenges(expires);
    create index sessions_expiry on sessions(expires);
    create index invitations_expiry on invitations(expires);
    create index sessions_by_user on sessions(uid);

    create function begin_login(st text, binding_hash text, pkce text, n text)
    returns void language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      insert into challenges(state,binding,verifier,nonce) values(st,binding_hash,pkce,n)
    $$;
    create function finish_login(st text, binding_hash text)
    returns table(verifier text, nonce text) language sql security definer
    set search_path=pg_catalog,public,pg_temp as $$
      delete from challenges c where c.state=st and c.binding=binding_hash
        and c.expires>clock_timestamp() returning c.verifier,c.nonce
    $$;
    create function start_session(key_hash text, provider text, principal text, address text, strong boolean)
    returns void language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    begin
      insert into users(issuer,subject) values(provider,principal) on conflict do nothing;
      insert into sessions(sid,uid,email,mfa)
        select key_hash,id,address,strong from users where issuer=provider and subject=principal;
    end $$;
    create function lock_session(provider text) returns table(selected uuid)
    language sql security definer set search_path=pg_catalog,public,pg_temp as $$
      select s.selected from sessions s join users u on u.id=s.uid
      where s.sid=current_setting('app.sid',true) and s.expires>clock_timestamp()
        and u.issuer=provider for update of s
    $$;
    create function move_session(target uuid, new_sid text) returns boolean
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare s sessions; m memberships;
    begin
      select * into s from sessions where sid=current_setting('app.sid',true)
        and expires>clock_timestamp() for update;
      if not found then return false; end if;
      select * into m from memberships where bid=target and uid=s.uid and active
        and (role in ('viewer','operator') or (role='owner' and s.mfa));
      if not found then return false; end if;
      -- Keep audit identifiers local to one business.
      if s.selected is distinct from target then s.audit_id:=gen_random_uuid(); end if;
      update sessions set selected=target,sid=new_sid,audit_id=s.audit_id where sid=s.sid;
      insert into audit_events(bid,actor,event,session_id,target_uid,assigned_role,version,reason)
      values(target,s.uid,'selected',s.audit_id,s.uid,m.role,m.version,'business selection');
      return true;
    end $$;
    create function end_session() returns void language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare s sessions;
    begin
      delete from sessions where sid=current_setting('app.sid',true) returning * into s;
      if s.selected is not null then
        insert into audit_events(bid,actor,event,session_id,target_uid,assigned_role,version,reason)
        select s.selected,s.uid,'logout',s.audit_id,s.uid,role,version,'user sign-out'
        from memberships where bid=s.selected and uid=s.uid;
      end if;
    end $$;

    create function issue_team(target uuid, address text, permission text, req uuid, code_hash text)
    returns boolean language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare s sessions; issued uuid;
    begin
      if current_role_for(target) is distinct from 'owner' or permission not in ('viewer','operator')
        then return false; end if;
      select * into strict s from sessions where sid=current_setting('app.sid',true) for update;
      insert into invitations(token,email,role,bid,actor,request_id)
        values(code_hash,address,permission,target,s.uid,req)
        on conflict (bid,actor,request_id) do nothing returning id into issued;
      if issued is null then
        return exists(select from invitations where bid=target and actor=s.uid and request_id=req
          and email=address and role=permission and token=code_hash and used_at is null
          and expires>clock_timestamp());
      end if;
      insert into audit_events(bid,actor,event,invitation_id,assigned_role,session_id,reason)
        values(target,s.uid,'invited',issued,permission,s.audit_id,'team invitation');
      return true;
    end $$;

    create function redeem(code text, company text, lang text) returns uuid
    language plpgsql security definer set search_path=pg_catalog,public,pg_temp as $$
    declare s sessions; i invitations; target uuid; v bigint;
    begin
      select * into s from sessions where sid=current_setting('app.sid',true)
        and expires>clock_timestamp() for update;
      if not found then return null; end if;
      select * into i from invitations where token=code and email=s.email
        and used_at is null and expires>clock_timestamp() for update;
      if not found then return null; end if;
      target:=i.bid;
      if target is null then
        if not s.mfa or i.role!='owner' or btrim(company)='' or btrim(lang)='' then return null; end if;
        insert into businesses(name,language) values(company,lang) returning bid into target;
      elsif i.role not in ('viewer','operator') or not exists(
        select from memberships where bid=target and uid=i.actor and active and role='owner' for share
      ) then return null;
      end if;
      insert into memberships(bid,uid,role) values(target,s.uid,i.role)
        on conflict(bid,uid) do update set active=true,role=excluded.role
        where not memberships.active and i.issued_at>memberships.revoked_at
        returning version into v;
      if not found then return null; end if;
      update invitations set used_at=clock_timestamp() where token=code;
      if i.bid is null and i.issued_by is not null then
        insert into audit_events(bid,db_actor,event,invitation_id,assigned_role,reason,occurred_at)
          values(target,i.issued_by,'owner_invited',i.id,i.role,'first owner provisioning',i.issued_at);
      end if;
      insert into audit_events(bid,actor,event,target_uid,invitation_id,assigned_role,version,reason)
        values(target,s.uid,case when v=1 then 'joined' else 'reactivated' end,s.uid,i.id,i.role,
          v,'accepted invitation');
      return target;
    end $$;

    drop trigger revoke_sessions on memberships;
    create function membership_history() returns trigger language plpgsql security definer
    set search_path=pg_catalog,public,pg_temp as $$
    declare why text;
    begin
      if (new.active,new.role) is not distinct from (old.active,old.role) then return new; end if;
      new.version:=old.version+1;
      if not old.active and new.active then
        -- Redemption appends the invitation-linked event. Direct admin changes also need a record.
        if session_user='twerz_runtime' then return new; end if;
        why:='admin_reactivated';
      elsif not new.active then
        new.revoked_at:=clock_timestamp();
        why:='removed';
      else why:='role_changed';
      end if;
      insert into audit_events(bid,db_actor,event,target_uid,assigned_role,previous_role,version,reason)
        values(new.bid,session_user,why,new.uid,new.role,old.role,new.version,'membership administration');
      with removed as (delete from sessions where uid=new.uid returning audit_id)
        insert into audit_events(bid,db_actor,event,target_uid,session_id,version,reason)
        select new.bid,session_user,'session_revoked',new.uid,audit_id,new.version,why from removed;
      update invitations set expires=least(expires,clock_timestamp())
        where bid=new.bid and actor=new.uid and used_at is null;
      return new;
    end $$;
    create trigger record_membership before update on memberships
      for each row execute function membership_history();
    """)
    for signature in (*AUTH, *ACCESS, "membership_history()"):
        op.execute(f"alter function {signature} owner to twerz_schema")
        op.execute(f"revoke all on function {signature} from public")
    for signatures, role in ((AUTH, "twerz_identity"), (ACCESS, "twerz_runtime")):
        op.execute(f"grant execute on function {', '.join(signatures)} to {role}")


def downgrade() -> None:
    role_checks("true")
    op.execute("drop trigger record_membership on memberships")
    for signature in (*AUTH, *ACCESS, "membership_history()"):
        op.execute(f"drop function {signature}")
    op.execute("""
    create trigger revoke_sessions after update on memberships for each row execute function remove_access();
    drop index sessions_by_user, challenges_expiry, sessions_expiry, invitations_expiry;
    -- Refuse to discard administrative actor attribution on a populated database.
    alter table audit_events alter column actor set not null,
        drop constraint actor_known, drop column db_actor, drop column target_uid,
        drop column invitation_id, drop column assigned_role, drop column previous_role,
        drop column session_id, drop column reason;
    alter table invitations drop column id, drop column issued_at, drop column issued_by;
    alter table memberships drop column revoked_at;
    alter table sessions drop column audit_id;
    alter table challenges disable row level security;
    grant select,insert on users to twerz_runtime;
    grant select,insert,delete on sessions,challenges to twerz_runtime;
    grant update(selected) on sessions to twerz_runtime;
    grant insert on invitations,audit_events to twerz_runtime;
    grant execute on function accept_invite(text,text,text) to twerz_runtime;
    """)
