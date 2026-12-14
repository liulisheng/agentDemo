from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from agent_platform.adapters.sandbox.runtime_protocol import (
    SandboxRuntimeEnvelope,
    SandboxRuntimeProtocolError,
    decode_runtime_envelope,
    decode_runtime_request,
    decode_runtime_result,
    encode_runtime_envelope,
    encode_runtime_request,
    encode_runtime_result,
)
from agent_platform.adapters.sandbox.workspace import SandboxWorkspaceProvider
from agent_platform.domain.deployment_runtime import RuntimeOptions
from agent_platform.domain.execution import UsageRecord
from agent_platform.domain.mcp import McpProfileStatus, McpServerProfile
from agent_platform.domain.model_routes import ModelRouteSnapshot, SecretRef
from agent_platform.ports.runtime import (
    RuntimeCapabilities,
    RuntimeEmployeeContext,
    RuntimeEvent,
    RuntimeFailure,
    RuntimeMcpServer,
    RuntimeRequest,
    RuntimeResult,
    RuntimeSkillFile,
    RuntimeStatus,
    RuntimeToolDefinition,
)


def test_runtime_request_round_trip_preserves_typed_run_snapshot():
    skill_content = "只生成本地预览。"
    request = RuntimeRequest(
        run_id="run-1",
        session_ref="harness-session-1",
        prompt="生成配置预览",
        skill_instructions=("先检查输入",),
        allowed_tools=("echo",),
        workspace_ref="workspace-1",
        workspace_fencing_token=4,
        employee_context=RuntimeEmployeeContext(
            employee_id="employee-1",
            employee_version=2,
            system_prompt="只处理本地配置。",
            skill_refs=(("skill-1", 3),),
            skill_instructions=("保持兼容",),
            skill_files=(
                RuntimeSkillFile(
                    skill_id="skill-1",
                    skill_version=3,
                    path="SKILL.md",
                    content=skill_content,
                    content_sha256=hashlib.sha256(skill_content.encode()).hexdigest(),
                ),
            ),
            model_route_id="route-1",
        ),
        tool_definitions=(
            RuntimeToolDefinition(
                tool_id="tool-1",
                tool_version=1,
                name="echo",
                description="回显输入",
                input_schema={"type": "object", "required": ["text"]},
                risk_level="READ",
            ),
        ),
        harness_home_ref="harness-session:" + "a" * 64,
        mcp_servers=(
            RuntimeMcpServer(
                profile=McpServerProfile(
                    platform_id="platform-1",
                    tenant_id="tenant-1",
                    profile_id="mcp-1",
                    version=2,
                    name="本地工具",
                    transport="stdio",
                    command="python",
                    args=("-m", "test_server"),
                    working_directory_ref="env-path://tenant-1/MCP_CWD",
                    enabled_tool_names=("echo",),
                    tool_catalog_sha256="b" * 64,
                    environment_secret_refs={"API_KEY": "env://tenant-1/MCP_API_KEY"},
                    status=McpProfileStatus.ACTIVE,
                ),
                run_allowed_tool_names=("echo",),
                expected_tool_schema_sha256={"echo": "c" * 64},
            ),
        ),
        model_route_snapshot=ModelRouteSnapshot(
            tenant_id="tenant-1",
            route_id="route-1",
            route_version=4,
            route_alias="local",
            connection_id="connection-1",
            connection_version=2,
            provider_kind="openai-compatible",
            model_id="mock-model",
            protocol="openai-completions",
            endpoint="http://127.0.0.1:8001/v1",
            secret_ref=SecretRef("model-secret", scope="tenant", provider="environment"),
            parameters={"temperature": 0.1},
        ),
        runtime_options=RuntimeOptions.from_mapping({"timeout_seconds": 60}),
        metadata={"platform_id": "platform-1", "tenant_id": "tenant-1"},
        workspace_operations=("read", "edit"),
        workspace_allowed_extensions=(".md", ".txt"),
        workspace_max_file_bytes=2048,
        workspace_max_files=12,
        workspace_max_total_bytes=4096,
    )

    restored = decode_runtime_request(encode_runtime_request(request))

    assert restored == request
    assert restored.mcp_servers[0].profile.status is McpProfileStatus.ACTIVE
    assert restored.model_route_snapshot.secret_ref == request.model_route_snapshot.secret_ref


def test_runtime_protocol_rejects_unknown_fields_and_oversized_messages():
    payload = json.dumps(
        {
            "run_id": "run-1",
            "session_ref": None,
            "prompt": "x",
            "skill_instructions": [],
            "allowed_tools": [],
            "unexpected": "must fail closed",
        }
    ).encode()

    with pytest.raises(SandboxRuntimeProtocolError, match="未知字段"):
        decode_runtime_request(payload)
    with pytest.raises(SandboxRuntimeProtocolError, match="大小限制"):
        decode_runtime_request(b"{}", max_bytes=1)


def test_runtime_envelope_and_result_keep_secrets_out_of_repr_and_round_trip():
    route = ModelRouteSnapshot(
        tenant_id="tenant-1",
        route_id="route-2",
        route_version=1,
        route_alias="mock",
        connection_id="connection-2",
        connection_version=1,
        provider_kind="local-mock",
        model_id="mock-model",
        protocol="openai-completions",
        endpoint="http://127.0.0.1:18180/v1",
    )
    request = RuntimeRequest(
        run_id="run-2",
        session_ref=None,
        prompt="mock request",
        skill_instructions=(),
        allowed_tools=(),
        metadata={"tenant_id": "tenant-1"},
        model_route_snapshot=route,
    )
    envelope = SandboxRuntimeEnvelope(
        request=request,
        timeout_seconds=45,
        model_proxy_enabled=True,
    )
    wire = encode_runtime_envelope(envelope)
    assert b"secret_id" not in wire
    assert "secret_id" not in repr(envelope)
    assert decode_runtime_envelope(wire) == envelope

    with pytest.raises(ValueError, match="must not contain a model SecretRef"):
        SandboxRuntimeEnvelope(
            request=RuntimeRequest(
                run_id="run-secret",
                session_ref=None,
                prompt="x",
                skill_instructions=(),
                allowed_tools=(),
                model_route_snapshot=replace(
                    route,
                    secret_ref=SecretRef("long-lived-key", provider="environment"),
                ),
            ),
            model_proxy_enabled=True,
        )

    result = RuntimeResult(
        text="mock response",
        status=RuntimeStatus.SUCCEEDED,
        runtime_session_ref="session-2",
        runtime_result_ref="result-2",
        usage=UsageRecord(input_tokens=1, output_tokens=2, total_tokens=3),
        events=(RuntimeEvent("run_finished", "RESULT", {"status": "SUCCEEDED"}),),
        capabilities=RuntimeCapabilities(resume=True, tool_calls=True),
        failure=RuntimeFailure("MODEL_PROVIDER_ERROR", http_status=502),
    )

    assert decode_runtime_result(encode_runtime_result(result)) == result


def test_reused_sandbox_removes_workspaces_outside_the_current_authorization_set(tmp_path):
    provider = SandboxWorkspaceProvider(tmp_path / "workspace")
    root = tmp_path / "workspace"
    for workspace_id in ("a" * 26, "b" * 26, "c" * 26):
        (root / workspace_id).mkdir(parents=True)
        (root / workspace_id / "private.md").write_text(workspace_id)
    (root / ".leases").mkdir()
    (root / ".deleted").mkdir()
    (root / ".leases" / f"{'c' * 26}.json").write_text("stale lease")
    (root / ".deleted" / ("c" * 26)).mkdir()
    (root / ".deleted" / ("c" * 26) / "stale.json").write_text("stale tombstone")

    provider.retain_authorized_workspaces({"a" * 26, "b" * 26})

    assert (root / ("a" * 26) / "private.md").exists()
    assert (root / ("b" * 26) / "private.md").exists()
    assert not (root / ("c" * 26)).exists()
    assert not (root / ".leases" / f"{'c' * 26}.json").exists()
    assert not (root / ".deleted" / ("c" * 26)).exists()
