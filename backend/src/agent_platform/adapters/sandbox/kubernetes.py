"""受限 Kubernetes Pod Provider；未完成集群验收时只报告 unavailable。"""

from __future__ import annotations

import atexit
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

from agent_platform.adapters.sandbox.runtime_transport import (
    ModelEgressHandler,
    execute_runtime_command,
)
from agent_platform.domain.execution_isolation import SandboxProviderKind
from agent_platform.domain.workspaces import normalize_workspace_path
from agent_platform.ports.sandbox_provider import (
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
    SandboxWorkspaceMount,
    resolve_sandbox_workspace_mounts,
)

_PINNED_IMAGE = re.compile(r"^.+@sha256:[0-9a-f]{64}$")
_POD_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
_WORKSPACE_ID = re.compile(r"^[a-z2-7]{26}$")


class KubernetesSandboxProvider:
    """以非特权 Pod 和默认拒绝 NetworkPolicy 提供沙箱生命周期。"""

    provider_kind = SandboxProviderKind.KUBERNETES.value
    _CAPABILITIES = SandboxProviderCapabilities(
        provider_kind=SandboxProviderKind.KUBERNETES.value,
        runtime_classes=("default", "runsc"),
        persistent_workspace_mount=True,
        network_policy=True,
        resource_limits=True,
        supports_reuse=True,
        # Runtime 执行迁入和凭据代理尚未接入，不能借生命周期能力宣称可执行。
        runtime_execution=False,
        supported_network_policies=("default-deny",),
    )

    def __init__(
        self,
        *,
        kubectl_binary: str = "kubectl",
        kubeconfig_path: str | None = None,
        namespace: str = "agent-platform-sandbox",
        attested: bool = False,
        runtime_execution_attested: bool = False,
        network_policy_attested: bool = False,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", namespace):
            raise ValueError("Kubernetes sandbox namespace must be a DNS label")
        self._kubectl = kubectl_binary
        self._kubeconfig = kubeconfig_path.strip() if kubeconfig_path and kubeconfig_path.strip() else None
        if self._kubeconfig is None:
            self._kubeconfig = self._create_in_cluster_kubeconfig(
                Path(os.environ.get(
                    "AGENT_PLATFORM_KUBERNETES_SERVICE_ACCOUNT_DIR",
                    "/var/run/secrets/kubernetes.io/serviceaccount",
                ))
            )
            if self._kubeconfig is not None:
                generated_path = Path(self._kubeconfig)
                atexit.register(lambda: generated_path.unlink(missing_ok=True))
        self._namespace = namespace
        self._attested = attested
        self._runtime_execution_attested = runtime_execution_attested
        self._network_policy_attested = network_policy_attested
        self._runner = runner or self._subprocess

    @staticmethod
    def _subprocess(
        args: Sequence[str],
        *,
        timeout: int,
        input: bytes | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            list(args),
            input=input,
            text=False,
            capture_output=True,
            timeout=timeout,
            check=False,
        )

    def _call(
        self,
        *args: str,
        timeout: int = 30,
        input_bytes: bytes | None = None,
        binary_output: bool = False,
    ) -> str | bytes:
        command = (
            (self._kubectl, "--kubeconfig", self._kubeconfig, *args)
            if self._kubeconfig is not None
            else (self._kubectl, *args)
        )
        try:
            result = self._runner(command, timeout=timeout, input=input_bytes)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("KUBERNETES_PROVIDER_UNAVAILABLE") from error
        if result.returncode != 0:
            raise RuntimeError("KUBERNETES_PROVIDER_OPERATION_FAILED")
        if binary_output:
            return result.stdout if isinstance(result.stdout, bytes) else result.stdout.encode("utf-8")
        return (
            result.stdout.decode("utf-8").strip()
            if isinstance(result.stdout, bytes)
            else result.stdout.strip()
        )

    @staticmethod
    def _create_in_cluster_kubeconfig(service_account: Path) -> str | None:
        """使用 Pod 的短期 projected ServiceAccount token，避免把它复制进配置文件。"""
        host = os.environ.get("KUBERNETES_SERVICE_HOST", "").strip()
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443").strip()
        ca_path = service_account / "ca.crt"
        token_path = service_account / "token"
        if not host or not port or not ca_path.is_file() or not token_path.is_file():
            return None
        config = {
            "apiVersion": "v1",
            "kind": "Config",
            "clusters": [{"name": "in-cluster", "cluster": {
                "server": f"https://{host}:{port}",
                "certificate-authority": str(ca_path),
            }}],
            "users": [{"name": "worker-service-account", "user": {
                "tokenFile": str(token_path),
            }}],
            "contexts": [{"name": "worker", "context": {
                "cluster": "in-cluster",
                "user": "worker-service-account",
                "namespace": "default",
            }}],
            "current-context": "worker",
        }
        descriptor, name = tempfile.mkstemp(prefix="agent-platform-kubeconfig-", suffix=".json")
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(config, stream, separators=(",", ":"))
        except Exception:
            try:
                os.close(descriptor)
            except OSError:
                pass
            Path(name).unlink(missing_ok=True)
            raise
        return name

    def availability(self, runtime_class: str = "default") -> SandboxProviderAvailability:
        if not self._attested or not self._network_policy_attested:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Kubernetes Pod 安全、RBAC 与 NetworkPolicy 尚未完成集群验收",
                self._CAPABILITIES,
            )
        if runtime_class not in self._CAPABILITIES.runtime_classes:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Kubernetes RuntimeClass 不受支持",
                self._CAPABILITIES,
            )
        try:
            pods = json.loads(self._call(
                "get", "pods", "--namespace", self._namespace, "-o", "json", timeout=10
            ))
            if not isinstance(pods, dict) or not isinstance(pods.get("items"), list):
                return SandboxProviderAvailability(
                    SandboxProviderState.UNAVAILABLE,
                    "Kubernetes API 没有返回沙箱 namespace 的 Pod 列表",
                    self._CAPABILITIES,
                )
            required_permissions = (
                ("create", "pods"),
                ("get", "pods"),
                ("delete", "pods"),
                ("create", "pods/exec"),
                ("create", "networkpolicies.networking.k8s.io"),
                ("delete", "networkpolicies.networking.k8s.io"),
            )
            for verb, resource in required_permissions:
                allowed = self._call(
                    "auth", "can-i", verb, resource,
                    "--namespace", self._namespace, timeout=10,
                )
                if allowed.lower() != "yes":
                    raise RuntimeError("KUBERNETES_SANDBOX_RBAC_INSUFFICIENT")
            if runtime_class == "runsc":
                self._call("get", "runtimeclass", "runsc", "-o", "name", timeout=10)
        except (RuntimeError, json.JSONDecodeError):
            reason = (
                "Kubernetes 集群、命名空间或 runsc RuntimeClass 不可用"
                if runtime_class == "runsc"
                else "Kubernetes 集群或沙箱命名空间不可用"
            )
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE, reason, self._CAPABILITIES
            )
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            (
                "Kubernetes Sandbox 内 Run Runtime 已通过部署验收"
                if self._runtime_execution_attested
                else "Kubernetes Pod 生命周期已验收；Run Runtime 执行尚未验收"
            ),
            replace(self._CAPABILITIES, runtime_execution=self._runtime_execution_attested),
        )

    def create(self, spec: SandboxLaunchSpec) -> SandboxHandle:
        availability = self.availability(spec.policy.runtime_class)
        if availability.state is not SandboxProviderState.AVAILABLE:
            raise RuntimeError("SANDBOX_PROVIDER_UNAVAILABLE")
        if not _PINNED_IMAGE.fullmatch(spec.image_ref):
            raise ValueError("sandbox image must be pinned by sha256 digest")
        if spec.policy.network_policy != "default-deny":
            raise ValueError("Kubernetes Provider only supports default-deny")
        name = "sandbox-" + spec.sandbox_instance_id.lower()
        if not _POD_NAME.fullmatch(name):
            raise ValueError("sandbox instance id cannot form a Kubernetes resource name")
        labels = {
            "app.kubernetes.io/managed-by": "agent-platform",
            "agent-platform.io/platform": self._hash(spec.platform_id),
            "agent-platform.io/tenant": self._hash(spec.tenant_id),
            "agent-platform.io/instance": spec.sandbox_instance_id.lower(),
            "agent-platform.io/run": self._hash(spec.run_id),
        }
        # 用户代码 Pod 不继承控制器 ServiceAccount、宿主网络/进程或持久卷；
        # NetworkPolicy 与临时内存卷在 Pod 创建时同时应用，不能先启动再补安全规则。
        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": name, "namespace": self._namespace, "labels": labels},
            "spec": {
                "automountServiceAccountToken": False,
                "enableServiceLinks": False,
                "hostNetwork": False,
                "hostPID": False,
                "hostIPC": False,
                **({"runtimeClassName": "runsc"} if spec.policy.runtime_class == "runsc" else {}),
                "restartPolicy": "Never",
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 65532,
                    "runAsGroup": 65532,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                "containers": [{
                    "name": "runtime",
                    "image": spec.image_ref,
                    "imagePullPolicy": "IfNotPresent",
                    "command": ["tail", "-f", "/dev/null"],
                    "workingDir": "/workspace",
                    "env": [
                        {"name": "DSH_BIN", "value": "/opt/dsh/node_modules/.bin/dsh"},
                        {"name": "NARB_NATIVE_CACHE_DIR", "value": "/run/native-cache"},
                        {"name": "HOME", "value": "/runtime-home"},
                    ],
                    "securityContext": {
                        "privileged": False,
                        "allowPrivilegeEscalation": False,
                        "readOnlyRootFilesystem": True,
                        "capabilities": {"drop": ["ALL"]},
                    },
                    "resources": {
                        "requests": {
                            "cpu": f"{min(spec.policy.cpu_limit_millis, spec.profile.cpu_limit * 1000)}m",
                            "memory": f"{min(spec.policy.memory_limit_mb, spec.profile.memory_mb)}Mi",
                        },
                        "limits": {
                            "cpu": f"{min(spec.policy.cpu_limit_millis, spec.profile.cpu_limit * 1000)}m",
                            "memory": f"{min(spec.policy.memory_limit_mb, spec.profile.memory_mb)}Mi",
                            "ephemeral-storage": "1Gi",
                        },
                    },
                    "volumeMounts": [
                        {"name": "workspace", "mountPath": "/workspace"},
                        {"name": "tmp", "mountPath": "/tmp"},
                        {"name": "runtime-home", "mountPath": "/runtime-home"},
                        {"name": "native-cache", "mountPath": "/run/native-cache"},
                    ],
                }],
                "volumes": [
                    {"name": "workspace", "emptyDir": {"medium": "Memory", "sizeLimit": "512Mi"}},
                    {"name": "tmp", "emptyDir": {"medium": "Memory", "sizeLimit": "64Mi"}},
                    {"name": "runtime-home", "emptyDir": {"medium": "Memory", "sizeLimit": "128Mi"}},
                    {"name": "native-cache", "emptyDir": {"medium": "Memory", "sizeLimit": "32Mi"}},
                ],
            },
        }
        network_policy = {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": name, "namespace": self._namespace, "labels": labels},
            "spec": {
                "podSelector": {"matchLabels": {"agent-platform.io/instance": spec.sandbox_instance_id.lower()}},
                "policyTypes": ["Ingress", "Egress"],
                # 空规则分别拒绝所有入站和出站；普通 CNI 未验收前 Provider 不能启用。
                "ingress": [],
                "egress": [],
            },
        }
        document = {"apiVersion": "v1", "kind": "List", "items": [network_policy, pod]}
        self._call(
            "apply", "-f", "-", "--namespace", self._namespace,
            timeout=60,
            input_bytes=json.dumps(document, separators=(",", ":")).encode("utf-8"),
        )
        return SandboxHandle(self.provider_kind, name, spec.sandbox_instance_id)

    def start(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        self._call(
            "wait", "--for=condition=Ready", "pod/" + handle.opaque_ref,
            "--namespace", self._namespace, "--timeout=120s", timeout=125,
        )

    def inspect(self, handle: SandboxHandle) -> SandboxProviderState:
        self._validate_handle(handle)
        try:
            result = self._call(
                "get", "pod", handle.opaque_ref, "--namespace", self._namespace,
                "-o", "json", "--ignore-not-found=true", timeout=10,
            )
            if not result:
                return SandboxProviderState.STOPPED
            value = json.loads(result)
        except (RuntimeError, json.JSONDecodeError):
            return SandboxProviderState.UNKNOWN
        phase = value.get("status", {}).get("phase")
        if phase == "Running":
            conditions = value.get("status", {}).get("conditions", [])
            ready = next(
                (item.get("status") for item in conditions if item.get("type") == "Ready"),
                None,
            )
            # Pod phase can remain Running after a node heartbeat is lost. Only Ready
            # means the sandbox can safely receive a Run; otherwise fence and reclaim.
            return (
                SandboxProviderState.RUNNING
                if ready == "True"
                else SandboxProviderState.UNKNOWN
            )
        if phase == "Pending":
            return SandboxProviderState.PROVISIONING
        if phase in {"Succeeded", "Failed"}:
            return SandboxProviderState.STOPPED
        return SandboxProviderState.UNKNOWN

    def sync_workspace_in(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        """将已授权的多个 Workspace 分目录同步进 Pod 内存卷。"""
        self._validate_handle(handle)
        mounts = resolve_sandbox_workspace_mounts(spec)
        if not mounts:
            return 0
        buffer = io.BytesIO()
        total_files = 0
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for mount in mounts:
                root_entry = tarfile.TarInfo(mount.workspace_id)
                root_entry.type = tarfile.DIRTYPE
                root_entry.mode = 0o700
                archive.addfile(root_entry)
                file_count = total_bytes = 0
                for parent, directories, filenames in os.walk(mount.workspace_root, followlinks=False):
                    parent_path = Path(parent)
                    for name in list(directories):
                        candidate = parent_path / name
                        info = candidate.lstat()
                        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                            raise PermissionError("Workspace contains a symlink or special directory")
                    for name in filenames:
                        candidate = parent_path / name
                        info = candidate.lstat()
                        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                            raise PermissionError("Workspace contains a symlink or special file")
                        if candidate.suffix.lower() not in mount.allowed_extensions:
                            continue
                        if info.st_size > mount.max_file_bytes:
                            raise ValueError("Workspace file exceeds the per-file sandbox limit")
                        data = candidate.read_bytes()
                        relative = normalize_workspace_path(candidate.relative_to(mount.workspace_root).as_posix())
                        target = tarfile.TarInfo(f"{mount.workspace_id}/{relative}")
                        target.size = len(data)
                        target.mode = 0o600
                        archive.addfile(target, io.BytesIO(data))
                        file_count += 1
                        total_bytes += len(data)
                        if file_count > mount.max_files or total_bytes > mount.max_total_bytes:
                            raise ValueError("Workspace exceeds sandbox file or byte quotas")
                total_files += file_count
        self._call(
            "exec", "-i", "--namespace", self._namespace, handle.opaque_ref,
            "--", "tar", "-xf", "-", "-C", "/workspace",
            timeout=60, input_bytes=buffer.getvalue(),
        )
        return total_files

    def sync_workspace_out(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        """验证 Pod 输出归档再安全写回当前已授权 Workspace。"""
        self._validate_handle(handle)
        total_files = 0
        for mount in resolve_sandbox_workspace_mounts(spec):
            raw = self._call(
                "exec", "--namespace", self._namespace, handle.opaque_ref,
                "--", "tar", "-cf", "-", "-C", f"/workspace/{mount.workspace_id}", ".",
                timeout=60, binary_output=True,
            )
            files: dict[str, bytes] = {}
            total_bytes = 0
            if not isinstance(raw, bytes):
                raise TypeError("Kubernetes Provider expected a binary archive response")
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
                for entry in archive.getmembers():
                    if entry.name in {"", ".", mount.workspace_id}:
                        continue
                    if not entry.isfile() or entry.issym() or entry.islnk():
                        raise PermissionError("Sandbox output contains a symlink or special file")
                    relative = normalize_workspace_path(entry.name)
                    if Path(relative).suffix.lower() not in mount.allowed_extensions:
                        continue
                    if entry.size > mount.max_file_bytes:
                        raise ValueError("Sandbox output exceeds per-file limit")
                    total_bytes += entry.size
                    files[relative] = archive.extractfile(entry).read() if entry.size else b""
                    if len(files) > mount.max_files or total_bytes > mount.max_total_bytes:
                        raise ValueError("Sandbox output exceeds Workspace quotas")
            for relative, data in files.items():
                destination = (mount.workspace_root / relative).resolve()
                if mount.workspace_root not in destination.parents:
                    raise PermissionError("Sandbox output path escaped Workspace root")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
            total_files += len(files)
        return total_files

    def execute_runtime(
        self,
        handle: SandboxHandle,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: ModelEgressHandler | None = None,
    ) -> bytes:
        """通过 Pod stdin 调用固定 Runtime 入口，不接收调用方命令或 args。"""

        self._validate_handle(handle)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= 32 * 1024 * 1024:
            raise ValueError("sandbox Runtime request is empty or too large")
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError("sandbox Runtime timeout is invalid")
        return execute_runtime_command(
            (
                self._kubectl,
                *(("--kubeconfig", self._kubeconfig) if self._kubeconfig else ()),
                "exec",
                "-i",
                "--namespace",
                self._namespace,
                handle.opaque_ref,
                "--",
                "python",
                "-m",
                "agent_platform.adapters.sandbox.runtime_entrypoint",
            ),
            payload,
            timeout_seconds=timeout_seconds,
            on_model_egress=on_model_egress,
        )

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None:
        self._validate_handle(handle)
        self._call(
            "delete", "pod", handle.opaque_ref, "--namespace", self._namespace,
            "--ignore-not-found=true", "--wait=true", f"--grace-period={max(timeout_seconds, 0)}",
            timeout=max(timeout_seconds + 10, 10),
        )

    def destroy(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        for resource in ("pod", "networkpolicy"):
            self._call(
                "delete", resource, handle.opaque_ref, "--namespace", self._namespace,
                "--ignore-not-found=true", "--wait=true", timeout=60,
            )

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]

    def _validate_handle(self, handle: SandboxHandle) -> None:
        if handle.provider_kind != self.provider_kind or not _POD_NAME.fullmatch(handle.opaque_ref):
            raise ValueError("sandbox handle does not belong to Kubernetes Provider")

    @staticmethod
    def _workspace(spec: SandboxLaunchSpec) -> tuple[Path, str]:
        if spec.workspace_root is None:
            raise ValueError("Kubernetes Workspace sync requires an authorized Workspace root")
        root = spec.workspace_root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Workspace root must be a directory")
        workspace_id = spec.workspace_id or ""
        if not _WORKSPACE_ID.fullmatch(workspace_id):
            raise ValueError("Workspace ID must be a platform opaque ID")
        return root, workspace_id

    @staticmethod
    def _workspace_archive(root: Path, workspace_id: str, spec: SandboxLaunchSpec) -> tuple[bytes, int]:
        buffer = io.BytesIO()
        file_count = total_bytes = 0
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            entry = tarfile.TarInfo(workspace_id)
            entry.type = tarfile.DIRTYPE
            entry.mode = 0o700
            archive.addfile(entry)
            for parent, directories, filenames in os.walk(root, followlinks=False):
                parent_path = Path(parent)
                for name in list(directories):
                    info = (parent_path / name).lstat()
                    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                        raise PermissionError("Workspace contains a symlink or special directory")
                for name in filenames:
                    candidate = parent_path / name
                    info = candidate.lstat()
                    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                        raise PermissionError("Workspace contains a symlink or special file")
                    if candidate.suffix.lower() not in spec.workspace_allowed_extensions:
                        continue
                    if info.st_size > spec.workspace_max_file_bytes:
                        raise ValueError("Workspace file exceeds the per-file sandbox limit")
                    data = candidate.read_bytes()
                    relative = normalize_workspace_path(candidate.relative_to(root).as_posix())
                    target = tarfile.TarInfo(f"{workspace_id}/{relative}")
                    target.size = len(data)
                    target.mode = 0o600
                    archive.addfile(target, io.BytesIO(data))
                    file_count += 1
                    total_bytes += len(data)
                    if file_count > spec.workspace_max_files or total_bytes > spec.workspace_max_total_bytes:
                        raise ValueError("Workspace exceeds sandbox file or byte quotas")
        return buffer.getvalue(), file_count
