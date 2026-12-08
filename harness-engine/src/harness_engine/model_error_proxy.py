"""固定模型端点的本机透传代理，只截取可公开的失败元数据。"""

from __future__ import annotations

import json
import re
import secrets
import threading
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .core import ProviderFailure

_SAFE_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "host",
    }
)
_MAX_CAPTURE_BYTES = 64 * 1024
_IO_CHUNK_BYTES = 64 * 1024


def _safe_provider_code(body_prefix: bytes) -> str | None:
    """只读取 JSON 中的 code/type 标识，不返回错误正文或 message。"""

    try:
        payload = json.loads(body_prefix.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    candidates = (
        error.get("code") if isinstance(error, dict) else None,
        error.get("type") if isinstance(error, dict) else None,
        payload.get("code"),
    )
    return next(
        (value for value in candidates if isinstance(value, str) and _SAFE_CODE.fullmatch(value)),
        None,
    )


def _safe_request_id(headers: Any) -> str | None:
    """从常见响应头中提取安全 request id，不读取其他头部值。"""

    for name in ("x-request-id", "request-id", "openai-request-id", "anthropic-request-id"):
        value = headers.get(name)
        if isinstance(value, str) and _SAFE_REQUEST_ID.fullmatch(value):
            return value
    return None


class ModelErrorCaptureProxy:
    """为一个 ModelRoute 建立只监听回环地址的短生命周期透传代理。

    上游 URL 在创建时固定，HTTP 请求不能改变目标主机。代理仅在内存保留最近一次
    失败的状态码、错误 code 和 request id；请求正文、响应正文和授权头不会保存。
    """

    def __init__(self, upstream_endpoint: str, *, timeout_seconds: float = 300) -> None:
        parsed = urlsplit(upstream_endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("模型 endpoint 必须是 HTTP 或 HTTPS URL")
        if parsed.username is not None or parsed.password is not None or parsed.fragment:
            raise ValueError("模型 endpoint 不得在 URL 中包含凭据或 fragment")
        try:
            port = parsed.port
        except ValueError as error:
            raise ValueError("模型 endpoint 端口无效") from error
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = port or (443 if parsed.scheme == "https" else 80)
        self._base_path = parsed.path.rstrip("/")
        self._fixed_query = parsed.query
        self._timeout_seconds = timeout_seconds
        self._token_path = f"/__model_error_capture__/{secrets.token_urlsafe(24)}"
        self._failure: ProviderFailure | None = None
        self._failure_lock = threading.Lock()
        self._closed = False

        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                owner._relay(self)

            def do_HEAD(self) -> None:
                owner._relay(self)

            def do_POST(self) -> None:
                owner._relay(self)

            def do_PUT(self) -> None:
                owner._relay(self)

            def do_PATCH(self) -> None:
                owner._relay(self)

            def do_DELETE(self) -> None:
                owner._relay(self)

            def do_OPTIONS(self) -> None:
                owner._relay(self)

            def log_message(self, _format: str, *_args: object) -> None:
                # 请求头、URL 和 provider 响应不得出现在标准日志中。
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="model-error-capture-proxy",
            daemon=True,
        )
        self._thread.start()
        local_path = self._token_path + self._base_path
        self.endpoint = urlunsplit(
            ("http", f"127.0.0.1:{self._server.server_port}", local_path, "", "")
        )

    @property
    def failure(self) -> ProviderFailure | None:
        """返回当前 Run 最近一次未被成功响应清除的安全失败摘要。"""

        with self._failure_lock:
            return self._failure

    def reset_failure(self) -> None:
        """在新模型 Turn 开始前清除先前请求的失败摘要。"""

        with self._failure_lock:
            self._failure = None

    def close(self) -> None:
        """关闭本机监听和请求线程，避免 Run 结束后遗留端口。"""

        if self._closed:
            return
        self._closed = True
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)

    def _record_response_failure(self, status: int, headers: Any, body_prefix: bytes) -> None:
        failure = None
        if 400 <= status <= 599:
            failure = ProviderFailure(
                http_status=status,
                provider_error_code=_safe_provider_code(body_prefix),
                provider_request_id=_safe_request_id(headers),
            )
        with self._failure_lock:
            self._failure = failure

    def _relay(self, handler: BaseHTTPRequestHandler) -> None:
        if self._closed:
            self._respond_error(handler, 503, "model error capture proxy is closed")
            return
        try:
            parts = urlsplit(handler.path)
            if not self._valid_proxy_path(parts.path):
                self._respond_error(handler, 404, "not found")
                return
            transfer_encoding = (handler.headers.get("Transfer-Encoding") or "").strip().lower()
            chunked_request = transfer_encoding == "chunked"
            if transfer_encoding and not chunked_request:
                self._respond_error(handler, 501, "chunked model requests are unsupported")
                return
            if chunked_request and handler.headers.get("Content-Length") is not None:
                self._respond_error(handler, 400, "ambiguous model request length")
                return
            try:
                content_length = int(handler.headers.get("Content-Length", "0"))
            except ValueError:
                self._respond_error(handler, 400, "invalid content length")
                return
            if content_length < 0:
                self._respond_error(handler, 400, "invalid content length")
                return
            upstream_path = parts.path[len(self._token_path) :] or "/"
            query = parts.query
            if self._fixed_query and self._fixed_query not in query:
                query = f"{query}&{self._fixed_query}" if query else self._fixed_query
            target = f"{upstream_path}?{query}" if query else upstream_path
            connection_type = HTTPSConnection if self._scheme == "https" else HTTPConnection
            connection = connection_type(self._host, self._port, timeout=self._timeout_seconds)
            try:
                connection.putrequest(handler.command, target, skip_accept_encoding=True)
                connection_tokens = {
                    item.strip().lower()
                    for value in handler.headers.get_all("Connection", [])
                    for item in value.split(",")
                    if item.strip()
                }
                for name, value in handler.headers.items():
                    lowered = name.lower()
                    if lowered in _HOP_BY_HOP or lowered in connection_tokens or lowered == "content-length":
                        continue
                    if lowered == "accept-encoding":
                        continue
                    connection.putheader(name, value)
                connection.putheader("Accept-Encoding", "identity")
                connection.putheader("Connection", "close")
                if chunked_request:
                    connection.putheader("Transfer-Encoding", "chunked")
                elif content_length or handler.headers.get("Content-Length") is not None:
                    connection.putheader("Content-Length", str(content_length))
                connection.endheaders()
                if chunked_request:
                    self._forward_chunked_request(handler.rfile, connection)
                else:
                    remaining = content_length
                    while remaining:
                        chunk = handler.rfile.read(min(_IO_CHUNK_BYTES, remaining))
                        if not chunk:
                            raise ConnectionError("incomplete model request body")
                        connection.send(chunk)
                        remaining -= len(chunk)
                response = connection.getresponse()
                self._forward_response(handler, response)
            finally:
                connection.close()
        except Exception:  # noqa: BLE001 - never expose provider/request details to DSH or logs
            # 不向 DSH 或日志返回异常正文、host 或 request headers。
            if not getattr(handler, "_model_proxy_headers_sent", False):
                self._respond_error(handler, 502, "model route request failed")
            handler.close_connection = True

    def _valid_proxy_path(self, path: str) -> bool:
        if not path.startswith(self._token_path):
            return False
        suffix = path[len(self._token_path) :]
        return not (
            self._base_path
            and suffix != self._base_path
            and not suffix.startswith(self._base_path + "/")
        )

    @staticmethod
    def _forward_chunked_request(reader: Any, connection: Any) -> None:
        """解析并重新编码 chunked 请求体，不在内存中聚合模型输入。"""

        while True:
            size_line = reader.readline(8192)
            if not size_line.endswith(b"\r\n"):
                raise ConnectionError("invalid model request chunk framing")
            size_token = size_line[:-2].split(b";", 1)[0].strip()
            try:
                chunk_size = int(size_token, 16)
            except ValueError as error:
                raise ConnectionError("invalid model request chunk size") from error
            if chunk_size < 0:
                raise ConnectionError("invalid model request chunk size")
            if chunk_size == 0:
                trailer_size = 0
                while True:
                    trailer = reader.readline(8192)
                    trailer_size += len(trailer)
                    if trailer_size > 64 * 1024 or not trailer.endswith(b"\r\n"):
                        raise ConnectionError("invalid model request trailers")
                    if trailer == b"\r\n":
                        break
                    if b":" not in trailer:
                        raise ConnectionError("invalid model request trailers")
                connection.send(b"0\r\n\r\n")
                return

            connection.send(f"{chunk_size:X}\r\n".encode("ascii"))
            remaining = chunk_size
            while remaining:
                chunk = reader.read(min(_IO_CHUNK_BYTES, remaining))
                if not chunk:
                    raise ConnectionError("incomplete model request chunk")
                connection.send(chunk)
                remaining -= len(chunk)
            if reader.read(2) != b"\r\n":
                raise ConnectionError("invalid model request chunk terminator")
            connection.send(b"\r\n")

    def _forward_response(self, handler: BaseHTTPRequestHandler, response: Any) -> None:
        status = int(response.status)
        headers = response.getheaders()
        prefix = response.read(_MAX_CAPTURE_BYTES) if status >= 400 else b""
        # 先记录状态与错误 code，再把失败响应交给 DSH，避免 Run 完成和诊断写入竞态。
        self._record_response_failure(status, response.headers, prefix)
        handler.send_response(status)
        for name, value in headers:
            lowered = name.lower()
            if lowered in _HOP_BY_HOP:
                continue
            if 300 <= status < 400 and lowered == "location":
                # 不允许 DSH 绕过固定上游或把授权头跟随到另一个 host。
                continue
            handler.send_header(name, value)
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler._model_proxy_headers_sent = True
        try:
            if handler.command != "HEAD" and prefix:
                handler.wfile.write(prefix)
                handler.wfile.flush()
            if handler.command != "HEAD":
                while True:
                    chunk = response.read(_IO_CHUNK_BYTES)
                    if not chunk:
                        break
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
        finally:
            handler.close_connection = True

    @staticmethod
    def _respond_error(handler: BaseHTTPRequestHandler, status: int, message: str) -> None:
        body = json.dumps({"error": {"message": message}}).encode("utf-8")
        try:
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler._model_proxy_headers_sent = True
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        handler.close_connection = True
