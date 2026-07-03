#!/bin/bash
# 安装/更新 launchd 常驻服务 (开机自启 + 崩溃自动拉起)。幂等可重跑。
# 之后管理方式:
#   launchctl kickstart -k gui/$(id -u)/com.swing2.backend   # 重启后端
#   launchctl bootout gui/$(id -u)/com.swing2.backend        # 卸载
set -euo pipefail
cd "$(dirname "$0")/.."

UID_N=$(id -u)
mkdir -p logs ~/Library/LaunchAgents

# 前提: 前端必须已 build (next start 跑的是产物)
if [ ! -d web/.next ]; then
  echo "web/.next 不存在 — 先执行: cd web && npm run build" >&2
  exit 1
fi

# 停掉手动跑的进程 (避免双实例 —— v1 事故)
./stop.sh || true

for svc in com.swing2.backend com.swing2.web; do
  cp "scripts/launchd/$svc.plist" ~/Library/LaunchAgents/
  launchctl bootout "gui/$UID_N/$svc" 2>/dev/null || true
  launchctl bootstrap "gui/$UID_N" ~/Library/LaunchAgents/"$svc.plist"
  echo "installed $svc"
done

sleep 3
for i in $(seq 1 20); do
  body=$(curl -fsS http://127.0.0.1:8500/healthz 2>/dev/null || true)
  if echo "$body" | grep -q '"swing2"'; then
    echo "backend healthy: $body"
    break
  fi
  [ "$i" = 20 ] && { echo "backend 未就绪, 看 logs/backend.log" >&2; exit 1; }
  sleep 1
done
curl -fsS -o /dev/null -w "web: %{http_code}\n" http://localhost:8501/ || echo "web 未就绪, 看 logs/web.log"
echo "done — 服务已常驻 (开机自启/崩溃自动拉起)"
