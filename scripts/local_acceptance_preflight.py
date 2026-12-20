"""Read-only Docker snapshot gate for local Agent Platform acceptance."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from typing import Any

if __package__:
    from .select_compose_release_services import COMPAT_SERVICE, DOMAIN_SERVICES
else:  # python scripts/local_acceptance_preflight.py
    from select_compose_release_services import COMPAT_SERVICE, DOMAIN_SERVICES

DEFAULT_SERVICES = ("app", "frontend", "frontend-admin")
SHA = re.compile(r"[a-fA-F0-9]{7,64}")
CONTAINER_ID = re.compile(r"[a-f0-9]{64}")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
COMPOSE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}")
DOCKER_CONTEXT = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
LOCAL_ENDPOINT = re.compile(r"(?:unix:///[^\r\n]+|npipe:////\./pipe/[a-zA-Z0-9_.-]+)")
ACTIVE_STATES = {"running", "restarting", "paused", "removing"}
STATES = ACTIVE_STATES | {"created", "exited", "dead"}
HEALTH_STATES = {"healthy", "starting", "unhealthy", "no-healthcheck"}
CONTEXT_FORMAT = '{{(index .Endpoints "docker").Host}}'
CONTAINER_FORMAT = (
    '{"state":{{json .State.Status}},'
    '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}"no-healthcheck"{{end}},'
    '"image_id":{{json .Image}},'
    '"revision":{{json (index .Config.Labels "org.opencontainers.image.revision")}},'
    '"dirty":{{json (index .Config.Labels "com.agent-platform.git-dirty")}}}'
)
IMAGE_FORMAT = (
    '{"image_id":{{json .Id}},'
    '"revision":{{json (index .Config.Labels "org.opencontainers.image.revision")}},'
    '"dirty":{{json (index .Config.Labels "com.agent-platform.git-dirty")}}}'
)

Run = Callable[[Sequence[str]], str]


class PreflightError(Exception):
    """Sanitised error: never forward docker's raw output to the workspace log."""


def docker(args: Sequence[str]) -> str:
    try:
        result = subprocess.run(
            ["docker", *args],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
        )
    except (OSError, subprocess.SubprocessError):
        raise PreflightError("DOCKER_UNAVAILABLE") from None
    return result.stdout.strip()


def local_docker(run: Run) -> Run:
    override = os.environ.get("DOCKER_HOST", "")
    if override and not LOCAL_ENDPOINT.fullmatch(override):
        raise PreflightError("NONLOCAL_DOCKER_HOST")
    name = run(["context", "show"])
    if not DOCKER_CONTEXT.fullmatch(name):
        raise PreflightError("UNKNOWN_DOCKER_CONTEXT")
    endpoint = run(["context", "inspect", "--format", CONTEXT_FORMAT, name])
    if not LOCAL_ENDPOINT.fullmatch(endpoint):
        raise PreflightError("NONLOCAL_OR_UNKNOWN_DOCKER_ENDPOINT")
    return lambda args: run(["--context", name, *args])


def inspection(run: Run, args: Sequence[str]) -> dict[str, Any]:
    try:
        row = json.loads(run(args))
    except (json.JSONDecodeError, PreflightError):
        raise PreflightError("INSPECTION_UNAVAILABLE") from None
    if not isinstance(row, dict):
        raise PreflightError("INSPECTION_UNAVAILABLE")
    return row


def revision(value: Any) -> str | None:
    return value.lower() if isinstance(value, str) and SHA.fullmatch(value) else None


def compatible_revision(left: str, right: str) -> bool:
    return left.startswith(right) or right.startswith(left)


def service_report(run: Run, project: str, service: str, expected: str) -> dict[str, Any]:
    report: dict[str, Any] = {
        "service": service,
        "expected_revision": expected,
        "observed_revision": None,
        "revision_source": None,
        "state": "unknown",
        "health": "unknown",
        "revision_status": "UNKNOWN",
        "container_image_id": None,
        "rollback_image_id": None,
        "issues": [],
    }
    issues = report["issues"]
    try:
        ids = run([
            "container", "ls", "--all", "--quiet", "--no-trunc",
            "--filter", f"label=com.docker.compose.project={project}",
            "--filter", f"label=com.docker.compose.service={service}",
        ]).splitlines()
        ids = list(dict.fromkeys(ids))
        if any(not CONTAINER_ID.fullmatch(cid) for cid in ids):
            raise PreflightError("INSPECTION_UNAVAILABLE")
        active = []
        for cid in ids:
            row = inspection(run, ["container", "inspect", "--format", CONTAINER_FORMAT, cid])
            state = row.get("state")
            if not isinstance(state, str) or state not in STATES:
                raise PreflightError("INSPECTION_UNAVAILABLE")
            if state in ACTIVE_STATES:
                active.append(row)
        if len(active) != 1:
            issues.append("MISSING_ACTIVE_CONTAINER" if not active else "AMBIGUOUS_ACTIVE_CONTAINERS")
            return report

        container = active[0]
        report["state"] = container["state"]
        health = container.get("health")
        report["health"] = health if isinstance(health, str) and health in HEALTH_STATES else "unknown"
        if report["state"] != "running" or report["health"] != "healthy":
            issues.append("NOT_HEALTHY")

        image_id = container.get("image_id")
        if not isinstance(image_id, str) or not IMAGE_ID.fullmatch(image_id):
            raise PreflightError("UNKNOWN_IMAGE_ID")
        report["container_image_id"] = image_id
        try:
            image = inspection(run, ["image", "inspect", "--format", IMAGE_FORMAT, image_id])
            if image.get("image_id") != image_id:
                raise PreflightError("UNKNOWN_IMAGE_ID")
            report["rollback_image_id"] = image_id
        except PreflightError:
            image = {}
            issues.append("ROLLBACK_IMAGE_UNAVAILABLE")

        image_revision = revision(image.get("revision"))
        container_revision = revision(container.get("revision"))
        if image_revision:
            report["revision_source"] = "image-label"
        elif container_revision:
            report["revision_source"] = "container-label-only"
        observed = image_revision or container_revision
        report["observed_revision"] = observed
        if observed is not None and not compatible_revision(observed, expected):
            report["revision_status"] = "MISMATCH"
            issues.append("REVISION_MISMATCH")
        elif image_revision is None:
            issues.append("UNKNOWN_REVISION")
        else:
            report["revision_status"] = "MATCH"
        if image_revision and container_revision and not compatible_revision(image_revision, container_revision):
            issues.append("CONFLICTING_REVISION_LABELS")
        if image.get("dirty") == "true" or container.get("dirty") == "true":
            issues.append("DIRTY_IMAGE")
    except PreflightError as exc:
        issues.append(str(exc))
    return report


def build_expectations(parser: argparse.ArgumentParser, args: argparse.Namespace) -> dict[str, str]:
    selected = list(DEFAULT_SERVICES)
    if args.mcp == "compat":
        selected.append(COMPAT_SERVICE)
    elif args.mcp == "domains":
        selected.extend(DOMAIN_SERVICES)
    base = revision(args.revision)
    if args.revision is not None and base is None:
        parser.error("--revision 需要 7–64 位十六进制 Git revision")
    overrides: dict[str, str] = {}
    for raw in args.expect:
        service, _, raw_revision = raw.partition("=")
        commit = revision(raw_revision)
        if not COMPOSE_NAME.fullmatch(service) or commit is None:
            parser.error("--expect 格式为 service=revision（7–64 位十六进制）")
        if service in overrides:
            parser.error("服务不能重复设置 --expect")
        if service in (COMPAT_SERVICE, *DOMAIN_SERVICES) and service not in selected:
            parser.error("MCP 版本必须通过 --mcp 选择对应拓扑")
        overrides[service] = commit

    expected: dict[str, str] = {}
    for service in dict.fromkeys([*selected, *overrides]):
        commit = overrides.get(service, base)
        if commit is None:
            parser.error("必须提供 --revision 或明确指定全部选定服务的 --expect")
        expected[service] = commit
    return expected


def main(argv: Sequence[str] | None = None, run: Run = docker) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="agent", help="本机 Docker Compose 项目名")
    parser.add_argument("--revision", help="选定服务的默认 Git revision")
    parser.add_argument("--expect", action="append", default=[], metavar="SERVICE=REVISION")
    parser.add_argument("--mcp", choices=("none", "compat", "domains"), default="none")
    args = parser.parse_args(argv)
    if not COMPOSE_NAME.fullmatch(args.project):
        parser.error("非法 Compose 项目名")
    expected = build_expectations(parser, args)
    try:
        checked = local_docker(run)
    except PreflightError as exc:
        print(json.dumps({"project": args.project, "status": "BLOCKED", "issue": str(exc)}))
        return 1
    rows = [service_report(checked, args.project, service, commit) for service, commit in expected.items()]
    passed = all(not row["issues"] for row in rows)
    print(json.dumps({"project": args.project, "status": "PASS" if passed else "BLOCKED", "services": rows}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
