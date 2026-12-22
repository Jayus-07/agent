# 企业助手：隔离版失败会话 Trace 复验

**离线定位，非复验通过。** 当前失败历史在隔离 PostgreSQL 中指向
`667cf1fe6548`；旧候选成功对过 `f1abfacd3c6a`，不能替代新版验证。
先前查的 `ai.trace_records` 是镜像，默认 `TRACE_PG_MIRROR_ENABLED=false`，
隔离启动器未显式开启；查不到这张表不代表 Trace 未持久化。

## 事实来源

- 观测单条接口 `backend/app/api/routes/observability.py:get_trace` 使用
  `trace_collector.get` / `get_trace_store().get`，并要求 Trace 读取权限、检查资源可见性。
- `backend/observability/trace_store_pg.py` 使用
  `OBS_DB_PG_CONFIG` 和可选表前缀，默认表名 `trace_store`，默认 schema 为 public。
  当前隔离启动器显式设置 `OBS_DB_PGDATABASE=agent_memory`，不设置表前缀。
- `backend/observability/trace_writer.py` 异步持久化主存储；`pg_trace_sink.py`
  的可选镜像不是后台详情的读取路径。不要为验收开启镜像。

## 最短复验（仅正式启动后的隔离环境）

1. 固定当前候选前后端版本，核对临时容器均归该轮独立项目；已清理的旧测试实例不能重查，
   重跑一次普通合成用户的同样失败即可。记同一个候选的会话 ID、失败回执的 Trace ID，
   如从 SSE 采集则核对 terminal error 的 Trace ID。刷新同一页面保留恰好一条友好失败提示。
2. 仅在标签匹配的隔离 PostgreSQL 用 `agent_memory` 执行只读查询：
   `SELECT trace_id,status,session_id FROM public.trace_store WHERE trace_id = '<当次12位hex>';`
   每 0.5 秒读一次，最多 5 秒；应返回同 ID、error 和同一会话，未写入时单独记录失败。
   若会话是产品作用域派生键，先核对该键与本次页面会话的正常映射；不要根据用户输入做拼接查询。
3. 用现有 Windows loopback web BFF `http://127.0.0.1:18495` 登录两种独立合成账号，
   管理员请求 `GET /api/observability/traces/<同一ID>` 返回 200、同 ID、error，
   对比 error code（本场景 UPSTREAM_UNAVAILABLE）；viewer 同请求预期 403
   （请求已认证；资源权限拒绝时可能 404，需用 admin 200 对照）。BFF 会提供服务间 API Key；
   不直接用网关 18496 的 401 当成普通账号角色拒绝。登录使用臨时合成种子，不打印 token、凭据、
   Trace 正文或调试日志。只记 HTTP、Trace ID、状态、错误类型；普通对话页面不显示内部 Trace ID。
4. 上述 SQL/API 没跑就写未验。浏览器刷新成功与后台 Trace 核对是两项证据；
   API 验证也不代替管理端页面实际打开同编号详情。
