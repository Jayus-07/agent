-- 普通 AI 改稿先保存为可恢复草案，显式确认后才写入 Revision。
ALTER TABLE travel_v2.ai_edit_requests
    DROP CONSTRAINT IF EXISTS chk_travel_v2_ai_edit_request_status;

ALTER TABLE travel_v2.ai_edit_requests
    ADD CONSTRAINT chk_travel_v2_ai_edit_request_status
    CHECK (status IN (
        'processing', 'succeeded', 'read_only', 'clarify', 'unsupported',
        'failed', 'unknown', 'pending_resolution', 'pending_confirmation',
        'cancelled', 'expired'
    ));
