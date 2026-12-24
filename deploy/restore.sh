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
$compose stop caddy backend worker
# One transaction: a failed restore leaves the current database untouched.
$compose exec -T postgres pg_restore -U civiclens -d civiclens --clean --if-exists --single-transaction < "$source/database.dump"
$compose run --rm -T --no-deps backend sh -c 'find /data/documents -mindepth 1 -delete && tar -C /data/documents -xf -' < "$source/documents.tar"
$compose up -d
