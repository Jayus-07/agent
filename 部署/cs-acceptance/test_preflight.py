"""客服隔离验收 preflight 的无外连定向回归。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = Path(__file__).with_name("preflight.py")
SPEC = importlib.util.spec_from_file_location("cs_acceptance_preflight", MODULE_PATH)
assert SPEC and SPEC.loader
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


class _ComposeYamlLoader(yaml.SafeLoader):
    pass


def _construct_compose_tag(loader: yaml.SafeLoader, _tag_suffix: str, node: yaml.Node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


_ComposeYamlLoader.add_multi_constructor("!", _construct_compose_tag)


def valid_profile(outside: Path) -> dict:
    run_id = "cs-e2e-test-1234"
    source_sha = "a" * 40
    profile = {
        "schemaVersion": 2,
        "runId": run_id,
        "projectName": f"cs-acceptance-{run_id}",
        "classification": "isolated-test",
        "production": False,
        "host": {
            "dedicated": True,
            "cpuCores": 4,
            "memoryMiB": 8192,
            "availableMemoryMiB": 2048,
        },
        "domains": {
            "customerOrigin": "https://customer.test.example.invalid",
            "agentOrigin": "https://agent.test.example.invalid",
            "gatewayOrigin": "https://api.test.example.invalid",
            "adminOrigin": "https://admin.test.example.invalid",
            "productionHostnames": ["example.com"],
        },
        "ports": {"customer": 4310, "admin": 4320, "agent": 4330, "gateway": 4380},
        "infrastructureImages": {
            "apisix": "apache/apisix@sha256:" + "1" * 64,
            "postgres": "pgvector/pgvector@sha256:" + "2" * 64,
            "redis": "redis@sha256:" + "3" * 64,
            "pgbouncer": "edoburu/pgbouncer@sha256:" + "4" * 64,
        },
        "namespaces": {name: f"{run_id}-{name}" for name in ("database", "redis", "runtime", "queue")},
        "controls": {
            "paidModelCallsDisabled": True,
            "modelCallsDisabled": True,
            "noModelProvidersConfigured": True,
            "realRefundsDisabled": True,
            "externalCallbacksDisabled": True,
            "noSeedData": True,
            "tenantCreatedThroughNormalFlow": True,
            "businessGatewayMode": "sandbox",
            "refundRequestMode": "sandbox",
        },
        "release": {
            "sourceSha": source_sha,
            "gatewayConfigSha": source_sha,
            "images": {
                name: {
                    "ref": f"ghcr.io/acme/agent@sha256:{name[0] * 64}",
                    "sourceSha": source_sha,
                }
                for name in ("backend", "frontend", "admin", "cs")
            },
            "buildOrigins": {
                "customerOrigin": "https://customer.test.example.invalid",
                "customerAdminUrl": "https://admin.test.example.invalid",
                "customerCsUrl": "https://agent.test.example.invalid",
                "agentWsOrigin": "wss://api.test.example.invalid",
            },
        },
        "paths": {
            "composeEnvFile": str(outside / "compose.env"),
            "runtimeEnvFile": str(outside / "runtime.env"),
            "releaseManifestFile": str(outside / "acceptance-images.json"),
            "evalRunsHostDir": str(outside / "eval-runs"),
        },
    }
    env_values = {
        "RUNTIME_ENV_FILE": str(outside / "runtime.env"),
        "CS_ACCEPTANCE_CONTAINER_PREFIX": f"cs-acceptance-{run_id}",
        "CS_ACCEPTANCE_EVAL_RUNS_DIR": str(outside / "eval-runs"),
        "EVAL_RUNS_HOST_DIR": str(outside / "eval-runs"),
        "CS_ACCEPTANCE_CUSTOMER_PORT": "4310",
        "CS_ACCEPTANCE_ADMIN_PORT": "4320",
        "CS_ACCEPTANCE_AGENT_PORT": "4330",
        "CS_ACCEPTANCE_GATEWAY_PORT": "4380",
        "CS_ACCEPTANCE_APISIX_IMAGE": profile["infrastructureImages"]["apisix"],
        "CS_ACCEPTANCE_POSTGRES_IMAGE": profile["infrastructureImages"]["postgres"],
        "CS_ACCEPTANCE_REDIS_IMAGE": profile["infrastructureImages"]["redis"],
        "CS_ACCEPTANCE_PGBOUNCER_IMAGE": profile["infrastructureImages"]["pgbouncer"],
        "PGPASSWORD": "test-synthetic-pg-password",
        "PG_READONLY_PASSWORD": "test-synthetic-readonly-password",
        "REDIS_PASSWORD": "test-synthetic-redis-password",
        "REDIS_BROKER_PASSWORD": "test-synthetic-broker-password",
        "AUTH_REDIS_PASSWORD": "test-synthetic-auth-password",
        "API_KEY": "test-synthetic-api-key",
        "JWT_SECRET": "test-synthetic-jwt-secret",
        "GATEWAY_TRUST_SECRET": "test-synthetic-gateway-secret",
    }
    for name, image in profile["release"]["images"].items():
        env_values[f"IMAGE_{name.upper()}"] = image["ref"]
    (outside / "compose.env").write_text(
        "\n".join(f"{key}={value}" for key, value in env_values.items()),
        encoding="utf-8",
    )
    (outside / "runtime.env").write_text("ENV_MODE=cloud\nLOG_FORMAT=json\n", encoding="utf-8")
    manifest = {
        "acceptanceRunId": run_id,
        "commit": source_sha,
        "gatewayConfigSha": source_sha,
        "images": {name: image["ref"] for name, image in profile["release"]["images"].items()},
        "imageSources": {name: source_sha for name in profile["release"]["images"]},
        "infrastructureImages": profile["infrastructureImages"],
        "buildOrigins": profile["release"]["buildOrigins"],
        "productionHostnames": profile["domains"]["productionHostnames"],
        "imageSizesBytes": {name: 12345 for name in profile["release"]["images"]},
        "tags": {
            name: (f"ghcr.io/acme/agent:cs-acceptance-{run_id}-12345678-1-{name}-{source_sha[:7]}")
            for name in profile["release"]["images"]
        },
    }
    (outside / "acceptance-images.json").write_text(json.dumps(manifest), encoding="utf-8")
    return profile


class AcceptancePreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="cs-acceptance-test-")
        self.outside = Path(self.temp.name)
        (self.outside / "eval-runs").mkdir()
        self.overlay = REPO_ROOT / "部署" / "cs-acceptance" / "docker-compose.acceptance.yml"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_accepts_only_complete_isolated_profile(self) -> None:
        errors = preflight.validate_profile(valid_profile(self.outside), REPO_ROOT, self.overlay)
        self.assertEqual([], errors)

    def test_rejects_insufficient_admin_memory_headroom_and_port_collision(self) -> None:
        profile = valid_profile(self.outside)
        profile["host"]["availableMemoryMiB"] = 511
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("host.availableMemoryMiB", errors)

        profile = valid_profile(self.outside)
        profile["ports"]["admin"] = profile["ports"]["customer"]
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("ports.unique", errors)

        profile = valid_profile(self.outside)
        profile["schemaVersion"] = 1
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("schemaVersion", errors)

    def test_admin_frontend_is_same_revision_loopback_only_and_gateway_isolated(self) -> None:
        profile = valid_profile(self.outside)
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertEqual([], errors)
        self.assertEqual(
            profile["release"]["sourceSha"],
            profile["release"]["images"]["admin"]["sourceSha"],
        )

        overlay = self.overlay.read_text(encoding="utf-8")
        admin_body = preflight._compose_service_body(overlay, "frontend-admin")
        self.assertIsNotNone(admin_body)
        self.assertIn(
            "127.0.0.1:${CS_ACCEPTANCE_ADMIN_PORT:?required}:3000",
            admin_body or "",
        )
        self.assertEqual(
            ["cs-acceptance-admin-edge"],
            preflight._overridden_networks(admin_body or ""),
        )
        release_overlay = (REPO_ROOT / "部署" / "prod-4c8g" / "docker-compose.release.yml").read_text(encoding="utf-8")
        self.assertIn(
            "image: ${IMAGE_ADMIN:?IMAGE_ADMIN is required}",
            preflight._compose_service_body(release_overlay, "frontend-admin") or "",
        )

        isolated_overlay = self.outside / "admin-network-regression.yml"
        isolated_overlay.write_text(
            overlay.replace(
                "    networks: !override\n      - cs-acceptance-admin-edge\n",
                "    networks: !override\n      - agent-net\n",
                1,
            ),
            encoding="utf-8",
        )
        errors = preflight.validate_profile(profile, REPO_ROOT, isolated_overlay)
        self.assertIn("composeOverlay.adminGatewayOnly", errors)

        disconnected_overlay = self.outside / "admin-gateway-disconnected.yml"
        disconnected_overlay.write_text(
            overlay.replace(
                "      - agent-net\n      - cs-acceptance-admin-edge\n",
                "      - agent-net\n",
                1,
            ),
            encoding="utf-8",
        )
        errors = preflight.validate_profile(profile, REPO_ROOT, disconnected_overlay)
        self.assertIn("composeOverlay.apisixAdminEdge", errors)

    def test_compose_yaml_keeps_admin_on_internal_gateway_edge_and_loopback_port(self) -> None:
        compose = yaml.load(self.overlay.read_text(encoding="utf-8"), Loader=_ComposeYamlLoader)
        networks = compose["networks"]
        services = compose["services"]
        admin = services["frontend-admin"]

        self.assertTrue(networks["cs-acceptance-admin-edge"]["internal"])
        self.assertEqual(["cs-acceptance-admin-edge"], admin["networks"])
        self.assertEqual(
            ["agent-net", "cs-acceptance-admin-edge"],
            services["apisix"]["networks"],
        )
        self.assertEqual(
            ["127.0.0.1:${CS_ACCEPTANCE_ADMIN_PORT:?required}:3000"],
            admin["ports"],
        )

    def test_admin_image_must_match_customer_service_backend_sha(self) -> None:
        profile = valid_profile(self.outside)
        profile["release"]["images"]["admin"]["sourceSha"] = "b" * 40
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("release.images.admin.sourceSha", errors)

    def test_rejects_production_or_missing_external_callback_guard(self) -> None:
        profile = valid_profile(self.outside)
        profile["production"] = True
        profile["controls"]["externalCallbacksDisabled"] = False
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("classification/production", errors)
        self.assertIn("controls.externalCallbacksDisabled", errors)

    def test_rejects_production_host_and_non_unique_namespaces(self) -> None:
        profile = valid_profile(self.outside)
        profile["domains"]["agentOrigin"] = "https://cs.example.com"
        profile["namespaces"]["queue"] = profile["namespaces"]["redis"]
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("domains.productionHostnamesOverlap", errors)
        self.assertIn("namespaces.unique", errors)

    def test_rejects_mismatched_revision_and_production_baked_ws_origin(self) -> None:
        profile = valid_profile(self.outside)
        profile["release"]["images"]["cs"]["sourceSha"] = "b" * 40
        profile["release"]["buildOrigins"]["agentWsOrigin"] = "wss://cs.example.com"
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("release.images.cs.sourceSha", errors)
        self.assertIn("release.buildOrigins.agentWsOrigin", errors)

    def test_rejects_runtime_config_path_inside_repository(self) -> None:
        profile = valid_profile(self.outside)
        profile["paths"]["runtimeEnvFile"] = str(REPO_ROOT / ".env")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("paths.runtimeEnvFile", errors)

    def test_rejects_release_manifest_from_a_different_source_sha(self) -> None:
        profile = valid_profile(self.outside)
        manifest_path = Path(profile["paths"]["releaseManifestFile"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["commit"] = "b" * 40
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("releaseManifest.commit", errors)

    def test_rejects_non_acceptance_image_tags_missing_sizes_or_customer_origin(self) -> None:
        profile = valid_profile(self.outside)
        manifest_path = Path(profile["paths"]["releaseManifestFile"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["tags"]["frontend"] = "ghcr.io/acme/agent:frontend-production"
        manifest["imageSizesBytes"]["backend"] = 0
        manifest["buildOrigins"]["customerOrigin"] = "https://main.example.com"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("releaseManifest.tags.frontend", errors)
        self.assertIn("releaseManifest.imageSizesBytes.backend", errors)
        self.assertIn("releaseManifest.buildOrigins.customerOrigin", errors)

    def test_rejects_compose_eval_bind_outside_isolated_directory(self) -> None:
        profile = valid_profile(self.outside)
        env_path = Path(profile["paths"]["composeEnvFile"])
        lines = env_path.read_text(encoding="utf-8").splitlines()
        lines = [
            "EVAL_RUNS_HOST_DIR=/srv/shared-evals" if line.startswith("EVAL_RUNS_HOST_DIR=") else line for line in lines
        ]
        env_path.write_text("\n".join(lines), encoding="utf-8")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("composeEnv.EVAL_RUNS_HOST_DIR", errors)

    def test_rejects_placeholder_or_reused_runtime_secrets(self) -> None:
        profile = valid_profile(self.outside)
        env_path = Path(profile["paths"]["composeEnvFile"])
        lines = env_path.read_text(encoding="utf-8").splitlines()
        lines = ["API_KEY=changeme-replace-with-new-value" if line.startswith("API_KEY=") else line for line in lines]
        lines = ["JWT_SECRET=test-synthetic-pg-password" if line.startswith("JWT_SECRET=") else line for line in lines]
        env_path.write_text("\n".join(lines), encoding="utf-8")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("composeEnv.API_KEY", errors)
        self.assertIn("composeEnv.uniqueSecrets", errors)

    def test_rejects_secret_in_runtime_env_file(self) -> None:
        profile = valid_profile(self.outside)
        runtime_path = Path(profile["paths"]["runtimeEnvFile"])
        runtime_path.write_text("ENV_MODE=cloud\nPGPASSWORD=test-synthetic-secret\n", encoding="utf-8")
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("runtimeEnv.nonAllowlistedKey", errors)

    def test_rejects_same_compose_and_runtime_env_file(self) -> None:
        profile = valid_profile(self.outside)
        profile["paths"]["runtimeEnvFile"] = profile["paths"]["composeEnvFile"]
        errors = preflight.validate_profile(profile, REPO_ROOT, self.overlay)
        self.assertIn("paths.envFilesMustDiffer", errors)


if __name__ == "__main__":
    unittest.main()
