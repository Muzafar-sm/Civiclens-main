# Testing

No automated test calls Gemini or any other AI service, needs a GPU, or connects to an existing database.

## Backend

Use a virtual environment so the pinned versions are the ones under test:

```powershell
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

Tests use in-memory or temporary SQLite databases and a temporary storage folder. `tests/conftest.py` points `DATABASE_URL` at a closed port, so a mistaken connection fails instead of reaching a real server. The OpenAI SDK is mocked or pointed at a local stub server.

`tests/test_search.py` is the exception: SQLite has no text search, so it starts a throwaway PostgreSQL cluster. It needs the PostgreSQL server programs (set `PG_BIN` if they are not found). Without them it is skipped locally and fails in CI.

SQLite does not reproduce PostgreSQL locking. The three `stage_*_pg_verify.py` scripts start a throwaway PostgreSQL cluster with the locally installed binaries, check migrations and concurrency, and delete it:

```powershell
cd backend
python scripts/stage_1d5_pg_verify.py   # every migration, document deletion
python scripts/stage_1d6_pg_verify.py   # accounts, ownership, leases
python scripts/stage_1f_pg_verify.py    # job queue, killed workers
```

## Frontend

```powershell
cd frontend
npm ci
npm test
npm run typecheck
npm run lint
npm run build
```

## Database migrations

Alembic is the authoritative schema mechanism. The baseline revision `initial_schema` creates `documents` and `insights`. Future schema changes are new files under `backend/alembic/versions/`. `sql/schema.sql` is historical reference only. Do not use it to initialize a database that Alembic will also migrate, and do not edit it instead of writing a revision.

Alembic reads `DATABASE_URL` through `backend/app/core/config.py`. `backend/alembic.ini` leaves `sqlalchemy.url` empty so a password is not stored in the repository. A missing `DATABASE_URL` raises the same error as the API: CivicLens does not pick a default host.

### Fresh Compose database

`docker-compose.yml` no longer mounts `sql/schema.sql` into `docker-entrypoint-initdb.d`. A new `postgres_data` volume starts with an empty database. The `migrate` service then runs `alembic upgrade head` against that database and exits. The `backend` service starts only after `migrate` succeeds. Postgres readiness is checked with `pg_isready` before migrate runs.

Migration is an explicit Compose step. It is not hidden inside FastAPI startup.

```powershell
docker compose up --build
```

That command starts containers. It modifies the Compose Postgres volume when migrate runs. Do not run it against a volume that already has application tables from the old SQL init path.

### Existing volumes initialized by `sql/schema.sql`

An older `postgres_data` volume may already contain `documents` and `insights` and have no `alembic_version` row. Do not:

- delete that volume automatically
- drop its tables automatically
- run `alembic upgrade head` against it (it will try to create tables that already exist)
- run `alembic stamp head` automatically

Safe adoption of such a volume is a manual, approved procedure after someone has inspected the live schema: confirm the tables match the models, then stamp the baseline revision so Alembic records that the schema is already present. That stamp is a database write. It is not part of this suite and is not automated.

Do not point Alembic at any other Postgres already listening on the machine unless that database is a dedicated empty CivicLens database you have identified.

### Inspection commands (no database modification)

```powershell
cd backend
python -m alembic history
python -m alembic heads
python -m alembic show initial_schema
python -m alembic show add_insight_analysis_fields
python -m alembic upgrade head --sql
python -m alembic downgrade add_insight_analysis_fields:add_document_ingestion_fields --sql
python -m alembic downgrade initial_schema:base --sql
```

`upgrade head --sql` and the `downgrade … --sql` forms print SQL. They do not connect. Review that SQL before applying anything. The upgrade output also creates Alembic's `alembic_version` table. That table is bookkeeping; it is not part of the application schema document.

### Generating a new migration (connects; review the file)

`--autogenerate` connects so it can compare the database with the models. Run it only against a confirmed CivicLens database, then read the generated file before anyone applies it.

```powershell
cd backend
python -m alembic revision --autogenerate -m "describe the change"
```

### Commands that modify a database

These are not part of the automated suite. They are not approved against an unknown or production database.

```powershell
cd backend
python -m alembic upgrade head
python -m alembic downgrade initial_schema:base
```

`upgrade head` applies every unapplied revision. `downgrade initial_schema:base` drops the indexes and tables created by the baseline, and Alembic then removes `alembic_version` because the target is the empty base. Neither command creates a database for you. Downgrade is destructive. Use it only on a disposable database that has been approved for that purpose.
