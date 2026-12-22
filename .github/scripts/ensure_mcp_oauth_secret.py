"""首次部署时，为项目本地 MCP OAuth 检查生成独立服务密钥。"""
from __future__ import annotations

import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

from dotenv import dotenv_values

_SECRET_KEY = "MCP_OAUTH_CLIENT_SECRET"
_ASSIGNMENT = re.compile(rb"^\s*(?:export\s+)?MCP_OAUTH_CLIENT_SECRET\s*=")


def ensure_mcp_oauth_secret(path: Path) -> bool:
    """只在值为空时生成密钥，并确保环境文件保持私有权限。"""
    if not path.is_file() or path.is_symlink():
        raise ValueError("production environment file must be a regular file")

    original = path.read_bytes()
    lines = original.splitlines(keepends=True)
    matches = [index for index, line in enumerate(lines) if _ASSIGNMENT.match(line)]
    if len(matches) > 1:
        raise ValueError("production environment file has duplicate MCP OAuth secret keys")

    values = dotenv_values(path)
    if (values.get(_SECRET_KEY) or "").strip():
        if os.name == "posix":
            os.chmod(path, 0o600)
        return False

    jwt_secret = (values.get("JWT_SECRET") or "").strip()
    secret = secrets.token_urlsafe(48)
    while secret == jwt_secret:
        secret = secrets.token_urlsafe(48)

    secret_line = f"{_SECRET_KEY}={secret}".encode("ascii")
    if matches:
        index = matches[0]
        old_line = lines[index]
        ending = b"\r\n" if old_line.endswith(b"\r\n") else (
            b"\n" if old_line.endswith(b"\n") else b""
        )
        prefix = _ASSIGNMENT.match(old_line).group(0)
        lines[index] = prefix + secret.encode("ascii") + ending
        updated = b"".join(lines)
    else:
        ending = b"\r\n" if b"\r\n" in original else b"\n"
        separator = b"" if not original or original.endswith((b"\n", b"\r")) else ending
        updated = original + separator + secret_line + ending

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as temporary_file:
            temporary_file.write(updated)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_name, path)
        if os.name == "posix":
            os.chmod(path, 0o600)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return True


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: ensure_mcp_oauth_secret.py <env-file>", file=sys.stderr)
        return 2
    try:
        created = ensure_mcp_oauth_secret(Path(sys.argv[1]))
    except (OSError, ValueError) as exc:
        print(f"[mcp oauth] could not prepare service secret: {exc}", file=sys.stderr)
        return 1
    print(
        "[mcp oauth] service secret created in production env file"
        if created else "[mcp oauth] service secret is already configured"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
