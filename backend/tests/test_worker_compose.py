"""确认 control-plane Compose 中 Worker 使用独立命令和共享持久化卷。"""

from pathlib import Path


def test_control_plane_compose_declares_the_run_worker_service() -> None:
    compose = (
        Path(__file__).parents[2] / "deploy" / "control-plane" / "docker-compose.yml"
    ).read_text(encoding="utf-8")

    worker = compose.split("\n  worker:\n", maxsplit=1)
    assert len(worker) == 2
    worker_service = worker[1].split("\n  web:\n", maxsplit=1)[0]
    assert 'command: ["agent-platform-run-worker"]' in worker_service
    assert "AGENT_PLATFORM_ID: ${AGENT_PLATFORM_ID:-plt-local}" in worker_service
    assert "control_plane_objects:/var/lib/agent-platform" in worker_service
    assert "service_completed_successfully" in worker_service
    assert '"127.0.0.1:${HTTP_PORT:-8088}:8080"' not in worker_service


def test_workspace_provider_root_is_on_the_shared_worker_volume() -> None:
    compose = (
        Path(__file__).parents[2] / "deploy" / "control-plane" / "docker-compose.yml"
    ).read_text(encoding="utf-8")
    backend = compose.split("\n  backend:\n", maxsplit=1)[1].split("\n  worker:\n", maxsplit=1)[0]
    worker = compose.split("\n  worker:\n", maxsplit=1)[1].split("\n  approval-worker:\n", maxsplit=1)[0]
    assert "AGENT_PLATFORM_DATA_ROOT: /var/lib/agent-platform" in compose
    assert "control_plane_objects:/var/lib/agent-platform" in backend
    assert "control_plane_objects:/var/lib/agent-platform" in worker
    assert 'LocalWorkspaceProvider(data_root / "workspaces")' in (
        Path(__file__).parents[1] / "src" / "agent_platform" / "api" / "app.py"
    ).read_text(encoding="utf-8")


def test_control_plane_compose_declares_the_approval_action_worker_service() -> None:
    compose = (
        Path(__file__).parents[2] / "deploy" / "control-plane" / "docker-compose.yml"
    ).read_text(encoding="utf-8")

    approval_worker = compose.split("\n  approval-worker:\n", maxsplit=1)
    assert len(approval_worker) == 2
    service = approval_worker[1].split("\n  web:\n", maxsplit=1)[0]
    assert 'command: ["agent-platform-approval-worker"]' in service
    assert "AGENT_PLATFORM_TENANT_ID: ${AGENT_PLATFORM_TENANT_ID:-tenant-a}" in service
    assert "control_plane_objects:/var/lib/agent-platform" in service


def test_backend_image_includes_the_engine_neutral_harness_package() -> None:
    dockerfile = (
        Path(__file__).parents[2] / "deploy" / "control-plane" / "Dockerfile.backend"
    ).read_text(encoding="utf-8")

    assert "COPY harness-engine /app/harness-engine" in dockerfile
    assert "'/app/harness-engine[deepseek,mcp]'" in dockerfile


def test_compose_uses_one_deepseek_default_for_api_and_run_worker() -> None:
    root = Path(__file__).parents[2]
    compose = (root / "deploy" / "control-plane" / "docker-compose.yml").read_text(
        encoding="utf-8"
    )
    backend = compose.split("\n  backend:\n", maxsplit=1)[1].split("\n  worker:\n", maxsplit=1)[0]
    worker = compose.split("\n  worker:\n", maxsplit=1)[1].split("\n  approval-worker:\n", maxsplit=1)[0]
    environment_template = (root / "deploy" / "control-plane" / ".env.example").read_text(
        encoding="utf-8"
    )

    assert "AGENT_PLATFORM_RUNTIME_ENGINE: ${AGENT_PLATFORM_RUNTIME_ENGINE:-deepseek}" in backend
    assert "AGENT_PLATFORM_RUNTIME_ENGINE: ${AGENT_PLATFORM_RUNTIME_ENGINE:-deepseek}" in worker
    assert "AGENT_PLATFORM_RUNTIME_ENGINE=deepseek" in environment_template
    for variable, default in (
        ("AGENT_PLATFORM_DEEPSEEK_PROFILE", "sdk-minimal"),
        ("AGENT_PLATFORM_DEEPSEEK_PROVIDER", "deepseek-official"),
        ("AGENT_PLATFORM_DEEPSEEK_MODEL", "deepseek-v4-flash"),
    ):
        assignment = f"{variable}: ${{{variable}:-{default}}}"
        assert assignment in backend
        assert assignment in worker


def test_acceptance_overlay_selects_deepseek_for_api_and_worker() -> None:
    overlay = (
        Path(__file__).parents[2]
        / "deploy"
        / "control-plane"
        / "docker-compose.staffdeck-acceptance.yml"
    ).read_text(encoding="utf-8")
    backend = (
        overlay.split("\n  backend:\n", maxsplit=1)[1].split("\n  worker:\n", maxsplit=1)[0]
        if "\n  backend:\n" in overlay
        else ""
    )
    worker = (
        overlay.split("\n  worker:\n", maxsplit=1)[1].split("\n  approval-worker:\n", maxsplit=1)[0]
        if "\n  worker:\n" in overlay
        else ""
    )

    assert "AGENT_PLATFORM_RUNTIME_ENGINE: deepseek" in backend
    assert "AGENT_PLATFORM_RUNTIME_ENGINE: deepseek" in worker
