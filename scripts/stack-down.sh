#!/usr/bin/env bash
P=${MI_PREFIX:-mi}
docker rm -f "$P-glpi" "$P-db" "$P-mail" >/dev/null 2>&1 || true
