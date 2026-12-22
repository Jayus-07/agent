/**
 * MCP 管理端 UX 本地模拟接口。
 * 只用于浏览器页面验收：监听回环地址，接受固定的虚构测试令牌，使用合成数据；
 * 不连接真实 MCP、数据库、APISIX、统一登录系统或云端模型，禁止用于部署。
 */
import http from "node:http";

const state = { connections: [], tools: [], nextConnection: 1, nextTool: 901 };

function send(response, status, body) {
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
  });
  response.end(JSON.stringify(body));
}

function overview() {
  return {
    loaded: true,
    active_tools: state.tools
      .filter((tool) => tool.status === "approved")
      .map((tool) => `mcp.${tool.capability_slug}`),
    connection_count: state.connections.length,
    grant_count: state.tools.reduce((count, tool) => count + tool.grants.length, 0),
    derive_errors: [],
    refreshed_at: Date.now(),
  };
}

function connectionFrom(body, id) {
  return {
    id,
    name: body.name || "合成 MCP",
    base_url: body.base_url || "https://synthetic.example/mcp",
    transport: body.transport || "streamable_http",
    auth_type: body.auth_type || "none",
    network_scope: body.network_scope || "public",
    enabled: body.enabled ?? true,
    status: "never_connected",
    last_error: "",
    last_synced_at: null,
    discovery_version: 0,
    credential: { configured: false, fingerprint: "", last4: "", version: 0 },
    tenant_id: "tenant-ux-synthetic",
    created_by: "ux-admin",
    updated_by: "ux-admin",
    updated_at: "2026-12-06T00:00:00Z",
    last_checked_at: null,
    probe_fail_count: 0,
  };
}

function toolDetail(tool) {
  return {
    ...tool,
    content_hash: "uxhash901",
    approved_hash: tool.status === "approved" ? "uxhash901" : "",
    examples: ["用公开问题 ID 查询回答"],
    review_notes: "",
    reviewed_by: tool.status === "approved" ? "ux-admin" : "",
    reviewed_at: tool.status === "approved" ? "2026-12-06T00:00:00Z" : null,
    last_seen_version: 1,
    retired_reason: "",
    updated_at: null,
    snapshots: [{
      discovery_version: 1,
      content_hash: "uxhash901",
      input_schema: {
        type: "object",
        required: ["question_id"],
        properties: { question_id: { type: "string", description: "合成问题 ID" } },
      },
      output_schema: null,
      description: tool.description,
      discovered_at: "2026-12-06T00:00:00Z",
      invocation: null,
    }],
  };
}

const server = http.createServer(async (request, response) => {
  const url = new URL(request.url || "/", "http://127.0.0.1:3211");
  const path = url.pathname;
  const method = request.method || "GET";
  if (path === "/healthz") return send(response, 200, { ok: true, environment: "local-synthetic" });
  if (request.headers.authorization !== "Bearer ux-qa-local-only") {
    return send(response, 403, { detail: "本地模拟接口只接受隔离测试身份" });
  }

  let raw = "";
  for await (const chunk of request) raw += chunk;
  let body = {};
  try { body = raw ? JSON.parse(raw) : {}; }
  catch { return send(response, 400, { detail: "请求不是合法 JSON" }); }
  console.log(`${method} ${path}`);

  if (method === "GET" && path === "/api/admin/mcp/overview") return send(response, 200, overview());
  if (method === "GET" && path === "/api/admin/mcp/connections") {
    return send(response, 200, { connections: state.connections });
  }
  if (method === "POST" && path === "/api/admin/mcp/connections") {
    const id = `ux-conn-${state.nextConnection++}`;
    state.connections.push(connectionFrom(body, id));
    return send(response, 201, { id });
  }

  let match = path.match(/^\/api\/admin\/mcp\/connections\/([^/]+)(?:\/(test|discover|enable|disable|tools))?$/);
  if (match) {
    const connection = state.connections.find((item) => item.id === match[1]);
    if (!connection) return send(response, 404, { detail: "模拟连接不存在" });
    const action = match[2];
    if (method === "GET" && !action) return send(response, 200, connection);
    if (method === "PUT" && !action) {
      Object.assign(connection, body, { updated_at: new Date().toISOString() });
      return send(response, 200, { id: connection.id, updated: true });
    }
    if (method === "POST" && action === "test") {
      connection.status = "connected";
      connection.last_error = "";
      connection.last_checked_at = new Date().toISOString();
      const found = state.tools.filter((item) => item.connection_id === connection.id);
      return send(response, 200, {
        ok: true, elapsed_ms: 14, tool_count: found.length,
        tool_names: found.map((item) => item.tool_name),
      });
    }
    if (method === "POST" && action === "discover") {
      if (!state.tools.some((item) => item.connection_id === connection.id)) {
        state.tools.push({
          id: state.nextTool++, connection_id: connection.id,
          connection_name: connection.name, conn_transport: connection.transport,
          tool_name: "search_public_answers", capability: "demo.search_public_answers",
          capability_slug: "demo-search-public-answers",
          description: "按问题 ID 检索公开回答；只读查询，不返回个人私密数据。",
          status: "pending", schema_changed: false,
          governance: { operation: "read", risk_level: "R1", domain: "data" }, grants: [],
        });
      }
      connection.last_synced_at = new Date().toISOString();
      connection.discovery_version = 1;
      const tool = state.tools.find((item) => item.connection_id === connection.id);
      return send(response, 200, {
        ok: true, elapsed_ms: 25, discovery_version: 1,
        new: [{ tool: tool.tool_name, capability: tool.capability }],
        changed: [], unchanged: [], skipped: [], retired: [],
      });
    }
    if (method === "GET" && action === "tools") {
      return send(response, 200, { tools: state.tools.filter((item) => item.connection_id === connection.id) });
    }
    if (method === "POST" && (action === "enable" || action === "disable")) {
      connection.enabled = action === "enable";
      return send(response, 200, { id: connection.id, enabled: connection.enabled });
    }
  }

  if (method === "GET" && path === "/api/admin/mcp/tools") return send(response, 200, { tools: state.tools });
  match = path.match(/^\/api\/admin\/mcp\/tools\/(\d+)(?:\/(review|grants|test-invoke|disable))?$/);
  if (match) {
    const tool = state.tools.find((item) => item.id === Number(match[1]));
    if (!tool) return send(response, 404, { detail: "模拟工具不存在" });
    const action = match[2];
    if (method === "GET" && !action) return send(response, 200, toolDetail(tool));
    if (method === "POST" && action === "review") {
      tool.status = body.action === "approve" ? "approved" : "rejected";
      tool.reviewed_by = "ux-admin";
      tool.reviewed_at = new Date().toISOString();
      return send(response, 200, { tool_id: tool.id, status: tool.status });
    }
    if (method === "POST" && action === "grants") {
      const product = body.product_key || "agent";
      if (!body.revoke && tool.status !== "approved") {
        return send(response, 409, { code: "CONFLICT", message: "工具审核通过前不能新增授权。" });
      }
      if (body.revoke) tool.grants = tool.grants.filter((grant) => grant.product_key !== product);
      else if (!tool.grants.some((grant) => grant.product_key === product)) {
        tool.grants.push({ product_key: product, granted_by: "ux-admin", granted_at: new Date().toISOString(), enabled: true });
      }
      return send(response, 200, { tool_id: tool.id, product_key: product, granted: !body.revoke });
    }
    if (method === "POST" && action === "test-invoke") {
      await new Promise((resolve) => setTimeout(resolve, 250));
      if (body.arguments?.question_id === "synthetic-success") {
        return send(response, 200, {
          tool_id: tool.id, capability: `mcp.${tool.capability_slug}`,
          product_key: body.product_key || "internal", tool_status: "success",
          error_code: "", error_message: "", elapsed_ms: 14,
          trace_id: "ab12cd340902",
          result: { answer: "合成公开回答", source: "local-synthetic" },
        });
      }
      if (body.arguments?.question_id === "synthetic-degraded") {
        return send(response, 200, {
          tool_id: tool.id, capability: `mcp.${tool.capability_slug}`,
          product_key: body.product_key || "internal", tool_status: "degraded",
          error_code: "RERANK_UNAVAILABLE", error_message: "重排服务不可用，已返回未重排结果。",
          elapsed_ms: 220, trace_id: "ab12cd340903",
          result: { answer: "合成部分结果（未重排）", source: "local-synthetic", partial: true },
        });
      }
      return send(response, 200, {
        tool_id: tool.id, capability: `mcp.${tool.capability_slug}`,
        product_key: body.product_key || "internal", tool_status: "failed",
        error_code: "UPSTREAM_TIMEOUT", error_message: "合成上游 10 秒内未返回结果。",
        elapsed_ms: 10003, trace_id: "ab12cd340901",
        result: { retryable: true, reason: "upstream_timeout" },
      });
    }
    if (method === "POST" && action === "disable") {
      tool.status = "disabled";
      return send(response, 200, { tool_id: tool.id, status: tool.status });
    }
  }

  if (method === "GET" && path === "/api/admin/mcp/health") {
    return send(response, 200, {
      connections: state.connections.map((connection) => ({
        id: connection.id, name: connection.name, transport: connection.transport,
        status: connection.status, network_scope: connection.network_scope,
        last_error: connection.last_error, last_checked_at: connection.last_checked_at,
        probe_fail_count: 0, probe_interval_seconds: 60, next_probe_in_seconds: 30,
        tool_count: state.tools.filter((item) => item.connection_id === connection.id).length,
        approved_count: state.tools.filter((item) => item.connection_id === connection.id && item.status === "approved").length,
        recent_events: [],
      })),
      probe_interval_seconds: 60,
    });
  }
  if (method === "GET" && path === "/api/admin/mcp/export") return send(response, 200, { connections: state.connections, tools: state.tools });
  if (method === "GET" && path === "/api/admin/tools") return send(response, 200, { count: 0, lock_git_sha: "synthetic", lock_error: "", tools: [] });
  if (method === "GET" && path === "/api/admin/tools/stats") {
    return send(response, 200, {
      scope: "local-synthetic",
      totals: { tools_seen: 0, calls: 0, success: 0, failures: 0, success_rate: null },
      top_failed_tools: [], top_error_classes: [], skill_failures: [], tools: [],
    });
  }
  if (method === "GET" && path.startsWith("/api/admin/tools/changes")) return send(response, 200, { changes: [] });
  if (method === "GET" && path.startsWith("/api/admin/tools/errors")) return send(response, 200, { count: 0, errors: [] });
  if (method === "GET" && path.startsWith("/api/admin/tools/failure-analysis")) return send(response, 200, { analyses: [] });
  if (method === "GET" && path === "/api/observability/traces/ab12cd340902") {
    const now = new Date().toISOString();
    return send(response, 200, {
      id: "ab12cd340902",
      request_id: "ab12cd340902",
      timestamp: now,
      session_id: "admin-mcp-test-901",
      question: "管理端只读工具测试：mcp.demo-search-public-answers",
      answer_preview: "合成公开回答",
      answer_len: 6,
      duration_ms: 14,
      total_ms: 14,
      model: { name: "admin-mcp-test", provider: "mcp" },
      usage: {}, cost: {}, cost_usd: 0,
      error: {},
      metadata: { synthetic: true },
      workflow_name: "admin_mcp_test",
      workflow_kind: "other",
      status: "success",
      root_span_id: "admin_mcp_test:901:success",
      parent_id: null,
      children_ids: [],
      tags: { mcp_admin_test: "true", tool_id: "901", product_key: "agent", tenant_id: "tenant-ux-synthetic" },
      spans: [{
        id: "admin_mcp_test:901:success",
        type: "tool_call",
        name: "mcp.demo-search-public-answers 管理端测试调用",
        parent_id: null,
        status: "success",
        start_time: now,
        end_time: now,
        duration_ms: 14,
        duration_ratio: 1,
        attributes: {},
        metrics: { elapsed_ms: 14 },
        input: { tool_id: 901, capability: "mcp.demo-search-public-answers", product_key: "agent" },
        output: { tool_status: "success" },
        children: [], events: [], warnings: [], errors: [],
      }],
    });
  }
  if (method === "GET" && path === "/api/observability/traces/ab12cd340903") {
    const now = new Date().toISOString();
    return send(response, 200, {
      id: "ab12cd340903",
      request_id: "ab12cd340903",
      timestamp: now,
      session_id: "admin-mcp-test-901",
      question: "管理端只读工具测试：mcp.demo-search-public-answers",
      answer_preview: "合成部分结果（未重排）",
      answer_len: 11,
      duration_ms: 220,
      total_ms: 220,
      model: { name: "admin-mcp-test", provider: "mcp" },
      usage: {}, cost: {}, cost_usd: 0,
      error: {
        code: "RERANK_UNAVAILABLE",
        message: "重排服务不可用，已返回未重排结果。",
        class: "provider_degraded",
        error_node: "rerank",
        retry_count: 1,
      },
      metadata: { synthetic: true, business_outcome: "degraded" },
      workflow_name: "admin_mcp_test",
      workflow_kind: "other",
      status: "success",
      root_span_id: "admin_mcp_test:901:degraded",
      parent_id: null,
      children_ids: [],
      tags: { mcp_admin_test: "true", tool_id: "901", product_key: "agent", tenant_id: "tenant-ux-synthetic" },
      spans: [{
        id: "admin_mcp_test:901:degraded",
        type: "tool_call",
        name: "mcp.demo-search-public-answers 管理端测试调用",
        parent_id: null,
        status: "partial",
        start_time: now,
        end_time: now,
        duration_ms: 220,
        duration_ratio: 1,
        attributes: {},
        metrics: { degraded_reason: "RERANK_UNAVAILABLE", elapsed_ms: 220, retry_count: 1 },
        input: { tool_id: 901, capability: "mcp.demo-search-public-answers", product_key: "agent" },
        output: { tool_status: "degraded", partial: true },
        children: [], events: [], warnings: ["重排服务不可用，已返回未重排结果。"], errors: [],
      }],
    });
  }
  if (method === "GET" && path === "/api/observability/traces/ab12cd340901") {
    const now = new Date().toISOString();
    return send(response, 200, {
      id: "ab12cd340901",
      request_id: "ab12cd340901",
      timestamp: now,
      session_id: "admin-mcp-test-901",
      question: "管理端只读工具测试：mcp.demo-search-public-answers",
      answer_preview: "管理端只读测试 failed",
      answer_len: 0,
      duration_ms: 10003,
      total_ms: 10003,
      model: { name: "admin-mcp-test", provider: "mcp" },
      usage: {}, cost: {}, cost_usd: 0,
      error: { code: "UPSTREAM_TIMEOUT", message: "合成上游 10 秒内未返回结果。", class: "timeout" },
      metadata: { synthetic: true },
      workflow_name: "admin_mcp_test",
      workflow_kind: "other",
      status: "failed",
      root_span_id: "admin_mcp_test:901",
      parent_id: null,
      children_ids: [],
      tags: { mcp_admin_test: "true", tool_id: "901", product_key: "agent", tenant_id: "tenant-ux-synthetic" },
      spans: [{
        id: "admin_mcp_test:901",
        type: "tool_call",
        name: "mcp.demo-search-public-answers 管理端测试调用",
        parent_id: null,
        status: "error",
        start_time: now,
        end_time: now,
        duration_ms: 10003,
        duration_ratio: 1,
        attributes: {},
        metrics: { error_code: "UPSTREAM_TIMEOUT", elapsed_ms: 10003 },
        input: { tool_id: 901, capability: "mcp.demo-search-public-answers", product_key: "agent" },
        output: { tool_status: "failed" },
        children: [], events: [], warnings: [], errors: ["UPSTREAM_TIMEOUT"],
      }],
    });
  }
  return send(response, 404, { detail: `local mock route not implemented: ${method} ${path}` });
});

server.listen(3211, "127.0.0.1", () => console.log("Local synthetic MCP UX API: 127.0.0.1:3211"));
