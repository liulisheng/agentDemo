"""沙箱 loopback HTTP 入口；模型请求经 Runtime IPC 回到持有凭据的 Worker。"""

from __future__ import annotations

import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from secrets import token_urlsafe

from agent_platform.adapters.sandbox.runtime_protocol import (
    decode_model_egress_response,
    encode_model_egress_request,
    read_runtime_frame,
    write_runtime_frame,
)
from agent_platform.ports.sandbox_provider import (
    SandboxModelEgressRequest,
    SandboxModelEgressResponse,
)

_MAX_BODY_BYTES = 16 * 1024 * 1024


class SandboxModelRelay:
    """Provider pipe 的并发 request/response 多路复用器，不持有任何模型凭据。"""

    def __init__(self, stdin, stdout) -> None:
        self._stdin = stdin
        self._stdout = stdout
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._pending: dict[str, tuple[threading.Event, list[object]]] = {}
        self._outgoing: queue.Queue[SandboxModelEgressRequest | None] = queue.Queue()
        self._closed = threading.Event()
        self._reader = threading.Thread(target=self._read_responses, daemon=True)
        self._writer = threading.Thread(target=self._write_requests, daemon=True)
        self._reader.start()
        self._writer.start()

    def forward(self, method: str, path: str, headers: dict[str, str], body: bytes) -> SandboxModelEgressResponse:
        """将一次 loopback HTTP 请求挂到唯一 Runtime IPC 会话。"""

        if self._closed.is_set() or len(body) > _MAX_BODY_BYTES:
            return self._error_response("Sandbox 模型代理已关闭或请求过大")
        request_id = token_urlsafe(18).replace("-", "_")
        event = threading.Event()
        result: list[object] = []
        with self._lock:
            if self._closed.is_set():
                return self._error_response("Sandbox 模型代理已关闭")
            self._pending[request_id] = (event, result)
        self._outgoing.put(
            SandboxModelEgressRequest(request_id, method, path, headers, body)
        )
        if not event.wait(300):
            with self._lock:
                self._pending.pop(request_id, None)
            return self._error_response("Sandbox 模型代理等待超时")
        response = result[0]
        if isinstance(response, SandboxModelEgressResponse):
            return response
        return self._error_response("Sandbox 模型代理响应无效")

    def close(self) -> None:
        """关闭 Provider IPC 后拒绝并唤醒所有正在等待的 loopback 请求。"""

        self._closed.set()
        self._outgoing.put(None)
        with self._lock:
            pending = tuple(self._pending.values())
            self._pending.clear()
        for event, result in pending:
            result.append(self._error_response("Sandbox 模型代理已关闭"))
            event.set()

    def _write_requests(self) -> None:
        while not self._closed.is_set():
            request = self._outgoing.get()
            if request is None:
                return
            try:
                frame = encode_model_egress_request(request)
                with self._write_lock:
                    write_runtime_frame(self._stdout, b"E", frame)
            except Exception:  # noqa: BLE001 — 管道故障不记录模型请求正文
                self.close()
                return

    def _read_responses(self) -> None:
        while not self._closed.is_set():
            try:
                frame_type, frame = read_runtime_frame(self._stdin, max_bytes=32 * 1024 * 1024)
                if frame_type != b"R":
                    self.close()
                    return
                response = decode_model_egress_response(frame)
            except Exception:  # noqa: BLE001 — EOF/解码错误不记录模型响应正文
                self.close()
                return
            with self._lock:
                pending = self._pending.pop(response.request_id, None)
            if pending is not None:
                event, result = pending
                result.append(response)
                event.set()

    @staticmethod
    def _error_response(message: str) -> SandboxModelEgressResponse:
        body = json.dumps(
            {"error": {"type": "sandbox_model_proxy_error", "message": message}},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        return SandboxModelEgressResponse(
            request_id="proxy-error",
            status_code=502,
            headers={"content-type": "application/json"},
            body=body,
        )


class SandboxModelRelayServer:
    """只绑定容器 loopback 的模型 HTTP 代理，不接受租户自选上游地址。"""

    def __init__(self, relay: SandboxModelRelay) -> None:
        self._relay = relay
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self.send_error(400)
                    return
                if size < 0 or size > _MAX_BODY_BYTES:
                    self.send_error(413)
                    return
                body = self.rfile.read(size)
                if len(body) != size:
                    self.send_error(400)
                    return
                safe_headers = {
                    name.lower(): value
                    for name in ("content-type", "accept", "anthropic-version")
                    if (value := self.headers.get(name)) is not None
                }
                response = owner._relay.forward("POST", self.path, safe_headers, body)
                self.send_response(response.status_code)
                for name, value in response.headers.items():
                    if name.lower() in {"content-type", "retry-after", "x-request-id"}:
                        self.send_header(name, value)
                self.send_header("Content-Length", str(len(response.body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(response.body)

            def log_message(self, _format: str, *_args: object) -> None:
                # URL、请求头和模型正文不能进入容器日志。
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def endpoint(self) -> str:
        """返回 Harness 使用的容器内 loopback base URL。"""

        return f"http://127.0.0.1:{self._server.server_port}/v1"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=1)


__all__ = ["SandboxModelRelay", "SandboxModelRelayServer"]
