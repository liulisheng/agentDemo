"""将单员工 Run 的工作区文件快照收集为幂等、不可变 Artifact。"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from agent_platform.application.artifacts import ArtifactService
from agent_platform.application.conversation_workspaces import ConversationWorkspaceService
from agent_platform.domain.artifacts import ArtifactStatus, ArtifactVisibility, ExecutionArtifact
from agent_platform.domain.common import DomainError
from agent_platform.domain.identity import IdentityContext
from agent_platform.domain.workspaces import WorkspaceFileState
from agent_platform.ports.workspaces import WorkspaceProfile


@dataclass(frozen=True, slots=True)
class WorkspaceCollectionFailure:
    """不包含文件正文或宿主路径的单文件收集错误摘要。"""

    relative_path: str | None
    error_code: str


@dataclass(frozen=True, slots=True)
class WorkspaceCollectionResult:
    """一次 Run 工作区清单扫描的可观察结果。"""

    artifacts: tuple[ExecutionArtifact, ...]
    unchanged_files: int
    tombstoned_files: int
    failures: tuple[WorkspaceCollectionFailure, ...]
    manifest_revision: int

    @property
    def status(self) -> str:
        if self.failures:
            return "PARTIAL_FAILED" if self.artifacts else "FAILED"
        return "SUCCEEDED"


class WorkspaceArtifactCollector:
    """扫描固定 Run 工作区，校验文本内容并写入租户 ObjectStore/Artifact。"""

    def __init__(
        self,
        workspace_service: ConversationWorkspaceService,
        artifact_service: ArtifactService,
        workspace_provider,
        profile_lookup: Callable[..., WorkspaceProfile],
        *,
        scanner: Callable[[str, bytes], None] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._workspaces = workspace_service
        self._artifacts = artifact_service
        self._provider = workspace_provider
        self._profile_lookup = profile_lookup
        self._scanner = scanner or self._scan_text_file
        self._clock = clock or (lambda: datetime.now(UTC))

    def collect(
        self,
        identity: IdentityContext,
        *,
        workspace_id: str,
        conversation_id: str,
        workspace_profile_id: str,
        workspace_profile_version: int,
        run_id: str,
        worker_id: str,
        fencing_token: int,
        source_engine: str | None,
        publish_artifacts: bool = True,
    ) -> WorkspaceCollectionResult:
        workspace = self._workspaces.validate_run_workspace(
            identity,
            workspace_id,
            conversation_id=conversation_id,
            workspace_profile_id=workspace_profile_id,
            workspace_profile_version=workspace_profile_version,
        )
        profile = self._profile_lookup(
            identity, workspace_profile_id, version=workspace_profile_version
        )
        revision = workspace.manifest_revision
        artifacts: list[ExecutionArtifact] = []
        failures: list[WorkspaceCollectionFailure] = []
        unchanged = 0
        tombstoned = 0

        try:
            files = self._provider.scan_files(workspace, profile)
        except Exception as error:  # noqa: BLE001 - provider errors never expose host paths
            return WorkspaceCollectionResult(
                (),
                0,
                0,
                (WorkspaceCollectionFailure(None, self._stable_error(error)),),
                revision,
            )

        existing_by_path = {
            item.relative_path: item
            for item in self._workspaces.list_files_for_run(
                identity,
                workspace_id,
                run_id=run_id,
                worker_id=worker_id,
                fencing_token=fencing_token,
                include_deleted=True,
            )
            if item.state is WorkspaceFileState.ACTIVE
        }
        for file in files:
            previous = existing_by_path.get(file.relative_path)
            if previous is not None and previous.content_sha256 == file.content_sha256 and (
                previous.artifact_id or not publish_artifacts
            ):
                unchanged += 1
                continue
            try:
                artifact = None
                if publish_artifacts:
                    artifact_id = self._artifact_id(
                        identity.tenant_id, conversation_id, run_id, file.relative_path, file.content_sha256
                    )
                    artifact = self._get_existing_artifact(identity, artifact_id)
                    if artifact is None:
                        artifact = self._artifacts.create_bytes(
                            identity,
                            conversation_id,
                            None,
                            None,
                            run_id,
                            file.relative_path.rsplit("/", 1)[-1],
                            file.content,
                            file.mime_type,
                            source_engine,
                            visibility=ArtifactVisibility.USER,
                            artifact_id=artifact_id,
                            status=ArtifactStatus.SCANNING,
                        )
                if artifact is None:
                    try:
                        self._scanner(file.relative_path, file.content)
                    except Exception:
                        failures.append(WorkspaceCollectionFailure(file.relative_path, "ARTIFACT_SCAN_REJECTED"))
                        continue
                elif artifact.status is ArtifactStatus.SCANNING:
                    try:
                        self._scanner(file.relative_path, file.content)
                        artifact = self._artifacts.transition(
                            identity, artifact.artifact_id, ArtifactStatus.READY
                        )
                    except Exception:
                        artifact = self._artifacts.transition(
                            identity, artifact.artifact_id, ArtifactStatus.FAILED
                        )
                        failures.append(WorkspaceCollectionFailure(file.relative_path, "ARTIFACT_SCAN_REJECTED"))
                elif artifact.status is ArtifactStatus.FAILED:
                    failures.append(WorkspaceCollectionFailure(file.relative_path, "ARTIFACT_SCAN_REJECTED"))
                    continue
                updated_workspace = self._workspaces.record_file(
                    identity,
                    workspace_id,
                    relative_path=file.relative_path,
                    content=file.content,
                    run_id=run_id,
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    expected_revision=revision,
                    artifact_id=artifact.artifact_id if artifact is not None else None,
                    mime_type=file.mime_type,
                )
                revision = updated_workspace.manifest_revision
                if artifact is not None:
                    artifacts.append(artifact)
            except Exception as error:  # noqa: BLE001 - keep collecting other completed files
                failures.append(WorkspaceCollectionFailure(file.relative_path, self._stable_error(error)))

        # 删除区元数据只存相对路径和摘要；数据字节留在 Provider 隔离目录中。
        for deleted in self._provider.list_deleted_files(workspace):
            relative_path = deleted.get("relative_path")
            expires_at = deleted.get("expires_at")
            deleted_at_value = deleted.get("deleted_at")
            if (
                not isinstance(relative_path, str)
                or not isinstance(expires_at, (int, float))
                or not isinstance(deleted_at_value, (int, float))
            ):
                continue
            existing = existing_by_path.get(relative_path)
            if existing is None:
                continue
            try:
                self._workspaces.record_tool_deletion(
                    identity,
                    workspace_id,
                    relative_path,
                    run_id=run_id,
                    worker_id=worker_id,
                    fencing_token=fencing_token,
                    expected_revision=revision,
                    deleted_at=datetime.fromtimestamp(float(deleted_at_value), UTC),
                    delete_expires_at=datetime.fromtimestamp(float(expires_at), UTC),
                )
                revision += 1
                tombstoned += 1
            except Exception as error:  # noqa: BLE001
                failures.append(WorkspaceCollectionFailure(relative_path, self._stable_error(error)))
        return WorkspaceCollectionResult(tuple(artifacts), unchanged, tombstoned, tuple(failures), revision)

    def _get_existing_artifact(
        self, identity: IdentityContext, artifact_id: str
    ) -> ExecutionArtifact | None:
        try:
            return self._artifacts.repository.get_artifact(identity, artifact_id)
        except DomainError as error:
            if error.code == "RESOURCE_NOT_FOUND":
                return None
            raise

    @staticmethod
    def _artifact_id(
        tenant_id: str, conversation_id: str, run_id: str, relative_path: str, content_sha256: str
    ) -> str:
        canonical = "\x1f".join((tenant_id, conversation_id, run_id, relative_path, content_sha256))
        raw = hashlib.sha256(canonical.encode("utf-8")).digest()[:16]
        return base64.b32encode(raw).decode("ascii").lower().rstrip("=")

    @staticmethod
    def _stable_error(error: Exception) -> str:
        if isinstance(error, DomainError):
            return error.code
        if isinstance(error, PermissionError):
            return "WORKSPACE_ACCESS_DENIED"
        if isinstance(error, FileNotFoundError):
            return "WORKSPACE_FILE_NOT_FOUND"
        if isinstance(error, ValueError):
            return "WORKSPACE_FILE_INVALID"
        return "WORKSPACE_COLLECTION_FAILED"

    @staticmethod
    def _scan_text_file(relative_path: str, content: bytes) -> None:
        suffix = relative_path.rsplit(".", 1)[-1].casefold() if "." in relative_path.rsplit("/", 1)[-1] else ""
        if suffix not in {"txt", "md", "csv", "json"}:
            raise ValueError("unsupported file type")
        if b"\x00" in content:
            raise ValueError("binary content is not allowed in text workspace")
        text = content.decode("utf-8-sig")
        if suffix == "json":
            json.loads(text)
