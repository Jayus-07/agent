"""Deterministic zero-billing OpenAI-compatible stub for Travel P6 QA."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class StubHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length) if length > 0 else b""
        content = json.dumps(
            {
                "op": "update_item",
                "target_day": 2,
                "target_item_title": "蓝窗馆",
                "patch": {"start_time": "18:00"},
                "reason": "按用户要求将第二天蓝窗馆开始时间改为 18:00",
            },
            ensure_ascii=False,
        )
        payload = {
            "id": "chatcmpl-tv2qa-stub",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


if __name__ == "__main__":
    # 监听所有接口是为了让同一条 internal Docker 网络内的 app 容器可达；该网络不发布宿主端口。
    HTTPServer(("0.0.0.0", 18080), StubHandler).serve_forever()
