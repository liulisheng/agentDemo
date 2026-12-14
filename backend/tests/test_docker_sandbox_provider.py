from subprocess import CompletedProcess, TimeoutExpired

import pytest

from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy
from agent_platform.ports.sandbox_provider import (
    SandboxLaunchSpec,
    SandboxProviderState,
)
from agent_platform.ports.workspaces import SandboxProfile


class DockerCommandFake:
    def __init__(self):
        self.commands: list[tuple[str, ...]] = []
        self.state = "running"

    def __call__(self, args, *, timeout):
        del timeout
        command = tuple(args)
        self.commands.append(command)
        if command[1:3] == ("info", "--format"):
            return CompletedProcess(command, 0, stdout='{"runc":{},"runsc":{}}', stderr="")
        if command[1] == "create":
            return CompletedProcess(command, 0, stdout="a" * 64, stderr="")
        if command[1:3] == ("inspect", "--format"):
            return CompletedProcess(command, 0, stdout=self.state, stderr="")
        if command[1] == "stop":
            self.state = "exited"
            return CompletedProcess(command, 0, stdout="", stderr="")
        return CompletedProcess(command, 0, stdout="", stderr="")


def _spec(*, runtime_class="runsc", workspace_root=None, image=None):
    return SandboxLaunchSpec(
        platform_id="plt-local",
        tenant_id="tenant-a",
        sandbox_instance_id="a" * 26,
        run_id="b" * 26,
        policy=ExecutionIsolationPolicy(
            runtime_class=runtime_class,
            network_policy="default-deny",
        ),
        profile=SandboxProfile("sandbox-profile", cpu_limit=1, memory_mb=512),
        image_ref=image or "registry.local/worker@sha256:" + "c" * 64,
        workspace_root=workspace_root,
    )


def test_docker_provider_creates_restricted_digest_pinned_container():
    docker = DockerCommandFake()
    provider = DockerSandboxProvider(attested=True, runner=docker)

    availability = provider.availability("runsc")
    assert availability.state is SandboxProviderState.AVAILABLE
    handle = provider.create(_spec())

    create = next(command for command in docker.commands if command[1] == "create")
    assert handle.opaque_ref == "a" * 64
    assert "--read-only" in create
    assert "--cap-drop" in create and create[create.index("--cap-drop") + 1] == "ALL"
    assert "--network" in create and create[create.index("--network") + 1] == "none"
    assert "--security-opt" in create
    assert create[create.index("--runtime") + 1] == "runsc"
    assert "DSH_BIN=/opt/dsh/node_modules/.bin/dsh" in create
    assert "NARB_NATIVE_CACHE_DIR=/run/native-cache" in create
    assert not any("MYSQL_PASSWORD" in value or "MODEL_API_KEY" in value for value in create)

    provider.start(handle)
    assert provider.inspect(handle) is SandboxProviderState.RUNNING
    provider.stop(handle)
    assert provider.inspect(handle) is SandboxProviderState.STOPPED
    provider.destroy(handle)
    assert any(command[1:3] == ("rm", "--force") for command in docker.commands)


def test_docker_runtime_execution_requires_a_separate_runtime_attestation():
    provider = DockerSandboxProvider(attested=True, runner=DockerCommandFake())
    lifecycle = provider.availability("runc")
    assert lifecycle.state is SandboxProviderState.AVAILABLE
    assert lifecycle.capabilities.runtime_execution is False

    runtime_attested = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        runner=DockerCommandFake(),
    ).availability("runc")
    assert runtime_attested.state is SandboxProviderState.AVAILABLE
    assert runtime_attested.capabilities.runtime_execution is True


def test_docker_provider_uses_private_tmpfs_instead_of_host_workspace_mount(tmp_path):
    docker = DockerCommandFake()
    provider = DockerSandboxProvider(attested=True, runner=docker)
    workspace = tmp_path / "conversation-workspace"
    workspace.mkdir()

    provider.create(_spec(workspace_root=workspace))
    create = next(command for command in docker.commands if command[1] == "create")
    assert "--mount" not in create
    tmpfs_mounts = [
        create[index + 1]
        for index, value in enumerate(create[:-1])
        if value == "--tmpfs"
    ]
    assert any(mount.startswith("/tmp:") and "noexec" in mount for mount in tmpfs_mounts)
    assert any(mount.startswith("/runtime-home:") and "noexec" in mount for mount in tmpfs_mounts)
    assert any(mount.startswith("/run/native-cache:") and "exec" in mount for mount in tmpfs_mounts)
    assert any(mount.startswith("/workspace:") for mount in tmpfs_mounts)
    assert str(workspace) not in create
    assert "/var/run/docker.sock" not in create

    symlink = tmp_path / "workspace-link"
    symlink.symlink_to(workspace, target_is_directory=True)
    with pytest.raises(PermissionError, match="canonical real directory"):
        provider._validated_workspace_root(_spec(workspace_root=symlink))


def test_docker_provider_fails_closed_when_unattested_or_runtime_missing():
    unattested = DockerSandboxProvider(runner=DockerCommandFake())
    assert unattested.availability("runc").state is SandboxProviderState.UNAVAILABLE
    with pytest.raises(RuntimeError, match="SANDBOX_PROVIDER_UNAVAILABLE"):
        unattested.create(_spec(runtime_class="runc"))

    class MissingRunsc(DockerCommandFake):
        def __call__(self, args, *, timeout):
            result = super().__call__(args, timeout=timeout)
            if args[1:3] == ("info", "--format"):
                return CompletedProcess(args, 0, stdout='{"runc":{}}', stderr="")
            return result

    provider = DockerSandboxProvider(attested=True, runner=MissingRunsc())
    assert provider.availability("runsc").state is SandboxProviderState.UNAVAILABLE
    with pytest.raises(ValueError, match="pinned by sha256"):
        provider.create(_spec(runtime_class="runc", image="registry.local/worker:latest"))


def test_docker_provider_does_not_claim_unknown_state_is_stopped():
    class FailingDocker(DockerCommandFake):
        def __call__(self, args, *, timeout):
            if args[1:3] == ("inspect", "--format"):
                return CompletedProcess(args, 1, stdout="", stderr="daemon unavailable")
            return super().__call__(args, timeout=timeout)

    docker = FailingDocker()
    provider = DockerSandboxProvider(attested=True, runner=docker)
    handle = provider.create(_spec(runtime_class="runc"))
    assert provider.inspect(handle) is SandboxProviderState.UNKNOWN
    with pytest.raises(RuntimeError, match="STATE_UNKNOWN"):
        provider.stop(handle)


def test_docker_provider_reports_timeouts_and_idempotent_container_removal():
    class MissingContainerDocker(DockerCommandFake):
        def __call__(self, args, *, timeout):
            if args[1] == "rm":
                return CompletedProcess(args, 1, stdout="", stderr="Error: No such container")
            return super().__call__(args, timeout=timeout)

    provider = DockerSandboxProvider(attested=True, runner=MissingContainerDocker())
    handle = provider.create(_spec(runtime_class="runc"))
    provider.destroy(handle)
    provider.destroy(handle)

    def timed_out(*_args, **_kwargs):
        raise TimeoutExpired("docker info", 2)

    unavailable = DockerSandboxProvider(attested=True, runner=timed_out)
    assert unavailable.availability("runc").state is SandboxProviderState.UNAVAILABLE
    with pytest.raises(RuntimeError, match="SANDBOX_PROVIDER_UNAVAILABLE"):
        unavailable.create(_spec(runtime_class="runc"))
