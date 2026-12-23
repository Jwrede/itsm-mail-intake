#!/usr/bin/env bash
# Start GreenMail (SMTP 3025, IMAP 3143), MariaDB and GLPI (official image) on one Docker network.
# GLPI on 127.0.0.1:${GLPI_PORT:-18081}, GreenMail SMTP on 127.0.0.1:${SMTP_PORT:-13025}, IMAP on 127.0.0.1:${IMAP_PORT:-13143}.
# Enables the legacy REST API and opens the API client to all addresses (test setup only).
set -euo pipefail
GLPI_IMAGE=${GLPI_IMAGE:-glpi/glpi:11.0.14}
DB_IMAGE=${DB_IMAGE:-mariadb:11.4}
MAIL_IMAGE=${MAIL_IMAGE:-greenmail/standalone:2.1.7}
PORT=${GLPI_PORT:-18081}
NET=${MI_NET:-mailintake}
P=${MI_PREFIX:-mi}
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null 2>&1 \
  || docker network create --subnet "${MI_SUBNET:-10.77.0.0/24}" "$NET" >/dev/null
docker run -d --rm --name "$P-mail" --network "$NET" -p "127.0.0.1:${SMTP_PORT:-13025}:3025" -p "127.0.0.1:${IMAP_PORT:-13143}:3143" \
  -e GREENMAIL_OPTS="-Dgreenmail.setup.test.smtp -Dgreenmail.setup.test.imap -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.auth.disabled -Dgreenmail.verbose=false" \
  "$MAIL_IMAGE" >/dev/null
docker run -d --rm --name "$P-db" --network "$NET" --tmpfs /var/lib/mysql \
  -e MARIADB_ROOT_PASSWORD=root -e MARIADB_DATABASE=glpi -e MARIADB_USER=glpi -e MARIADB_PASSWORD=glpi "$DB_IMAGE" >/dev/null
docker run -d --rm --name "$P-glpi" --network "$NET" -p "127.0.0.1:$PORT:80" \
  -e GLPI_CRONTAB_ENABLED=0 -e GLPI_DB_HOST="$P-db" -e GLPI_DB_PORT=3306 -e GLPI_DB_NAME=glpi -e GLPI_DB_USER=glpi -e GLPI_DB_PASSWORD=glpi \
  "$GLPI_IMAGE" >/dev/null
for i in $(seq 1 150); do
  docker logs "$P-glpi" 2>&1 | grep -c "installation completed" >/dev/null && break
  sleep 2
done
docker logs "$P-glpi" 2>&1 | grep -c "installation completed" >/dev/null || { docker logs "$P-glpi" | tail -30; exit 1; }
docker exec "$P-glpi" php bin/console config:set enable_api 1 >/dev/null
docker exec "$P-glpi" php bin/console config:set enable_api_login_credentials 1 >/dev/null
docker exec "$P-db" mariadb -uglpi -pglpi glpi -e \
  "UPDATE glpi_apiclients SET ipv4_range_start=0, ipv4_range_end=4294967295 WHERE id=1"
for i in $(seq 1 30); do
  curl -sf -u glpi:glpi "http://127.0.0.1:$PORT/apirest.php/initSession" >/dev/null && { echo "GLPI ready on http://127.0.0.1:$PORT"; exit 0; }
  sleep 2
done
echo "GLPI API not reachable"; exit 1
