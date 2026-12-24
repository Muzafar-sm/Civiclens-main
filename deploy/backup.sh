#!/bin/sh
# Back up the database and the uploaded files. Run daily from cron:
#   deploy/backup.sh /srv/backups
# Set BACKUP_RECIPIENT to a GPG key ID to encrypt it. Import only the public key
# here and keep the private key elsewhere: then this server cannot read its old
# backups. Copy the result to another machine: it holds every document.
set -eu
umask 077
cd "$(dirname "$0")/.."
target="${1:?usage: backup.sh DIRECTORY}/$(date -u +%Y%m%dT%H%M%SZ)"
compose="docker compose -f docker-compose.prod.yml --env-file deploy/production.env"
mkdir -p "$target"
# A failed backup leaves nothing, so check.sh notices and no unencrypted copy stays.
trap 'rm -rf "$target" "$target.part"' EXIT
# Database first: a file uploaded in between is then only an unused extra.
$compose exec -T postgres pg_dump -U civiclens -Fc civiclens > "$target/database.dump"
$compose exec -T backend tar -C /data/documents -cf - . > "$target/documents.tar"
# Fails here, not on the day of a restore, if a file cannot be read to its end.
$compose exec -T postgres pg_restore -f /dev/null < "$target/database.dump"
tar -tf - < "$target/documents.tar" > /dev/null
if [ -n "${BACKUP_RECIPIENT:-}" ]; then
  tar -C "$target" -cf "$target/all.tar" database.dump documents.tar
  gpg --batch --yes --trust-model always --recipient "$BACKUP_RECIPIENT" \
    --output "$target.part" --encrypt "$target/all.tar"
  mv "$target.part" "$target.tar.gpg"
  rm -r "$target"
  target="$target.tar.gpg"
fi
trap - EXIT
echo "$target"
