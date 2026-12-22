from __future__ import annotations

import pytest

from backend.tests.travel_v2.postgres_test_runner import validate_runner_environment
from scripts.travel_v2_postgres_runner import (
    IsolationPlan,
    _assert_safe_runner_image,
    _bundle_path,
    _source_root,
    build_network_create_args,
    build_postgres_create_args,
    build_preflight_create_args,
    build_runner_create_args,
    build_volume_create_args,
    validate_container_inspect,
    validate_network_inspect,
    validate_volume_inspect,
)

_INSTANCE = "a1b2c3d4e5f6"
_PG_IMAGE = "sha256:" + "a" * 64
_RUNNER_IMAGE = "sha256:" + "b" * 64


@pytest.fixture
def plan() -> IsolationPlan:
    return IsolationPlan(
        instance_id=_INSTANCE,
        postgres_image_id=_PG_IMAGE,
        runner_image_id=_RUNNER_IMAGE,
        postgres_password="temporary-test-password-" + "x" * 24,
        port=38421,
    )


def test_commands_use_an_internal_network_and_have_no_published_ports(plan):
    network = build_network_create_args(plan)
    postgres = build_postgres_create_args(plan)
    runner = build_runner_create_args(plan)

    assert "--internal" in network
    assert plan.network_name in network
    for command in (postgres, runner):
        assert not any(
            item in {"-p", "-P", "--publish", "--publish-all", "--expose"}
            or item.startswith("--publish=")
            for item in command
        )
    assert postgres[postgres.index("--network") + 1] == plan.network_name
    assert runner[runner.index("--network") + 1] == f"container:{plan.postgres_name}"
    assert "--mount" not in runner
    assert "--volume" not in runner


def test_dependency_preflight_is_offline_and_has_no_mount_or_published_port(plan):
    command = build_preflight_create_args(plan)

    assert "--network=none" in command
    assert _source_root(plan).startswith("/tmp/travel-p6-source-")
    assert _bundle_path(plan).startswith("/tmp/travel-p6-source-")
    assert "--mount" not in command
    assert "--volume" not in command
    assert not any(
        item in {"-p", "-P", "--publish", "--publish-all", "--expose"}
        or item.startswith("--publish=")
        for item in command
    )


@pytest.mark.parametrize("name", ["PGPASSWORD", "OPENAI_API_KEY", "MEMORY_PGDATABASE"])
def test_runner_image_must_not_carry_database_credentials_or_connection_scope(name):
    image = {"Config": {"Volumes": None, "Env": [f"{name}=redacted"]}}

    with pytest.raises(RuntimeError, match="credential-related"):
        _assert_safe_runner_image(image)


def test_postgres_uses_only_its_instance_volume(plan):
    command = build_postgres_create_args(plan)
    mount = command[command.index("--mount") + 1]

    assert mount == (
        f"type=volume,source={plan.volume_name},"
        "target=/var/lib/postgresql/data"
    )
    assert plan.volume_name in build_volume_create_args(plan)


def test_container_preflight_rejects_published_ports(plan):
    item = {
        "Config": {"Labels": {
            "codex.task": "travel-p6-postgres-tests",
            "codex.instance": _INSTANCE,
            "codex.role": "postgres",
        }},
        "HostConfig": {
            "NetworkMode": plan.network_name,
            "PortBindings": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "38421"}]},
        },
        "Mounts": [{
            "Type": "volume",
            "Name": plan.volume_name,
            "Destination": "/var/lib/postgresql/data",
        }],
    }

    with pytest.raises(RuntimeError, match="published port"):
        validate_container_inspect(item, plan, role="postgres")


def test_container_preflight_rejects_an_unexpected_shared_mount(plan):
    item = {
        "Config": {"Labels": {
            "codex.task": "travel-p6-postgres-tests",
            "codex.instance": _INSTANCE,
            "codex.role": "runner",
        }},
        "HostConfig": {
            "NetworkMode": f"container:{plan.postgres_name}",
            "PortBindings": None,
        },
        "Mounts": [{"Type": "volume", "Name": "agent-postgres-data"}],
    }

    with pytest.raises(RuntimeError, match="shared mounts"):
        validate_container_inspect(
            item,
            plan,
            role="runner",
            postgres_id="c" * 64,
        )


def test_network_must_be_internal_and_attached_only_to_our_postgres(plan):
    network = {
        "Name": plan.network_name,
        "Internal": True,
        "Labels": {"codex.task": "travel-p6-postgres-tests", "codex.instance": _INSTANCE},
        "Containers": {},
    }
    validate_network_inspect(network, plan)

    network["Internal"] = False
    with pytest.raises(RuntimeError, match="internal bridge"):
        validate_network_inspect(network, plan)

    network["Internal"] = True
    network["Containers"] = {"other-container-id": {}}
    with pytest.raises(RuntimeError, match="unexpected container"):
        validate_network_inspect(network, plan, "expected-postgres-id")


def test_volume_must_be_labeled_for_this_instance(plan):
    volume = {
        "Name": plan.volume_name,
        "Labels": {"codex.task": "travel-p6-postgres-tests", "codex.instance": _INSTANCE},
    }
    validate_volume_inspect(volume, plan)
    volume["Name"] = "agent-shared-postgres"
    with pytest.raises(RuntimeError, match="name does not match"):
        validate_volume_inspect(volume, plan)


def _valid_runner_config() -> tuple[dict[str, str], dict[str, object]]:
    name = f"travel_v2_test_{_INSTANCE}"
    env = {
        "TRAVEL_V2_TEST_POSTGRES": "1",
        "TRAVEL_V2_TEST_POSTGRES_RUNNER": "1",
        "TRAVEL_V2_TEST_INSTANCE": _INSTANCE,
        "TRAVEL_V2_TEST_DB_NAME": name,
        "TRAVEL_V2_TEST_DB_USER": name,
        "TRAVEL_V2_TEST_PORT": "38421",
        "MEMORY_PGDATABASE": name,
        "PGHOST": "127.0.0.1",
        "PGPORT": "38421",
        "PGUSER": name,
        "PGPASSWORD": "temporary-test-password-" + "x" * 24,
    }
    database_config = {
        "host": "127.0.0.1",
        "port": 38421,
        "dbname": name,
        "user": name,
        "password": env["PGPASSWORD"],
    }
    return env, database_config


def test_runner_environment_requires_explicit_opt_ins_and_instance_scope():
    env, database_config = _valid_runner_config()
    validate_runner_environment(env, database_config)

    env["TRAVEL_V2_TEST_POSTGRES_RUNNER"] = "0"
    with pytest.raises(RuntimeError, match="runner opt-in"):
        validate_runner_environment(env, database_config)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("TRAVEL_V2_TEST_DB_NAME", "agent_memory", "database must match"),
        ("TRAVEL_V2_TEST_DB_USER", "postgres", "user must match"),
        ("PGHOST", "agent-postgres-1", "host must be loopback"),
        ("TRAVEL_V2_TEST_INSTANCE", "not-an-instance", "instance ID"),
    ],
)
def test_runner_environment_rejects_shared_database_identity(key, value, message):
    env, database_config = _valid_runner_config()
    env[key] = value

    with pytest.raises(RuntimeError, match=message):
        validate_runner_environment(env, database_config)
