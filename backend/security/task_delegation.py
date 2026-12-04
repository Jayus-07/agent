"""长任务的短期 MCP 用户委托凭证存取。"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from backend.security.delegated_token_context import (
    active_local_access_token_claims,
)

_MAX_TASK_TOKEN_SECONDS = 30 * 60


def store_task_subject_token(
    task_id: str,
    *,
    user_id: str,
    tenant_id: str,
    token: str,
) -> bool:
    """保存用户 JWT 的短期密文副本；令牌、身份或会话不匹配时不保存。"""
    claims = active_local_access_token_claims(
        token, user_id=user_id, tenant_id=tenant_id,
    )
    if claims is None:
        return False
    now = int(time.time())
    jwt_expires_at = int(claims.get("exp") or 0)
    expires_at = min(jwt_expires_at, now + _MAX_TASK_TOKEN_SECONDS)
    remaining = expires_at - now
    if remaining <= 0:
        return False

    from backend.services import task_service
    from backend.shared.crypto import encrypt_secret

    cipher = encrypt_secret(token)
    task_service.store_task_delegated_credential(
        task_id,
        user_id,
        str(tenant_id or "default"),
        cipher,
        datetime.fromtimestamp(expires_at, tz=timezone.utc),
    )
    return True


def refresh_task_subject_token(
    task_id: str,
    *,
    user_id: str,
    tenant_id: str,
    token: str,
) -> bool:
    """用户本人恢复暂停任务时，以新登录令牌更新任务委托凭证。"""
    claims = active_local_access_token_claims(
        token, user_id=user_id, tenant_id=tenant_id,
    )
    if claims is None:
        return False
    now = int(time.time())
    jwt_expires_at = int(claims.get("exp") or 0)
    expires_at = min(jwt_expires_at, now + _MAX_TASK_TOKEN_SECONDS)
    if expires_at <= now:
        return False

    from backend.services import task_service
    from backend.shared.crypto import encrypt_secret

    task_service.refresh_task_delegated_credential(
        task_id,
        user_id,
        str(tenant_id or "default"),
        encrypt_secret(token),
        datetime.fromtimestamp(expires_at, tz=timezone.utc),
    )
    return True


def load_task_subject_token(
    task_id: str,
    *,
    user_id: str,
    tenant_id: str,
) -> tuple[str, float]:
    """读取并复核任务凭证，返回令牌和不超过原 JWT 的剩余秒数。"""
    from backend.services import task_service

    try:
        stored = task_service.get_task_delegated_credential(
            task_id, user_id, str(tenant_id or "default"),
        )
    except Exception:
        return "", 0.0
    if stored is None:
        return "", 0.0

    token_cipher, stored_expiry = stored
    if not str(token_cipher or "").startswith("enc:"):
        return "", 0.0
    try:
        from backend.shared.crypto import decrypt_secret

        token = decrypt_secret(token_cipher)
    except Exception:
        return "", 0.0

    claims = active_local_access_token_claims(
        token, user_id=user_id, tenant_id=tenant_id,
    )
    if claims is None:
        return "", 0.0
    try:
        jwt_expiry = int(claims.get("exp") or 0)
        db_expiry = stored_expiry.timestamp()
    except (AttributeError, TypeError, ValueError, OverflowError):
        return "", 0.0
    remaining = min(
        jwt_expiry - time.time(), db_expiry - time.time(),
        _MAX_TASK_TOKEN_SECONDS,
    )
    if remaining <= 0:
        return "", 0.0
    return token, remaining


__all__ = [
    "load_task_subject_token",
    "refresh_task_subject_token",
    "store_task_subject_token",
]
