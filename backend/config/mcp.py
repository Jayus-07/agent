"""config/mcp.py — MCP 配置

两个方向：

1. **平台自有 MCP 出口**（mcp_servers/ → /api/mcp REST）：暂无配置项。
2. **外部 MCP server 作为 Tool 数据源**（2026-10-02 拍板的新方向，
   首个消费方 = 12306 车票查询，drfccv/mcp-server-12306，Docker 部署）：
   平台经官方 mcp SDK 的 Streamable HTTP client 消费，配置在此集中。

纪律与地图 provider（config/map.py 的腾讯/高德）一致：
  1. URL 只从环境变量读取，代码内不落业务环境相关的值；
  2. 数据源是**非官方聚合、无 SLA**——开关默认关，关闭时调用方
     明确报「未启用」，不静默、不阻塞主链路；
  3. 该数据源上游声明「仅供学习研究」，不用于商用场景。
"""
import os
from urllib.parse import urlparse

_LOCAL_MCP_HOSTS = ("127.0.0.1:*", "localhost:*", "[::1]:*")
_LOCAL_MCP_ORIGINS = (
    "http://127.0.0.1:*",
    "http://localhost:*",
    "http://[::1]:*",
)

# 外部 MCP tools/call 解压后的最大响应体；避免超大或压缩炸弹在结果转引用前耗尽 Worker 内存。
MCP_UPSTREAM_MAX_RESPONSE_BYTES = int(
    os.getenv("MCP_UPSTREAM_MAX_RESPONSE_BYTES", str(8 * 1024 * 1024))
)
if not 1024 <= MCP_UPSTREAM_MAX_RESPONSE_BYTES <= 64 * 1024 * 1024:
    raise ValueError("MCP_UPSTREAM_MAX_RESPONSE_BYTES 必须在 1 KiB 到 64 MiB 之间")


def streamable_http_allowlists(
    environment: str,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """返回 Streamable HTTP 的 Host 与 Origin 白名单。

    开发/测试环境默认仅接受本机 Host/Origin；部署环境必须显式声明 Host。未配置
    Origin 时拒绝所有带 Origin 的请求，由服务端部署方按实际浏览器来源配置。
    """
    hosts = tuple(
        value.strip()
        for value in os.getenv("MCP_ALLOWED_HOSTS", "").split(",")
        if value.strip()
    )
    origins = tuple(
        value.strip()
        for value in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",")
        if value.strip()
    )
    is_local_environment = str(environment or "").strip().lower() in {
        "development", "dev", "testing", "test",
    }

    if not hosts:
        if not is_local_environment:
            raise RuntimeError(
                "MCP_ALLOWED_HOSTS 必须在 staging/production 等部署环境显式配置；"
                "MCP Streamable HTTP 已拒绝启动"
            )
        hosts = _LOCAL_MCP_HOSTS

    if not origins and is_local_environment and hosts == _LOCAL_MCP_HOSTS:
        origins = _LOCAL_MCP_ORIGINS

    return hosts, origins


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# =============================================
# 外部 MCP 数据源：12306 车票查询（drfccv/mcp-server-12306）
# =============================================
# Tool 的消费方是 app 容器，默认走 compose 服务名 http://mcp-12306:8000/mcp
# （见 docker-compose.yml）；宿主机裸跑调试才需要显式覆盖为
# http://127.0.0.1:18000/mcp——宿主机回环在容器内不可达，不做默认值。
TRAIN_MCP_ENABLED = _bool("TRAIN_MCP_ENABLED", False)
TRAIN_MCP_BASE_URL = os.getenv("TRAIN_MCP_BASE_URL",
                               "http://mcp-12306:8000/mcp").strip()
# 单次调用总超时（秒）：覆盖 initialize 握手 + tools/call 全程
TRAIN_MCP_TIMEOUT = float(os.getenv("TRAIN_MCP_TIMEOUT", "15"))
# 结果缓存秒数：余票分钟级变化即可接受，缓存主要为省上游与防限流
TRAIN_MCP_CACHE_TTL = float(os.getenv("TRAIN_MCP_CACHE_TTL", "120"))
TRAIN_MCP_CACHE_MAXSIZE = int(os.getenv("TRAIN_MCP_CACHE_MAXSIZE", "256"))
# 客户端节流：12306 聚合接口怕突发，保底最小间隔（秒）
TRAIN_MCP_MIN_INTERVAL = float(os.getenv("TRAIN_MCP_MIN_INTERVAL", "0.5"))


def is_train_mcp_enabled() -> bool:
    """外部 12306 数据源是否参与（开关 + URL 非空）。"""
    return bool(TRAIN_MCP_ENABLED and TRAIN_MCP_BASE_URL)


# =============================================
# 外部 MCP 数据源：知乎搜索（developer.zhihu.com 官方 MCP，2026-10-02）
# =============================================
# 与 12306（非官方聚合、仅供学习）不同：这是官方开放平台，鉴权为
# Authorization: Bearer <Access Secret>（个人中心生成），搜索类各有免费
# 配额（按期重置）。配额宝贵 → 本地缓存 TTL 默认比 12306 长得多；
# Access Secret 不落代码，只从 .env 读（ZHIHU_MCP_API_KEY）。
ZHIHU_MCP_ENABLED = _bool("ZHIHU_MCP_ENABLED", False)
ZHIHU_MCP_BASE_URL = os.getenv("ZHIHU_MCP_BASE_URL",
                               "https://developer.zhihu.com/api/mcp/v1").strip()
ZHIHU_MCP_API_KEY = os.getenv("ZHIHU_MCP_API_KEY", "").strip()
# 单次调用总超时（秒）：覆盖 initialize 握手 + tools/call 全程
ZHIHU_MCP_TIMEOUT = float(os.getenv("ZHIHU_MCP_TIMEOUT", "15"))
# 结果缓存秒数：搜索结果时效要求低，缓存主要为省配额（配额按期计费）
ZHIHU_MCP_CACHE_TTL = float(os.getenv("ZHIHU_MCP_CACHE_TTL", "300"))
# 客户端节流：官方接口按配额计费，保底最小间隔（秒），按源独立生效
ZHIHU_MCP_MIN_INTERVAL = float(os.getenv("ZHIHU_MCP_MIN_INTERVAL", "1.0"))


def is_zhihu_mcp_enabled() -> bool:
    """外部知乎数据源是否参与（开关 + URL 与 Access Secret 非空）。"""
    return bool(ZHIHU_MCP_ENABLED and ZHIHU_MCP_BASE_URL and ZHIHU_MCP_API_KEY)


# =============================================
# MCP 能力中心出站白名单（G3 治理，capability-governance）
# =============================================
# 管理端新建/编辑外部 MCP 连接时，base_url 的 host 必须命中白名单
# （逗号分隔，大小写不敏感）。开发/测试环境可使用 *.suffix；staging/production
# 只接受精确 host，避免宽泛通配符放开整类公网域名。部署环境缺少白名单时拒绝
# 动态 MCP 出站。连接登记和每次调用都复用同一校验，防止旧连接绕过。
def egress_allowlist() -> tuple[str, ...]:
    """读取 MCP 出站白名单模式。"""
    raw = os.getenv("MCP_EGRESS_ALLOWLIST", "")
    return tuple(p.strip().lower() for p in raw.split(",") if p.strip())


def validate_mcp_egress_url(
    base_url: str,
    *,
    environment: str | None = None,
) -> str:
    """按部署环境与 Host 白名单校验 MCP 出站目标，返回规范 host。"""
    try:
        host = (urlparse(str(base_url or "")).hostname or "").strip().lower()
    except ValueError:
        host = ""
    if not host:
        raise ValueError("MCP 出口白名单拒绝了无效目标地址")

    env = str(environment or os.getenv("ENVIRONMENT", "development")).strip().lower()
    local_environment = env in {"development", "dev", "testing", "test"}
    patterns = egress_allowlist()
    if not patterns:
        if not local_environment:
            raise ValueError(
                "MCP 出口白名单未配置；staging/production 动态 MCP 调用已拒绝"
            )
        return host

    if not local_environment and any("*" in pattern for pattern in patterns):
        raise ValueError(
            "staging/production 的 MCP 出口白名单必须使用精确 Host，禁止通配符"
        )

    for pattern in patterns:
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]):
                return host
        elif host == pattern:
            return host
    raise ValueError(f"MCP 出口白名单未放行该 host: {host}")


def validate_mcp_authenticated_transport(
    base_url: str,
    *,
    authenticated: bool,
    environment: str | None = None,
) -> None:
    """阻止部署环境把 MCP 凭据发到明文 HTTP 目标。"""
    if not authenticated:
        return

    env = str(environment or os.getenv("ENVIRONMENT", "development"))
    local_environment = env.strip().lower() in {
        "development", "dev", "testing", "test",
    }
    try:
        scheme = urlparse(str(base_url or "")).scheme.lower()
    except ValueError:
        scheme = ""

    if scheme == "https":
        return
    if scheme == "http" and local_environment:
        return
    raise ValueError("携带凭据的 MCP 出站目标必须使用 HTTPS")
