"""按 Compose 实际启用的 profile 选择唯一 MCP 发布拓扑。"""

import sys

DOMAIN_SERVICES = ("mcp-knowledge", "mcp-data", "mcp-results")
COMPAT_SERVICE = "mcp-service"


def select_services(service_names: list[str]) -> list[str]:
    """保留 Compose 已启用服务，并排除另一套 MCP 拓扑。"""
    names = [name.strip() for name in service_names if name.strip()]
    if len(names) != len(set(names)):
        raise ValueError("Compose 服务清单包含重复项")

    available = set(names)
    available_domains = available.intersection(DOMAIN_SERVICES)
    if available_domains:
        missing = set(DOMAIN_SERVICES) - available
        if missing:
            raise ValueError(
                "分域 MCP profile 不完整，缺少：" + ", ".join(sorted(missing))
            )
        selected = [name for name in names if name != COMPAT_SERVICE]
    else:
        if COMPAT_SERVICE not in available:
            raise ValueError("Compose 服务清单缺少 mcp-service 兼容入口")
        selected = [name for name in names if name not in DOMAIN_SERVICES]

    return selected


def main() -> int:
    try:
        selected = select_services(sys.stdin.read().splitlines())
    except ValueError as exc:
        print(f"[release service selection] {exc}", file=sys.stderr)
        return 1
    print("\n".join(selected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
