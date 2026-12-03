#!/bin/sh
# Monta as URLs das calculadoras a partir dos hosts internos (Render: fromService host) e sobe a API
# como usuário sem privilégios. O disco persistente (/data) guarda o SQLite das chaves e pedidos.
set -eu
if [ -z "${RTC_REGIME_GERAL_URL:-}" ] && [ -n "${REGIME_HOST:-}" ]; then
  export RTC_REGIME_GERAL_URL="http://${REGIME_HOST}:8080/api"
fi
if [ -z "${RTC_SIMPLES_NACIONAL_URL:-}" ] && [ -n "${SIMPLES_HOST:-}" ]; then
  export RTC_SIMPLES_NACIONAL_URL="http://${SIMPLES_HOST}:8082/api"
fi
pasta=$(dirname "${RTC_API_BANCO:-/data/rtc-api.db}")
mkdir -p "$pasta"
if [ "$(id -u)" = "0" ]; then
  chown rtc "$pasta" "$pasta"/* 2>/dev/null || chown rtc "$pasta"
  exec setpriv --reuid=rtc --regid=rtc --init-groups rtc-api --host 0.0.0.0 --port "${PORT:-8000}"
fi
exec rtc-api --host 0.0.0.0 --port "${PORT:-8000}"
