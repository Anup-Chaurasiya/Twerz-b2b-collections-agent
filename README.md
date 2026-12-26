# VasooliGuard local stack

Use the application root. The earlier `frontend/` and `backend/` starters are independent.
Install Docker with Compose v2 or newer (Linux containers), uv 0.13.17 and Node 26.13.0 LTS with npm 11.20.0. uv can download Python 3.12.16. The first run needs registry access.

## Windows PowerShell

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose --env-file .env -f infra/compose.yaml up -d --wait db
docker compose --env-file .env -f infra/compose.yaml run --build --rm migrate
uv run --no-project --python 3.12.16 scripts/verify.py
```

Start each command in a separate PowerShell terminal at the root.

```powershell
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
uv run --directory services/core --locked python -m twerz.worker
npm.cmd --prefix apps/web run dev
```

## Linux

```sh
test -e .env || cp .env.example .env
docker compose --env-file .env -f infra/compose.yaml up -d --wait db
docker compose --env-file .env -f infra/compose.yaml run --build --rm migrate
uv run --no-project --python 3.12.16 scripts/verify.py
```

Use separate terminals at the root.

```sh
uv run --directory services/core --locked uvicorn twerz.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
uv run --directory services/core --locked python -m twerz.worker
npm --prefix apps/web run dev
```

## Inspect and stop

Open [service status](http://localhost:5173/status) and select Refresh. Vite forwards `/api` to FastAPI. [Liveness](http://127.0.0.1:8000/health/live) checks the API process. [Readiness](http://127.0.0.1:8000/health/ready) executes `SELECT 1`. Migration head is checked separately. The idle worker logs startup and shutdown to its terminal.

Use only synthetic data. The root `.env` supplies an explicit local environment and disposable password. Set the password before first boot. Changing it later does not rotate the existing volume's password. PostgreSQL binds to 127.0.0.1 port 55432. Other integrations stay disabled. See [identity setup](docs/ACCESS.md) for the explicit local flag and managed identity settings.

Stop Vite before rerunning verification because `npm ci` replaces dependencies. After API contract edits run `npm --prefix apps/web run generate` (use `npm.cmd` in PowerShell). Review the generated schema diff. CI runs the same verification script.

Stop the three foreground processes with Ctrl+C. Downgrading to 0001 deletes all identity and business records. Only on a disposable database, roll back Phase 04 and restore the schema with

```sh
uv run --directory services/core --locked alembic downgrade 0001
uv run --directory services/core --locked alembic upgrade head
```

To test a database outage on a disposable local stack, run `docker compose --env-file .env -f infra/compose.yaml stop db`. Check that `/health/live` still succeeds and `/health/ready` fails on the API. Run `docker compose --env-file .env -f infra/compose.yaml up -d --wait db` and confirm readiness recovers.

Run `docker compose --env-file .env -f infra/compose.yaml down` to stop Compose and preserve the named volume.
