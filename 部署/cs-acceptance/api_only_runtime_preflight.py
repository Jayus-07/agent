"""客服 API-only 服务器只读预检；只读 Docker 元数据和迁移台账。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import api_only_preflight as preflight

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SERVICES = {"app", "cs-dispatcher", "db-migrate"}
BACKEND_SERVICES |= {"maintenance-worker", "beat"}
EXPECTED_SERVICES = (
    preflight.API_SERVICES
    | preflight.WORKER_SERVICES
    | preflight.DATA_SERVICES
    | {"db-migrate"}
)
INSPECT_TEMPLATE = "\n".join(
    (
        "{{.Id}}",
        "{{.Image}}",
        "{{.State.Status}}",
        "{{.State.ExitCode}}",
        "{{.Config.Image}}",
        '{{index .Config.Labels "com.docker.compose.project"}}',
        '{{index .Config.Labels "com.docker.compose.service"}}',
        '{{index .Config.Labels "org.opencontainers.image.revision"}}',
        "{{json .NetworkSettings.Ports}}",
        "{{json .NetworkSettings.Networks}}",
        "{{json .Mounts}}",
    )
)


def validate_release_manifest(manifest: Any, profile: dict[str, Any]) -> list[str]:
    """核对正式镜像发布工作流产出的四镜像 digest 清单。"""
    root = manifest if isinstance(manifest, dict) else {}
    release = profile.get("release")
    release = release if isinstance(release, dict) else {}
    errors = []
    if set(root) != {"commit", "created", "images"}:
        errors.append("manifest.keys")
    commit = root.get("commit")
    if (
        not isinstance(commit, str)
        or preflight.SHA_RE.fullmatch(commit) is None
        or commit != release.get("sourceSha")
    ):
        errors.append("manifest.commit")
    created = root.get("created")
    if not isinstance(created, str) or not created.strip():
        errors.append("manifest.created")
    images = root.get("images")
    if not isinstance(images, dict) or set(images) != {
        "backend",
        "frontend",
        "admin",
        "cs",
    }:
        errors.append("manifest.images")
        images = {}
    refs: dict[str, str] = {}
    for name in ("backend", "frontend", "admin", "cs"):
        value = images.get(name)
        if (
            not isinstance(value, str)
            or preflight.GHCR_IMAGE_RE.fullmatch(value) is None
        ):
            errors.append(f"manifest.images.{name}")
        else:
            digest = value.rsplit("@sha256:", 1)[-1]
            if set(digest) == {"0"}:
                errors.append(f"manifest.images.{name}.digest")
            refs[name] = value
    bases = {value.rsplit("@sha256:", 1)[0] for value in refs.values()}
    if len(refs) == 4 and len(bases) != 1:
        errors.append("manifest.images.repository")
    backend = release.get("backendImage")
    if refs.get("backend") != backend:
        errors.append("manifest.images.backend")
    return sorted(set(errors))


def _expected_images(profile: dict[str, Any]) -> dict[str, str]:
    release = profile["release"]
    infrastructure = profile["infrastructureImages"]
    return {
        "apisix": release["gatewayBaseImage"],
        "app": release["backendImage"],
        "cs-dispatcher": release["backendImage"],
        "maintenance-worker": release["backendImage"],
        "beat": release["backendImage"],
        "db-migrate": release["backendImage"],
        "postgres": infrastructure["postgres"],
        "redis": infrastructure["redis"],
        "auth-redis": infrastructure["redis"],
        "redis-broker": infrastructure["redis"],
        "pgbouncer": infrastructure["pgbouncer"],
    }


def validate_inventory(
    profile: dict[str, Any],
    containers: list[dict[str, Any]],
    networks: dict[str, dict[str, Any]],
    volume_projects: dict[str, str],
    repo_digests: dict[str, list[str]],
    repo_root: Path,
) -> list[str]:
    """校验从 Docker inspect 读出的非敏感运行元数据。"""
    errors: list[str] = []
    project = profile["projectName"]
    run_id = profile["runId"]
    release = profile["release"]
    expected_images = _expected_images(profile)
    by_service: dict[str, list[dict[str, Any]]] = {}
    all_ids = {item.get("id") for item in containers}

    for item in containers:
        if item.get("project") != project:
            errors.append("container.project")
        service = item.get("service")
        if not isinstance(service, str):
            errors.append("container.service")
            continue
        by_service.setdefault(service, []).append(item)

    if set(by_service) != EXPECTED_SERVICES:
        errors.append("container.serviceSet")
    if any(len(items) != 1 for items in by_service.values()):
        errors.append("container.serviceCount")

    network_names: set[str] = set()
    eval_run_sources: dict[str, str] = {}
    gateway_bind_sources = {
        "/usr/local/apisix/conf/apisix.yaml": release.get("gatewayConfigFile"),
        "/usr/local/apisix/conf/config.yaml": _repo_path(
            repo_root, "apisix/config.yaml"
        ),
        "/usr/local/apisix/custom_plugins/apisix/plugins": _repo_path(
            repo_root, "apisix/plugins"
        ),
    }
    for service, items in by_service.items():
        if service not in expected_images:
            errors.append("container.unexpectedService")
            continue
        if len(items) != 1:
            continue
        item = items[0]
        expected_image = expected_images[service]
        if item.get("configImage") != expected_image:
            errors.append(f"container.image.{service}")
        if expected_image not in repo_digests.get(item.get("imageId"), []):
            errors.append(f"container.imageDigest.{service}")
        expected_state = "exited" if service == "db-migrate" else "running"
        if item.get("state") != expected_state:
            errors.append(f"container.state.{service}")
        if service == "db-migrate" and item.get("exitCode") != 0:
            errors.append("container.migrationExitCode")
        if service in BACKEND_SERVICES and item.get("revision") != release.get(
            "sourceSha"
        ):
            errors.append(f"container.revision.{service}")

        attached = item.get("networks")
        if not isinstance(attached, dict) or not attached:
            errors.append(f"container.networks.{service}")
        else:
            names = set(attached)
            network_names.update(names)
            if any(not name.startswith(f"{project}_") for name in names):
                errors.append(f"container.externalNetwork.{service}")

        ports = item.get("ports")
        if not isinstance(ports, dict):
            errors.append(f"container.ports.{service}")
        elif service == "apisix":
            published = {
                key: value
                for key, value in ports.items()
                if value not in (None, [])
            }
            expected_port = str(profile["endpoint"]["remotePort"])
            if published != {
                "9080/tcp": [{"HostIp": "127.0.0.1", "HostPort": expected_port}]
            }:
                errors.append("container.publicPort")
        elif any(value not in (None, []) for value in ports.values()):
            errors.append(f"container.publicPort.{service}")

        mounts = item.get("mounts")
        if not isinstance(mounts, list):
            errors.append(f"container.mounts.{service}")
            continue
        eval_mount_found = False
        gateway_bind_destinations: list[str] = []
        for mount in mounts:
            if not isinstance(mount, dict):
                errors.append(f"container.mountEntry.{service}")
                continue
            kind = mount.get("Type")
            name = mount.get("Name") or ""
            if kind == "volume":
                if (
                    not name.startswith(f"{project}_")
                    or volume_projects.get(name) != project
                ):
                    errors.append(f"container.sharedVolume.{service}")
            elif kind == "bind":
                source = mount.get("Source")
                destination = mount.get("Destination")
                read_only = mount.get("RW") is False
                if service in {"app", "maintenance-worker"} and destination == (
                    "/app/data/eval_runs"
                ):
                    parts = {part.lower() for part in PurePosixPath(str(source)).parts}
                    if (
                        not isinstance(source, str)
                        or not PurePosixPath(source).is_absolute()
                        or run_id.lower() not in parts
                        or read_only
                    ):
                        errors.append("container.sharedEvalRuns")
                    else:
                        eval_mount_found = True
                        eval_run_sources[service] = str(source)
                elif service == "apisix":
                    expected_source = (
                        gateway_bind_sources.get(destination)
                        if isinstance(destination, str)
                        else None
                    )
                    if (
                        expected_source is None
                        or _path_key(source) != _path_key(expected_source)
                        or not read_only
                    ):
                        errors.append("container.unexpectedBind.apisix")
                    else:
                        gateway_bind_destinations.append(destination)
                else:
                    errors.append(f"container.unexpectedBind.{service}")
            else:
                errors.append(f"container.mountType.{service}")
        if service in {"app", "maintenance-worker"} and not eval_mount_found:
            errors.append("container.evalRunsMount")
        if service == "apisix":
            if set(gateway_bind_destinations) != set(gateway_bind_sources):
                errors.append("container.gatewayConfigMount")
            if len(gateway_bind_destinations) != len(gateway_bind_sources):
                errors.append("container.gatewayConfigMountCount")

    if (
        set(eval_run_sources) != {"app", "maintenance-worker"}
        or len(set(eval_run_sources.values())) != 1
    ):
        errors.append("container.evalRunsIsolation")

    if not network_names:
        errors.append("network.missing")
    for name in network_names:
        network = networks.get(name)
        if not isinstance(network, dict):
            errors.append("network.uninspected")
            continue
        if network.get("project") != project or network.get("internal") is not True:
            errors.append("network.notPrivate")
        attached_ids = set((network.get("containers") or {}).keys())
        if not attached_ids or not attached_ids.issubset(all_ids):
            errors.append("network.sharedContainer")

    return sorted(set(errors))


def _path_key(value: Any) -> str:
    """统一 Windows 测试路径与 Linux 容器 inspect 路径的分隔符。"""
    if not isinstance(value, str):
        return ""
    return value.replace("\\", "/").rstrip("/").casefold()


def _repo_path(repo_root: Path, relative: str) -> str:
    root = str(repo_root).replace("\\", "/").rstrip("/")
    return f"{root}/{relative}"


def validate_service_targets(value: Any) -> list[str]:
    """只核对连接目标；采集器不打印或回传任何口令、令牌或 URL 原文。"""
    if not isinstance(value, dict) or set(value) != {"postgres", "redis"}:
        return ["serviceTargets.keys"]
    expected_postgres = {
        "host": "postgres",
        "port": 5432,
        "memoryDatabase": "agent_memory",
        "businessDatabase": "agent_business",
    }
    if value.get("postgres") != expected_postgres:
        return ["serviceTargets.postgres"]
    redis = value.get("redis")
    expected_redis = {
        "cache": {"host": "redis", "port": 6379, "database": "0"},
        "auth": {"host": "auth-redis", "port": 6379, "database": "0"},
        "broker": {"host": "redis-broker", "port": 6379, "database": "1"},
        "result": {"host": "redis-broker", "port": 6379, "database": "2"},
    }
    if redis != expected_redis:
        return ["serviceTargets.redis"]
    return []


def validate_database_health(value: Any, source_sha: str) -> list[str]:
    """要求运行进程版本、迁移水位和两库关键 schema 均明确通过。"""
    if not isinstance(value, dict) or set(value) != {"build", "migrations", "schema"}:
        return ["databaseHealth.keys"]
    build = value.get("build")
    if not isinstance(build, dict):
        return ["databaseHealth.build"]
    commit = build.get("commit")
    if (
        not isinstance(commit, str)
        or len(commit) < 7
        or not source_sha.startswith(commit)
        or build.get("dirty") is not False
    ):
        return ["databaseHealth.buildRevision"]
    migrations = value.get("migrations")
    if (
        not isinstance(migrations, dict)
        or migrations.get("status") != "ok"
        or not migrations.get("packaged_max")
        or migrations.get("packaged_max") != migrations.get("applied_max")
    ):
        return ["databaseHealth.migrations"]
    schema = value.get("schema")
    databases = schema.get("databases") if isinstance(schema, dict) else None
    if (
        not isinstance(schema, dict)
        or schema.get("status") != "ok"
        or not isinstance(databases, dict)
        or set(databases) != {"agent_memory", "agent_business"}
        or any(
            not isinstance(item, dict) or item.get("status") != "ok"
            for item in databases.values()
        )
    ):
        return ["databaseHealth.schema"]
    return []


def _docker(args: list[str], *, timeout: int = 20) -> str:
    """执行 Docker 只读查询；失败时不回显命令输出，避免泄漏环境信息。"""
    try:
        result = subprocess.run(
            ["docker", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("docker-read-only-command-failed") from None
    if result.returncode != 0:
        raise RuntimeError("docker-read-only-command-failed")
    return result.stdout.strip()


def _inspect_container(container_id: str) -> dict[str, Any]:
    lines = _docker(
        ["inspect", "--format", INSPECT_TEMPLATE, container_id]
    ).splitlines()
    if len(lines) != 11:
        raise RuntimeError("container-inspect-invalid")
    try:
        return {
            "id": lines[0],
            "imageId": lines[1],
            "state": lines[2],
            "exitCode": int(lines[3]),
            "configImage": lines[4],
            "project": lines[5],
            "service": lines[6],
            "revision": lines[7],
            "ports": json.loads(lines[8]),
            "networks": json.loads(lines[9]),
            "mounts": json.loads(lines[10]),
        }
    except (ValueError, json.JSONDecodeError):
        raise RuntimeError("container-inspect-invalid") from None


def collect_inventory(profile: dict[str, Any]) -> tuple[
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, str],
    dict[str, list[str]],
]:
    project = profile["projectName"]
    ids = _docker(
        [
            "ps",
            "--all",
            "--quiet",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={project}",
        ]
    ).splitlines()
    if not ids:
        raise RuntimeError("project-containers-not-found")
    containers = [_inspect_container(container_id) for container_id in ids]
    names = sorted(
        {
            name
            for item in containers
            for name in (item.get("networks") or {})
        }
    )
    networks: dict[str, dict[str, Any]] = {}
    for name in names:
        fields = _docker(
            [
                "network",
                "inspect",
                "--format",
                '{{.Name}}\n{{index .Labels "com.docker.compose.project"}}\n'
                "{{.Internal}}\n{{json .Containers}}",
                name,
            ]
        ).splitlines()
        if len(fields) != 4:
            raise RuntimeError("network-inspect-invalid")
        try:
            networks[name] = {
                "project": fields[1],
                "internal": fields[2].lower() == "true",
                "containers": json.loads(fields[3]),
            }
        except json.JSONDecodeError:
            raise RuntimeError("network-inspect-invalid") from None

    volume_names = sorted(
        {
            mount.get("Name")
            for item in containers
            for mount in item.get("mounts", [])
            if isinstance(mount, dict)
            and mount.get("Type") == "volume"
            and isinstance(mount.get("Name"), str)
        }
    )
    volume_projects: dict[str, str] = {}
    for name in volume_names:
        fields = _docker(
            [
                "volume",
                "inspect",
                "--format",
                '{{.Name}}\n{{index .Labels "com.docker.compose.project"}}',
                name,
            ]
        ).splitlines()
        if len(fields) != 2:
            raise RuntimeError("volume-inspect-invalid")
        volume_projects[name] = fields[1]

    image_ids = sorted({item["imageId"] for item in containers})
    repo_digests: dict[str, list[str]] = {}
    for image_id in image_ids:
        raw = _docker(
            ["image", "inspect", "--format", "{{json .RepoDigests}}", image_id]
        )
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            raise RuntimeError("image-inspect-invalid") from None
        repo_digests[image_id] = value if isinstance(value, list) else []
    return containers, networks, volume_projects, repo_digests


def check_clean_release_checkout(repo_root: Path, source_sha: str) -> list[str]:
    errors = []
    try:
        head = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        status = subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "status",
                "--porcelain",
                "--untracked-files=all",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ["checkout.unavailable"]
    if head != source_sha:
        errors.append("checkout.revision")
    if status:
        errors.append("checkout.dirty")
    return errors


def run_migration_ledger_check(app_container_id: str) -> None:
    """在已核实的 app 容器内运行仓库只读迁移台账核对。"""
    command = [
        "exec",
        "--env",
        "PG_AUTHORITY_HOST=postgres",
        "--env",
        "PG_AUTHORITY_PORT=5432",
        app_container_id,
        "python",
        "backend/scripts/verify_migration_state.py",
    ]
    try:
        result = subprocess.run(
            ["docker", *command],
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise RuntimeError("migration-ledger-check-failed") from None
    if result.returncode != 0:
        raise RuntimeError("migration-ledger-check-failed")


def read_service_targets(app_container_id: str) -> dict[str, Any]:
    """从 app 进程读取脱敏后的数据库/Redis 主机、端口和库号。"""
    code = (
        "import json, os; from urllib.parse import urlsplit; "
        "keys={'cache':'REDIS_URL','auth':'AUTH_REDIS_URL',"
        "'broker':'CELERY_BROKER_URL','result':'CELERY_RESULT_BACKEND'}; "
        "redis={}; "
        "[(lambda p,k: redis.__setitem__(k, {'host':p.hostname,'port':p.port,"
        "'database':p.path.lstrip('/')}))(urlsplit(os.getenv(v,'')),k) "
        "for k,v in keys.items()]; "
        "postgres={'host':os.getenv('PGHOST',''),"
        "'port':int(os.getenv('PGPORT','0') or 0),"
        "'memoryDatabase':os.getenv('MEMORY_PGDATABASE','agent_memory'),"
        "'businessDatabase':os.getenv('BUSINESS_PGDATABASE','agent_business')}; "
        "print(json.dumps({'postgres':postgres,'redis':redis}, sort_keys=True))"
    )
    raw = _docker(["exec", app_container_id, "python", "-c", code])
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("service-target-inspection-invalid") from None
    if validate_service_targets(value):
        raise RuntimeError("service-targets-not-isolated")
    return value


def read_database_health(app_container_id: str, source_sha: str) -> None:
    """调用容器内 /health，只提取脱敏的版本、水位与 schema 状态。"""
    code = (
        "import json, urllib.request; "
        "url='http://127.0.0.1:8000/health'; "
        "d=json.load(urllib.request.urlopen(url,timeout=5)); "
        "s=d.get('schema_consistency') or {}; "
        "dbs=s.get('databases') or {}; "
        "safe={'build':d.get('build') or {},'migrations':d.get('migrations') or {},"
        "'schema':{'status':s.get('status'), 'databases':{"
        "k:{'status':(v or {}).get('status')} for k,v in dbs.items()}}}; "
        "print(json.dumps(safe, sort_keys=True))"
    )
    raw = _docker(["exec", app_container_id, "python", "-c", code])
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("database-health-inspection-invalid") from None
    if validate_database_health(value, source_sha):
        raise RuntimeError("database-health-not-current")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="客服 API-only 服务器只读预检；不创建或修改容器"
    )
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--image-manifest", required=True, type=Path)
    parser.add_argument("--repo", type=Path, default=REPO_ROOT)
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        manifest = json.loads(args.image_manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("BLOCKED: profile or GitHub image manifest unreadable")
        return 2
    if not isinstance(profile, dict):
        print("BLOCKED: profile invalid")
        return 2
    errors = preflight.validate_profile(profile, args.repo.resolve())
    errors.extend(preflight.validate_api_only_compose(args.repo.resolve()))
    errors.extend(validate_release_manifest(manifest, profile))
    release = profile.get("release")
    release = release if isinstance(release, dict) else {}
    errors.extend(
        check_clean_release_checkout(
            args.repo.resolve(), release.get("sourceSha", "")
        )
    )
    if errors:
        print("BLOCKED: release/profile/checkout mismatch")
        for error in sorted(set(errors)):
            print(f"- {error}")
        return 2
    try:
        containers, networks, volumes, repo_digests = collect_inventory(profile)
    except RuntimeError as exc:
        print(f"BLOCKED: {exc}")
        return 2
    errors = validate_inventory(
        profile,
        containers,
        networks,
        volumes,
        repo_digests,
        args.repo.resolve(),
    )
    if errors:
        print("BLOCKED: runtime project is not a same-version isolated API-only stack")
        for error in errors:
            print(f"- {error}")
        return 2
    app_container = next(
        item["id"] for item in containers if item["service"] == "app"
    )
    try:
        read_service_targets(app_container)
    except RuntimeError as exc:
        print(f"BLOCKED: {exc}")
        return 2
    try:
        run_migration_ledger_check(app_container)
    except RuntimeError as exc:
        print(f"BLOCKED: {exc}")
        return 2
    try:
        read_database_health(app_container, profile["release"]["sourceSha"])
    except RuntimeError as exc:
        print(f"BLOCKED: {exc}")
        return 2
    print(
        "PASS: GitHub digest manifest, clean source, Docker isolation "
        "and migration ledger"
    )
    print("NOTE: 只验证运行栈与只读迁移台账；尚未运行三角色 API 或 Trace 对账。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
