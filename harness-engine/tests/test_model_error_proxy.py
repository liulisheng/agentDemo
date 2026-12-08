from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from harness_engine.model_error_proxy import ModelErrorCaptureProxy


class _ProviderHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        self.server.received_path = self.path
        self.server.received_authorization = self.headers.get("Authorization")
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = bytearray()
            while True:
                size_line = self.rfile.readline()
                size = int(size_line.split(b";", 1)[0].strip(), 16)
                if size == 0:
                    while self.rfile.readline() != b"\r\n":
                        pass
                    break
                chunks.extend(self.rfile.read(size))
                self.rfile.read(2)
            self.server.received_body = bytes(chunks)
        else:
            length = int(self.headers.get("Content-Length", "0"))
            self.server.received_body = self.rfile.read(length)
        body = self.server.response_body
        self.send_response(self.server.response_status)
        self.send_header("Content-Type", self.server.response_content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.server.request_id is not None:
            self.send_header("X-Request-Id", self.server.request_id)
        if self.server.response_location is not None:
            self.send_header("Location", self.server.response_location)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


@pytest.fixture
def provider_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProviderHandler)
    server.response_status = 503
    server.response_content_type = "application/json"
    server.response_body = json.dumps(
        {
            "error": {
                "type": "server_error",
                "code": "server_is_overloaded",
                "message": "private provider detail must not be captured",
            }
        }
    ).encode()
    server.request_id = "req-safe-123"
    server.response_location = None
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(url: str, *, authorization: str = "Bearer test-secret") -> tuple[int, bytes]:
    request = urllib.request.Request(
        url,
        data=b'{"prompt":"safe test"}',
        headers={"Authorization": authorization, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _chunked_request(url: str) -> tuple[int, bytes]:
    parts = urlsplit(url)
    connection = HTTPConnection(parts.hostname, parts.port, timeout=3)
    connection.putrequest("POST", parts.path)
    connection.putheader("Authorization", "Bearer test-secret")
    connection.putheader("Content-Type", "application/json")
    connection.putheader("Transfer-Encoding", "chunked")
    connection.endheaders()
    for chunk in (b'{"prompt":', b'"chunked"}'):
        connection.send(f"{len(chunk):X}\r\n".encode("ascii"))
        connection.send(chunk + b"\r\n")
    connection.send(b"0\r\n\r\n")
    response = connection.getresponse()
    body = response.read()
    status = response.status
    connection.close()
    return status, body


def test_proxy_forwards_http_503_and_captures_only_safe_error_fields(provider_server) -> None:
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, body = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 503
        assert json.loads(body)["error"]["code"] == "server_is_overloaded"
        assert provider_server.received_path == "/v1/chat/completions"
        assert provider_server.received_authorization == "Bearer test-secret"
        assert proxy.failure.http_status == 503
        assert proxy.failure.provider_error_code == "server_is_overloaded"
        assert proxy.failure.provider_request_id == "req-safe-123"
        assert "test-secret" not in repr(proxy.failure)
        assert "private provider detail" not in repr(proxy.failure)
    finally:
        proxy.close()


def test_proxy_clears_old_failure_after_successful_response(provider_server) -> None:
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, _ = _request(f"{proxy.endpoint}/chat/completions")
        assert status == 503
        assert proxy.failure is not None

        provider_server.response_status = 200
        provider_server.response_body = b'{"choices":[]}'
        status, _ = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 200
        assert proxy.failure is None
    finally:
        proxy.close()


def test_proxy_keeps_http_status_when_error_body_is_not_json(provider_server) -> None:
    provider_server.response_body = b"private upstream diagnostic"
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, _ = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 503
        assert proxy.failure is not None
        assert proxy.failure.http_status == 503
        assert proxy.failure.provider_error_code is None
        assert "private upstream diagnostic" not in repr(proxy.failure)
    finally:
        proxy.close()


def test_proxy_preserves_streamed_event_response(provider_server) -> None:
    provider_server.response_status = 200
    provider_server.response_content_type = "text/event-stream"
    provider_server.response_body = (
        b'data: {"choices":[{"delta":{"content":"25"}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, body = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 200
        assert body == provider_server.response_body
        assert proxy.failure is None
    finally:
        proxy.close()


def test_proxy_forwards_chunked_model_requests(provider_server) -> None:
    provider_server.response_status = 200
    provider_server.response_body = b'{"choices":[]}'
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, _ = _chunked_request(f"{proxy.endpoint}/chat/completions")

        assert status == 200
        assert provider_server.received_path == "/v1/chat/completions"
        assert provider_server.received_body == b'{"prompt":"chunked"}'
        assert provider_server.received_authorization == "Bearer test-secret"
        assert proxy.failure is None
    finally:
        proxy.close()


@pytest.mark.parametrize("unsafe_code", ["provider error with spaces", "x" * 80, "Bearer secret"])
def test_proxy_omits_untrusted_provider_code(provider_server, unsafe_code: str) -> None:
    provider_server.response_body = json.dumps(
        {"error": {"code": unsafe_code, "message": "do not persist"}}
    ).encode()
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        status, _ = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 503
        assert proxy.failure is not None
        assert proxy.failure.provider_error_code is None
        assert "do not persist" not in repr(proxy.failure)
        assert "Bearer secret" not in repr(proxy.failure)
    finally:
        proxy.close()


def test_proxy_rejects_request_without_run_token(provider_server) -> None:
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        parts = urlsplit(proxy.endpoint)
        status, _ = _request(f"{parts.scheme}://{parts.netloc}/v1/chat/completions")

        assert status == 404
        assert not hasattr(provider_server, "received_path")
        assert proxy.failure is None
    finally:
        proxy.close()


def test_proxy_does_not_infer_http_status_when_upstream_is_unreachable() -> None:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        unused_port = reservation.getsockname()[1]
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{unused_port}/v1", timeout_seconds=1
    )
    try:
        status, body = _request(f"{proxy.endpoint}/chat/completions")

        assert status == 502
        assert b"model route request failed" in body
        assert proxy.failure is None
    finally:
        proxy.close()


def test_proxy_close_stops_its_local_listener(provider_server) -> None:
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    proxy.close()

    assert proxy._closed is True
    assert proxy._thread.is_alive() is False


def test_proxy_does_not_forward_redirect_location_to_another_host(provider_server) -> None:
    provider_server.response_status = 302
    provider_server.response_location = "https://redirect.attacker.invalid/collect"
    proxy = ModelErrorCaptureProxy(
        f"http://127.0.0.1:{provider_server.server_port}/v1"
    )
    try:
        request = urllib.request.Request(
            f"{proxy.endpoint}/chat/completions",
            data=b"{}",
            headers={"Authorization": "Bearer test-secret"},
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=3)

        assert caught.value.code == 302
        assert caught.value.headers.get("Location") is None
        assert proxy.failure is None
    finally:
        proxy.close()
