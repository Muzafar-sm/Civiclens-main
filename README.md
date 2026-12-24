# CivicLens

CivicLens analyses government documents. Upload a policy, report or notification and get a summary, key findings, entities, dates, figures and topics. Each finding keeps a quotation that is checked against the document.

https://github.com/user-attachments/assets/960659a9-1b26-4db6-83b5-ae9b03a8320c

**Status:** not yet in production. Keyword search is available through the API. Question answering is not built, and analysis quality has not been measured.

## Run it locally

You need Docker.

```sh
docker compose up --build
docker compose exec backend python -m app.cli users create --email you@example.org
```

Open http://localhost:3000 and sign in. To run analyses, put `OPENAI_API_KEY=...` in a `.env` file first. Document text is then sent to OpenAI.

## Documentation

- [Architecture, API and known limitations](docs/ARCHITECTURE.md)
- [Deployment](docs/DEPLOYMENT.md)
- [Operations: monitoring, accounts, backups, incidents](docs/OPERATIONS.md)
- [Measuring analysis quality](docs/EVALUATION.md)
- [Testing](TESTING.md)

## Layout

| Folder | Contents |
|---|---|
| `backend/` | FastAPI service, analysis worker, admin CLI, migrations |
| `frontend/` | Next.js application |
| `deploy/` | Production proxy, settings template, backup scripts |
| `pipeline/`, `models/`, `tracking/` | Separate ETL and Hugging Face demo, not part of the product |
