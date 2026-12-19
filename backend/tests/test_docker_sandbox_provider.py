import os
from dataclasses import replace
from subprocess import CompletedProcess, TimeoutExpired

import pytest

from agent_platform.adapters.sandbox import docker as docker_module
from agent_platform.adapters.sandbox.docker import DockerSandboxProvider
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxProviderKind
from agent_platform.ports.sandbox_provider import SandboxLaunchSpec, SandboxProviderState
from agent_platform.ports.workspaces import SandboxProfile


class DockerCommandFake:
    def __init__(self):
        self.commands: list[tuple[str, ...]] = []
        self.states: dict[str, str] = {}
        self.labels: dict[str, dict[str, str]] = {}
        self.files: set[tuple[str, str]] = set()
        self.next_id = 1

    def __call__(self, args, *, timeout):
        del timeout
        command = tuple(args)
        self.commands.append(command)
        if command[1:3] == ("info", "--format"):
            return CompletedProcess(command, 0, stdout='{"runc":{},"runsc":{}}', stderr="")
        if command[1] == "create":
            container_id = f"{self.next_id:064x}"
            self.next_id += 1
            self.states[container_id] = "created"
            self.labels[container_id] = {
                key: value for key, value in (
                    entry.split("=", 1) for entry in command if entry.startswith("agent-platform.")
                )
            }
            return CompletedProcess(command, 0, stdout=container_id, stderr="")
        if command[1:3] == ("inspect", "--format"):
            container_id = command[-1]
            if self.states.get(container_id) == "missing":
                return CompletedProcess(command, 1, stdout="", stderr="Error: No such object")
            if ".Config.Labels" in command[3]:
                import json

                return CompletedProcess(command, 0, stdout=json.dumps(self.labels.get(container_id, {})), stderr="")
            if command[2] == "--format":
                return CompletedProcess(command, 0, stdout=self.states.get(container_id, "running"), stderr="")
        if command[1] in {"stop", "kill"}:
            self.states[command[-1]] = "exited"
            return CompletedProcess(command, 0, stdout="", stderr="")
        if command[1] == "start":
            self.states[command[-1]] = "running"
            return CompletedProcess(command, 0, stdout="", stderr="")
        if command[1] == "exec" and len(command) >= 5:
            container_id, operation = command[2], command[3]
            if operation == "touch":
                self.files.add((container_id, command[4]))
            elif operation == "test" and command[4] == "-f":
                path = command[5]
                return CompletedProcess(command, int((container_id, path) not in self.files), stdout="", stderr="")
            elif operation == "rm":
                for value in command[4:]:
                    self.files.discard((container_id, value))
        if command[1] == "rm":
            for container_id in command[2:]:
                self.states[container_id] = "missing"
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
    assert handle.opaque_ref == "0" * 63 + "1"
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
    assert lifecycle.capabilities.concurrent_isolated_execution is False

    runtime_attested = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        runner=DockerCommandFake(),
    ).availability("runc")
    assert runtime_attested.state is SandboxProviderState.AVAILABLE
    assert runtime_attested.capabilities.runtime_execution is True


def test_docker_provider_uses_managed_shared_volume_instead_of_host_workspace_mount(tmp_path):
    docker = DockerCommandFake()
    provider = DockerSandboxProvider(attested=True, runner=docker)
    workspace = tmp_path / "conversation-workspace"
    workspace.mkdir()

    provider.create(_spec(workspace_root=workspace))
    create = next(command for command in docker.commands if command[1] == "create")
    assert "--mount" in create
    assert any(command[1:3] == ("volume", "create") for command in docker.commands)
    assert "type=volume" in create[create.index("--mount") + 1]
    tmpfs_mounts = [
        create[index + 1]
        for index, value in enumerate(create[:-1])
        if value == "--tmpfs"
    ]
    assert any(mount.startswith("/tmp:") and "noexec" in mount for mount in tmpfs_mounts)
    assert any(mount.startswith("/runtime-home:") and "noexec" in mount for mount in tmpfs_mounts)
    assert any(mount.startswith("/run/native-cache:") and "exec" in mount for mount in tmpfs_mounts)
    assert not any(mount.startswith("/workspace:") for mount in tmpfs_mounts)
    assert str(workspace) not in create
    assert "/var/run/docker.sock" not in create

    symlink = tmp_path / "workspace-link"
    symlink.symlink_to(workspace, target_is_directory=True)
    with pytest.raises(PermissionError, match="canonical real directory"):
        provider._validated_workspace_root(_spec(workspace_root=symlink))


def test_docker_execution_slots_share_host_container_and_cancel_only_one_run():
    docker = DockerCommandFake()
    provider = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        concurrent_execution_attested=True,
        concurrent_workspace_access_attested=True,
        concurrent_max_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
        runner=docker,
    )
    host_spec = _spec(runtime_class="runc")
    host_spec = SandboxLaunchSpec(
        **{
            **{field: getattr(host_spec, field) for field in host_spec.__dataclass_fields__},
            "runtime_home_volume_id": "d" * 64,
            "host_pids_limit": 256,
        }
    )
    host = provider.create(host_spec)
    provider.start(host)
    spec = _spec(runtime_class="runc")
    spec = SandboxLaunchSpec(
        **{
            **{field: getattr(spec, field) for field in spec.__dataclass_fields__},
            "slot_cpu_limit_millis": 1000,
            "slot_memory_limit_mb": 512,
            "slot_pids_limit": 128,
            "runtime_home_id": "f" * 64,
        }
    )

    first = provider.start_execution_slot(host, spec, fencing_token=1)
    second_spec = SandboxLaunchSpec(
        **{
            **{field: getattr(spec, field) for field in spec.__dataclass_fields__},
            "run_id": "c" * 26,
            "runtime_home_id": "e" * 64,
        }
    )
    second = provider.start_execution_slot(host, second_spec, fencing_token=1)
    assert provider.inspect_execution_slot(first) is SandboxProviderState.RUNNING
    assert provider.inspect_execution_slot(second) is SandboxProviderState.RUNNING
    assert first.opaque_ref == second.opaque_ref == host.opaque_ref
    assert len([command for command in docker.commands if command[1] == "create"]) == 1
    host_create = next(command for command in docker.commands if command[1] == "create")
    assert host_create[host_create.index("--pids-limit") + 1] == "256"
    assert any(value == "type=volume,src=agent-sandbox-user-home-" + "d" * 64 + ",dst=/runtime-home,volume-nocopy" for value in host_create)
    runtime_home_volume = "agent-sandbox-user-home-" + "d" * 64
    assert any(
        command[1:3] == ("volume", "create") and runtime_home_volume in command
        for command in docker.commands
    )
    assert any(command[1:3] == ("exec", host.opaque_ref) and "touch" in command for command in docker.commands)

    provider.stop_execution_slot(first)

    assert provider.inspect_execution_slot(first) is SandboxProviderState.STOPPED
    provider.destroy_execution_slot(first)
    assert provider.inspect_execution_slot(first) is SandboxProviderState.STOPPED
    assert provider.inspect_execution_slot(second) is SandboxProviderState.RUNNING
    assert provider.inspect(host) is SandboxProviderState.RUNNING


def test_docker_execution_slot_persists_harness_home_across_same_session_runs(tmp_path):
    if os.environ.get("AGENT_PLATFORM_DOCKER_SANDBOX_TEST") != "1":
        pytest.skip("set AGENT_PLATFORM_DOCKER_SANDBOX_TEST=1 for local Docker runtime-home integration")
    image = os.environ.get("AGENT_PLATFORM_SANDBOX_TEST_IMAGE")
    if not image:
        pytest.skip("set AGENT_PLATFORM_SANDBOX_TEST_IMAGE to a locally available digest-pinned image")

    from agent_platform.domain.common import generate_database_id

    home_id = "a" * 64
    user_home_volume_id = "9" * 64
    instance_id = generate_database_id()
    provider = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        concurrent_execution_attested=True,
        concurrent_workspace_access_attested=True,
        concurrent_max_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
    )
    policy = ExecutionIsolationPolicy(
        provider_kind=SandboxProviderKind.DOCKER, reuse_scope="PER_USER", runtime_class="runc",
        network_policy="default-deny", cpu_limit_millis=1000, memory_limit_mb=512,
    )

    def spec(run_id: str) -> SandboxLaunchSpec:
        return SandboxLaunchSpec(
            platform_id="plt-local", tenant_id="tenant-a", sandbox_instance_id=instance_id,
            run_id=run_id, policy=policy,
            profile=SandboxProfile("session-home-volume-test", network_policy="default-deny", cpu_limit=1, memory_mb=512),
            image_ref=image, runtime_home_id=home_id, runtime_home_volume_id=user_home_volume_id,
            slot_cpu_limit_millis=1000, slot_memory_limit_mb=512, slot_pids_limit=128,
        )

    first_run, parallel_run, second_run = (
        generate_database_id(), generate_database_id(), generate_database_id(),
    )
    host = provider.create(spec(first_run))
    first_slot = parallel_slot = second_slot = None
    volume_name = provider._runtime_home_volume_name(user_home_volume_id)
    session_file = f"/runtime-home/sessions/{home_id}/resume-marker.txt"
    try:
        provider.start(host)
        first_slot = provider.start_execution_slot(host, spec(first_run), fencing_token=1)
        provider._call(
            "exec", first_slot.opaque_ref, "python", "-c",
            f"from pathlib import Path; p=Path({session_file!r}); p.parent.mkdir(parents=True, exist_ok=True); p.write_text('resume-ok')",
        )
        parallel_spec = replace(spec(parallel_run), runtime_home_id="b" * 64)
        parallel_slot = provider.start_execution_slot(host, parallel_spec, fencing_token=1)
        assert first_slot.opaque_ref == parallel_slot.opaque_ref == host.opaque_ref
        running_containers = provider._call(
            "ps", "--filter", "label=agent-platform.instance=" + instance_id,
            "--format", "{{.ID}}",
        ).splitlines()
        assert len(running_containers) == 1
        provider.stop_execution_slot(first_slot)
        provider.destroy_execution_slot(first_slot)
        first_slot = None
        assert provider.inspect_execution_slot(parallel_slot) is SandboxProviderState.RUNNING
        assert provider.inspect(host) is SandboxProviderState.RUNNING
        provider.stop_execution_slot(parallel_slot)
        provider.destroy_execution_slot(parallel_slot)
        parallel_slot = None

        second_slot = provider.start_execution_slot(host, spec(second_run), fencing_token=1)
        resumed = provider._call("exec", second_slot.opaque_ref, "cat", session_file)
        assert resumed == "resume-ok"
    finally:
        if first_slot is not None:
            provider.stop_execution_slot(first_slot)
            provider.destroy_execution_slot(first_slot)
        if parallel_slot is not None:
            provider.stop_execution_slot(parallel_slot)
            provider.destroy_execution_slot(parallel_slot)
        if second_slot is not None:
            provider.stop_execution_slot(second_slot)
            provider.destroy_execution_slot(second_slot)
        provider.stop(host)
        provider.destroy(host)
        provider._call("volume", "rm", "--force", volume_name)


def test_docker_slot_executes_only_fixed_runtime_entrypoint(monkeypatch):
    docker = DockerCommandFake()
    provider = DockerSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        concurrent_execution_attested=True,
        concurrent_workspace_access_attested=True,
        concurrent_max_slots=2,
        concurrent_total_cpu_millis=2000,
        concurrent_total_memory_mb=1024,
        concurrent_total_pids=256,
        runner=docker,
    )
    host = provider.create(_spec(runtime_class="runc"))
    provider.start(host)
    spec = SandboxLaunchSpec(
        **{
            **{field: getattr(_spec(runtime_class="runc"), field) for field in _spec().__dataclass_fields__},
            "slot_cpu_limit_millis": 1000,
            "slot_memory_limit_mb": 512,
            "slot_pids_limit": 128,
            "runtime_home_id": "f" * 64,
        }
    )
    slot = provider.start_execution_slot(host, spec, fencing_token=4)
    calls = []

    def execute(command, payload, *, timeout_seconds, on_model_egress):
        calls.append((tuple(command), payload, timeout_seconds, on_model_egress))
        return b"runtime-result"

    monkeypatch.setattr(docker_module, "execute_runtime_command", execute)
    result = provider.execute_slot(slot, b"fixed-envelope", timeout_seconds=23)

    assert result == b"runtime-result"
    command, payload, timeout, egress = calls[0]
    assert command[0:3] == ("docker", "exec", "-i")
    assert slot.opaque_ref in command
    assert "AGENT_PLATFORM_RUNTIME_HOME=/runtime-home/sessions/" + "f" * 64 in command
    assert command[-3:] == ("python", "-m", "agent_platform.adapters.sandbox.runtime_entrypoint")
    assert payload == b"fixed-envelope" and timeout == 23 and egress is None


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
