# Operations

Commands assume this shortcut:

```sh
alias civic='docker compose -f docker-compose.prod.yml --env-file deploy/production.env'
alias civic-cli='civic exec backend python -m app.cli'
```

## Watch

- `civic ps`: backend is healthy when the database and storage work. A worker is unhealthy after five minutes without progress.
- `civic-cli analyses stats`: queues, longest waits, outcomes and tokens in 24 hours.
- `civic logs backend worker`: JSON lines. Exception messages are left out because they can quote documents; the class and stack remain. Each response has an `X-Request-ID` that matches `request_id` in the log.
- `deploy/check.sh /srv/backups` prints problems and is silent otherwise: a container that is not healthy, an analysis waiting for an hour or a question for five minutes, mostly failing jobs, a disk over 85% full, no backup for 26 hours.

### Set up alerts and backups

`crontab -e` on the server, with a working mail command so that cron can send output:

```
MAILTO=you@example.org
0 2 * * *    BACKUP_RECIPIENT=KEY_ID /srv/civiclens/deploy/backup.sh /srv/backups > /dev/null
*/10 * * * * /srv/civiclens/deploy/check.sh /srv/backups
30 3 * * *   find /srv/backups -mindepth 1 -maxdepth 1 -mtime +30 -exec rm -r {} +
```

While a problem lasts, `check.sh` sends mail on every run. It cannot report that the whole server is down, so also use an uptime service on `https://DOMAIN/`. Send yourself a test: `docker compose ... stop answerer`, wait ten minutes, start it again.

## Problems

| Symptom | What to do |
|---|---|
| Jobs stay queued | `civic ps` and `civic logs worker`. Restart with `civic restart worker`; jobs are safe. |
| Job stuck in processing | A worker recovers it when its lease expires (5 minutes). By hand: `civic-cli analyses recover-stale --dry-run`, then without the flag. |
| Questions stay queued | `civic logs answerer`, then `civic restart answerer`. |
| Every analysis fails | Read the error on the analysis. 400, 401 or 403 is usually the API key. 429 is a Gemini rate or quota limit: check the project in [AI Studio](https://aistudio.google.com). |
| Gemini is down | `civic stop worker`. Requests keep queueing. Start it again when the service returns. |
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

`deploy/backup.sh DIRECTORY` makes one backup. Copy it off the server, and delete old copies on a schedule: a deleted document stays in backups until they are removed. The privacy policy tells users this.

To encrypt backups, make a key on another computer and keep the private part there, with a copy in a safe place. **Without it the backups cannot be read by anyone.**

```sh
gpg --quick-generate-key "CivicLens backup"          # on your computer
gpg --export "CivicLens backup" > backup-key.gpg     # copy this file to the server
gpg --import backup-key.gpg                          # on the server
gpg --list-keys                                      # shows KEY_ID for the crontab
```

To restore an encrypted backup, decrypt it where the private key is, then copy the folder to the server:

```sh
mkdir restore && gpg -d 20260101T020000Z.tar.gpg | tar -C restore -xf -
```

`deploy/restore.sh BACKUP_DIRECTORY --yes` replaces all current data. It checks both files first, while the site keeps running. If the database cannot be restored, it stays as it was and the site starts again. The site is offline for well under a minute with little data; practise with your own to know the real time. Analyses that were waiting when the backup was made will run after the restore.

## Investigate an incident

1. Save the evidence: `civic logs --no-color > incident.log` and a backup.
2. Contain it: revoke sessions or deactivate the account.
3. The `audit_events` table records logins, account changes, deletions, analysis requests and recoveries:

   ```sh
   civic exec postgres psql -U civiclens -c "select * from audit_events order by id desc limit 50"
   ```
4. If a secret may have leaked, replace it in `deploy/production.env` and run `up -d` again. Change the database password inside PostgreSQL first (`\password civiclens` in `psql`).
