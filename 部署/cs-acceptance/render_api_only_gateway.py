"""为客服 API-only 隔离栈生成单租户 APISIX 配置副本。"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

TENANT_ID_RE = re.compile(r"^cs-api-[a-z0-9][a-z0-9-]{3,48}$")
DEFAULT_MAPPING = 'X-Tenant-Id: "default"'
EXPECTED_MAPPINGS = 3
AUTH_ROUTE_IDS = ("auth-service", "sys-register", "sys-register-captcha")


def render_config(source: str, tenant_id: str) -> str:
    """只替换 APISIX 登录/注册白名单内的三个固定默认租户映射。"""
    if TENANT_ID_RE.fullmatch(tenant_id) is None:
        raise ValueError("tenant_id 格式不符")
    if source.count(DEFAULT_MAPPING) != EXPECTED_MAPPINGS:
        raise ValueError("APISIX 登录/注册租户映射数量变化，停止生成")
    for route_id in AUTH_ROUTE_IDS:
        route = re.search(
            rf"(?ms)^  - id: {re.escape(route_id)}\n(?P<body>.*?)(?=^  - id: |\Z)",
            source,
        )
        if route is None or route.group("body").count(DEFAULT_MAPPING) != 1:
            raise ValueError("APISIX 登录/注册路由结构变化，停止生成")
    rendered = source.replace(DEFAULT_MAPPING, f'X-Tenant-Id: "{tenant_id}"')
    if rendered.count(f'X-Tenant-Id: "{tenant_id}"') != EXPECTED_MAPPINGS:
        raise ValueError("生成后的租户映射数量不符")
    return rendered


def main() -> int:
    parser = argparse.ArgumentParser(description="生成客服 API-only 隔离 APISIX 配置")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    repo_root = args.repo.resolve()
    source_path = repo_root / "apisix" / "apisix.yaml"
    output_path = args.output.resolve()
    try:
        output_path.relative_to(repo_root)
        print("BLOCKED: 输出文件必须放在仓库外")
        return 2
    except ValueError:
        pass
    if output_path.exists():
        print("BLOCKED: 输出文件已存在；为保护既有文件，不覆盖")
        return 2
    try:
        source = source_path.read_text(encoding="utf-8")
        rendered = render_config(source, args.tenant_id)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8", newline="\n")
    except (OSError, UnicodeError, ValueError):
        print("BLOCKED: APISIX 源配置或租户映射不符合预期")
        return 2

    digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()
    print(f"PASS: 生成了 3 条隔离租户认证路由；sha256={digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
