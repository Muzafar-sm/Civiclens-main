# CivicLens

CivicLens analyses government documents. Upload a policy, report or notification and get a summary, key findings, entities, dates, figures and topics. Each finding keeps a quotation that is checked against the document.

https://github.com/user-attachments/assets/960659a9-1b26-4db6-83b5-ae9b03a8320c

**Status:** not yet in production. Search and question answering work, but no AI model has been measured on the evaluation set yet.

## Run it locally

You need Docker.

```sh
docker compose up --build
docker compose exec backend python -m app.cli users create --email you@example.org
```

Open http://localhost:3000 and sign in. To run analyses, put `OPENAI_API_KEY=your-gemini-key` in a `.env` file first ([get a key](https://aistudio.google.com/apikey)). Document text is then sent to Google Gemini. On its free plan, use public documents only: Google uses the text to improve its products.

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
