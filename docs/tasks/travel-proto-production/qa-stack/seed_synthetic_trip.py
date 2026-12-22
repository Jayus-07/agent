"""Create synthetic owner (via normal register/login) and 2-day synthetic Trip via normal APISIX API."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid


def _loopback_base(raw: str) -> str:
    """造数脚本只访问本机 QA 栈发布的回环 APISIX 端口：仅接受 http 且主机为回环地址。"""
    parsed = urllib.parse.urlsplit(raw)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise SystemExit("TV2QA_APISIX_URL 必须是 http://127.0.0.1:<port> 形式的回环地址")
    return f"{parsed.scheme}://{parsed.netloc}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """回环入口不应跳转；跟随重定向可能把合成凭据带到其他地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, D401
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _req(url: str, method: str, body: dict | None = None, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _OPENER.open(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def main() -> int:
    base = _loopback_base(os.environ.get("TV2QA_APISIX_URL", "http://127.0.0.1:29080"))
    username = os.environ["TV2QA_OWNER_USERNAME"]
    password = os.environ["TV2QA_OWNER_PASSWORD"]

    status, reg = _req(f"{base}/api/auth/register", "POST", {"username": username, "password": password})
    if status not in (200, 201, 409):
        print(json.dumps({"error": "register_failed", "status": status, "body": reg}, ensure_ascii=False))
        return 1

    status, login = _req(f"{base}/api/auth/login", "POST", {"username": username, "password": password})
    token = login.get("access_token")
    if status != 200 or not token:
        print(json.dumps({"error": "login_failed", "status": status}, ensure_ascii=False))
        return 1

    trip_payload = {
        "title": "合成验收两日行程-蓝窗馆",
        "destination": "杭州",
        "days_count": 2,
        "document": {
            "title": "合成验收两日行程-蓝窗馆",
            "destination": "杭州",
            "days": [
                {
                    "day_index": 1,
                    "title": "第一天 · 西湖线",
                    "items": [
                        {"title": "断桥残雪", "kind": "attraction", "start_time": "09:00", "duration_min": 90, "locked": False}
                    ],
                },
                {
                    "day_index": 2,
                    "title": "第二天 · 蓝窗馆",
                    "items": [
                        {"title": "蓝窗馆", "kind": "attraction", "start_time": "14:00", "duration_min": 90, "locked": False}
                    ],
                },
            ],
        },
    }
    status, created = _req(
        f"{base}/api/travel/v2/trips",
        "POST",
        trip_payload,
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": f"tv2qa-seed-{uuid.uuid4()}"},
    )
    if status not in (200, 201):
        print(json.dumps({"error": "create_trip_failed", "status": status, "body": created}, ensure_ascii=False))
        return 1

    trip = created.get("trip") or created
    print(json.dumps({"trip_id": trip.get("trip_id"), "revision": trip.get("revision"), "owner": username}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
