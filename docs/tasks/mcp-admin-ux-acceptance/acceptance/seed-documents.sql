-- 隔离库合成文档，仅用于 MCP list_documents 验收，不含真实资料。
INSERT INTO auth.departments (tenant_id, code, name, status)
VALUES
    ('mcp-acceptance-tenant', 'general', 'MCP 合成验收部门', 1),
    ('mcp-acceptance-other-tenant', 'general', 'MCP 合成对照部门', 1)
ON CONFLICT (tenant_id, code) DO UPDATE
SET name = EXCLUDED.name, status = EXCLUDED.status;

INSERT INTO doc_registry (
    file_path, file_name, kb_id, doc_id, file_hash, file_size,
    chunk_count, chunk_ids, doc_db_id, status, department, tenant_id,
    permission_scope, fixture_set, title, source_format
)
VALUES (
    'mcp-acceptance://synthetic/enterprise-mcp-guide.txt',
    'MCP 隔离验收合成文档.txt',
    'policy_general',
    'mcp-acceptance-doc-001',
    repeat('a', 64),
    96,
    0,
    '[]',
    'mcp-acceptance-doc-001',
    'active',
    'general',
    'mcp-acceptance-tenant',
    'general',
    'mcp-acceptance',
    'MCP 隔离验收：仅供合成测试的文档目录条目',
    'synthetic'
), (
    'mcp-acceptance://synthetic/other-tenant/enterprise-mcp-guide.txt',
    'MCP 隔离验收另一租户合成文档.txt',
    'policy_general',
    'mcp-acceptance-doc-002',
    repeat('b', 64),
    92,
    0,
    '[]',
    'mcp-acceptance-doc-002',
    'active',
    'general',
    'mcp-acceptance-other-tenant',
    'general',
    'mcp-acceptance',
    '另一租户：仅供合成隔离测试的文档目录条目',
    'synthetic'
)
ON CONFLICT (file_path) DO UPDATE
SET file_name = EXCLUDED.file_name,
    kb_id = EXCLUDED.kb_id,
    doc_id = EXCLUDED.doc_id,
    file_hash = EXCLUDED.file_hash,
    file_size = EXCLUDED.file_size,
    chunk_count = EXCLUDED.chunk_count,
    chunk_ids = EXCLUDED.chunk_ids,
    doc_db_id = EXCLUDED.doc_db_id,
    status = EXCLUDED.status,
    department = EXCLUDED.department,
    tenant_id = EXCLUDED.tenant_id,
    permission_scope = EXCLUDED.permission_scope,
    fixture_set = EXCLUDED.fixture_set,
    title = EXCLUDED.title,
    source_format = EXCLUDED.source_format;
