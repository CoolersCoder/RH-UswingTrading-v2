#!/bin/bash
# 停止 v2 双端口服务。
set -uo pipefail

for port in "${APP_PORT:-8500}" "${WEB_PORT:-8501}"; do
  pids=$(lsof -ti tcp:"$port" 2>/dev/null || true)
  if [ -n "$pids" ]; then
    echo "stopping port $port (pids: $pids)"
    kill $pids 2>/dev/null || true
  fi
done
echo "stopped."
