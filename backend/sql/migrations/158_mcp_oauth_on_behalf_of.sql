-- 外部 MCP 连接支持短期用户身份委托；客户端密钥仍加密存放在凭据分表。
ALTER TABLE ai.mcp_connections
    ADD COLUMN IF NOT EXISTS auth_config JSONB NOT NULL DEFAULT '{}';

ALTER TABLE ai.mcp_connections
    DROP CONSTRAINT IF EXISTS ck_mcp_conn_auth;

ALTER TABLE ai.mcp_connections
    ADD CONSTRAINT ck_mcp_conn_auth
    CHECK (auth_type IN ('none', 'static_bearer', 'oauth_on_behalf_of'));
