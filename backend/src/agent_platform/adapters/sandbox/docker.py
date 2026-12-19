"""受限 Docker 容器 Provider；未获显式验收前保持 unavailable。"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
import threading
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
    SandboxExecutionSlot,
    SandboxHandle,
    SandboxLaunchSpec,
    SandboxProviderAvailability,
    SandboxProviderCapabilities,
    SandboxProviderState,
    resolve_sandbox_workspace_mounts,
)

_CONTAINER_ID = re.compile(r"^[0-9a-f]{12,64}$")
_PINNED_IMAGE = re.compile(r"^.+@sha256:[0-9a-f]{64}$")
_WORKSPACE_ID = re.compile(r"^[a-z2-7]{26}$")
_SANDBOX_INSTANCE_ID = re.compile(r"^[a-z2-7]{26}$")
_RUNTIME_HOME_ID = re.compile(r"^[a-f0-9]{64}$")


class DockerSandboxProvider:
    """每实例启动非特权、只读根文件系统、无默认网络的容器。"""

    provider_kind = SandboxProviderKind.DOCKER.value
    _CAPABILITIES = SandboxProviderCapabilities(
        provider_kind=SandboxProviderKind.DOCKER.value,
        runtime_classes=("default", "runc", "runsc"),
        persistent_workspace_mount=True,
        network_policy=True,
        resource_limits=True,
        supports_reuse=True,
    )

    def __init__(
        self,
        *,
        docker_binary: str = "docker",
        attested: bool = False,
        runtime_execution_attested: bool = False,
        concurrent_execution_attested: bool = False,
        concurrent_workspace_access_attested: bool = False,
        concurrent_max_slots: int = 1,
        concurrent_total_cpu_millis: int = 0,
        concurrent_total_memory_mb: int = 0,
        concurrent_total_pids: int = 0,
        concurrent_pids_per_slot: int = 128,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        if concurrent_execution_attested and not (
            runtime_execution_attested
            and concurrent_workspace_access_attested
            and concurrent_max_slots > 1
            and concurrent_total_cpu_millis > 0
            and concurrent_total_memory_mb > 0
            and concurrent_total_pids > 0
            and concurrent_pids_per_slot > 0
        ):
            raise ValueError("Docker concurrent slot attestation requires runtime/workspace and aggregate budgets")
        self._docker = docker_binary
        self._attested = attested
        self._runtime_execution_attested = runtime_execution_attested
        self._concurrent_capabilities = {
            "concurrent_isolated_execution": concurrent_execution_attested,
            "persistent_runtime_session_home": concurrent_execution_attested,
            "concurrent_workspace_access": concurrent_workspace_access_attested,
            "per_run_model_egress": concurrent_execution_attested,
            "max_concurrent_slots": concurrent_max_slots if concurrent_execution_attested else 1,
            "concurrent_total_cpu_millis": concurrent_total_cpu_millis,
            "concurrent_total_memory_mb": concurrent_total_memory_mb,
            "concurrent_total_pids": concurrent_total_pids,
            "concurrent_pids_per_slot": concurrent_pids_per_slot,
        }
        self._runner = runner or self._subprocess
        self._slot_lock = threading.RLock()
        self._active_slots: set[tuple[str, str, int]] = set()
        self._slot_home_ids: dict[tuple[str, str, int], str] = {}

    @staticmethod
    def _subprocess(args: Sequence[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(args),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )

    def _call(self, *args: str, timeout: int = 30) -> str:
        try:
            result = self._runner((self._docker, *args), timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("DOCKER_PROVIDER_UNAVAILABLE") from error
        if result.returncode != 0:
            raise RuntimeError("DOCKER_PROVIDER_OPERATION_FAILED")
        return result.stdout.strip()

    def availability(self, runtime_class: str = "default") -> SandboxProviderAvailability:
        if not self._attested:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Docker Provider 尚未完成宿主加固、隔离和回收验收",
                self._CAPABILITIES,
            )
        if runtime_class not in self._CAPABILITIES.runtime_classes:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Docker Runtime 类别不受支持",
                self._CAPABILITIES,
            )
        try:
            runtimes = json.loads(self._call("info", "--format", "{{json .Runtimes}}"))
        except (RuntimeError, json.JSONDecodeError):
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                "Docker Engine 不可用或 Runtime 能力读取失败",
                self._CAPABILITIES,
            )
        required = "runsc" if runtime_class == "runsc" else "runc"
        if not isinstance(runtimes, dict) or required not in runtimes:
            return SandboxProviderAvailability(
                SandboxProviderState.UNAVAILABLE,
                f"Docker Runtime {required} 未注册",
                self._CAPABILITIES,
            )
        return SandboxProviderAvailability(
            SandboxProviderState.AVAILABLE,
            (
                "Docker Runtime 与 Sandbox 内 Run 执行已通过部署验收"
                if self._runtime_execution_attested
                else "Docker 生命周期已验收；Run Runtime 执行尚未验收"
            ),
            replace(
                self._CAPABILITIES,
                runtime_execution=self._runtime_execution_attested,
                **self._concurrent_capabilities,
            ),
        )

    def create(self, spec: SandboxLaunchSpec) -> SandboxHandle:
        availability = self.availability(spec.policy.runtime_class)
        if availability.state is not SandboxProviderState.AVAILABLE:
            raise RuntimeError("SANDBOX_PROVIDER_UNAVAILABLE")
        if not _PINNED_IMAGE.fullmatch(spec.image_ref):
            raise ValueError("sandbox image must be pinned by sha256 digest")
        if spec.policy.network_policy != "default-deny":
            raise ValueError("Docker Provider only supports default-deny until an egress proxy is configured")
        if not _SANDBOX_INSTANCE_ID.fullmatch(spec.sandbox_instance_id):
            raise ValueError("sandbox instance identifier is invalid")
        volume_name = self._workspace_volume_name(spec.sandbox_instance_id)
        self._call(
            "volume", "create", "--driver", "local",
            "--opt", "type=tmpfs",
            "--opt", "device=tmpfs",
            "--opt", "o=size=512m,uid=65532,gid=65532,mode=0770",
            "--label", "agent-platform.managed=true",
            "--label", "agent-platform.platform=" + self._hash(spec.platform_id),
            "--label", "agent-platform.tenant=" + self._hash(spec.tenant_id),
            "--label", "agent-platform.instance=" + spec.sandbox_instance_id,
            volume_name,
        )
        runtime_home_volume = None
        if spec.runtime_home_volume_id is not None:
            runtime_home_volume = self._runtime_home_volume_name(spec.runtime_home_volume_id)
            self._call(
                "volume", "create", "--label", "agent-platform.managed=true",
                "--label", "agent-platform.runtime-home=true", runtime_home_volume,
            )
            self._call(
                "run", "--rm", "--network", "none", "--read-only", "--user", "0:0",
                "--cap-drop", "ALL", "--cap-add", "CHOWN",
                "--security-opt", "no-new-privileges:true",
                "--mount", f"type=volume,src={runtime_home_volume},dst=/runtime-home,volume-nocopy",
                "--entrypoint", "chown", spec.image_ref, "65532:65532", "/runtime-home",
            )
        args = [
            "create",
            "--name",
            "agent-sandbox-" + spec.sandbox_instance_id.lower(),
            "--label",
            "agent-platform.managed=true",
            "--label",
            "agent-platform.platform=" + self._hash(spec.platform_id),
            "--label",
            "agent-platform.tenant=" + self._hash(spec.tenant_id),
            "--label",
            "agent-platform.instance=" + spec.sandbox_instance_id,
            "--label",
            "agent-platform.run=" + self._hash(spec.run_id),
            "--runtime",
            "runsc" if spec.policy.runtime_class == "runsc" else "runc",
            "--network",
            "none",
            "--user",
            "65532:65532",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            str(spec.host_pids_limit or 128),
            "--memory",
            f"{spec.profile.memory_mb if spec.host_pids_limit else min(spec.policy.memory_limit_mb, spec.profile.memory_mb)}m",
            "--cpus",
            f"{(spec.profile.cpu_limit * 1000 if spec.host_pids_limit else min(spec.policy.cpu_limit_millis, spec.profile.cpu_limit * 1000)) / 1000:.3f}",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=64m",
            "--tmpfs",
            "/run/agent-platform-slots:rw,nosuid,nodev,uid=65532,gid=65532,mode=0700,size=4m",
            "--tmpfs",
            "/run/native-cache:rw,exec,nosuid,nodev,uid=65532,gid=65532,mode=0700,size=32m",
            "--env",
            "DSH_BIN=/opt/dsh/node_modules/.bin/dsh",
            "--env",
            "NARB_NATIVE_CACHE_DIR=/run/native-cache",
            "--mount",
            f"type=volume,src={volume_name},dst=/workspace,volume-nocopy",
        ]
        if runtime_home_volume is not None:
            args.extend(["--mount", f"type=volume,src={runtime_home_volume},dst=/runtime-home,volume-nocopy"])
        else:
            args.extend(["--tmpfs", "/runtime-home:rw,noexec,nosuid,nodev,uid=65532,gid=65532,mode=0700,size=128m"])
        args.extend(["--workdir", "/workspace"])
        args.extend([spec.image_ref, "tail", "-f", "/dev/null"])
        try:
            container_id = self._call(*args)
        except Exception:
            self._call("volume", "rm", "--force", volume_name)
            raise
        if not _CONTAINER_ID.fullmatch(container_id):
            self._call("volume", "rm", "--force", volume_name)
            raise RuntimeError("DOCKER_PROVIDER_INVALID_HANDLE")
        return SandboxHandle(self.provider_kind, container_id, spec.sandbox_instance_id)

    def sync_workspace_in(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        """把显式授权的每个 Workspace 放进独立子目录，不合并 Conversation 文件。"""
        self._validate_handle(handle)
        mounts = resolve_sandbox_workspace_mounts(spec)
        if not mounts:
            return 0
        buffer = io.BytesIO()
        total_files = 0
        with tarfile.open(fileobj=buffer, mode="w") as archive:
            for mount in mounts:
                root = mount.workspace_root
                workspace_id = mount.workspace_id
                root_entry = tarfile.TarInfo(workspace_id)
                root_entry.type = tarfile.DIRTYPE
                # 隔离槽位使用不同 UID；共享工作区只通过专用 GID 协作读写。
                root_entry.mode = 0o770
                archive.addfile(root_entry)
                file_count = 0
                total_bytes = 0
                for parent, directories, filenames in os.walk(root, followlinks=False):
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
                        file_count += 1
                        total_bytes += info.st_size
                        if file_count > mount.max_files or total_bytes > mount.max_total_bytes:
                            raise ValueError("Workspace exceeds sandbox file or byte quotas")
                        relative = normalize_workspace_path(candidate.relative_to(root).as_posix())
                        data = candidate.read_bytes()
                        entry = tarfile.TarInfo(f"{workspace_id}/{relative}")
                        entry.size = len(data)
                        entry.mode = 0o660
                        archive.addfile(entry, io.BytesIO(data))
                total_files += file_count
        self._archive_call(
            (self._docker, "exec", "-i", handle.opaque_ref, "tar", "-xf", "-", "-C", "/workspace"),
            input_bytes=buffer.getvalue(),
            timeout=60,
        )
        return total_files

    def sync_workspace_out(self, handle: SandboxHandle, spec: SandboxLaunchSpec) -> int:
        """按沙箱子目录分别验证并回写，不把其他 Workspace 内容并入当前 Conversation。"""
        self._validate_handle(handle)
        count = 0
        for mount in resolve_sandbox_workspace_mounts(spec):
            archive_bytes = self._archive_call(
                (
                    self._docker,
                    "exec",
                    handle.opaque_ref,
                    "tar",
                    "-cf",
                    "-",
                    "-C",
                    f"/workspace/{mount.workspace_id}",
                    ".",
                ),
                timeout=60,
            )
            files: dict[str, bytes] = {}
            total_bytes = 0
            with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*") as archive:
                for entry in archive.getmembers():
                    if entry.name in {"", ".", mount.workspace_id}:
                        continue
                    if not entry.isfile():
                        if entry.isdir():
                            continue
                        raise PermissionError("Sandbox output contains a symlink or special file")
                    relative = normalize_workspace_path(entry.name)
                    if Path(relative).suffix.lower() not in mount.allowed_extensions:
                        continue
                    if entry.size > mount.max_file_bytes:
                        raise ValueError("Sandbox output exceeds the per-file quota")
                    total_bytes += entry.size
                    if len(files) + 1 > mount.max_files or total_bytes > mount.max_total_bytes:
                        raise ValueError("Sandbox output exceeds the file or byte quotas")
                    stream = archive.extractfile(entry)
                    if stream is None:
                        raise PermissionError("Sandbox output file cannot be read")
                    files[relative] = stream.read(entry.size + 1)
                    if len(files[relative]) != entry.size:
                        raise ValueError("Sandbox output changed while being collected")
            self._replace_allowed_files(mount.workspace_root, files, mount.allowed_extensions)
            count += len(files)
        return count

    def execute_runtime(
        self,
        handle: SandboxHandle,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: ModelEgressHandler | None = None,
    ) -> bytes:
        """仅启动镜像内固定 Runtime 入口；不接受请求方传入命令或参数。"""

        self._validate_handle(handle)
        if not isinstance(payload, bytes) or not 0 < len(payload) <= 32 * 1024 * 1024:
            raise ValueError("sandbox Runtime request is empty or too large")
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError("sandbox Runtime timeout is invalid")
        return execute_runtime_command(
            (
                self._docker,
                "exec",
                "-i",
                handle.opaque_ref,
                "python",
                "-m",
                "agent_platform.adapters.sandbox.runtime_entrypoint",
            ),
            payload,
            timeout_seconds=timeout_seconds,
            on_model_egress=on_model_egress,
        )

    def start_execution_slot(
        self, handle: SandboxHandle, spec: SandboxLaunchSpec, *, fencing_token: int
    ) -> SandboxExecutionSlot:
        """在同一宿主容器登记 Run 槽位，容器总预算约束所有并发进程。"""
        self._validate_handle(handle)
        capabilities = self.availability(spec.policy.runtime_class).capabilities
        if not capabilities.concurrent_isolated_execution:
            raise RuntimeError("SANDBOX_CONCURRENCY_UNAVAILABLE")
        if self.inspect(handle) is not SandboxProviderState.RUNNING:
            raise RuntimeError("DOCKER_PROVIDER_STATE_UNKNOWN")
        if (
            spec.sandbox_instance_id != handle.sandbox_instance_id
            or not _WORKSPACE_ID.fullmatch(spec.run_id)
            or fencing_token < 1
            or spec.slot_cpu_limit_millis is None
            or spec.slot_memory_limit_mb is None
            or spec.slot_pids_limit is None
        ):
            raise ValueError("execution slot request is missing its fenced resource budget")
        if spec.runtime_home_id is None:
            raise ValueError("shared-container slot requires a Session Home identifier")
        workspace_mounts = resolve_sandbox_workspace_mounts(spec)
        workspace_ids = tuple(spec.authorized_workspace_ids) or tuple(
            mount.workspace_id for mount in workspace_mounts
        )
        if workspace_ids:
            for workspace_id in workspace_ids:
                self._call(
                    "exec", handle.opaque_ref, "mkdir", "-p",
                    f"/workspace/{workspace_id}",
                    f"/workspace/.deleted/{workspace_id}",
                )
        home_path = f"/runtime-home/sessions/{spec.runtime_home_id}"
        active_path = self._slot_path(spec.run_id, fencing_token, "active")
        run_tmp_path = f"/tmp/agent-platform-runs/{spec.run_id}-{fencing_token}"
        slot_runtime_path = f"/run/native-cache/agent-platform-runs/{spec.run_id}-{fencing_token}"
        self._call(
            "exec", handle.opaque_ref, "mkdir", "-p", home_path, run_tmp_path,
            slot_runtime_path,
            "/run/agent-platform-slots",
        )
        self._call("exec", handle.opaque_ref, "touch", active_path)
        slot_key = (handle.opaque_ref, spec.run_id, fencing_token)
        with self._slot_lock:
            self._active_slots.add(slot_key)
            self._slot_home_ids[slot_key] = spec.runtime_home_id
        return SandboxExecutionSlot(
            handle.sandbox_instance_id, spec.run_id, handle.opaque_ref, fencing_token,
        )

    def execute_slot(
        self,
        slot: SandboxExecutionSlot,
        payload: bytes,
        *,
        timeout_seconds: int,
        on_model_egress: ModelEgressHandler | None = None,
    ) -> bytes:
        """在宿主容器内以独立进程组运行固定 Runtime 入口。"""
        self._validate_execution_slot(slot)
        if self.inspect_execution_slot(slot) is not SandboxProviderState.RUNNING:
            raise RuntimeError("DOCKER_PROVIDER_SLOT_NOT_RUNNING")
        if not isinstance(payload, bytes) or not 0 < len(payload) <= 32 * 1024 * 1024:
            raise ValueError("sandbox Runtime request is empty or too large")
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError("sandbox Runtime timeout is invalid")
        slot_key = (slot.opaque_ref, slot.run_id, slot.fencing_token)
        with self._slot_lock:
            runtime_home_id = self._slot_home_ids.get(slot_key)
        if runtime_home_id is None:
            raise RuntimeError("DOCKER_PROVIDER_SLOT_NOT_FOUND")
        return execute_runtime_command(
            (self._docker, "exec", "-i", "-e",
             "AGENT_PLATFORM_RUNTIME_HOME=/runtime-home/sessions/" + runtime_home_id, "-e",
             "AGENT_PLATFORM_SLOT_PID_FILE=" + self._slot_path(slot.run_id, slot.fencing_token, "pid"),
             "-e", "AGENT_PLATFORM_SLOT_ACTIVE_FILE=" + self._slot_path(slot.run_id, slot.fencing_token, "active"),
             "-e", "TMPDIR=" + f"/tmp/agent-platform-runs/{slot.run_id}-{slot.fencing_token}",
             "-e", "NARB_NATIVE_CACHE_DIR=" + f"/run/native-cache/agent-platform-runs/{slot.run_id}-{slot.fencing_token}",
             slot.opaque_ref, "python", "-m",
             "agent_platform.adapters.sandbox.runtime_entrypoint"),
            payload,
            timeout_seconds=timeout_seconds,
            on_model_egress=on_model_egress,
        )

    def inspect_execution_slot(self, slot: SandboxExecutionSlot) -> SandboxProviderState:
        """确认同一宿主仍运行且该 Run 槽位标记仍有效。"""
        self._validate_execution_slot_shape(slot)
        try:
            state = self._call("inspect", "--format", "{{.State.Status}}", slot.opaque_ref).lower()
        except RuntimeError:
            return SandboxProviderState.UNKNOWN
        if state == "running":
            try:
                self._call(
                    "exec", slot.opaque_ref, "test", "-f",
                    self._slot_path(slot.run_id, slot.fencing_token, "active"),
                )
            except RuntimeError:
                return SandboxProviderState.STOPPED
            return SandboxProviderState.RUNNING
        if state in {"created", "restarting", "paused"}:
            return SandboxProviderState.PROVISIONING
        if state in {"exited", "dead", "removing"}:
            return SandboxProviderState.STOPPED
        return SandboxProviderState.UNKNOWN

    def stop_execution_slot(
        self, slot: SandboxExecutionSlot, *, timeout_seconds: int = 10
    ) -> None:
        """只终止该 Run 在宿主容器内的进程组，不停止宿主或 sibling Run。"""
        self._validate_execution_slot(slot)
        state = self.inspect_execution_slot(slot)
        if state is SandboxProviderState.UNKNOWN:
            raise RuntimeError("DOCKER_PROVIDER_SLOT_STATE_UNKNOWN")
        if state is not SandboxProviderState.STOPPED:
            pid_path = self._slot_path(slot.run_id, slot.fencing_token, "pid")
            active_path = self._slot_path(slot.run_id, slot.fencing_token, "active")
            # 先撤销进程启动标记，再查 PID，避免取消与 Runtime 刚启动时竞争。
            self._call("exec", slot.opaque_ref, "rm", "-f", active_path)
            script = (
                "p=$(cat \"$1\" 2>/dev/null || true); "
                "case \"$p\" in ''|*[!0-9]*) p='';; esac; "
                "if [ -n \"$p\" ]; then kill -TERM -- \"-$p\" 2>/dev/null || true; "
                "n=0; while kill -0 \"$p\" 2>/dev/null && [ \"$n\" -lt 40 ]; do "
                "sleep 0.05; n=$((n+1)); done; "
                "if kill -0 \"$p\" 2>/dev/null; then kill -KILL -- \"-$p\" 2>/dev/null || true; fi; fi; "
                "rm -f \"$1\""
            )
            self._call(
                "exec", slot.opaque_ref, "sh", "-c", script, "slot-stop", pid_path,
                timeout=max(5, timeout_seconds),
            )

    def destroy_execution_slot(self, slot: SandboxExecutionSlot) -> None:
        """清除 Run 临时目录及槽位标记，不删除共享宿主容器。"""
        if self.inspect_execution_slot(slot) is not SandboxProviderState.STOPPED:
            raise RuntimeError("DOCKER_PROVIDER_SLOT_NOT_STOPPED")
        active_path = self._slot_path(slot.run_id, slot.fencing_token, "active")
        run_tmp_path = f"/tmp/agent-platform-runs/{slot.run_id}-{slot.fencing_token}"
        slot_runtime_path = f"/run/native-cache/agent-platform-runs/{slot.run_id}-{slot.fencing_token}"
        try:
            self._call("exec", slot.opaque_ref, "rm", "-f", active_path)
            self._call("exec", slot.opaque_ref, "rm", "-rf", run_tmp_path)
            self._call("exec", slot.opaque_ref, "rm", "-rf", slot_runtime_path)
        except RuntimeError:
            if self.inspect(SandboxHandle(self.provider_kind, slot.opaque_ref, slot.sandbox_instance_id)) is not SandboxProviderState.STOPPED:
                raise
        with self._slot_lock:
            key = (slot.opaque_ref, slot.run_id, slot.fencing_token)
            self._active_slots.discard(key)
            self._slot_home_ids.pop(key, None)

    def _archive_call(
        self,
        args: Sequence[str],
        *,
        input_bytes: bytes | None = None,
        timeout: int,
    ) -> bytes:
        try:
            result = subprocess.run(
                list(args),
                input=input_bytes,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("DOCKER_WORKSPACE_TRANSFER_FAILED") from error
        if result.returncode != 0:
            raise RuntimeError("DOCKER_WORKSPACE_TRANSFER_FAILED")
        return result.stdout

    @staticmethod
    def _validated_workspace_id(spec: SandboxLaunchSpec) -> str:
        if not isinstance(spec.workspace_id, str) or not _WORKSPACE_ID.fullmatch(spec.workspace_id):
            raise ValueError("Sandbox workspace_id is invalid")
        return spec.workspace_id

    @staticmethod
    def _validated_workspace_root(spec: SandboxLaunchSpec) -> Path:
        if spec.workspace_root is None:
            raise ValueError("Sandbox Workspace root is required for synchronization")
        root = spec.workspace_root
        if root.is_symlink() or not root.is_dir() or root.resolve() != root:
            raise PermissionError("authorized workspace must be a canonical real directory")
        return root

    @staticmethod
    def _replace_allowed_files(
        root: Path, output_files: dict[str, bytes], allowed_extensions: tuple[str, ...]
    ) -> None:
        """只替换策略允许的普通文本文件；避免跟随容器或宿主符号链接。"""
        for parent, directories, filenames in os.walk(root, topdown=False, followlinks=False):
            parent_path = Path(parent)
            for name in filenames:
                target = parent_path / name
                info = target.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    raise PermissionError("Workspace contains a symlink or special file")
                if target.suffix.lower() in allowed_extensions:
                    target.unlink()
            for name in directories:
                target = parent_path / name
                info = target.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    raise PermissionError("Workspace contains a symlink or special directory")
                if not any(target.iterdir()):
                    target.rmdir()
        for relative, content in output_files.items():
            target = root / relative
            current = root
            for part in Path(relative).parts[:-1]:
                current = current / part
                if current.exists() or current.is_symlink():
                    info = current.lstat()
                    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                        raise PermissionError("Workspace output path traverses a symlink or special directory")
                else:
                    current.mkdir(mode=0o700)
                if current.resolve() != current:
                    raise PermissionError("Workspace output path traverses a symlink or special directory")
            if target.exists() or target.is_symlink():
                info = target.lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    raise PermissionError("Workspace output targets a symlink or special file")
            descriptor = os.open(
                target,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(content)

    def start(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        self._call("start", handle.opaque_ref)

    def inspect(self, handle: SandboxHandle) -> SandboxProviderState:
        self._validate_handle(handle)
        try:
            state = self._call(
                "inspect", "--format", "{{.State.Status}}", handle.opaque_ref
            ).lower()
        except RuntimeError:
            return SandboxProviderState.UNKNOWN
        if state == "running":
            return SandboxProviderState.RUNNING
        if state in {"created", "restarting", "paused"}:
            return SandboxProviderState.PROVISIONING
        if state in {"exited", "dead", "removing"}:
            return SandboxProviderState.STOPPED
        return SandboxProviderState.UNKNOWN

    def stop(self, handle: SandboxHandle, *, timeout_seconds: int = 10) -> None:
        self._validate_handle(handle)
        state = self.inspect(handle)
        if state is SandboxProviderState.STOPPED:
            return
        if state is SandboxProviderState.UNKNOWN:
            raise RuntimeError("DOCKER_PROVIDER_STATE_UNKNOWN")
        self._call("stop", "--time", str(max(1, min(timeout_seconds, 60))), handle.opaque_ref, timeout=timeout_seconds + 5)

    def destroy(self, handle: SandboxHandle) -> None:
        self._validate_handle(handle)
        slot_ids = self._call(
            "ps", "--all", "--quiet", "--filter",
            "label=agent-platform.instance=" + handle.sandbox_instance_id,
            "--filter", "label=agent-platform.slot=true",
        ).split()
        if slot_ids:
            self._call("rm", "--force", *slot_ids)
        try:
            result = self._runner(
                (self._docker, "rm", "--force", handle.opaque_ref),
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError("DOCKER_PROVIDER_UNAVAILABLE") from error
        if result.returncode != 0 and "No such container" not in result.stderr:
            raise RuntimeError("DOCKER_PROVIDER_OPERATION_FAILED")
        volume = self._workspace_volume_name(handle.sandbox_instance_id)
        volume_result = self._runner((self._docker, "volume", "rm", "--force", volume), timeout=30)
        if volume_result.returncode != 0 and "No such volume" not in volume_result.stderr:
            raise RuntimeError("DOCKER_PROVIDER_OPERATION_FAILED")

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def _workspace_volume_name(sandbox_instance_id: str) -> str:
        if not _SANDBOX_INSTANCE_ID.fullmatch(sandbox_instance_id):
            raise ValueError("sandbox instance identifier is invalid")
        return "agent-sandbox-workspace-" + sandbox_instance_id

    @staticmethod
    def _runtime_home_volume_name(runtime_home_id: str) -> str:
        if _RUNTIME_HOME_ID.fullmatch(runtime_home_id) is None:
            raise ValueError("runtime home identifier is invalid")
        return "agent-sandbox-user-home-" + runtime_home_id

    @staticmethod
    def _slot_path(run_id: str, fencing_token: int, suffix: str) -> str:
        """槽位文件名只接受受控 Run ID 与正 fencing token，避免容器内路径注入。"""
        if not _WORKSPACE_ID.fullmatch(run_id) or fencing_token < 1 or suffix not in {"pid", "active"}:
            raise ValueError("execution slot path is invalid")
        return f"/run/agent-platform-slots/{run_id}-{fencing_token}.{suffix}"

    @staticmethod
    def _slot_container_name(sandbox_instance_id: str, run_id: str) -> str:
        if not _SANDBOX_INSTANCE_ID.fullmatch(sandbox_instance_id) or not _WORKSPACE_ID.fullmatch(run_id):
            raise ValueError("sandbox slot identifiers are invalid")
        return "agent-sandbox-slot-" + sandbox_instance_id + "-" + run_id

    def _validate_handle(self, handle: SandboxHandle) -> None:
        if (
            not isinstance(handle, SandboxHandle)
            or handle.provider_kind != self.provider_kind
            or not _CONTAINER_ID.fullmatch(handle.opaque_ref)
        ):
            raise ValueError("sandbox handle does not belong to this Docker Provider")

    def _validate_execution_slot_shape(self, slot: SandboxExecutionSlot) -> None:
        if (
            not isinstance(slot, SandboxExecutionSlot)
            or not _SANDBOX_INSTANCE_ID.fullmatch(slot.sandbox_instance_id)
            or not _WORKSPACE_ID.fullmatch(slot.run_id)
            or not _CONTAINER_ID.fullmatch(slot.opaque_ref)
        ):
            raise ValueError("execution slot does not belong to this Docker Provider")

    def _validate_execution_slot(self, slot: SandboxExecutionSlot) -> None:
        self._validate_execution_slot_shape(slot)
        if self.inspect_execution_slot(slot) is SandboxProviderState.UNKNOWN:
            raise ValueError("execution slot fencing labels or provider state are unknown")

    @classmethod
    def _slot_labels_match(cls, slot: SandboxExecutionSlot, labels: object) -> bool:
        return bool(
            isinstance(labels, dict)
            and labels.get("agent-platform.slot") == "true"
            and labels.get("agent-platform.instance") == slot.sandbox_instance_id
            and labels.get("agent-platform.run") == cls._hash(slot.run_id)
            and labels.get("agent-platform.fencing") == str(slot.fencing_token)
        )
