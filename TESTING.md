# Testing

CivicLens has a small automated backend suite and two frontend checks. The suite does not load Hugging Face models, and it does not connect to Postgres, Redis, or Docker.

## Install backend test dependencies

From the repository root, with the same Python environment that already has FastAPI:

```powershell
python -m pip install -r backend/requirements-dev.txt
```

That file installs `pytest`, `httpx`, and `alembic`. It does not install Torch or Transformers.

The app import also needs the existing API packages: FastAPI, Pydantic, and `python-multipart`. Those are already listed in `backend/requirements.txt`. Do not install that full file just to run tests. It pulls Torch and would change the local ML stack.

`httpx` is what FastAPI's `TestClient` uses to call the app in-process. There is no listening port and no separate server.

## Run backend tests

```powershell
cd backend
python -m pytest
```

Expected result on the current code: **pytest green with 1 xfailed**. The xfailed test is deliberate. See "Known defects" below. Configuration tests live in `backend/tests/test_config.py`. Model tests in `backend/tests/test_models.py` inspect SQLAlchemy metadata and do not open a database connection. Migration tests in `backend/tests/test_migrations.py` render Alembic SQL offline and check that Compose no longer initializes tables from `sql/schema.sql`. They do not apply a migration. Storage and extraction unit tests cover local filesystem keys and PDF/TXT extraction without calling AI models. Provider tests in `backend/tests/test_openai_provider.py` mock the OpenAI SDK and never call the network.

To see the question-answering assertion fail in full:

```powershell
cd backend
python -m pytest tests/test_document_analysis.py::test_ask_passes_uploaded_document_to_qa_pipeline --runxfail
```

`--runxfail` turns that expected failure into a normal failure so the diff is visible. The default `python -m pytest` run should stay green apart from the xfail line.

## Run frontend checks

`frontend/package.json` scripts are `dev`, `build`, `start`, and `lint`. There is no `typecheck` script. TypeScript is checked with the compiler directly. `tsconfig.json` already sets `"noEmit": true`.

```powershell
cd frontend
npx tsc --noEmit
npm run build
```

`npx tsc --noEmit` passes.

`npm run build` compiles, then fails while collecting page data for `/api/documents/upload`:

```text
Error: HUGGINGFACE_API_KEY is not set in environment variables
Error: Failed to collect page data for /api/documents/upload
```

Cause: `frontend/src/lib/ai.ts` throws at import time when `HUGGINGFACE_API_KEY` is missing, and `frontend/src/app/api/documents/upload/route.ts` imports that module. Next.js loads the route while building. Do not invent a key to hide this. `/analyze` does not use this route; it calls the FastAPI process directly.

The build also warns that `experimental.serverActions: true` in `frontend/next.config.js` is invalid on Next.js 14.1.0. That warning is not the build failure.

## What the tests mock

`backend/tests/conftest.py` runs before the app is imported.

- `torch`, `transformers`, and `pdfminer` are replaced with in-memory stubs. Importing the app executes `backend/app/ai/models.py`, and that file imports Torch and Transformers at the top. Replacing `sys.modules` first means those imports never load the real libraries or a Hugging Face cache.
- `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`, and `HF_DATASETS_OFFLINE` are set as a backstop so a missed stub cannot download weights.
- `DATABASE_URL` points at `127.0.0.1:1`, a closed port. Importing settings does not create an engine. `get_engine()` calls `create_engine`, which still does not connect until a query runs. The configuration tests never issue a query.
- The `client` fixture replaces `AIModels.initialize_models` with a function that does nothing. `TestClient` still fires the real startup event in `backend/main.py`. The event no longer calls `from_pretrained`.
- Text-upload tests replace `analyze_document_backend` with a fixture dict. The test checks that the HTTP response carries that dict's fields. It does not claim those strings came from a model.

No test requires PostgreSQL, Redis, Docker, a GPU, or a network connection.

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

### Phase 1D.1 insight analysis fields

Revision `add_insight_analysis_fields` adds nullable columns on `insights` (`result_json` JSONB, analysis metadata, `error_message`, `completed_at`) plus index `idx_insights_document_id_generated_at`. It does not backfill status on legacy pipeline rows.

Apply against a dedicated CivicLens database only:

```powershell
cd backend
$env:DATABASE_URL = "postgresql://USER:PASSWORD@HOST:PORT/civiclens"
python -m alembic upgrade head
```

Downgrade only the new revision:

```powershell
python -m alembic downgrade add_document_ingestion_fields
```

### OpenAI provider (no real calls in CI)

Set `OPENAI_API_KEY`, optional `OPENAI_MODEL` (default `gpt-4o-mini`), optional `OPENAI_TIMEOUT` (default `60`). Startup does not require these. Provider unit tests mock the SDK:

```powershell
cd backend
python -m pytest tests/test_openai_provider.py tests/test_analysis_schemas.py tests/test_insight_analysis_fields.py -q
```

When analysis is later invoked against OpenAI, extracted document text is sent to a hosted provider. Retention and data handling follow OpenAI's applicable terms and your account settings—do not assume zero retention.

### Phase 1D.2 document analysis engine (no real provider calls)

The analysis service prepares text, chunks, calls an injected `AnalysisProvider`, verifies evidence quotations against prepared text, and consolidates results. It does not persist insights or expose HTTP endpoints.

Optional settings: `ANALYSIS_CHUNK_SIZE` (4000), `ANALYSIS_CHUNK_OVERLAP` (400), `ANALYSIS_MAX_CHUNKS` (40), `ANALYSIS_MAX_PROVIDER_CALLS` (45), `ANALYSIS_MAX_OUTPUT_TOKENS` (4096), `ANALYSIS_CHARS_PER_TOKEN` (4.0).

```powershell
cd backend
python -m pytest tests/test_text_preparation.py tests/test_chunking.py tests/test_evidence.py tests/test_analysis_service.py -q
```

### Phase 1D.3 analysis API and persistence

`POST /api/documents/{id}/analyze` creates an Insight (`processing` → `completed`/`failed`), committing the processing row before any provider call. History endpoints exclude legacy pipeline Insights (`analysis_status` null). Concurrent in-flight analyses are blocked by application check plus partial unique index `uq_insights_one_processing_per_document`.

```powershell
cd backend
python -m pytest tests/test_analysis_api.py -q
python -m alembic heads
python -m alembic upgrade head --sql
```

### Phase 1D.5 isolated PostgreSQL verification

Requires Docker Desktop. Starts disposable container `civiclens_1d5_pg_verify` on host port **55435**, upgrades Alembic to head, checks JSONB/indexes/legacy inserts, then removes that container and volume only:

```powershell
cd backend
python scripts/stage_1d5_pg_verify.py
```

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

## Tests that need a database later

Not in this suite:

- Saving an upload and reading it back.
- Asking a question against a row stored for that document id.
- Executing Alembic against Postgres, or running the pipeline loader against Postgres.

Add those only against a dedicated CivicLens database, not against whatever is already listening on port 5432.

## Known defects the suite does not treat as correct

These are recorded so a later change cannot silently bless them.

**Question answering uses a hardcoded paragraph.** `POST /api/documents/{document_id}/ask` in `backend/app/api/document.py` does not load the uploaded file. It passes a fixed paragraph about `.IN` domain registration to the QA pipeline. `test_ask_passes_uploaded_document_to_qa_pipeline` asserts the future behavior: the context given to the pipeline must be the uploaded text. The test is marked `xfail(strict=True)`. A normal run reports it as an expected failure. If the endpoint is fixed and the test starts passing, pytest fails the run until the `xfail` marker is removed. Do not edit the assertion to expect the hardcoded paragraph.

**Summary and sentiment by id are placeholders.** `GET /{document_id}/summary` returns a generated sentence that includes the word "placeholder". `GET /{document_id}/sentiment` returns the fixed scores 0.6, 0.3, and 0.1. The tests only check HTTP 200 and the JSON keys (`summary`, `complexity`, and the three sentiment labels). They do not assert those placeholder values.

**Upload is not stored.** The upload handler returns an id and does not write a database row. The question-answering test cannot read the document back, because there is nothing to read. Persistence belongs to a later phase.

**Word uploads are rejected.** A `.docx` content type returns HTTP 400 with "Unsupported file type". The same message still says a Word document is acceptable. The test checks the status and the "Unsupported file type" text. It does not treat that copy as correct product language.

**Production build depends on a key at import time.** Described under frontend checks above.
