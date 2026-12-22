"""客服 API-only 离线参数门禁测试。"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

import api_only_preflight as preflight
from render_api_only_gateway import render_config

REPO_ROOT = Path(__file__).resolve().parents[2]


class _ComposeLoader(yaml.SafeLoader):
    """只为离线合同测试识别 Compose 的 !override / !reset 标记。"""


def _construct_compose_tag(loader, _tag, node):
    if isinstance(node, MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, ScalarNode):
        return loader.construct_scalar(node)
    raise TypeError("unsupported compose YAML node")


_ComposeLoader.add_multi_constructor("!", _construct_compose_tag)


def valid_profile(outside: Path) -> dict:
    run_id = "cs-api-test-0001"
    source_sha = "a" * 40
    backend_ref = f"ghcr.io/acme/agent@sha256:{'1' * 64}"
    gateway_file = outside / f"apisix-{len(list(outside.glob('apisix-*.yaml')))}.yaml"
    gateway_config = render_config(
        (REPO_ROOT / "apisix" / "apisix.yaml").read_text(encoding="utf-8"),
        run_id,
    )
    gateway_file.write_bytes(gateway_config.encode("utf-8"))
    return {
        "schemaVersion": 1,
        "mode": "api-only",
        "runId": run_id,
        "projectName": f"cs-api-acceptance-{run_id}",
        "classification": "isolated-test",
        "production": False,
        "host": {
            "dedicated": True,
            "cpuCores": 4,
            "memoryMiB": 8192,
            "availableMemoryMiB": 2048,
            "availableDiskMiB": 6000,
        },
        "endpoint": {
            "transport": "ssh-local-forward",
            "baseUrl": "http://127.0.0.1:4380/api",
            "localBindAddress": "127.0.0.1",
            "localPort": 4380,
            "remoteBindAddress": "127.0.0.1",
            "remotePort": 4380,
            "targetService": "apisix",
        },
        "release": {
            "sourceSha": source_sha,
            "backendImage": backend_ref,
            "backendSourceSha": source_sha,
            "gatewayConfigSourceSha": source_sha,
            "gatewayConfigSourceFileSha256": hashlib.sha256(
                (REPO_ROOT / "apisix" / "apisix.yaml").read_bytes()
            ).hexdigest(),
            "gatewayConfigFile": str(gateway_file),
            "gatewayConfigFileSha256": hashlib.sha256(
                gateway_config.encode("utf-8")
            ).hexdigest(),
            "gatewayBaseImage": f"apache/apisix@sha256:{'2' * 64}",
        },
        "infrastructureImages": {
            "postgres": f"pgvector/pgvector@sha256:{'3' * 64}",
            "redis": f"redis@sha256:{'4' * 64}",
            "pgbouncer": f"edoburu/pgbouncer@sha256:{'5' * 64}",
        },
        "tenant": {
            "tenantId": run_id,
            "gatewayInjectedTenantId": run_id,
            "normalProvisioning": True,
        },
        "namespaces": {
            "database": f"{run_id}-database",
            "cacheRedis": f"{run_id}-cache",
            "authRedis": f"{run_id}-auth",
            "queue": f"{run_id}-queue",
        },
        "services": {
            "api": ["apisix", "app"],
            "workers": ["beat", "cs-dispatcher", "maintenance-worker"],
            "data": ["postgres", "redis", "auth-redis", "redis-broker", "pgbouncer"],
            "publicFrontends": [],
        },
        "controls": {
            "modelCallsDisabled": True,
            "paidModelCallsDisabled": True,
            "noModelProvidersConfigured": True,
            "realRefundsDisabled": True,
            "externalCallbacksDisabled": True,
            "noSeedData": True,
            "dedicatedDatabase": True,
            "dedicatedRedis": True,
            "dedicatedQueue": True,
            "normalLoginRequired": True,
            "tenantProvisionedThroughNormalFlow": True,
            "schemaMatchesRelease": True,
            "businessGatewayMode": "sandbox",
            "refundRequestMode": "sandbox",
        },
        "diskBudget": {
            "imageUnpackedMiB": {
                "backend": 900,
                "apisix": 220,
                "postgres": 350,
                "redis": 80,
                "pgbouncer": 45,
            },
            "dataAndLogsReserveMiB": 1024,
            "rollbackBackendReserveMiB": 900,
        },
    }


class ApiOnlyPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="cs-api-preflight-")
        self.outside = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_api_only_compose_keeps_private_gateway_and_frontends_opt_in(self) -> None:
        compose_file = REPO_ROOT / preflight.API_ONLY_COMPOSE
        original = compose_file.read_text(encoding="utf-8")
        acceptance_text = (REPO_ROOT / preflight.ACCEPTANCE_COMPOSE).read_text(
            encoding="utf-8"
        )
        parsed = yaml.load(original, Loader=_ComposeLoader)
        self.assertEqual(
            [],
            preflight.validate_api_only_compose_text(original, acceptance_text),
        )
        self.assertIs(True, parsed["networks"]["agent-net"]["internal"])
        self.assertEqual(
            ["cs-browser-acceptance"],
            parsed["services"]["frontend"]["profiles"],
        )
        self.assertEqual(
            ["cs-browser-acceptance"],
            parsed["services"]["frontend-admin"]["profiles"],
        )
        self.assertEqual(
            ["cs-browser-acceptance"],
            parsed["services"]["frontend-cs"]["profiles"],
        )
        changed = original.replace("internal: true", "internal: false", 1)
        errors = preflight.validate_api_only_compose_text(changed, acceptance_text)
        self.assertIn("compose.apiOnly.contract", errors)
        public_gateway = acceptance_text.replace(
            "127.0.0.1:${CS_ACCEPTANCE_GATEWAY_PORT:?required}:9080",
            "0.0.0.0:${CS_ACCEPTANCE_GATEWAY_PORT:?required}:9080",
        )
        errors = preflight.validate_api_only_compose_text(original, public_gateway)
        self.assertIn("compose.apiOnly.loopbackGateway", errors)

    def test_accepts_loopback_same_sha_isolated_profile(self) -> None:
        self.assertEqual(
            [], preflight.validate_profile(valid_profile(self.outside), REPO_ROOT)
        )

    def test_rejects_public_or_old_site_targets(self) -> None:
        for target in (
            "https://cs.anyanyan.me/api",
            "http://203.0.113.10:4380/api",
            "http://127.0.0.1:4380/api?next=https://cs.anyanyan.me",
        ):
            with self.subTest(target=target):
                profile = valid_profile(self.outside)
                profile["endpoint"]["baseUrl"] = target
                self.assertIn(
                    "endpoint.baseUrl", preflight.validate_profile(profile, REPO_ROOT)
                )

    def test_rejects_frontend_and_non_isolated_namespaces(self) -> None:
        profile = valid_profile(self.outside)
        profile["services"]["api"].append("frontend-cs")
        profile["namespaces"]["queue"] = profile["namespaces"]["cacheRedis"]
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("services.api", errors)
        self.assertIn("namespaces.unique", errors)

    def test_timeout_path_requires_beat_and_maintenance_worker(self) -> None:
        profile = valid_profile(self.outside)
        profile["services"]["workers"].remove("beat")
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("services.workers", errors)

    def test_rejects_revision_tenant_and_production_guards(self) -> None:
        profile = valid_profile(self.outside)
        profile["release"]["gatewayConfigSourceSha"] = "b" * 40
        profile["tenant"]["tenantId"] = "default"
        profile["controls"]["realRefundsDisabled"] = False
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("release.gatewayConfigSourceSha", errors)
        self.assertIn("tenant.tenantId", errors)
        self.assertIn("controls.realRefundsDisabled", errors)

    def test_keeps_browser_memory_floor_and_blocks_unproven_disk_budget(self) -> None:
        profile = valid_profile(self.outside)
        profile["host"]["memoryMiB"] = 8191
        profile["host"]["availableDiskMiB"] = 3000
        profile["diskBudget"]["imageUnpackedMiB"]["backend"] = None
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("host.memoryMiB", errors)
        self.assertIn("diskBudget.imageUnpackedMiB.backend", errors)

    def test_rejects_disk_budget_below_images_data_and_rollback_copy(self) -> None:
        profile = valid_profile(self.outside)
        profile["host"]["availableDiskMiB"] = 3518
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("host.availableDiskMiB", errors)

    def test_rejects_zero_digest_and_unknown_public_domain_fields(self) -> None:
        profile = valid_profile(self.outside)
        profile["release"]["sourceSha"] = "0" * 40
        profile["domains"] = {"customerOrigin": "https://old.example"}
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("release.sourceSha", errors)
        self.assertIn("profile.keys", errors)

    def test_rejects_changed_gateway_tenant_mapping_and_hash(self) -> None:
        profile = valid_profile(self.outside)
        config_path = Path(profile["release"]["gatewayConfigFile"])
        content = config_path.read_text(encoding="utf-8")
        changed = content.replace(
            f'X-Tenant-Id: "{profile["runId"]}"',
            'X-Tenant-Id: "default"',
            1,
        )
        config_path.write_bytes(changed.encode("utf-8"))
        profile["release"]["gatewayConfigFileSha256"] = hashlib.sha256(
            changed.encode("utf-8")
        ).hexdigest()
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("release.gatewayConfigFile.tenantRoutes", errors)

        profile = valid_profile(self.outside)
        config_path = Path(profile["release"]["gatewayConfigFile"])
        config_path.write_text(
            config_path.read_text(encoding="utf-8") + "# changed\n",
            encoding="utf-8",
        )
        errors = preflight.validate_profile(profile, REPO_ROOT)
        self.assertIn("release.gatewayConfigFileSha256", errors)


class GatewayConfigRenderTests(unittest.TestCase):
    def test_renders_only_three_default_tenant_routes(self) -> None:
        source = (REPO_ROOT / "apisix" / "apisix.yaml").read_text(encoding="utf-8")
        rendered = render_config(source, "cs-api-test-0001")
        self.assertEqual(3, rendered.count('X-Tenant-Id: "cs-api-test-0001"'))
        self.assertEqual(0, rendered.count('X-Tenant-Id: "default"'))
        self.assertEqual(3, source.count('X-Tenant-Id: "default"'))

    def test_fails_closed_on_default_tenant_or_route_drift(self) -> None:
        source = (REPO_ROOT / "apisix" / "apisix.yaml").read_text(encoding="utf-8")
        with self.assertRaises(ValueError):
            render_config(source, "default")
        with self.assertRaises(ValueError):
            render_config(
                source.replace('X-Tenant-Id: "default"', "", 1),
                "cs-api-test-0001",
            )
        with self.assertRaises(ValueError):
            render_config(
                source.replace("id: auth-service", "id: renamed-auth", 1),
                "cs-api-test-0001",
            )


if __name__ == "__main__":
    unittest.main()
