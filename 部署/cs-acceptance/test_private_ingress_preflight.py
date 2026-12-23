"""客服私网入口检查器的合成配置离线回归。"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = Path(__file__).parent
SPEC = importlib.util.spec_from_file_location(
    "cs_private_ingress_preflight", PACKAGE_DIR / "private_ingress_preflight.py"
)
assert SPEC and SPEC.loader
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


class PrivateIngressPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profile = json.loads((PACKAGE_DIR / "profile.example.json").read_text(encoding="utf-8"))
        self.ingress = json.loads((PACKAGE_DIR / "windows-ingress.example.json").read_text(encoding="utf-8"))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.outside = Path(self.temp.name)

    def statuses(self, report: dict) -> dict[str, str]:
        return {item["name"]: item["status"] for item in report["checks"]}

    def test_sample_config_is_loopback_only_and_missing_evidence_fails_closed(self) -> None:
        report = preflight.build_report(self.profile, self.ingress, REPO_ROOT)

        self.assertEqual("BLOCKED", report["overall"])
        self.assertEqual(
            {
                "profile_v2": "PASS",
                "loopback_ssh_forward_plan": "PASS",
                "tls_certificate_chain": "BLOCKED",
                "wss_live_probe": "BLOCKED",
            },
            self.statuses(report),
        )

    def test_rejects_non_loopback_bind_and_remote_forward_targets(self) -> None:
        ingress = copy.deepcopy(self.ingress)
        ingress["listener"]["bindAddress"] = "0.0.0.0"
        ingress["forwards"][0]["remoteAddress"] = "100.64.0.10"

        errors = preflight._validate_forward_plan(self.profile, ingress)

        self.assertIn("listener.loopbackOnly", errors)
        self.assertIn("forwards.customer.remoteAddress", errors)

    def test_rejects_wrong_host_service_port_duplicate_and_extra_forward(self) -> None:
        ingress = copy.deepcopy(self.ingress)
        ingress["forwards"][0]["service"] = "frontend-cs"
        ingress["forwards"][1]["hostname"] = "customer.cs-e2e.example.invalid"
        ingress["forwards"][2]["remotePort"] = 8090
        ingress["forwards"].append(copy.deepcopy(ingress["forwards"][0]))

        errors = preflight._validate_forward_plan(self.profile, ingress)

        self.assertIn("forwards.exactlyFour", errors)

        ingress["forwards"].pop()
        errors = preflight._validate_forward_plan(self.profile, ingress)
        self.assertIn("forwards.customer.service", errors)
        self.assertIn("forwards.admin.hostname", errors)
        self.assertIn("forwards.agent.remotePort", errors)

    def test_rejects_profile_host_matching_production_or_non_v2_profile(self) -> None:
        profile = copy.deepcopy(self.profile)
        profile["domains"]["agentOrigin"] = "https://agent.anyanyan.me"
        profile["schemaVersion"] = 1

        report = preflight.build_report(profile, self.ingress, REPO_ROOT)

        self.assertEqual("FAIL", report["overall"])
        self.assertEqual("FAIL", self.statuses(report)["profile_v2"])
        self.assertEqual("FAIL", self.statuses(report)["loopback_ssh_forward_plan"])

    def test_certificate_and_trust_bundle_absence_never_runs_openssl(self) -> None:
        with patch.object(preflight, "shutil") as shutil_mock:
            report = preflight.build_report(self.profile, self.ingress, REPO_ROOT)

        shutil_mock.which.assert_not_called()
        self.assertEqual("BLOCKED", self.statuses(report)["tls_certificate_chain"])

    def test_tls_verification_checks_exact_san_and_each_hostname_offline(self) -> None:
        leaf = self.outside / "leaf.pem"
        roots = self.outside / "trust.pem"
        leaf.write_text("synthetic leaf placeholder", encoding="utf-8")
        roots.write_text("synthetic trust placeholder", encoding="utf-8")
        tls = {
            "certificateFile": str(leaf),
            "intermediatesFile": None,
            "trustBundleFile": str(roots),
        }
        san_result = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="""X509v3 Subject Alternative Name:
    DNS:customer.cs-e2e.example.invalid, DNS:admin.cs-e2e.example.invalid,
    DNS:agent.cs-e2e.example.invalid, DNS:api.cs-e2e.example.invalid
""",
            stderr="",
        )
        verify_result = subprocess.CompletedProcess(args=[], returncode=0, stdout="OK", stderr="")

        with (
            patch.object(preflight.shutil, "which", return_value="openssl"),
            patch.object(preflight, "_run_openssl", side_effect=[san_result, *([verify_result] * 4)]) as run,
        ):
            status, reason = preflight._verify_tls_bundle(tls, preflight._profile_hosts(self.profile)[0], REPO_ROOT)

        self.assertEqual("PASS", status)
        self.assertEqual("tls.certificateChainAndFourHostnamesVerifiedOffline", reason)
        host_checks = [call.args[1][call.args[1].index("-verify_hostname") + 1] for call in run.call_args_list[1:]]
        self.assertEqual(
            [
                "admin.cs-e2e.example.invalid",
                "agent.cs-e2e.example.invalid",
                "api.cs-e2e.example.invalid",
                "customer.cs-e2e.example.invalid",
            ],
            host_checks,
        )

    def test_tls_rejects_wildcard_and_extra_san(self) -> None:
        leaf = self.outside / "leaf.pem"
        roots = self.outside / "trust.pem"
        leaf.write_text("synthetic", encoding="utf-8")
        roots.write_text("synthetic", encoding="utf-8")
        tls = {"certificateFile": str(leaf), "intermediatesFile": None, "trustBundleFile": str(roots)}
        expected_sans = (
            "DNS:customer.cs-e2e.example.invalid, DNS:admin.cs-e2e.example.invalid, "
            "DNS:agent.cs-e2e.example.invalid, DNS:api.cs-e2e.example.invalid"
        )
        for san_list in ("DNS:*.example.invalid", f"{expected_sans}, DNS:production.example.com"):
            san_result = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=f"X509v3 Subject Alternative Name:\n {san_list}",
                stderr="",
            )
            with (
                patch.object(preflight.shutil, "which", return_value="openssl"),
                patch.object(preflight, "_run_openssl", return_value=san_result),
            ):
                status, reason = preflight._verify_tls_bundle(tls, preflight._profile_hosts(self.profile)[0], REPO_ROOT)
            self.assertEqual("FAIL", status)
            self.assertEqual("tls.subjectAltNameMismatch", reason)

    def test_tls_chain_failure_is_not_reported_as_pass(self) -> None:
        leaf = self.outside / "leaf.pem"
        roots = self.outside / "trust.pem"
        leaf.write_text("synthetic", encoding="utf-8")
        roots.write_text("synthetic", encoding="utf-8")
        tls = {"certificateFile": str(leaf), "intermediatesFile": None, "trustBundleFile": str(roots)}
        san_result = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="""X509v3 Subject Alternative Name:
    DNS:customer.cs-e2e.example.invalid, DNS:admin.cs-e2e.example.invalid,
    DNS:agent.cs-e2e.example.invalid, DNS:api.cs-e2e.example.invalid
""",
            stderr="",
        )
        chain_failure = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="hidden")

        with (
            patch.object(preflight.shutil, "which", return_value="openssl"),
            patch.object(preflight, "_run_openssl", side_effect=[san_result, chain_failure]),
        ):
            status, reason = preflight._verify_tls_bundle(tls, preflight._profile_hosts(self.profile)[0], REPO_ROOT)

        self.assertEqual("FAIL", status)
        self.assertEqual("tls.chainOrHostnameVerificationFailed", reason)

    def test_wss_schema_is_never_promoted_to_a_live_pass(self) -> None:
        wss = {
            "path": "/ws/cs/agent",
            "evidence": {
                "schemaVersion": 1,
                "hostname": "api.cs-e2e.example.invalid",
                "path": "/ws/cs/agent",
                "httpStatus": 101,
                "tlsHostnameVerified": True,
                "trustChainVerified": True,
                "authenticatedVia": "normal-agent-login",
                "secretMaterialStored": False,
                "observedAtUtc": "2026-12-07T00:00:00Z",
            },
        }

        status, reason = preflight._validate_wss_evidence(wss, "api.cs-e2e.example.invalid")

        self.assertEqual("RECORDED_UNVERIFIED", status)
        self.assertEqual("wss.evidenceShapeOnlyLiveProbeRequired", reason)

    def test_wss_rejects_bad_status_wrong_host_and_secret_fields(self) -> None:
        wss = {
            "path": "/ws/cs/agent",
            "evidence": {
                "schemaVersion": 1,
                "hostname": "api.cs-e2e.example.invalid",
                "path": "/ws/cs/agent",
                "httpStatus": 200,
                "tlsHostnameVerified": True,
                "trustChainVerified": True,
                "authenticatedVia": "normal-agent-login",
                "secretMaterialStored": False,
                "observedAtUtc": "2026-12-07T00:00:00Z",
                "ticket": "must-not-be-accepted",
            },
        }

        status, reason = preflight._validate_wss_evidence(wss, "api.cs-e2e.example.invalid")

        self.assertEqual("FAIL", status)
        self.assertEqual("wss.evidenceFields", reason)


if __name__ == "__main__":
    unittest.main()
