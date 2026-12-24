# Operations

Commands assume this shortcut:

```sh
alias civic='docker compose -f docker-compose.prod.yml --env-file deploy/production.env'
alias civic-cli='civic exec backend python -m app.cli'
```

## Watch

- `civic ps`: backend is healthy when the database and storage work. A worker is unhealthy after five minutes without progress.
- `civic-cli analyses stats`: queue length, longest wait, outcomes and tokens in 24 hours. Alert when `oldest_queued_seconds` passes 900 or failures rise.
- `civic logs backend worker`: JSON lines. Exception messages are left out because they can quote documents; the class and stack remain. Each response has an `X-Request-ID` that matches `request_id` in the log.
- Nothing sends alerts by itself. Connect an uptime check and a log collector.

## Problems

| Symptom | What to do |
|---|---|
| Jobs stay queued | `civic ps` and `civic logs worker`. Restart with `civic restart worker`; jobs are safe. |
| Job stuck in processing | A worker recovers it when its lease expires (5 minutes). By hand: `civic-cli analyses recover-stale --dry-run`, then without the flag. |
| Questions stay queued | `civic logs answerer`, then `civic restart answerer`. |
| Every analysis fails | Read the error on the analysis. 401 is the API key, 429 with "insufficient_quota" in OpenAI's console is billing. |
| OpenAI is down | `civic stop worker`. Requests keep queueing. Start it again when the service returns. |
| Uploads fail with 500 | Check disk space, then `/health/ready` through `civic ps`. |
| Search misses a document | `civic-cli documents index` adds missing documents. `documents index --all` rebuilds everything. Both are safe to repeat. |
| Database is down | The API answers 500 and workers retry every 10 seconds. Both recover on their own. |

## Accounts

```sh
civic-cli users create --email person@example.org
civic-cli users reset-password --email person@example.org   # also ends their sessions
civic-cli users revoke-sessions --email person@example.org
civic-cli users deactivate --email person@example.org       # blocks login, keeps documents
civic-cli sessions purge --help
civic-cli documents list-unowned                            # legacy rows; see also: documents assign
```

Anyone who can run these commands controls every account. Limit SSH access accordingly.

## Backup and restore

`deploy/backup.sh DIRECTORY` daily from cron. Copy the result off the server, encrypted, and delete old copies on a schedule: a deleted document stays in backups until they are removed.

`deploy/restore.sh BACKUP_DIRECTORY --yes` replaces all current data. It checks both files first, while the site keeps running. If the database cannot be restored, it stays as it was and the site starts again. The site is offline for well under a minute with little data; practise with your own to know the real time. Analyses that were waiting when the backup was made will run after the restore.

## Investigate an incident

1. Save the evidence: `civic logs --no-color > incident.log` and a backup.
2. Contain it: revoke sessions or deactivate the account.
3. The `audit_events` table records logins, account changes, deletions, analysis requests and recoveries:

   ```sh
   civic exec postgres psql -U civiclens -c "select * from audit_events order by id desc limit 50"
   ```
4. If a secret may have leaked, replace it in `deploy/production.env` and run `up -d` again. Change the database password inside PostgreSQL first (`\password civiclens` in `psql`).
