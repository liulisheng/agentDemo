from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent_platform.application.sandbox_model_egress import SandboxModelEgressLease
from agent_platform.domain.model_routes import ModelRouteSnapshot
from agent_platform.ports.sandbox_provider import SandboxModelEgressRequest


def test_run_model_egress_lease_injects_secret_on_worker_and_revokes_after_close():
    observed: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            observed.append(self.headers.get("Authorization", ""))
            self.rfile.read(int(self.headers.get("Content-Length", "0")))
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    secret = "worker-only-model-secret"
    route = ModelRouteSnapshot(
        tenant_id="tenant-egress",
        route_id="route-egress",
        route_version=1,
        route_alias="mock",
        connection_id="connection-egress",
        connection_version=1,
        provider_kind="local-mock",
        model_id="mock-model",
        protocol="openai-completions",
        endpoint=f"http://127.0.0.1:{server.server_port}/v1",
    )
    lease = SandboxModelEgressLease(route, secret, timeout_seconds=30)
    request = SandboxModelEgressRequest(
        request_id="model-call-1",
        method="POST",
        path="/v1/chat/completions",
        headers={"accept": "application/json", "authorization": "Bearer sandbox-dummy"},
        body=json.dumps({"model": "mock-model", "messages": []}).encode(),
    )
    try:
        denied_path = lease.forward(replace(request, path="/v1/models"))
        assert denied_path.status_code == 404
        denied_model = lease.forward(
            replace(request, body=json.dumps({"model": "attacker-model"}).encode())
        )
        assert denied_model.status_code == 403
        assert lease.diagnostic_snapshot() == {
            "request_count": 2,
            "last_http_status": 403,
            "transport_error_type": None,
        }
        assert observed == []

        response = lease.forward(request)
        assert response.status_code == 200
        assert lease.diagnostic_snapshot()["last_http_status"] == 200
        assert observed == [f"Bearer {secret}"]

        lease.close()
        revoked = lease.forward(request)
        assert revoked.status_code == 401
        assert lease.diagnostic_snapshot()["request_count"] == 4
        assert lease.diagnostic_snapshot()["last_http_status"] == 401
        assert observed == [f"Bearer {secret}"]

        expiring = SandboxModelEgressLease(route, secret, timeout_seconds=1)
        time.sleep(1.05)
        expired = expiring.forward(request)
        assert expired.status_code == 401
        assert observed == [f"Bearer {secret}"]
        expiring.close()
    finally:
        lease.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)
