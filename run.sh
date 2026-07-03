#!/bin/bash
# RH-Swingtrading-v2 单监管启动: 后端 :8500 + 网页 :8501。
# 仿 v1 run.sh: 先清端口, 起服务, 等 /healthz 且校验是本服务在应答。
set -euo pipefail
cd "$(dirname "$0")"

BACKEND_PORT="${APP_PORT:-8500}"
WEB_PORT="${WEB_PORT:-8501}"
mkdir -p logs

kill_port() {
  local pids
  pids=$(lsof -ti tcp:"$1" 2>/dev/null || true)
  if [ -n "$pids" ]; then
    echo "killing port $1 (pids: $pids)"
    kill $pids 2>/dev/null || true
    sleep 1
  fi
}

kill_port "$BACKEND_PORT"
kill_port "$WEB_PORT"

echo "starting backend :$BACKEND_PORT"
nohup backend/.venv/bin/uvicorn app.main:app \
  --app-dir backend --host 127.0.0.1 --port "$BACKEND_PORT" \
  >> logs/backend.log 2>&1 &

for i in $(seq 1 30); do
  body=$(curl -fsS "http://127.0.0.1:$BACKEND_PORT/healthz" 2>/dev/null || true)
  if echo "$body" | grep -q '"swing2"'; then
    echo "backend healthy: $body"
    break
  fi
  if [ "$i" = 30 ]; then
    echo "backend failed to start; tail logs/backend.log:" >&2
    tail -20 logs/backend.log >&2
    exit 1
  fi
  sleep 1
done

if [ -d web/node_modules ]; then
  echo "starting web :$WEB_PORT"
  (cd web && nohup npm run start -- -p "$WEB_PORT" >> ../logs/web.log 2>&1 &) 2>/dev/null \
    || (cd web && nohup npm run dev -- -p "$WEB_PORT" >> ../logs/web.log 2>&1 &)
  echo "web starting on http://localhost:$WEB_PORT"
else
  echo "web/node_modules missing — run: cd web && npm install"
fi

echo "done. backend http://127.0.0.1:$BACKEND_PORT  web http://localhost:$WEB_PORT"
