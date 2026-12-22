"""verify_release_gate.py — 平台 13 门 Release Gate（Platform Readiness STOP G）。

全部经真实 APISIX :9080（G4 纪律：不直连 FastAPI 冒充）。

  Gate 0  Build Identity  commit 匹配、build_time 已知且 dirty=false
  Gate 1  Migration       verify_migration_state 三层一致
  Gate 2  Auth            无 JWT → 401（伪造/缺失凭据拒绝）
  Gate 3  Tenant          跨租户读任务 → 404
  Gate 4  Chat            一轮 chat 200 + done
  Gate 5  RAG             知识问句 200 + 非空
  Gate 6  SQL             数据问句 200 + 非空（权限门在链路内生效）
  Gate 7  CS              客服专属入口（/chat/customer-service/stream）200 + cs_graph_node
  Gate 8  Travel          旅游专属直达流 /api/travel/v2/plan/stream 200 + done 终帧
  Gate 10 Task Runtime    Celery 在线 worker 响应且消费 agent 队列
  Gate 11 Model           当前主问答角色可用且最近 24h 有真实调用探测成功
  Gate 12 Observability   /metrics 指标族在册 + prometheus targets up
  Gate 13 MCP             活跃 MCP 服务的 OAuth 资源发现与未认证调用拒绝

收尾落库（M8 / 台账 D8）：13 门跑完直连 agent_memory（5433）写
ai.release_records 一行（gates/gate_details JSONB）。设计为「POST 落库」
改直连的原因：e2e_domain 是 editor 无 admin 权限、--skip-build 场景旧容器
无新端点、最小凭据原则（偏差已记台账）。落库失败 = 发布无记录 = 违规，
exit 1 fail-loud；本地调试用 --no-record 跳过。

用法：cd backend && PYTHONPATH=.. python scripts/verify_release_gate.py --password <pwd>
严重级：P0=Blocker（任一 Gate FAIL 即 exit 1）；P1 默认 Blocker 需 waiver；P2 登记后可发布。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv
    load_dotenv()
    load_dotenv(dotenv_path="../.env")
except ImportError:
    pass

GATEWAY = "http://127.0.0.1:9080"
MCP_SERVICE_ROUTES = {
    "mcp-service": ("all", "/mcp"),
    "mcp-knowledge": ("knowledge", "/mcp/domains/knowledge"),
    "mcp-data": ("data", "/mcp/domains/data"),
    "mcp-results": ("results", "/mcp/domains/results"),
}
MCP_DOMAIN_SERVICES = frozenset(
    ("mcp-knowledge", "mcp-data", "mcp-results")
)
MCP_RESOURCE_ENV = {
    "all": "MCP_OAUTH_RESOURCE_URL",
    "knowledge": "MCP_OAUTH_RESOURCE_URL_KNOWLEDGE",
    "data": "MCP_OAUTH_RESOURCE_URL_DATA",
    "results": "MCP_OAUTH_RESOURCE_URL_RESULTS",
}
RESULTS: dict[str, bool] = {}
DETAIL: dict[str, str] = {}
RELEASE_ROOT = Path(__file__).resolve().parents[2]
DETAIL_KEYS = {
    "Gate0_BuildIdentity": "g0",
    "Gate1_Migration": "g1",
    "Gate2_Auth": "g2",
    "Gate3_Tenant": "g3",
    "Gate4_Chat": "g4",
    "Gate5_RAG": "g5",
    "Gate6_SQL": "g6",
    "Gate7_CS": "g7",
    "Gate8_Travel": "g8",
    "Gate9_Selection": "g9",
    "Gate10_TaskRuntime": "g10",
    "Gate11_Model": "g11",
    "Gate12_Observability": "g12",
    "Gate13_MCP": "g13",
}

# 发布记录直连（显式 5433：agent 权威库；5432 是宿主机原生同名库）
PG_HOST, PG_PORT, PG_DB = "127.0.0.1", 5433, "agent_memory"


def _request(
    method,
    url,
    body=None,
    token=None,
    headers=None,
    timeout=240,
    include_platform_api_key: bool = True,
    return_headers: bool = False,
):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if include_platform_api_key and os.getenv("API_KEY"):
        req.add_header("X-API-Key", os.getenv("API_KEY"))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            result = (resp.status, resp.read().decode("utf-8", "replace"))
            return (*result, dict(resp.headers.items())) if return_headers else result
    except urllib.error.HTTPError as e:
        result = (e.code, e.read().decode("utf-8", "replace"))
        response_headers = dict(e.headers.items()) if e.headers else {}
        return (*result, response_headers) if return_headers else result
    except Exception as e:
        result = (0, str(e)[:120])
        return (*result, {}) if return_headers else result


def login(username: str, password: str, direct_tenant: str = "") -> str:
    if direct_tenant:
        url, headers = "http://127.0.0.1:8000/auth/login", {"X-Tenant-Id": direct_tenant}
    else:
        url, headers = f"{GATEWAY}/api/auth/login", {}
    st, body = _request("POST", url, body={"username": username,
                                           "password": password}, headers=headers)
    assert st == 200, f"login {username} failed: {st} {body[:100]}"
    return (json.loads(body).get("data") or {}).get("token")


def claims_of(tok: str) -> dict:
    part = tok.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def chat(token: str, session: str, question: str,
         timeout=240, cs_entry: bool = False) -> tuple[int, str, list[str], str, bool]:
    body = {"question": question, "session_id": session,
            "request_id": f"gate-{session}-{int(time.time()*1000)}",
            "idempotency_key": f"gate-{session}-{int(time.time()*1000)}"}
    headers = {}
    # 产品身份由 FastAPI 注册路径决定（chat._product_for_chat_route）：
    # /chat/customer-service/stream → customer_service（域锁入口），
    # /chat/stream → public（仅一般对话，域节点不可达）。
    # direct/actor 死参数已删（2026-11-22：grep 无任何调用者传入，
    # 只剩 readiness 单测直接调 chat(token, session, question)）。
    entry = "customer-service/stream" if cs_entry else "stream"
    st, raw = _request("POST", f"{GATEWAY}/api/chat/{entry}",
                       body=body, token=token, headers=headers, timeout=timeout)
    if st != 200:
        return st, "", [], "", False
    answer, nodes, ev = [], [], None
    trace_id = ""
    error_code = ""
    done = False
    for line in raw.splitlines():
        line = line.rstrip("\r")
        if line.startswith("event:"):
            ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            try:
                d = json.loads(line.split(":", 1)[1].strip())
            except ValueError:
                continue
            if ev == "delta" and isinstance(d, dict):
                answer.append(d.get("content") or "")
            if ev == "done" and isinstance(d, dict):
                done = True
                trace_id = d.get("trace_id") or ""
            if ev == "error" and isinstance(d, dict):
                raw_code = d.get("code")
                if isinstance(raw_code, str) and re.fullmatch(
                    r"[A-Z0-9_]{1,64}", raw_code
                ):
                    error_code = raw_code
                else:
                    error_code = "UNKNOWN"
    if trace_id:
        code = ("import sys, json;"
                "from backend.observability.trace_store import get_trace_store;"
                "d = get_trace_store().get(sys.argv[1]) or {};"
                "g = d.get('graph') or {};"
                "print(json.dumps([n.get('id') for n in (g.get('nodes') or [])]))")
        out = subprocess.run(["docker", "exec", "agent-app-1", "python", "-c",
                              code, trace_id], capture_output=True, text=True,
                             timeout=60)
        try:
            nodes = json.loads((out.stdout or "").strip().splitlines()[-1])
        except Exception:
            nodes = []
    return st, "".join(answer), nodes, error_code, done


def g0_build() -> bool:
    st, body = _request("GET", "http://127.0.0.1:8000/health", timeout=10)
    try:
        payload = json.loads(body) if st == 200 else {}
    except (TypeError, ValueError):
        payload = {}
    build = payload.get("build") if isinstance(payload, dict) else {}
    if not isinstance(build, dict):
        build = {}
    commit = str(build.get("commit") or "?")
    build_time = build.get("build_time")
    dirty = build.get("dirty")
    expected_commit = os.getenv("GIT_COMMIT", "").strip()
    commit_ok = (
        commit not in ("unknown", "?", "")
        and (not expected_commit or expected_commit == "unknown"
             or commit == expected_commit)
    )
    build_time_ok = (
        isinstance(build_time, str)
        and bool(build_time.strip())
        and build_time.strip().lower() != "unknown"
    )
    DETAIL["g0"] = (
        f"commit={commit} build_time={build_time or '?'} "
        f"dirty={dirty} expected_commit={expected_commit or 'unspecified'}"
    )
    return st == 200 and commit_ok and build_time_ok and dirty is False


def g1_migration() -> bool:
    out = subprocess.run(
        [
            "docker", "compose", "run", "--rm", "--no-deps",
            "-e", "PG_AUTHORITY_HOST=postgres",
            "-e", "PG_AUTHORITY_PORT=5432",
            "--entrypoint", "python", "db-migrate",
            "backend/scripts/verify_migration_state.py",
        ],
        capture_output=True, text=True, timeout=300, cwd=RELEASE_ROOT)
    output = (out.stdout or "").strip()
    details = output.splitlines()[-4:] if output else []
    if not details and out.stderr:
        details = out.stderr.strip().splitlines()[-4:]
    DETAIL["g1"] = " | ".join(details) or "no output"
    return out.returncode == 0 and "MIGRATION_STATE_OK" in (out.stdout or "")


def g2_auth() -> bool:
    st, _ = _request("GET", f"{GATEWAY}/api/tasks", timeout=15)
    DETAIL["g2"] = f"unauth={st}"
    return st == 401


def g3_tenant(tok_a: str, tok_b: str) -> bool:
    out = subprocess.run(
        ["docker", "exec", "agent-postgres-1", "psql", "-U", "postgres",
         "-d", "agent_memory", "-t", "-A", "-c",
         "SELECT id FROM tasks WHERE user_id='50' ORDER BY created_at DESC LIMIT 1"],
        capture_output=True, text=True)
    a_task = out.stdout.strip()
    st, _ = _request("GET", f"{GATEWAY}/api/tasks/{a_task}", token=tok_b)
    DETAIL["g3"] = f"cross_tenant={st}"
    return st == 404


def g_domain(token: str, gate: str, question: str, expect_node: str | None,
             cs_entry: bool = False):
    session = f"gate-{gate}-{int(time.time())}"
    st, answer, nodes, error_code, done = chat(token, session, question,
                                               cs_entry=cs_entry)
    # 2026-11-23：部署后启动窗口瞬态——app healthy 后数十秒内，LLM 流结束
    # 结算查 budget_policies 偶发失败抛 QuotaConfigurationError（对外表现为
    # BUDGET_EXCEEDED 且流未收口），稳定期不复现（三连撞实证 12:42/16:14/
    # 23:25，同镜像重跑均全绿）。门禁侧对该组合重试一次，避免瞬态误拦发布；
    # 会话名加 -r 后缀避免命中首轮的幂等/会话缓存。
    if error_code == "BUDGET_EXCEEDED" and not done:
        time.sleep(5)
        st, answer, nodes, error_code, done = chat(
            token, f"{session}-r", question, cs_entry=cs_entry)
    ok = st == 200 and done and not error_code and len(answer.strip()) >= 8
    if expect_node:
        ok = ok and bool(nodes) and expect_node in nodes
    DETAIL[gate] = (
        f"http={st} done={done} nodes={nodes[:4]} ans={len(answer)}字"
        + (" entry=cs" if cs_entry else "")
        + (f" error={error_code}" if error_code else "")
    )
    return ok


def g8_travel_direct(token: str) -> bool:
    """旅游域经专属直达端点验证（Gate8，2026-11-21 语义对齐）。

    产品身份由 FastAPI 注册路径决定：/chat/stream → public（仅一般对话，
    域节点不可达），/chat/agent → agent（主助手隔离，2026-10-08 拍板不执行
    专属域图）。旧"通用 chat 问句进 travel_graph_node"的期望与产品契约冲突。
    旅游域的专属入口是旅游页直达端点 /api/travel/v2/plan/stream（V1 已退役
    未挂载），Gate8 验证该入口真实可用：HTTP 200 + 事件流以 done 终帧收口
    且 status 非 failed。
    """
    session = f"gate-g8-{int(time.time())}"
    body = {"message": "帮我规划厦门2天的行程，两人出行",
            "session_id": session, "mode": "plan",
            "client_run_id": f"gate-{session}"}
    # V1 /travel/plan/stream 已退役且整组路由未挂载（生产实测 404 NOT_FOUND），
    # 旅游页现役规划流入口是 V2 路径。
    st, raw = _request("POST", f"{GATEWAY}/api/travel/v2/plan/stream",
                       body=body, token=token, timeout=240)
    if st != 200:
        DETAIL["g8"] = (
            f"http={st} (travel direct stream) body={raw[:120]}"
        )
        return False
    done = False
    done_status = ""
    error_frame = ""
    ev = None
    for line in raw.splitlines():
        line = line.rstrip("\r")
        if line.startswith("event:"):
            ev = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            try:
                d = json.loads(line.split(":", 1)[1].strip())
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if ev == "done":
                done = True
                done_status = str(d.get("status") or "")
            if ev == "error":
                error_frame = str(d.get("error_type") or d.get("message") or "error")
    ok = done and done_status != "failed" and not error_frame
    DETAIL["g8"] = (
        f"http={st} done={done} status={done_status} (travel direct stream)"
        + (f" error={error_frame}" if error_frame else "")
    )
    return ok


def _response_data(body: str) -> dict:
    """兼容 API 直接返回和统一 data 封套两种响应。"""
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _celery_worker_probe_code() -> str:
    """生成容器内探测命令，只读检查 worker 心跳和 agent 队列。"""
    return (
        "import json;"
        "from backend.config.tasks import CELERY_AGENT_QUEUE, TASK_WORKERS_PING_TIMEOUT;"
        "from backend.tasks.celery_app import celery_app;"
        "replies = celery_app.control.ping(timeout=TASK_WORKERS_PING_TIMEOUT) or [];"
        "active = celery_app.control.inspect(timeout=TASK_WORKERS_PING_TIMEOUT)"
        ".active_queues() or {};"
        "agent_queue = any("
        "any(q.get('name') == CELERY_AGENT_QUEUE for q in queues)"
        " for queues in active.values());"
        "print(json.dumps({'workers': len(replies), 'agent_queue': agent_queue}))"
    )


def g10_task() -> bool:
    """从 app 容器探测 Celery worker，并确认 agent 队列正在被消费。"""
    out = subprocess.run(
        ["docker", "exec", "agent-app-1", "python", "-c",
         _celery_worker_probe_code()],
        capture_output=True,
        text=True,
        timeout=30,
    )
    try:
        result = json.loads((out.stdout or "").strip().splitlines()[-1])
    except (IndexError, TypeError, ValueError):
        result = {}
    if not isinstance(result, dict):
        result = {}
    raw_workers = result.get("workers")
    workers = raw_workers if isinstance(raw_workers, int) else 0
    agent_queue = result.get("agent_queue") is True
    DETAIL["g10"] = f"workers_online={workers} agent_queue={agent_queue}"
    return out.returncode == 0 and workers > 0 and agent_queue


def _fresh_healthy_chat_models(items: list, *, now: datetime | None = None) -> int:
    """统计最近 24 小时内成功探测的云端聊天模型。"""
    current = now or datetime.now(timezone.utc)
    count = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("modelKind") != "chat" or item.get("probeMode") != "live_call":
            continue
        if item.get("status") not in {"healthy", "slow"}:
            continue
        checked_at = item.get("lastCheckedAt")
        if not isinstance(checked_at, str) or not checked_at.strip():
            continue
        try:
            checked = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        except ValueError:
            continue
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=timezone.utc)
        age = current - checked.astimezone(timezone.utc)
        if timedelta(0) <= age <= timedelta(hours=24):
            count += 1
    return count


def g11_model(editor: str) -> bool:
    st, body = _request("GET", f"{GATEWAY}/api/sys/model-roles", token=editor)
    payload = _response_data(body)
    roles = payload.get("items") if isinstance(payload.get("items"), list) else []
    main_role = next(
        (item for item in roles
         if isinstance(item, dict) and item.get("role") == "main"),
        {},
    )
    health = main_role.get("health") if isinstance(main_role, dict) else None
    if not isinstance(health, dict):
        health = {}
    # /sys/model-roles 将 main 的健康快照按当前 effectiveModel 关联，
    # 避免一台未绑定的备用模型让主问答模型门禁误通过。
    healthy = _fresh_healthy_chat_models([{
        "modelKind": "chat",
        "probeMode": health.get("probeMode"),
        "status": health.get("status"),
        "lastCheckedAt": health.get("lastCheckedAt"),
    }])
    available = main_role.get("available") is True
    model_configured = bool(str(main_role.get("effectiveModel") or "").strip())
    DETAIL["g11"] = (
        f"http={st} main_configured={model_configured} main_available={available} "
        f"recent_live_probe={healthy > 0} checked_roles={len(roles)}"
    )
    return st == 200 and model_configured and available and healthy > 0


def g12_observability() -> bool:
    st, metrics = _request("GET", "http://127.0.0.1:8000/metrics", timeout=20)
    fam_ok = st == 200 and "routing_domain_total" in metrics \
        and "chat_request_total" in metrics
    prometheus_url = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090").strip()
    if not prometheus_url.startswith(("http://", "https://")):
        DETAIL["g12"] = f"metrics={st} prometheus_configured=false"
        return False
    prometheus_headers = {}
    prometheus_token = os.getenv("PROMETHEUS_BEARER_TOKEN", "").strip()
    if prometheus_token:
        if not prometheus_url.startswith("https://"):
            DETAIL["g12"] = f"metrics={st} prometheus_auth_requires_https=true"
            return False
        prometheus_headers["Authorization"] = f"Bearer {prometheus_token}"
    st2, targets = _request(
        "GET",
        f"{prometheus_url.rstrip('/')}/api/v1/targets?state=active",
        headers=prometheus_headers,
        timeout=15,
        include_platform_api_key=False,
    )
    ups = 0
    if st2 == 200:
        try:
            data = json.loads(targets).get("data", {}).get("activeTargets", [])
        except (TypeError, ValueError):
            data = []
        if isinstance(data, list):
            ups = sum(
                1 for target in data
                if isinstance(target, dict) and target.get("health") == "up"
            )
    DETAIL["g12"] = f"metrics={st} prometheus_http={st2} prom_up_targets={ups}"
    return fam_ok and ups > 0


def g13_mcp(*, allow_legacy_mcp_during_transition: bool = False) -> bool:
    """经 APISIX 验收 MCP OAuth；发布切换时可暂留旧兼容服务。"""

    def _normalized_https_url(value: str) -> str:
        parsed = urlparse(str(value or "").strip())
        if (
            parsed.scheme.lower() != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.params
            or parsed.query
            or parsed.fragment
        ):
            return ""
        return f"https://{parsed.netloc.lower()}{parsed.path.rstrip('/')}"

    out = subprocess.run(
        ["docker", "compose", "ps", "--services", "--status", "running"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=RELEASE_ROOT,
    )
    if out.returncode != 0:
        DETAIL["g13"] = "compose_services=unavailable"
        return False

    active_services = set((out.stdout or "").splitlines())
    active_mcp_services = active_services.intersection(MCP_SERVICE_ROUTES)
    if not active_mcp_services:
        DETAIL["g13"] = "running_mcp_services=none"
        return False

    active_profiles = {
        value.strip()
        for value in os.getenv("COMPOSE_PROFILES", "").split(",")
        if value.strip()
    }
    expected_mcp_services = (
        MCP_DOMAIN_SERVICES
        if "mcp-domains" in active_profiles
        else frozenset(("mcp-service",))
    )
    allowed_mcp_services = expected_mcp_services
    if allow_legacy_mcp_during_transition and "mcp-domains" in active_profiles:
        allowed_mcp_services |= frozenset(("mcp-service",))
    if (
        not expected_mcp_services.issubset(active_mcp_services)
        or not active_mcp_services.issubset(allowed_mcp_services)
    ):
        missing = sorted(expected_mcp_services - active_mcp_services)
        unexpected = sorted(active_mcp_services - allowed_mcp_services)
        DETAIL["g13"] = (
            "mcp_topology_mismatch:"
            f"missing={','.join(missing) or 'none'};"
            f"unexpected={','.join(unexpected) or 'none'}"
        )
        return False

    routes = [
        (service, *MCP_SERVICE_ROUTES[service])
        for service in MCP_SERVICE_ROUTES
        if service in expected_mcp_services and service in active_services
    ]
    if not routes:
        DETAIL["g13"] = "running_mcp_services=none"
        return False

    expected_issuer = _normalized_https_url(
        os.getenv("MCP_OAUTH_ISSUER_URL", "")
    )
    as_status, as_body = _request(
        "GET", f"{GATEWAY}/.well-known/oauth-authorization-server",
        timeout=15, include_platform_api_key=False,
    )
    try:
        as_metadata = json.loads(as_body) if as_status == 200 else {}
    except (TypeError, ValueError):
        as_metadata = {}
    expected_endpoints = {
        name: f"{expected_issuer}/api/auth/oauth/{path}"
        for name, path in (
            ("authorization_endpoint", "authorize"),
            ("token_endpoint", "token"),
            ("registration_endpoint", "register"),
            ("introspection_endpoint", "introspect"),
            ("revocation_endpoint", "revoke"),
        )
    }
    grant_types = (
        as_metadata.get("grant_types_supported", [])
        if isinstance(as_metadata, dict) else []
    )
    pkce_methods = (
        as_metadata.get("code_challenge_methods_supported", [])
        if isinstance(as_metadata, dict) else []
    )
    as_contract_ok = (
        isinstance(as_metadata, dict)
        and expected_issuer
        and _normalized_https_url(as_metadata.get("issuer")) == expected_issuer
        and all(
            _normalized_https_url(as_metadata.get(name)) == endpoint
            for name, endpoint in expected_endpoints.items()
        )
        and isinstance(grant_types, list)
        and "authorization_code" in grant_types
        and "refresh_token" in grant_types
        and isinstance(pkce_methods, list)
        and "S256" in pkce_methods
        and as_metadata.get("resource_parameter_supported") is True
    )
    if not as_contract_ok:
        DETAIL["g13"] = f"authorization_server_metadata={as_status}:invalid_contract"
        return False

    results = []
    for _service, domain, resource_path in routes:
        metadata_path = f"/.well-known/oauth-protected-resource{resource_path}"
        metadata_status, metadata_body = _request(
            "GET",
            f"{GATEWAY}{metadata_path}",
            timeout=15,
            include_platform_api_key=False,
        )
        if metadata_status != 200:
            results.append(f"{domain}:metadata={metadata_status}")
            continue
        try:
            metadata = json.loads(metadata_body)
        except (TypeError, ValueError):
            results.append(f"{domain}:metadata=invalid_json")
            continue
        if not isinstance(metadata, dict):
            results.append(f"{domain}:metadata=invalid_contract")
            continue

        resource_value = str(metadata.get("resource") or "")
        resource = urlparse(resource_value)
        expected_resource = _normalized_https_url(
            os.getenv(MCP_RESOURCE_ENV[domain], "")
        )
        authorization_servers = metadata.get("authorization_servers")
        issuer_values = authorization_servers if isinstance(
            authorization_servers, list
        ) else []
        issuer_urls = [_normalized_https_url(value) for value in issuer_values]
        valid_issuers = (
            bool(expected_issuer)
            and bool(issuer_urls)
            and all(issuer_urls)
            and expected_issuer in set(issuer_urls)
        )
        valid_resource = (
            bool(expected_resource)
            and _normalized_https_url(resource_value) == expected_resource
            and resource.scheme == "https"
            and bool(resource.netloc)
            and resource.path.rstrip("/") == resource_path
        )
        if not (valid_resource and valid_issuers):
            results.append(f"{domain}:metadata=invalid_contract")
            continue

        unauth_status, _, response_headers = _request(
            "POST",
            f"{GATEWAY}{resource_path}",
            body={
                "jsonrpc": "2.0",
                "id": "release-mcp-gate",
                "method": "tools/list",
                "params": {},
            },
            headers={"Accept": "application/json, text/event-stream"},
            timeout=15,
            include_platform_api_key=False,
            return_headers=True,
        )
        challenge = next(
            (
                value
                for name, value in response_headers.items()
                if name.lower() == "www-authenticate"
            ),
            "",
        )
        metadata_references = re.findall(
            r'(?:^|[\s,])resource_metadata\s*=\s*"([^"]+)"',
            challenge,
            re.IGNORECASE,
        )
        expected_resource_parts = urlparse(expected_resource)
        expected_metadata_url = _normalized_https_url(
            f"{expected_resource_parts.scheme}://{expected_resource_parts.netloc}"
            f"{metadata_path}"
        )
        challenge_metadata_url = _normalized_https_url(
            metadata_references[0] if len(metadata_references) == 1 else ""
        )
        challenge_ok = len(metadata_references) == 1 and bool(expected_metadata_url) and (
            challenge_metadata_url == expected_metadata_url
        )
        invalid_bearer = f"mcp-release-gate-invalid-{secrets.token_urlsafe(18)}"
        invalid_token_status, _ = _request(
            "POST",
            f"{GATEWAY}{resource_path}",
            body={
                "jsonrpc": "2.0",
                "id": "release-mcp-invalid-token-gate",
                "method": "tools/list",
                "params": {},
            },
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {invalid_bearer}",
            },
            timeout=15,
            include_platform_api_key=False,
        )
        results.append(
            f"{domain}:metadata=200 unauth={unauth_status} "
            f"challenge={challenge_ok} invalid_token={invalid_token_status}"
        )

    DETAIL["g13"] = "authorization_server_metadata=200; " + "; ".join(results)
    return bool(routes) and all(
        "metadata=200 unauth=401 challenge=True invalid_token=401" in result
        for result in results
    )


def _pg_password() -> str:
    """超级用户口令：PGPASSWORD_SUPERUSER 优先，回退根 .env 的 PGPASSWORD。"""
    return (os.environ.get("PGPASSWORD_SUPERUSER")
            or os.environ.get("PGPASSWORD") or "postgres")


def _live_build() -> tuple[str, str]:
    """线上容器实际构建身份（g0 同源；env 兜底供直连 :8000 不可达场景）。"""
    try:
        st, body = _request("GET", "http://127.0.0.1:8000/health", timeout=10)
        if st == 200:
            build = json.loads(body).get("build") or {}
            return build.get("commit") or "?", build.get("build_time") or ""
    except Exception:  # noqa: BLE001
        pass
    return os.getenv("GIT_COMMIT", "unknown"), os.getenv("BUILD_TIME", "")


def persist_release_record(started_at: float) -> bool:
    """13 门结果落 ai.release_records（M8）。失败即阻止发布并明确报错。"""
    import psycopg2

    git_sha, build_time = _live_build()
    operator = os.environ.get("RELEASE_OPERATOR", "")
    sql = ("INSERT INTO ai.release_records "
           "(git_sha, build_time, gates, gate_details, result, operator, started_at) "
           "VALUES (%s, %s, %s, %s, %s, %s, to_timestamp(%s))")
    conn = psycopg2.connect(host=PG_HOST, port=PG_PORT, dbname=PG_DB,
                            user="postgres", password=_pg_password(),
                            connect_timeout=5)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (git_sha, build_time,
                              json.dumps(RESULTS), json.dumps(DETAIL),
                              "PASS" if all(RESULTS.values()) else "FAIL",
                              operator, started_at))
        conn.commit()
    finally:
        conn.close()
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", required=True)
    ap.add_argument("--no-record", action="store_true",
                    help="本地调试：跳过发布记录落库")
    ap.add_argument(
        "--allow-legacy-mcp-during-transition",
        action="store_true",
        help="仅发布切换期间允许旧 mcp-service 共存；仍只验收目标分域服务",
    )
    args = ap.parse_args()
    started_at = time.time()

    editor = login("e2e_domain", args.password)
    # 跨租户探针：tenant-b 租户用户（直连 + 显式可信租户头）
    viewer_tok = login("e2e_tenantb", args.password, direct_tenant="tenant-b")

    checks = [
        ("Gate0_BuildIdentity", g0_build),
        ("Gate1_Migration", g1_migration),
        ("Gate2_Auth", g2_auth),
        ("Gate3_Tenant", lambda: g3_tenant(editor, viewer_tok)),
        ("Gate4_Chat", lambda: g_domain(editor, "g4", "你好，请介绍一下平台",
                                        None)),
        ("Gate5_RAG", lambda: g_domain(editor, "g5",
                                       "根据知识库文档说明客户生命周期阶段", None)),
        ("Gate6_SQL", lambda: g_domain(editor, "g6",
                                       "查一下最近一个月每天的销售额", None)),
        ("Gate7_CS", lambda: g_domain(editor, "g7",
                                      "帮我查一下这个订单的物流进度，到底什么时候到",
                                      "cs_graph_node", cs_entry=True)),
        ("Gate8_Travel", lambda: g8_travel_direct(editor)),
        ("Gate10_TaskRuntime", g10_task),
        ("Gate11_Model", lambda: g11_model(editor)),
        ("Gate12_Observability", g12_observability),
        ("Gate13_MCP", lambda: g13_mcp(
            allow_legacy_mcp_during_transition=(
                args.allow_legacy_mcp_during_transition
            ),
        )),
    ]
    # 配置自检（fail-fast）：checks 项必须零参可调用——#496 部署实测
    # 「g8_travel_direct 漏包 lambda → 门禁 ERROR → 部署失败」的教训，
    # 配置错误应在任何真实门禁调用之前崩出，而不是跑一半留 ERROR 详情。
    import inspect as _inspect

    for _name, _fn in checks:
        try:
            _inspect.signature(_fn).bind()
        except TypeError as _exc:
            raise SystemExit(
                f"checks 配置错误：{_name} 不是零参可调用（漏包 lambda？）: {_exc}"
            )
    for name, fn in checks:
        try:
            RESULTS[name] = fn()
        except Exception as exc:
            DETAIL[name] = f"ERROR {str(exc)[:100]}"
            RESULTS[name] = False
        detail_key = DETAIL_KEYS.get(name, "")
        detail = DETAIL.get(name) or DETAIL.get(detail_key, "")
        print(f"  {'PASS' if RESULTS[name] else 'FAIL'}  {name}  {detail}")

    failed = [k for k, v in RESULTS.items() if not v]
    print("\n===== RELEASE GATE =====")
    print(json.dumps(RESULTS, indent=1))

    # M8 收尾落库：任何门结果（含 FAIL）都留痕；落库失败使发布 exit 1
    if not args.no_record:
        try:
            persist_release_record(started_at)
            print("[record] ai.release_records 落库 OK")
        except Exception as exc:  # noqa: BLE001
            print(f"[record][FATAL] 发布记录落库失败（无记录的发布视为违规）: "
                  f"{str(exc)[:200]}")
            failed.append("ReleaseRecord")
    else:
        print("[record] --no-record：跳过落库")

    print(f"\n[result] {'RELEASE_GATE_PASS' if not failed else 'RELEASE_GATE_FAIL: ' + ','.join(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
