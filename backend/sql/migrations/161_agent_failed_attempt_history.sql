-- Memory DB: bounded display-only receipts for Agent conversation refresh.
ALTER TABLE public.chat_sessions
    ADD COLUMN IF NOT EXISTS failed_attempt_history JSONB;
