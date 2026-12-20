"""客服验收 Actions 工作流与构建清单的离线回归。"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = Path(__file__).resolve().parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "cs-acceptance-images.yml"
BUILD_MODULE_PATH = PACKAGE_DIR / "github_build.py"
SPEC = importlib.util.spec_from_file_location("cs_acceptance_github_build", BUILD_MODULE_PATH)
assert SPEC and SPEC.loader
github_build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(github_build)


def valid_inputs() -> dict[str, str]:
    values = {
        "run_id": "cs-e2e-test-1234",
        "customer_origin": "https://customer.cs-test.example.net",
        "admin_origin": "https://admin.cs-test.example.net",
        "agent_origin": "https://agent.cs-test.example.net",
        "gateway_ws_origin": "wss://api.cs-test.example.net",
        "production_admin_origin": "https://admin.anyanyan.me",
        "production_agent_origin": "https://cs.anyanyan.me",
        "production_ws_origin": "wss://cs.anyanyan.me",
    }
    for index, (name, prefix) in enumerate(github_build.INFRA_IMAGE_PREFIXES.items(), start=1):
        values[f"{name}_image"] = f"{prefix}{str(index) * 64}"
    return values


class BuildInputTests(unittest.TestCase):
    def test_accepts_distinct_nonproduction_origins_and_pinned_infrastructure(self) -> None:
        result = github_build.validate_build_inputs(valid_inputs())
        self.assertEqual("cs-e2e-test-1234", result["run_id"])
        self.assertEqual("https://customer.cs-test.example.net", result["build_origins"]["customerOrigin"])
        self.assertIn("anyanyan.me", result["production_hostnames"])
        self.assertEqual(4, len(result["infrastructure_images"]))

    def test_rejects_one_ip_certificate_across_distinct_test_ports(self) -> None:
        inputs = valid_inputs()
        inputs.update(
            {
                "customer_origin": "https://192.0.2.17:14431",
                "admin_origin": "https://192.0.2.17:14432",
                "agent_origin": "https://192.0.2.17:14433",
                "gateway_ws_origin": "wss://192.0.2.17:14438",
            }
        )

        with self.assertRaisesRegex(ValueError, "customer_origin"):
            github_build.validate_build_inputs(inputs)

    def test_validate_cli_writes_only_validated_step_outputs(self) -> None:
        inputs = valid_inputs()
        environment = os.environ.copy()
        environment.update(
            {
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "GITHUB_REF": f"refs/heads/cs-acceptance-build/{inputs['run_id']}",
                "RUN_ID": inputs["run_id"],
                "CUSTOMER_ORIGIN": inputs["customer_origin"],
                "ADMIN_ORIGIN": inputs["admin_origin"],
                "AGENT_ORIGIN": inputs["agent_origin"],
                "GATEWAY_WS_ORIGIN": inputs["gateway_ws_origin"],
                "PRODUCTION_ADMIN_ORIGIN": inputs["production_admin_origin"],
                "PRODUCTION_AGENT_ORIGIN": inputs["production_agent_origin"],
                "PRODUCTION_WS_ORIGIN": inputs["production_ws_origin"],
                "APISIX_IMAGE": inputs["apisix_image"],
                "POSTGRES_IMAGE": inputs["postgres_image"],
                "REDIS_IMAGE": inputs["redis_image"],
                "PGBOUNCER_IMAGE": inputs["pgbouncer_image"],
            }
        )
        with tempfile.TemporaryDirectory(prefix="cs-acceptance-output-test-") as temp_dir:
            output_path = Path(temp_dir) / "github-output"
            environment["GITHUB_OUTPUT"] = str(output_path)
            result = subprocess.run(
                [sys.executable, str(BUILD_MODULE_PATH), "validate"],
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            outputs = dict(line.split("=", maxsplit=1) for line in output_path.read_text(encoding="utf-8").splitlines())
            self.assertEqual(inputs["run_id"], outputs["run_id"])
            self.assertEqual(
                "https://customer.cs-test.example.net",
                json.loads(outputs["build_origins_json"])["customerOrigin"],
            )

    def test_accepts_opt_in_push_with_complete_nonsecret_configuration(self) -> None:
        inputs = valid_inputs()
        config = {key: inputs[key] for key in github_build.BUILD_CONFIG_FIELDS}
        environment = {
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": f"refs/heads/cs-acceptance-build/{inputs['run_id']}",
            "CS_ACCEPTANCE_BUILD_CONFIG_JSON": json.dumps(config),
            "PRODUCTION_ADMIN_ORIGIN": inputs["production_admin_origin"],
            "PRODUCTION_AGENT_ORIGIN": inputs["production_agent_origin"],
            "PRODUCTION_WS_ORIGIN": inputs["production_ws_origin"],
        }

        result = github_build.validate_build_inputs(github_build.resolve_trigger_inputs(environment))

        self.assertEqual(inputs["run_id"], result["run_id"])
        self.assertEqual(4, len(result["infrastructure_images"]))

    def test_rejects_missing_malformed_or_non_allowlisted_push_configuration(self) -> None:
        inputs = valid_inputs()
        config = {key: inputs[key] for key in github_build.BUILD_CONFIG_FIELDS}
        base = {
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_REF": f"refs/heads/cs-acceptance-build/{inputs['run_id']}",
        }
        invalid_configs = (
            "",
            "not-json",
            json.dumps({**config, "registry_password": "not-allowed"}),
            json.dumps({**config, "run_id": "cs-e2e-other-1234"}),
            json.dumps(config).replace('"run_id":', '"run_id":"duplicate","run_id":'),
        )
        for raw_config in invalid_configs:
            with self.subTest(raw_config="<redacted-or-empty>"):
                with self.assertRaises(ValueError):
                    github_build.resolve_trigger_inputs({**base, "CS_ACCEPTANCE_BUILD_CONFIG_JSON": raw_config})

    def test_rejects_main_ordinary_candidate_and_tag_refs_for_every_event(self) -> None:
        inputs = valid_inputs()
        config = {key: inputs[key] for key in github_build.BUILD_CONFIG_FIELDS}
        for event in ("push", "workflow_dispatch"):
            for ref in (
                "refs/heads/main",
                "refs/heads/codex/customer-service-candidate",
                "refs/heads/fix/cs-acceptance-build-test",
                f"refs/tags/cs-acceptance-build/{inputs['run_id']}",
            ):
                with self.subTest(event=event, ref=ref):
                    env = {
                        "GITHUB_EVENT_NAME": event,
                        "GITHUB_REF": ref,
                        "CS_ACCEPTANCE_BUILD_CONFIG_JSON": json.dumps(config),
                    }
                    with self.assertRaisesRegex(ValueError, "github.ref"):
                        github_build.resolve_trigger_inputs(env)

    def test_cli_rejects_unapproved_ref_before_writing_outputs(self) -> None:
        inputs = valid_inputs()
        environment = os.environ.copy()
        environment.update(
            {
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/main",
                "CS_ACCEPTANCE_BUILD_CONFIG_JSON": json.dumps(
                    {key: inputs[key] for key in github_build.BUILD_CONFIG_FIELDS}
                ),
            }
        )
        with tempfile.TemporaryDirectory(prefix="cs-acceptance-ref-test-") as temp_dir:
            output_path = Path(temp_dir) / "github-output"
            environment["GITHUB_OUTPUT"] = str(output_path)
            result = subprocess.run(
                [sys.executable, str(BUILD_MODULE_PATH), "validate"],
                check=False,
                capture_output=True,
                text=True,
                env=environment,
            )
            self.assertEqual(2, result.returncode)
            self.assertFalse(output_path.exists())

    def test_rejects_missing_values_bad_schemes_and_non_origins(self) -> None:
        cases = (
            ("customer_origin", ""),
            ("agent_origin", "http://agent.cs-test.example.net"),
            ("gateway_ws_origin", "https://api.cs-test.example.net"),
            ("admin_origin", "https://admin.cs-test.example.net/path"),
            ("run_id", "cs-e2e-<main>"),
        )
        for key, value in cases:
            with self.subTest(key=key):
                inputs = valid_inputs()
                inputs[key] = value
                with self.assertRaises(ValueError):
                    github_build.validate_build_inputs(inputs)

    def test_rejects_official_production_domains_and_their_subdomains(self) -> None:
        for hostname in ("cs.anyanyan.me", "qa.cs.anyanyan.me"):
            with self.subTest(hostname=hostname):
                inputs = valid_inputs()
                inputs["agent_origin"] = f"https://{hostname}"
                with self.assertRaisesRegex(ValueError, "origins.productionHost"):
                    github_build.validate_build_inputs(inputs)

    def test_rejects_domains_overlapping_repository_production_variables(self) -> None:
        inputs = valid_inputs()
        inputs["production_admin_origin"] = "https://ops.company.example"
        inputs["admin_origin"] = "https://e2e.ops.company.example"
        with self.assertRaisesRegex(ValueError, "origins.productionHost"):
            github_build.validate_build_inputs(inputs)

    def test_rejects_duplicate_test_hostnames_and_unpinned_infrastructure(self) -> None:
        inputs = valid_inputs()
        inputs["admin_origin"] = inputs["customer_origin"]
        with self.assertRaisesRegex(ValueError, "origins.uniqueHosts"):
            github_build.validate_build_inputs(inputs)
        inputs = valid_inputs()
        inputs["redis_image"] = "redis:latest"
        with self.assertRaisesRegex(ValueError, "redis_image"):
            github_build.validate_build_inputs(inputs)


class ImageManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.run_id = "cs-e2e-test-1234"
        self.source_sha = "a" * 40
        self.repository = "ghcr.io/example/agent"
        self.build_origins = github_build.validate_build_inputs(valid_inputs())["build_origins"]
        self.infrastructure_images = github_build.validate_build_inputs(valid_inputs())["infrastructure_images"]
        self.production_hostnames = github_build.validate_build_inputs(valid_inputs())["production_hostnames"]

    def _records(self) -> dict[str, dict]:
        records = {}
        for index, component in enumerate(github_build.IMAGE_NAMES, start=1):
            records[component] = github_build.create_image_record(
                component=component,
                repository=self.repository,
                tag=(f"{self.repository}:cs-acceptance-{self.run_id}-12345678-1-{component}-{self.source_sha[:7]}"),
                digest=f"sha256:{str(index) * 64}",
                source_sha=self.source_sha,
                run_id=self.run_id,
                build_origins=self.build_origins,
                registry_manifest={
                    "config": {"size": 10},
                    "layers": [{"size": 100}, {"size": 25}],
                },
            )
        return records

    def test_records_same_sha_digests_acceptance_tags_and_compressed_sizes(self) -> None:
        manifest = github_build.create_manifest(
            records=self._records(),
            run_id=self.run_id,
            source_sha=self.source_sha,
            build_origins=self.build_origins,
            infrastructure_images=self.infrastructure_images,
            production_hostnames=self.production_hostnames,
        )
        self.assertEqual(self.source_sha, manifest["gatewayConfigSha"])
        self.assertEqual(4, len(manifest["images"]))
        self.assertEqual({135}, set(manifest["imageSizesBytes"].values()))
        self.assertTrue(all(tag.split(":", 1)[1].startswith("cs-acceptance-") for tag in manifest["tags"].values()))
        self.assertEqual(self.build_origins, manifest["buildOrigins"])

    def test_rejects_manifest_list_when_single_platform_digest_size_is_required(self) -> None:
        with self.assertRaisesRegex(ValueError, "singlePlatformRequired"):
            github_build.compressed_image_size({"manifests": []})

    def test_rejects_production_tag_or_mixed_source_sha(self) -> None:
        records = self._records()
        records["frontend"]["tag"] = f"{self.repository}:frontend-{self.source_sha}"
        with self.assertRaisesRegex(ValueError, "tags.frontend"):
            github_build.create_manifest(
                records=records,
                run_id=self.run_id,
                source_sha=self.source_sha,
                build_origins=self.build_origins,
                infrastructure_images=self.infrastructure_images,
                production_hostnames=self.production_hostnames,
            )
        records = self._records()
        records["cs"]["sourceSha"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "imageSources.cs"):
            github_build.create_manifest(
                records=records,
                run_id=self.run_id,
                source_sha=self.source_sha,
                build_origins=self.build_origins,
                infrastructure_images=self.infrastructure_images,
                production_hostnames=self.production_hostnames,
            )


class WorkflowSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = WORKFLOW_PATH.read_text(encoding="utf-8")
        cls.workflow = yaml.load(cls.text, Loader=yaml.BaseLoader)

    def test_opt_in_push_and_dispatch_cannot_start_production_deploy_listener(self) -> None:
        self.assertEqual("Build CS acceptance images", self.workflow["name"])
        self.assertEqual({"push", "workflow_dispatch"}, set(self.workflow["on"]))
        self.assertEqual(["cs-acceptance-build/**"], self.workflow["on"]["push"]["branches"])
        self.assertFalse(any(pattern == "main" for pattern in self.workflow["on"]["push"]["branches"]))
        production = yaml.load(
            (REPO_ROOT / ".github" / "workflows" / "publish-images.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        self.assertNotEqual(production["name"], self.workflow["name"])
        production_branches = production["on"]["push"]["branches"]
        self.assertIn("main", production_branches)
        for branch in ("cs-acceptance-build/cs-e2e-test-1234", "codex/customer-service-candidate"):
            self.assertFalse(any(fnmatch.fnmatchcase(branch, pattern) for pattern in production_branches))
        self.assertNotIn("workflow_run", self.workflow["on"])
        self.assertNotIn("deploy-production", self.text)
        self.assertNotIn("workflow_run", self.text)
        deploy_workflow = yaml.load(
            (REPO_ROOT / ".github" / "workflows" / "deploy-production.yml").read_text(encoding="utf-8"),
            Loader=yaml.BaseLoader,
        )
        self.assertEqual(
            [production["name"]],
            deploy_workflow["on"]["workflow_run"]["workflows"],
        )

    def test_push_filter_matches_only_explicit_acceptance_namespace(self) -> None:
        patterns = self.workflow["on"]["push"]["branches"]
        for branch in (
            "cs-acceptance-build/cs-e2e-test-1234",
            "cs-acceptance-build/cs-e2e-demo-20261207",
        ):
            self.assertTrue(any(fnmatch.fnmatchcase(branch, pattern) for pattern in patterns))
        for branch in ("main", "codex/customer-service-candidate", "fix/cs-acceptance-build-test"):
            self.assertFalse(any(fnmatch.fnmatchcase(branch, pattern) for pattern in patterns))
        validate_env = self.workflow["jobs"]["validate-inputs"]["steps"][1]["env"]
        self.assertNotIn("GITHUB_EVENT_NAME", validate_env)
        self.assertNotIn("GITHUB_REF", validate_env)
        self.assertIn('environment.get("GITHUB_EVENT_NAME", "")', BUILD_MODULE_PATH.read_text(encoding="utf-8"))
        self.assertIn('environment.get("GITHUB_REF", "")', BUILD_MODULE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(
            "${{ vars.CS_ACCEPTANCE_BUILD_CONFIG_JSON || '' }}",
            self.workflow["jobs"]["validate-inputs"]["steps"][1]["env"]["CS_ACCEPTANCE_BUILD_CONFIG_JSON"],
        )

    def test_all_test_inputs_are_required_and_validation_precedes_registry_login(self) -> None:
        inputs = self.workflow["on"]["workflow_dispatch"]["inputs"]
        for name in (
            "run_id",
            "customer_origin",
            "admin_origin",
            "agent_origin",
            "gateway_ws_origin",
            "apisix_image",
            "postgres_image",
            "redis_image",
            "pgbouncer_image",
        ):
            self.assertEqual("true", inputs[name]["required"])
            self.assertNotIn("default", inputs[name])
        self.assertEqual("validate-inputs", self.workflow["jobs"]["build-images"]["needs"])
        self.assertEqual({"contents": "read"}, self.workflow["permissions"])
        self.assertEqual(
            {"contents": "read", "packages": "write"},
            self.workflow["jobs"]["build-images"]["permissions"],
        )
        self.assertNotIn("environment", self.workflow["jobs"]["build-images"])
        validate_run = self.workflow["jobs"]["validate-inputs"]["steps"][1]["run"]
        self.assertIn("github_build.py validate", validate_run)
        for job in self.workflow["jobs"].values():
            for step in job["steps"]:
                if step.get("uses") == "actions/checkout@v4":
                    self.assertEqual("${{ github.sha }}", step["with"]["ref"])

    def test_matrix_reuses_existing_dockerfiles_and_separates_cache_writes(self) -> None:
        matrix = self.workflow["jobs"]["build-images"]["strategy"]["matrix"]["target"]
        targets = {item["name"]: item for item in matrix}
        self.assertEqual({"backend", "frontend", "admin", "cs"}, set(targets))
        for name, target in targets.items():
            self.assertTrue((REPO_ROOT / target["file"]).is_file(), name)
        build = self.workflow["jobs"]["build-images"]["steps"]
        build_action = next(step for step in build if step.get("id") == "image")
        self.assertEqual("true", build_action["with"]["push"])
        self.assertIn("cs-acceptance-", build_action["with"]["cache-to"])
        self.assertIn("matrix.target.scope", build_action["with"]["cache-from"])
        self.assertIn("${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}", self.text)
        self.assertIn("cs-acceptance-", self.text)
        self.assertNotIn("${{ matrix.target.name }}-${{ github.sha }}", self.text)

    def test_no_stored_secrets_ssh_or_deployment_environment(self) -> None:
        lower = self.text.lower()
        self.assertNotIn("secrets.", lower)
        self.assertNotIn("ssh", lower)
        self.assertNotIn("environment:", lower)
        self.assertIn("github.token", lower)
        manifest_steps = self.workflow["jobs"]["publish-manifest-artifact"]["steps"]
        self.assertTrue(any(step.get("uses", "").startswith("actions/upload-artifact@") for step in manifest_steps))


if __name__ == "__main__":
    unittest.main()
