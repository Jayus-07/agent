from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = Path("D:/tmp")
TASK_LABEL = "codex.task"
TASK_VALUE = "travel-p6-postgres-tests"
INSTANCE_LABEL = "codex.instance"
ROLE_LABEL = "codex.role"
_INSTANCE_RE = re.compile(r"^[0-9a-f]{12}$")
_IMAGE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_MIGRATIONS = (
    "084_travel_v2_schema.sql",
    "085_drop_legacy_travel_planning.sql",
    "086_travel_v2_arrangements.sql",
    "094_travel_v2_ai_edit_requests.sql",
    "095_travel_v2_ai_edit_pending_resolution.sql",
    "162_travel_v2_ai_edit_pending_confirmation.sql",
)


@dataclass(frozen=True)
class IsolationPlan:
    """本次验收所有临时 Docker 资源的唯一身份。"""

    instance_id: str
    postgres_image_id: str
    runner_image_id: str
    postgres_password: str
    port: int

    def __post_init__(self) -> None:
        validate_plan(self)

    @property
    def database_name(self) -> str:
        return f"travel_v2_test_{self.instance_id}"

    @property
    def postgres_name(self) -> str:
        return f"travel-p6-pg-{self.instance_id}"

    @property
    def runner_name(self) -> str:
        return f"travel-p6-runner-{self.instance_id}"

    @property
    def preflight_name(self) -> str:
        return f"travel-p6-preflight-{self.instance_id}"

    @property
    def network_name(self) -> str:
        return f"travel-p6-net-{self.instance_id}"

    @property
    def volume_name(self) -> str:
        return f"travel-p6-data-{self.instance_id}"


def validate_plan(plan: IsolationPlan) -> None:
    """拒绝非随机实例、非本地镜像标识和不合适的临时端口。"""
    if not _INSTANCE_RE.fullmatch(plan.instance_id):
        raise ValueError("instance ID must be twelve lowercase hex characters")
    if not _IMAGE_ID_RE.fullmatch(plan.postgres_image_id):
        raise ValueError("PostgreSQL image must be pinned to a local image ID")
    if not _IMAGE_ID_RE.fullmatch(plan.runner_image_id):
        raise ValueError("runner image must be pinned to a local image ID")
    if not 20000 <= plan.port <= 60000:
        raise ValueError("runner port must be a generated high loopback port")
    if len(plan.postgres_password) < 32:
        raise ValueError("temporary PostgreSQL credential is too short")


def _labels(instance_id: str, role: str) -> list[str]:
    return [
        "--label",
        f"{TASK_LABEL}={TASK_VALUE}",
        "--label",
        f"{INSTANCE_LABEL}={instance_id}",
        "--label",
        f"{ROLE_LABEL}={role}",
    ]


def build_network_create_args(plan: IsolationPlan) -> list[str]:
    """建立无外部路由且只属于当前实例的 bridge。"""
    return [
        "network",
        "create",
        "--driver",
        "bridge",
        "--internal",
        "--label",
        f"{TASK_LABEL}={TASK_VALUE}",
        "--label",
        f"{INSTANCE_LABEL}={plan.instance_id}",
        plan.network_name,
    ]


def build_volume_create_args(plan: IsolationPlan) -> list[str]:
    """建立 PostgreSQL 专属临时卷。"""
    return [
        "volume",
        "create",
        "--label",
        f"{TASK_LABEL}={TASK_VALUE}",
        "--label",
        f"{INSTANCE_LABEL}={plan.instance_id}",
        plan.volume_name,
    ]


def build_postgres_create_args(plan: IsolationPlan) -> list[str]:
    """PostgreSQL 只监听共享命名空间内的 loopback，不发布宿主端口。"""
    args = [
        "create",
        "--name",
        plan.postgres_name,
        "--network",
        plan.network_name,
        *_labels(plan.instance_id, "postgres"),
        "--memory=384m",
        "--cpus=1",
        "--pids-limit=96",
        "--env",
        f"POSTGRES_DB={plan.database_name}",
        "--env",
        f"POSTGRES_USER={plan.database_name}",
        "--env",
        f"POSTGRES_PASSWORD={plan.postgres_password}",
        "--env",
        f"PGPORT={plan.port}",
        "--mount",
        f"type=volume,source={plan.volume_name},target=/var/lib/postgresql/data",
        plan.postgres_image_id,
        "postgres",
        "-c",
        "listen_addresses=127.0.0.1",
        "-c",
        f"port={plan.port}",
    ]
    _assert_no_publish_flags(args)
    return args


def build_runner_create_args(plan: IsolationPlan) -> list[str]:
    """运行器共享 PostgreSQL 网络命名空间，不加入其他网络或挂载卷。"""
    db_name = plan.database_name
    args = [
        "create",
        "--name",
        plan.runner_name,
        "--network",
        f"container:{plan.postgres_name}",
        *_labels(plan.instance_id, "runner"),
        "--memory=768m",
        "--cpus=1",
        "--pids-limit=128",
        "--env",
        "TRAVEL_V2_TEST_POSTGRES=1",
        "--env",
        "TRAVEL_V2_TEST_POSTGRES_RUNNER=1",
        "--env",
        f"TRAVEL_V2_TEST_INSTANCE={plan.instance_id}",
        "--env",
        f"TRAVEL_V2_TEST_DB_NAME={db_name}",
        "--env",
        f"TRAVEL_V2_TEST_DB_USER={db_name}",
        "--env",
        f"TRAVEL_V2_TEST_PORT={plan.port}",
        "--env",
        "PGHOST=127.0.0.1",
        "--env",
        f"PGPORT={plan.port}",
        "--env",
        f"PGUSER={db_name}",
        "--env",
        f"PGPASSWORD={plan.postgres_password}",
        "--env",
        f"MEMORY_PGDATABASE={db_name}",
        "--workdir",
        "/opt",
        "--entrypoint",
        "python",
        plan.runner_image_id,
        "-c",
        _runner_bootstrap_code(plan),
    ]
    _assert_no_publish_flags(args)
    if "--mount" in args or "--volume" in args or "-v" in args:
        raise ValueError("runner must not receive a mount or volume")
    return args


def build_preflight_create_args(plan: IsolationPlan) -> list[str]:
    """依赖预检容器断网运行，不挂载主机目录或 Docker 卷。"""
    return [
        "create",
        "--name",
        plan.preflight_name,
        "--network=none",
        *_labels(plan.instance_id, "dependency-preflight"),
        "--memory=512m",
        "--cpus=1",
        "--pids-limit=128",
        "--env",
        "TRAVEL_V2_TEST_POSTGRES=0",
        "--workdir",
        "/opt",
        "--entrypoint",
        "python",
        plan.runner_image_id,
        "-c",
        _collect_bootstrap_code(plan),
    ]


def _source_root(plan: IsolationPlan) -> str:
    return f"/tmp/travel-p6-source-{plan.instance_id}"


def _bundle_path(plan: IsolationPlan) -> str:
    return f"/tmp/travel-p6-source-{plan.instance_id}.zip"


def _python_bootstrap(plan: IsolationPlan, body: str) -> str:
    source_root = repr(_source_root(plan))
    bundle_path = repr(_bundle_path(plan))
    return (
        "import os,sys,zipfile; "
        f"zipfile.ZipFile({bundle_path}).extractall({source_root}); "
        f"os.chdir({source_root}); sys.path.insert(0,{source_root}); "
        "os.environ['PYTHON_DOTENV_DISABLED']='1'; "
        f"{body}"
    )


def _collect_bootstrap_code(plan: IsolationPlan) -> str:
    source_root = _source_root(plan)
    test_path = f"{source_root}/backend/tests/travel_v2/test_trip_ai_edit_postgres.py"
    confcut = f"{source_root}/backend/tests/travel_v2"
    test_names = (
        "test_ordinary_ai_edit_draft_is_durable_without_writing_formal_revision",
        "test_pending_confirmation_concurrent_confirm_commits_one_revision",
        "test_pending_confirmation_confirm_cancel_race_has_one_winner",
        "test_pending_confirmation_transaction_rolls_back_trip_revision_and_ledgers",
    )
    node_ids = repr([f"{test_path}::{name}" for name in test_names])
    body = (
        "import pytest; "
        f"raise SystemExit(pytest.main(['--collect-only','-q','-p',"
        f"'no:cacheprovider','--confcutdir={confcut}',*{node_ids}]))"
    )
    return _python_bootstrap(plan, body)


def _runner_bootstrap_code(plan: IsolationPlan) -> str:
    body = (
        "from backend.tests.travel_v2.postgres_test_runner import main; "
        "raise SystemExit(main())"
    )
    return _python_bootstrap(plan, body)


def _assert_no_publish_flags(args: list[str]) -> None:
    forbidden = {"-p", "-P", "--publish", "--publish-all", "--expose"}
    if any(arg in forbidden or arg.startswith("--publish=") for arg in args):
        raise ValueError("isolated PostgreSQL plan must not publish ports")


def _label_map(item: dict[str, Any]) -> dict[str, str]:
    return item.get("Config", {}).get("Labels") or item.get("Labels") or {}


def _assert_labels(item: dict[str, Any], instance_id: str, role: str) -> None:
    labels = _label_map(item)
    expected = {
        TASK_LABEL: TASK_VALUE,
        INSTANCE_LABEL: instance_id,
        ROLE_LABEL: role,
    }
    if any(labels.get(key) != value for key, value in expected.items()):
        raise RuntimeError("Docker resource labels do not match this task instance")


def _has_published_ports(item: dict[str, Any]) -> bool:
    bindings = item.get("HostConfig", {}).get("PortBindings") or {}
    for entries in bindings.values():
        for entry in entries or []:
            if entry.get("HostPort") or entry.get("HostIp"):
                return True
    ports = item.get("NetworkSettings", {}).get("Ports") or {}
    for entries in ports.values():
        for entry in entries or []:
            if entry.get("HostPort") or entry.get("HostIp"):
                return True
    return False


def validate_container_inspect(
    item: dict[str, Any],
    plan: IsolationPlan,
    *,
    role: str,
    postgres_id: str | None = None,
) -> None:
    """检查实际 Docker 对象，没有发布端口或意外网络/卷时才可继续。"""
    _assert_labels(item, plan.instance_id, role)
    if _has_published_ports(item):
        raise RuntimeError("container unexpectedly has a published port")

    host_config = item.get("HostConfig", {})
    mounts = item.get("Mounts") or []
    if role == "postgres":
        if host_config.get("NetworkMode") != plan.network_name:
            raise RuntimeError("PostgreSQL is not on this instance's internal network")
        if len(mounts) != 1:
            raise RuntimeError("PostgreSQL must have exactly one isolated data volume")
        mount = mounts[0]
        if (
            mount.get("Type") != "volume"
            or mount.get("Name") != plan.volume_name
            or mount.get("Destination") != "/var/lib/postgresql/data"
        ):
            raise RuntimeError("PostgreSQL has an unexpected mount")
    elif role == "runner":
        mode = host_config.get("NetworkMode", "")
        allowed_modes = {
            f"container:{plan.postgres_name}",
            f"container:{postgres_id}" if postgres_id else "",
        }
        if mode not in allowed_modes:
            raise RuntimeError("runner does not share only the PostgreSQL network namespace")
        if mounts:
            raise RuntimeError("runner must not use shared mounts or volumes")
    elif role == "dependency-preflight":
        if host_config.get("NetworkMode") != "none":
            raise RuntimeError("dependency preflight container must be network-isolated")
        if mounts:
            raise RuntimeError("dependency preflight container must not use mounts")


def validate_network_inspect(
    item: dict[str, Any], plan: IsolationPlan, postgres_id: str | None = None,
) -> None:
    """检查网络是当前实例的 internal bridge，且只连接本次 PostgreSQL。"""
    if item.get("Name") != plan.network_name or item.get("Internal") is not True:
        raise RuntimeError("network is not the expected internal bridge")
    labels = item.get("Labels") or {}
    if (
        labels.get(TASK_LABEL) != TASK_VALUE
        or labels.get(INSTANCE_LABEL) != plan.instance_id
    ):
        raise RuntimeError("network labels do not match this task instance")
    attached = set((item.get("Containers") or {}).keys())
    expected = {postgres_id} if postgres_id else set()
    if attached != expected:
        raise RuntimeError("internal network has an unexpected container")


def validate_volume_inspect(item: dict[str, Any], plan: IsolationPlan) -> None:
    """检查数据库卷有唯一实例标签。"""
    labels = item.get("Labels") or {}
    if item.get("Name") != plan.volume_name:
        raise RuntimeError("database volume name does not match this instance")
    if (
        labels.get(TASK_LABEL) != TASK_VALUE
        or labels.get(INSTANCE_LABEL) != plan.instance_id
    ):
        raise RuntimeError("database volume labels do not match this instance")


def _docker(args: list[str], *, timeout: int = 60, check: bool = True) -> str:
    result = subprocess.run(
        ["docker", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if check and result.returncode:
        raise RuntimeError(f"docker {args[0]} failed (exit {result.returncode}): {output}")
    return output


def _inspect(kind: str, name: str) -> dict[str, Any] | None:
    result = subprocess.run(
        ["docker", kind, "inspect", name],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode:
        missing_message = result.stderr.casefold()
        if "no such" in missing_message or "not found" in missing_message:
            return None
        raise RuntimeError(f"docker {kind} inspect failed: {result.stderr.strip()}")
    parsed = json.loads(result.stdout)
    return parsed[0]


def _image_info(reference: str) -> dict[str, Any]:
    output = _docker(["image", "inspect", reference])
    image = json.loads(output)[0]
    image_id = image.get("Id", "")
    if not _IMAGE_ID_RE.fullmatch(image_id):
        raise RuntimeError("local image has no immutable image ID")
    if image.get("Os") != "linux" or image.get("Architecture") != "amd64":
        raise RuntimeError("cached test images must be Linux amd64")
    return image


def _assert_safe_runner_image(image: dict[str, Any]) -> None:
    if image.get("Config", {}).get("Volumes"):
        raise RuntimeError("runner image declares an unexpected volume")
    sensitive_name = re.compile(
        r"(^PG[A-Z0-9_]*$|.*_PGDATABASE$|^DATABASE(?:_|$)|"
        r"^DB_(?:HOST|PORT|NAME|USER|PASSWORD|URL)$|"
        r"(^|_)(PASSWORD|TOKEN|SECRET|API_KEY|DATABASE_URL|PGHOST|PGUSER|PGPASSWORD)(_|$))",
        re.IGNORECASE,
    )
    for item in image.get("Config", {}).get("Env") or []:
        key = item.partition("=")[0]
        if sensitive_name.search(key):
            raise RuntimeError("runner image declares a credential-related environment variable")


def _ensure_absent(kind: str, name: str) -> None:
    found = _inspect(kind, name)
    if found is not None:
        raise RuntimeError("random task resource name already exists; refusing to reuse it")


def _stage_sources(plan: IsolationPlan) -> Path:
    """把当前 worktree 的非忽略后端源码复制到 D:\\tmp，排除凭据文件。"""
    result = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "--", "backend"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    relative_files = set(result.stdout.splitlines())
    relative_files.add("pytest.ini")
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    stage = TEMP_ROOT / f"travel-p6-runner-{plan.instance_id}"
    stage.mkdir(parents=True, exist_ok=False)
    try:
        total_bytes = 0
        for relative in sorted(relative_files):
            source = ROOT / relative
            if not source.is_file() or source.is_symlink():
                continue
            rel_path = Path(relative)
            if (
                "__pycache__" in rel_path.parts
                or rel_path.suffix == ".pyc"
                or rel_path.name.lower().startswith(".env")
            ):
                continue
            resolved = source.resolve()
            if not resolved.is_relative_to(ROOT.resolve()):
                raise RuntimeError("test source path escaped the task worktree")
            total_bytes += source.stat().st_size
            if total_bytes > 500_000_000:
                raise RuntimeError("test source staging exceeds the 500 MB safety limit")
            target = stage / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)

        migration_dir = stage / "migrations"
        migration_dir.mkdir()
        for name in _MIGRATIONS:
            source = ROOT / "backend" / "sql" / "migrations" / name
            if not source.is_file():
                raise RuntimeError(f"required migration is missing: {name}")
            shutil.copy2(source, migration_dir / name)
        bundle = stage / "runner-source.zip"
        with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for source in sorted((stage / "backend").rglob("*")):
                if source.is_file():
                    archive.write(source, source.relative_to(stage).as_posix())
            archive.write(stage / "pytest.ini", "pytest.ini")
        shutil.rmtree(stage / "backend")
        (stage / "pytest.ini").unlink()
        return stage
    except Exception:
        _remove_stage(stage)
        raise


def _copy_stage(container: str, stage: Path, plan: IsolationPlan) -> None:
    _docker(
        [
            "cp",
            str(stage / "runner-source.zip"),
            f"{container}:{_bundle_path(plan)}",
        ]
    )


def _remove_stage(stage: Path) -> None:
    if not stage.exists():
        return
    temp_root = TEMP_ROOT.resolve()
    resolved = stage.resolve()
    if resolved.parent != temp_root or not resolved.name.startswith("travel-p6-runner-"):
        raise RuntimeError("refusing to remove staging outside this task's D:/tmp folder")
    shutil.rmtree(resolved)


def _assert_volume_consumers(volume_name: str, expected_ids: set[str]) -> None:
    output = _docker(
        ["ps", "-a", "--filter", f"volume={volume_name}", "--format", "{{.ID}}"]
    )
    actual = {line.strip() for line in output.splitlines() if line.strip()}
    if actual != expected_ids:
        raise RuntimeError("temporary volume has an unexpected container consumer")


def _wait_for_postgres(plan: IsolationPlan) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        result = subprocess.run(
            [
                "docker",
                "exec",
                plan.postgres_name,
                "pg_isready",
                "-h",
                "127.0.0.1",
                "-p",
                str(plan.port),
                "-U",
                plan.database_name,
                "-d",
                plan.database_name,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0:
            return
        state = _inspect("container", plan.postgres_name)
        if state is None or state.get("State", {}).get("Status") != "running":
            logs = _docker(["logs", plan.postgres_name], check=False, timeout=15)
            raise RuntimeError(f"temporary PostgreSQL exited during startup: {logs}")
        time.sleep(1)
    raise RuntimeError("temporary PostgreSQL did not become ready within 60 seconds")


def _verify_confirmation_migration(plan: IsolationPlan) -> None:
    """确认候选迁移确实扩展了临时库的草案状态约束。"""
    output = _docker(
        [
            "exec",
            plan.postgres_name,
            "psql",
            "-X",
            "-A",
            "-t",
            "-U",
            plan.database_name,
            "-d",
            plan.database_name,
            "-c",
            (
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid='travel_v2.ai_edit_requests'::regclass "
                "AND conname='chk_travel_v2_ai_edit_request_status'"
            ),
        ],
        timeout=15,
    )
    if "pending_confirmation" not in output:
        raise RuntimeError("candidate migration 160 is not present in the isolated database")
    print("migration_160=PASS pending_confirmation constraint present")


def _prepare_preflight_container(
    plan: IsolationPlan,
    stage: Path,
    image_id: str,
    created: set[str],
) -> str:
    _ensure_absent("container", plan.preflight_name)
    args = build_preflight_create_args(
        IsolationPlan(
            plan.instance_id,
            plan.postgres_image_id,
            image_id,
            plan.postgres_password,
            plan.port,
        )
    )
    preflight_id = _docker(args)
    created.add(plan.preflight_name)
    inspected = _inspect("container", plan.preflight_name)
    if inspected is None:
        raise RuntimeError("dependency preflight container was not created")
    validate_container_inspect(inspected, plan, role="dependency-preflight")
    _copy_stage(plan.preflight_name, stage, plan)
    return preflight_id


def _check_dependencies(
    plan: IsolationPlan,
    stage: Path,
    image_id: str,
    created: set[str],
) -> None:
    try:
        _prepare_preflight_container(plan, stage, image_id, created)
        _docker(["start", "--attach", plan.preflight_name], timeout=120)
        output = _docker(["logs", plan.preflight_name], timeout=15)
        expected = (
            "test_ordinary_ai_edit_draft_is_durable_without_writing_formal_revision",
            "test_pending_confirmation_concurrent_confirm_commits_one_revision",
            "test_pending_confirmation_confirm_cancel_race_has_one_winner",
            "test_pending_confirmation_transaction_rolls_back_trip_revision_and_ledgers",
        )
        if not all(name in output for name in expected):
            raise RuntimeError("isolated runner did not collect all four database cases")
        print("dependency_preflight=PASS; four PostgreSQL cases collected offline")
    finally:
        if plan.preflight_name in created:
            _safe_cleanup_container(
                plan.preflight_name,
                plan,
                "dependency-preflight",
            )
            created.remove(plan.preflight_name)


def _safe_cleanup_container(name: str, plan: IsolationPlan, role: str) -> None:
    item = _inspect("container", name)
    if item is None:
        return
    _assert_labels(item, plan.instance_id, role)
    _docker(["rm", "--force", name], timeout=30)


def _cleanup(plan: IsolationPlan, created: set[str], stage: Path | None) -> None:
    errors: list[str] = []
    for name, role in (
        (plan.runner_name, "runner"),
        (plan.preflight_name, "dependency-preflight"),
        (plan.postgres_name, "postgres"),
    ):
        if name in created:
            try:
                _safe_cleanup_container(name, plan, role)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"container {name}: {exc}")

    if plan.volume_name in created:
        try:
            volume = _inspect("volume", plan.volume_name)
            if volume is not None:
                validate_volume_inspect(volume, plan)
                if _docker(
                    ["ps", "-a", "--filter", f"volume={plan.volume_name}", "--format", "{{.ID}}"]
                ):
                    raise RuntimeError("volume still has a container consumer")
                _docker(["volume", "rm", plan.volume_name])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"volume {plan.volume_name}: {exc}")

    if plan.network_name in created:
        try:
            network = _inspect("network", plan.network_name)
            if network is not None:
                validate_network_inspect(network, plan)
                _docker(["network", "rm", plan.network_name])
        except Exception as exc:  # noqa: BLE001
            errors.append(f"network {plan.network_name}: {exc}")

    if stage is not None and stage.exists():
        try:
            _remove_stage(stage)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"staging folder: {exc}")

    if errors:
        raise RuntimeError("cleanup incomplete: " + "; ".join(errors))


def _create_and_verify(plan: IsolationPlan, created: set[str]) -> tuple[str, str]:
    _docker(build_network_create_args(plan))
    created.add(plan.network_name)
    network = _inspect("network", plan.network_name)
    if network is None:
        raise RuntimeError("isolated network was not created")
    validate_network_inspect(network, plan)

    _docker(build_volume_create_args(plan))
    created.add(plan.volume_name)
    volume = _inspect("volume", plan.volume_name)
    if volume is None:
        raise RuntimeError("isolated volume was not created")
    validate_volume_inspect(volume, plan)

    postgres_id = _docker(build_postgres_create_args(plan))
    created.add(plan.postgres_name)
    postgres = _inspect("container", plan.postgres_name)
    if postgres is None:
        raise RuntimeError("temporary PostgreSQL container was not created")
    validate_container_inspect(postgres, plan, role="postgres")
    current_network = _inspect("network", plan.network_name)
    if current_network is None:
        raise RuntimeError("isolated network disappeared after container creation")
    validate_network_inspect(current_network, plan, postgres.get("Id", postgres_id))
    validate_volume_inspect(volume, plan)
    _assert_volume_consumers(plan.volume_name, {postgres_id[:12]})
    return postgres_id, postgres.get("Id", postgres_id)


def _verify_running_postgres(plan: IsolationPlan, postgres_id: str) -> None:
    postgres = _inspect("container", plan.postgres_name)
    network = _inspect("network", plan.network_name)
    volume = _inspect("volume", plan.volume_name)
    if postgres is None or network is None or volume is None:
        raise RuntimeError("temporary PostgreSQL isolation resources disappeared")
    validate_container_inspect(postgres, plan, role="postgres")
    validate_network_inspect(network, plan, postgres_id)
    validate_volume_inspect(volume, plan)
    _assert_volume_consumers(plan.volume_name, {postgres_id[:12]})
    published = _docker(["port", plan.postgres_name], check=False)
    if published:
        raise RuntimeError("temporary PostgreSQL unexpectedly has a published port")


def _verify_runner(plan: IsolationPlan, postgres_id: str) -> None:
    runner = _inspect("container", plan.runner_name)
    network = _inspect("network", plan.network_name)
    if runner is None or network is None:
        raise RuntimeError("temporary runner or network disappeared")
    validate_container_inspect(
        runner,
        plan,
        role="runner",
        postgres_id=postgres_id,
    )
    validate_network_inspect(network, plan, postgres_id)
    env = {
        item.partition("=")[0]: item.partition("=")[2]
        for item in runner.get("Config", {}).get("Env") or []
    }
    required = {
        "TRAVEL_V2_TEST_POSTGRES": "1",
        "TRAVEL_V2_TEST_POSTGRES_RUNNER": "1",
        "TRAVEL_V2_TEST_INSTANCE": plan.instance_id,
        "TRAVEL_V2_TEST_DB_NAME": plan.database_name,
        "TRAVEL_V2_TEST_DB_USER": plan.database_name,
        "TRAVEL_V2_TEST_PORT": str(plan.port),
        "PGHOST": "127.0.0.1",
        "PGPORT": str(plan.port),
        "PGUSER": plan.database_name,
        "PGPASSWORD": plan.postgres_password,
        "MEMORY_PGDATABASE": plan.database_name,
    }
    if any(env.get(key) != value for key, value in required.items()):
        raise RuntimeError("runner environment does not match the isolated instance")


def execute(plan: IsolationPlan, postgres_image: dict[str, Any], runner_image: dict[str, Any]) -> int:
    if os.getenv("TRAVEL_V2_RUN_ISOLATED_POSTGRES") != "1":
        raise RuntimeError("explicit TRAVEL_V2_RUN_ISOLATED_POSTGRES=1 is required")
    _assert_safe_runner_image(runner_image)

    created: set[str] = set()
    stage: Path | None = None
    result_code = 1
    try:
        stage = _stage_sources(plan)
        _check_dependencies(plan, stage, runner_image["Id"], created)

        _, postgres_id = _create_and_verify(plan, created)
        for name in _MIGRATIONS:
            _docker(
                [
                    "cp",
                    str(stage / "migrations" / name),
                    f"{plan.postgres_name}:/docker-entrypoint-initdb.d/{name}",
                ]
            )
        _docker(["start", plan.postgres_name], timeout=30)
        _wait_for_postgres(plan)
        _verify_running_postgres(plan, postgres_id)

        # 先用 psql 验证实际服务端监听端口与本次随机实例一致。
        actual_port = _docker(
            [
                "exec", plan.postgres_name, "psql", "-X", "-A", "-t",
                "-U", plan.database_name, "-d", plan.database_name,
                "-c", "SHOW port",
            ],
            timeout=15,
        )
        if actual_port.strip() != str(plan.port):
            raise RuntimeError("PostgreSQL is not listening on this instance's random port")
        listen_addresses = _docker(
            [
                "exec", plan.postgres_name, "psql", "-X", "-A", "-t",
                "-U", plan.database_name, "-d", plan.database_name,
                "-c", "SHOW listen_addresses",
            ],
            timeout=15,
        )
        if listen_addresses.strip() != "127.0.0.1":
            raise RuntimeError("PostgreSQL is not restricted to the shared namespace loopback")
        _verify_confirmation_migration(plan)

        runner_id = _docker(build_runner_create_args(plan))
        created.add(plan.runner_name)
        runner = _inspect("container", plan.runner_name)
        if runner is None:
            raise RuntimeError("temporary test runner was not created")
        _copy_stage(plan.runner_name, stage, plan)
        validate_container_inspect(
            runner,
            plan,
            role="runner",
            postgres_id=postgres_id,
        )
        _verify_runner(plan, postgres_id)
        _assert_volume_consumers(plan.volume_name, {postgres_id[:12]})
        print(f"runner=ready id={runner_id[:12]} network=container:{postgres_id[:12]} published_ports=none")

        result = subprocess.run(
            ["docker", "start", "--attach", plan.runner_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.stdout:
            print(result.stdout.rstrip())
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        result_code = result.returncode
        if result_code == 0:
            print("postgres_cases=4 passed")
        else:
            print(f"postgres_cases=FAILED exit={result_code}")
    finally:
        _cleanup(plan, created, stage)
        print("cleanup=verified task-owned containers, volume, network, and staging removed")
    return result_code


def _resolve_plan(instance_id: str, postgres_ref: str, runner_ref: str) -> tuple[IsolationPlan, dict[str, Any], dict[str, Any]]:
    if not _INSTANCE_RE.fullmatch(instance_id):
        raise ValueError("pass a fresh 12-character lowercase hex instance ID")
    postgres_image = _image_info(postgres_ref)
    runner_image = _image_info(runner_ref)
    _assert_safe_runner_image(runner_image)
    plan = IsolationPlan(
        instance_id=instance_id,
        postgres_image_id=postgres_image["Id"],
        runner_image_id=runner_image["Id"],
        postgres_password=secrets.token_urlsafe(32),
        port=secrets.randbelow(40001) + 20000,
    )
    for kind, name in (
        ("container", plan.preflight_name),
        ("container", plan.postgres_name),
        ("container", plan.runner_name),
        ("network", plan.network_name),
        ("volume", plan.volume_name),
    ):
        _ensure_absent(kind, name)
    return plan, postgres_image, runner_image


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="隔离运行 travel V2 四条 PostgreSQL 集成用例")
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--postgres-image", default="postgres:16-alpine")
    parser.add_argument("--runner-image", default="codex-evaluation-v2:test")
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if args.preflight_only == args.execute:
        parser.error("choose exactly one of --preflight-only or --execute")

    plan, postgres_image, runner_image = _resolve_plan(
        args.instance_id,
        args.postgres_image,
        args.runner_image,
    )
    if args.preflight_only:
        print(
            "offline_plan=PASS internal_network=true published_ports=none "
            "postgres_volume=unique runner_volumes=none runner_network=container:postgres"
        )
        return 0
    return execute(plan, postgres_image, runner_image)


if __name__ == "__main__":
    raise SystemExit(main())
