"""SQL 评测目标固定绑定与初始化器预览的纯替身测试。"""

import pytest

from backend.evaluation_v2.sql_sandbox_init import (
    SandboxInitializationError,
    initialize_eval_sql_sandbox,
    settings_from_environment,
)
from backend.evaluation_v2.sql_targets import (
    SQL_EVALUATION_DATABASE,
    SQL_EVALUATION_MODE,
    SQL_EVALUATION_ROLE,
    SQL_EVALUATION_TARGET_ID,
    SqlEvaluationTargetError,
    resolve_sql_evaluation_target,
    validate_sql_evaluation_binding,
)


def _env(**overrides):
    values = {
        "EVAL_SQL_SANDBOX_TARGET_ID": SQL_EVALUATION_TARGET_ID,
        "EVAL_SQL_SANDBOX_HOST": "postgres",
        "EVAL_SQL_SANDBOX_PORT": "5432",
        "EVAL_SQL_SANDBOX_PASSWORD": "synthetic-only-test-secret",
        "BUSINESS_PGDATABASE": "agent_business",
        "PGHOST": "production-db.example",
        "PGDATABASE": "agent_business",
        "PGUSER": "business_reader",
    }
    values.update(overrides)
    return values


def test_bound_target_uses_fixed_synthetic_database_and_reader():
    target = resolve_sql_evaluation_target(SQL_EVALUATION_TARGET_ID, environ=_env())

    assert target is not None
    assert target["dbname"] == SQL_EVALUATION_DATABASE
    assert target["user"] == SQL_EVALUATION_ROLE
    assert target["host"] == "postgres"
    assert target["port"] == 5432
    assert target["dbname"] != "agent_business"
    assert target["user"] != "business_reader"


def test_offline_mode_needs_no_database_and_keeps_business_config_unused():
    assert validate_sql_evaluation_binding("offline", None, environ={}) is None


def test_v2_sql_worker_rejects_missing_target_before_loading_legacy_runner():
    from backend.evaluation_v2.runner import _execute_non_rag_run

    with pytest.raises(SqlEvaluationTargetError, match="必须明确选择"):
        _execute_non_rag_run(
            {"run_id": "synthetic-run"},
            {"module": "sql", "suite_hash": "suite", "dataset_hash": "data", "cases": []},
            {"module": "sql", "evaluation_mode": SQL_EVALUATION_MODE},
            tenant_id="default",
            actor="user:synthetic",
            boundary=lambda: pytest.fail("无绑定时不应启动执行器"),
        )


@pytest.mark.parametrize(
    ("mode", "target_id", "env"),
    [
        (SQL_EVALUATION_MODE, None, _env()),
        (SQL_EVALUATION_MODE, SQL_EVALUATION_TARGET_ID, {}),
        (SQL_EVALUATION_MODE, "business-db", _env()),
        (SQL_EVALUATION_MODE, SQL_EVALUATION_TARGET_ID, _env(EVAL_SQL_SANDBOX_HOST="prod.example")),
        (SQL_EVALUATION_MODE, SQL_EVALUATION_TARGET_ID, _env(BUSINESS_PGDATABASE=SQL_EVALUATION_DATABASE)),
        ("semantic", SQL_EVALUATION_TARGET_ID, _env()),
    ],
)
def test_missing_or_unsafe_sql_binding_is_rejected(mode, target_id, env):
    with pytest.raises(SqlEvaluationTargetError):
        validate_sql_evaluation_binding(mode, target_id, environ=env)


def test_unbound_execution_fails_before_any_connection_or_business_pool(monkeypatch):
    from backend.sql import executor

    monkeypatch.setattr("backend.evaluation_v2.sql_targets.os.environ", {})
    monkeypatch.setattr(executor, "_get_conn", lambda *_args, **_kwargs: pytest.fail("不得使用业务连接池"))
    monkeypatch.setattr(executor.psycopg2, "connect", lambda **_kwargs: pytest.fail("不得建立数据库连接"))

    with pytest.raises(ValueError, match="未显式绑定"):
        executor.execute_eval_sql_struct("SELECT 1", target_id=SQL_EVALUATION_TARGET_ID)


def test_bound_executor_uses_only_the_explicit_synthetic_connector(monkeypatch):
    from backend.sql import executor

    monkeypatch.setattr("backend.evaluation_v2.sql_targets.os.environ", _env())
    monkeypatch.setattr(executor, "_get_conn", lambda *_args, **_kwargs: pytest.fail("不得使用业务连接池"))
    observed = {}

    class Cursor:
        description = None

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, statement, _params=None):
            observed.setdefault("statements", []).append(statement)

        def fetchone(self):
            return {
                "database_name": "agent_eval_sql_sandbox",
                "role_name": "agent_eval_sql_reader",
                "is_superuser": False,
                "can_createdb": False,
                "can_createrole": False,
                "can_login": True,
                "inherits": False,
                "can_replicate": False,
                "can_bypass_rls": False,
                "has_membership": False,
                "db_create": False,
                "db_temp": False,
                "product_usage": True,
                "product_create": False,
                "public_usage": False,
                "public_create": False,
                "table_select": True,
                "table_insert": False,
                "table_update": False,
                "table_delete": False,
                "table_truncate": False,
                "relations": ["product.products"],
                "schemas": ["product", "public"],
            }

        def fetchall(self):
            return []

    class Connection:
        def cursor(self, **_kwargs):
            return Cursor()

        def commit(self):
            observed["committed"] = True

        def rollback(self):
            pass

        def close(self):
            observed["closed"] = True

    def connector(**config):
        observed["config"] = config
        return Connection()

    result = executor.execute_eval_sql_struct(
        "SELECT 1", target_id=SQL_EVALUATION_TARGET_ID, connector=connector,
    )

    assert result.status in {"success", "no_data"}
    assert observed["config"]["dbname"] == SQL_EVALUATION_DATABASE
    assert observed["config"]["user"] == SQL_EVALUATION_ROLE
    assert observed["config"]["dbname"] != "agent_business"
    assert observed["committed"] is True
    assert observed["closed"] is True
    assert "SET TRANSACTION READ ONLY" in observed["statements"]


def test_initializer_defaults_to_preview_without_reading_secrets_or_connecting():
    def no_connection(**_kwargs):
        pytest.fail("预览不能连接 PostgreSQL")

    preview = initialize_eval_sql_sandbox(connector=no_connection)

    assert preview["executed"] is False
    assert preview["target_database"] == SQL_EVALUATION_DATABASE
    assert preview["reader_role"] == SQL_EVALUATION_ROLE
    assert preview["migrations"] == "不运行全平台迁移"


def test_initializer_accepts_only_fixed_local_target_settings():
    settings = settings_from_environment({
        "EVAL_SQL_SANDBOX_HOST": "127.0.0.1",
        "EVAL_SQL_SANDBOX_PORT": "5432",
        "EVAL_SQL_SANDBOX_PASSWORD": "test-only-secret",
        "PGUSER": "local_operator",
        "PGPASSWORD": "operator-only-secret",
        "BUSINESS_PGDATABASE": "agent_business",
    })
    assert settings.admin_config()["dbname"] == "postgres"
    assert settings.admin_config()["user"] == "local_operator"
    assert repr(settings).find("test-only-secret") == -1

    with pytest.raises(SandboxInitializationError, match="本机"):
        settings_from_environment({
            "EVAL_SQL_SANDBOX_HOST": "prod.example",
            "EVAL_SQL_SANDBOX_PORT": "5432",
            "EVAL_SQL_SANDBOX_PASSWORD": "test-only-secret",
            "PGUSER": "operator",
            "PGPASSWORD": "operator-only-secret",
        })


def test_explicit_initializer_creates_only_synthetic_fixture_with_mock_connections():
    calls = []

    class Cursor:
        def __init__(self, database):
            self.database = database
            self.last_query = ""

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def execute(self, query, params=None):
            self.last_query = query
            calls.append((self.database, query, params))

        def fetchone(self):
            if "pg_try_advisory_lock" in self.last_query:
                return (True,)
            return None

    class Connection:
        def __init__(self, database):
            self.database = database
            self.autocommit = False
            self.closed = False

        def cursor(self):
            return Cursor(self.database)

        def commit(self):
            calls.append((self.database, "COMMIT", None))

        def rollback(self):
            calls.append((self.database, "ROLLBACK", None))

        def close(self):
            self.closed = True

    connections = []

    def fake_connector(**config):
        connections.append(config)
        connection = Connection(config["dbname"])
        return connection

    result = initialize_eval_sql_sandbox(
        execute=True,
        environ={
            "EVAL_SQL_SANDBOX_HOST": "postgres",
            "EVAL_SQL_SANDBOX_PORT": "5432",
            "EVAL_SQL_SANDBOX_PASSWORD": "reader-test-secret",
            "PGUSER": "local_operator",
            "PGPASSWORD": "operator-test-secret",
            "BUSINESS_PGDATABASE": "agent_business",
        },
        connector=fake_connector,
    )

    assert result["executed"] is True
    assert [config["dbname"] for config in connections] == ["postgres", SQL_EVALUATION_DATABASE]
    assert all(config["host"] == "postgres" for config in connections)
    statements = [query for _database, query, _params in calls]
    composed = [query for query in statements if type(query).__name__ == "Composed"]
    plain = [query for query in statements if isinstance(query, str)]
    assert len(composed) == 4  # 建角色、建库、授权连接、异常清理分支未触发
    assert any("CREATE TABLE product.products" in statement for statement in plain)
    assert any("GRANT SELECT ON TABLE product.products" in statement for statement in plain)
    assert not any("init_db" in statement or "migrations" in statement.lower() for statement in plain)
    assert "reader-test-secret" not in repr(result)
