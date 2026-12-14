"""kind 集群上的 Kubernetes SandboxProvider 实测；默认跳过，不触碰用户集群。"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from agent_platform.adapters.sandbox.kubernetes import KubernetesSandboxProvider
from agent_platform.domain.common import generate_database_id
from agent_platform.domain.execution_isolation import ExecutionIsolationPolicy, SandboxReuseScope
from agent_platform.ports.sandbox_provider import SandboxLaunchSpec, SandboxProviderState
from agent_platform.ports.workspaces import SandboxProfile


@pytest.mark.skipif(
    os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST") != "1",
    reason="set AGENT_PLATFORM_KUBERNETES_TEST=1 for an explicitly selected disposable test cluster",
)
def test_kubernetes_provider_pod_networkpolicy_workspace_and_cleanup(tmp_path: Path) -> None:
    namespace = os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST_NAMESPACE", "agent-platform-sandbox")
    kubectl = os.environ.get("AGENT_PLATFORM_KUBECTL_BINARY", "kubectl")
    kubeconfig = os.environ.get("AGENT_PLATFORM_KUBECTL_KUBECONFIG")
    provider = KubernetesSandboxProvider(
        kubectl_binary=kubectl,
        kubeconfig_path=kubeconfig,
        namespace=namespace,
        attested=True,
        network_policy_attested=True,
    )
    workspace = tmp_path / "authorized-workspace"
    workspace.mkdir()
    (workspace / "input.md").write_text("authorized workspace content", encoding="utf-8")
    workspace_id = generate_database_id()
    instance_id = generate_database_id()
    image_digest = os.environ["AGENT_PLATFORM_KUBERNETES_TEST_IMAGE"]
    runtime_class = os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST_RUNTIME_CLASS", "default")
    spec = SandboxLaunchSpec(
        platform_id="plt-kind-test",
        tenant_id="tenant-kind-test",
        sandbox_instance_id=instance_id,
        run_id=generate_database_id(),
        policy=ExecutionIsolationPolicy(runtime_class=runtime_class, network_policy="default-deny"),
        profile=SandboxProfile("kind-test", cpu_limit=1, memory_mb=512),
        image_ref=image_digest,
        workspace_root=workspace,
        workspace_id=workspace_id,
        workspace_allowed_extensions=(".md",),
    )
    if provider.availability("default").state is not SandboxProviderState.AVAILABLE:
        pytest.skip("disposable Kubernetes test cluster is not ready or lacks the required RBAC")

    handle = provider.create(spec)
    probe = "probe-" + generate_database_id()[:8]
    try:
        provider.start(handle)
        assert provider.inspect(handle) is SandboxProviderState.RUNNING
        network_policy = json.loads(subprocess.check_output([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "get", "networkpolicy", handle.opaque_ref, "--namespace", namespace, "-o", "json",
        ], text=True))
        assert network_policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
        assert network_policy["spec"].get("ingress", []) == []
        assert network_policy["spec"].get("egress", []) == []
        pod = json.loads(subprocess.check_output([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "get", "pod", handle.opaque_ref, "--namespace", namespace, "-o", "json",
        ], text=True))
        assert pod["spec"]["automountServiceAccountToken"] is False
        assert pod["spec"].get("hostNetwork", False) is False
        assert pod["spec"]["containers"][0]["securityContext"]["capabilities"]["drop"] == ["ALL"]
        container = pod["spec"]["containers"][0]
        assert container["resources"]["limits"]["cpu"] in {"1000m", "1"}
        assert container["resources"]["limits"]["memory"] == "512Mi"
        if runtime_class == "runsc":
            assert pod["spec"]["runtimeClassName"] == "runsc"

        assert provider.sync_workspace_in(handle, spec) == 1
        server = "while true; do printf 'HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\nConnection: close\\r\\n\\r\\nok' | nc -l -p {port}; done"
        kubectl_args = [kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] )]
        subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, handle.opaque_ref,
            "--", "sh", "-c", server.format(port=8080) + " >/tmp/sandbox-http.log 2>&1 </dev/null &",
        ], check=True, timeout=20, capture_output=True)
        local_probe = subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, handle.opaque_ref,
            "--", "busybox", "wget", "-T", "3", "-qO-", "http://127.0.0.1:8080",
        ], check=True, timeout=10, capture_output=True, text=True)
        assert local_probe.stdout.strip() == "ok"

        subprocess.run([
            *kubectl_args,
            "run", probe, "--namespace", namespace,
            "--image", image_digest, "--image-pull-policy=IfNotPresent",
            "--restart=Never", "--command", "--", "sh", "-c", "sleep 120",
        ], check=True, timeout=20, capture_output=True)
        subprocess.run([
            *kubectl_args,
            "wait", "--namespace", namespace, "--for=condition=Ready",
            f"pod/{probe}", "--timeout=60s",
        ], check=True, timeout=70, capture_output=True)
        probe_pod = json.loads(subprocess.check_output([
            *kubectl_args, "get", "pod", probe, "--namespace", namespace, "-o", "json",
        ], text=True))
        target_pod = json.loads(subprocess.check_output([
            *kubectl_args, "get", "pod", handle.opaque_ref, "--namespace", namespace, "-o", "json",
        ], text=True))
        blocked_ingress = subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, probe,
            "--", "busybox", "wget", "-T", "3", "-qO-",
            f"http://{target_pod['status']['podIP']}:8080",
        ], check=False, timeout=10, capture_output=True)
        assert blocked_ingress.returncode != 0

        kubectl_args_for_policy = [
            *kubectl_args, "delete", "networkpolicy", handle.opaque_ref,
            "--namespace", namespace, "--wait=true",
        ]
        subprocess.run(kubectl_args_for_policy, check=True, timeout=20, capture_output=True)
        allowed_without_policy = subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, probe,
            "--", "busybox", "wget", "-T", "3", "-qO-",
            f"http://{target_pod['status']['podIP']}:8080",
        ], check=True, timeout=10, capture_output=True, text=True)
        assert allowed_without_policy.stdout.strip() == "ok"

        subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, probe,
            "--", "sh", "-c", server.format(port=8081) + " >/tmp/probe-http.log 2>&1 </dev/null &",
        ], check=True, timeout=20, capture_output=True)
        local_probe_server = subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, probe,
            "--", "busybox", "wget", "-T", "3", "-qO-", "http://127.0.0.1:8081",
        ], check=True, timeout=10, capture_output=True, text=True)
        assert local_probe_server.stdout.strip() == "ok"

        subprocess.run([
            *kubectl_args,
            "apply", "-f", "-", "--namespace", namespace,
        ], input=json.dumps(network_policy).encode("utf-8"), check=True, timeout=20, capture_output=True)
        blocked_egress = None
        for _ in range(15):
            blocked_egress = subprocess.run([
                *kubectl_args,
                "exec", "--namespace", namespace, handle.opaque_ref,
                "--", "busybox", "wget", "-T", "2", "-qO-",
                f"http://{probe_pod['status']['podIP']}:8081",
            ], check=False, timeout=10, capture_output=True)
            if blocked_egress.returncode != 0:
                break
            time.sleep(1)
        assert blocked_egress is not None
        assert blocked_egress.returncode != 0

        subprocess.run([
            *kubectl_args,
            "delete", "networkpolicy", handle.opaque_ref,
            "--namespace", namespace, "--wait=true",
        ], check=True, timeout=20, capture_output=True)
        allowed_after_policy_removed = subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, handle.opaque_ref,
            "--", "busybox", "wget", "-T", "3", "-qO-",
            f"http://{probe_pod['status']['podIP']}:8081",
        ], check=True, timeout=10, capture_output=True, text=True)
        assert allowed_after_policy_removed.stdout.strip() == "ok"

        subprocess.run([
            *kubectl_args,
            "apply", "-f", "-", "--namespace", namespace,
        ], input=json.dumps(network_policy).encode("utf-8"), check=True, timeout=20, capture_output=True)

        assert provider.sync_workspace_out(handle, spec) == 1
        # 用 Pod 内部命令生成另一个文件，测试挂载的仍是当前 Workspace。
        subprocess.run([
            *kubectl_args,
            "exec", "--namespace", namespace, handle.opaque_ref,
            "--", "sh", "-c", f"printf 'generated in Pod' > /workspace/{workspace_id}/output.md",
        ], check=True, timeout=20, capture_output=True)
        assert provider.sync_workspace_out(handle, spec) == 2
        assert (workspace / "output.md").read_text(encoding="utf-8") == "generated in Pod"
    finally:
        subprocess.run([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "delete", "pod", probe, "--namespace", namespace,
            "--ignore-not-found=true", "--wait=true",
        ], check=False, timeout=35, capture_output=True)
        provider.stop(handle)
        provider.destroy(handle)
    assert provider.inspect(handle) is SandboxProviderState.STOPPED

    orphan_spec = SandboxLaunchSpec(
        platform_id=spec.platform_id,
        tenant_id=spec.tenant_id,
        sandbox_instance_id=generate_database_id(),
        run_id=generate_database_id(),
        policy=spec.policy,
        profile=spec.profile,
        image_ref=spec.image_ref,
    )
    orphan = provider.create(orphan_spec)
    provider.start(orphan)
    subprocess.run([
        kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
        "delete", "pod", orphan.opaque_ref, "--namespace", namespace, "--wait=true",
    ], check=True, timeout=30, capture_output=True)
    assert provider.inspect(orphan) is SandboxProviderState.STOPPED
    provider.destroy(orphan)
    provider.destroy(orphan)
    network_policy_check = subprocess.run([
        kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
        "get", "networkpolicy", orphan.opaque_ref, "--namespace", namespace,
        "--ignore-not-found=true", "-o", "name",
    ], check=True, timeout=10, capture_output=True, text=True)
    assert not network_policy_check.stdout.strip()


@pytest.mark.skipif(
    os.environ.get("AGENT_PLATFORM_KUBERNETES_FAULT_TEST") != "1",
    reason="set AGENT_PLATFORM_KUBERNETES_FAULT_TEST=1 for a disposable multi-node kind cluster",
)
def test_kubernetes_provider_fences_a_lost_runsc_node() -> None:
    namespace = os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST_NAMESPACE", "agent-platform-sandbox")
    kubectl = os.environ.get("AGENT_PLATFORM_KUBECTL_BINARY", "kubectl")
    kubeconfig = os.environ.get("AGENT_PLATFORM_KUBECTL_KUBECONFIG")
    worker_node = os.environ.get(
        "AGENT_PLATFORM_KUBERNETES_FAULT_WORKER_NODE",
        "sandbox-fault-eval-worker",
    )
    provider = KubernetesSandboxProvider(
        kubectl_binary=kubectl,
        kubeconfig_path=kubeconfig,
        namespace=namespace,
        attested=True,
        network_policy_attested=True,
    )
    spec = SandboxLaunchSpec(
        platform_id="plt-node-loss-test",
        tenant_id="tenant-node-loss-test",
        sandbox_instance_id=generate_database_id(),
        run_id=generate_database_id(),
        policy=ExecutionIsolationPolicy(runtime_class="runsc", network_policy="default-deny"),
        profile=SandboxProfile("node-loss-test", cpu_limit=1, memory_mb=512),
        image_ref=os.environ["AGENT_PLATFORM_KUBERNETES_TEST_IMAGE"],
    )
    handle = provider.create(spec)
    worker_stopped = False
    try:
        provider.start(handle)
        pod = json.loads(subprocess.check_output([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "get", "pod", handle.opaque_ref, "--namespace", namespace, "-o", "json",
        ], text=True))
        assert pod["spec"]["nodeName"] == worker_node

        subprocess.run(
            ["docker", "stop", "--time=1", worker_node],
            check=True,
            timeout=20,
            capture_output=True,
            text=True,
        )
        worker_stopped = True
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            node = json.loads(subprocess.check_output([
                kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
                "get", "node", worker_node, "-o", "json",
            ], text=True))
            ready = next(
                condition["status"]
                for condition in node["status"]["conditions"]
                if condition["type"] == "Ready"
            )
            if ready != "True":
                break
            time.sleep(2)
        assert ready in {"False", "Unknown"}
        assert provider.inspect(handle) is SandboxProviderState.UNKNOWN
    finally:
        if worker_stopped:
            subprocess.run(["docker", "start", worker_node], check=False, capture_output=True, text=True, timeout=30)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                node = json.loads(subprocess.check_output([
                    kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
                    "get", "node", worker_node, "-o", "json",
                ], text=True))
                ready = next(
                    condition["status"]
                    for condition in node["status"]["conditions"]
                    if condition["type"] == "Ready"
                )
                if ready == "True":
                    break
                time.sleep(2)
        provider.stop(handle, timeout_seconds=0)
        provider.destroy(handle)
    assert provider.inspect(handle) is SandboxProviderState.STOPPED


@pytest.mark.skipif(
    os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST") != "1",
    reason="set AGENT_PLATFORM_KUBERNETES_TEST=1 for an explicitly selected disposable test cluster",
)
def test_kubernetes_workspace_state_matches_per_user_and_per_conversation_scope(tmp_path: Path) -> None:
    namespace = os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST_NAMESPACE", "agent-platform-sandbox")
    kubectl = os.environ.get("AGENT_PLATFORM_KUBECTL_BINARY", "kubectl")
    kubeconfig = os.environ.get("AGENT_PLATFORM_KUBECTL_KUBECONFIG")
    provider = KubernetesSandboxProvider(
        kubectl_binary=kubectl,
        kubeconfig_path=kubeconfig,
        namespace=namespace,
        attested=True,
        network_policy_attested=True,
    )
    image = os.environ["AGENT_PLATFORM_KUBERNETES_TEST_IMAGE"]
    runtime_class = os.environ.get("AGENT_PLATFORM_KUBERNETES_TEST_RUNTIME_CLASS", "runsc")
    first_root = tmp_path / "conversation-a"
    second_root = tmp_path / "conversation-b"
    first_root.mkdir()
    second_root.mkdir()
    (first_root / "first.md").write_text("conversation-a marker", encoding="utf-8")
    (second_root / "second.md").write_text("conversation-b marker", encoding="utf-8")
    first_workspace_id = generate_database_id()
    second_workspace_id = generate_database_id()
    base_spec = SandboxLaunchSpec(
        platform_id="plt-scope-test",
        tenant_id="tenant-scope-test",
        sandbox_instance_id=generate_database_id(),
        run_id=generate_database_id(),
        policy=ExecutionIsolationPolicy(
            runtime_class=runtime_class,
            network_policy="default-deny",
            reuse_scope=SandboxReuseScope.PER_USER,
        ),
        profile=SandboxProfile("scope-test", cpu_limit=1, memory_mb=512),
        image_ref=image,
        workspace_root=first_root,
        workspace_id=first_workspace_id,
        workspace_allowed_extensions=(".md",),
    )
    shared = provider.create(base_spec)
    isolated_spec = replace(
        base_spec,
        sandbox_instance_id=generate_database_id(),
        run_id=generate_database_id(),
        policy=replace(base_spec.policy, reuse_scope=SandboxReuseScope.PER_CONVERSATION),
        workspace_root=second_root,
        workspace_id=second_workspace_id,
    )
    isolated = None
    try:
        provider.start(shared)
        assert provider.sync_workspace_in(shared, base_spec) == 1
        second_run_spec = replace(
            base_spec,
            run_id=generate_database_id(),
            workspace_root=second_root,
            workspace_id=second_workspace_id,
        )
        assert provider.sync_workspace_in(shared, second_run_spec) == 1
        shared_content = subprocess.check_output([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "exec", "--namespace", namespace, shared.opaque_ref,
            "--", "sh", "-c",
            f"cat /workspace/{first_workspace_id}/first.md; cat /workspace/{second_workspace_id}/second.md",
        ], text=True)
        assert "conversation-a marker" in shared_content
        assert "conversation-b marker" in shared_content

        isolated = provider.create(isolated_spec)
        provider.start(isolated)
        assert provider.sync_workspace_in(isolated, isolated_spec) == 1
        forbidden_path = f"/workspace/{first_workspace_id}/first.md"
        cross_conversation_read = subprocess.run([
            kubectl, *( ["--kubeconfig", kubeconfig] if kubeconfig else [] ),
            "exec", "--namespace", namespace, isolated.opaque_ref,
            "--", "cat", forbidden_path,
        ], check=False, capture_output=True, timeout=10)
        assert cross_conversation_read.returncode != 0
    finally:
        if isolated is not None:
            provider.stop(isolated)
            provider.destroy(isolated)
        provider.stop(shared)
        provider.destroy(shared)
