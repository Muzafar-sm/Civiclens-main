#!/bin/sh
# Back up the database and the uploaded files. Run daily from cron:
#   deploy/backup.sh /srv/backups
# Copy the result to another machine, encrypted: it holds every document.
set -eu
umask 077
cd "$(dirname "$0")/.."
target="${1:?usage: backup.sh DIRECTORY}/$(date -u +%Y%m%dT%H%M%SZ)"
compose="docker compose -f docker-compose.prod.yml --env-file deploy/production.env"
mkdir -p "$target"
# Database first: a file uploaded in between is then only an unused extra.
$compose exec -T postgres pg_dump -U civiclens -Fc civiclens > "$target/database.dump"
$compose exec -T backend tar -C /data/documents -cf - . > "$target/documents.tar"
# Fails here, not on the day of a restore, if the dump cannot be read.
$compose exec -T postgres pg_restore --list < "$target/database.dump" > /dev/null
echo "$target"
