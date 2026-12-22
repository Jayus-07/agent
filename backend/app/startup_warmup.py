"""主模型启动预热调度。"""
import os
import threading
import time
from contextvars import Context
from uuid import uuid4

from backend.shared.logger import logger


def schedule_main_llm_warmup() -> None:
    """安排主模型首呼预热；可在隔离验收中明确关闭。"""
    if os.getenv("MAIN_LLM_WARMUP_ENABLED", "true").strip().lower() in {
        "0", "false", "no", "off",
    }:
        logger.info(
            "[Startup] 主模型预热已关闭（MAIN_LLM_WARMUP_ENABLED=false）",
        )
        return

    def _warm() -> None:
        # 等注册表/凭据装载完成（validate_settings 在同一 startup 阶段 await）
        time.sleep(5)
        try:
            from backend.core.request_context import RequestContext
            from backend.infra.llm import llm
            from backend.infra.llm.budget import (
                bind_request_budget,
                clear_request_budget,
            )

            # 启动探测使用独立系统会话和全局预算，不占用用户个人配额。
            request_id = f"startup-warmup:{uuid4().hex}"

            def _invoke():
                RequestContext(
                    session_id=request_id,
                    user_id="",
                    tenant_id="",
                ).bind()
                bind_request_budget(request_id)
                try:
                    return llm.invoke([("human", "预热：请回复 OK")])
                finally:
                    clear_request_budget()

            response = Context().run(_invoke)
            text = getattr(response, "content", "") or ""
            logger.info("[Startup] 主模型预热完成（%d 字符）", len(text))
        except Exception as exc:
            logger.warning(
                "[Startup] 主模型预热失败（不阻塞服务）: %s",
                type(exc).__name__,
            )

    threading.Thread(target=_warm, name="llm-warmup", daemon=True).start()
