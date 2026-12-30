# CivicLens

CivicLens helps you read government documents. Upload a policy, report or notification, then:

- **Analyse it:** get a summary, key findings, entities, dates, figures and topics.
- **Ask questions:** about one document, beside its analysis, or about all your documents.
- **Search:** find passages by their words.

Findings and answers keep quotations that are checked against the document, and an answer links each one to its place in the text.

https://github.com/user-attachments/assets/960659a9-1b26-4db6-83b5-ae9b03a8320c

**Status:** not yet in production. Everything above works, but no AI model has been measured on the evaluation set yet.

## Built with

| Part | Technology |
|---|---|
| Website | Next.js, React, TypeScript, Tailwind CSS |
| API and workers | Python, FastAPI, SQLAlchemy, Alembic |
| Database, search and job queue | PostgreSQL |
| AI | Google Gemini, or any service with an OpenAI-compatible API |
| Running it | Docker Compose, with Caddy for HTTPS in production |

## Run it locally

You need Docker and a [Gemini API key](https://aistudio.google.com/apikey). Without a key, upload and search still work.

1. Create a file named `.env` in the project folder:

   ```
   OPENAI_API_KEY=your-gemini-key
   ```

2. Start CivicLens, then create your account. The second command asks for a password.

   ```sh
   docker compose up --build -d
   docker compose exec backend python -m app.cli users create --email you@example.org
   ```

3. Open http://localhost:3000 and sign in.

Analyses and questions send document text to Google Gemini. On its free plan, use public documents only: Google uses the text to improve its products.

## Documentation

- [Architecture, API and known limitations](docs/ARCHITECTURE.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Operations: monitoring, accounts, backups, incidents](docs/OPERATIONS.md)
- [Measuring analysis quality](docs/EVALUATION.md)
- [Free AI on your own computer](docs/LOCAL_AI.md)
- [Testing](TESTING.md)

## Layout

| Folder | Contents |
|---|---|
| `backend/` | FastAPI service, analysis worker, admin CLI, migrations |
| `frontend/` | Next.js application |
| `deploy/` | Production proxy, settings template, backup scripts |
| `pipeline/`, `models/`, `tracking/` | Separate ETL and Hugging Face demo, not part of the product |
