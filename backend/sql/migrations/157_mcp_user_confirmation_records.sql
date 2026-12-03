-- 157_mcp_user_confirmation_records.sql
-- 扩展统一工具审批账本，持久保存 MCP/Tool 的一次性用户确认。
-- 既有记录默认仍是管理员审批；新确认单通过 kind 隔离状态与权限。

ALTER TABLE ai.tool_approval_requests
    ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'admin_approval';

ALTER TABLE ai.tool_approval_requests
    ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_tool_approval_kind_status
    ON ai.tool_approval_requests(kind, status, created_at DESC);
