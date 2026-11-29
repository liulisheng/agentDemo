DROP TABLE IF EXISTS run_debug_reasoning_payloads;
DROP TABLE IF EXISTS debug_reasoning_policies;

DELETE FROM schema_version WHERE version = 15;
DELETE FROM schema_migration_history WHERE version = 15;
