"""Test-only overlay. Never installed by the application or shared Alembic chain."""

from fastapi import FastAPI
from sqlalchemy import Engine

from twerz.adapters.database import database
from twerz.api import create_app
from twerz.case_decisions import router
from twerz.config import Settings
from twerz.ledger import Clock


def require_test(engine: Engine) -> None:
    settings = Settings()
    if not (
        settings.env == "test"
        and settings.db_name.startswith("twerz_test_")
        and engine.url.database == settings.db_name
        and engine.url.host == "127.0.0.1"
        and settings.local_identity
        and not settings.issuer
    ):
        raise ValueError("Requires a disposable local test database")


def fixture_app(clock: Clock) -> FastAPI:
    runtime = database(Settings())
    require_test(runtime)
    app = create_app(clock, test_scanner=lambda _: True)
    app.state.case_engine = runtime
    app.state.case_clock = clock
    app.include_router(router)
    return app


def install(admin: Engine) -> None:
    require_test(admin)
    with admin.begin() as c:
        if c.exec_driver_sql("select to_regclass('public.case_reviews')").scalar():
            return
        c.exec_driver_sql("""
        create table case_reviews(
          bid uuid, request_id uuid, actor uuid not null default books_actor(),
          invoice uuid not null, version text not null, parent uuid,
          fingerprint text not null, entry jsonb not null,
          at timestamptz not null default clock_timestamp(),
          primary key(bid,request_id), unique(bid,invoice,request_id),
          unique(bid,parent),
          foreign key(bid,invoice,parent) references case_reviews(bid,invoice,request_id),
          foreign key(bid,invoice) references invoices,
          foreign key(bid,actor) references memberships
        );
        create unique index case_once on case_reviews(bid,invoice,version) where parent is null;
        alter table case_reviews owner to twerz_schema;
        alter table case_reviews enable row level security;
        grant select,insert on case_reviews to twerz_runtime;
        create policy readers on case_reviews for select using(current_role_for(bid) in ('owner','operator'));
        create policy writers on case_reviews for insert with check(
          current_role_for(bid) in ('owner','operator') and actor=books_actor());
        create function audit_case_review() returns trigger language plpgsql security definer
        set search_path=pg_catalog,public,pg_temp as $$
        begin
          insert into audit_events(bid,actor,event,reason,session_id)
          select new.bid,new.actor,'case_review','review '||new.request_id::text,audit_id
          from sessions where sid=current_setting('app.sid',true) and selected=new.bid and uid=new.actor;
          if not found then raise exception 'Invalid context'; end if;
          return new;
        end $$;
        alter function audit_case_review() owner to twerz_schema;
        revoke all on function audit_case_review() from public;
        create trigger case_audit after insert on case_reviews for each row execute function audit_case_review();
        """)
