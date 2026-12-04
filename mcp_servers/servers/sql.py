"""SQL MCP Server — 自然语言查询数据库（STOP C 收口版）

身份链与 HTTP/Graph/Tool 通道完全一致：
    /api/mcp/call 绑定可信身份 contextvars → build_sql_policy_context
        → SQLAgent 策略链（SQLPolicyGuard 权限门/表域/scope 注入/审计）
无可信身份（contextvars 空）时 roles 为空 → 权限门 fail-closed 拒绝，
不存在「HTTP 有权限、MCP 匿名可查」的旁路。
不创建 MCP 专属授权体系（规格 §五）。
"""
from backend.shared.logger import logger
from backend.sql.query_examples import select_query_examples
from backend.sql.schema_loader import schema_loader
from backend.sql.sql_agent import get_sql_agent
from backend.tools.sql import sql_query_tool
from mcp_servers.manager import MCPServer
from mcp_servers.schema_adapter import langchain_tool_to_mcp_meta


def _mcp_sql_policy_context():
    """从 contextvars 装配策略上下文（source_channel="mcp" 审计归因）。"""
    from backend.core.request_context import (
        get_tool_department,
        get_tool_roles,
        get_tool_tenant_id,
        get_tool_user_id,
    )
    from backend.sql.policy import build_sql_policy_context

    return build_sql_policy_context(
        user_id=get_tool_user_id() or "",
        department=get_tool_department() or "",
        tenant_id=get_tool_tenant_id() or "",
        roles=get_tool_roles(),
        source_channel="mcp",
    )


def _unavailable():
    """失败语义（返修3+复核修正）：kill switch/依赖不可用是执行失败——
    协议层显式失败（REST → ok:false；标准 MCP → isError:true），
    受控异常保证消息无敏感数据。tool 本体的 envelope 文本协议
    （sql_query_tool，供 LLM 阅读）不受影响。
    """
    from mcp_servers.manager import MCPToolError

    raise MCPToolError("SQL 查询服务暂不可用，请稍后重试。",
                       "service_unavailable")


def _authorized_sql_scope():
    """读取当前主体的 SQL 可见表集；与查询执行复用同一策略门。"""
    from backend.sql.policy import SQLPolicyError, SQLPolicyGuard

    policy = _mcp_sql_policy_context()
    try:
        tables = SQLPolicyGuard().get_allowed_tables(policy)
    except SQLPolicyError:
        logger.warning("[MCP-sql] 权限门拒绝只读元数据操作")
        from mcp_servers.manager import MCPToolError

        raise MCPToolError(
            "SQL 资源目录被权限门拒绝", "permission_denied",
        ) from None
    return policy, set(tables)


class SQLMCPServer(MCPServer):
    """自然语言查询、SQL 预检、可见表结构与查询模式。

    sql_query 参数定义从 sql_query_tool.args_schema 派生（单一事实来源）。
    list_tables（STOP C 修复）：直接返回 schema_loader 白名单——
      ① 修复旧实现连错库（DB_CONFIG=agent_memory 元数据库）；
      ② 修复 information_schema 探测面（内部表名泄露）；
      ③ 与 SQL Agent 执行白名单天然一致（同一数据源 schema_config），
         不再需要独立 DB introspection（规格 §七）。
    """
    name = "sql"
    description = "自然语言查询 PostgreSQL 跨境电商数据库"

    def list_tools(self) -> list:
        query_meta = langchain_tool_to_mcp_meta(
            sql_query_tool,
            name="sql_query",
            description=(
                "对可授权的业务表执行自然语言只读查询，适用于统计、排行、筛选和对比。"
                "系统会校验 SQL、表/列白名单、用户数据范围和只读事务；"
                "大结果默认分页，每页最多 20 行。不能用于写入、跨租户查询或枚举系统表。"
            ),
        )
        read_audit = {
            "operation": "read",
            "risk": "R1",
            "approval": "none",
        }
        query_meta["audit"] = read_audit
        return [
            query_meta,
            {
                "name": "validate_sql_query",
                "audit": read_audit,
                "description": (
                    "按当前用户的只读规则预检单条 SELECT，适用于执行前确认表、列和数据范围。"
                    "只返回校验结果，不用于执行查询，也不返回业务数据；"
                    "写语句、系统表和越权字段会被拒绝。"
                ),
                "parameters": {
                    "query": {
                        "type": "string", "required": True,
                        "minLength": 1, "maxLength": 10000,
                        "description": "待预检的单条 SELECT 语句。",
                    },
                },
            },
            {
                "name": "describe_table",
                "audit": read_audit,
                "description": (
                    "仅读取当前用户可访问业务表的用途和非敏感列说明；"
                    "适用于构造查询前了解数据字段，不返回越权表或敏感列。"
                ),
                "parameters": {
                    "table_name": {
                        "type": "string", "required": True,
                        "minLength": 1, "maxLength": 255,
                        "description": "list_tables 返回的完整表名，例如 order.orders。",
                    },
                },
            },
            {
                "name": "find_query_examples",
                "audit": read_audit,
                "description": (
                    "从经过校验的业务查询范例中查找相近模式，适用于复用标准统计口径。"
                    "仅返回当前用户可见表及字段的范例，不执行 SQL，也不返回业务数据。"
                ),
                "parameters": {
                    "question": {
                        "type": "string", "required": True,
                        "minLength": 1, "maxLength": 2000,
                        "description": "要匹配查询范例的问题。",
                    },
                    "limit": {
                        "type": "integer", "required": False,
                        "default": 3, "minimum": 1, "maximum": 5,
                        "description": "最多返回的范例数。",
                    },
                },
            },
            {
                "name": "list_tables",
                "audit": read_audit,
                "description": (
                    "列出当前用户具有 sql.read 权限且数据范围允许的业务表。"
                    "适用于查询前确认可用数据对象；不返回系统表或其他用户的数据。"
                ),
                "parameters": {},
            },
        ]

    def call_tool(self, tool_name: str, params: dict):
        from backend.config import SQL_AGENT_ENABLED

        if not SQL_AGENT_ENABLED:
            return _unavailable()

        if tool_name == "sql_query":
            # 权限门/表域/scope 注入/审计全部在 agent 策略链内强制；
            # 无可信身份 → 权限门拒绝（fail-closed）
            agent = get_sql_agent()
            result = agent.ask_struct(params["question"],
                                      policy=_mcp_sql_policy_context())
            if result.error_type == "service_unavailable":
                _unavailable()
            if result.status in ("success", "no_data"):
                return {
                    "rows": result.rows or [],
                    "columns": result.columns or [],
                    "total": result.row_count,
                }
            # 失败语义（返修3+复核修正）：权限拒绝与其他执行失败显式
            # 上抛受控异常——result.error 可能含查询上下文，不进
            # safe_message，只进受控日志的状态/类型行。
            from mcp_servers.manager import MCPToolError

            if result.status == "permission_denied":
                logger.warning(
                    f"[MCP-sql] 权限门拒绝 channel=sql_query "
                    f"status={result.status}")
                raise MCPToolError("SQL 查询被权限门拒绝", "permission_denied")
            logger.error(
                f"[MCP-sql] 查询失败 status={result.status} "
                f"error_type={result.error_type or '-'}")
            raise MCPToolError("SQL 查询失败，请稍后重试。", "tool_failed")

        if tool_name == "list_tables":
            # 2026-11-08 审计（mcp-sql-list-tables-missing-sql-read）：
            # 与 GET /api/sql/tables 同源——sql.read 预检 + 表域/scope
            # 可见集下推；无身份/无权限 fail-closed，不再直接回全量白名单。
            _, allowed = _authorized_sql_scope()
            tables = [
                name for name in schema_loader.get_all_table_names()
                if name in allowed
            ]
            return {"tables": tables, "count": len(tables)}

        if tool_name == "describe_table":
            table_name = str(params.get("table_name") or "").strip()
            if not table_name or len(table_name) > 255:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "table_name 必须是 1 到 255 个字符的完整表名",
                    "invalid_arguments",
                    next_step="先调用 list_tables，再使用其中返回的完整表名",
                )
            _, allowed = _authorized_sql_scope()
            if table_name not in allowed:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "表不在当前用户可见范围内", "permission_denied",
                    next_step="先调用 list_tables 查看当前可访问表",
                )
            columns = schema_loader.get_browse_columns(table_name)
            if not columns:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "未找到该表的可浏览列", "result_not_found",
                    next_step="确认表名仍在 list_tables 返回的范围内",
                )
            return {
                "table_name": table_name,
                "description": schema_loader.get_table_description(table_name),
                "columns": [
                    {"name": name, "description": description}
                    for name, description in columns.items()
                ],
            }

        if tool_name == "find_query_examples":
            question = str(params.get("question") or "").strip()
            try:
                limit = int(params.get("limit", 3))
            except (TypeError, ValueError):
                limit = 0
            if not question or len(question) > 2000 or not 1 <= limit <= 5:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "question 或 limit 超出允许范围", "invalid_arguments",
                    next_step="提供 1 到 2000 字的问题，并将 limit 设为 1 到 5",
                )
            policy, allowed = _authorized_sql_scope()
            candidates = select_query_examples(question, sorted(allowed), limit=limit)
            from backend.sql.policy import SQLPolicyError, SQLPolicyGuard
            from backend.sql.sql_validator import ValidationError

            guard = SQLPolicyGuard()
            examples = []
            for example in candidates:
                try:
                    guard.validate_and_rewrite(example.sql, policy)
                except (SQLPolicyError, ValidationError):
                    continue
                examples.append({
                    "question": example.question,
                    "tables": sorted(example.tables),
                    "sql": example.sql,
                })
            return {"examples": examples, "count": len(examples)}

        if tool_name == "validate_sql_query":
            query = str(params.get("query") or "").strip()
            if not query or len(query) > 10000:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "query 必须为 1 到 10000 个字符", "invalid_arguments",
                    next_step="提交单条 SELECT 语句后重试",
                )
            from backend.sql.policy import SQLPolicyError, SQLPolicyGuard
            from backend.sql.sql_validator import ValidationError

            policy, _ = _authorized_sql_scope()
            try:
                guarded = SQLPolicyGuard().validate_and_rewrite(query, policy)
            except SQLPolicyError:
                from mcp_servers.manager import MCPToolError

                raise MCPToolError(
                    "SQL 查询被当前权限范围拒绝", "permission_denied",
                    next_step="只使用 list_tables 和 describe_table 可见的表与字段",
                ) from None
            except ValidationError as exc:
                from mcp_servers.manager import MCPToolError

                code = (
                    "permission_denied" if exc.is_terminal_deny
                    else "invalid_arguments"
                )
                raise MCPToolError(
                    "SQL 未通过只读与结构校验", code,
                    next_step=(
                        "只提交单条 SELECT，并使用 describe_table 返回的列名"
                    ),
                ) from None
            return {
                "valid": True,
                "tables": list(guarded.referenced_tables),
                "row_limit": guarded.row_limit,
                "row_scope_applied": bool(guarded.applied_scopes),
            }

        raise ValueError(f"未知 tool: {tool_name}")
