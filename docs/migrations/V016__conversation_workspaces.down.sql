-- 仅回滚 V016 新建对象。已生成 Artifact 与 MediaAsset 不在此 migration 删除。
DROP TABLE IF EXISTS conversation_workspace_files;
DROP TABLE IF EXISTS conversation_workspaces;

DELETE FROM schema_version WHERE version = 16;
DELETE FROM schema_migration_history WHERE version = 16;
