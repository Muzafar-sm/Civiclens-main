#!/bin/sh
# Replace the database and uploaded files with a backup made by backup.sh.
#   deploy/restore.sh /srv/backups/20260101T020000Z --yes
set -eu
cd "$(dirname "$0")/.."
source="${1:?usage: restore.sh BACKUP_DIRECTORY --yes}"
[ "${2:-}" = "--yes" ] || { echo "This replaces ALL current data. Add --yes to continue." >&2; exit 1; }
[ -s "$source/database.dump" ] && [ -s "$source/documents.tar" ] || { echo "Incomplete backup: $source" >&2; exit 1; }
compose="docker compose -f docker-compose.prod.yml --env-file deploy/production.env"
$compose up -d --wait postgres
# Read both files to the end before stopping anything.
$compose exec -T postgres pg_restore -f /dev/null < "$source/database.dump"
tar -tf - < "$source/documents.tar" > /dev/null
$compose stop caddy backend worker answerer
# Everything is replaced, so a backup from before a migration restores too. It is
# one transaction, committed only if the whole backup was read without an error.
$compose exec -T postgres bash -o pipefail -c '
  { echo "BEGIN; DROP SCHEMA public CASCADE; CREATE SCHEMA public;" \
    && pg_restore -f - && echo "COMMIT;"; } \
  | psql -X -q -v ON_ERROR_STOP=1 -U civiclens -d civiclens' < "$source/database.dump" > /dev/null || {
  echo "Restore failed. The database was not changed. Starting the site again." >&2
  $compose up -d
  exit 1
}
$compose run --rm -T --no-deps backend sh -c 'find /data/documents -mindepth 1 -delete && tar -C /data/documents -xf -' < "$source/documents.tar"
$compose up -d
