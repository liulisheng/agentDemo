from __future__ import annotations

import io
import json
import os
import tarfile
from subprocess import CompletedProcess

import pytest

from agent_platform.adapters.sandbox.kubernetes import KubernetesSandboxProvider
from agent_platform.domain.common import generate_database_id
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy
from agent_platform.ports.sandbox_provider import (
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderState,
)
from agent_platform.ports.workspaces import SandboxProfile


class KubectlFake:
    def __init__(self) -> None:
        self.commands: list[tuple[tuple[str, ...], bytes | None]] = []
        self.objects: dict[str, object] = {}
        self.output_archive = b""

    def __call__(self, args, *, timeout, input=None):
        del timeout
        command = tuple(args)
        self.commands.append((command, input))
        if command[1:2] == ("get",) and "pods" in command:
            output = b'{"items":[]}'
        elif command[1:2] == ("auth",):
            output = b"yes"
        elif command[1:3] == ("get", "runtimeclass"):
            output = b"runtimeclass.node.k8s.io/runsc"
        elif command[1:2] == ("apply",):
            assert input is not None
            self.objects = json.loads(input)
            output = b"applied"
        elif command[1:2] == ("get",) and "pod" in command:
            output = b'{"status":{"phase":"Running","conditions":[{"type":"Ready","status":"True"}]}}'
        elif command[1:2] == ("exec",) and "-xf" in command:
            assert input is not None
            output = b""
        elif command[1:2] == ("exec",) and "-cf" in command:
            output = self.output_archive
        else:
            output = b""
        return CompletedProcess(command, 0, stdout=output, stderr=b"")


def make_spec(tmp_path, *, runtime_class="runsc"):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return SandboxLaunchSpec(
        platform_id="plt-local",
        tenant_id="tenant-a",
        sandbox_instance_id=generate_database_id(),
        run_id=generate_database_id(),
        policy=ExecutionIsolationPolicy(runtime_class=runtime_class, network_policy="default-deny"),
        profile=SandboxProfile("profile-a", cpu_limit=1, memory_mb=512),
        image_ref="registry.local/runtime@sha256:" + "a" * 64,
        workspace_root=workspace,
        workspace_id=generate_database_id(),
        workspace_allowed_extensions=(".md",),
    )


def test_kubernetes_provider_stays_unavailable_until_cluster_attestation():
    kubectl = KubectlFake()
    provider = KubernetesSandboxProvider(runner=kubectl)

    availability = provider.availability("runsc")

    assert availability.state is SandboxProviderState.UNAVAILABLE
    assert "尚未完成" in availability.reason
    assert not kubectl.commands


def test_kubernetes_running_phase_without_ready_condition_is_unknown():
    class NotReadyKubectl(KubectlFake):
        def __call__(self, args, *, timeout, input=None):
            command = tuple(args)
            if command[1:2] == ("get",) and "pod" in command:
                return CompletedProcess(
                    command,
                    0,
                    stdout=b'{"status":{"phase":"Running","conditions":[{"type":"Ready","status":"Unknown"}]}}',
                    stderr=b"",
                )
            return super().__call__(args, timeout=timeout, input=input)

    provider = KubernetesSandboxProvider(attested=True, network_policy_attested=True, runner=NotReadyKubectl())
    handle = SandboxHandle(
        "KUBERNETES", "sandbox-abcdefghijklmnopqrstuvwxyz", generate_database_id()
    )
    assert provider.inspect(handle) is SandboxProviderState.UNKNOWN


def test_kubernetes_provider_builds_kubeconfig_with_token_file_not_token_contents(tmp_path, monkeypatch):
    service_account = tmp_path / "serviceaccount"
    service_account.mkdir()
    (service_account / "ca.crt").write_text("test-ca")
    (service_account / "token").write_text("short-lived-service-account-token")
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")
    monkeypatch.setenv("AGENT_PLATFORM_KUBERNETES_SERVICE_ACCOUNT_DIR", str(service_account))

    provider = KubernetesSandboxProvider(runner=KubectlFake())

    assert provider._kubeconfig is not None
    with open(provider._kubeconfig, encoding="utf-8") as file:
        kubeconfig = file.read()
    mapping = json.loads(kubeconfig)
    assert "short-lived-service-account-token" not in kubeconfig
    assert mapping["users"][0]["user"]["tokenFile"] == str(service_account / "token")
    assert os.stat(provider._kubeconfig).st_mode & 0o777 == 0o600


def test_kubernetes_provider_applies_restricted_pod_network_policy_and_runtime_class(tmp_path):
    kubectl = KubectlFake()
    provider = KubernetesSandboxProvider(
        attested=True,
        network_policy_attested=True,
        runner=kubectl,
    )
    spec = make_spec(tmp_path)

    availability = provider.availability("runsc")
    handle = provider.create(spec)

    assert availability.state is SandboxProviderState.AVAILABLE
    assert handle.provider_kind == "KUBERNETES"
    network_policy, pod = kubectl.objects["items"]
    assert network_policy["kind"] == "NetworkPolicy"
    assert network_policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
    assert network_policy["spec"]["egress"] == []
    assert pod["kind"] == "Pod"
    assert pod["spec"]["runtimeClassName"] == "runsc"
    assert pod["spec"]["automountServiceAccountToken"] is False
    assert pod["spec"]["hostNetwork"] is False
    container = pod["spec"]["containers"][0]
    assert container["securityContext"]["privileged"] is False
    assert container["securityContext"]["allowPrivilegeEscalation"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert {item["name"]: item["value"] for item in container["env"]}["DSH_BIN"] == "/opt/dsh/node_modules/.bin/dsh"
    assert {item["name"]: item["value"] for item in container["env"]}["NARB_NATIVE_CACHE_DIR"] == "/run/native-cache"
    mounts = {item["mountPath"]: item["name"] for item in container["volumeMounts"]}
    assert mounts["/runtime-home"] == "runtime-home"
    assert mounts["/run/native-cache"] == "native-cache"
    assert not any("docker.sock" in json.dumps(volume) for volume in pod["spec"]["volumes"])

    provider.start(handle)
    assert provider.inspect(handle) is SandboxProviderState.RUNNING
    provider.stop(handle)
    provider.destroy(handle)
    deleted = [command for command, _ in kubectl.commands if command[1:2] == ("delete",)]
    assert any(command[2] == "pod" for command in deleted)
    assert any(command[2] == "networkpolicy" for command in deleted)


def test_kubernetes_runtime_execution_requires_a_separate_runtime_attestation():
    default_provider = KubernetesSandboxProvider(
        attested=True,
        network_policy_attested=True,
        runner=KubectlFake(),
    )
    availability = default_provider.availability("default")
    assert availability.state is SandboxProviderState.AVAILABLE
    assert availability.capabilities.runtime_execution is False

    runtime_provider = KubernetesSandboxProvider(
        attested=True,
        runtime_execution_attested=True,
        network_policy_attested=True,
        runner=KubectlFake(),
    )
    assert runtime_provider.availability("default").capabilities.runtime_execution is True


def test_kubernetes_workspace_copy_filters_file_types_and_rejects_symlinks(tmp_path):
    kubectl = KubectlFake()
    provider = KubernetesSandboxProvider(
        attested=True,
        network_policy_attested=True,
        runner=kubectl,
    )
    spec = make_spec(tmp_path, runtime_class="default")
    (spec.workspace_root / "allowed.md").write_text("authorized")
    (spec.workspace_root / "ignored.py").write_text("must not be copied")
    handle = provider.create(spec)

    assert provider.sync_workspace_in(handle, spec) == 1
    command, archive_bytes = next(
        (command, data)
        for command, data in kubectl.commands
        if command[1:2] == ("exec",) and "-xf" in command
    )
    assert command[2] == "-i"
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:") as archive:
        assert f"{spec.workspace_id}/allowed.md" in archive.getnames()
        assert f"{spec.workspace_id}/ignored.py" not in archive.getnames()

    link = spec.workspace_root / "linked.md"
    link.symlink_to(spec.workspace_root / "allowed.md")
    with pytest.raises(PermissionError, match="symlink"):
        provider.sync_workspace_in(handle, spec)


def test_kubernetes_workspace_output_is_validated_before_host_write(tmp_path):
    kubectl = KubectlFake()
    provider = KubernetesSandboxProvider(
        attested=True,
        network_policy_attested=True,
        runner=kubectl,
    )
    spec = make_spec(tmp_path, runtime_class="default")
    handle = provider.create(spec)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        content = b"generated safely"
        file = tarfile.TarInfo("./generated.md")
        file.size = len(content)
        archive.addfile(file, io.BytesIO(content))
    kubectl.output_archive = output.getvalue()

    assert provider.sync_workspace_out(handle, spec) == 1
    assert (spec.workspace_root / "generated.md").read_text() == "generated safely"


def test_kubernetes_provider_rejects_unpinned_images_and_other_network_policies(tmp_path):
    provider = KubernetesSandboxProvider(
        attested=True,
        network_policy_attested=True,
        runner=KubectlFake(),
    )
    spec = make_spec(tmp_path, runtime_class="default")
    with pytest.raises(ValueError, match="pinned by sha256"):
        provider.create(SandboxLaunchSpec(
            platform_id=spec.platform_id,
            tenant_id=spec.tenant_id,
            sandbox_instance_id=spec.sandbox_instance_id,
            run_id=spec.run_id,
            policy=spec.policy,
            profile=spec.profile,
            image_ref="registry.local/runtime:latest",
        ))
    with pytest.raises(ValueError, match="default-deny"):
        provider.create(SandboxLaunchSpec(
            platform_id=spec.platform_id,
            tenant_id=spec.tenant_id,
            sandbox_instance_id=spec.sandbox_instance_id,
            run_id=spec.run_id,
            policy=ExecutionIsolationPolicy(runtime_class="default", network_policy="approved-egress"),
            profile=spec.profile,
            image_ref=spec.image_ref,
        ))
