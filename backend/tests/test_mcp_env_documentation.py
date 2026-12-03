import importlib.util
from pathlib import Path

import pytest
import tomli
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from backend.infra.mcp_registry import health

ROOT = Path(__file__).resolve().parents[2]
_PRODUCTION_ENV_VALIDATOR_PATH = ROOT / ".github/scripts/validate_production_env.py"
_PRODUCTION_ENV_VALIDATOR_SPEC = importlib.util.spec_from_file_location(
    "validate_production_env", _PRODUCTION_ENV_VALIDATOR_PATH,
)
assert _PRODUCTION_ENV_VALIDATOR_SPEC is not None
assert _PRODUCTION_ENV_VALIDATOR_SPEC.loader is not None
_PRODUCTION_ENV_VALIDATOR = importlib.util.module_from_spec(
    _PRODUCTION_ENV_VALIDATOR_SPEC,
)
_PRODUCTION_ENV_VALIDATOR_SPEC.loader.exec_module(_PRODUCTION_ENV_VALIDATOR)


def _write_valid_production_env(path: Path, overrides: dict[str, str] | None = None):
    values = {
        "LLM_BUDGET_MODE": "observe",
        "SECRETS_ENCRYPTION_KEY": f"{'A' * 43}=",
        "ENVIRONMENT": "production",
        "MCP_PROTOCOL_AUTH_MODE": "oauth",
        "TOOL_APPROVAL_MODE": "required",
        "COMPOSE_PROFILES": "mcp-domains",
        "MCP_OAUTH_ISSUER_URL": "https://id.example.test",
        "MCP_OAUTH_INTROSPECTION_URL": "https://id.example.test/introspect",
        "MCP_OAUTH_CLIENT_ID": "mcp-resource-server",
        "MCP_OAUTH_CLIENT_SECRET": "test-secret",
        "MCP_EGRESS_ALLOWLIST": "internal-api.example.test",
        "MCP_OAUTH_RESOURCE_URL_KNOWLEDGE": (
            "https://mcp.example.test/mcp/domains/knowledge"
        ),
        "MCP_OAUTH_RESOURCE_URL_DATA": "https://mcp.example.test/mcp/domains/data",
        "MCP_OAUTH_RESOURCE_URL_RESULTS": (
            "https://mcp.example.test/mcp/domains/results"
        ),
    }
    values.update(overrides or {})
    path.write_text(
        "\n".join(f"{name}={value}" for name, value in values.items()),
        encoding="utf-8",
    )
    return path


def _locked_version(lock_path: Path, package_name: str) -> str:
    normalized_name = canonicalize_name(package_name)
    matches = []
    for raw_line in lock_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "==" not in line:
            continue
        name, version = line.split("==", maxsplit=1)
        if canonicalize_name(name) == normalized_name:
            matches.append(version.split(";", maxsplit=1)[0].strip())

    assert len(matches) == 1, f"{package_name} must have one pin in {lock_path.name}"
    return matches[0]


def test_dynamic_health_monitor_defaults_match_operator_docs(monkeypatch):
    source = (ROOT / "backend/infra/mcp_registry/health.py").read_text(
        encoding="utf-8"
    )
    sample = (ROOT / ".env.example").read_text(encoding="utf-8")
    guide = (ROOT / "docs/operations/mcp-server-governance.md").read_text(
        encoding="utf-8"
    )

    expected_defaults = {
        "MCP_HEALTH_MONITOR": "1",
        "MCP_HEALTH_SCAN_INTERVAL_S": "60",
        "MCP_HEALTH_PROBE_INTERVAL_S": "300",
    }
    for name, value in expected_defaults.items():
        assert f'os.getenv("{name}", "{value}")' in source
        assert f"{name}={value}" in sample
        assert name in guide

    monkeypatch.delenv("MCP_HEALTH_MONITOR", raising=False)
    assert health.enabled_by_env() is True
    monkeypatch.setenv("MCP_HEALTH_MONITOR", "0")
    assert health.enabled_by_env() is False

    assert "16 倍" in guide
    assert "OBO" in guide
    assert "7 天" in guide


def test_mcp_transport_dependencies_match_lock_files():
    project = tomli.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    base_requirements = {
        requirement.name: requirement
        for requirement in map(Requirement, project["project"]["dependencies"])
    }
    full_lock = ROOT / "requirements-lock.txt"
    runtime_lock = ROOT / "requirements-lock-runtime.txt"

    for package_name in ("httpx", "httpcore"):
        requirement = base_requirements[package_name]
        full_version = _locked_version(full_lock, package_name)
        runtime_version = _locked_version(runtime_lock, package_name)
        assert requirement.specifier.contains(full_version, prereleases=True)
        assert requirement.specifier.contains(runtime_version, prereleases=True)
        assert full_version == runtime_version

def test_production_mcp_template_matches_oauth_and_domain_release_requirements():
    local_env = (ROOT / ".env.example").read_text(encoding="utf-8")
    production_env = (ROOT / "部署/prod-4c8g/env.production").read_text(
        encoding="utf-8"
    )
    operator_guide = (ROOT / "docs/operations/mcp-server-governance.md").read_text(
        encoding="utf-8"
    )
    deployment_guide = (ROOT / "部署/prod-4c8g/README.md").read_text(
        encoding="utf-8"
    )
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert "本地 Compose 单体服务默认放行" in local_env
    assert "MCP_ALLOWED_HOSTS: ${MCP_ALLOWED_HOSTS:-mcp-service:8091}" in compose
    required_names = (
        "MCP_PROTOCOL_AUTH_MODE",
        "TOOL_APPROVAL_MODE",
        "MCP_ALLOWED_HOSTS",
        "MCP_OAUTH_ISSUER_URL",
        "MCP_OAUTH_RESOURCE_URL",
        "MCP_OAUTH_INTROSPECTION_URL",
        "MCP_OAUTH_CLIENT_ID",
        "MCP_OAUTH_CLIENT_SECRET",
        "MCP_EGRESS_ALLOWLIST",
    )
    for name in required_names:
        assert f"{name}=" in production_env

    assert "MCP_PROTOCOL_AUTH_MODE=oauth" in production_env
    assert "TOOL_APPROVAL_MODE=required" in production_env
    assert "COMPOSE_PROFILES=mcp-domains" in production_env
    assert "MCP_ALLOWED_HOSTS=" in production_env
    assert "生产预检要求下方三个域资源 URL" in production_env
    assert "export COMPOSE_PROFILES=mcp-domains" in deployment_guide
    assert "--profile mcp-domains build app rag-service mcp-knowledge mcp-data mcp-results" in deployment_guide
    domain_start = (
        "--profile mcp-domains up -d mcp-knowledge mcp-data mcp-results"
    )
    application_start = (
        "--profile mcp-domains up -d app rag-service agent-worker"
    )
    assert domain_start in deployment_guide
    assert application_start in deployment_guide
    assert deployment_guide.index(domain_start) < deployment_guide.index(
        application_start
    )
    for domain in ("KNOWLEDGE", "DATA", "RESULTS"):
        assert f"MCP_OAUTH_RESOURCE_URL_{domain}=" in production_env
    assert "显式设置 `MCP_PROTOCOL_AUTH_MODE=oauth`" in operator_guide
    assert "`TOOL_APPROVAL_MODE=required`" in operator_guide
    assert "MCP_EGRESS_ALLOWLIST` 至少包含一个批准的精确上游 Host" in operator_guide
    assert "生产/预发拒绝通配符" in operator_guide
    assert "Compose 会为每个域自动追加内部 Host" in operator_guide
    assert "生产和生产验收固定使用 Compose profile `mcp-domains`" in deployment_guide
    for service in ("mcp-knowledge", "mcp-data", "mcp-results"):
        assert (
            f'MCP_ALLOWED_HOSTS: "${{MCP_ALLOWED_HOSTS:-}},{service}:8091"'
            in compose
        )


@pytest.mark.parametrize("domain", ["KNOWLEDGE", "DATA", "RESULTS"])
def test_production_preflight_rejects_broad_domain_oauth_scope(tmp_path, domain):
    env_file = _write_valid_production_env(
        tmp_path / "env.production",
        {f"MCP_OAUTH_REQUIRED_SCOPES_{domain}": "mcp:read mcp:tools"},
    )

    errors = _PRODUCTION_ENV_VALIDATOR.validate_production_env(env_file)

    assert (
        f"MCP_OAUTH_REQUIRED_SCOPES_{domain} must not contain the broad mcp:tools scope"
        in errors
    )


def test_production_preflight_accepts_fine_grained_domain_oauth_scopes(tmp_path):
    env_file = _write_valid_production_env(
        tmp_path / "env.production",
        {
            "MCP_OAUTH_REQUIRED_SCOPES_DATA": (
                "mcp:data:query mcp:catalog:read"
            ),
        },
    )

    assert _PRODUCTION_ENV_VALIDATOR.validate_production_env(env_file) == []


def test_production_preflight_rejects_foreign_domain_oauth_scopes(tmp_path):
    env_file = _write_valid_production_env(
        tmp_path / "env.production",
        {"MCP_OAUTH_REQUIRED_SCOPES_DATA": "mcp:data:query mcp:knowledge:read"},
    )

    errors = _PRODUCTION_ENV_VALIDATOR.validate_production_env(env_file)

    assert (
        "MCP_OAUTH_REQUIRED_SCOPES_DATA must not contain scopes for other MCP domains"
        in errors
    )
