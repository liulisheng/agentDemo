-- 仅在已排空 sandbox_instances 并恢复旧应用版本后执行。
DROP TABLE IF EXISTS sandbox_instances;
DROP TABLE IF EXISTS tenant_execution_isolation_defaults;
ALTER TABLE deployment_runtime_config_versions
    DROP COLUMN execution_isolation_policy_json;
DELETE FROM schema_version WHERE version = 17;
