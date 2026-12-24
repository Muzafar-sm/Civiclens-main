# Deployment

One Linux server with Docker, about 4 GB of memory, ports 80 and 443 open, and a domain pointing to it. The setup has been tested on one computer with Docker, including crashes, backup and restore, but **not yet on a public server** with a real domain and certificate.

## First installation

```sh
cp deploy/production.env.example deploy/production.env
chmod 600 deploy/production.env    # then fill in every value
docker compose -f docker-compose.prod.yml --env-file deploy/production.env up -d --build
docker compose -f docker-compose.prod.yml --env-file deploy/production.env exec backend \
  python -m app.cli users create --email you@example.org
```

Caddy obtains the TLS certificate. Migrations run once before the API and workers start.

Check afterwards:

1. `https://DOMAIN` loads and `https://DOMAIN/health/ready` returns the website's 404 page, not health data.
2. Sign in, upload a document, run an analysis, delete the document.
3. `docker compose ... ps` shows backend and workers as healthy.
4. Set up the [scheduled backups and alerts](OPERATIONS.md#set-up-alerts-and-backups), and restore one backup on another machine.
5. Read the privacy policy, terms and disclaimer pages as the responsible organisation. They are drafts, not legal advice.

## Updates and rollback

Back up first, then pull the new version and run the same `up -d --build` command. Running analyses return to the queue.

After the update that adds keyword search, make existing documents searchable once:

```sh
docker compose -f docker-compose.prod.yml --env-file deploy/production.env exec backend \
  python -m app.cli documents index
```

To roll back, check out the previous version and rebuild. If the update included a migration, also restore the backup made before it, instead of downgrading. The restore replaces the whole database, so an older backup works.

## Environment variables

Set in `deploy/production.env`:

| Variable | Meaning |
|---|---|
| `DOMAIN` | Public host name. Changing it needs a frontend rebuild. |
| `POSTGRES_PASSWORD` | Letters and digits only |
| `OPENAI_API_KEY` | Used by the workers only |
| `OPENAI_MODEL`, `OPENAI_REASONING_EFFORT` | A model without a known price also needs `OPENAI_INPUT_PRICE` and `OPENAI_OUTPUT_PRICE` |
| `ANALYSIS_MAX_COST_USD` | Refuse an analysis whose estimated maximum cost is higher |
| `ANALYSIS_WORKERS` | Analyses that run at the same time |
| `ANALYSIS_DAILY_LIMIT_PER_USER`, `QUESTIONS_DAILY_LIMIT_PER_USER` | Cost control |

`docker-compose.prod.yml` sets the rest. Every backend setting, with its default, is described in [.env.example](../.env.example). In production the API refuses to start without HTTPS origins and secure cookies.
