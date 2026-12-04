-- 超时工单先落单，再异步摘要。任务与工单在同一事务登记，失败可续跑。
CREATE TABLE IF NOT EXISTS customer_service.timeout_ticket_summary_jobs (
    tenant_id               VARCHAR(64) NOT NULL,
    ticket_id               VARCHAR(64) NOT NULL,
    conversation_id         VARCHAR(64) NOT NULL,
    message_ids             JSONB NOT NULL DEFAULT '[]'::jsonb,
    fallback_hash           VARCHAR(64) NOT NULL,
    footer                  TEXT,
    status                  VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempt_count           INTEGER NOT NULL DEFAULT 0,
    next_attempt_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    lease_until             TIMESTAMPTZ,
    last_error_code         VARCHAR(64),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at            TIMESTAMPTZ,
    CONSTRAINT pk_cs_timeout_ticket_summary_jobs
        PRIMARY KEY (tenant_id, ticket_id),
    CONSTRAINT fk_cs_timeout_ticket_summary_jobs_ticket
        FOREIGN KEY (tenant_id, ticket_id)
        REFERENCES customer_service.tickets (tenant_id, ticket_id)
        ON DELETE CASCADE,
    CONSTRAINT ck_cs_timeout_summary_status
        CHECK (status IN ('pending', 'completed', 'superseded')),
    CONSTRAINT ck_cs_timeout_summary_attempts
        CHECK (attempt_count >= 0)
);

CREATE INDEX IF NOT EXISTS idx_cs_timeout_summary_pending
    ON customer_service.timeout_ticket_summary_jobs (next_attempt_at, lease_until)
    WHERE status = 'pending';

COMMENT ON TABLE customer_service.timeout_ticket_summary_jobs IS
    '客服超时工单摘要持久任务；只存消息引用，处理终态后清除引用，失败按退避续跑。';
