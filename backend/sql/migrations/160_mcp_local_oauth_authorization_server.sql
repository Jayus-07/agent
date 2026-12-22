-- Agent Platform 本地登录会话作为 MCP OAuth 授权签发方。
-- 仅存 OAuth 客户端元数据、授权码/请求和令牌的哈希或非秘密元数据，不保存原始令牌。

CREATE TABLE IF NOT EXISTS auth.mcp_oauth_clients (
    client_id                  VARCHAR(96) PRIMARY KEY,
    client_name                VARCHAR(80) NOT NULL,
    redirect_uris              JSONB NOT NULL,
    registration_token_hash    CHAR(64) NOT NULL UNIQUE,
    created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at                 TIMESTAMPTZ,
    CONSTRAINT ck_mcp_oauth_client_redirect_uris
        CHECK (jsonb_typeof(redirect_uris) = 'array')
);

CREATE TABLE IF NOT EXISTS auth.mcp_oauth_authorization_requests (
    request_hash   CHAR(64) PRIMARY KEY,
    csrf_hash      CHAR(64) NOT NULL,
    client_id      VARCHAR(96) NOT NULL REFERENCES auth.mcp_oauth_clients(client_id),
    redirect_uri   TEXT NOT NULL,
    state          TEXT NOT NULL,
    resource       TEXT NOT NULL,
    scope          TEXT NOT NULL,
    code_challenge VARCHAR(128) NOT NULL,
    user_id        BIGINT NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    tenant_id      VARCHAR(128) NOT NULL,
    session_id     UUID NOT NULL REFERENCES auth.sessions(id) ON DELETE CASCADE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at     TIMESTAMPTZ NOT NULL,
    used_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_authorization_requests_expiry
    ON auth.mcp_oauth_authorization_requests (expires_at)
    WHERE used_at IS NULL;

CREATE TABLE IF NOT EXISTS auth.mcp_oauth_authorization_codes (
    code_hash      CHAR(64) PRIMARY KEY,
    client_id      VARCHAR(96) NOT NULL REFERENCES auth.mcp_oauth_clients(client_id),
    redirect_uri   TEXT NOT NULL,
    resource       TEXT NOT NULL,
    scope          TEXT NOT NULL,
    code_challenge VARCHAR(128) NOT NULL,
    user_id        BIGINT NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    tenant_id      VARCHAR(128) NOT NULL,
    session_id     UUID NOT NULL REFERENCES auth.sessions(id) ON DELETE CASCADE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at     TIMESTAMPTZ NOT NULL,
    used_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_authorization_codes_expiry
    ON auth.mcp_oauth_authorization_codes (expires_at)
    WHERE used_at IS NULL;

CREATE TABLE IF NOT EXISTS auth.mcp_oauth_tokens (
    token_hash    CHAR(64) PRIMARY KEY,
    token_type    VARCHAR(8) NOT NULL CHECK (token_type IN ('access', 'refresh')),
    family_id     UUID NOT NULL,
    client_id     VARCHAR(96) NOT NULL REFERENCES auth.mcp_oauth_clients(client_id),
    user_id       BIGINT NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    tenant_id     VARCHAR(128) NOT NULL,
    session_id    UUID NOT NULL REFERENCES auth.sessions(id) ON DELETE CASCADE,
    resource      TEXT NOT NULL,
    scope         TEXT NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at    TIMESTAMPTZ NOT NULL,
    revoked_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_family
    ON auth.mcp_oauth_tokens (family_id);

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_client_active
    ON auth.mcp_oauth_tokens (client_id, expires_at)
    WHERE revoked_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_session_active
    ON auth.mcp_oauth_tokens (session_id, expires_at)
    WHERE revoked_at IS NULL;

COMMENT ON TABLE auth.mcp_oauth_clients IS
    'MCP OAuth 动态公共客户端；registration access token 仅存 SHA-256 哈希';
COMMENT ON TABLE auth.mcp_oauth_authorization_requests IS
    'MCP OAuth 用户授权/CSRF 暂存；短时有效，只存请求和 CSRF 哈希';
COMMENT ON TABLE auth.mcp_oauth_authorization_codes IS
    'MCP OAuth 一次性授权码；仅存 SHA-256 哈希并绑定用户、租户、会话、资源、scope 和 PKCE';
COMMENT ON TABLE auth.mcp_oauth_tokens IS
    'MCP OAuth 不透明 access/refresh token；只存哈希，绑定客户端和现有登录会话';
