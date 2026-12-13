from fastapi.testclient import TestClient

from agent_platform.adapters.identity.fake import FakeIdentityProvider
from agent_platform.api.app import create_app
from agent_platform.domain.artifacts import ArtifactStatus, ArtifactVisibility
from agent_platform.ports.workspaces import WorkspaceProfile


def test_conversation_workspace_and_artifact_api_enforce_participant_and_ready_state() -> None:
    client = TestClient(create_app(mode="fake"))
    admin = {"X-Fake-User": "admin-local"}
    identity = FakeIdentityProvider().resolve_identity("admin-local")
    conversation = client.post(
        "/api/v1/conversations", headers=admin,
        json={"title": "文件验收", "is_group": False},
    )
    assert conversation.status_code == 201, conversation.text
    conversation_id = conversation.json()["id"]

    profile = WorkspaceProfile(
        "workspace-api-profile", mode="persistent", files=True, persistent=True,
        file_operations=("read", "create", "edit"),
    )
    client.app.state.catalog_service.repository.save_workspace_profile(identity, profile)
    workspace = client.app.state.workspace_service.ensure_workspace(
        identity, conversation_id,
        workspace_profile_id=profile.profile_id, workspace_profile_version=1,
        storage_ref="workspace:opaque-ref",
    )

    status = client.get(f"/api/v1/conversations/{conversation_id}/workspace", headers=admin)
    assert status.status_code == 200
    assert status.json()["workspace_id"] == workspace.workspace_id
    assert status.json()["file_operations"] == ["read", "create", "edit"]
    assert "storage_ref" not in status.text and "/var/lib" not in status.text
    file_page = client.get(f"/api/v1/conversations/{conversation_id}/workspace/files", headers=admin)
    assert file_page.status_code == 200 and file_page.json()["items"] == []

    artifact = client.app.state.artifact_service.create_bytes(
        identity, conversation_id, None, None, "run-file-api", "summary.txt",
        b"summary body", "text/plain", "fake",
        visibility=ArtifactVisibility.USER, status=ArtifactStatus.SCANNING,
    )
    pending = client.get(f"/api/v1/artifacts/{artifact.artifact_id}/preview", headers=admin)
    assert pending.status_code == 400
    assert pending.json()["code"] == "ARTIFACT_NOT_READY"
    client.app.state.artifact_service.transition(identity, artifact.artifact_id, ArtifactStatus.READY)
    page = client.get(f"/api/v1/conversations/{conversation_id}/artifacts", headers=admin)
    assert page.status_code == 200
    assert page.json()["items"][0]["artifact_id"] == artifact.artifact_id
    preview = client.get(f"/api/v1/artifacts/{artifact.artifact_id}/preview", headers=admin)
    assert preview.status_code == 200 and preview.json()["content"] == "summary body"
    download = client.get(f"/api/v1/artifacts/{artifact.artifact_id}/download", headers=admin)
    assert download.status_code == 200 and download.content == b"summary body"

    member_identity = FakeIdentityProvider().resolve_identity("member-local")
    client.app.state.conversation_service._participants[
        (identity.platform_id, identity.tenant_id, conversation_id)
    ].add(member_identity.user_id)
    member = {"X-Fake-User": "member-local"}
    assert client.get(f"/api/v1/conversations/{conversation_id}/workspace/files", headers=member).status_code == 200
    assert client.get(f"/api/v1/conversations/{conversation_id}/artifacts", headers=member).status_code == 200
    assert client.post(
        f"/api/v1/conversations/{conversation_id}/workspace/files", headers=member, json={}
    ).status_code == 405

    other_tenant = client.get(
        f"/api/v1/conversations/{conversation_id}/artifacts",
        headers={"X-Fake-User": "admin-other"},
    )
    assert other_tenant.status_code == 404
    client.close()
