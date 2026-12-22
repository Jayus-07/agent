"""Tests use projected Docker metadata, not a daemon or application data."""

import json

import pytest

from scripts.local_acceptance_preflight import (
    CONTAINER_FORMAT,
    CONTEXT_FORMAT,
    IMAGE_FORMAT,
    PreflightError,
    main,
)

BASE = "8b8903dcc5952ab503a72231f31bb87ccc707802"
MCP = "1aa3693"
AP = "a" * 64
FE = "b" * 64
AD = "c" * 64
CS = "d" * 64


class DockerFixture:
    def __init__(self):
        self.calls = []
        self.endpoint = "npipe:////./pipe/dockerDesktopLinuxEngine"
        self.ids = {"app": [AP], "frontend": [FE], "frontend-admin": [AD], "mcp-service": [CS]}
        self.containers = {
            cid: {"state": "running", "health": "healthy", "image_id": f"sha256:{cid}"}
            for cid in (AP, FE, AD, CS)
        }
        self.images = {
            f"sha256:{cid}": {"image_id": f"sha256:{cid}", "revision": BASE, "dirty": "false"}
            for cid in self.containers
        }

    def __call__(self, args):
        self.calls.append(args)
        if args == ["context", "show"]:
            return "desktop-linux"
        if args == ["context", "inspect", "--format", CONTEXT_FORMAT, "desktop-linux"]:
            return self.endpoint
        assert args[:2] == ["--context", "desktop-linux"]
        op, action = args[2:4]
        if (op, action) == ("container", "ls"):
            assert "label=com.docker.compose.project=agent" in args
            service = args[-1].rsplit("=", 1)[1]
            return "\n".join(self.ids.get(service, []))
        if (op, action) == ("container", "inspect"):
            assert args[4:6] == ["--format", CONTAINER_FORMAT]
            return json.dumps(self.containers[args[-1]])
        if (op, action) == ("image", "inspect"):
            assert args[4:6] == ["--format", IMAGE_FORMAT]
            return json.dumps(self.images[args[-1]])
        assert False, f"unexpected command: {args}"


@pytest.fixture(autouse=True)
def local_environment(monkeypatch):
    monkeypatch.delenv("DOCKER_HOST", raising=False)


def test_pass_and_explicit_mcp_revision_returns_local_rollback_ids(capsys):
    fake = DockerFixture()
    fake.images[f"sha256:{CS}"]["revision"] = MCP
    code = main(["--revision", BASE, "--mcp", "compat", "--expect", f"mcp-service={MCP}"], run=fake)
    result = json.loads(capsys.readouterr().out)
    assert code == 0 and result["status"] == "PASS"
    rows = {row["service"]: row for row in result["services"]}
    assert rows["app"]["rollback_image_id"] == f"sha256:{AP}"
    assert rows["mcp-service"]["observed_revision"] == MCP
    assert all(".Config.Env" not in " ".join(call) for call in fake.calls)


def test_current_image_identity_mismatch_and_missing_label_fail_closed(capsys):
    fake = DockerFixture()
    fake.images[f"sha256:{AP}"]["revision"] = "c7d6729"
    fake.images[f"sha256:{FE}"]["revision"] = "sensitive-malformed-revision"
    assert main(["--revision", BASE], run=fake) == 1
    output = capsys.readouterr().out
    assert "sensitive-malformed-revision" not in output
    result = json.loads(output)
    assert result["status"] == "BLOCKED"
    rows = {row["service"]: row for row in result["services"]}
    assert rows["app"]["revision_status"] == "MISMATCH"
    assert rows["frontend"]["revision_status"] == "UNKNOWN"
    assert rows["frontend"]["rollback_image_id"] == f"sha256:{FE}"


def test_no_health_dirty_and_ambiguous_live_containers_fail(capsys):
    fake = DockerFixture()
    fake.containers[AP]["health"] = "no-healthcheck"
    fake.images[f"sha256:{FE}"]["dirty"] = "true"
    fake.ids["frontend-admin"].append(CS)
    assert main(["--revision", BASE], run=fake) == 1
    rows = json.loads(capsys.readouterr().out)["services"]
    assert [row["issues"] for row in rows] == [
        ["NOT_HEALTHY"], ["DIRTY_IMAGE"], ["AMBIGUOUS_ACTIVE_CONTAINERS"],
    ]


def test_exited_previous_container_does_not_hide_active_one(capsys):
    fake = DockerFixture()
    fake.ids["app"].append(CS)
    fake.containers[CS]["state"] = "exited"
    assert main(["--revision", BASE[:7]], run=fake) == 0
    assert json.loads(capsys.readouterr().out)["services"][0]["observed_revision"] == BASE


@pytest.mark.parametrize("endpoint", ["ssh://qa.example", "tcp://192.0.2.2:2375", ""])
def test_nonlocal_context_blocks_before_daemon_reads(endpoint, capsys):
    fake = DockerFixture()
    fake.endpoint = endpoint
    assert main(["--revision", BASE], run=fake) == 1
    assert json.loads(capsys.readouterr().out)["issue"] == "NONLOCAL_OR_UNKNOWN_DOCKER_ENDPOINT"
    assert len(fake.calls) == 2


def test_nonlocal_docker_host_blocks_before_even_context_listing(monkeypatch, capsys):
    fake = DockerFixture()
    monkeypatch.setenv("DOCKER_HOST", "tcp://192.0.2.10:2375")
    assert main(["--revision", BASE], run=fake) == 1
    assert json.loads(capsys.readouterr().out)["issue"] == "NONLOCAL_DOCKER_HOST"
    assert not fake.calls


def test_docker_inspect_error_never_copied_verbatim(capsys):
    fake = DockerFixture()

    def run(args):
        if args[:4] == ["--context", "desktop-linux", "image", "inspect"]:
            raise PreflightError("sensitive-daemon-diagnostic")
        return fake(args)

    assert main(["--revision", BASE], run=run) == 1
    out = capsys.readouterr().out
    assert "sensitive-daemon-diagnostic" not in out
    assert "ROLLBACK_IMAGE_UNAVAILABLE" in out


def test_running_container_label_cannot_substitute_for_reusable_local_image(capsys):
    fake = DockerFixture()
    fake.containers[AP]["revision"] = "c7d6729"
    fake.containers[FE]["revision"] = BASE

    def run(args):
        if args[:4] == ["--context", "desktop-linux", "image", "inspect"] and args[-1] in {
            f"sha256:{AP}", f"sha256:{FE}",
        }:
            raise PreflightError("DOCKER_UNAVAILABLE")
        return fake(args)

    assert main(["--revision", BASE], run=run) == 1
    rows = json.loads(capsys.readouterr().out)["services"]
    assert rows[0]["revision_status"] == "MISMATCH"
    assert rows[0]["revision_source"] == "container-label-only"
    assert rows[0]["container_image_id"] == f"sha256:{AP}"
    assert rows[0]["rollback_image_id"] is None
    assert rows[1]["revision_status"] == "UNKNOWN"
    assert rows[1]["issues"] == ["ROLLBACK_IMAGE_UNAVAILABLE", "UNKNOWN_REVISION"]


def test_container_label_conflicting_with_image_is_not_a_pass(capsys):
    fake = DockerFixture()
    fake.containers[AP]["revision"] = "c7d6729"
    assert main(["--revision", BASE], run=fake) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["services"][0]["issues"] == ["CONFLICTING_REVISION_LABELS"]
