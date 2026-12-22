#!/usr/bin/env bash
# release.sh — 平台发布统一入口（Platform Readiness STOP E13/G1）
# 默认流程：身份注入 → 迁移 preflight → 全量构建（stop-the-world）→ 滚动 up。
# --skip-build：复用已固定摘要的镜像，先执行数据库迁移，再做迁移 preflight。
# 两种流程随后都会等待健康状态并运行 13 门 Release Gate 冒烟。
# 用法：cd 仓库根 && bash scripts/release.sh [--skip-build]
# 纪律：生产发布只允许从干净且已提交的 Git 工作树构建。
set -uo pipefail
cd "$(dirname "$0")/.."

SKIP_BUILD=false
if [ "${1:-}" = "--skip-build" ]; then
  SKIP_BUILD=true
fi

HEAD_COMMIT="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
if [ "$HEAD_COMMIT" = "unknown" ]; then
  echo "[release][FATAL] 无法确定构建 commit（非 git 仓库？）"; exit 1
fi
if [ -z "${GIT_COMMIT:-}" ] || [ "$GIT_COMMIT" = "unknown" ]; then
  GIT_COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
else
  case "$GIT_COMMIT" in
    *[!0-9a-fA-F]*|"")
      echo "[release][FATAL] 注入的 GIT_COMMIT 不是有效十六进制提交号"; exit 1
      ;;
  esac
  if [ "${#GIT_COMMIT}" -lt 7 ] || [ "${#GIT_COMMIT}" -gt "${#HEAD_COMMIT}" ]; then
    echo "[release][FATAL] 注入的 GIT_COMMIT 长度无效"; exit 1
  fi
  case "$HEAD_COMMIT" in
    "$GIT_COMMIT"*) ;;
    *)
      echo "[release][FATAL] 注入的 GIT_COMMIT 与当前工作树 HEAD 不一致"; exit 1
      ;;
  esac
fi
if ! GIT_STATUS="$(git status --porcelain --untracked-files=normal 2>/dev/null)"; then
  echo "[release][FATAL] 无法读取 Git 工作树状态，拒绝发布"; exit 1
fi
if [ -n "$GIT_STATUS" ]; then
  echo "[release][FATAL] 发布工作树存在未提交或未跟踪文件；请从干净提交构建"; exit 1
fi
export GIT_COMMIT
export GIT_DIRTY=false
export BUILD_TIME="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
echo "[release] commit=$GIT_COMMIT build_time=$BUILD_TIME dirty=$GIT_DIRTY"

echo "== 0. Tool 契约 lock 漂移检测（治理 M1/M8）=="
if [ "$SKIP_BUILD" = "true" ]; then
  docker compose run --rm --no-deps \
    -e PYTHONPATH=/app \
    --entrypoint python db-migrate \
    -m backend.scripts.gen_tool_contract_lock --check \
    || { echo "[release][FATAL] 契约 lock 与代码漂移：先重新生成 lock 并随变更提交"; exit 1; }
else
  (cd backend && PYTHONPATH=".." python -m backend.scripts.gen_tool_contract_lock --check) \
    || { echo "[release][FATAL] 契约 lock 与代码漂移：先重新生成 lock 并随变更提交"; exit 1; }
fi

echo "== 1. Migration preflight =="
MIGRATION_IMAGE="${RELEASE_DB_MIGRATE_IMAGE:-agent-db-migrate}"
if [ "$SKIP_BUILD" = "true" ]; then
  echo "== 1.1 使用已固定摘要的镜像执行数据库迁移 =="
  docker compose run --rm db-migrate \
    || { echo "[release][FATAL] 数据库迁移执行失败，拒绝启动新版本服务"; exit 1; }

  docker compose run --rm --no-deps \
    -e PYTHONPATH=/app \
    -e PG_AUTHORITY_HOST=postgres \
    -e PG_AUTHORITY_PORT=5432 \
    --entrypoint python db-migrate \
    backend/scripts/verify_migration_state.py \
    || { echo "[release][FATAL] 迁移三层不一致，先核对当前镜像与数据库登记"; exit 1; }
else
  (cd backend && PYTHONPATH=".." python scripts/verify_migration_state.py --image "$MIGRATION_IMAGE") \
    || { echo "[release][FATAL] 迁移三层不一致，先重建 db-migrate 并核对登记"; exit 1; }
fi

if [ "$SKIP_BUILD" != "true" ]; then
  echo "== 2.1 解析构建镜像标签（不执行构建）=="
  bake_definition="$(docker compose build --print app agent-worker db-migrate)" || {
    echo "[release][FATAL] 无法预览构建目标；请升级 Docker Compose 以支持 build --print"
    exit 1
  }
  resolve_service_image() {
    local service="$1"
    printf '%s' "$bake_definition" |
      python -c '
import json
import sys

service = sys.argv[1]
try:
    tags = json.load(sys.stdin)["target"][service]["tags"]
except (KeyError, json.JSONDecodeError, TypeError) as exc:
    print(f"无法从 Bake 定义解析 {service} 镜像标签: {exc}", file=sys.stderr)
    raise SystemExit(1)
if len(tags) != 1 or not tags[0]:
    print(f"{service} 预期一个镜像标签，实际为 {tags!r}", file=sys.stderr)
    raise SystemExit(1)
print(tags[0])
' "$service"
  }
  for svc in app agent-worker db-migrate; do
    resolve_service_image "$svc" >/dev/null || {
      echo "[release][FATAL] 无法从构建定义解析 $svc 的镜像标签"; exit 1;
    }
  done

  echo "== 2. 全量构建（stop-the-world 发布形态，B10）=="
  docker compose build app rag-service mcp-service business-mock \
    agent-worker rag-index-worker maintenance-worker report-worker \
    metadata-shadow-worker beat cs-dispatcher db-migrate || exit 1
  # 构建身份硬校验（STOP G 教训：构建吞没 args 必须当场暴露）
  for svc in app agent-worker db-migrate; do
    image="$(resolve_service_image "$svc")" || {
      echo "[release][FATAL] 无法从构建定义解析 $svc 的镜像标签"; exit 1;
    }
    identity="$(docker image inspect \
      --format '{{range .Config.Env}}{{println .}}{{end}}' "$image" 2>/dev/null)" || {
      echo "[release][FATAL] 无法读取刚构建的 $svc 镜像身份（$image）"; exit 1;
    }
    got="$(printf '%s\n' "$identity" | grep -m1 '^GIT_COMMIT=' || true)"
    got_dirty="$(printf '%s\n' "$identity" | grep -m1 '^GIT_DIRTY=' || true)"
    got_time="$(printf '%s\n' "$identity" | grep -m1 '^BUILD_TIME=' || true)"
    echo "[release] $svc image=$image identity: ${got:-MISSING} ${got_time:-MISSING} ${got_dirty:-MISSING}"
    if [ "$got" != "GIT_COMMIT=$GIT_COMMIT" ]; then
      echo "[release][FATAL] $svc 构建身份与 GIT_COMMIT=$GIT_COMMIT 不一致（构建吞没 args）"
      exit 1
    fi
    if [ "$got_dirty" != "GIT_DIRTY=false" ] || [ "$got_time" != "BUILD_TIME=$BUILD_TIME" ]; then
      echo "[release][FATAL] $svc 构建身份缺少正确的 BUILD_TIME 或 dirty=false（构建吞没 args）"
      exit 1
    fi
  done
fi

echo "== 3. 滚动 up（依赖序由 compose depends_on 保证）=="
COMPOSE_SERVICES="$(docker compose config --services)" || {
  echo "[release][FATAL] 无法读取当前 Compose 服务清单"; exit 1;
}
RELEASE_SERVICES="$(printf '%s\n' "$COMPOSE_SERVICES" | python scripts/select_compose_release_services.py)" || {
  echo "[release][FATAL] MCP 服务拓扑不完整，拒绝发布"; exit 1;
}
mapfile -t RELEASE_SERVICE_LINES <<< "$RELEASE_SERVICES"
RELEASE_SERVICE_ARGS=()
for service in "${RELEASE_SERVICE_LINES[@]}"; do
  # Windows Bash 测试会收到 Python 的 CRLF 输出；去掉行尾 CR 后再匹配服务名。
  service="${service%$'\r'}"
  [ -n "$service" ] && RELEASE_SERVICE_ARGS+=("$service")
done
PRE_GATE_SERVICE_ARGS=()
for service in "${RELEASE_SERVICE_ARGS[@]}"; do
  if [ "$service" != "apisix" ]; then
    PRE_GATE_SERVICE_ARGS+=("$service")
  fi
done
if printf '%s\n' "$COMPOSE_SERVICES" | grep -Fxq "mcp-knowledge"; then
  MCP_TOPOLOGY="domains"
  TARGET_MCP_SERVICES=(mcp-knowledge mcp-data mcp-results)
  INACTIVE_MCP_SERVICES=(mcp-service)
else
  MCP_TOPOLOGY="compat"
  TARGET_MCP_SERVICES=(mcp-service)
  INACTIVE_MCP_SERVICES=(mcp-knowledge mcp-data mcp-results)
fi
if [ "${#RELEASE_SERVICE_ARGS[@]}" -eq 0 ]; then
  echo "[release][FATAL] Compose 没有可启动服务"; exit 1
fi
echo "[release] mcp_topology=$MCP_TOPOLOGY"
if [ "$SKIP_BUILD" = "true" ]; then
  docker compose up -d --no-build "${PRE_GATE_SERVICE_ARGS[@]}" || exit 1
else
  docker compose up -d "${PRE_GATE_SERVICE_ARGS[@]}" || exit 1
fi

echo "== 3.1 等待目标 MCP 服务健康后再切换入口 =="
for service in "${TARGET_MCP_SERVICES[@]}"; do
  container_id="$(docker compose ps -q "$service")" || {
    echo "[release][FATAL] 无法读取目标 MCP 容器：$service"; exit 1;
  }
  if [ -z "$container_id" ]; then
    echo "[release][FATAL] 目标 MCP 服务没有运行容器：$service"; exit 1
  fi
  healthy=false
  for i in $(seq 1 60); do
    health="$(docker inspect --format '{{.State.Health.Status}}' "$container_id" 2>/dev/null || true)"
    if [ "$health" = "healthy" ]; then
      healthy=true
      break
    fi
    if [ "$health" = "unhealthy" ]; then
      echo "[release][FATAL] 目标 MCP 服务不健康，保留旧拓扑：$service"; exit 1
    fi
    sleep 5
  done
  if [ "$healthy" != "true" ]; then
    echo "[release][FATAL] 等待目标 MCP 服务健康超时，保留旧拓扑：$service"; exit 1
  fi
done

echo "== 3.2 MCP 服务健康后切换 APISIX 路由 =="
if printf '%s\n' "${RELEASE_SERVICE_ARGS[@]}" | grep -Fxq "apisix"; then
  if [ "$SKIP_BUILD" = "true" ]; then
    docker compose up -d --no-build apisix || exit 1
  else
    docker compose up -d apisix || exit 1
  fi
fi

echo "== 4. 等待 app healthy =="
for i in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:8000/health || true)
  [ "$code" = "200" ] && break
  sleep 5
done
[ "$code" = "200" ] || { echo "[release][FATAL] app 未恢复健康"; exit 1; }

echo "== 5. Release Gate（13 门冒烟）=="
RELEASE_GATE_ARGS=(
  --password "${RELEASE_PASSWORD:?需设置 RELEASE_PASSWORD（e2e_domain 口令）}"
)
if [ "$MCP_TOPOLOGY" = "domains" ]; then
  # 旧兼容服务在 Gate 前保留作回退；Gate 仍只检查目标三域。
  RELEASE_GATE_ARGS+=(--allow-legacy-mcp-during-transition)
fi
if (cd backend && PYTHONPATH=".." python scripts/verify_release_gate.py "${RELEASE_GATE_ARGS[@]}"); then
  rc=0
else
  rc=$?
fi
echo "== release rc=$rc =="
if [ "$rc" -ne 0 ]; then
  echo "[release][FATAL] Release Gate 未通过；旧 MCP 服务保持运行，供人工回滚使用"
  exit "$rc"
fi

echo "== 6. Release Gate 通过，停止未选中的 MCP 服务 =="
for service in "${INACTIVE_MCP_SERVICES[@]}"; do
  running="$(docker compose --profile mcp-domains ps -q "$service")" || {
    echo "[release][FATAL] 无法检查旧 MCP 服务状态：$service"; exit 1;
  }
  if [ -n "$running" ]; then
    docker compose --profile mcp-domains stop "$service" || {
      echo "[release][FATAL] 无法停止未选中的 MCP 服务：$service"; exit 1;
    }
  fi
done

if [ "$MCP_TOPOLOGY" = "domains" ]; then
  echo "== 7. 核对切换后的严格 MCP 拓扑 =="
  running_services="$(docker compose ps --services --status running)" || {
    echo "[release][FATAL] 无法核对切换后的 MCP 服务状态"; exit 1;
  }
  active_mcp_services="$(printf '%s\n' "$running_services" | python -c '
import sys

wanted = {"mcp-service", "mcp-knowledge", "mcp-data", "mcp-results"}
print(" ".join(sorted(wanted.intersection(sys.stdin.read().splitlines()))))
')" || {
    echo "[release][FATAL] 无法整理切换后的 MCP 服务清单"; exit 1;
  }
  expected_mcp_services="mcp-data mcp-knowledge mcp-results"
  if [ "$active_mcp_services" != "$expected_mcp_services" ]; then
    echo "[release][FATAL] 切换后的 MCP 拓扑不符合严格要求：${active_mcp_services:-none}"
    if docker compose --profile mcp-domains up -d mcp-service; then
      echo "[release] 已重新启动兼容 MCP，保留回退入口"
    else
      echo "[release][FATAL] 无法重新启动兼容 MCP，需要人工恢复入口"
    fi
    exit 1
  fi
fi
exit 0
