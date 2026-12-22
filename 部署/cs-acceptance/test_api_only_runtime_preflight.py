"""客服 API-only 服务器预检的纯离线契约测试。"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

import api_only_runtime_preflight as runtime


def _profile() -> dict:
    run_id = "cs-api-test-0001"
    source_sha = "a" * 40
    backend = f"ghcr.io/acme/agent@sha256:{'1' * 64}"
    return {
        "runId": run_id,
        "projectName": f"cs-api-acceptance-{run_id}",
        "release": {
            "sourceSha": source_sha,
            "backendImage": backend,
            "gatewayBaseImage": f"apache/apisix@sha256:{'2' * 64}",
            "gatewayConfigFile": "/srv/cs-api-test-0001/apisix.yaml",
        },
        "infrastructureImages": {
            "postgres": f"pgvector/pgvector@sha256:{'3' * 64}",
            "redis": f"redis@sha256:{'4' * 64}",
            "pgbouncer": f"edoburu/pgbouncer@sha256:{'5' * 64}",
        },
        "endpoint": {"remotePort": 4380},
    }


def _manifest(profile: dict) -> dict:
    return {
        "commit": profile["release"]["sourceSha"],
        "created": "2026-12-07T00:00:00Z",
        "images": {
            name: f"ghcr.io/acme/agent@sha256:{digit * 64}"
            for name, digit in (
                ("backend", "1"),
                ("frontend", "6"),
                ("admin", "7"),
                ("cs", "8"),
            )
        },
    }


def _inventory(profile: dict) -> tuple[list[dict], dict, dict, dict]:
    project = profile["projectName"]
    network_name = f"{project}_agent-net"
    repo_root = Path("/srv/agent-release-checkout")
    image_refs = runtime._expected_images(profile)
    services = sorted(runtime.EXPECTED_SERVICES)
    containers = []
    repo_digests = {}
    network_members = {}
    volume_projects = {}
    for index, service in enumerate(services, start=1):
        container_id = f"container-{index}"
        image_id = f"image-{service}"
        expected_image = image_refs[service]
        mounts = []
        if service in {"app", "maintenance-worker"}:
            for volume_name, destination in (
                (f"{project}_app_data", "/app/data"),
                (f"{project}_app_cache", "/app/.cache"),
            ):
                volume_projects[volume_name] = project
                mounts.append(
                    {
                        "Type": "volume",
                        "Name": volume_name,
                        "Destination": destination,
                        "RW": True,
                    }
                )
            mounts.append(
                {
                    "Type": "bind",
                    "Name": "",
                    "Source": f"/srv/cs-api-acceptance/{profile['runId']}/eval_runs",
                    "Destination": "/app/data/eval_runs",
                    "RW": True,
                }
            )
        elif service == "apisix":
            mounts = [
                {
                    "Type": "bind",
                    "Name": "",
                    "Source": profile["release"]["gatewayConfigFile"],
                    "Destination": "/usr/local/apisix/conf/apisix.yaml",
                    "RW": False,
                },
                {
                    "Type": "bind",
                    "Name": "",
                    "Source": str(repo_root / "apisix/config.yaml"),
                    "Destination": "/usr/local/apisix/conf/config.yaml",
                    "RW": False,
                },
                {
                    "Type": "bind",
                    "Name": "",
                    "Source": str(repo_root / "apisix/plugins"),
                    "Destination": "/usr/local/apisix/custom_plugins/apisix/plugins",
                    "RW": False,
                },
            ]
        elif service in {"postgres", "redis", "auth-redis", "redis-broker"}:
            volume_name = f"{project}_{service}_data"
            mounts = [
                {
                    "Type": "volume",
                    "Name": volume_name,
                    "Destination": "/data",
                    "RW": True,
                }
            ]
            volume_projects[volume_name] = project
        ports = (
            {
                "9080/tcp": [
                    {"HostIp": "127.0.0.1", "HostPort": "4380"}
                ]
            }
            if service == "apisix"
            else {}
        )
        revision = (
            profile["release"]["sourceSha"]
            if service in runtime.BACKEND_SERVICES
            else ""
        )
        containers.append(
            {
                "id": container_id,
                "imageId": image_id,
                "state": "exited" if service == "db-migrate" else "running",
                "exitCode": 0,
                "configImage": expected_image,
                "project": project,
                "service": service,
                "revision": revision,
                "ports": ports,
                "networks": {network_name: {}},
                "mounts": mounts,
            }
        )
        repo_digests[image_id] = [expected_image]
        network_members[container_id] = {"Name": service}
    networks = {
        network_name: {
            "project": project,
            "internal": True,
            "containers": network_members,
        }
    }
    return containers, networks, volume_projects, repo_digests


class ApiOnlyRuntimePreflightTests(unittest.TestCase):
    def test_release_manifest_requires_same_source_and_backend_digest(self) -> None:
        profile = _profile()
        manifest = _manifest(profile)
        self.assertEqual([], runtime.validate_release_manifest(manifest, profile))

        changed = copy.deepcopy(manifest)
        changed["commit"] = "b" * 40
        self.assertIn(
            "manifest.commit", runtime.validate_release_manifest(changed, profile)
        )
        changed = copy.deepcopy(manifest)
        changed["images"]["backend"] = f"ghcr.io/acme/agent@sha256:{'9' * 64}"
        self.assertIn(
            "manifest.images.backend",
            runtime.validate_release_manifest(changed, profile),
        )
        changed = copy.deepcopy(manifest)
        changed["images"]["admin"] = f"ghcr.io/acme/agent@sha256:{'0' * 64}"
        self.assertIn(
            "manifest.images.admin.digest",
            runtime.validate_release_manifest(changed, profile),
        )

    def test_accepts_only_same_digest_private_runtime_and_migration(self) -> None:
        profile = _profile()
        containers, networks, volumes, image_digests = _inventory(profile)
        self.assertEqual(
            [],
            runtime.validate_inventory(
                profile,
                containers,
                networks,
                volumes,
                image_digests,
                Path("/srv/agent-release-checkout"),
            ),
        )

    def test_rejects_shared_project_image_network_volume_and_public_port(self) -> None:
        profile = _profile()
        containers, networks, volumes, image_digests = _inventory(profile)
        app = next(row for row in containers if row["service"] == "app")
        app["project"] = "agent"
        app["configImage"] = "ghcr.io/acme/agent:main"
        image_digests[app["imageId"]] = ["ghcr.io/acme/agent:main"]
        app["networks"]["agent_default"] = {}
        app["mounts"][0]["Name"] = "agent_app_data"
        api = next(row for row in containers if row["service"] == "apisix")
        api["ports"]["9080/tcp"][0]["HostIp"] = "0.0.0.0"
        app["mounts"].append(
            {
                "Type": "bind",
                "Name": "",
                "Source": "/srv/agent/data",
                "Destination": "/mnt/shared-read-only",
                "RW": False,
            }
        )
        errors = runtime.validate_inventory(
            profile,
            containers,
            networks,
            volumes,
            image_digests,
            Path("/srv/agent-release-checkout"),
        )
        for expected in (
            "container.project",
            "container.image.app",
            "container.imageDigest.app",
            "container.externalNetwork.app",
            "container.sharedVolume.app",
            "container.unexpectedBind.app",
            "container.publicPort",
        ):
            self.assertIn(expected, errors)

    def test_requires_same_backend_and_successful_migration(self) -> None:
        profile = _profile()
        containers, networks, volumes, image_digests = _inventory(profile)
        migration = next(row for row in containers if row["service"] == "db-migrate")
        migration["exitCode"] = 2
        migration["revision"] = "b" * 40
        errors = runtime.validate_inventory(
            profile,
            containers,
            networks,
            volumes,
            image_digests,
            Path("/srv/agent-release-checkout"),
        )
        self.assertIn("container.migrationExitCode", errors)
        self.assertIn("container.revision.db-migrate", errors)

    def test_requires_timeout_scheduler_and_worker(self) -> None:
        profile = _profile()
        containers, networks, volumes, image_digests = _inventory(profile)
        worker = next(
            row for row in containers if row["service"] == "maintenance-worker"
        )
        worker["configImage"] = "ghcr.io/acme/agent:main"
        errors = runtime.validate_inventory(
            profile,
            containers,
            networks,
            volumes,
            image_digests,
            Path("/srv/agent-release-checkout"),
        )
        self.assertIn("container.image.maintenance-worker", errors)

    def test_requires_only_expected_read_only_gateway_binds(self) -> None:
        profile = _profile()
        containers, networks, volumes, image_digests = _inventory(profile)
        gateway = next(row for row in containers if row["service"] == "apisix")
        gateway["mounts"][1]["Source"] = "/srv/agent/shared-config.yaml"
        errors = runtime.validate_inventory(
            profile,
            containers,
            networks,
            volumes,
            image_digests,
            Path("/srv/agent-release-checkout"),
        )
        self.assertIn("container.unexpectedBind.apisix", errors)

    def test_service_target_report_contains_no_credential_fields(self) -> None:
        targets = {
            "postgres": {
                "host": "postgres",
                "port": 5432,
                "memoryDatabase": "agent_memory",
                "businessDatabase": "agent_business",
            },
            "redis": {
                "cache": {"host": "redis", "port": 6379, "database": "0"},
                "auth": {
                    "host": "auth-redis",
                    "port": 6379,
                    "database": "0",
                },
                "broker": {
                    "host": "redis-broker",
                    "port": 6379,
                    "database": "1",
                },
                "result": {
                    "host": "redis-broker",
                    "port": 6379,
                    "database": "2",
                },
            },
        }
        self.assertEqual([], runtime.validate_service_targets(targets))
        self.assertNotIn("password", str(targets).lower())

        changed = copy.deepcopy(targets)
        changed["postgres"]["host"] = "production-postgres"
        self.assertEqual(
            ["serviceTargets.postgres"], runtime.validate_service_targets(changed)
        )

    def test_health_requires_revision_migrations_and_both_schemas(self) -> None:
        source_sha = "a" * 40
        health = {
            "build": {"commit": source_sha[:7], "dirty": False},
            "migrations": {
                "status": "ok",
                "packaged_max": "159_cs_timeout_ticket_summary_jobs.sql",
                "applied_max": "159_cs_timeout_ticket_summary_jobs.sql",
            },
            "schema": {
                "status": "ok",
                "databases": {
                    "agent_memory": {"status": "ok"},
                    "agent_business": {"status": "ok"},
                },
            },
        }
        self.assertEqual([], runtime.validate_database_health(health, source_sha))

        changed = copy.deepcopy(health)
        changed["migrations"]["applied_max"] = "158_previous.sql"
        self.assertEqual(
            ["databaseHealth.migrations"],
            runtime.validate_database_health(changed, source_sha),
        )
        changed = copy.deepcopy(health)
        changed["schema"]["databases"]["agent_business"]["status"] = "unknown"
        self.assertEqual(
            ["databaseHealth.schema"],
            runtime.validate_database_health(changed, source_sha),
        )


if __name__ == "__main__":
    unittest.main()
