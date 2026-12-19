"""Run 级模型 egress lease；长期 Secret 只留在 Worker 代理进程。"""

from __future__ import annotations

import http.client
import json
import re
import threading
import time
from urllib.parse import urlsplit

from agent_platform.domain.model_routes import ModelRouteSnapshot
from agent_platform.ports.sandbox_provider import (
    SandboxModelEgressRequest,
    SandboxModelEgressResponse,
)

_MAX_REQUEST_BYTES = 16 * 1024 * 1024
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")


class SandboxModelEgressLease:
    """绑定一个固定 ModelRoute 和限时 Secret，关闭后拒绝后续沙箱请求。"""

    def __init__(
        self,
        route: ModelRouteSnapshot,
        secret: str,
        *,
        timeout_seconds: int,
    ) -> None:
        parsed = urlsplit(route.endpoint)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Run ModelRoute endpoint is invalid for sandbox egress")
        if route.protocol not in {
            "openai-compatible",
            "openai-chat-completions",
            "openai-completions",
            "openai-responses",
            "anthropic-messages",
        }:
            raise ValueError("Run ModelRoute protocol is unsupported by sandbox egress")
        if "\x00" in secret:
            raise ValueError("sandbox egress credential is invalid")
        self._route = route
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._secret = secret
        self._expires_at = time.monotonic() + timeout_seconds
        self._closed = False
        self._lock = threading.Lock()
        self._connections: set[http.client.HTTPConnection] = set()
        self._request_count = 0
        self._last_status: int | None = None
        self._last_transport_error_type: str | None = None

    def forward(self, request: SandboxModelEgressRequest) -> SandboxModelEgressResponse:
        """将 loopback 请求转发到固定 endpoint，丢弃沙箱提供的 Authorization/Host。"""

        with self._lock:
            self._request_count += 1
            expired = self._closed or time.monotonic() >= self._expires_at
            if expired:
                self._revoke_locked()
                secret = ""
            else:
                secret = self._secret
        if expired:
            return self._error(request.request_id, 401, "Run model authorization expired")
        target = self._target_path(request)
        if target is None:
            return self._error(request.request_id, 404, "ModelRoute path is not allowed")
        if len(request.body) > _MAX_REQUEST_BYTES:
            return self._error(request.request_id, 413, "Model request exceeds size limit")
        try:
            body = json.loads(request.body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self._error(request.request_id, 400, "Model request is not valid JSON")
        if not isinstance(body, dict) or body.get("model") != self._route.model_id:
            return self._error(request.request_id, 403, "ModelRoute model does not match Run snapshot")

        remaining = self._expires_at - time.monotonic()
        if remaining <= 0:
            self.close()
            return self._error(request.request_id, 401, "Run model authorization expired")
        connection_type = http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
        connection = connection_type(self._host, self._port, timeout=max(0.1, min(60.0, remaining)))
        with self._lock:
            expired = self._closed or time.monotonic() >= self._expires_at
            if expired:
                self._revoke_locked()
            else:
                self._connections.add(connection)
        if expired:
            connection.close()
            return self._error(request.request_id, 401, "Run model authorization expired")
        headers = {
            "Content-Type": "application/json",
            "Accept": request.headers.get("accept", "application/json"),
            "Connection": "close",
        }
        if self._route.protocol == "anthropic-messages":
            if secret:
                headers["x-api-key"] = secret
            version = request.headers.get("anthropic-version")
            if version and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", version):
                headers["anthropic-version"] = version
        else:
            if secret:
                headers["Authorization"] = f"Bearer {secret}"
        try:
            connection.request("POST", target, body=request.body, headers=headers)
            upstream = connection.getresponse()
            response_body = upstream.read(_MAX_RESPONSE_BYTES + 1)
            if len(response_body) > _MAX_RESPONSE_BYTES:
                return self._error(request.request_id, 502, "Model response exceeds size limit")
            response_headers = {}
            content_type = upstream.getheader("Content-Type")
            if content_type and "\r" not in content_type and "\n" not in content_type:
                response_headers["content-type"] = content_type[:128]
            retry_after = upstream.getheader("Retry-After")
            if retry_after and retry_after.isdigit():
                response_headers["retry-after"] = retry_after[:8]
            request_id = next(
                (
                    upstream.getheader(name)
                    for name in ("x-request-id", "request-id", "openai-request-id", "anthropic-request-id")
                    if upstream.getheader(name) and _SAFE_REQUEST_ID.fullmatch(upstream.getheader(name) or "")
                ),
                None,
            )
            if request_id:
                response_headers["x-request-id"] = request_id
            response = SandboxModelEgressResponse(
                request.request_id,
                upstream.status,
                response_headers,
                response_body,
            )
            with self._lock:
                self._last_status = upstream.status
                self._last_transport_error_type = None
            return response
        except (OSError, http.client.HTTPException, TimeoutError) as error:
            error_type = type(error).__name__
            with self._lock:
                self._last_transport_error_type = (
                    error_type if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", error_type) else "Exception"
                )
            return self._error(request.request_id, 502, "ModelRoute request failed")
        finally:
            with self._lock:
                self._connections.discard(connection)
            connection.close()

    def close(self) -> None:
        """Run 返回或超时后撤销本次 egress 授权并丢弃进程内 Secret 引用。"""

        with self._lock:
            self._revoke_locked()

    def diagnostic_snapshot(self) -> dict[str, object]:
        """提供不含正文、路由地址或凭据的 Run 出站计数，供失败日志定位边界。"""

        with self._lock:
            return {
                "request_count": self._request_count,
                "last_http_status": self._last_status,
                "transport_error_type": self._last_transport_error_type,
            }

    def _revoke_locked(self) -> None:
        self._secret = ""
        self._closed = True
        connections = tuple(self._connections)
        self._connections.clear()
        for connection in connections:
            connection.close()

    def _target_path(self, request: SandboxModelEgressRequest) -> str | None:
        if request.method != "POST" or "?" in request.path or "#" in request.path:
            return None
        local_prefix = "/v1"
        if not request.path.startswith(local_prefix + "/"):
            return None
        suffix = request.path[len(local_prefix) :]
        expected_path = "/messages" if self._route.protocol == "anthropic-messages" else (
            "/responses" if self._route.protocol == "openai-responses" else "/chat/completions"
        )
        if suffix != expected_path:
            return None
        return self._base_path + suffix or "/"

    def _error(self, request_id: str, status: int, message: str) -> SandboxModelEgressResponse:
        with self._lock:
            self._last_status = status
        body = json.dumps(
            {"error": {"type": "sandbox_model_proxy_error", "message": message}},
            separators=(",", ":"),
        ).encode("utf-8")
        return SandboxModelEgressResponse(
            request_id,
            status,
            {"content-type": "application/json"},
            body,
        )
