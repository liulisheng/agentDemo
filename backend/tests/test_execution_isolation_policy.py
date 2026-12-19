import pytest

from agent_platform.domain.execution_isolation import (
    ExecutionIsolationMode,
    ExecutionIsolationPolicy,
    RunExecutionCapabilities,
    SandboxProviderKind,
    SandboxReuseScope,
)
from agent_platform.domain.sandbox import sandbox_scope_hash, sha256_scope_key


def test_policy_resolves_deployment_override_over_tenant_default():
    tenant_default = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
        reuse_scope=SandboxReuseScope.PER_CONVERSATION,
        provider_kind=SandboxProviderKind.DOCKER,
    )
    deployment = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
        reuse_scope=SandboxReuseScope.PER_USER,
        provider_kind=SandboxProviderKind.DOCKER,
        max_active_sandboxes_per_user=2,
    )

    resolved = ExecutionIsolationPolicy.resolve(tenant_default, deployment)

    assert resolved is deployment
    assert resolved.reuse_scope is SandboxReuseScope.PER_USER
    assert resolved.max_active_sandboxes_per_user == 2


def test_policy_uses_tenant_default_when_deployment_inherits():
    tenant_default = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
        reuse_scope=SandboxReuseScope.PER_RUN,
    )

    assert ExecutionIsolationPolicy.resolve(tenant_default, None) is tenant_default


def test_policy_rejects_weakening_platform_sandbox_floor():
    policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.TRUSTED_WORKER,
        trusted_capabilities=("workflow.status.read",),
    )

    with pytest.raises(ValueError, match="平台安全下限"):
        policy.validate_platform_floor(ExecutionIsolationMode.SANDBOX_REQUIRED)

    with pytest.raises(ValueError, match="平台安全下限"):
        ExecutionIsolationPolicy(
            mode=ExecutionIsolationMode.AUTO_CAPABILITY,
        ).validate_platform_floor(ExecutionIsolationMode.SANDBOX_REQUIRED)


def test_worker_mode_requires_a_nonempty_fixed_allowlist():
    with pytest.raises(ValueError, match="固定只读能力"):
        ExecutionIsolationPolicy(
            mode=ExecutionIsolationMode.TRUSTED_WORKER,
            trusted_capabilities=(),
        )


def test_worker_mode_rejects_non_read_only_capability_names():
    with pytest.raises(ValueError, match="固定只读能力"):
        ExecutionIsolationPolicy(
            mode=ExecutionIsolationMode.TRUSTED_WORKER,
            trusted_capabilities=("shell.execute",),
        )


def test_policy_round_trips_stable_mapping():
    policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.SANDBOX_REQUIRED,
        reuse_scope=SandboxReuseScope.PER_USER,
        provider_kind=SandboxProviderKind.KUBERNETES,
        runtime_class="runsc",
        trusted_capabilities=(),
        max_active_sandboxes_per_user=3,
        max_active_sandboxes_per_tenant=20,
        idle_ttl_seconds=600,
    )

    assert ExecutionIsolationPolicy.from_mapping(policy.to_mapping()) == policy


def test_auto_policy_resolves_pure_model_to_worker_and_preserves_old_default():
    automatic = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.AUTO_CAPABILITY)
    resolved = automatic.resolve_for_run_capabilities(
        RunExecutionCapabilities(), trusted_worker_supported=True
    )

    assert resolved.mode is ExecutionIsolationMode.TRUSTED_WORKER
    assert resolved.trusted_capabilities == ("model.inference",)
    assert ExecutionIsolationPolicy.resolve(None, None).mode is ExecutionIsolationMode.SANDBOX_REQUIRED


def test_auto_policy_allows_only_a_fixed_read_only_capability():
    automatic = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.AUTO_CAPABILITY)
    resolved = automatic.resolve_for_run_capabilities(
        RunExecutionCapabilities(capability_ids=("workflow.status.read",)),
        trusted_worker_supported=True,
    )

    assert resolved.mode is ExecutionIsolationMode.TRUSTED_WORKER
    assert resolved.trusted_capabilities == ("workflow.status.read",)


@pytest.mark.parametrize(
    "capabilities",
    [
        RunExecutionCapabilities(has_workspace=True),
        RunExecutionCapabilities(has_mcp=True),
        RunExecutionCapabilities(executes_code=True),
        RunExecutionCapabilities(installs_dependencies=True),
        RunExecutionCapabilities(has_non_read_only_tools=True),
        RunExecutionCapabilities(capability_ids=("unreviewed.read",)),
    ],
)
def test_auto_policy_fails_closed_to_sandbox_for_unsafe_or_unknown_capabilities(capabilities):
    automatic = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.AUTO_CAPABILITY)

    resolved = automatic.resolve_for_run_capabilities(
        capabilities, trusted_worker_supported=True
    )

    assert resolved.mode is ExecutionIsolationMode.SANDBOX_REQUIRED
    assert resolved.trusted_capabilities == ()


def test_auto_policy_uses_sandbox_when_runtime_lacks_trusted_worker_support():
    automatic = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.AUTO_CAPABILITY)

    resolved = automatic.resolve_for_run_capabilities(
        RunExecutionCapabilities(), trusted_worker_supported=False
    )

    assert resolved.mode is ExecutionIsolationMode.SANDBOX_REQUIRED


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_active_sandboxes_per_user": 0},
        {"max_active_sandboxes_per_tenant": 0},
        {"idle_ttl_seconds": -1},
        {"cpu_limit_millis": 0},
        {"memory_limit_mb": 0},
        {"max_execution_seconds": 0},
    ],
)
def test_policy_rejects_invalid_limits(overrides):
    with pytest.raises(ValueError):
        ExecutionIsolationPolicy(**overrides)


def test_sandbox_policy_rejects_unknown_provider():
    with pytest.raises(ValueError, match="provider_kind"):
        ExecutionIsolationPolicy(provider_kind="HOST")


def test_worker_policy_allows_only_selected_trusted_capabilities():
    policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.TRUSTED_WORKER,
        trusted_capabilities=("workflow.status.read",),
    )

    policy.validate_run_capabilities(
        RunExecutionCapabilities(capability_ids=("workflow.status.read",))
    )


@pytest.mark.parametrize(
    "capabilities",
    [
        RunExecutionCapabilities(capability_ids=("employee.directory.read",)),
        RunExecutionCapabilities(has_workspace=True),
        RunExecutionCapabilities(has_mcp=True),
        RunExecutionCapabilities(executes_code=True),
        RunExecutionCapabilities(installs_dependencies=True),
        RunExecutionCapabilities(has_non_read_only_tools=True),
    ],
)
def test_worker_policy_rejects_unapproved_or_executable_capabilities(capabilities):
    policy = ExecutionIsolationPolicy(
        mode=ExecutionIsolationMode.TRUSTED_WORKER,
        trusted_capabilities=("workflow.status.read",),
    )

    with pytest.raises(ValueError):
        policy.validate_run_capabilities(capabilities)


def test_sandbox_policy_accepts_capabilities_that_are_not_worker_safe():
    policy = ExecutionIsolationPolicy(mode=ExecutionIsolationMode.SANDBOX_REQUIRED)

    policy.validate_run_capabilities(
        RunExecutionCapabilities(has_workspace=True, has_mcp=True, executes_code=True)
    )


def test_sandbox_scope_hashes_encode_user_conversation_and_run_boundaries():
    per_user = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_USER,
    )
    per_conversation = ExecutionIsolationPolicy(
        reuse_scope=SandboxReuseScope.PER_CONVERSATION,
    )
    per_run = ExecutionIsolationPolicy(reuse_scope=SandboxReuseScope.PER_RUN)

    user_scope = sandbox_scope_hash(
        per_user,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-a",
        run_id="run-a",
    )
    assert user_scope == sandbox_scope_hash(
        per_user,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-b",
        run_id="run-b",
    )
    assert user_scope != sandbox_scope_hash(
        per_user,
        tenant_id="tenant-b",
        user_id="user-a",
        conversation_id="conversation-a",
        run_id="run-a",
    )
    assert sandbox_scope_hash(
        per_conversation,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-a",
        run_id="run-a",
    ) != sandbox_scope_hash(
        per_conversation,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-b",
        run_id="run-b",
    )
    assert sandbox_scope_hash(
        per_run,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-a",
        run_id="run-a",
    ) != sandbox_scope_hash(
        per_run,
        tenant_id="tenant-a",
        user_id="user-a",
        conversation_id="conversation-a",
        run_id="run-b",
    )
    assert sha256_scope_key("ab", "c") != sha256_scope_key("a", "bc")


def test_per_conversation_scope_requires_conversation_context():
    with pytest.raises(ValueError, match="requires a Conversation"):
        sandbox_scope_hash(
            ExecutionIsolationPolicy(reuse_scope=SandboxReuseScope.PER_CONVERSATION),
            tenant_id="tenant-a",
            user_id="user-a",
            conversation_id=None,
            run_id="run-a",
        )
