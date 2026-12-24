#!/bin/sh
# Print each problem and exit 1 if there is one. Silent when all is well, so cron
# sends mail only when something needs attention:
#   deploy/check.sh /srv/backups
# It runs on the server, so it cannot report that the server itself is down.
set -u
cd "$(dirname "$0")/.."
backups="${1:?usage: check.sh BACKUP_DIRECTORY}"
compose="docker compose -f docker-compose.prod.yml --env-file deploy/production.env"
failed=0
problem() { echo "PROBLEM: $1"; failed=1; }

for service in caddy frontend backend worker answerer postgres; do
  states=$($compose ps -a --format '{{.State}} {{.Health}}' "$service" 2>/dev/null)
  if [ -z "$states" ]; then
    problem "$service does not exist, or Docker is not running"
  elif echo "$states" | grep -qvE '^running (healthy|starting)?$'; then
    problem "$service is not healthy: $(echo "$states" | sort | uniq -c | tr -s ' \n' ' ')"
  fi
done

if stats=$($compose exec -T backend python -m app.cli analyses stats 2>/dev/null); then
  value() { echo "$stats" | awk -v key="$1" '$1 == key { print $2 }'; }
  waiting=$(value oldest_queued_seconds)
  [ "$waiting" -le 3600 ] || problem "an analysis has waited $waiting seconds"
  waiting=$(value questions_oldest_queued_seconds)
  [ "$waiting" -le 300 ] || problem "a question has waited $waiting seconds"
  # Two or more, and at least half: one bad document is not an outage.
  for kind in "" questions_; do
    bad=$(value "${kind}failed_24h") good=$(value "${kind}succeeded_24h")
    [ "$bad" -lt 2 ] || [ "$bad" -lt "$good" ] || problem "${kind:-analyses_}failed_24h is $bad, succeeded is $good"
  done
else
  problem "queue statistics cannot be read; the database may be down"
fi

used=$(df -P "$backups" . 2>/dev/null | awk 'NR > 1 && $5 + 0 > max { max = $5 + 0 } END { print max + 0 }')
[ "$used" -le 85 ] || problem "a disk is ${used}% full"

# 26 hours: a daily backup may take a while.
find "$backups" \( -name documents.tar -o -name '*.tar.gpg' \) -mmin -1560 2>/dev/null | grep -q . \
  || problem "no backup in $backups from the last 26 hours"
exit $failed
