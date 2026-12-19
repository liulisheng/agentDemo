from agent_platform.infrastructure.migrations import (
    MigrationBaseline,
    MigrationPreflight,
    PreflightAction,
)

V003_OBJECTS = frozenset(
    {
        "digital_employees",
        "digital_employee_versions",
        "deployments",
        "model_routes",
        "platform_trace_spans",
        "usage_ledger",
    }
)


def test_empty_database_plans_full_ordered_chain_without_mutating_schema() -> None:
    result = MigrationPreflight().assess(MigrationBaseline(schema_version=None))

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V001", "V002", "V003")
    assert result.database_changed is False


def test_v001_v002_database_plans_only_v003() -> None:
    result = MigrationPreflight().assess(MigrationBaseline(schema_version=2))

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V003",)
    assert result.warnings == ("legacy_migration_checksums_unavailable",)


def test_current_v003_database_plans_v004_when_v004_migration_exists() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
    )

    checksums = {1: "v1", 2: "v2", 3: "v3", 4: "v4"}
    baseline = MigrationBaseline(
        schema_version=3,
        applied_checksums={1: "v1", 2: "v2", 3: "v3"},
        schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS | V003_OBJECTS,
        schema_columns={"sessions": frozenset({"last_message_sequence"})},
        checksum_history_available=True,
        introspection_available=True,
    )

    result = MigrationPreflight(checksums).assess(baseline)

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V004",)


def test_repository_migration_catalog_plans_forward_migrations_after_v003() -> None:
    from pathlib import Path

    from agent_platform.infrastructure.migrations import load_migration_checksums

    migration_dir = Path(__file__).parents[2] / "docs" / "migrations"
    checksums = load_migration_checksums(migration_dir)
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=3,
            applied_checksums={version: checksum for version, checksum in checksums.items() if version <= 3},
            schema_objects=V003_OBJECTS,
        )
    )

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V004", "V005", "V006", "V007", "V008", "V009", "V010", "V011", "V012", "V013", "V014", "V015", "V016", "V017", "V018", "V019")


def test_v018_index_without_version_and_version_without_index_block_preflight() -> None:
    from agent_platform.infrastructure.migrations import V018_RUN_INDEXES

    index_before_version = MigrationPreflight().assess(
        MigrationBaseline(
            schema_version=17,
            introspection_available=True,
            schema_indexes={"runs": V018_RUN_INDEXES},
        )
    )
    version_without_index = MigrationPreflight().assess(
        MigrationBaseline(schema_version=18, introspection_available=True)
    )

    assert index_before_version.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert index_before_version.errors == ("v018_index_present_without_schema_version",)
    assert version_without_index.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert version_without_index.errors == ("partial_v018_schema:missing_idx_run_submitter_queue",)


def test_v010_database_plans_team_and_worker_heartbeat_migrations() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
        V007_LEASE_COLUMNS,
        V007_SENTINEL_OBJECTS,
        V008_MODEL_ROUTE_COLUMNS,
        V008_SENTINEL_OBJECTS,
        V009_DEPLOYMENT_COLUMNS,
        V009_SENTINEL_OBJECTS,
        V009_SESSION_COLUMNS,
    )

    result = MigrationPreflight({version: f"v{version}" for version in range(1, 15)}).assess(
        MigrationBaseline(
            schema_version=10,
            applied_checksums={version: f"v{version}" for version in range(1, 11)},
            schema_objects=V001_SENTINEL_OBJECTS
            | V002_SENTINEL_OBJECTS
            | V003_OBJECTS
            | V004_SENTINEL_OBJECTS
            | V005_SENTINEL_OBJECTS
            | V006_SENTINEL_OBJECTS
            | V007_SENTINEL_OBJECTS
            | V008_SENTINEL_OBJECTS
            | V009_SENTINEL_OBJECTS
            | {"runtime_strategy_bindings"},
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}) | V009_SESSION_COLUMNS,
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
                "model_routes": V008_MODEL_ROUTE_COLUMNS,
                "deployments": V009_DEPLOYMENT_COLUMNS,
                "session_runtime_leases": V007_LEASE_COLUMNS,
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V011", "V012", "V013", "V014")


def test_partial_v014_worker_heartbeat_schema_fails_closed() -> None:
    from agent_platform.infrastructure.migrations import (
        V014_SENTINEL_OBJECTS,
        V014_WORKER_HEARTBEAT_COLUMNS,
    )

    checksums = {version: f"v{version}" for version in range(1, 15)}
    baseline = MigrationBaseline(
        schema_version=13,
        applied_checksums={version: f"v{version}" for version in range(1, 14)},
        schema_objects=V003_OBJECTS | V014_SENTINEL_OBJECTS,
        schema_columns={"runtime_worker_heartbeats": V014_WORKER_HEARTBEAT_COLUMNS},
        checksum_history_available=True,
        introspection_available=True,
    )
    result = MigrationPreflight(checksums).assess(baseline)
    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION


def test_schema_version_15_requires_reasoning_tables_and_columns() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V015_PAYLOAD_COLUMNS,
        V015_POLICY_COLUMNS,
        V015_SENTINEL_OBJECTS,
    )

    result = MigrationPreflight().assess(
        MigrationBaseline(
            schema_version=3,
            schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS | V003_OBJECTS | V015_SENTINEL_OBJECTS,
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "debug_reasoning_policies": V015_POLICY_COLUMNS,
                "run_debug_reasoning_payloads": V015_PAYLOAD_COLUMNS.difference({"object_ref"}),
            },
            introspection_available=True,
        )
    )
    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert any("run_debug_reasoning_payloads.object_ref" in error for error in result.errors)


def test_schema_version_16_requires_conversation_workspace_tables_and_columns() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
        V007_LEASE_COLUMNS,
        V007_SENTINEL_OBJECTS,
        V008_MODEL_ROUTE_COLUMNS,
        V008_SENTINEL_OBJECTS,
        V009_DEPLOYMENT_COLUMNS,
        V009_SENTINEL_OBJECTS,
        V009_SESSION_COLUMNS,
        V010_SENTINEL_OBJECTS,
        V011_AGENT_BINDING_COLUMNS,
        V011_CONVERSATION_COLUMNS,
        V011_RUN_COLUMNS,
        V011_SENTINEL_OBJECTS,
        V014_SENTINEL_OBJECTS,
        V014_WORKER_HEARTBEAT_COLUMNS,
        V015_PAYLOAD_COLUMNS,
        V015_POLICY_COLUMNS,
        V015_SENTINEL_OBJECTS,
        V016_FILE_COLUMNS,
        V016_SENTINEL_OBJECTS,
        V016_WORKSPACE_COLUMNS,
    )

    result = MigrationPreflight().assess(
        MigrationBaseline(
            schema_version=16,
            schema_objects=(
                V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS | V003_OBJECTS | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS | V006_SENTINEL_OBJECTS | V007_SENTINEL_OBJECTS
                | V008_SENTINEL_OBJECTS | V009_SENTINEL_OBJECTS | V010_SENTINEL_OBJECTS
                | V011_SENTINEL_OBJECTS | V014_SENTINEL_OBJECTS | V015_SENTINEL_OBJECTS
                | V016_SENTINEL_OBJECTS
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}) | V009_SESSION_COLUMNS,
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS | V011_RUN_COLUMNS,
                "session_runtime_leases": V007_LEASE_COLUMNS,
                "model_routes": V008_MODEL_ROUTE_COLUMNS,
                "deployments": V009_DEPLOYMENT_COLUMNS,
                "conversations": V011_CONVERSATION_COLUMNS,
                "agent_bindings": V011_AGENT_BINDING_COLUMNS,
                "runtime_worker_heartbeats": V014_WORKER_HEARTBEAT_COLUMNS,
                "debug_reasoning_policies": V015_POLICY_COLUMNS,
                "run_debug_reasoning_payloads": V015_PAYLOAD_COLUMNS,
                "conversation_workspaces": V016_WORKSPACE_COLUMNS,
                "conversation_workspace_files": V016_FILE_COLUMNS.difference({"delete_expires_at"}),
            },
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert any("conversation_workspace_files.delete_expires_at" in error for error in result.errors)


def test_complete_v003_marker_without_checksum_requires_forward_v004() -> None:
    result = MigrationPreflight().assess(
        MigrationBaseline(schema_version=3, schema_objects=V003_OBJECTS)
    )

    assert result.action is PreflightAction.USE_FORWARD_MIGRATION
    assert result.migrations_to_apply == ("V004",)
    assert result.database_changed is False


def test_partial_v003_marker_fails_closed() -> None:
    result = MigrationPreflight().assess(
        MigrationBaseline(schema_version=2, schema_objects=frozenset({"digital_employees"}))
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.migrations_to_apply == ()
    assert result.errors[0].startswith("partial_v003_schema:")


def test_mismatched_applied_checksum_never_recommends_reapplying_migration() -> None:
    result = MigrationPreflight(expected_checksums={1: "expected-v1", 2: "expected-v2", 3: "expected-v3"}).assess(
        MigrationBaseline(
            schema_version=2,
            applied_checksums={1: "wrong-v1", 2: "expected-v2"},
        )
    )

    assert result.action is PreflightAction.BLOCK_CHECKSUM_MISMATCH
    assert result.migrations_to_apply == ()
    assert result.errors == ("checksum_mismatch:V001",)


def test_v003_checksum_mismatch_recommends_forward_v004() -> None:
    result = MigrationPreflight(expected_checksums={3: "current-v3"}).assess(
        MigrationBaseline(
            schema_version=3,
            applied_checksums={3: "previous-v3"},
            schema_objects=V003_OBJECTS,
        )
    )

    assert result.action is PreflightAction.USE_FORWARD_MIGRATION
    assert result.migrations_to_apply == ("V004",)
    assert "checksum_mismatch:V003" in result.warnings


def test_v004_database_with_complete_markers_and_checksums_is_up_to_date() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
    )

    checksums = {1: "v1", 2: "v2", 3: "v3", 4: "v4"}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=4,
            applied_checksums=checksums,
            schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS | V003_OBJECTS | V004_SENTINEL_OBJECTS,
            schema_columns={"sessions": frozenset({"last_message_sequence"})},
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.UP_TO_DATE


def test_v004_database_plans_v005_file_package_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
    )

    result = MigrationPreflight({version: f"v{version}" for version in range(1, 6)}).assess(
        MigrationBaseline(
            schema_version=4,
            applied_checksums={version: f"v{version}" for version in range(1, 5)},
            schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS | V003_OBJECTS | V004_SENTINEL_OBJECTS,
            schema_columns={"sessions": frozenset({"last_message_sequence"})},
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V005",)


def test_partial_v005_file_package_schema_blocks_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
    )

    result = MigrationPreflight({version: f"v{version}" for version in range(1, 6)}).assess(
        MigrationBaseline(
            schema_version=4,
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": frozenset({"content_format", "entry_path"}),
            },
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v005_schema:")


def test_v005_database_plans_v006_after_complete_markers_and_checksums() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
    )

    checksums = {version: f"v{version}" for version in range(1, 7)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=5,
            applied_checksums=checksums,
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V006",)


def test_partial_v006_profile_schema_blocks_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
    )

    result = MigrationPreflight({version: f"v{version}" for version in range(1, 7)}).assess(
        MigrationBaseline(
            schema_version=5,
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | {next(iter(V006_SENTINEL_OBJECTS))}
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": frozenset({"content_format", "entry_path", "file_manifest_sha256"}),
                "tool_versions": frozenset({next(iter(V006_TOOL_COLUMNS))}),
            },
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v006_schema:")


def test_v006_database_with_all_markers_and_checksums_is_up_to_date() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
    )

    checksums = {version: f"v{version}" for version in range(1, 7)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=6,
            applied_checksums=checksums,
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | V006_SENTINEL_OBJECTS
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.UP_TO_DATE


def test_partial_v007_session_lease_schema_blocks_worker_claims() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
    )

    checksums = {version: f"v{version}" for version in range(1, 8)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=6,
            applied_checksums={version: checksums[version] for version in range(1, 7)},
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | V006_SENTINEL_OBJECTS
                | {"session_runtime_leases"}
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
                "session_runtime_leases": frozenset({"session_id"}),
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    missing_columns = (
        "session_runtime_leases.fencing_token",
        "session_runtime_leases.lease_expires_at",
        "session_runtime_leases.platform_id",
        "session_runtime_leases.run_id",
        "session_runtime_leases.state",
        "session_runtime_leases.tenant_id",
        "session_runtime_leases.worker_id",
    )
    assert result.errors == (f"partial_v007_schema:{','.join(missing_columns)}",)


def test_v006_database_plans_v007_session_runtime_lease_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
    )

    checksums = {version: f"v{version}" for version in range(1, 8)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=6,
            applied_checksums={version: checksums[version] for version in range(1, 7)},
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | V006_SENTINEL_OBJECTS
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V007",)


def test_partial_v008_model_management_schema_blocks_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
        V007_LEASE_COLUMNS,
        V007_SENTINEL_OBJECTS,
    )

    checksums = {version: f"v{version}" for version in range(1, 9)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=7,
            applied_checksums={version: checksums[version] for version in range(1, 8)},
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | V006_SENTINEL_OBJECTS
                | V007_SENTINEL_OBJECTS
                | {"model_connections"}
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
                "session_runtime_leases": V007_LEASE_COLUMNS,
                "model_routes": frozenset({"model_connection_id"}),
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v008_schema:")


def test_partial_v009_runtime_configuration_schema_blocks_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        V004_SENTINEL_OBJECTS,
        V005_SENTINEL_OBJECTS,
        V005_SKILL_COLUMNS,
        V006_APPROVAL_COLUMNS,
        V006_RUN_COLUMNS,
        V006_SENTINEL_OBJECTS,
        V006_TOOL_COLUMNS,
        V007_LEASE_COLUMNS,
        V007_SENTINEL_OBJECTS,
        V008_MODEL_ROUTE_COLUMNS,
        V008_SENTINEL_OBJECTS,
    )

    checksums = {version: f"v{version}" for version in range(1, 10)}
    result = MigrationPreflight(checksums).assess(
        MigrationBaseline(
            schema_version=8,
            applied_checksums={version: checksums[version] for version in range(1, 9)},
            schema_objects=(
                V001_SENTINEL_OBJECTS
                | V002_SENTINEL_OBJECTS
                | V003_OBJECTS
                | V004_SENTINEL_OBJECTS
                | V005_SENTINEL_OBJECTS
                | V006_SENTINEL_OBJECTS
                | V007_SENTINEL_OBJECTS
                | V008_SENTINEL_OBJECTS
                | {"model_route_bindings"}
            ),
            schema_columns={
                "sessions": frozenset({"last_message_sequence"}),
                "skill_versions": V005_SKILL_COLUMNS,
                "tool_versions": V006_TOOL_COLUMNS,
                "tool_approval_requests": V006_APPROVAL_COLUMNS,
                "runs": V006_RUN_COLUMNS,
                "session_runtime_leases": V007_LEASE_COLUMNS,
                "model_routes": V008_MODEL_ROUTE_COLUMNS,
            },
            checksum_history_available=True,
            introspection_available=True,
        )
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v009_schema:")


def test_partial_v004_objects_block_next_migration() -> None:
    from agent_platform.infrastructure.migrations import V004_SENTINEL_OBJECTS

    result = MigrationPreflight({1: "v1", 2: "v2", 3: "v3", 4: "v4"}).assess(
        MigrationBaseline(schema_version=3, schema_objects=frozenset({"hub_resources"}))
    )

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v004_schema:")
    assert V004_SENTINEL_OBJECTS


def test_mysql_state_reader_uses_select_only_and_closes_connection() -> None:
    from agent_platform.infrastructure.migrations import MySqlMigrationStateReader

    class Cursor:
        def __init__(self) -> None:
            self.queries: list[str] = []
            self._result = []
            self.closed = False

        def execute(self, query: str) -> None:
            self.queries.append(query)
            if "information_schema.tables" in query:
                self._result = [("schema_version",)]
            elif "information_schema.columns" in query:
                self._result = [("sessions", "last_message_sequence")]
            elif "information_schema.statistics" in query:
                self._result = [("runs", "PRIMARY")]
            elif "MAX(version)" in query:
                self._result = [(2,)]
            else:
                raise AssertionError(f"unexpected query: {query}")

        def fetchall(self):
            return self._result

        def fetchone(self):
            return self._result[0]

        def close(self) -> None:
            self.closed = True

    class Connection:
        def __init__(self) -> None:
            self.db_cursor = Cursor()
            self.closed = False

        def cursor(self):
            return self.db_cursor

        def close(self) -> None:
            self.closed = True

    connection = Connection()
    reader = MySqlMigrationStateReader(lambda: connection)

    baseline = reader.read_baseline()

    assert baseline.schema_version == 2
    assert baseline.checksum_history_available is False
    assert baseline.schema_indexes == {"runs": frozenset({"PRIMARY"})}
    assert all(query.lstrip().upper().startswith("SELECT") for query in connection.db_cursor.queries)
    assert connection.db_cursor.closed is True
    assert connection.closed is True


def test_migration_checksum_loader_ignores_rollback_files(tmp_path) -> None:
    import hashlib

    from agent_platform.infrastructure.migrations import load_migration_checksums

    migration = tmp_path / "V003__control_plane.sql"
    migration.write_text("SELECT 3;", encoding="utf-8")
    (tmp_path / "V003__control_plane.down.sql").write_text("SELECT 2;", encoding="utf-8")

    checksums = load_migration_checksums(tmp_path)

    assert checksums == {3: hashlib.sha256(b"SELECT 3;").hexdigest()}


def test_preflight_cli_reports_plan_without_running_migrations(tmp_path, capsys) -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
        main,
    )

    class Cursor:
        def __init__(self) -> None:
            self._result = []
            self.queries: list[str] = []

        def execute(self, query: str) -> None:
            self.queries.append(query)
            if "information_schema.tables" in query:
                self._result = [(name,) for name in sorted(V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS)]
            else:
                self._result = [("sessions", "last_message_sequence")]

        def fetchall(self):
            return self._result

        def fetchone(self):
            if self._result and self._result[0] == ("sessions", "last_message_sequence"):
                return (2,)
            return self._result[0]

        def close(self) -> None:
            return None

    class Connection:
        def __init__(self) -> None:
            self.db_cursor = Cursor()

        def cursor(self):
            return self.db_cursor

        def close(self) -> None:
            return None

    connection = Connection()
    (tmp_path / "V001__core.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "V002__messages.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "V003__platform.sql").write_text("SELECT 3;", encoding="utf-8")

    exit_code = main(["preflight", "--migrations-dir", str(tmp_path)], connection_factory=lambda: connection)

    output = capsys.readouterr().out
    assert exit_code == 0
    assert '"migrations_to_apply": ["V003"]' in output
    assert all(query.lstrip().upper().startswith("SELECT") for query in connection.db_cursor.queries)


def test_schema_version_three_without_v003_objects_is_inconsistent() -> None:
    result = MigrationPreflight(expected_checksums={1: "v1", 2: "v2", 3: "v3"}).assess(
        MigrationBaseline(schema_version=3)
    )

    assert result.action is PreflightAction.BLOCK_INCONSISTENT_SCHEMA
    assert result.errors == ("schema_version_ahead_of_v003_objects",)


def test_checksum_mismatch_at_current_version_fails_closed() -> None:
    result = MigrationPreflight(expected_checksums={1: "v1", 2: "v2", 3: "v3", 4: "v4"}).assess(
        MigrationBaseline(
            schema_version=4,
            applied_checksums={3: "v3", 4: "wrong-v4"},
            schema_objects=V003_OBJECTS,
        )
    )

    assert result.action is PreflightAction.BLOCK_CHECKSUM_MISMATCH
    assert result.errors == ("checksum_mismatch:V004",)


def test_introspected_v002_database_missing_required_table_blocks_migration() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
    )

    baseline = MigrationBaseline(
        schema_version=2,
        schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS.difference({"message_chunks"}),
        schema_columns={"sessions": frozenset({"last_message_sequence"})},
        introspection_available=True,
    )
    result = MigrationPreflight().assess(baseline)

    assert result.action is PreflightAction.BLOCK_PARTIAL_MIGRATION
    assert result.errors[0].startswith("partial_v002_schema:")


def test_introspected_v002_database_with_complete_foundation_plans_v003() -> None:
    from agent_platform.infrastructure.migrations import (
        V001_SENTINEL_OBJECTS,
        V002_SENTINEL_OBJECTS,
    )

    baseline = MigrationBaseline(
        schema_version=2,
        schema_objects=V001_SENTINEL_OBJECTS | V002_SENTINEL_OBJECTS,
        schema_columns={"sessions": frozenset({"last_message_sequence"})},
        introspection_available=True,
    )
    result = MigrationPreflight().assess(baseline)

    assert result.action is PreflightAction.APPLY_MIGRATIONS
    assert result.migrations_to_apply == ("V003",)


def test_module_cli_help_starts_without_resolving_runner_before_module_load() -> None:
    import subprocess
    import sys
    from pathlib import Path

    backend_root = Path(__file__).parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "agent_platform.infrastructure.migrations", "--help"],
        cwd=backend_root,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "preflight" in result.stdout
    assert "apply" in result.stdout
